// TvShell - keeps Steam Big Picture on the TV (secondary display) and the desk display an
// ordinary desktop. One exe, several modes:
//   TvShell.exe              -> background helper (tray icon, hotkey Ctrl+Alt+T)
//   TvShell.exe kodi <what>  -> Steam tile: Kodi on the TV (tv, radio, cbcradio, gem, prime)
//   TvShell.exe youtube      -> Steam tile: YouTube's TV interface on the TV
//   TvShell.exe tubi         -> Steam tile: Tubi's TV interface on the TV
//   TvShell.exe backwhen-app -> Steam tile: BackWhenTV's Windows app (backwhentv-app\) on the TV
//   TvShell.exe launch       -> Steam tile: the game from game.cfg, started through its
//                               store launcher so Steam Input (controller) attaches. On the TV.
//   TvShell.exe launch-desk  -> desktop shortcut: same, but the game goes to the desk display.
// The game is optional and named only in game.cfg beside the exe, never in this source.
// Nothing here touches any program's memory. It moves windows and focus, holds back a physical
// key pressed while the TV has focus (the keyboard belongs to the desk), and sends keys only to a
// keyboard-only app on the TV (BackWhenTV's, Tubi) while that app has focus (PadKeys).
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Windows.Forms;

static class Cfg {
    public static readonly string Dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "TvShell");
    public static readonly string ModeFile = Path.Combine(Dir, "game-screen.txt");  // "tv"/"desk", written at launch
    public static readonly string NextFile = Path.Combine(Dir, "next-screen.txt");  // handoff from launch-desk to launch
    public static readonly string LogFile = Path.Combine(Dir, "tvshell.log");
    public static readonly string OldLogFile = Path.Combine(Dir, "tvshell.old.log");
    // A crashed app's own log, copied here before its next start overwrites it.
    public static readonly string CrashDir = Path.Combine(Dir, "crashes");
    public const string KodiExe = @"C:\Program Files\Kodi\kodi.exe";
    public static readonly string KodiLog = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), @"Kodi\kodi.log");
    public const string ChromeExe = @"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe";
    public static string SteamGameId = "";  // filled from steam-gameid.txt next to the exe
    public static string Role = "helper";   // which mode wrote a line: the helper and the launchers share the file
    static readonly int Pid = Process.GetCurrentProcess().Id;
    const long MaxLog = 4L * 1024 * 1024;
    static readonly object gate = new object();

    // One line per entry: `yyyy-MM-dd HH:mm:ss.fff LEVEL role[pid] message`. The level is what
    // the runtime health check (tvshell/health.py) reads: ERROR is a defect someone must fix,
    // WARN is worth knowing, INFO is the story. A multi-line message (a stack trace) is folded
    // onto its line with " | ".
    public static void Log(string m) { Write("INFO", m); }
    public static void Warn(string m) { Write("WARN", m); }
    public static void Error(string m) { Write("ERROR", m); }
    static void Write(string level, string m) {
        var line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + level.PadRight(5) + " " + Role + "[" + Pid + "] "
            + (m ?? "").Replace("\r", "").Replace("\n", " | ") + Environment.NewLine;
        // Another process appending at the same moment is the usual failure: retry, don't drop the line.
        lock (gate) {
            for (int i = 0; i < 5; i++) {
                try {
                    Directory.CreateDirectory(Dir);
                    var fi = new FileInfo(LogFile);
                    // Rotated, not deleted: the hours before a problem are the ones worth reading.
                    if (fi.Exists && fi.Length > MaxLog) { File.Delete(OldLogFile); File.Move(LogFile, OldLogFile); }
                    File.AppendAllText(LogFile, line);
                    return;
                } catch { Thread.Sleep(25); }
            }
        }
    }

    // An exit code as a person reads it. A crash is an NTSTATUS value (0xC0000005 is an access
    // violation); `taskkill /F` gives 1 and .NET's Process.Kill gives -1.
    public static bool IsCrash(int code) { return code != -1 && unchecked((uint)code) >= 0xC0000000; }
    public static string ExitText(int code) {
        uint u = unchecked((uint)code);
        if (!IsCrash(code)) return code.ToString();
        string what = u == 0xC0000005 ? " access violation" : u == 0xC0000409 ? " stack buffer overrun"
            : u == 0xC00000FD ? " stack overflow" : u == 0xC0000374 ? " heap corruption" : "";
        return "0x" + u.ToString("X8") + what + ", a crash";
    }

    // Copy a crashed app's log aside (the app overwrites it on its next start); keeps the last 10.
    public static string KeepCrashLog(string name, string source) {
        try {
            if (!File.Exists(source)) return "";
            Directory.CreateDirectory(CrashDir);
            var dest = Path.Combine(CrashDir, name + "-" + DateTime.Now.ToString("yyyyMMdd-HHmmss") + ".log");
            File.Copy(source, dest, true);
            foreach (var old in new DirectoryInfo(CrashDir).GetFiles(name + "-*.log").OrderByDescending(f => f.Name).Skip(10)) old.Delete();
            return dest;
        } catch (Exception ex) { Warn("could not keep the " + name + " crash log: " + ex.Message); return ""; }
    }

    // Opens a handle now, so ExitCode can still be read once the process is gone. False when
    // Windows refuses (an elevated process): the exit code is then unknown.
    public static bool Hold(Process p) {
        try { return p != null && p.Handle != IntPtr.Zero; } catch { return false; }
    }
    // Kodi's last log line, once it has saved its settings and the EPG and unloaded everything.
    // Must match KODI_EXITED in tvshell/health.py.
    public const string KodiExitedLine = "Exiting the application...";
    // What Kodi 21.3 logs while it plays video behind another window and cannot present a frame,
    // the line it is on when that crashes it. Must match KODI_COVERED in tvshell/health.py.
    public const string KodiCoveredLine = "OutputPicture - timeout waiting for buffer";
    // Whether an app's log ends with `line`: the app got that far before it went.
    public static bool LogEndsWith(string path, string line) {
        var last = LastLogLine(path);
        return last != null && last.EndsWith(line, StringComparison.Ordinal);
    }
    // Whether the last line of an app's log holds `text`: what the app was doing when it went.
    public static bool LastLogLineHas(string path, string text) {
        var last = LastLogLine(path);
        return last != null && last.IndexOf(text, StringComparison.Ordinal) >= 0;
    }
    static string LastLogLine(string path) {
        try {
            using (var s = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                s.Seek(Math.Max(0, s.Length - 4096), SeekOrigin.Begin);
                var tail = new StreamReader(s).ReadToEnd().TrimEnd();
                return tail.Substring(tail.LastIndexOf('\n') + 1);
            }
        } catch { return null; }
    }

    public static string ExitOf(Process p) {
        try { return p.HasExited ? "exit " + ExitText(p.ExitCode) : "still running"; } catch { return "exit code unknown"; }
    }
}

// How a TV app ended, from its exit code and its own log.
static class AppExit {
    public enum Kind { Closed = 0, CrashedAfterShutdown = 1, Crashed = 2, CrashedCovered = 3 }
    // Kodi 21.3 crashes in its last teardown on most exits, after it has saved everything and
    // logged `exitedLine`: Kodi's defect, which nothing here can fix. It also crashes playing
    // video behind the game, stuck on `coveredLine`: Kodi's defect too, which the owner accepts
    // rather than have covered video stopped (StopVideoWhenCovered is off by their choice).
    public static Kind Judge(int code, string log, string exitedLine, string coveredLine = null) {
        if (!Cfg.IsCrash(code)) return Kind.Closed;
        if (log == null) return Kind.Crashed;
        if (exitedLine != null && Cfg.LogEndsWith(log, exitedLine)) return Kind.CrashedAfterShutdown;
        if (coveredLine != null && Cfg.LastLogLineHas(log, coveredLine)) return Kind.CrashedCovered;
        return Kind.Crashed;
    }
    // `TvShell.exe app-exit <exit code> <log> <exited line> [<covered line>]`: exits with the
    // Kind, 254 on bad arguments.
    public static int Cli(string[] args) {
        int code;
        if ((args.Length != 4 && args.Length != 5) || !int.TryParse(args[1], out code)) return 254;
        return (int)Judge(code, args[2], args[3], args.Length == 5 ? args[4] : null);
    }
}

// Big Picture's restart after the game or a TV app goes: close it 3 s on, open it 4 s after
// that. Whatever starts on the TV meanwhile drops both: Steam hides Big Picture while the
// game runs anyway, and the next exit schedules its own. A game started again within those
// 7 s once left the open pending, and it fired the moment the game next exited, ahead of
// that exit's own close and open: Big Picture opened, closed and opened again (2026-12-12).
class BpRestart {
    DateTime closeAt = DateTime.MinValue, openAt = DateTime.MinValue;
    public bool Pending { get { return closeAt != DateTime.MinValue || openAt != DateTime.MinValue; } }
    public void Schedule(DateTime now) { closeAt = now.AddSeconds(3); openAt = DateTime.MinValue; }
    public void Drop() { closeAt = DateTime.MinValue; openAt = DateTime.MinValue; }
    // What is due at `now`, at most one per call: "close", "open", or null.
    public string Due(DateTime now) {
        if (closeAt != DateTime.MinValue && now >= closeAt) { closeAt = DateTime.MinValue; openAt = now.AddSeconds(4); return "close"; }
        if (openAt != DateTime.MinValue && now >= openAt) { openAt = DateTime.MinValue; return "open"; }
        return null;
    }
    // `TvShell.exe bp-restart <seconds>:<gone|started|tick>...`: plays the events in order as
    // the tray helper does (gone schedules, started drops, tick asks what is due) and prints
    // each action as `<seconds>:<close|open>`, space-separated. Exits 254 on bad arguments.
    public static int Cli(string[] args) {
        var r = new BpRestart();
        var start = new DateTime(2026, 1, 1);
        var done = new List<string>();
        for (int i = 1; i < args.Length; i++) {
            var parts = args[i].Split(':');
            double s;
            if (parts.Length != 2 || !double.TryParse(parts[0], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out s)) return 254;
            var now = start.AddSeconds(s);
            if (parts[1] == "gone") r.Schedule(now);
            else if (parts[1] == "started") r.Drop();
            else if (parts[1] == "tick") { var due = r.Due(now); if (due != null) done.Add(parts[0] + ":" + due); }
            else return 254;
        }
        Console.WriteLine(string.Join(" ", done));
        return 0;
    }
}

// Windows shutting down, restarting or signing out: Steam is closed first, by its own exit.
// Left to Windows, Steam's web helper goes first and Steam starts another in the middle of the
// shutdown: an untitled window the owner had to click through (2026-12-15, -16, -22). Windows
// closes programs one after another, highest shutdown level first, so the helper takes the
// highest level a program may have, and its answer to WM_ENDSESSION waits for Steam to be gone.
//
// Steam is asked from inside this process. A program started once the session is ending cannot
// be relied on: Windows fails it with an 0xC0000142 box of its own, and a steam.exe the helper
// started 4.7 s into the 2026-12-22 shutdown never reached Steam. A second steam.exe only hands
// its command line to the running one, through the registry value TempAppCmdLine and a named
// event, and Steam takes one written by the helper just the same (within 70 ms, measured).
static class SessionEnd {
    public const int WmQuery = 0x0011, WmEnd = 0x0016;   // WM_QUERYENDSESSION, WM_ENDSESSION
    const long CloseApp = 1;   // ENDSESSION_CLOSEAPP: an installer closing programs, not a shutdown
    public enum Act { None = 0, Prepare = 1, CloseSteam = 2, Resume = 3 }
    // Windows is ending the session: nothing is opened, moved or restarted any more (Helper.Tick).
    public static bool Ending = false;

    // Steam's own side, replaced by the `session-end` mode's stand-in.
    static Microsoft.Win32.RegistryHive hive = Microsoft.Win32.RegistryHive.LocalMachine;
    static string key = @"SOFTWARE\Valve\Steam", wake = @"Global\Valve_SteamIPC_Class";
    static Func<bool> up = () => Any("steam") || Any("steamwebhelper");
    // Steam exits in 1 to 11 s here by its own logs. Under a reason string Windows sets no limit
    // on an ordinary shutdown, and 30 s on "Shut down now".
    static int maxWaitMs = 20000;
    // A Steam that has not taken the command by now is not going to.
    static int maxTakeMs = 3000;
    // Programs that never answer Windows at a shutdown and hold nothing to save, ended rather
    // than waited for. Edge Game Assist is a Game Bar panel Windows starts by itself: with no
    // window on screen it held the 2026-12-26 shutdown up for 10 s.
    static string[] never = { "EdgeGameAssist" };

    [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetProcessShutdownParameters(uint level, uint flags);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetProcessShutdownParameters(out uint level, out uint flags);
    [DllImport("user32.dll", CharSet = CharSet.Unicode, SetLastError = true)] static extern bool ShutdownBlockReasonCreate(IntPtr window, string reason);
    [DllImport("user32.dll")] static extern bool ShutdownBlockReasonDestroy(IntPtr window);

    static bool Any(string name) {
        var found = Process.GetProcessesByName(name);
        foreach (var p in found) p.Dispose();
        return found.Length > 0;
    }

    // 0x3FF is the first of the levels a program may take; every program starts at 0x280.
    public static void GoFirst() {
        if (!SetProcessShutdownParameters(0x3FF, 0)) Cfg.Warn("shutdown order not set (error " + Marshal.GetLastWin32Error() + "): Windows may close Steam before the helper can");
    }

    public static Act Plan(int msg, bool ending, long flags) {
        if ((flags & CloseApp) != 0) return Act.None;
        if (msg == WmQuery) return Act.Prepare;
        if (msg == WmEnd) return ending ? Act.CloseSteam : Act.Resume;
        return Act.None;
    }

    // Called with every message of the helper's window, before Windows' default handling. Steam
    // is asked at WM_ENDSESSION, not at the question before it: another program can still call
    // the shutdown off at the question, and Steam would be closed for nothing.
    public static void On(IntPtr window, int msg, IntPtr w, IntPtr l) {
        if (msg != WmQuery && msg != WmEnd) return;
        switch (Plan(msg, w != IntPtr.Zero, l.ToInt64())) {
            case Act.Prepare:
                Ending = true;
                // The words the shutdown screen shows if Steam takes over 5 s; with them Windows
                // also waits for a program that has no visible window, which it otherwise ends.
                if (up() && !ShutdownBlockReasonCreate(window, "Closing Steam")) Cfg.Warn("no shutdown reason set (error " + Marshal.GetLastWin32Error() + ")");
                break;
            case Act.CloseSteam:
                Ending = true;
                EndOthers();
                CloseSteam();
                ShutdownBlockReasonDestroy(window);
                break;
            case Act.Resume:
                Ending = false;
                ShutdownBlockReasonDestroy(window);
                Cfg.Log("the shutdown was called off");
                break;
        }
    }

    static void EndOthers() {
        foreach (var name in never)
            foreach (var p in Process.GetProcessesByName(name))
                using (p) {
                    try {
                        p.Kill();
                        Cfg.Log("Windows is ending the session -> ended " + name + (p.WaitForExit(1000) ? "" : ", not gone after 1 s"));
                    } catch (Exception ex) { Cfg.Warn(name + " could not be ended, left to Windows: " + ex.Message); }
                }
    }

    // Never an ERROR: a Steam that will not close is no defect of the helper's, and the
    // steam-shutdown check counts what the owner sees of it.
    static void CloseSteam() {
        if (!up()) { Cfg.Log("Windows is ending the session; Steam is not running"); return; }
        var clock = Stopwatch.StartNew();
        try {
            if (!Ask()) { Cfg.Warn("Windows is ending the session: Steam is running but not listening, left to Windows"); return; }
            Cfg.Log("Windows is ending the session -> asked Steam to close");
            while (up()) {
                if (clock.ElapsedMilliseconds > maxTakeMs && Waiting()) { Cfg.Warn("Steam did not take the request to close, left to Windows"); return; }
                if (clock.ElapsedMilliseconds > maxWaitMs) { Cfg.Warn("Steam still running " + clock.ElapsedMilliseconds + " ms after it was asked to close, left to Windows"); return; }
                Thread.Sleep(50);
            }
            Cfg.Log("Steam closed in " + clock.ElapsedMilliseconds + " ms");
        } catch (Exception ex) { Cfg.Warn("could not ask Steam to close: " + ex.Message); }
        // Left behind, the next Steam to start would read it and close at once.
        finally { try { Withdraw(); } catch (Exception ex) { Cfg.Warn("the request to Steam could not be withdrawn: " + ex.Message); } }
    }

    // Both registry views, as steam.exe itself writes them.
    static readonly Microsoft.Win32.RegistryView[] views = { Microsoft.Win32.RegistryView.Registry64, Microsoft.Win32.RegistryView.Registry32 };
    const string Command = "TempAppCmdLine";

    static bool Ask() {
        EventWaitHandle steam;
        if (!EventWaitHandle.TryOpenExisting(wake, System.Security.AccessControl.EventWaitHandleRights.Modify, out steam)) return false;
        using (steam) {
            var exe = Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Valve\Steam", "SteamExe", null) as string ?? "steam.exe";
            foreach (var v in views)
                using (var b = Microsoft.Win32.RegistryKey.OpenBaseKey(hive, v)) using (var k = b.OpenSubKey(key, true))
                    if (k != null) k.SetValue(Command, "\"" + exe.Replace('/', '\\') + "\" -shutdown");
            steam.Set();
        }
        return true;
    }

    // Whether the command is still there: Steam deletes it as it takes it.
    static bool Waiting() {
        foreach (var v in views)
            using (var b = Microsoft.Win32.RegistryKey.OpenBaseKey(hive, v)) using (var k = b.OpenSubKey(key))
                if (k != null && k.GetValue(Command) != null) return true;
        return false;
    }

    // Only the helper's own request: another program's command line is not ours to drop.
    static void Withdraw() {
        foreach (var v in views)
            using (var b = Microsoft.Win32.RegistryKey.OpenBaseKey(hive, v)) using (var k = b.OpenSubKey(key, true)) {
                var left = k == null ? null : k.GetValue(Command) as string;
                if (left != null && left.EndsWith(" -shutdown", StringComparison.Ordinal)) k.DeleteValue(Command, false);
            }
    }

    // A window that handles the two messages as the helper's does.
    sealed class Window : Form {
        protected override void WndProc(ref Message m) { On(Handle, m.Msg, m.WParam, m.LParam); base.WndProc(ref m); }
    }

    // `TvShell.exe session-end <closes|stuck|deaf|absent> <event>...`: sends a window the events
    // in order (query, end, cancel, closeapp-query, closeapp-end) with a stand-in for Steam that
    // closes when told, takes the command and stays, never takes it, or is not running. Prints
    // the shutdown level, then per event `<event>:<reply>:<ending>:<steam up>`, then the command
    // Steam took and what is left of it, then whether a process standing in for one of `never`
    // is still up. Exits 254 on bad arguments.
    public static int Cli(string[] args) {
        var kinds = new[] { "closes", "stuck", "deaf", "absent" };
        if (args.Length < 3 || !kinds.Contains(args[1])) return 254;
        string id = Guid.NewGuid().ToString("N"), took = "";
        bool running = args[1] != "absent";
        hive = Microsoft.Win32.RegistryHive.CurrentUser; key = @"Software\TvShellTest-" + id; wake = @"Local\TvShellTest-" + id;
        up = () => running; maxWaitMs = 1500; maxTakeMs = 500;
        GoFirst();
        uint level, flags; GetProcessShutdownParameters(out level, out flags);
        var said = new List<string> { "level:0x" + level.ToString("X") };
        never = new[] { "TvShellTest-" + id };
        var otherExe = Path.Combine(Path.GetTempPath(), never[0] + ".exe");
        Process other = null;
        try {
            File.Copy(Path.Combine(Environment.SystemDirectory, "ping.exe"), otherExe);
            other = Process.Start(new ProcessStartInfo(otherExe, "-n 60 127.0.0.1") { UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true });
            foreach (var v in views) using (var b = Microsoft.Win32.RegistryKey.OpenBaseKey(hive, v)) b.CreateSubKey(key).Dispose();
            using (var steam = new EventWaitHandle(false, EventResetMode.AutoReset, wake)) {
                if (args[1] == "closes" || args[1] == "stuck")
                    new Thread(() => {
                        steam.WaitOne();
                        foreach (var v in views)
                            using (var b = Microsoft.Win32.RegistryKey.OpenBaseKey(hive, v)) using (var k = b.OpenSubKey(key, true)) {
                                took = k.GetValue(Command) as string ?? took; k.DeleteValue(Command, false);
                            }
                        Thread.Sleep(200);
                        if (args[1] == "closes") running = false;
                    }) { IsBackground = true }.Start();
                var window = new Window();
                var h = window.Handle;
                foreach (var e in args.Skip(2)) {
                    bool query = e.EndsWith("query", StringComparison.Ordinal);
                    if (!new[] { "query", "end", "cancel", "closeapp-query", "closeapp-end" }.Contains(e)) return 254;
                    var reply = SendMessage(h, query ? WmQuery : WmEnd, new IntPtr(query || e == "cancel" ? 0 : 1), new IntPtr(e.StartsWith("closeapp", StringComparison.Ordinal) ? CloseApp : 0));
                    said.Add(e + ":" + reply.ToInt64() + ":" + (Ending ? "ending" : "running") + ":" + (running ? "up" : "gone"));
                }
                said.Add("took:" + (took.EndsWith("\" -shutdown", StringComparison.Ordinal) ? "shutdown" : took));
                said.Add("left:" + (Waiting() ? "yes" : "no"));
                said.Add("other:" + (other.HasExited ? "gone" : "up"));
            }
        } finally {
            using (var b = Microsoft.Win32.RegistryKey.OpenBaseKey(hive, views[0])) b.DeleteSubKeyTree(key, false);
            if (other != null) { if (!other.HasExited) other.Kill(); other.WaitForExit(); other.Dispose(); }
            File.Delete(otherExe);
        }
        Console.WriteLine(string.Join(" ", said));
        return 0;
    }
    [DllImport("user32.dll")] static extern IntPtr SendMessage(IntPtr h, int msg, IntPtr w, IntPtr l);
}

// The optional game, from game.cfg beside the exe (key=value lines). Absent file or missing
// `process` means no game: the game menu, hotkey and window handling stay inert.
static class Game {
    public static string Name = "", Process = "", Icon = "", Launcher = "", LauncherProcess = "", LaunchArgs = "";
    public static bool Configured { get { return Process.Length > 0; } }
    public static bool HasLauncher { get { return Launcher.Length > 0; } }

    public static void Load(string path) {
        if (!File.Exists(path)) return;
        foreach (var raw in File.ReadAllLines(path)) {
            var line = raw.Trim();
            int eq = line.IndexOf('=');
            if (line.Length == 0 || line.StartsWith("#") || eq <= 0) continue;
            var key = line.Substring(0, eq).Trim().ToLowerInvariant();
            var value = line.Substring(eq + 1).Trim();
            if (key == "name") Name = value;
            else if (key == "process") Process = value;
            else if (key == "icon") Icon = value;
            else if (key == "launcher") Launcher = value;
            else if (key == "launcher_process") LauncherProcess = value;
            else if (key == "launch_args") LaunchArgs = value;
        }
        Cfg.Log("game.cfg: " + (Configured ? "game process " + Process : "no game process set"));
    }

    public static System.Diagnostics.Process[] Running() {
        return Configured ? System.Diagnostics.Process.GetProcessesByName(Process) : new System.Diagnostics.Process[0];
    }

    // The game being played, for the tray helper: the one from game.cfg, else a game Steam
    // installed. Without the second, a Steam game started from Big Picture stayed on the primary
    // desk monitor (2026-12-21): nothing moved it, and no press or Big Picture rule knew of it.
    public static System.Diagnostics.Process[] Playing() {
        var configured = Running();
        if (configured.Length > 0) return configured;
        var steam = SteamGame.Running();
        return steam == null ? configured : new[] { steam };
    }
}

// A running game out of a Steam library, found by its window: one process at a time.
static class SteamGame {
    public static Size TvSize = Size.Empty;   // set by every tick; empty (no TV) finds no new game
    static int pid = 0;
    static string exe = "";

    // Pure: whether a window of this process is a Steam game's. Its exe is in a Steam library
    // (DeskBlank.IsGame) and the window has no title bar and is at least the TV's size: a game's
    // own launcher is there too, in a small or titled window, and stretching that over the TV
    // would put its Play button out of the mouse's reach.
    public static bool Takes(string path, bool titled, Size window, Size tv) {
        return DeskBlank.IsGame(path, "", "") && !titled && !tv.IsEmpty && window.Width >= tv.Width && window.Height >= tv.Height;
    }

    // Pure: the screen a new game session starts on. A Steam game: the TV, Big Picture being where
    // Steam is used here. The game from game.cfg: what its launcher wrote (`said`, "" when nothing
    // recent), else the desk, since it was then started outside Steam.
    public static string StartScreen(bool steamGame, string said) {
        return steamGame ? "tv" : said == "" ? "desk" : said;
    }

    // Once found, a game counts until its process ends, whatever its window does meanwhile: a
    // window gone for a second is not an exit, which would restart Big Picture over the game.
    public static System.Diagnostics.Process Running() {
        if (pid != 0 && PathOf(pid) == exe)
            try { return System.Diagnostics.Process.GetProcessById(pid); } catch (ArgumentException) { }
        pid = 0;
        if (TvSize.IsEmpty) return null;
        N.EnumWindows((h, l) => {
            if (!N.IsWindowVisible(h) || N.IsIconic(h)) return true;
            var size = N.Rect(h).Size;
            bool titled = (N.GetWindowLong(h, -16) & 0x00C00000 /*WS_CAPTION*/) == 0x00C00000;
            if (titled || size.Width < TvSize.Width || size.Height < TvSize.Height) return true;   // before the path, which costs more
            uint owner; N.GetWindowThreadProcessId(h, out owner);
            var path = PathOf((int)owner);
            if (!Takes(path, titled, size, TvSize)) return true;
            pid = (int)owner; exe = path;
            return false;
        }, IntPtr.Zero);
        if (pid == 0) return null;
        try { return System.Diagnostics.Process.GetProcessById(pid); } catch (ArgumentException) { pid = 0; return null; }
    }
    public static bool Is(int process) { return pid != 0 && process == pid; }

    // "" when the process is gone or will not say. An exited process whose handle someone still
    // holds keeps its path, so its exit is asked too.
    [DllImport("kernel32.dll")] static extern IntPtr OpenProcess(uint access, bool inherit, int pid);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [DllImport("kernel32.dll")] static extern bool GetExitCodeProcess(IntPtr h, out uint code);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] static extern bool QueryFullProcessImageName(IntPtr h, uint flags, StringBuilder path, ref int size);
    static string PathOf(int process) {
        var h = OpenProcess(0x1000 /*PROCESS_QUERY_LIMITED_INFORMATION*/, false, process);
        if (h == IntPtr.Zero) return "";
        try {
            uint code; var sb = new StringBuilder(1024); int size = sb.Capacity;
            if (!GetExitCodeProcess(h, out code) || code != 259 /*STILL_ACTIVE*/) return "";
            return QueryFullProcessImageName(h, 0, sb, ref size) ? sb.ToString() : "";
        } finally { CloseHandle(h); }
    }

    // Whether this window has its display to itself (exclusive full screen). Such a game picks its
    // own display, and one restored and moved from outside quit on the spot (2026-12-21).
    [DllImport("shell32.dll")] static extern int SHQueryUserNotificationState(out int state);
    public static bool Exclusive(IntPtr h) {
        int state;
        return N.GetForegroundWindow() == h && SHQueryUserNotificationState(out state) == 0 && state == 3 /*QUNS_RUNNING_D3D_FULL_SCREEN*/;
    }

    // `TvShell.exe steam-game takes <exe path> <titled 0|1> <window w> <h> <tv w> <h>`: Takes, 1 or 0.
    // `TvShell.exe steam-game start <steam game 0|1> <said|->`: prints StartScreen, exits 0.
    // `TvShell.exe steam-game live <titled 0|1>`: opens a window of its own, off every display, and
    // looks for a game. 0: none found; 1: itself, still found with the window gone; 2: lost then;
    // 3: the window was taken for exclusive full screen. All exit 254 on bad arguments.
    public static int Cli(string[] args) {
        int w, h, tw, th;
        if (args.Length == 8 && args[1] == "takes" && int.TryParse(args[4], out w) && int.TryParse(args[5], out h)
            && int.TryParse(args[6], out tw) && int.TryParse(args[7], out th))
            return Takes(args[2], args[3] == "1", new Size(w, h), new Size(tw, th)) ? 1 : 0;
        if (args.Length == 4 && args[1] == "start") { Console.WriteLine(StartScreen(args[2] == "1", args[3] == "-" ? "" : args[3])); return 0; }
        if (args.Length != 3 || args[1] != "live") return 254;
        int me = System.Diagnostics.Process.GetCurrentProcess().Id;
        TvSize = new Size(300, 200);
        var f = new Form { FormBorderStyle = args[2] == "1" ? FormBorderStyle.Sizable : FormBorderStyle.None,
            StartPosition = FormStartPosition.Manual, Bounds = new Rectangle(-30000, -30000, 320, 240), ShowInTaskbar = false };
        f.Show(); Application.DoEvents();
        if (Exclusive(f.Handle)) return 3;
        // a real Steam game may be running on this PC: only this process is the answer
        bool found = Game.Playing().Any(p => p.Id == me) && Is(me);
        f.Close(); Application.DoEvents();
        return !found ? 0 : Game.Playing().Any(p => p.Id == me) ? 1 : 2;
    }
}

// Which display is the TV. tv.cfg beside the exe (`monitor=<EDID code>[,<code>...]`) names it by
// the monitor's identity, so an extra or swapped display can never be taken for the TV. Without
// tv.cfg the TV is the non-primary display only when there are exactly two; anything else means
// "no TV", and the helper leaves every window where it is rather than guess.
static class TvDisplay {
    public static string[] Wanted = new string[0];
    static string lastLogged;

    public static void Load(string path) {
        if (!File.Exists(path)) { Cfg.Log("tv.cfg: none, TV = the other display when exactly two"); return; }
        foreach (var raw in File.ReadAllLines(path)) {
            var line = raw.Trim();
            int eq = line.IndexOf('=');
            if (line.StartsWith("#") || eq <= 0) continue;
            var key = line.Substring(0, eq).Trim().ToLowerInvariant();
            var value = line.Substring(eq + 1).Trim();
            if (key == "monitor")
                Wanted = value.Split(',').Select(s => s.Trim()).Where(s => s.Length > 0).ToArray();
            if (key == "mode") {
                TvMode.Wanted = TvMode.Parse(value);
                if (TvMode.Wanted.IsEmpty) Cfg.Error("tv.cfg: mode=" + value + " is not WIDTHxHEIGHT (1280x768): the TV's resolution is left as Windows sets it");
            }
        }
        Cfg.Log("tv.cfg: TV monitor " + (Wanted.Length > 0 ? string.Join(",", Wanted) : "(none set)")
            + (TvMode.Wanted.IsEmpty ? "" : ", mode " + TvMode.Text(TvMode.Wanted)));
    }

    // Pure choice: the index of the TV among displays (ids[i] = monitor interface path, primary[i]),
    // or -1. A wanted code matches a whole '#'-separated segment of the id, case-insensitively, and
    // a primary display is never the TV.
    public static int Pick(string[] ids, bool[] primary, string[] wanted) {
        if (wanted.Length > 0) {
            for (int i = 0; i < ids.Length; i++) {
                if (primary[i]) continue;
                if (Matches(ids[i], wanted)) return i;
            }
            return -1;
        }
        if (ids.Length != 2) return -1;
        return primary[0] == primary[1] ? -1 : (primary[0] ? 1 : 0);
    }

    // Whether a monitor interface path carries one of the wanted codes as a whole segment.
    public static bool Matches(string id, string[] wanted) {
        var segs = (id ?? "").Split('#', '\\');
        return wanted.Any(w => segs.Any(s => string.Equals(s, w, StringComparison.OrdinalIgnoreCase)));
    }

    // Every display as the log names it: output, monitor path, bounds, and which is primary.
    public static string List() {
        try {
            return string.Join(" | ", Screen.AllScreens.Select(x => x.DeviceName + " " + N.MonitorId(x.DeviceName) + " " + x.Bounds + (x.Primary ? " primary" : "")));
        } catch (Exception ex) { return "unreadable: " + ex.Message; }
    }

    public static Screen Find() {
        var all = Screen.AllScreens;
        var ids = all.Select(s => N.MonitorId(s.DeviceName)).ToArray();
        int i = Pick(ids, all.Select(s => s.Primary).ToArray(), Wanted);
        var desc = i < 0 ? "not found among " + string.Join(" | ", ids) : all[i].DeviceName + " " + ids[i] + " " + all[i].Bounds;
        if (desc != lastLogged) {
            lastLogged = desc;
            if (i < 0) Cfg.Warn("TV display: " + desc + " (nothing is moved to the TV)"); else Cfg.Log("TV display: " + desc);
        }
        return i < 0 ? null : all[i];
    }

    // `TvShell.exe pick-tv <wanted,codes|-> <id>[*] ...` (a trailing * marks the primary):
    // exits with Pick's index, or 255 for none. Lets the tests exercise Pick without displays.
    public static int Cli(string[] args) {
        if (args.Length < 2) return 254;
        var wanted = args[1] == "-" ? new string[0] : args[1].Split(',');
        var rest = args.Skip(2).ToArray();
        int r = Pick(rest.Select(a => a.TrimEnd('*')).ToArray(), rest.Select(a => a.EndsWith("*")).ToArray(), wanted);
        return r < 0 ? 255 : r;
    }
}

// The desk is every display but the TV. With one desk monitor that was the primary display, and
// the helper took it for the desk; a second desk monitor then lay outside the mouse's confinement,
// and a window focused there counted as neither desk nor TV. With no TV found the desk is the
// primary display alone: a display nobody identified may be the TV.
static class DeskArea {
    // Pure: the indices of the desk displays, given which is primary and the TV's index (-1: none).
    public static int[] Of(bool[] primary, int tv) {
        var all = Enumerable.Range(0, primary.Length);
        return (tv < 0 ? all.Where(i => primary[i]) : all.Where(i => i != tv)).ToArray();
    }

    // Pure: the rectangle the mouse is confined to. ClipCursor takes one rectangle, so it is the
    // smallest one around every desk display, unless that would take in part of the TV (a TV
    // between two desk monitors), when it is the primary display alone. Empty when there is none.
    public static Rectangle Clip(Rectangle[] bounds, bool[] primary, int tv) {
        var desk = Of(primary, tv);
        if (desk.Length == 0) return Rectangle.Empty;
        var box = desk.Select(i => bounds[i]).Aggregate(Rectangle.Union);
        if (tv < 0 || !box.IntersectsWith(bounds[tv])) return box;
        int p = Array.IndexOf(primary, true);
        return p >= 0 && p != tv ? bounds[p] : Rectangle.Empty;
    }

    // Pure: whether a point is on a desk display.
    public static bool Contains(Rectangle[] bounds, bool[] primary, int tv, Point p) {
        return Of(primary, tv).Any(i => bounds[i].Contains(p));
    }

    // This PC's displays, with the TV's index among them (-1: none). The mouse timer asks ten times
    // a second, so which output is the TV (a device query per display) is looked up once a second.
    static string tvName;
    static DateTime tvLooked = DateTime.MinValue;
    static Screen[] Live(out int tv) {
        var all = Screen.AllScreens;
        if ((DateTime.Now - tvLooked).TotalSeconds >= 1) {
            var found = TvDisplay.Find();
            tvName = found == null ? null : found.DeviceName;
            tvLooked = DateTime.Now;
        }
        var name = tvName;
        tv = name == null ? -1 : Array.FindIndex(all, s => s.DeviceName == name);
        return all;
    }
    public static Screen[] Screens() {
        int tv; var all = Live(out tv);
        return Of(all.Select(s => s.Primary).ToArray(), tv).Select(i => all[i]).ToArray();
    }
    public static Rectangle Bounds() {
        int tv; var all = Live(out tv);
        return Clip(all.Select(s => s.Bounds).ToArray(), all.Select(s => s.Primary).ToArray(), tv);
    }
    public static bool Holds(Point p) {
        int tv; var all = Live(out tv);
        return Contains(all.Select(s => s.Bounds).ToArray(), all.Select(s => s.Primary).ToArray(), tv, p);
    }

    // `TvShell.exe desk-area clip <tv index|-> <x,y,w,h>[*] ...` (a trailing * marks the primary):
    // prints Clip as x,y,w,h and exits 0.
    // `TvShell.exe desk-area on <x,y> <tv index|-> <x,y,w,h>[*] ...`: exits 1 when the point is on
    // the desk, 0 when not. Both exit 254 on bad arguments.
    // `TvShell.exe desk-area read`: this PC's displays, read only, with the tv.cfg beside the exe.
    // Prints "clip x,y,w,h desk n tv codes" (n desk displays, codes "-" for none) and exits 0 when
    // the clip's centre is on the desk, 1 when not.
    public static int Cli(string[] args) {
        if (args.Length == 2 && args[1] == "read") {
            // Main loads tv.cfg only after the command modes; without it the TV is not found here.
            TvDisplay.Load(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "tv.cfg"));
            var b = Bounds();
            Console.WriteLine("clip " + b.X + "," + b.Y + "," + b.Width + "," + b.Height + " desk " + Screens().Length
                + " tv " + (TvDisplay.Wanted.Length > 0 ? string.Join(",", TvDisplay.Wanted) : "-"));
            return Holds(new Point(b.X + b.Width / 2, b.Y + b.Height / 2)) ? 0 : 1;
        }
        try {
            bool on = args.Length >= 2 && args[1] == "on";
            if (args.Length < 4 || !(on || args[1] == "clip") || (on && args.Length < 5)) return 254;
            int at = on ? 3 : 2;
            int tv = args[at] == "-" ? -1 : int.Parse(args[at]);
            var rest = args.Skip(at + 1).ToArray();
            var bounds = rest.Select(a => {
                var n = a.TrimEnd('*').Split(',').Select(int.Parse).ToArray();
                if (n.Length != 4) throw new FormatException(a);
                return new Rectangle(n[0], n[1], n[2], n[3]);
            }).ToArray();
            var primary = rest.Select(a => a.EndsWith("*")).ToArray();
            if (tv >= bounds.Length || tv < -1) return 254;
            if (on) {
                var xy = args[2].Split(',').Select(int.Parse).ToArray();
                if (xy.Length != 2) return 254;
                return Contains(bounds, primary, tv, new Point(xy[0], xy[1])) ? 1 : 0;
            }
            var c = Clip(bounds, primary, tv);
            Console.WriteLine(c.X + "," + c.Y + "," + c.Width + "," + c.Height);
            return 0;
        } catch (FormatException) { return 254; } catch (OverflowException) { return 254; }
    }
}

// Windows has one cursor and two seats want it. The pointer a controller moves in the game's menus
// is that cursor, which the game places itself: kept on the desk (DeskArea.Clip), it slid along the
// second Dell's edge with the stick while the TV showed none (2026-12-16). Left to the game whenever
// the game has focus, it was trapped on the TV, out of the desk mouse's reach (2026-12-11). So the
// seat used last has it: a hand on the mouse takes it at once, the controller once the mouse stops.
static class GameCursor {
    // Seconds the mouse must be still before the controller may take the cursor from the desk: only
    // long enough not to fight a hand still moving it. At 5 s the owner, going back and forth
    // between the two, was left with the cursor on the Dell's edge again (2026-12-16, 20:01:21).
    public const double MouseStill = 0.5;

    // Pure: whether a report shows the controller in use: a button held, or the left stick, which
    // moves the cursor, pushed at all. A held or gentle push counts, unlike Pad.Pressed, which
    // wants a new one past 900: the game moves the cursor for either.
    public static bool PadUsed(byte[] rep) {
        if (rep.Length >= 12 && rep[0] == 0x30) {
            int x = rep[6] | (rep[7] & 0x0F) << 8, y = rep[7] >> 4 | rep[8] << 4;
            return rep[3] != 0 || (rep[4] & 0x0F) != 0 || rep[5] != 0 || Math.Abs(x - 2048) > 500 || Math.Abs(y - 2048) > 500;
        }
        return rep.Length >= 4 && rep[0] == 0x3F && (rep[1] != 0 || (rep[2] & 0x0F) != 0 || rep[3] < 8);
    }

    // Pure: whether the game has the cursor. `gameHasTv`: the game is on the TV and has focus.
    public static bool Lend(bool gameHasTv, double sinceMouse, double sincePad) {
        return gameHasTv && sinceMouse >= MouseStill && sincePad < sinceMouse;
    }

    // Raw mouse input to `target` while it is in the background, or no more of it. Raw input is
    // what tells a hand on the mouse from the game placing the cursor, which sends none. Only
    // while the game is played on the TV: a mouse reports up to a thousand times a second.
    public static bool Listen(IntPtr target, bool on) {
        var dev = new[] { new N.RAWINPUTDEVICE { UsagePage = 1, Usage = 2,
            Flags = on ? 0x100u /*RIDEV_INPUTSINK*/ : 1u /*RIDEV_REMOVE*/, Target = on ? target : IntPtr.Zero } };
        return N.RegisterRawInputDevices(dev, 1, (uint)Marshal.SizeOf(typeof(N.RAWINPUTDEVICE)));
    }

    // `TvShell.exe game-cursor lend <game has the TV 0|1> <s since mouse> <s since controller>`:
    // exits 1 when the game has the cursor, 0 when the desk does.
    // `TvShell.exe game-cursor listen`: exits 0 when Windows accepts Listen on and then off.
    // `TvShell.exe game-cursor pad <report hex>`: exits 1 when the report shows it in use, else 0.
    // All exit 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length == 2 && args[1] == "listen") {
            using (var f = new Form()) return Listen(f.Handle, true) && Listen(f.Handle, false) ? 0 : 1;
        }
        if (args.Length == 3 && args[1] == "pad") return PadUsed(Pad.Hex(args[2])) ? 1 : 0;
        double mouse, pad;
        var inv = System.Globalization.CultureInfo.InvariantCulture;
        var num = System.Globalization.NumberStyles.Float;
        if (args.Length != 5 || args[1] != "lend" || !double.TryParse(args[3], num, inv, out mouse) || !double.TryParse(args[4], num, inv, out pad)) return 254;
        return Lend(args[2] == "1", mouse, pad) ? 1 : 0;
    }
}

// Whether a tray helper is running, by the mutex it holds for as long as it runs. A drill sets a
// fault for the running helper to undo, so with none it must not start: on 2026-12-26, with the
// helper switched off by the owner, one left the TV at 1024x768 for 15 seconds and logged an ERROR.
static class TrayHelper {
    public const string MutexName = @"Local\TvShellHelper";
    public const int NoHelper = 6;      // a drill's exit code when it refused for want of a helper

    public static bool Running(string mutexName) {
        try {
            Mutex held;
            if (!Mutex.TryOpenExisting(mutexName, out held)) return false;
            held.Dispose();
            return true;
        } catch (UnauthorizedAccessException) { return true; }   // it exists: an elevated helper's
    }
}

// The TV's resolution, when tv.cfg says one (`mode=1280x768`). Windows keeps one layout per set
// of monitors, and a new set starts from a mode Windows picks: on 2026-12-10 a second desk
// monitor made a new set, and the plasma came up at 1024x768, which it shows with the right side
// off the screen; every layout before had it at 1280x768. Nothing in the helper's own view was
// wrong (every window fitted the 1024x768 it was given), so only a mode named in tv.cfg can say
// the TV is in the wrong one. Without `mode=` the helper never changes the TV's resolution.
static class TvMode {
    public static Size Wanted = Size.Empty;
    static readonly List<DateTime> changed = new List<DateTime>();
    static bool gaveUp;
    const int MaxChanges = 3;           // within WindowMinutes; more than that and something else
    const int WindowMinutes = 10;       // is setting it back, which the helper does not fight

    // Pure: "1280x768" (spaces and case aside) as a size, or Size.Empty when it is not one.
    public static Size Parse(string s) {
        var parts = (s ?? "").Trim().ToLowerInvariant().Split('x');
        int w, h;
        if (parts.Length != 2 || !int.TryParse(parts[0].Trim(), out w) || !int.TryParse(parts[1].Trim(), out h)) return Size.Empty;
        return w > 0 && h > 0 && w <= 16384 && h <= 16384 ? new Size(w, h) : Size.Empty;
    }
    public static string Text(Size s) { return s.Width + "x" + s.Height; }

    // Pure: whether the TV, now at `current`, has to change to `wanted` (empty: nothing wanted).
    public static bool Plan(Size current, Size wanted) {
        return !wanted.IsEmpty && !current.IsEmpty && current != wanted;
    }

    // Pure: where the TV's top-left goes at its new size. A TV whose right edge meets another
    // display's left edge (the TV left of the desk) keeps that edge, so it neither overlaps the
    // desk nor leaves a gap; any other TV keeps its top-left corner.
    public static Point Place(Rectangle tv, Rectangle[] others, Size wanted) {
        bool leftOfAnother = others.Any(o => o.X == tv.Right && o.Y < tv.Bottom && tv.Y < o.Bottom);
        return new Point(leftOfAnother ? tv.Right - wanted.Width : tv.X, tv.Y);
    }

    // Puts the TV in the wanted mode when Plan says so. 0: nothing to do, 2: changed, 1: could not.
    public static int Ensure(Screen tv) {
        if (tv == null || Wanted.IsEmpty) { gaveUp = false; return 0; }
        // Asked of Windows afresh: Screen's list lags a change until its message is handled, and
        // a tick reading it then would set the mode again.
        var now = SizeNow(tv.DeviceName);
        if (!Plan(now.IsEmpty ? tv.Bounds.Size : now, Wanted)) { gaveUp = false; return 0; }
        changed.RemoveAll(t => (DateTime.Now - t).TotalMinutes > WindowMinutes);
        if (changed.Count >= MaxChanges) {
            if (!gaveUp) Cfg.Error("the TV is at " + Text(tv.Bounds.Size) + " again after the helper set it to " + Text(Wanted) + " " + MaxChanges + " times in " + WindowMinutes + " minutes; something else keeps setting it back, so its resolution is left alone: " + TvDisplay.List());
            gaveUp = true;
            return 1;
        }
        changed.Add(DateTime.Now);
        var others = Screen.AllScreens.Where(s => s.DeviceName != tv.DeviceName).Select(s => s.Bounds).ToArray();
        var at = Place(tv.Bounds, others, Wanted);
        Cfg.Warn("the TV is at " + Text(tv.Bounds.Size) + ", tv.cfg wants " + Text(Wanted) + " -> setting it, at " + at.X + "," + at.Y);
        string how;
        string problem = Apply(tv.DeviceName, at, out how);
        if (problem != null) { Cfg.Error("could not set the TV to " + Text(Wanted) + ": " + problem); return 1; }
        Cfg.Log("the TV is at " + Text(Wanted) + ", at " + at.X + "," + at.Y + " (" + how + ")");
        return 2;
    }

    public const string TvAloneWay = "ChangeDisplaySettingsEx, the TV alone";
    public const string LayoutWay = "SetDisplayConfig, the whole layout";

    // Pure: whether to change the TV alone first (ChangeDisplaySettingsEx) rather than re-apply
    // the whole layout (SetDisplayConfig): when the TV's mode now is one of its own listed modes.
    // SetDisplayConfig re-applies every display's path, and a deploy's drill doing that at 06:30
    // on 2026-12-14, with the desk asleep, was followed by the second Dell (on the Intel output)
    // waking with the left half of its picture stretched across the screen until power-cycled.
    // ChangeDisplaySettingsEx refuses any change naming the TV while Windows has it in a mode
    // that is not in its list (852x480, DeskPrimary), so then the whole layout goes first.
    public static bool TvAloneFirst(Size now, Size[] listed) {
        return !now.IsEmpty && listed.Contains(now);
    }

    // Two ways, the first that leaves the TV at the wanted size, in TvAloneFirst's order. Each is
    // read back. `how` names the way that was tried last. null when the TV is at the wanted size.
    static string Apply(string gdiName, Point at, out string how) {
        bool alone = TvAloneFirst(SizeNow(gdiName), Listed(gdiName));
        string first = alone ? ViaDisplaySettings(gdiName, at) : ViaDisplayConfig(gdiName, at);
        how = alone ? TvAloneWay : LayoutWay;
        if (first == null && SizeNow(gdiName) == Wanted) return null;
        string second = alone ? ViaDisplayConfig(gdiName, at) : ViaDisplaySettings(gdiName, at);
        how = alone ? LayoutWay : TvAloneWay;
        var now = SizeNow(gdiName);
        if (second == null && now == Wanted) return null;
        string settings = alone ? first : second, config = alone ? second : first;
        return "ChangeDisplaySettingsEx: " + (settings ?? "accepted, but the TV is not at that size")
            + "; SetDisplayConfig: " + (config ?? "accepted, but the TV is not at that size")
            + "; the TV is at " + Text(now);
    }

    // The TV's size as Windows' display configuration holds it now, or Size.Empty.
    static Size SizeNow(string gdiName) {
        uint np, nm; byte[] paths, modes;
        if (DeskPrimary.Query(out np, out paths, out nm, out modes) != null) return Size.Empty;
        int src = DeskPrimary.SourceMode(modes, nm, gdiName);
        return src < 0 ? Size.Empty : new Size((int)BitConverter.ToUInt32(modes, src + 16), (int)BitConverter.ToUInt32(modes, src + 20));
    }

    // The TV's path is told to let Windows pick the signal timing for the new desktop size, or
    // the GPU would scale 1280 pixels into the old 1024-wide signal.
    // DISPLAYCONFIG_PATH_INFO is 72 bytes: the source's mode index at 12, the target's at 32
    // (0xFFFFFFFF: none, Windows picks one). A source mode: width 16, height 20, x 28, y 32.
    static string ViaDisplayConfig(string gdiName, Point at) {
        uint np, nm; byte[] paths, modes;
        string problem = DeskPrimary.Query(out np, out paths, out nm, out modes);
        if (problem != null) return problem;
        int src = DeskPrimary.SourceMode(modes, nm, gdiName);
        if (src < 0) return "the display configuration does not list " + gdiName;
        uint srcIndex = (uint)(src / DeskPrimary.ModeSize);
        bool found = false;
        for (int i = 0; i < np; i++) {
            int p = i * DeskPrimary.PathSize;
            if (BitConverter.ToUInt32(paths, p + 12) != srcIndex) continue;
            BitConverter.GetBytes(0xFFFFFFFFu).CopyTo(paths, p + 32);
            found = true;
        }
        if (!found) return "no display path shows " + gdiName;
        BitConverter.GetBytes((uint)Wanted.Width).CopyTo(modes, src + 16);
        BitConverter.GetBytes((uint)Wanted.Height).CopyTo(modes, src + 20);
        BitConverter.GetBytes(at.X).CopyTo(modes, src + 28);
        BitConverter.GetBytes(at.Y).CopyTo(modes, src + 32);
        const uint UseSupplied = 0x20, ApplyNow = 0x80, SaveToDatabase = 0x200, AllowChanges = 0x400;
        int r = N.SetDisplayConfig(np, paths, nm, modes, UseSupplied | ApplyNow | SaveToDatabase | AllowChanges);
        return r == 0 ? null : "answered " + r + " (0 is success)";
    }

    // The TV's own mode list, at the wanted size: the refresh rate it has now if listed, else 60 Hz,
    // else the first. Stored in the registry (CDS_UPDATEREGISTRY), so the layout keeps it. It is
    // what set the plasma right by hand on 2026-12-10, and it names the TV alone.
    static string ViaDisplaySettings(string gdiName, Point at) {
        var cur = new N.DEVMODE(); cur.Size = (short)Marshal.SizeOf(typeof(N.DEVMODE));
        N.EnumDisplaySettings(gdiName, -1 /*ENUM_CURRENT_SETTINGS*/, ref cur);
        N.DEVMODE? pick = null;
        for (int i = 0; ; i++) {
            var m = new N.DEVMODE(); m.Size = (short)Marshal.SizeOf(typeof(N.DEVMODE));
            if (!N.EnumDisplaySettings(gdiName, i, ref m)) break;
            if (m.PelsWidth != Wanted.Width || m.PelsHeight != Wanted.Height) continue;
            if (pick == null || m.DisplayFrequency == cur.DisplayFrequency
                || (m.DisplayFrequency == 60 && pick.Value.DisplayFrequency != cur.DisplayFrequency)) pick = m;
        }
        if (pick == null) return "the TV lists no " + Text(Wanted) + " mode";
        var dm = pick.Value;
        dm.PositionX = at.X; dm.PositionY = at.Y;
        dm.Fields = 0x00080000 | 0x00100000 | 0x00000020 | 0x00400000;   // width, height, position, frequency
        int r = N.ChangeDisplaySettingsEx(gdiName, ref dm, IntPtr.Zero, 0x1 /*CDS_UPDATEREGISTRY*/, IntPtr.Zero);
        return r == 0 ? null : "answered " + r + " (0 is success)";
    }

    // Pure: the size the drill puts the TV in: 1024x768, the mode Windows chose on 2026-12-10, when
    // the TV lists it and it is not the wanted one; else the first listed size that is not wanted;
    // else Size.Empty.
    public static Size DrillSize(Size[] listed, Size wanted) {
        var fault = new Size(1024, 768);
        if (wanted != fault && listed.Contains(fault)) return fault;
        return listed.FirstOrDefault(s => s != wanted);
    }

    static Size[] Listed(string gdiName) {
        var sizes = new List<Size>();
        for (int i = 0; ; i++) {
            var m = new N.DEVMODE(); m.Size = (short)Marshal.SizeOf(typeof(N.DEVMODE));
            if (!N.EnumDisplaySettings(gdiName, i, ref m)) break;
            var s = new Size(m.PelsWidth, m.PelsHeight);
            if (!sizes.Contains(s)) sizes.Add(s);
        }
        return sizes.ToArray();
    }

    // `TvShell.exe tv-mode drill`: the fault itself, on this PC's real TV. Puts the TV in another
    // mode, as a new monitor layout did, and gives the running helper 15 seconds to put back the
    // one tv.cfg wants. 0: the helper did. 1: it did not (the drill then puts it back itself).
    // 3, 4, 5: nothing was drilled - the TV is not in the wanted mode to begin with, tv.cfg wants
    // no mode or no TV is found, or Windows refused the fault. 6: no helper is running to undo it, so
    // nothing was changed. The TV flickers; run it from the deploy.
    static int Drill(string helperMutex) {
        if (!TrayHelper.Running(helperMutex)) { Console.WriteLine("no tray helper is running to undo it: nothing drilled"); return TrayHelper.NoHelper; }
        var tv = TvDisplay.Find();
        if (Wanted.IsEmpty || tv == null) { Console.WriteLine("tv.cfg wants no mode, or no TV is found: nothing to drill"); return 4; }
        if (tv.Bounds.Size != Wanted) { Console.WriteLine("the TV is at " + Text(tv.Bounds.Size) + ", not the wanted " + Text(Wanted) + ": nothing to drill"); return 3; }
        var keep = Wanted;
        var fault = DrillSize(Listed(tv.DeviceName), keep);
        if (fault.IsEmpty) { Console.WriteLine("the TV lists no other mode: nothing to drill"); return 4; }
        var others = Screen.AllScreens.Where(s => s.DeviceName != tv.DeviceName).Select(s => s.Bounds).ToArray();
        var home = tv.Bounds.Location;
        Cfg.Log("drill: setting the TV (" + tv.DeviceName + ") to " + Text(fault) + "; the running helper has 15 s to put back " + Text(keep));
        Wanted = fault;
        string how;
        string problem = Apply(tv.DeviceName, Place(tv.Bounds, others, fault), out how);
        Wanted = keep;
        if (problem != null) { Cfg.Warn("drill: could not set the TV to " + Text(fault) + ": " + problem); Console.WriteLine("could not set the TV to " + Text(fault) + ": " + problem); return 5; }
        var started = DateTime.Now;
        while ((DateTime.Now - started).TotalSeconds < 15) {
            Thread.Sleep(250);
            if (SizeNow(tv.DeviceName) != keep) continue;
            var took = (DateTime.Now - started).TotalSeconds.ToString("0.0", System.Globalization.CultureInfo.InvariantCulture);
            Cfg.Log("drill: the helper put the TV back to " + Text(keep) + " after " + took + " s");
            Console.WriteLine("the helper put the TV back to " + Text(keep) + " after " + took + " s");
            return 0;
        }
        problem = Apply(tv.DeviceName, home, out how);
        Cfg.Error("drill: the helper did not put the TV back to " + Text(keep) + " within 15 s; the drill put it back itself" + (problem == null ? "" : ", which failed: " + problem));
        Console.WriteLine("the helper did not put the TV back to " + Text(keep) + " within 15 s");
        return 1;
    }

    // `TvShell.exe tv-mode plan <wanted WxH|-> <current WxH>`: exits 1 when Plan would change the
    // TV, 0 when not. `tv-mode place <wanted WxH> <tv x,y,w,h> [<other x,y,w,h> ...]`: prints
    // Place as x,y and exits 0. `tv-mode parse <text>`: prints Parse as WxH, or "-" for none, and
    // exits 0. `tv-mode check`: this PC's TV, read only, against the tv.cfg beside the exe; prints
    // both and exits 0 when they agree or no mode is wanted, 3 when they differ, 4 with no TV.
    // `tv-mode drill-size <wanted WxH> [<listed WxH> ...]`: prints DrillSize as WxH, or "-".
    // `tv-mode alone-first <now WxH> [<listed WxH> ...]`: exits 1 when TvAloneFirst would change
    // the TV alone first, 0 when the whole layout goes first.
    // `tv-mode drill [<mutex>]`: see Drill; the tests name a mutex of their own in place of the
    // tray helper's. Bad arguments exit 254.
    public static int Cli(string[] args) {
        if ((args.Length == 2 || args.Length == 3) && args[1] == "drill") return Drill(args.Length == 3 ? args[2] : TrayHelper.MutexName);
        if (args.Length >= 3 && args[1] == "alone-first") {
            var now = Parse(args[2]);
            var listed = args.Skip(3).Select(Parse).ToArray();
            if (now.IsEmpty || listed.Any(l => l.IsEmpty)) return 254;
            return TvAloneFirst(now, listed) ? 1 : 0;
        }
        if (args.Length >= 3 && args[1] == "drill-size") {
            var wanted = Parse(args[2]);
            var listed = args.Skip(3).Select(Parse).ToArray();
            if (wanted.IsEmpty || listed.Any(l => l.IsEmpty)) return 254;
            var pick = DrillSize(listed, wanted);
            Console.WriteLine(pick.IsEmpty ? "-" : Text(pick));
            return 0;
        }
        if (args.Length == 2 && args[1] == "check") {
            var tv = TvDisplay.Find();
            Console.WriteLine("tv " + (tv == null ? "-" : tv.DeviceName + " " + Text(tv.Bounds.Size)) + " wanted " + (Wanted.IsEmpty ? "-" : Text(Wanted)));
            if (Wanted.IsEmpty) return 0;
            if (tv == null) return 4;
            return Plan(tv.Bounds.Size, Wanted) ? 3 : 0;
        }
        if (args.Length == 3 && args[1] == "parse") {
            var s = Parse(args[2]);
            Console.WriteLine(s.IsEmpty ? "-" : Text(s));
            return 0;
        }
        try {
            if (args.Length == 4 && args[1] == "plan") {
                var wanted = args[2] == "-" ? Size.Empty : Parse(args[2]);
                var current = Parse(args[3]);
                if ((args[2] != "-" && wanted.IsEmpty) || current.IsEmpty) return 254;
                return Plan(current, wanted) ? 1 : 0;
            }
            if (args.Length >= 4 && args[1] == "place") {
                var wanted = Parse(args[2]);
                if (wanted.IsEmpty) return 254;
                var rects = args.Skip(3).Select(a => {
                    var n = a.Split(',').Select(int.Parse).ToArray();
                    if (n.Length != 4) throw new FormatException(a);
                    return new Rectangle(n[0], n[1], n[2], n[3]);
                }).ToArray();
                var p = Place(rects[0], rects.Skip(1).ToArray(), wanted);
                Console.WriteLine(p.X + "," + p.Y);
                return 0;
            }
        } catch (FormatException) { return 254; } catch (OverflowException) { return 254; }
        return 254;
    }
}

// The desk display is the primary one: the taskbar, the sign-in screen and every new window open
// on the primary display, and the TV cannot be seen from the desk. Windows keeps one layout per
// set of monitors, and the TV is a different monitor to it depending on whether it was on at
// boot (it then reports its own identity rather than its adapter's), so a layout with the TV as
// primary can come back on any boot. The helper then makes the other display primary, with the
// TV to its right - but only when nothing is guessed: tv.cfg names the TV, exactly two displays
// are connected, exactly one of them is the TV, and the TV is the primary one.
static class DeskPrimary {
    static readonly List<DateTime> switched = new List<DateTime>();
    static bool gaveUp;
    const int MaxSwitches = 3;          // within Window; more than that and something else is
    const int WindowMinutes = 10;       // setting it back, which the helper does not fight

    // Pure choice: the index of the display to make primary, or -1 to leave the displays alone.
    public static int Plan(string[] ids, bool[] primary, string[] wanted) {
        if (wanted.Length == 0 || ids.Length != 2) return -1;
        bool tv0 = TvDisplay.Matches(ids[0], wanted), tv1 = TvDisplay.Matches(ids[1], wanted);
        if (tv0 == tv1) return -1;
        int tv = tv0 ? 0 : 1;
        return primary[tv] && !primary[1 - tv] ? 1 - tv : -1;
    }

    static int PlanNow(out Screen[] all, out string[] ids) {
        all = Screen.AllScreens;
        ids = all.Select(s => N.MonitorId(s.DeviceName)).ToArray();
        return Plan(ids, all.Select(s => s.Primary).ToArray(), TvDisplay.Wanted);
    }

    // Makes the desk display primary when Plan says so. 0: nothing to do, 2: switched, 1: could not.
    public static int Ensure() {
        Screen[] all; string[] ids;
        int desk = PlanNow(out all, out ids);
        if (desk < 0) { gaveUp = false; return 0; }
        switched.RemoveAll(t => (DateTime.Now - t).TotalMinutes > WindowMinutes);
        if (switched.Count >= MaxSwitches) {
            if (!gaveUp) Cfg.Error("the TV is the primary display again after the helper made the desk primary " + MaxSwitches + " times in " + WindowMinutes + " minutes; something else keeps setting it back, so the displays are left alone: " + TvDisplay.List());
            gaveUp = true;
            return 1;
        }
        switched.Add(DateTime.Now);
        Cfg.Warn("the TV is the primary display (" + TvDisplay.List() + ") -> making " + all[desk].DeviceName + " primary");
        string problem = Apply(all[desk].DeviceName, all[1 - desk].DeviceName);
        if (problem != null) { Cfg.Error("could not make the desk display primary: " + problem); return 1; }
        Cfg.Log("the desk display " + all[desk].DeviceName + " is primary, the TV is to its right");
        return 2;
    }

    // The layout as Windows' display-configuration API holds it: the primary display is the one
    // at 0,0, so the desk goes there and the TV to its right, in one change. null when it took.
    //
    // Not ChangeDisplaySettingsEx: Windows can start the plasma in a mode (852x480) that is not in
    // its own mode list, and that API then answers "bad mode" (-2) to any change that names the
    // TV, even one that moves nothing. SetDisplayConfig is asked to keep every mode as it is first,
    // and only when that is refused to pick the nearest ones (SDC_ALLOW_CHANGES); a TV whose
    // resolution changed that way is a WARN.
    //
    // The two arrays are read as bytes at the documented offsets rather than as structs:
    // DISPLAYCONFIG_MODE_INFO is 64 bytes - infoType at 0 (1 = a source, i.e. a desktop area),
    // id at 4, adapterId at 8, then for a source: width 16, height 20, position x 28, y 32.
    internal const int PathSize = 72, ModeSize = 64;
    static string Apply(string desk, string tv) {
        uint np, nm; byte[] paths, modes;
        string problem = Query(out np, out paths, out nm, out modes);
        if (problem != null) return problem;
        int deskAt = SourceMode(modes, nm, desk), tvAt = SourceMode(modes, nm, tv);
        if (deskAt < 0 || tvAt < 0) return "the display configuration does not list " + (deskAt < 0 ? desk : tv);
        int deskWidth = (int)BitConverter.ToUInt32(modes, deskAt + 16);
        string tvSize = Size(modes, tvAt);
        BitConverter.GetBytes(0).CopyTo(modes, deskAt + 28); BitConverter.GetBytes(0).CopyTo(modes, deskAt + 32);
        BitConverter.GetBytes(deskWidth).CopyTo(modes, tvAt + 28); BitConverter.GetBytes(0).CopyTo(modes, tvAt + 32);
        const uint UseSupplied = 0x20, ApplyNow = 0x80, SaveToDatabase = 0x200, AllowChanges = 0x400;
        int exact = N.SetDisplayConfig(np, paths, nm, modes, UseSupplied | ApplyNow | SaveToDatabase);
        if (exact != 0) {
            int r = N.SetDisplayConfig(np, paths, nm, modes, UseSupplied | ApplyNow | SaveToDatabase | AllowChanges);
            if (r != 0) return "SetDisplayConfig answered " + exact + ", then " + r + " when allowed to adjust the modes (0 is success)";
        }
        // Windows saying yes is not the display being there: read it back.
        problem = Query(out np, out paths, out nm, out modes);
        if (problem != null) return "the change was accepted but cannot be read back: " + problem;
        deskAt = SourceMode(modes, nm, desk); tvAt = SourceMode(modes, nm, tv);
        if (deskAt < 0 || !AtOrigin(modes, deskAt)) return "Windows accepted the change but " + desk + " is not at 0,0";
        if (tvAt >= 0 && Size(modes, tvAt) != tvSize)
            Cfg.Warn("Windows could not keep the mode of " + tv + " (SetDisplayConfig answered " + exact + "): it was " + tvSize + " and is now " + Size(modes, tvAt));
        return null;
    }
    static string Size(byte[] modes, int at) { return BitConverter.ToUInt32(modes, at + 16) + "x" + BitConverter.ToUInt32(modes, at + 20); }
    static bool AtOrigin(byte[] modes, int at) { return BitConverter.ToInt32(modes, at + 28) == 0 && BitConverter.ToInt32(modes, at + 32) == 0; }
    // Whether a display output is the primary one right now, asked of Windows afresh.
    static bool IsPrimary(string gdiName) {
        uint np, nm; byte[] paths, modes;
        if (Query(out np, out paths, out nm, out modes) != null) return false;
        int at = SourceMode(modes, nm, gdiName);
        return at >= 0 && AtOrigin(modes, at);
    }

    // `TvShell.exe desk-primary drill`: the fault itself, on this PC's real displays. Makes the
    // TV the primary display, as a bad boot does, and gives the running helper 15 seconds to
    // undo it. 0: the helper did. 1: it did not (the drill then puts the desk back itself).
    // 3, 4, 5: nothing was drilled - the TV is already primary, tv.cfg names no TV among exactly
    // two displays, or Windows refused the fault. 6: no helper is running to undo it, so nothing
    // was changed. Both displays flicker; run it from the deploy.
    static int Drill(string helperMutex) {
        if (!TrayHelper.Running(helperMutex)) { Console.WriteLine("no tray helper is running to undo it: nothing drilled"); return TrayHelper.NoHelper; }
        Screen[] all; string[] ids;
        if (PlanNow(out all, out ids) >= 0) { Console.WriteLine("the TV is already the primary display: nothing to drill"); return 3; }
        int tv = TvDisplay.Wanted.Length > 0 && all.Length == 2 ? TvDisplay.Pick(ids, all.Select(s => s.Primary).ToArray(), TvDisplay.Wanted) : -1;
        if (tv < 0) { Console.WriteLine("tv.cfg names no TV among exactly two displays: nothing to drill"); return 4; }
        string desk = all[1 - tv].DeviceName, tvName = all[tv].DeviceName;
        Cfg.Log("drill: making the TV (" + tvName + ") the primary display; the running helper has 15 s to undo it");
        string problem = Apply(tvName, desk);
        if (problem != null) { Cfg.Warn("drill: could not make the TV primary: " + problem); Console.WriteLine("could not make the TV primary: " + problem); return 5; }
        var started = DateTime.Now;
        while ((DateTime.Now - started).TotalSeconds < 15) {
            Thread.Sleep(250);
            if (!IsPrimary(desk)) continue;
            var took = (DateTime.Now - started).TotalSeconds.ToString("0.0");
            Cfg.Log("drill: the helper made the desk primary again after " + took + " s");
            Console.WriteLine("the helper made the desk primary again after " + took + " s");
            return 0;
        }
        problem = Apply(desk, tvName);
        Cfg.Error("drill: the helper did not make the desk display primary within 15 s; the drill put it back itself" + (problem == null ? "" : ", which failed: " + problem));
        Console.WriteLine("the helper did not make the desk primary within 15 s");
        return 1;
    }

    internal static string Query(out uint np, out byte[] paths, out uint nm, out byte[] modes) {
        paths = modes = new byte[0]; np = nm = 0;
        const uint OnlyActivePaths = 2;
        int r = N.GetDisplayConfigBufferSizes(OnlyActivePaths, out np, out nm);
        if (r != 0) return "GetDisplayConfigBufferSizes answered " + r;
        paths = new byte[np * PathSize]; modes = new byte[nm * ModeSize];
        r = N.QueryDisplayConfig(OnlyActivePaths, ref np, paths, ref nm, modes, IntPtr.Zero);
        return r == 0 ? null : "QueryDisplayConfig answered " + r;
    }

    // The byte offset of the source mode whose desktop area is the display output `gdiName`
    // (\\.\DISPLAY1), or -1. DISPLAYCONFIG_SOURCE_DEVICE_NAME is 84 bytes: type (1) at 0, size
    // at 4, adapterId at 8, id at 16, then the name as 32 UTF-16 characters at 20.
    internal static int SourceMode(byte[] modes, uint count, string gdiName) {
        for (int i = 0; i < count; i++) {
            int o = i * ModeSize;
            if (BitConverter.ToUInt32(modes, o) != 1) continue;
            var packet = new byte[84];
            BitConverter.GetBytes(1u).CopyTo(packet, 0); BitConverter.GetBytes(84u).CopyTo(packet, 4);
            Array.Copy(modes, o + 8, packet, 8, 8); Array.Copy(modes, o + 4, packet, 16, 4);
            if (N.DisplayConfigGetDeviceInfo(packet) != 0) continue;
            var name = Encoding.Unicode.GetString(packet, 20, 64);
            int end = name.IndexOf('\0');
            if (string.Equals(end < 0 ? name : name.Substring(0, end), gdiName, StringComparison.OrdinalIgnoreCase)) return o;
        }
        return -1;
    }

    // `TvShell.exe plan-primary <wanted,codes|-> <id>[*] ...` (a trailing * marks the primary):
    // exits with Plan's index, or 255 for "leave them alone". Lets the tests exercise Plan
    // without displays.
    public static int PlanCli(string[] args) {
        if (args.Length < 2) return 254;
        var wanted = args[1] == "-" ? new string[0] : args[1].Split(',');
        var rest = args.Skip(2).ToArray();
        int r = Plan(rest.Select(a => a.TrimEnd('*')).ToArray(), rest.Select(a => a.EndsWith("*")).ToArray(), wanted);
        return r < 0 ? 255 : r;
    }

    // `TvShell.exe desk-primary check`: this PC's displays, read only. Prints them and exits 0
    // when the desk is primary (or there is nothing to decide), 3 when the TV is.
    // `TvShell.exe desk-primary`: Ensure's answer (0 nothing to do, 2 switched, 1 could not).
    // `TvShell.exe desk-primary drill [<mutex>]`: see Drill; the tests name a mutex of their own
    // in place of the tray helper's. Anything else exits 254.
    public static int Cli(string[] args) {
        if ((args.Length == 2 || args.Length == 3) && args[1] == "drill") return Drill(args.Length == 3 ? args[2] : TrayHelper.MutexName);
        if (args.Length > 2 || (args.Length == 2 && args[1] != "check")) return 254;
        Console.WriteLine(TvDisplay.List());
        if (args.Length == 2) { Screen[] all; string[] ids; return PlanNow(out all, out ids) >= 0 ? 3 : 0; }
        return Ensure();
    }
}

// The controller's buttons as keys, for the BackWhenTV app, which only understands a
// keyboard. The helper already reads the controller, so it presses the keys itself, and only
// while that app's window has focus; the app's Steam tile keeps Steam's default layout, which
// sends no keys, so no press lands twice.
static class PadKeys {
    public const int Up = 1, Down = 2, Left = 4, Right = 8, A = 16, B = 32, Minus = 64;

    // The logical buttons held in a Switch Pro report, or -1 for a report it does not know.
    // Labels are Nintendo's: A is the right face button, B the bottom one.
    public static int Buttons(byte[] rep) {
        int b = 0;
        if (rep.Length >= 6 && rep[0] == 0x30) {   // full report: right, shared, left button bytes
            if ((rep[3] & 0x08) != 0) b |= A;
            if ((rep[3] & 0x04) != 0) b |= B;
            if ((rep[4] & 0x01) != 0) b |= Minus;
            if ((rep[5] & 0x02) != 0) b |= Up;
            if ((rep[5] & 0x01) != 0) b |= Down;
            if ((rep[5] & 0x08) != 0) b |= Left;
            if ((rep[5] & 0x04) != 0) b |= Right;
            return b;
        }
        if (rep.Length >= 4 && rep[0] == 0x3F) {   // simple report: face buttons, shared, hat 0-7 (8 = centred)
            if ((rep[1] & 0x02) != 0) b |= A;
            if ((rep[1] & 0x01) != 0) b |= B;
            if ((rep[2] & 0x01) != 0) b |= Minus;
            int hat = rep[3];
            if (hat == 7 || hat == 0 || hat == 1) b |= Up;
            if (hat == 1 || hat == 2 || hat == 3) b |= Right;
            if (hat == 3 || hat == 4 || hat == 5) b |= Down;
            if (hat == 5 || hat == 6 || hat == 7) b |= Left;
            return b;
        }
        return -1;
    }

    // The key presses for newly pressed buttons, each a virtual-key list pressed together:
    // the D-pad is the arrows, A is Enter, B is the app's back key (Esc unless it has another),
    // and Minus closes the app (Alt+F4).
    public static List<byte[]> Keys(int pressed, byte back = 0x1B) {
        var keys = new List<byte[]>();
        if ((pressed & Up) != 0) keys.Add(new byte[] { 0x26 });
        if ((pressed & Down) != 0) keys.Add(new byte[] { 0x28 });
        if ((pressed & Left) != 0) keys.Add(new byte[] { 0x25 });
        if ((pressed & Right) != 0) keys.Add(new byte[] { 0x27 });
        if ((pressed & A) != 0) keys.Add(new byte[] { 0x0D });
        if ((pressed & B) != 0) keys.Add(new byte[] { back });
        if ((pressed & Minus) != 0) keys.Add(new byte[] { 0x12, 0x73 });
        return keys;
    }

    // `scan`: each key's scan code, when the window needs them, and the combination held 60 ms. Steam's
    // does: on 2026-12-25 Ctrl+1 without them, sent twice with Big Picture in focus, opened no menu.
    public static void Press(byte[] combo, byte[] scan = null) {
        for (int i = 0; i < combo.Length; i++) N.keybd_event(combo[i], scan == null ? (byte)0 : scan[i], 0, UIntPtr.Zero);
        if (scan != null) Thread.Sleep(60);
        for (int i = combo.Length - 1; i >= 0; i--) N.keybd_event(combo[i], scan == null ? (byte)0 : scan[i], 2 /*KEYEVENTF_KEYUP*/, UIntPtr.Zero);
    }

    // `TvShell.exe pad-keys <hex report> [<back key, hex>]`: prints Buttons and the keys for them (as if all were
    // newly pressed), and exits 0, or 2 for a report it does not know. Lets the tests run without a pad.
    public static int Cli(string[] args) {
        if (args.Length < 2) return 254;
        var hex = args[1];
        var rep = new byte[hex.Length / 2];
        for (int i = 0; i < rep.Length; i++) rep[i] = Convert.ToByte(hex.Substring(i * 2, 2), 16);
        int b = Buttons(rep);
        if (b < 0) { Console.WriteLine("unknown"); return 2; }
        Console.WriteLine(b + " " + string.Join(" ", (args.Length > 2 ? Keys(b, Convert.ToByte(args[2], 16)) : Keys(b)).Select(c => string.Join("+", c.Select(v => v.ToString("X2"))))));
        return 0;
    }
}

// The keyboard belongs to the desk display. A physical key pressed while focus is on the TV
// sends focus back to the desk, and the key itself is held back so it never reaches Kodi,
// YouTube or the game. Classify decides that per key, apart from where focus is.
static class DeskKeys {
    public const int Ignore = 0;   // not the person at the desk, or global: leave it and focus alone
    public const int Pass = 1;     // go back to the desk, and let the key through (a modifier)
    public const int Hold = 2;     // go back to the desk, and drop the key (it would type on the TV)

    public static int Classify(uint vk, uint flags) {
        // Injected keys come from software, notably Steam Input turning the controller into
        // keys for the app on the TV. Only a real keyboard means "the person is at the desk".
        if ((flags & 0x10 /*LLKHF_INJECTED*/) != 0 || (flags & 0x02 /*LLKHF_LOWER_IL_INJECTED*/) != 0) return Ignore;
        // Browser, volume and media keys act system-wide; holding one back would break the
        // volume keys while watching TV.
        if (vk >= 0xA6 && vk <= 0xB7) return Ignore;
        // Shift, Ctrl, Alt, Win, PrintScreen: dropping one would break the shortcut it starts.
        if ((vk >= 0x10 && vk <= 0x12) || (vk >= 0xA0 && vk <= 0xA5) || vk == 0x5B || vk == 0x5C || vk == 0x2C) return Pass;
        return Hold;
    }

    // `TvShell.exe desk-key <vk> <flags>` (decimal): exits with Classify's answer, 254 on bad
    // arguments. Lets the tests exercise Classify without a keyboard.
    public static int Cli(string[] args) {
        uint vk, flags;
        if (args.Length != 3 || !uint.TryParse(args[1], out vk) || !uint.TryParse(args[2], out flags)) return 254;
        return Classify(vk, flags);
    }

    // Pure: may focus go back to the remembered desk window, whose rectangle is `win`? Not when
    // it is on the TV now. Ctrl+Alt+T moving the game to the desk made it the remembered desk
    // window, and moving it back left it so: on 2026-12-11 every key then "returned" focus to
    // the game on the TV, each held back, Ctrl+Alt+T too, with the cursor clipped to the TV by
    // the game and no key able to get it out. An empty `tv` (no TV found) refuses nothing.
    public static bool ReturnTo(Rectangle win, Rectangle tv) {
        if (tv.IsEmpty) return true;
        return !tv.Contains(new Point(win.X + win.Width / 2, win.Y + win.Height / 2));
    }

    // `TvShell.exe desk-return <x> <y> <w> <h> <tv x> <tv y> <tv w> <tv h>`: exits 1 when
    // ReturnTo allows the window, 0 when not, 254 on bad arguments.
    public static int ReturnCli(string[] args) {
        if (args.Length != 9) return 254;
        var n = new int[8];
        for (int i = 0; i < 8; i++) if (!int.TryParse(args[i + 1], out n[i])) return 254;
        if (n[2] < 0 || n[3] < 0 || n[6] < 0 || n[7] < 0) return 254;
        return ReturnTo(new Rectangle(n[0], n[1], n[2], n[3]), new Rectangle(n[4], n[5], n[6], n[7])) ? 1 : 0;
    }
}

// Whether a Switch Pro controller report is a fresh press. Steam switches the controller between
// full reports (0x30) and simple ones (0x3F) as focus moves, and the two lay buttons out
// differently, so a report is only ever compared with the previous one of the same kind: a mode
// switch is a new baseline, not a press. Without that, every focus change Steam answered with a
// mode switch read as a press, and focus bounced between the desk and the TV.
// Steam's window in front of the game or TV app with nothing on it. Closing Steam's menu, or
// a second tile ending, leaves Big Picture focused and black over what was running; its
// "Resume" does not bring that back, and the controller is never taken from a focused Steam
// window (that would fight the menu while it is in use). So the screen is read: a Steam
// window that has shown nothing but black for a couple of seconds is not a menu in use.
static class BlankSteam {
    const int Cols = 32, Rows = 18, Black = 8;
    public const double Seconds = 2;

    // Pure: give the screen back to what is running on the TV?
    public static bool Plan(bool running, bool steamInFront, bool dark, double seconds) {
        return running && steamInFront && dark && seconds >= Seconds;
    }
    // Pure: every sampled pixel (0xRRGGBB) is black. No sample is not black: nothing was read.
    public static bool Dark(int[] rgb) {
        if (rgb.Length == 0) return false;
        foreach (int c in rgb)
            if (((c >> 16) & 255) > Black || ((c >> 8) & 255) > Black || (c & 255) > Black) return false;
        return true;
    }
    // A grid of pixels from the TV, without the bottom strip: Steam keeps its button hints there
    // on the black screen too.
    public static int[] Sample(Rectangle tv) {
        int w = tv.Width, h = tv.Height - tv.Height / 8;
        var px = new List<int>();
        try {
            using (var b = new Bitmap(w, h)) {
                using (var g = Graphics.FromImage(b)) g.CopyFromScreen(tv.X, tv.Y, 0, 0, b.Size);
                for (int y = 0; y < Rows; y++)
                    for (int x = 0; x < Cols; x++)
                        px.Add(b.GetPixel((2 * x + 1) * w / (2 * Cols), (2 * y + 1) * h / (2 * Rows)).ToArgb() & 0xFFFFFF);
            }
        } catch (Exception) { return new int[0]; }   // a locked or secure desktop cannot be read
        return px.ToArray();
    }
    // blank-steam <running 0|1> <steam in front 0|1> <seconds> <rrggbb>... -> 1 give it back, 0 leave it
    // blank-steam sample <x> <y> <w> <h> -> 0 with every pixel of that screen area black, 3 with
    // something on it, 4 when the screen could not be read
    public static int Cli(string[] args) {
        if (args.Length == 6 && args[1] == "sample") {
            int[] r;
            try { r = args.Skip(2).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
            var px = Sample(new Rectangle(r[0], r[1], r[2], r[3]));
            return px.Length == 0 ? 4 : Dark(px) ? 0 : 3;
        }
        if (args.Length < 4) return 254;
        double seconds;
        if (!double.TryParse(args[3], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out seconds)) return 254;
        int[] rgb;
        try { rgb = args.Skip(4).Select(a => Convert.ToInt32(a, 16)).ToArray(); } catch (Exception) { return 254; }
        return Plan(args[1] == "1", args[2] == "1", Dark(rgb), seconds) ? 1 : 0;
    }
}

// Focus on the TV but on a window another of ours covers (Kodi behind the game): every press
// goes to a window nobody can see. Hand focus to the one on top. Only between the game and the
// TV apps: never away from or onto Steam's windows, whose menu the Home button opens over them.
// A focus that has only just moved is a choice in progress, not a stuck one: Steam's overlay
// switching from the game to Kodi focuses Kodi a moment before Kodi rises over the game, and the
// A press that picked it, read in that moment, handed focus back to the game. The game then sat
// on top with the overlay frozen while the controller went nowhere. So a fresh focus is kept and
// its window raised; only a focus that has sat behind the other window is moved to it.
static class Uncovered {
    public enum Act { Leave = 0, FocusTop = 1, RaiseFocused = 2 }
    // Pure. `top`: the window showing at the TV's centre. `fresh`: focus moved in the last
    // moments, or the move has not been reported yet.
    public static Act Plan(IntPtr top, IntPtr fg, IntPtr game, IntPtr app, bool fresh) {
        if (top == IntPtr.Zero || top == fg) return Act.Leave;
        if (!((top == game || top == app) && (fg == game || fg == app))) return Act.Leave;
        return fresh ? Act.RaiseFocused : Act.FocusTop;
    }
    // `TvShell.exe uncovered <top> <focused> <game> <app> [<fresh 0|1>]`: exits with the Act
    // (0 leave, 1 focus the top window, 2 raise the focused one), 254 on bad arguments. 0 is no
    // window; `fresh` defaults to 0.
    public static int Cli(string[] args) {
        if (args.Length != 5 && args.Length != 6) return 254;
        bool fresh = false;
        if (args.Length == 6) {
            if (args[5] == "1") fresh = true;
            else if (args[5] != "0") return 254;
        }
        long[] w;
        try { w = args.Skip(1).Take(4).Select(long.Parse).ToArray(); } catch (Exception) { return 254; }
        return (int)Plan(new IntPtr(w[0]), new IntPtr(w[1]), new IntPtr(w[2]), new IntPtr(w[3]), fresh);
    }
}

// Home opens Steam's menu in the most recently started tile that still runs, not in the focused
// window: Steam's own log shows every menu going to the game's overlay from the moment its tile
// started, even with Kodi focused in front of it (20:21-20:50 and 22:06-23:11 on 2026-11-26, and
// to Kodi's again once the game had closed). With Kodi in front, the menu opened in the game behind
// it: unseen, it took every press (only its sounds came through), and the couch was stuck.
// So Home with the game's tile running and something else in front on the TV raises the game,
// without activating it: Steam's menu then shows, and Steam takes focus for it itself.
static class SteamMenu {
    // Where Steam opens its menu cannot be predicted. On 2026-11-28 20:51 it opened in the game,
    // the newest tile, behind a Kodi in front; on 2026-11-29 11:31, after Live TV had been chosen in
    // that menu, it opened in Kodi, and the helper, sure it was the game, focused the game: the
    // menu showed with nothing reaching it. So after Home the helper reads Steam's own answer,
    // the overlay webhelper.txt says it showed, and gives focus to the app that overlay serves.

    static readonly System.Text.RegularExpressions.Regex Shown =
        new System.Text.RegularExpressions.Regex(@"gamepadoverlay_uid(\d+)-'SP Overlay': WasHidden ([01])");
    static readonly System.Text.RegularExpressions.Regex TargetArg =
        new System.Text.RegularExpressions.Regex(@"(?:^|\s)-pid\s+(\d+)");

    // Steam's menu is a view inside an overlay ("MainMenu_uid45" in the overlay Steam calls popup
    // 45), and while that overlay stays shown only the view's line is written: on 2026-12-11 the
    // game's overlay stayed shown from 16:39:36 to 16:51:30, Home over BackWhenTV at 16:40:10 wrote
    // only "MainMenu_uid45 ... WasHidden 0", and the menu opened in the game behind BackWhenTV unseen.
    static readonly System.Text.RegularExpressions.Regex ViewShown =
        new System.Text.RegularExpressions.Regex(@"(?:MainMenu|QuickAccess)_uid(\d+)-'[^']*': WasHidden ([01])");
    static readonly System.Text.RegularExpressions.Regex ViewCreated =
        new System.Text.RegularExpressions.Regex(@"CreatingViewPopup \d+ name:(?:MainMenu|QuickAccess)_uid(\d+) browser:(\d+)");
    static readonly System.Text.RegularExpressions.Regex OverlayCreated =
        new System.Text.RegularExpressions.Regex(@"CreatingPopup name:gamepadoverlay_uid(\d+) browser:(\d+)");

    // Pure: the part of Steam's webhelper.txt its current run wrote. Steam appends each run to one
    // log and numbers its popups and browsers afresh, so an earlier run's lines name other things.
    public static string ThisRun(string whole) {
        int start = (whole ?? "").LastIndexOf("Startup - webhelper launched", StringComparison.Ordinal);
        return start < 0 ? whole ?? "" : whole.Substring(start);
    }

    // Pure: the overlay process each menu view's popup number belongs to, by the browser Steam
    // created both in (`whole`, Steam's webhelper.txt from its start). Big Picture's own menu
    // is in a browser no overlay has, so it is not in the map. This run only: on 2026-12-27 17:13
    // Big Picture's menu, popup 24, was taken for that of an overlay of 2026-12-16, so the helper
    // never saw it open over Tubi and never gave the TV back.
    public static Dictionary<string, int> MenuOverlays(string whole) {
        whole = ThisRun(whole);
        var byBrowser = new Dictionary<string, int>();
        foreach (System.Text.RegularExpressions.Match m in OverlayCreated.Matches(whole ?? ""))
            byBrowser[m.Groups[2].Value] = int.Parse(m.Groups[1].Value);
        var map = new Dictionary<string, int>();
        foreach (System.Text.RegularExpressions.Match m in ViewCreated.Matches(whole ?? "")) {
            int overlay;
            if (byBrowser.TryGetValue(m.Groups[2].Value, out overlay)) map[m.Groups[1].Value] = overlay;
        }
        return map;
    }

    // Pure: the overlay process `text` (Steam's webhelper.txt written since the press) last
    // showed, or 0 when its last overlay line hid one or there is none. A menu view's line counts
    // for its overlay, found in `whole` (the log from Steam's start; `text` itself when null);
    // a view of no overlay (Big Picture's own menu) says nothing.
    public static int ShownOverlay(string text, string whole = null) {
        text = text ?? "";
        var lines = new List<Tuple<int, int, bool>>();   // position, overlay, shown
        foreach (System.Text.RegularExpressions.Match m in Shown.Matches(text))
            lines.Add(Tuple.Create(m.Index, int.Parse(m.Groups[1].Value), m.Groups[2].Value == "0"));
        var views = ViewShown.Matches(text);
        if (views.Count > 0) {
            var map = MenuOverlays(whole ?? text);
            foreach (System.Text.RegularExpressions.Match m in views) {
                int overlay;
                if (map.TryGetValue(m.Groups[1].Value, out overlay)) lines.Add(Tuple.Create(m.Index, overlay, m.Groups[2].Value == "0"));
            }
        }
        if (lines.Count == 0) return 0;
        var last = lines.OrderBy(l => l.Item1).Last();
        return last.Item3 ? last.Item2 : 0;
    }

    // Pure: the app process a gameoverlayui command line draws over (`-pid <n>`), or 0.
    public static int OverlayTarget(string commandLine) {
        var m = TargetArg.Match(commandLine ?? "");
        int pid;
        return m.Success && int.TryParse(m.Groups[1].Value, out pid) ? pid : 0;
    }

    // Pure: whether `text` (the end of Steam's webhelper.txt) leaves overlay `overlay`'s menu
    // shown: its last line says WasHidden 0. Other overlays' lines say nothing about it.
    public static bool MenuOpen(string text, int overlay) {
        string last = null;
        foreach (System.Text.RegularExpressions.Match m in Shown.Matches(text ?? ""))
            if (m.Groups[1].Value == overlay.ToString()) last = m.Groups[2].Value;
        return last == "0";
    }

    // Steam's webhelper.txt, or null when Steam's install is not found.
    public static string SteamLog() {
        try {
            var dir = Microsoft.Win32.Registry.GetValue(@"HKEY_CURRENT_USER\Software\Valve\Steam", "SteamPath", null) as string;
            if (!string.IsNullOrEmpty(dir)) return Path.Combine(dir.Replace('/', '\\'), "logs", "webhelper.txt");
        } catch (Exception) { }
        return null;
    }

    // The overlay processes drawing over app `app` (gameoverlayui with `-pid <app>`), cached per
    // app: a press asks on every report, and listing command lines takes tens of milliseconds.
    // None found is asked again after ten seconds: a game started outside Steam has no overlay.
    static int overlaysOf = -1; static int[] overlays = new int[0]; static DateTime overlaysAt = DateTime.MinValue;
    static int[] OverlaysOf(int app) {
        if (app == overlaysOf && (overlays.Length > 0 || DateTime.Now - overlaysAt < TimeSpan.FromSeconds(10))) return overlays;
        overlaysAt = DateTime.Now;
        var found = new List<int>();
        try {
            using (var q = new System.Management.ManagementObjectSearcher("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name LIKE 'gameoverlayui%' OR CommandLine LIKE '%-pid " + app + "%'"))
                foreach (System.Management.ManagementObject o in q.Get())
                    if (OverlayTarget(o["CommandLine"] as string) == app) found.Add(Convert.ToInt32(o["ProcessId"]));
        } catch (Exception) { }
        overlaysOf = app; overlays = found.ToArray();
        return overlays;
    }

    // Whether Steam's menu is open in app `app` now, by the last 256 KB of Steam's log (`log`, null
    // for Steam's own). On 2026-12-09 22:25 Ctrl+Alt+T moved the game to the desk with Steam's menu
    // open in it: the menu stayed on the TV, every press went to Kodi, and nothing could close it.
    public static bool OpenFor(int app, string log = null) { return OpenOverlay(app, log) != 0; }

    // The overlay of app `app` that Steam's log leaves shown (MenuOpen), or 0.
    public static int OpenOverlay(int app, string log = null) {
        if (app <= 0) return 0;
        log = log ?? SteamLog();
        if (log == null) return 0;
        var mine = OverlaysOf(app);
        if (mine.Length == 0) return 0;
        string text;
        try {
            using (var s = new FileStream(log, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                s.Seek(Math.Max(0, s.Length - 256 * 1024), SeekOrigin.Begin);
                using (var r = new StreamReader(s)) text = r.ReadToEnd();
            }
        } catch (Exception) { return 0; }
        return mine.FirstOrDefault(o => MenuOpen(text, o));
    }

    // `TvShell.exe steam-menu-open <file> <overlay pid>`: exits 1 when the file leaves that
    // overlay's menu shown (MenuOpen), 0 when not, 254 on bad arguments or an unreadable file.
    public static int OpenCli(string[] args) {
        int overlay; string text;
        if (args.Length != 3 || !int.TryParse(args[2], out overlay)) return 254;
        try { text = File.ReadAllText(args[1]); } catch (Exception) { return 254; }
        return MenuOpen(text, overlay) ? 1 : 0;
    }

    // `TvShell.exe steam-menu-open-for <log> <app pid>`: exits 1 when OpenFor finds Steam's menu
    // open in that app, 0 when not, 254 on bad arguments.
    public static int OpenForCli(string[] args) {
        int app;
        if (args.Length != 3 || !int.TryParse(args[2], out app)) return 254;
        return OpenFor(app, args[1]) ? 1 : 0;
    }

    // Home went down with focus on the TV: for two seconds, watch Steam's log (`log`, null for
    // Steam's own webhelper.txt) past `from` (-1: its length now) for the overlay it shows, and
    // focus that app's window on the TV when it is not focused already. Off the caller's thread
    // unless `wait`; traces what it found either way and returns that, or null when queued.
    // `offTvApp`, the game's pid when the game is on the desk: Steam opened its menu there on
    // 2026-12-09 22:23:31 with Kodi focused on the TV, and the menu took no press. So that app's
    // window is focused wherever it is.
    // `game`, the game's pid: when Steam writes nothing within the two seconds but leaves its UI
    // open in the game (OpenOverlay), the menu is there. On 2026-12-11 16:42 Home over YouTube
    // wrote nothing at all ten times over, with Steam's UI open in the game behind it since 16:39:36.
    // `tvApp`, the focused window when it is a TV app's, and `bigPicture`, Big Picture's: when Steam
    // showed no overlay and none draws over that app, its menu is in Big Picture, behind the app
    // (BigPictureMenu). With no game either, no overlay's line can come: 0.3 s is enough to wait.
    public static string Follow(Rectangle tv, string log = null, long from = -1, bool wait = false, int offTvApp = 0, int game = 0, IntPtr tvApp = default(IntPtr), IntPtr bigPicture = default(IntPtr)) {
        if (log == null) log = SteamLog();
        if (from < 0) { try { from = new FileInfo(log).Length; } catch (Exception) { from = -1; } }
        if (log == null || from < 0) { Trace.Write("home", "left: Steam's webhelper.txt not found"); return "left: Steam's webhelper.txt not found"; }
        Func<string> work = () => {
            string said;
            try {
                int overlay = 0; bool wrote = false, undrawn = false, inBigPicture = false;
                if (tvApp != IntPtr.Zero && bigPicture != IntPtr.Zero) {
                    uint pid; N.GetWindowThreadProcessId(tvApp, out pid);
                    undrawn = OverlaysOf((int)pid).Length == 0;
                }
                for (int i = 0; i < (undrawn && game == 0 ? 3 : 20) && overlay == 0; i++) {
                    Thread.Sleep(100);
                    using (var s = new FileStream(log, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                        if (s.Length <= from) continue;
                        s.Seek(from, SeekOrigin.Begin);
                        string since, whole = null;
                        using (var r = new StreamReader(s, System.Text.Encoding.UTF8, true, 4096, true)) since = r.ReadToEnd();
                        // A menu view's overlay is named only where Steam created it, at its start.
                        if (ViewShown.IsMatch(since)) {
                            s.Seek(0, SeekOrigin.Begin);
                            using (var r = new StreamReader(s)) whole = r.ReadToEnd();
                        }
                        overlay = ShownOverlay(since, whole);
                        wrote = Shown.IsMatch(since) || ViewShown.IsMatch(since);
                        // Steam can write Big Picture's menu as shown while the app still covers it.
                        inBigPicture = !Shown.IsMatch(since) && BigPictureMenu.State(since, whole) != BigPictureMenu.Unknown;
                    }
                }
                // Only when Steam wrote no overlay line at all: one that hid a menu (Home closing
                // Kodi's) is an answer, and the game's left-open UI is not where that press went.
                bool leftOpen = false;
                if (overlay == 0 && !wrote && game > 0) { overlay = OpenOverlay(game, log); leftOpen = overlay != 0; }
                if (leftOpen) Trace.Write("home", "Steam wrote nothing, but its UI is open in the game (overlay " + overlay + "): following that");
                int app = 0;
                if (overlay != 0) {
                    using (var q = new System.Management.ManagementObjectSearcher("SELECT CommandLine FROM Win32_Process WHERE ProcessId=" + overlay))
                        foreach (System.Management.ManagementObject o in q.Get()) app = OverlayTarget(o["CommandLine"] as string);
                }
                var windows = app == 0 ? new List<IntPtr>() : N.WindowsOf(p => p == (uint)app, t => t.Length > 0);
                var w = windows.FirstOrDefault(h => {
                    N.RECT r;
                    return N.GetWindowRect(h, out r) && tv.Contains((r.L + r.R) / 2, (r.T + r.B) / 2);
                });
                bool offTv = false;
                if (w == IntPtr.Zero && app != 0 && app == offTvApp) { w = windows.FirstOrDefault(); offTv = w != IntPtr.Zero; }
                if (overlay == 0 && undrawn && (!wrote || inBigPicture)) said = BigPictureMenu.Over(tvApp, bigPicture, log, from);
                else if (overlay == 0) said = "left: Steam showed no overlay within 2 s (a menu closing)";
                else if (w == IntPtr.Zero) said = "left: Steam's menu is in overlay " + overlay + " for pid " + app + ", which has no window " + (app == offTvApp ? "at all" : "on the TV");
                else if (N.GetForegroundWindow() == w) said = "left: Steam's menu is in " + TvView.Who(w, tv) + ", which has focus";
                else {
                    bool ok = N.Focus(w);
                    var where = TvView.Who(w, tv) + (offTv ? " (the game, on the desk)" : "");
                    said = (ok ? "focused " : "could not focus ") + where + ", where Steam showed its menu (overlay " + overlay + ")";
                    Cfg.Log("Home: Steam opened its menu in " + where + " (overlay " + overlay + ") -> " + (ok ? "focused it" : "could not focus it") + ", so the menu takes the presses");
                }
            } catch (Exception ex) { said = "left: following Steam's menu failed: " + ex.Message; Cfg.Warn("Home: " + said); }
            Trace.Write("home", said);
            return said;
        };
        if (wait) return work();
        ThreadPool.QueueUserWorkItem(_ => work());
        return null;
    }

    // `TvShell.exe steam-menu-follow <log|-> <from> <x> <y> <w> <h> [<off-TV app pid> [<game pid>
    // [<TV app window> <Big Picture window>]]]`: Follow on that log ("-": Steam's) from that offset
    // (-1: its end), waiting; prints what it did, exits 0; 254 on bad arguments.
    public static int FollowCli(string[] args) {
        if (args.Length < 7 || args.Length > 11 || args.Length == 10) return 254;
        long from; int[] r;
        if (!long.TryParse(args[2], out from)) return 254;
        try { r = args.Skip(3).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
        int offTv = args.Length >= 8 ? r[4] : 0;
        int game = args.Length >= 9 ? r[5] : 0;
        IntPtr app = args.Length == 11 ? new IntPtr(r[6]) : IntPtr.Zero, bp = args.Length == 11 ? new IntPtr(r[7]) : IntPtr.Zero;
        Console.WriteLine(Follow(new Rectangle(r[0], r[1], r[2], r[3]), args[1] == "-" ? null : args[1], from, true, offTv, game, app, bp));
        return 0;
    }

    // `TvShell.exe steam-overlay-shown <file>`: prints ShownOverlay of that file's text, exits 0;
    // 254 on bad arguments or an unreadable file.
    public static int ShownCli(string[] args) {
        if (args.Length != 2) return 254;
        string text;
        try { text = File.ReadAllText(args[1]); } catch (Exception) { return 254; }
        Console.WriteLine(ShownOverlay(text));
        return 0;
    }

    // `TvShell.exe steam-overlay-target <command line>`: prints OverlayTarget, exits 0; 254 on bad arguments.
    public static int TargetCli(string[] args) {
        if (args.Length != 2) return 254;
        Console.WriteLine(OverlayTarget(args[1]));
        return 0;
    }
}

// Home over a TV app Steam does not draw its menu in: Tubi and YouTube, whose Chrome has no
// gameoverlayui process. Steam then opens the menu in Big Picture, which is behind the app: on
// 2026-12-25 15:09:53 Home over Tubi did nothing anyone could see, and Steam wrote the menu as
// shown (MainMenu_uid67 WasHidden 0) only at 15:56:08, the second Tubi closed. So the helper brings
// Big Picture to the front with its menu open, and gives the TV back to the app when that menu is
// closed with Home or B. A picked something in it: Big Picture stays, and Home twice (the menu
// open, then closed) is the way back from any page of it.
static class BigPictureMenu {
    public enum Act { Wait = 0, Open = 1, Back = 2, Stay = 3 }
    public const int Unknown = -1, Closed = 0, Shown = 1;
    const double OpenAfter = 1.5;     // seconds for Steam's own menu to show before the keyboard's Ctrl+1 opens it
    const double AwayFor = 3;         // seconds of focus elsewhere before it is somebody else's TV again

    static readonly System.Text.RegularExpressions.Regex MainMenu =
        new System.Text.RegularExpressions.Regex(@"MainMenu_uid(\d+)(?:-'[^']*')?: WasHidden ([01])");

    // Pure: Big Picture's menu by its last line in `text` (Steam's webhelper.txt since some point):
    // Shown, Closed, or Unknown with no line of it. A game's overlay has a MainMenu view too, told
    // apart by `whole`, the log from Steam's start (SteamMenu.MenuOverlays). Only Steam's current
    // run counts, and a new menu's first line, which has no title yet, says it is closed: a menu
    // left open in a Big Picture since gone is not open.
    public static int State(string text, string whole) {
        int state = Unknown;
        text = SteamMenu.ThisRun(text);
        Dictionary<string, int> overlays = null;
        foreach (System.Text.RegularExpressions.Match m in MainMenu.Matches(text)) {
            if (overlays == null) overlays = SteamMenu.MenuOverlays(whole);
            if (!overlays.ContainsKey(m.Groups[1].Value)) state = m.Groups[2].Value == "0" ? Shown : Closed;
        }
        return state;
    }

    // Pure. `menu`: State now. `wasOpen`: it was seen open since the last Stay. `tried`: opening it
    // needs no more trying. `seconds`: since Big Picture was brought forward. `last`: the button
    // pressed last (Pad).
    public static Act Plan(int menu, bool wasOpen, bool tried, double seconds, string last) {
        if (menu == Shown) return Act.Wait;
        if (wasOpen) return last == "A" ? Act.Stay : Act.Back;
        return !tried && seconds >= OpenAfter ? Act.Open : Act.Wait;
    }

    // What the controller did last, for Plan and for telling Home alone from Home held with
    // something else (Steam's own shortcuts, Home and the left stick for the volume).
    public static volatile string Last = "";
    public static volatile bool HomeDown = false, HomeAlone = true;
    static HashSet<string> down = new HashSet<string>();
    static readonly HashSet<string> Moves = new HashSet<string>(new[] { "Up", "Down", "Left", "Right" });
    // `held` as PadNames.Of writes it.
    public static void Pad(string held) {
        var now = new HashSet<string>(held.Split(new[] { '+' }, StringSplitOptions.RemoveEmptyEntries));
        foreach (var b in now)
            if (!down.Contains(b) && !Moves.Contains(b) && b.IndexOf('-') < 0) Last = b;
        bool home = now.Contains("Home");
        if (home) HomeAlone = (HomeAlone || !HomeDown) && now.Count == 1;
        HomeDown = home;
        down = now;
    }

    static string Read(string log, long from) {
        using (var s = new FileStream(log, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
            if (s.Length < from) from = 0;   // Steam started a new log
            s.Seek(from, SeekOrigin.Begin);
            using (var r = new StreamReader(s)) return r.ReadToEnd();
        }
    }

    static int active = 0;
    // Home was pressed over `app`, which Steam does not draw in: Big Picture (`bp`) to the front, and
    // the way back watched for on a thread of its own. `log`: Steam's webhelper.txt, read from `from`,
    // its length when Home went down. Returns what it did, for the trace.
    public static string Over(IntPtr app, IntPtr bp, string log, long from) {
        for (int i = 0; i < 100 && HomeDown; i++) Thread.Sleep(50);   // Steam acts when Home is let go
        if (!HomeAlone) return "left: Home was held with something else";
        if (Interlocked.CompareExchange(ref active, 1, 0) != 0) return "left: Big Picture is already being brought forward";
        bool ok = N.Focus(bp);
        if (!ok) {
            Interlocked.Exchange(ref active, 0);
            Cfg.Warn("Home: Windows refused to focus Big Picture over the TV app, where Steam opened its menu");
            return "could not focus Big Picture";
        }
        Cfg.Log("Home: Steam cannot draw its menu in the TV app -> brought Big Picture, which has it, to the front");
        new Thread(() => {
            try {
                string whole = null;   // megabytes: read once, and only when there is a menu's line to place
                var up = Stopwatch.StartNew();
                Func<int> menu = () => {
                    var since = Read(log, from);
                    bool none = !MainMenu.IsMatch(since);
                    if (none && up.Elapsed.TotalSeconds < OpenAfter) return Unknown;
                    if (whole == null) whole = Read(log, 0);
                    // No line since: the menu is as it was before, and one left open then would only
                    // be closed by Ctrl+1, as on 2026-12-25 at 21:00:37.
                    return State(none ? whole : since, whole);
                };
                var said = Watch(menu, () => Last, () => Where(app, bp),
                    () => PadKeys.Press(new byte[] { 0x11, 0x31 }, new byte[] { 0x1D, 0x02 }), () => N.Focus(app), s => Trace.Write("home", s), 100);
                Trace.Write("home", said);
                Cfg.Log("Home: " + said);
            } catch (Exception ex) { Cfg.Warn("Home: watching Big Picture's menu failed: " + ex.Message); }
            finally { Interlocked.Exchange(ref active, 0); }
        }) { IsBackground = true, Name = "Big Picture's menu" }.Start();
        return "brought Big Picture to the front, over the TV app Steam cannot draw its menu in";
    }

    // Which window has focus: 0 Big Picture (or none, a switch under way), 1 the app, 2 neither;
    // 3: the app is gone.
    static int Where(IntPtr app, IntPtr bp) {
        if (!N.IsWindow(app)) return 3;
        var fg = N.GetForegroundWindow();
        return fg == app ? 1 : fg == bp || fg == IntPtr.Zero ? 0 : 2;
    }

    // The loop behind Over, its eyes and hands passed in so the tests can stand in for Steam:
    // `menu` State, `last` the last button, `where` Where, `open` opens the menu, `back` focuses the
    // app. Ends with the app in front again, gone, or the focus taken elsewhere; returns which.
    static string Watch(Func<int> menu, Func<string> last, Func<int> where, Action open, Func<bool> back, Action<string> note, int pause) {
        bool wasOpen = false, tried = false; var clock = Stopwatch.StartNew(); double away = -1;
        for (; ; Thread.Sleep(pause)) {
            int at = where();
            if (at == 3) return "the TV app closed under Big Picture";
            if (at == 1) return "the TV app has focus again";
            double now = clock.Elapsed.TotalSeconds;
            if (at == 2) {
                if (away < 0) away = now;
                if (now - away >= AwayFor) return "focus left Big Picture for another window";
                continue;
            }
            away = -1;
            int state = menu();
            if (state == Shown && !wasOpen) { wasOpen = tried = true; note("Steam's menu is open in Big Picture, which has focus"); }
            var act = Plan(state, wasOpen, tried, now, last());
            if (act == Act.Open) { tried = true; note("Big Picture came up with its menu closed -> Ctrl+1 to open it"); open(); }
            else if (act == Act.Stay) { wasOpen = false; note("something was picked in Steam's menu -> Big Picture stays"); }
            else if (act == Act.Back) return back() ? "Steam's menu closed -> focused the TV app again" : "Steam's menu closed, but Windows refused to focus the TV app";
        }
    }

    // `TvShell.exe big-picture-menu state <text file> <whole file>`: prints State, exits 0.
    // `TvShell.exe big-picture-menu pad <held>...`: each a PadNames line, "-" for none; prints
    // Last and HomeAlone after them, exits 0.
    // `TvShell.exe big-picture-menu watch <step>...`: Watch over steps `<menu>,<last>,<where>`, one a
    // look, the last repeated; prints what it opened and focused, then what it returned; exits 0.
    // 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length == 4 && args[1] == "state") {
            try { Console.WriteLine(State(File.ReadAllText(args[2]), File.ReadAllText(args[3]))); } catch (Exception) { return 254; }
            return 0;
        }
        if (args.Length > 2 && args[1] == "pad") {
            foreach (var held in args.Skip(2)) Pad(held == "-" ? "" : held);
            Console.WriteLine(Last + " " + (HomeAlone ? "alone" : "with others"));
            return 0;
        }
        if (args.Length > 2 && args[1] == "watch") {
            var steps = args.Skip(2).Select(a => a.Split(',')).ToArray();
            int menu, where;
            if (steps.Any(s => s.Length != 3 || !int.TryParse(s[0], out menu) || !int.TryParse(s[2], out where))) return 254;
            int i = -1;
            Console.WriteLine(Watch(() => int.Parse(steps[i][0]), () => steps[i][1],
                () => { i = Math.Min(i + 1, steps.Length - 1); return int.Parse(steps[i][2]); },
                () => Console.WriteLine("open"), () => { Console.WriteLine("back"); return true; }, s => { }, 20));
            return 0;
        }
        // `TvShell.exe big-picture-menu over <log> <held>...`: Over with no windows after those
        // buttons; prints what it says. `TvShell.exe big-picture-menu where <app> <bp>`: Where.
        if (args.Length > 3 && args[1] == "over") {
            foreach (var held in args.Skip(3)) Pad(held == "-" ? "" : held);
            Console.WriteLine(Over(IntPtr.Zero, IntPtr.Zero, args[2], 0));
            return 0;
        }
        long app, bp;
        // `TvShell.exe big-picture-menu real <app window>`: Over on the real windows and Steam's own
        // log, as Home over that app does it, until it ends (a minute at most). It shows on the TV,
        // so no test runs it.
        if (args.Length == 3 && args[1] == "real" && long.TryParse(args[2], out app)) {
            var log = SteamMenu.SteamLog(); var windows = Helper.BigPictureWindows();
            if (log == null || windows.Count == 0) { Console.WriteLine("no Steam log or no Big Picture"); return 1; }
            Console.WriteLine(Over(new IntPtr(app), windows[0], log, new FileInfo(log).Length));
            for (int i = 0; i < 600 && Thread.VolatileRead(ref active) != 0; i++) Thread.Sleep(100);
            Trace.Flush(2000);
            return 0;
        }
        if (args.Length == 4 && args[1] == "where" && long.TryParse(args[2], out app) && long.TryParse(args[3], out bp)) {
            Console.WriteLine(Where(new IntPtr(app), new IntPtr(bp)));
            return 0;
        }
        return 254;
    }
}

// Windows' own volume from the controller: Screenshot held and the right stick pushed up or down,
// whichever app has focus (the owner, 2026-12-25). Each step is the volume key's 2 %, sent to
// Windows' shell as an app command from the helper's own window, so no app can take it for itself
// as Kodi does a volume key, and Windows shows its own volume display.
static class PadVolume {
    const int Slowest = 400, Fastest = 50;   // milliseconds between two steps: 5 % to 40 % a second
    const int Stale = 1500;                  // a controller that went away mid-push stops after this

    // Pure: how far the right stick is pushed with Screenshot held, 1 fully up to -1 fully down; 0
    // without Screenshot or with the stick at rest; null for a report that says nothing of it.
    public static double? Push(byte[] rep) {
        if (rep == null || rep.Length < 12 || (rep[0] != 0x30 && rep[0] != 0x3F)) return null;
        bool full = rep[0] == 0x30;
        if (((full ? rep[4] : rep[2]) & 0x20) == 0) return 0;
        // Full: 12 bits, up is more. Simple: 16 bits, down is more.
        double y = full ? ((rep[10] >> 4) | (rep[11] << 4)) - 2048 : (32768 - (rep[10] | (rep[11] << 8))) / 16.0;
        double far = Math.Min(1, (Math.Abs(y) - 500) / 900);
        return far <= 0 ? 0 : y > 0 ? far : -far;
    }

    // Pure: milliseconds from one step to the next at that push: less the further it is pushed.
    public static int Every(double push) { return (int)Math.Round(Slowest - (Slowest - Fastest) * Math.Abs(push)); }

    // Pure: whether a press is only this one's stick, so it moves no focus: with the right stick put
    // back to its centre in both reports it is no press.
    public static bool Takes(byte[] prev, byte[] rep) {
        double? push = Push(rep);
        if (push == null || rep[0] != 0x30 || (rep[4] & 0x20) == 0) return false;
        return Pad.Pressed(prev, rep) && !Pad.Pressed(Centred(prev), Centred(rep));
    }
    static byte[] Centred(byte[] rep) {
        if (rep == null || rep.Length < 12 || rep[0] != 0x30) return rep;
        var c = (byte[])rep.Clone();
        c[9] = 0; c[10] = 0x08; c[11] = 0x80;
        return c;
    }

    static readonly object gate = new object();
    static double push = 0; static DateTime heard = DateTime.MinValue;
    static readonly AutoResetEvent started = new AutoResetEvent(false);
    public static void On(byte[] rep) {
        var p = Push(rep);
        if (p == null) return;
        bool start;
        lock (gate) { start = push == 0 && p.Value != 0; push = p.Value; heard = DateTime.Now; }
        if (start) started.Set();
    }
    static double Now() { lock (gate) return (DateTime.Now - heard).TotalMilliseconds > Stale ? 0 : push; }

    // Steps until the stick is let go: one at once, then one every Every(push). Returns how many.
    static int Use(Func<double> now, Action<bool> step) {
        int steps = 0; var since = Stopwatch.StartNew();
        for (double p = now(); p != 0; p = now()) {
            if (steps == 0 || since.ElapsedMilliseconds >= Every(p)) { since.Restart(); step(p > 0); steps++; }
            Thread.Sleep(10);
        }
        return steps;
    }

    // One step of Windows' volume, through `window` (any of this process's): its default handling of
    // WM_APPCOMMAND hands it to the shell, which moves the volume and shows it.
    static void Step(IntPtr window, bool up) {
        N.PostMessage(window, 0x0319 /*WM_APPCOMMAND*/, window, new IntPtr((up ? 10 : 9) << 16));
    }

    // `focus` names the focused window for `sink`'s line, one a use: what it was, what it is now.
    public static void Start(IntPtr window, Func<string> focus, Action<string> sink) {
        new Thread(() => {
            while (true) {
                started.WaitOne();
                try {
                    int before = Audio.Volume(); var where = focus();
                    int ups = 0, steps = Use(Now, up => { Step(window, up); if (up) ups++; });
                    if (steps == 0) continue;
                    Thread.Sleep(300);   // the shell takes the last step
                    sink(before + " -> " + Audio.Volume() + " %, " + ups + " steps up and " + (steps - ups) + " down, focus " + where);
                } catch (Exception ex) { Cfg.Warn("the volume from the controller failed: " + ex.Message); }
            }
        }) { IsBackground = true, Name = "volume" }.Start();
    }

    // `TvShell.exe pad-volume push <report hex>`: prints Push in percent and Every, or "unknown".
    // `TvShell.exe pad-volume takes <prev hex|-> <report hex>`: exits 1 when Takes, 0 when not.
    // `TvShell.exe pad-volume use <ms> <report hex>...`: the reports, `ms` apart, through On and Use;
    // prints each step (+ or -). `TvShell.exe pad-volume sent <report hex>`: that report held for
    // 300 ms, through Start, into a window that keeps the commands from Windows; prints each
    // command and then the line for the trace. `TvShell.exe pad-volume real <up|down>`: one step of
    // Windows' own volume, printing it before and after; no test runs it. Each exits 0 but takes;
    // 254 on bad arguments.
    sealed class Catcher : Form {
        protected override void WndProc(ref Message m) {
            if (m.Msg == 0x0319) Console.WriteLine("command " + (m.LParam.ToInt64() >> 16)); else base.WndProc(ref m);
        }
    }
    public static int Cli(string[] args) {
        if (args.Length < 3) return 254;
        if (args[1] == "push" && args.Length == 3) {
            var p = Push(Pad.Hex(args[2]));
            Console.WriteLine(p == null ? "unknown" : Math.Round(p.Value * 100) + " " + Every(p.Value));
            return 0;
        }
        if (args[1] == "takes" && args.Length == 4) return Takes(args[2] == "-" ? null : Pad.Hex(args[2]), Pad.Hex(args[3])) ? 1 : 0;
        int ms;
        if (args[1] == "use" && args.Length > 3 && int.TryParse(args[2], out ms)) {
            var reports = args.Skip(3).Select(Pad.Hex).ToArray();
            var feeder = new Thread(() => { foreach (var r in reports) { On(r); Thread.Sleep(ms); } }) { IsBackground = true };
            feeder.Start();
            var steps = new System.Text.StringBuilder();
            while (started.WaitOne(ms * reports.Length + 200)) Use(Now, up => steps.Append(up ? '+' : '-'));
            Console.WriteLine(steps);
            return 0;
        }
        if (args[1] == "sent" && args.Length == 3) {
            using (var form = new Catcher { ShowInTaskbar = false }) {
                string line = null;
                Start(form.Handle, () => "a test", s => line = s);
                var clock = Stopwatch.StartNew(); bool released = false;
                while (line == null && clock.ElapsedMilliseconds < 5000) {
                    if (clock.ElapsedMilliseconds < 300) On(Pad.Hex(args[2]));
                    else if (!released) { released = true; On(new byte[] { 0x30, 0, 0, 0, 0, 0, 0, 0x08, 0x80, 0, 0x08, 0x80 }); }
                    Application.DoEvents(); Thread.Sleep(10);
                }
                Console.WriteLine(line ?? "nothing");
            }
            return 0;
        }
        if (args[1] == "real" && (args[2] == "up" || args[2] == "down")) {
            using (var form = new Form { ShowInTaskbar = false }) {
                int before = Audio.Volume();
                Step(form.Handle, args[2] == "up");
                for (int i = 0; i < 50; i++) { Application.DoEvents(); Thread.Sleep(10); }
                Console.WriteLine(before + " " + Audio.Volume());
            }
            return 0;
        }
        return 254;
    }
}

// Steam's screenshot off the Switch controller's Screenshot button, which the volume uses (the
// owner, 2026-12-25: "I never need screenshots"). A tile without a layout of its own gets Steam's
// template, which binds it; so do two of this PC's own layouts. A Steam update puts its template
// back, so this runs at every start. A layout with something else on the button is left alone.
static class ScreenshotButton {
    const string Shot = "controller_action SCREENSHOT", Nothing = "controller_action empty_binding";
    static readonly System.Text.RegularExpressions.Regex Bound = new System.Text.RegularExpressions.Regex(
        "(\"button_capture\"(?:(?!\"button_)[\\s\\S])*?)(\\t{0,3})([\\t ]*\"binding\"[\\t ]+\")" + Shot);

    // Pure: `text`, a controller layout, with Screenshot's screenshots unbound. The three characters
    // more that takes come off the line's own indentation: Steam checks its files' sizes.
    public static string Without(string text) {
        for (string next; ; text = next) {
            next = Bound.Replace(text, m => m.Groups[1].Value + m.Groups[3].Value + Nothing, 1);
            if (next == text) return text;
        }
    }

    // The layouts under Steam's folder that Without changes, rewritten; returns how many.
    public static int Clear(string steam) {
        var files = new List<string>();
        var templates = Path.Combine(steam, @"controller_base\templates");
        if (Directory.Exists(templates)) files.AddRange(Directory.GetFiles(templates, "controller_switch_pro*.vdf"));
        var own = Path.Combine(steam, @"steamapps\common\Steam Controller Configs");
        if (Directory.Exists(own)) files.AddRange(Directory.GetFiles(own, "controller_switch_pro.vdf", SearchOption.AllDirectories));
        int changed = 0;
        var bytes = System.Text.Encoding.GetEncoding(28591);   // one character a byte: nothing else moves
        foreach (var f in files) {
            try {
                var was = File.ReadAllText(f, bytes); var now = Without(was);
                if (now == was) continue;
                File.WriteAllText(f, now, bytes); changed++;
                Cfg.Log("Screenshot button: Steam's screenshot taken off it in " + f);
            } catch (Exception ex) { Cfg.Warn("Screenshot button: cannot change " + f + ": " + ex.Message); }
        }
        return changed;
    }
    // `TvShell.exe screenshot-button <Steam folder>`: Clear; prints how many it changed, exits 0; 254
    // on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 2) return 254;
        Console.WriteLine(Clear(args[1]));
        return 0;
    }
}

// Whether a TV app the helper has just found takes focus. It used to whenever the desk did not
// have it, and on 2026-11-28 18:00:43 a freshly installed helper found the Kodi that had run since
// 17:35 and focused it over the game being played online: four seconds of presses into Kodi, with
// Steam's sounds still playing. A Kodi restarted after a crash takes the same path. So focus goes
// to it only when it really started while this helper ran, the desk is not in use, and the game
// is not what the TV shows; Kodi then waits behind the game until its tile or a press brings it.
// That was not enough for a crash restart (2026-11-29 12:09): the restarted Kodi's window takes
// focus by itself before the helper sees it, so by then the game is neither focused nor on top.
// So the helper remembers whether the game had focus when the app's window went, and an app back
// within seconds of that gives focus back to the game.
static class NewTvApp {
    public enum Act { Focus = 1, LeaveFoundAtStart = 0, LeaveDesk = 2, LeaveGame = 3, BackToGame = 4 }
    // Pure. `foundAtStart`: open before this helper started. `backFromGame`: the app's window went
    // moments ago while the game had focus (a crash restart). `gameInFront`: the game's window is
    // focused or on top on the TV.
    public static Act Plan(bool foundAtStart, bool backFromGame, bool focusOnDesk, bool gameInFront) {
        if (foundAtStart) return Act.LeaveFoundAtStart;
        if (backFromGame) return Act.BackToGame;
        if (focusOnDesk) return Act.LeaveDesk;
        if (gameInFront) return Act.LeaveGame;
        return Act.Focus;
    }
    // `TvShell.exe new-tv-app <found at start 0|1> <back from game 0|1> <focus on desk 0|1>
    // <game in front 0|1>`: exits with the Act, 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 5) return 254;
        foreach (var b in args.Skip(1)) if (b != "0" && b != "1") return 254;
        return (int)Plan(args[1] == "1", args[2] == "1", args[3] == "1", args[4] == "1");
    }
}

// What a controller press does to focus. The helper only ever takes focus from the desk display:
// a press with focus on the TV is the TV's own (at most Uncovered), and a press while no window
// has focus is one that lands mid-switch. Steam's overlay switching from the game to a TV app is
// such a switch: no window is focused for a moment, and taking focus for the game then left the
// game on top and Steam's menu in the TV app behind it, driven by the controller and out of sight.
// No window at all has an empty rectangle at (0,0), which is on the desk: hence `hasForeground`.
static class PadFocus {
    public enum Act { Leave = 0, Uncover = 1, TakeToTv = 2 }
    // Pure. `onTv` / `onDesk`: the focused window's centre is on that display.
    public static Act Plan(bool hasForeground, bool steamInFront, bool onTv, bool onDesk) {
        if (!hasForeground) return Act.Leave;
        if (steamInFront && !onDesk) return Act.Leave;
        if (onTv) return Act.Uncover;
        return onDesk ? Act.TakeToTv : Act.Leave;   // off both displays: not the desk's to give
    }
    // `TvShell.exe pad-focus <has foreground> <steam in front> <on tv> <on desk>`, each 0 or 1:
    // exits with the Act, 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 5) return 254;
        var b = new bool[4];
        for (int i = 0; i < 4; i++) {
            if (args[i + 1] == "1") b[i] = true;
            else if (args[i + 1] != "0") return 254;
        }
        return (int)Plan(b[0], b[1], b[2], b[3]);
    }

    // Which window a press that takes focus from the desk gives it to. The TV app when it is the
    // one last used on the TV: focus wanders to the desk while a TV app plays (the game's store
    // launcher pops up there, the taskbar takes it), and handing the next press to the game put
    // the game over Kodi, whose covered-video guard then stopped the channel being watched.
    // Otherwise the game when it is on the TV, then the TV app; a game on the desk keeps focus
    // where it is, and with neither, Big Picture.
    // Except when the game's store launcher has only just taken focus (`launcherJustFocused`):
    // that is Steam switching to the game from its menu in the TV app. Steam activates the first
    // window of the game tile's process tree, the store launcher's on the desk, not the game's,
    // and handing that press to the TV app put Kodi back in front with the game's menu open
    // unseen behind it, taking every press (marks 20261128-000952 and -001532).
    // And whenever Steam's menu is open in the game (`menuInGame`), wherever the game is: the menu
    // takes presses only while the game has focus. On 2026-12-09 22:25 Ctrl+Alt+T moved the game to
    // the desk with its menu open; the menu stayed on the TV, every press went to Kodi, and nothing
    // on the couch could close it.
    public enum Target { None = 0, Game = 1, App = 2, BigPicture = 3 }
    public static Target Pick(bool game, bool gameOnTv, bool app, bool appUsedLast, bool launcherJustFocused, bool menuInGame) {
        if (game && menuInGame) return Target.Game;
        if (game && gameOnTv && launcherJustFocused) return Target.Game;
        if (app && appUsedLast) return Target.App;
        if (game && gameOnTv) return Target.Game;
        if (app) return Target.App;
        return game ? Target.None : Target.BigPicture;
    }
    // `TvShell.exe pad-target <game> <game on tv> <app> <app used last> <launcher just focused>
    // <menu in game>`, each 0 or 1: exits with the Target, 254 on bad arguments.
    public static int TargetCli(string[] args) {
        if (args.Length != 7) return 254;
        var b = new bool[6];
        for (int i = 0; i < 6; i++) {
            if (args[i + 1] == "1") b[i] = true;
            else if (args[i + 1] != "0") return 254;
        }
        return (int)Pick(b[0], b[1], b[2], b[3], b[4], b[5]);
    }

    // Pure: after focus moves to a window, was a TV app (not the game) the last of the two used?
    // Any other window (the desk, Steam, the store launcher) leaves the answer as it was.
    public static bool UsedLast(bool isGame, bool isApp, bool before) {
        if (isGame) return false;
        return isApp || before;
    }
    // `TvShell.exe pad-used-last <is game> <is app> <before>`, each 0 or 1: exits 1 when a TV app
    // was used last, 0 when not, 254 on bad arguments.
    public static int UsedLastCli(string[] args) {
        if (args.Length != 4) return 254;
        var b = new bool[3];
        for (int i = 0; i < 3; i++) {
            if (args[i + 1] == "1") b[i] = true;
            else if (args[i + 1] != "0") return 254;
        }
        return UsedLast(b[0], b[1], b[2]) ? 1 : 0;
    }
}

// Which processes are playing sound now: Windows' audio sessions (WASAPI) on every active output,
// those in the active state (a stream running). No admin rights needed. Each interface below is
// declared only as far into its vtable as the methods called; a skipped slot keeps its place.
static class Audio {
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")] class MMDeviceEnumerator { }
    [ComImport, Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceEnumerator {
        [PreserveSig] int EnumAudioEndpoints(int dataFlow, uint stateMask, out IMMDeviceCollection devices);
        [PreserveSig] int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice device);
    }
    [ComImport, Guid("5CDF2C82-841E-4546-9722-0CF74078229A"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioEndpointVolume {
        [PreserveSig] int RegisterControlChangeNotify(IntPtr client);
        [PreserveSig] int UnregisterControlChangeNotify(IntPtr client);
        [PreserveSig] int GetChannelCount(out uint count);
        [PreserveSig] int SetMasterVolumeLevel(float decibels, IntPtr context);
        [PreserveSig] int SetMasterVolumeLevelScalar(float level, IntPtr context);
        [PreserveSig] int GetMasterVolumeLevel(out float decibels);
        [PreserveSig] int GetMasterVolumeLevelScalar(out float level);
    }
    [ComImport, Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDeviceCollection {
        [PreserveSig] int GetCount(out uint count);
        [PreserveSig] int Item(uint index, out IMMDevice device);
    }
    [ComImport, Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IMMDevice {
        [PreserveSig] int Activate(ref Guid iid, uint clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
    }
    [ComImport, Guid("77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioSessionManager2 {
        [PreserveSig] int GetAudioSessionControl(IntPtr sessionGuid, uint flags, out IntPtr control);   // IAudioSessionManager
        [PreserveSig] int GetSimpleAudioVolume(IntPtr sessionGuid, uint flags, out IntPtr volume);      // IAudioSessionManager
        [PreserveSig] int GetSessionEnumerator(out IAudioSessionEnumerator sessions);
    }
    [ComImport, Guid("E2F5BB11-0570-40CA-ACDD-3AA01277DEE8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioSessionEnumerator {
        [PreserveSig] int GetCount(out int count);
        [PreserveSig] int GetSession(int index, out IAudioSessionControl2 session);
    }
    [ComImport, Guid("BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    interface IAudioSessionControl2 {
        [PreserveSig] int GetState(out int state);   // IAudioSessionControl from here...
        [PreserveSig] int GetDisplayName(out IntPtr name);
        [PreserveSig] int SetDisplayName(IntPtr name, IntPtr context);
        [PreserveSig] int GetIconPath(out IntPtr path);
        [PreserveSig] int SetIconPath(IntPtr path, IntPtr context);
        [PreserveSig] int GetGroupingParam(out Guid group);
        [PreserveSig] int SetGroupingParam(IntPtr group, IntPtr context);
        [PreserveSig] int RegisterAudioSessionNotification(IntPtr client);
        [PreserveSig] int UnregisterAudioSessionNotification(IntPtr client);   // ...to here
        [PreserveSig] int GetSessionIdentifier(out IntPtr id);
        [PreserveSig] int GetSessionInstanceIdentifier(out IntPtr id);
        [PreserveSig] int GetProcessId(out uint pid);
    }

    const int Render = 0;                 // EDataFlow eRender
    const uint ActiveDevices = 1;         // DEVICE_STATE_ACTIVE
    const int SessionActive = 1;          // AudioSessionStateActive
    const uint AllContexts = 0x17;        // CLSCTX_ALL

    // The processes with an active audio session on any output, distinct; may include 0, the
    // system sounds session. Throws when Windows' audio service cannot be reached.
    public static int[] PlayingPids() {
        var found = new HashSet<int>();
        var enumerator = (IMMDeviceEnumerator)new MMDeviceEnumerator();
        IMMDeviceCollection devices = null;
        try {
            Marshal.ThrowExceptionForHR(enumerator.EnumAudioEndpoints(Render, ActiveDevices, out devices));
            uint count; Marshal.ThrowExceptionForHR(devices.GetCount(out count));
            for (uint d = 0; d < count; d++) {
                IMMDevice device = null; object manager = null; IAudioSessionEnumerator sessions = null;
                try {
                    if (devices.Item(d, out device) != 0) continue;
                    var iid = typeof(IAudioSessionManager2).GUID;
                    if (device.Activate(ref iid, AllContexts, IntPtr.Zero, out manager) != 0) continue;
                    if (((IAudioSessionManager2)manager).GetSessionEnumerator(out sessions) != 0) continue;
                    int n; if (sessions.GetCount(out n) != 0) continue;
                    for (int s = 0; s < n; s++) {
                        IAudioSessionControl2 session = null;
                        try {
                            int state; uint pid;
                            if (sessions.GetSession(s, out session) != 0) continue;
                            if (session.GetState(out state) != 0 || state != SessionActive) continue;
                            if (session.GetProcessId(out pid) < 0) continue;   // S_FALSE for a multi-process session: pid still set
                            found.Add((int)pid);
                        } finally { Release(session); }
                    }
                } finally { Release(sessions); Release(manager); Release(device); }
            }
        } finally { Release(devices); Release(enumerator); }
        return found.ToArray();
    }

    static void Release(object o) { if (o != null && Marshal.IsComObject(o)) Marshal.ReleaseComObject(o); }

    // Windows' own volume, in percent, as its volume display has it; -1 when it cannot be read.
    public static int Volume() {
        object enumerator = null, volume = null; IMMDevice device = null;
        try {
            enumerator = new MMDeviceEnumerator();
            if (((IMMDeviceEnumerator)enumerator).GetDefaultAudioEndpoint(Render, 1 /*eMultimedia*/, out device) != 0) return -1;
            var iid = typeof(IAudioEndpointVolume).GUID; float level;
            if (device.Activate(ref iid, AllContexts, IntPtr.Zero, out volume) != 0) return -1;
            return ((IAudioEndpointVolume)volume).GetMasterVolumeLevelScalar(out level) != 0 ? -1 : (int)Math.Round(level * 100);
        } catch (Exception) { return -1; }
        finally { Release(volume); Release(device); Release(enumerator); }
    }

    // `TvShell.exe audio playing`: prints each process with an active audio session as
    // `<pid> <name>`, one a line, and exits 0; 1 when the audio service cannot be reached,
    // 254 on bad arguments. `TvShell.exe audio volume`: prints Volume, exits 0. Read-only.
    public static int Cli(string[] args) {
        if (args.Length == 2 && args[1] == "volume") { Console.WriteLine(Volume()); return 0; }
        if (args.Length != 2 || args[1] != "playing") return 254;
        int[] pids;
        try { pids = PlayingPids(); }
        catch (Exception ex) { Console.WriteLine("error " + ex.Message); return 1; }
        foreach (var pid in pids.OrderBy(p => p)) {
            string name;
            try { using (var p = Process.GetProcessById(pid)) name = p.ProcessName; } catch (Exception) { name = pid == 0 ? "(system sounds)" : "?"; }
            Console.WriteLine(pid + " " + name);
        }
        return 0;
    }
}

// The desk display goes to standby when nobody is at the desk, even while the TV plays. Windows'
// own monitor timeout never fires then: Kodi, YouTube or a game holds "display required", which
// keeps every display lit. Who holds it cannot be read without admin rights (CallNtPowerInformation's
// execution state shows only the caller's own requests), so the hold is inferred from its effect:
// the power plan's monitor timeout has passed, by Grace, with no keyboard, mouse or controller
// input, and Windows still reports the displays on (GUID_CONSOLE_DISPLAY_STATE, DisplayOn). Every
// desk monitor (DeskArea) is then switched to standby over DDC/CI (VCP 0xD6, dxva2.dll) and back on at the
// next input. Windows' display layout is never touched: removing the desk from it would move
// windows and reset the TV's fullscreen apps. DDC standby does not change what Windows reports,
// so DisplayOn stays on while the desk is blanked.
// Ahead of that, Lead seconds before the timeout, the desk monitors other than the primary go to
// standby on their own (Stage Early): the second Dell, on the Intel output, stays lit when Windows
// switches the screens off. That was host-scripts' monitor-idle-off.ps1, and two programs sending
// one monitor power commands raced (its wake reached nothing on 2026-12-14). Never once Windows
// has switched the screens off: an "off" that reached the second Dell 19 s after Windows had cut
// its signal (2026-12-14), and one to the primary (2026-12-11), each left that Dell needing its
// power button. The primary is left to Windows' own timeout unless an app holds it on.
// Open question: once, a Dell U2412M left in DDC standby for three hours (the signal cut by
// Windows for 2.5 of them, then live for 30 minutes while Kodi played) reported itself on after
// the wake but showed no picture until its power button was pressed. Short reproductions of each
// part (a signal cut while in standby, a wake sent the instant Windows restores the signal) all
// recovered, so what stranded it is not known yet.
static class DeskBlank {
    // Off: every desk monitor; OffEarly: the desk monitors but the primary (Stage Early).
    public enum Act { Leave = 0, Off = 1, On = 2, OffEarly = 3 }
    // What is in our standby: nothing, the desk monitors but the primary, every desk monitor.
    public const int StageNone = 0, StageEarly = 1, StageAll = 2;
    public const int PowerOn = 1, PowerStandby = 4;   // VCP 0xD6 values; 5 (hard off) needs the button
    public const double Grace = 30;   // seconds past the timeout before a still-lit display means a hold
    public const double Lead = 30;    // seconds before the timeout the second desk monitor goes
    public static bool Enabled = true;
    static volatile int stageNow = StageNone;   // written by Begin's worker
    // Kept on disk too: a deploy ends the helper with taskkill, so nothing it does on closing runs,
    // and only a command from us wakes a monitor from DDC standby. On 2026-12-25 one replaced the
    // helper with the second Dell in standby, and the owner came back to that Dell dark.
    public static int Stage { get { return stageNow; } set { stageNow = value; Remember(StageFile, value); } }
    static string StageFile = Path.Combine(Cfg.Dir, "desk-standby.txt");
    static bool rememberWarned = false;

    public static void Remember(string file, int stage) {
        try { File.WriteAllText(file, stage.ToString()); }
        catch (Exception ex) {
            if (!rememberWarned) { rememberWarned = true; Cfg.Warn("cannot save the desk monitors' standby, so a new helper will not wake them: " + ex.Message); }
        }
    }

    // The stage the helper before this one left: StageNone when it left none that can be read, or
    // StageEarly with no such monitor any more (a wake nothing answers is retried for good).
    public static int Recall(string file, bool hasEarly) {
        string text; int stage;
        try { text = File.ReadAllText(file).Trim(); } catch (Exception) { return StageNone; }
        return ParseStage(text, out stage) && (stage != StageEarly || hasEarly) ? stage : StageNone;
    }

    // Power for the tick: a standby is on disk before it is sent, as the helper may be ended in
    // between. One that is then refused is put right as Begin sets Stage; until then the worst is
    // a wake sent to a monitor that is on.
    static int PowerRemembered(Func<bool, int, int> power, bool early, int value) {
        if (value == PowerStandby) Remember(StageFile, early ? StageEarly : StageAll);
        return power(early, value);
    }
    public static readonly Func<bool, int, int> TickPower = (early, value) => PowerRemembered(Power, early, value);

    // As the helper starts: takes over what the one before it left in standby. Sends nothing: the
    // screens may be off, and the next input wakes the monitors through Plan as it would have.
    public static void TakeOver(bool hasEarly) {
        Stage = Recall(StageFile, hasEarly);
        // checks/desk_replaced.py reads it
        Cfg.Log("desk monitors in standby from the helper before this one: " + (Stage == StageAll ? "all" : Stage == StageEarly ? "all but the primary" : "none"));
    }

    public static volatile bool DisplayOn = true;   // Windows' console display state; on at start
    public static DateTime LastPad = DateTime.MinValue;
    public static DateTime LitAt = DateTime.MinValue;   // when Windows last lit the displays, or the PC woke
    static bool ddcWarned = false;

    // Pure. `idle`: seconds since the last keyboard, mouse or controller input; `timeout`: the power
    // plan's monitor timeout in seconds (0 = never); `stage`: what is in our DDC standby;
    // `displayOn`: Windows reports the displays on; `gameOnDesk`: a game is the focused window on
    // the desk; `mediaOnDesk`: media plays on the desk (DeskVideo.Tick); `hasEarly`: there is a
    // desk monitor besides the primary. OffEarly just before Windows' own timeout, Off when
    // Windows should have turned the displays off by now and has not, neither once Windows has
    // (its signal is cut, and a DDC "off" then strands the Dell).
    // The owner (2026-12-14): never off while media plays on them, a YouTube video say. A video
    // on the desk holds "display required" just as Kodi on the TV does, so the inferred hold alone
    // blanked the desk under it. Media that starts once the second desk monitor has gone ahead
    // brings it back: it may be the one the media is on.
    // `sinceLit`: seconds since Windows lit the displays (LitAt). Nothing goes to standby before
    // they have been lit for as long as nobody may be away, as Windows' own timeout has it: its
    // idle clock runs on through a sleep, so both Dells were ordered dark within a second of the
    // PC waking, in front of whoever woke it (2026-12-20, 12-22, 12-23).
    public static Act Plan(double idle, double timeout, int stage, bool displayOn, bool gameOnDesk, bool mediaOnDesk, bool hasEarly, double sinceLit) {
        if (stage != StageNone && (timeout <= 0 || idle < timeout - Lead)) return Act.On;   // someone is back (or the setting changed)
        idle = Math.Min(idle, sinceLit);
        if (stage == StageAll || timeout <= 0 || !displayOn) return Act.Leave;
        if (mediaOnDesk) return stage == StageEarly ? Act.On : Act.Leave;
        if (gameOnDesk) return Act.Leave;
        if (idle >= timeout + Grace) return Act.Off;
        if (stage == StageNone && hasEarly && idle >= timeout - Lead) return Act.OffEarly;
        return Act.Leave;
    }

    // Pure: is this process a game? The game from game.cfg, or anything Steam installed (every
    // Steam game lives under steamapps\common; the Steam client itself does not).
    public static bool IsGame(string path, string name, string configured) {
        if (configured.Length > 0 && string.Equals(name ?? "", configured, StringComparison.OrdinalIgnoreCase)) return true;
        return (path ?? "").IndexOf(@"\steamapps\common\", StringComparison.OrdinalIgnoreCase) >= 0;
    }

    // Pure: the process on the desk that is playing sound, 0 for none. `playing`: the processes of
    // Windows' active audio sessions (0 is the system sounds session); `deskOwners`: processes
    // whose main window (MainWindows) is on the desk; `windowOwners`: processes with any visible
    // window, anywhere; pid/ppid/start: the process table. A browser plays from a process with no
    // window (Chrome's audio service, a Firefox content process), so a playing process without a
    // window of its own stands for its parent, up to MediaDepth levels, each parent started no
    // later than its child (Windows reuses a dead parent's id). The walk stops at the first process
    // with a window: Kodi on the TV is Kodi's, never that of the launcher or Steam above it.
    public const int MediaDepth = 2;
    public static int MediaOnDesk(int[] playing, int[] deskOwners, int[] windowOwners, int[] pid, int[] ppid, long[] start) {
        var desk = new HashSet<int>(deskOwners);
        var windowed = new HashSet<int>(windowOwners);
        var at = new Dictionary<int, int>();
        for (int i = 0; i < pid.Length; i++) at[pid[i]] = i;
        foreach (int p in playing) {
            if (p == 0) continue;
            int cur = p;
            for (int depth = 0; ; depth++) {
                if (desk.Contains(cur)) return cur;
                if (windowed.Contains(cur) || depth == MediaDepth) break;
                int i, j;
                if (!at.TryGetValue(cur, out i)) break;
                int up = ppid[i];
                if (up == 0 || up == cur || !at.TryGetValue(up, out j) || start[j] > start[i]) break;
                cur = up;
            }
        }
        return 0;
    }

    // Which app on the desk is playing sound (MediaOnDesk): its process name, null for none. Read
    // at most every MediaEvery seconds: it lists every window and audio session.
    public const double MediaEvery = 5;
    static DateTime mediaRead = DateTime.MinValue;
    static string mediaName;
    static bool audioWarned = false;
    public static string MediaNow() {
        if ((DateTime.Now - mediaRead).TotalSeconds < MediaEvery) return mediaName;
        mediaRead = DateTime.Now;
        mediaName = Media();
        return mediaName;
    }

    public static string Media() {
        int[] playing;
        try { playing = Audio.PlayingPids(); }
        catch (Exception ex) {
            if (!audioWarned) { audioWarned = true; Cfg.Warn("cannot read the audio sessions, so media on the desk will not keep it on: " + ex.Message); }
            return null;
        }
        if (playing.All(p => p == 0)) return null;
        int[] desk, windowed;
        MainWindows(out desk, out windowed);
        int[] pid, ppid; long[] start;
        Chains(playing, out pid, out ppid, out start);
        // a game only when nothing else plays: it hid the video beside it on the other desk monitor
        string game = null;
        MediaGame = false;
        foreach (int one in playing) {
            int found = MediaOnDesk(new[] { one }, desk, windowed, pid, ppid, start);
            if (found == 0) continue;
            string name = "pid " + found, path = "";
            try { using (var p = Process.GetProcessById(found)) { name = p.ProcessName; try { path = p.MainModule.FileName; } catch (Exception) { } } } catch (Exception) { }
            if (!IsGame(path, name, Game.Process)) return name;
            game = game ?? name;
        }
        MediaGame = game != null;
        return game;
    }
    public static bool MediaGame;   // what Media last found is a game

    // The processes whose main window is on the desk, and every process with a visible window. A
    // process's main window is its largest visible, unminimised one of at least 100x100: an app
    // on the TV may also own a small window somewhere else (at 0,0, on the desk).
    static void MainWindows(out int[] desk, out int[] windowed) {
        uint me = (uint)Process.GetCurrentProcess().Id;
        var any = new HashSet<int>();
        var largest = new Dictionary<int, Rectangle>();
        N.EnumWindows((h, l) => {
            if (!N.IsWindowVisible(h) || N.IsCloaked(h)) return true;
            var cls = N.ClassOf(h);
            if (cls == "Shell_SecondaryTrayWnd" || cls == "Shell_TrayWnd" || cls == "Progman" || cls == "WorkerW") return true;
            uint pid; N.GetWindowThreadProcessId(h, out pid);
            if (pid == me) return true;
            any.Add((int)pid);
            if (N.IsIconic(h)) return true;
            var r = N.Rect(h);
            if (r.Width < 100 || r.Height < 100) return true;
            Rectangle had;
            if (!largest.TryGetValue((int)pid, out had) || (long)r.Width * r.Height > (long)had.Width * had.Height) largest[(int)pid] = r;
            return true;
        }, IntPtr.Zero);
        desk = largest.Where(kv => DeskArea.Holds(new Point(kv.Value.X + kv.Value.Width / 2, kv.Value.Y + kv.Value.Height / 2))).Select(kv => kv.Key).ToArray();
        windowed = any.ToArray();
    }

    // Whether this process, a browser say, is making sound, itself or through a child (MediaOnDesk).
    public static bool Sounds(int process) {
        int[] playing, pid, ppid; long[] start;
        try { playing = Audio.PlayingPids(); } catch (Exception) { return false; }
        Chains(playing, out pid, out ppid, out start);
        var one = new[] { process };
        return MediaOnDesk(playing, one, one, pid, ppid, start) == process;
    }

    // The process table MediaOnDesk walks: every process with its parent (a Toolhelp snapshot,
    // milliseconds, where WMI takes seconds), with start times read only for the playing
    // processes and their parents up to MediaDepth; 0 where Windows will not say.
    static void Chains(int[] playing, out int[] pid, out int[] ppid, out long[] start) {
        var ids = new List<int>(); var parents = new List<int>();
        IntPtr snap = CreateToolhelp32Snapshot(2 /*TH32CS_SNAPPROCESS*/, 0);
        if (snap != new IntPtr(-1)) {
            try {
                var e = new PROCESSENTRY32 { Size = (uint)Marshal.SizeOf(typeof(PROCESSENTRY32)) };
                for (bool more = Process32First(snap, ref e); more; more = Process32Next(snap, ref e)) {
                    ids.Add((int)e.ProcessId); parents.Add((int)e.ParentProcessId);
                }
            } finally { CloseHandle(snap); }
        }
        pid = ids.ToArray(); ppid = parents.ToArray(); start = new long[pid.Length];
        var at = new Dictionary<int, int>();
        for (int i = 0; i < pid.Length; i++) at[pid[i]] = i;
        foreach (int p in playing) {
            int cur = p, i;
            for (int depth = 0; depth <= MediaDepth && cur != 0 && at.TryGetValue(cur, out i); depth++) {
                try { using (var proc = Process.GetProcessById(cur)) start[i] = proc.StartTime.Ticks; } catch (Exception) { }
                cur = ppid[i];
            }
        }
    }

    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr CreateToolhelp32Snapshot(uint flags, uint pid);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, EntryPoint = "Process32FirstW")] static extern bool Process32First(IntPtr snap, ref PROCESSENTRY32 e);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, EntryPoint = "Process32NextW")] static extern bool Process32Next(IntPtr snap, ref PROCESSENTRY32 e);
    [DllImport("kernel32.dll")] static extern bool CloseHandle(IntPtr h);
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct PROCESSENTRY32 {
        public uint Size, Usage, ProcessId; public IntPtr DefaultHeapId; public uint ModuleId, Threads, ParentProcessId;
        public int PriorityBase; public uint Flags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 260)] public string ExeFile;
    }

    // Carries out an Act through `power` (its first argument: true for the desk monitors but the
    // primary, false for every one; its second: -1 reads VCP 0xD6, any other value sets it: 1 for
    // done, -1 for failure). Returns the stage the desk is left in. A wake goes to what the stage
    // put in standby, and counts only once that reads back as on: right after Windows wakes its
    // displays the DDC bus can refuse a command, so an unconfirmed wake keeps the stage and is
    // retried on the next tick.
    static volatile bool wakeSaid = false;   // the wake under way is in the log; Step runs on Begin's worker
    public static int Step(Act act, int stage, Func<bool, int, int> power) {
        if (act != Act.On) wakeSaid = false;
        if (act == Act.OffEarly) {
            if (power(true, PowerStandby) == 1) { Cfg.Log("desk idle, ahead of Windows' timeout -> second desk monitor to standby"); return StageEarly; }
            if (!ddcWarned) { ddcWarned = true; Cfg.Warn("desk monitor refused DDC/CI standby: it stays on"); }
            return stage;
        }
        if (act == Act.Off) {
            if (power(false, PowerStandby) == 1) { Cfg.Log("desk idle and the displays held on -> desk monitor to standby"); return StageAll; }
            if (!ddcWarned) { ddcWarned = true; Cfg.Warn("desk monitor refused DDC/CI standby: it stays on while the TV plays"); }
            return stage;
        }
        if (act == Act.On) {
            bool early = stage == StageEarly;
            // Once a wake, not once a retry. checks/desk_replaced.py reads it: with the displays
            // held on, nothing else in the log says that somebody came back to a dark monitor.
            if (!wakeSaid) { wakeSaid = true; Cfg.Log("input or media at the desk -> waking the desk monitors in standby"); }
            power(early, PowerOn);
            if (power(early, -1) != PowerOn) return stage;
            wakeSaid = false;
            Cfg.Log("input or media at the desk -> desk monitor back on");
            return StageNone;
        }
        return stage;
    }

    static int stepping = 0;   // 1 while a Step runs on its worker

    // Runs Step on a worker thread and returns at once; `done` gets the stage the desk is left in.
    // False, and nothing started, for Leave or while an earlier Step is still running.
    // Never on the helper's thread: DDC/CI blocks while a monitor wakes from standby, and on
    // 2026-12-13 a wake held the tick 19.7 s, so a focus change reached the helper 11 s late.
    // `after`, when given, is told the stage the desk is left in once `done` has been, still on
    // the worker: After's reads must not share the DDC bus with the next Step.
    public static bool Begin(Act act, int stage, Func<bool, int, int> power, Action<int> done, Action<int> after = null) {
        if (act == Act.Leave || Interlocked.CompareExchange(ref stepping, 1, 0) != 0) return false;
        new Thread(() => {
            int left = stage;
            try { left = Step(act, stage, power); }
            catch (Exception ex) { Cfg.Warn("desk monitor DDC/CI failed: " + ex.Message); }
            // `done` before the next Begin may start, so that one plans on the state this left
            try {
                done(left);
                if (after != null) after(left);
            }
            catch (Exception ex) { Cfg.Warn("desk monitors not read back: " + ex.Message); }
            finally { Interlocked.Exchange(ref stepping, 0); }
        }) { IsBackground = true, Name = "desk-blank" }.Start();
        return true;
    }

    // Every desk monitor's own power state after a standby of them all, and after the wake from
    // one, as one log line. Step's lines cannot say it: a standby counts when ANY monitor took the
    // command, and a wake when every monitor that ANSWERED reads on, so one Dell of the two left
    // lit, or dark and silent, read as both done (the `desk-tv-only` check, 2026-12-16).
    // `was` and `left`: the stage before and after the step; any other step is null, nothing read.
    // Reads `each` until every monitor is where it should be, AfterReads times at most, logs the
    // last reading (a WARN when one is not) and returns it. A standby's reading ends, with null,
    // once `moot`: somebody is back or Windows has cut the signal, so it is no result of ours.
    // A wake is sent `again` before the next read: right after Windows wakes its displays the
    // second Dell can refuse a command, and Step stops sending as soon as the other one reads on.
    // A standby is not sent again: media may have started since.
    public const int AfterReads = 5, AfterPause = 2000;   // reads, and ms before each: a monitor takes a while to change
    public static string After(int was, int left, Func<KeyValuePair<string, int>[]> each, Action again, Func<bool> moot, int pause) {
        bool wake = was == StageAll && left == StageNone;
        if (!wake && (was == StageAll || left != StageAll)) return null;
        for (int read = 1; ; read++) {
            Thread.Sleep(pause);
            if (!wake && moot()) return null;
            var now = each();
            bool settled = now.Length > 0 && now.All(m => wake ? m.Value == PowerOn : m.Value > PowerOn);
            if (settled || read == AfterReads) {
                var said = "desk monitors after the " + (wake ? "wake" : "standby") + ": " + EachText(now);
                if (settled) Cfg.Log(said); else Cfg.Warn(said);
                return said;
            }
            if (wake) again();
        }
    }

    // `DISPLAY1=4,DISPLAY5=-1`: each monitor with its VCP 0xD6, -1 for no answer; `-` for no monitor.
    static string EachText(KeyValuePair<string, int>[] each) {
        return each.Length == 0 ? "-" : string.Join(",", each.Select(m => m.Key + "=" + m.Value));
    }

    // `TvShell.exe desk-blank plan <idle s> <timeout s> <stage 0-2> <display on> <game on desk> <media on desk> <has early> <s since lit>`
    //     (the four before the last 0/1): exits with the Act.
    // `TvShell.exe desk-blank media <playing> <desk owners> <window owners> <pid>:<parent>:<start>...`
    //     (each list comma-separated, - for none): prints `found=<pid>` (MediaOnDesk) and exits 0.
    // `TvShell.exe desk-blank game <path|-> <name> <configured game|->`: exits 1 for a game, 0 not.
    // `TvShell.exe desk-blank display-state <n>`: exits 1 when Windows' display state n means on.
    // `TvShell.exe desk-blank step <act> <stage> <reply>...`: Step against scripted DDC replies,
    //     one per call, the last repeating; prints `early=` with each call's first argument (0/1)
    //     and exits with the stage the desk is left in.
    // `TvShell.exe desk-blank wakes <read>...`: one Step after another, each waking every desk
    //     monitor and reading back <read>; exits with the stage the last left. The log has the lines.
    // `TvShell.exe desk-blank begin <act> <stage> <delay ms> <reply>...`: Begin with each DDC
    //     reply taking <delay ms>; prints `started= returned_ms= second=` (a second Begin at once),
    //     then `third=` (one after the first is done); exits as step does, 253 if it never finished.
    // `TvShell.exe desk-blank combine <set|read> <reply>...`: exits with Combine's answer, 255 for -1.
    // `TvShell.exe desk-blank after <stage was> <stage left> <reading>...`: After against scripted
    //     readings, one per read, the last repeating: each monitor's state, comma-separated, or
    //     `moot`; prints `sent=<wakes sent again> said=<After's line|->`, exits 0.
    // `TvShell.exe desk-blank remember <file> <stage>`: Remember, exits 0; `desk-blank recall <file>
    //     <has early 0|1>`: exits with Recall's stage; `desk-blank take-over <file> <has early 0|1>`:
    //     TakeOver on that file, exits with the stage; `desk-blank standby-killed <file> <early 0|1>`:
    //     PowerRemembered with the process ended (exit 9) as the command would go out, none sent.
    // `TvShell.exe desk-blank read`: the live inputs, read-only; prints
    //     `power=<n> timeout=<s> idle=<s> media=<process playing on the desk|-> ... each=<EachText>`,
    //     exits 0 when a desk monitor answered DDC/CI, 255 when none did (checks/desk_media.py and
    //     checks/desk_tv_only.py read it).
    // All exit 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length == 10 && args[1] == "plan") {
            double idle, timeout, sinceLit; int stage;
            if (!double.TryParse(args[2], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out idle)
                || !double.TryParse(args[3], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out timeout)
                || !double.TryParse(args[9], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out sinceLit)
                || !ParseStage(args[4], out stage)) return 254;
            var b = new bool[4];
            for (int i = 0; i < 4; i++) { if (args[i + 5] == "1") b[i] = true; else if (args[i + 5] != "0") return 254; }
            return (int)Plan(idle, timeout, stage, b[0], b[1], b[2], b[3], sinceLit);
        }
        if (args.Length >= 5 && args[1] == "media") {
            Func<string, int[]> list = s => s == "-" ? new int[0] : s.Split(',').Select(int.Parse).ToArray();
            int[] playing, desk, windowed;
            var pid = new List<int>(); var ppid = new List<int>(); var start = new List<long>();
            try {
                playing = list(args[2]); desk = list(args[3]); windowed = list(args[4]);
                foreach (var a in args.Skip(5)) {
                    var f = a.Split(':');
                    if (f.Length != 3) return 254;
                    pid.Add(int.Parse(f[0])); ppid.Add(int.Parse(f[1])); start.Add(long.Parse(f[2]));
                }
            } catch (FormatException) { return 254; } catch (OverflowException) { return 254; }
            Console.WriteLine("found=" + MediaOnDesk(playing, desk, windowed, pid.ToArray(), ppid.ToArray(), start.ToArray()));
            return 0;
        }
        if (args.Length == 5 && args[1] == "game")
            return IsGame(args[2] == "-" ? "" : args[2], args[3], args[4] == "-" ? "" : args[4]) ? 1 : 0;
        uint ds;
        if (args.Length == 3 && args[1] == "display-state" && uint.TryParse(args[2], out ds)) return IsOn(ds) ? 1 : 0;
        if (args.Length >= 5 && args[1] == "step") {
            int act, stage; int[] replies;
            if (!int.TryParse(args[2], out act) || act < 0 || act > 3 || !ParseStage(args[3], out stage)) return 254;
            try { replies = args.Skip(4).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
            int next = 0; var early = new List<string>();
            int left = Step((Act)act, stage, (e, v) => { early.Add(e ? "1" : "0"); return replies[Math.Min(next++, replies.Length - 1)]; });
            Console.WriteLine("early=" + string.Join(",", early));
            return left;
        }
        if (args.Length >= 3 && args[1] == "wakes") {
            int[] reads; int left = StageAll;
            try { reads = args.Skip(2).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
            foreach (int read in reads) left = Step(Act.On, StageAll, (e, v) => v < 0 ? read : 1);
            return left;
        }
        if (args.Length >= 6 && args[1] == "begin") {
            int act, stage, delay; int[] replies;
            if (!int.TryParse(args[2], out act) || act < 0 || act > 3 || !ParseStage(args[3], out stage)
                || !int.TryParse(args[4], out delay) || delay < 0) return 254;
            try { replies = args.Skip(5).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
            int next = 0, left = stage;
            var finished = new ManualResetEvent(false);
            Func<bool, int, int> slow = (e, v) => { Thread.Sleep(delay); return replies[Math.Min(next++, replies.Length - 1)]; };
            var clock = Stopwatch.StartNew();
            bool started = Begin((Act)act, stage, slow, s => { left = s; finished.Set(); });
            long returned = clock.ElapsedMilliseconds;
            bool second = Begin((Act)act, stage, slow, s => { });
            Console.WriteLine("started=" + (started ? 1 : 0) + " returned_ms=" + returned + " second=" + (second ? 1 : 0));
            if (!started) return stage;
            if (!finished.WaitOne(30000)) return 253;
            bool third = false;   // the worker is free again once done (it lets go right after `done`)
            for (int i = 0; i < 100 && !third; i++) { third = Begin((Act)act, left, (e, v) => 1, s => { }); if (!third) Thread.Sleep(20); }
            Console.WriteLine("third=" + (third ? 1 : 0));
            return left;
        }
        if (args.Length >= 3 && args[1] == "combine" && (args[2] == "set" || args[2] == "read")) {
            int[] replies;
            try { replies = args.Skip(3).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
            int r = Combine(args[2] == "set", replies);
            return r < 0 ? 255 : r;
        }
        if (args.Length >= 5 && args[1] == "after") {
            int was, left; KeyValuePair<string, int>[][] script;
            if (!ParseStage(args[2], out was) || !ParseStage(args[3], out left)) return 254;
            try {
                script = args.Skip(4).Select(a => a == "moot" ? null : a.Split(',').Select((v, i) => new KeyValuePair<string, int>("DISPLAY" + (i + 1), int.Parse(v))).ToArray()).ToArray();
            } catch (Exception) { return 254; }
            int at = 0, sent = 0;
            var said = After(was, left, () => script[Math.Min(at++, script.Length - 1)], () => sent++,
                () => script[Math.Min(at, script.Length - 1)] == null, 0);
            Console.WriteLine("sent=" + sent + " said=" + (said ?? "-"));
            return 0;
        }
        int kept;
        if (args.Length == 4 && args[1] == "remember" && ParseStage(args[3], out kept)) { Remember(args[2], kept); return 0; }
        if (args.Length == 4 && args[1] == "recall" && (args[3] == "0" || args[3] == "1")) return Recall(args[2], args[3] == "1");
        if (args.Length == 4 && args[1] == "take-over" && (args[3] == "0" || args[3] == "1")) { StageFile = args[2]; TakeOver(args[3] == "1"); return Stage; }
        if (args.Length == 4 && args[1] == "standby-killed" && (args[3] == "0" || args[3] == "1")) {
            StageFile = args[2];
            PowerRemembered((e, v) => { Environment.Exit(9); return 1; }, args[3] == "1", PowerStandby);
        }
        if (args.Length == 2 && args[1] == "read") {
            TvDisplay.Load(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "tv.cfg"));   // which displays are the desk
            var each = PowerEach();
            int state = Combine(false, each.Select(m => m.Value).ToArray());
            var media = MediaNow();
            Console.WriteLine("power=" + state + " timeout=" + TimeoutSeconds() + " idle=" + Math.Round(IdleSeconds())
                + " media=" + (media == null ? "-" : media.Replace(' ', '_'))
                + " desk=" + DeskArea.Screens().Length + " early=" + EarlyScreens().Length + " has_early=" + (HasEarly() ? 1 : 0)
                + " each=" + EachText(each));
            return state < 0 ? 255 : 0;
        }
        return 254;
    }

    [DllImport("user32.dll")] static extern IntPtr MonitorFromPoint(N.POINT p, uint flags);
    [DllImport("dxva2.dll")] static extern bool GetNumberOfPhysicalMonitorsFromHMONITOR(IntPtr hMon, out uint n);
    [DllImport("dxva2.dll")] static extern bool GetPhysicalMonitorsFromHMONITOR(IntPtr hMon, uint n, [Out] PHYSICAL_MONITOR[] arr);
    [DllImport("dxva2.dll")] static extern bool DestroyPhysicalMonitor(IntPtr h);
    [DllImport("dxva2.dll")] static extern bool GetVCPFeatureAndVCPFeatureReply(IntPtr h, byte code, IntPtr type, out uint cur, out uint max);
    [DllImport("dxva2.dll")] static extern bool SetVCPFeature(IntPtr h, byte code, uint value);
    [DllImport("user32.dll")] static extern bool GetLastInputInfo(ref LASTINPUTINFO li);
    [DllImport("user32.dll")] public static extern IntPtr RegisterPowerSettingNotification(IntPtr recipient, ref Guid setting, uint flags);
    [DllImport("powrprof.dll")] static extern uint PowerGetActiveScheme(IntPtr root, out IntPtr scheme);
    [DllImport("powrprof.dll")] static extern uint PowerReadACValueIndex(IntPtr root, IntPtr scheme, ref Guid sub, ref Guid setting, out uint value);
    [DllImport("kernel32.dll")] static extern IntPtr LocalFree(IntPtr h);
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] struct PHYSICAL_MONITOR {
        public IntPtr Handle;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string Description;
    }
    [StructLayout(LayoutKind.Sequential)] struct LASTINPUTINFO { public uint Size, Time; }

    static bool ParseStage(string s, out int stage) {
        return int.TryParse(s, out stage) && stage >= StageNone && stage <= StageAll;
    }

    // The desk monitors Stage Early puts in standby: every desk monitor but the primary.
    static Screen[] EarlyScreens() { return DeskArea.Screens().Where(s => !s.Primary).ToArray(); }
    public static bool HasEarly() { return EarlyScreens().Length > 0; }

    // VCP 0xD6 on the desk monitors (DeskArea: every display but the TV; with `early`, all of them
    // but the primary): value -1 reads it, any other sets it. The replies are folded into one by
    // Combine.
    public static int Power(bool early, int value) {
        return Combine(value >= 0, (early ? EarlyScreens() : DeskArea.Screens()).Select(s => ScreenPower(s, value)).ToArray());
    }

    static int ScreenPower(Screen s, int value) {
        var c = new N.POINT { X = s.Bounds.X + s.Bounds.Width / 2, Y = s.Bounds.Y + s.Bounds.Height / 2 };
        return OnePower(MonitorFromPoint(c, 0 /*MONITOR_DEFAULTTONULL*/), value);
    }

    // Every desk monitor by its display name, with its own VCP 0xD6 (-1 for no answer). Read-only.
    public static KeyValuePair<string, int>[] PowerEach() {
        return DeskArea.Screens().Select(s => new KeyValuePair<string, int>(s.DeviceName.Substring(s.DeviceName.LastIndexOf('\\') + 1), ScreenPower(s, -1))).ToArray();
    }

    // Pure: one answer from each desk monitor's. A set (1 done, -1 refused) is done when any monitor
    // took it, since a monitor without DDC/CI simply stays on. A read is -1 when none answered, the
    // first answer that is not on when there is one (so a wake is retried until every monitor is
    // on), else on.
    public static int Combine(bool set, int[] replies) {
        if (set) return replies.Any(r => r == 1) ? 1 : -1;
        var answered = replies.Where(r => r >= 0).ToArray();
        if (answered.Length == 0) return -1;
        return answered.Any(r => r != PowerOn) ? answered.First(r => r != PowerOn) : PowerOn;
    }

    // VCP 0xD6 on one monitor: value -1 reads it, any other sets it (1 done). -1 on failure.
    static int OnePower(IntPtr mon, int value) {
        uint n;
        if (mon == IntPtr.Zero || !GetNumberOfPhysicalMonitorsFromHMONITOR(mon, out n) || n == 0) return -1;
        var arr = new PHYSICAL_MONITOR[n];
        if (!GetPhysicalMonitorsFromHMONITOR(mon, n, arr)) return -1;
        try {
            if (value >= 0) return SetVCPFeature(arr[0].Handle, 0xD6, (uint)value) ? 1 : -1;
            uint cur, max;
            return GetVCPFeatureAndVCPFeatureReply(arr[0].Handle, 0xD6, IntPtr.Zero, out cur, out max) ? (int)cur : -1;
        } finally { foreach (var m in arr) DestroyPhysicalMonitor(m.Handle); }
    }

    public static Guid ConsoleDisplayState = new Guid("6fe69556-704a-47a0-8f24-c28d936fda47");

    // Pure: the display state a PBT_POWERSETTINGCHANGE carries, as DisplayOn. 0 is off, 1 on and 2
    // dimmed: dimmed is Windows' own timeout under way, not a hold, so it is not "on".
    public static bool IsOn(uint state) { return state == 1; }

    // The active power plan's monitor timeout on mains power, in seconds; 0 = never (or unreadable).
    public static int TimeoutSeconds() {
        IntPtr scheme;
        if (PowerGetActiveScheme(IntPtr.Zero, out scheme) != 0) return 0;
        try {
            var sub = new Guid("7516b95f-f776-4464-8c53-06167f40cc99");      // GUID_VIDEO_SUBGROUP
            var setting = new Guid("3c0bc021-c8a8-4e07-a973-6b14cbcb2b7e");  // VIDEOIDLE
            uint v;
            return PowerReadACValueIndex(IntPtr.Zero, scheme, ref sub, ref setting, out v) == 0 ? (int)v : 0;
        } finally { LocalFree(scheme); }
    }

    // Seconds since the last keyboard or mouse input, or controller press (LastPad): Windows'
    // idle clock does not see a controller.
    public static double IdleSeconds() {
        var li = new LASTINPUTINFO { Size = 8 };
        double kbm = GetLastInputInfo(ref li) ? unchecked((uint)Environment.TickCount - li.Time) / 1000.0 : 0;
        return Math.Min(kbm, (DateTime.Now - LastPad).TotalSeconds);
    }
}

// A video on a desk monitor, seen by its picture. Sound alone (DeskBlank.MediaOnDesk) misses a
// muted video, and a browser does not hold the displays on for one either, so Windows' own timeout
// took the desk dark under it. Near and past that timeout the desk monitors are read a few times a
// second for two seconds: a patch of the picture that changes from nearly every frame to the next
// is a video. A caret, a spinner or a line of terminal output changes too little or too seldom.
// Nothing read is kept. Neither sense is enough alone: a video whose picture hardly moves (Chrome,
// ten minutes on 2026-12-15) is only heard. While either says media plays, the helper holds the
// displays on itself (HoldDisplays), and every minute of the case, the desk lit or dark, goes to
// desk-video.log, which checks/desk_media.py reads.
static class DeskVideo {
    public const int Cols = 96, Rows = 60, Frames = 9, GapMs = 220;
    public const int Delta = 2;          // grey levels (of 255) a cell's average must move between two frames
    public const int MinCells = 40;      // 0.7 % of one monitor's grid
    // Seconds media still counts after it was last seen, and how long before the timeout looking
    // starts. A look at a still scene sees nothing: on a live stream 5 looks of 20 did (2026-12-14),
    // and between two videos there is no sound either.
    public const double Hold = 180, Ahead = 120;
    public const double LookEvery = 10, SampleEvery = 60;

    public sealed class Seen { public DateTime At; public string App; public int Cells; public bool Game; }
    public static volatile Seen Latest;  // the last video seen; written by Begin's worker
    static int looking = 0;              // 1 while a look runs on its worker
    static DateTime looked = DateTime.MinValue, sampled = DateTime.MinValue, released = DateTime.MinValue;
    static DateTime soundAt = DateTime.MinValue;
    static string soundApp;
    static bool soundGame = false, sampledLit = true;
    static Func<string> hear = DeskBlank.MediaNow;   // the app playing sound on the desk; the `tick` mode may name one
    static volatile bool holding = false;
    static string dir = Cfg.Dir;         // desk-video.log's folder, and the area looked at (null: the
    static Rectangle[] area = null;      // desk monitors); the `tick` mode alone sets them

    // Pure: the cells that changed by Delta or more in at least three quarters of the steps from
    // one frame to the next. Fewer than three frames, or frames of unequal size, show nothing.
    public static int[] Steady(byte[][] frames) {
        if (frames.Length < 3 || frames.Any(f => f == null || f.Length != frames[0].Length)) return new int[0];
        int steps = frames.Length - 1;
        var found = new List<int>();
        for (int c = 0; c < frames[0].Length; c++) {
            int changed = 0;
            for (int s = 0; s < steps; s++) if (Math.Abs(frames[s + 1][c] - frames[s][c]) >= Delta) changed++;
            if (changed * 4 >= steps * 3) found.Add(c);
        }
        return found.ToArray();
    }

    // Pure: is the desk's sound read? From Ahead of the timeout while the desk is lit. Once it is
    // dark, only sound going on from before is: that is a desk that went dark under media, which the
    // log must show. Sound that starts on a dark desk (a notification) turned nothing off, and a
    // desk that went dark rightly did so at least Hold after the last media.
    public static bool Hears(double idle, double timeout, bool lit, double sinceMedia) {
        return timeout > 0 && idle >= timeout - Ahead && (lit || sinceMedia < Hold);
    }

    // Pure: does the helper hold the displays on itself? While media plays and for Hold after, from
    // Ahead of the timeout. Never taken on displays already off, nor under our own standby.
    public static bool Holds(double idle, double timeout, bool displayOn, bool blanked, bool held, double sinceMedia) {
        return timeout > 0 && idle >= timeout - Ahead && !blanked && (displayOn || held) && sinceMedia < Hold;
    }

    // Pure: is it time to look at the desk's picture? From Ahead of the timeout, so a video is
    // known before Windows or the helper acts on it. With the desk dark, only just after media
    // was seen or heard: that is a desk that went dark under it, which the log must show.
    public static bool LookDue(double idle, double timeout, bool lit, double sinceSeen, double sinceLook) {
        if (timeout <= 0 || idle < timeout - Ahead || sinceLook < LookEvery) return false;
        return lit || sinceSeen < Hold + 2 * SampleEvery;
    }

    // Pure: does media keep the desk on? While it plays and for Hold after, then for Grace after
    // the helper let the displays go: Windows may be switching them off just then, and a DDC/CI
    // standby sent on top of that is what left a Dell with half a picture on 2026-12-14.
    public static bool KeepsOn(double sinceMedia, double sinceRelease) {
        return sinceMedia < Hold || sinceRelease < DeskBlank.Grace;
    }

    // Pure: one line of desk-video.log. `power`: the desk monitors' VCP 0xD6 (DeskBlank.Power);
    // `held`: the helper holds the displays on. The check counts only lines that say it: helpers
    // before it wrote nothing once the desk went dark under media they only heard.
    public static string Sample(int power, bool displayOn, double idle, double timeout, string app, bool video, bool sound, bool game, bool held) {
        return "power=" + power + " display=" + (displayOn ? "on" : "off") + " idle=" + Math.Round(idle) + " timeout=" + Math.Round(timeout)
            + " app=" + (app ?? "-").Replace(' ', '_') + " video=" + (video ? 1 : 0) + " sound=" + (sound ? 1 : 0) + " game=" + (game ? 1 : 0)
            + " held=" + (held ? 1 : 0);
    }

    // One monitor's picture as Cols x Rows grey cells, each the average of its pixels; null when
    // the screen cannot be read (a locked or secure desktop).
    static byte[] Grab(Rectangle r) {
        try {
            using (var b = new Bitmap(Cols, Rows, System.Drawing.Imaging.PixelFormat.Format32bppRgb)) {
                using (var g = Graphics.FromImage(b)) {
                    IntPtr to = g.GetHdc(), from = GetDC(IntPtr.Zero);
                    try {
                        SetStretchBltMode(to, 4 /*HALFTONE: averages*/);
                        if (!StretchBlt(to, 0, 0, Cols, Rows, from, r.X, r.Y, r.Width, r.Height, 0x00CC0020 /*SRCCOPY*/)) return null;
                    } finally { ReleaseDC(IntPtr.Zero, from); g.ReleaseHdc(to); }
                }
                var cells = new byte[Cols * Rows];
                for (int i = 0; i < cells.Length; i++) {
                    var c = b.GetPixel(i % Cols, i / Cols);
                    cells[i] = (byte)((c.R * 3 + c.G * 6 + c.B) / 10);
                }
                return cells;
            }
        } catch (Exception) { return null; }
    }

    // The video on these monitors now, null for none: the app whose window shows the most moving
    // cells, at least MinCells; a game only when nothing else does (one on the other desk monitor
    // moves more than the video beside it). Takes about two seconds; never on the helper's thread.
    public static Seen Look(Rectangle[] monitors) {
        var frames = monitors.Select(m => new byte[Frames][]).ToArray();
        for (int f = 0; f < Frames; f++) {
            if (f > 0) Thread.Sleep(GapMs);
            for (int m = 0; m < monitors.Length; m++) frames[m][f] = Grab(monitors[m]);
        }
        var cells = new Dictionary<int, int>();
        for (int m = 0; m < monitors.Length; m++) {
            var r = monitors[m];
            foreach (int c in Steady(frames[m])) {
                var at = new N.POINT { X = r.X + (2 * (c % Cols) + 1) * r.Width / (2 * Cols), Y = r.Y + (2 * (c / Cols) + 1) * r.Height / (2 * Rows) };
                uint pid; N.GetWindowThreadProcessId(N.GetAncestor(N.WindowFromPoint(at), 2), out pid);
                int had; cells.TryGetValue((int)pid, out had); cells[(int)pid] = had + 1;
            }
        }
        Seen game = null;
        foreach (var app in cells.Where(kv => kv.Value >= MinCells).OrderByDescending(kv => kv.Value)) {
            string name = "pid " + app.Key, path = "";
            try { using (var p = Process.GetProcessById(app.Key)) { name = p.ProcessName; try { path = p.MainModule.FileName; } catch (Exception) { } } } catch (Exception) { }
            var seen = new Seen { At = DateTime.Now, App = name, Cells = app.Value, Game = DeskBlank.IsGame(path, name, Game.Process) };
            if (!seen.Game) return seen;
            game = game ?? seen;
        }
        return game;
    }

    static double Since(DateTime t) { return (DateTime.Now - t).TotalSeconds; }

    // Once a tick, on the helper's thread: reads the desk's sound, starts a look when one is due,
    // and returns the app whose media keeps the desk on, null for none.
    public static string Tick(double idle, double timeout, bool displayOn, bool blanked) {
        bool near = timeout > 0 && idle >= timeout - Ahead, lit = displayOn && !blanked;
        var seen = Latest;
        // a game keeps the desk on by being focused or by its sound, as before; its picture is not media
        double sinceVideo = seen == null || seen.Game ? double.MaxValue : Since(seen.At);
        string sound = Hears(idle, timeout, lit, Math.Min(sinceVideo, Since(soundAt))) ? hear() : null;
        if (sound != null) { soundAt = DateTime.Now; soundApp = sound; soundGame = DeskBlank.MediaGame; }
        // Chrome holds the displays on only for a video it can see; a game does so itself
        HoldDisplays(Holds(idle, timeout, displayOn, blanked, holding, Math.Min(sinceVideo, soundGame ? double.MaxValue : Since(soundAt))));
        if (LookDue(idle, timeout, lit, Math.Min(sinceVideo, Since(soundAt)), Since(looked))) {
            looked = DateTime.Now;
            Begin(area ?? DeskArea.Screens().Select(s => s.Bounds).ToArray(), idle, timeout, displayOn, lit, sound, soundGame);
        }
        if (!near || !KeepsOn(Math.Min(sinceVideo, Since(soundAt)), Since(released))) return null;
        return seen != null && sinceVideo <= Since(soundAt) ? seen.App : soundApp ?? "a video";
    }

    // Looks on a worker, then records the sample when one is due: each SampleEvery, and at once
    // when the desk went dark or lit since the last. False while one still runs.
    static bool Begin(Rectangle[] monitors, double idle, double timeout, bool displayOn, bool lit, string sound, bool soundIsGame) {
        if (Interlocked.CompareExchange(ref looking, 1, 0) != 0) return false;
        new Thread(() => {
            try {
                var found = Look(monitors);
                if (found != null) Latest = found;
                if ((found == null && sound == null) || idle < timeout + DeskBlank.Grace || (Since(sampled) < SampleEvery && lit == sampledLit)) return;
                sampled = DateTime.Now; sampledLit = lit;
                // another app's moving picture (a game, a busy terminal) never stands for the media heard beside it
                bool picture = found != null && (sound == null || soundIsGame || found.App == sound);
                Record(Sample(DeskBlank.Power(false, -1), displayOn, idle, timeout, picture ? found.App : sound, picture, sound != null,
                    picture ? found.Game : soundIsGame, holding));
            } catch (Exception ex) { Cfg.Warn("looking for a video on the desk failed: " + ex.Message); }
            finally { Interlocked.Exchange(ref looking, 0); }
        }) { IsBackground = true, Name = "desk-video" }.Start();
        return true;
    }

    // Keeps Windows from switching the displays off while media plays on the desk. A call only
    // when it changes; always from the helper's thread, since Windows keeps the hold per thread.
    public static void HoldDisplays(bool on) {
        if (on == holding) return;
        holding = on;
        if (!on) released = DateTime.Now;
        SetThreadExecutionState(on ? 0x80000002 /*ES_CONTINUOUS | ES_DISPLAY_REQUIRED*/ : 0x80000000);
        Cfg.Log(on ? "media is playing on the desk -> holding the displays on" : "no media on the idle desk any more -> the displays may switch off");
    }

    // One line a minute, only while media plays on an idle desk: years before its size matters.
    static void Record(string line) {
        Directory.CreateDirectory(dir);
        File.AppendAllText(Path.Combine(dir, "desk-video.log"), DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + line + Environment.NewLine);
    }

    [DllImport("user32.dll")] static extern IntPtr GetDC(IntPtr h);
    [DllImport("user32.dll")] static extern int ReleaseDC(IntPtr h, IntPtr dc);
    [DllImport("gdi32.dll")] static extern int SetStretchBltMode(IntPtr dc, int mode);
    [DllImport("gdi32.dll")] static extern bool StretchBlt(IntPtr to, int x, int y, int w, int h, IntPtr from, int sx, int sy, int sw, int sh, uint rop);
    [DllImport("kernel32.dll")] static extern uint SetThreadExecutionState(uint flags);

    static double Num(string s) { return double.Parse(s, System.Globalization.CultureInfo.InvariantCulture); }

    // `TvShell.exe desk-video look`: the live desk, read-only: prints `app=<name|-> cells=<n> game=<0|1>`.
    // `TvShell.exe desk-video area <x,y,w,h>`: the same for one area of the screen.
    // `TvShell.exe desk-video steady <hex frame>...`: prints `steady=<cell,...|->` (two digits a cell).
    // `TvShell.exe desk-video due <idle> <timeout> <lit> <since seen> <since look>`: exits 1 to look.
    // `TvShell.exe desk-video keeps <since media> <since release>`: exits 1 when the desk stays on.
    // `TvShell.exe desk-video hears <idle> <timeout> <lit> <since media>`: exits 1 when sound is read.
    // `TvShell.exe desk-video holds <idle> <timeout> <display on> <blanked> <held> <since media>`:
    //     exits 1 when the helper holds the displays on.
    // `TvShell.exe desk-video tick <folder> <x,y,w,h> <idle> <timeout> <ticks> <sound app|-> <lit ticks>`:
    //     Tick, once a second, on one area as if the desk were that idle, that app were playing
    //     sound there (- for none) and Windows switched the displays off after <lit ticks>;
    //     desk-video.log goes to <folder>, never to the real one, which is evidence. Prints
    //     `keeps=<app|-> holding=<0|1>` after the last.
    // `TvShell.exe desk-video sample <power> <display on> <idle> <timeout> <app> <video> <sound> <game> <held>`.
    // Exit 0 otherwise; 254 on bad arguments.
    public static int Cli(string[] args) {
        var what = args.Length > 1 ? args[1] : "";
        try {
            if ((what == "look" && args.Length == 2) || (what == "area" && args.Length == 3)) {
                Rectangle[] monitors;
                if (what == "look") {
                    TvDisplay.Load(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "tv.cfg"));
                    monitors = DeskArea.Screens().Select(s => s.Bounds).ToArray();
                } else {
                    var r = args[2].Split(',').Select(int.Parse).ToArray();
                    if (r.Length != 4) return 254;
                    monitors = new[] { new Rectangle(r[0], r[1], r[2], r[3]) };
                }
                var seen = Look(monitors);
                Console.WriteLine(seen == null ? "app=- cells=0 game=0" : "app=" + seen.App.Replace(' ', '_') + " cells=" + seen.Cells + " game=" + (seen.Game ? 1 : 0));
                return 0;
            }
            if (what == "steady") {
                var found = Steady(args.Skip(2).Select(a => Enumerable.Range(0, a.Length / 2).Select(i => Convert.ToByte(a.Substring(2 * i, 2), 16)).ToArray()).ToArray());
                Console.WriteLine("steady=" + (found.Length == 0 ? "-" : string.Join(",", found)));
                return 0;
            }
            if (what == "due" && args.Length == 7) return LookDue(Num(args[2]), Num(args[3]), args[4] == "1", Num(args[5]), Num(args[6])) ? 1 : 0;
            if (what == "keeps" && args.Length == 4) return KeepsOn(Num(args[2]), Num(args[3])) ? 1 : 0;
            if (what == "hears" && args.Length == 6) return Hears(Num(args[2]), Num(args[3]), args[4] == "1", Num(args[5])) ? 1 : 0;
            if (what == "holds" && args.Length == 8) return Holds(Num(args[2]), Num(args[3]), args[4] == "1", args[5] == "1", args[6] == "1", Num(args[7])) ? 1 : 0;
            if (what == "tick" && args.Length == 9) {
                var r = args[3].Split(',').Select(int.Parse).ToArray();
                if (r.Length != 4) return 254;
                dir = args[2]; area = new[] { new Rectangle(r[0], r[1], r[2], r[3]) };
                TvDisplay.Load(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "tv.cfg"));
                double idle = Num(args[4]), timeout = Num(args[5]);
                string keeps = null, heard = args[7] == "-" ? null : args[7];
                hear = () => heard;
                int ticks = int.Parse(args[6]), litTicks = int.Parse(args[8]);
                for (int i = 0; i < ticks; i++) { keeps = Tick(idle, timeout, i < litTicks, false); Thread.Sleep(1000); }
                Console.WriteLine("keeps=" + (keeps ?? "-").Replace(' ', '_') + " holding=" + (holding ? 1 : 0));
                return 0;
            }
            if (what == "sample" && args.Length == 11) {
                Console.WriteLine(Sample(int.Parse(args[2]), args[3] == "1", Num(args[4]), Num(args[5]), args[6], args[7] == "1", args[8] == "1", args[9] == "1", args[10] == "1"));
                return 0;
            }
        } catch (FormatException) { } catch (OverflowException) { }
        return 254;
    }
}

// What the owner watches on Tubi and Prime Video, once a minute, in tv-watch.log: the evidence of
// the tubi-prime check (checks/tubi_prime.py). An app left open says nothing: Tubi has shown a
// blank film and Prime Video can sit on its sign-in. The picture cannot be asked either: a film
// Chrome plays under DRM reads as black from the screen while it plays (Tubi, 2026-12-25). So a
// Tubi film plays while its player page is open and its browser is making sound (a paused or blank
// one is silent), and a Prime Video one while Kodi's position in it moves.
static class TvWatch {
    public const double Every = 60;
    const int GapMs = 2000;              // between the two readings of Kodi's position
    static int looking = 0;              // 1 while a look runs on its worker
    static DateTime looked = DateTime.MinValue;
    static string dir = Cfg.Dir;         // tv-watch.log's folder; the `tick` mode alone sets it
    static string otherVideo = "";       // the last video in Kodi traced as not Prime Video's

    // Pure: the film whose player page this window title names, null for any other page. Kiosk
    // Chrome's title is the address; a preview plays on the browsing pages, never on this one.
    public static string TubiFilm(string title) {
        var m = System.Text.RegularExpressions.Regex.Match(title ?? "", @"tubitv\.com/ott/player/(\d+)");
        return m.Success ? m.Groups[1].Value : null;
    }

    // Pure: is this Player.GetItem answer a Prime Video title? By the add-on's own address, or by
    // the Amazon servers its stream comes from, whichever of the two Kodi names.
    public static bool IsPrime(string item) {
        return System.Text.RegularExpressions.Regex.IsMatch(item ?? "", @"plugin\.video\.amazon|aiv-cdn|pv-cdn|amazonvideo");
    }

    // Pure: the position in a Player.GetProperties answer in milliseconds, -1 when it has none.
    public static long Position(string answer) {
        var time = System.Text.RegularExpressions.Regex.Match(answer ?? "", "\"time\":\\{([^}]*)\\}");
        if (!time.Success) return -1;
        long total = 0;
        foreach (var unit in new[] { "hours:3600000", "minutes:60000", "seconds:1000", "milliseconds:1" }) {
            var part = unit.Split(':');
            var m = System.Text.RegularExpressions.Regex.Match(time.Groups[1].Value, "\"" + part[0] + "\":(\\d+)");
            if (!m.Success) return -1;
            total += long.Parse(m.Groups[1].Value) * long.Parse(part[1]);
        }
        return total;
    }

    public static string Sample(string service, bool playing, string title) {
        return "service=" + service + " playing=" + (playing ? 1 : 0) + " title=" + title;
    }

    // Tubi's line, null when no film is open.
    static string Tubi() {
        var w = WebApp.ForMode("tubi").Window();
        if (w == IntPtr.Zero) return null;
        var title = new StringBuilder(256); N.GetWindowText(w, title, 256);
        var film = TubiFilm(title.ToString());
        if (film == null) return null;
        uint browser; N.GetWindowThreadProcessId(w, out browser);
        return Sample("tubi", DeskBlank.Sounds((int)browser), film);
    }

    // Prime Video's line, null when Kodi has no video of its open.
    static string Prime(int gapMs) {
        int player = KodiLauncher.VideoPlayer();
        if (player < 0) return null;
        var item = KodiLauncher.Rpc("Player.GetItem", "{\"playerid\":" + player + ",\"properties\":[\"file\",\"mediapath\"]}");
        if (!IsPrime(item)) {
            // Named, so a Prime Video title IsPrime does not know shows in the trace.
            if (item != otherVideo) { otherVideo = item; Trace.Write("kodi", "a video, not Prime Video's: " + (item.Length > 400 ? item.Substring(0, 400) : item).Replace("\n", " ")); }
            return null;
        }
        Func<long> at = () => Position(KodiLauncher.Rpc("Player.GetProperties", "{\"playerid\":" + player + ",\"properties\":[\"time\"]}"));
        long first = at(); Thread.Sleep(gapMs);
        return Sample("prime", first >= 0 && at() > first, "-");
    }

    // Once a tick; Kodi is asked on a worker, since it may take seconds to answer. Tubi's window is
    // looked for here: WebAppLauncher.IsBrowser keeps what it found for the helper's thread alone.
    public static void Tick(Func<bool> kodiOpen) {
        if ((DateTime.Now - looked).TotalSeconds < Every || Interlocked.CompareExchange(ref looking, 1, 0) != 0) return;
        looked = DateTime.Now;
        string tubi = null; bool kodi = false;
        try { tubi = Tubi(); kodi = kodiOpen(); }
        finally { if (tubi == null && !kodi) Interlocked.Exchange(ref looking, 0); }
        if (tubi == null && !kodi) return;
        new Thread(() => {
            try {
                var lines = new[] { tubi, kodi ? Prime(GapMs) : null }.Where(l => l != null).ToArray();
                if (lines.Length == 0) return;
                Directory.CreateDirectory(dir);
                // a line a minute, only while a film is open: years before its size matters
                File.AppendAllText(Path.Combine(dir, "tv-watch.log"), string.Concat(lines.Select(l => DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss") + " " + l + Environment.NewLine)));
            } catch (Exception ex) { Cfg.Warn("reading what plays on the TV failed: " + ex.Message); }
            finally { Interlocked.Exchange(ref looking, 0); }
        }) { IsBackground = true, Name = "tv-watch" }.Start();
    }

    // `TvShell.exe tv-watch film <window title>`: prints `film=<id|->`.
    // `TvShell.exe tv-watch sounds <pid>`: exits 1 when that browser is making sound, 0 when not.
    // `TvShell.exe tv-watch tubi`: prints Tubi's line now, or `-`.
    // `TvShell.exe tv-watch prime <port> <gap ms>`: prints the line for the Kodi on that port, or `-`.
    // `TvShell.exe tv-watch tick <folder> <port>`: two ticks with a Kodi on that port, the log in
    //     <folder>, never the real one, which is evidence.
    // Exit 0 otherwise; 254 on bad arguments.
    public static int Cli(string[] args) {
        var what = args.Length > 1 ? args[1] : "";
        int n;
        if (what == "film" && args.Length == 3) { Console.WriteLine("film=" + (TubiFilm(args[2]) ?? "-")); return 0; }
        if (what == "sounds" && args.Length == 3 && int.TryParse(args[2], out n)) return DeskBlank.Sounds(n) ? 1 : 0;
        if (what == "tubi" && args.Length == 2) { Console.WriteLine(Tubi() ?? "-"); return 0; }
        if (what == "prime" && args.Length == 4 && int.TryParse(args[2], out KodiLauncher.rpcPort) && int.TryParse(args[3], out n) && n >= 0) {
            Console.WriteLine(Prime(n) ?? "-"); return 0;
        }
        if (what == "tick" && args.Length == 4 && int.TryParse(args[3], out KodiLauncher.rpcPort)) {
            dir = args[2];
            Tick(() => true); Tick(() => true);   // the second is within the minute: nothing more
            while (looking != 0) Thread.Sleep(50);
            return 0;
        }
        return 254;
    }
}

static class Pad {
    // Report id plus three button bytes, Home and Capture masked off (Home opens Steam's menu), or
    // null for a report that carries no buttons this reads.
    public static byte[] Buttons(byte[] rep) {
        byte[] b = null;
        if (rep.Length >= 12 && rep[0] == 0x30) b = new[] { rep[0], rep[3], rep[4], rep[5] };      // full: right, shared, left
        else if (rep.Length >= 4 && rep[0] == 0x3F) b = new[] { rep[0], rep[1], rep[2], rep[3] };  // simple: buttons, buttons, hat
        if (b != null) b[2] &= unchecked((byte)~0x30);
        return b;
    }

    // `prev` is the last report that had buttons (null before the first).
    public static bool Pressed(byte[] prev, byte[] rep) {
        var cur = Buttons(rep);
        if (cur == null) return false;
        // A deliberate stick push counts (12-bit sticks, centre ~2048), far beyond drift - once, when
        // it is pushed. Counting every report while it was held made a held stick 30 presses a
        // second, each one a full focus decision on the helper's thread, which fell half a minute
        // behind and held up the desk keyboard with it.
        if (cur[0] == 0x30 && (Pushed(rep) & ~(prev == null ? 0 : Pushed(prev))) != 0) return true;
        var old = prev == null ? null : Buttons(prev);
        if (old == null || old[0] != cur[0]) return false;
        if (cur[0] == 0x3F) {
            // byte 3 is the d-pad as a direction (0-7), 8 when centred: not a bit field.
            if ((cur[1] & ~old[1]) != 0 || (cur[2] & ~old[2]) != 0) return true;
            return cur[3] != old[3] && cur[3] != 8;
        }
        for (int i = 1; i < 4; i++) if ((cur[i] & ~old[i]) != 0) return true;
        return false;
    }

    // The stick directions pushed past 900 in a full report, one bit each (left stick left, right,
    // down, up, then the right stick's); 0 for any other report.
    public static int Pushed(byte[] rep) {
        if (rep.Length < 12 || rep[0] != 0x30) return 0;
        int lx = rep[6] | ((rep[7] & 0xF) << 8), ly = (rep[7] >> 4) | (rep[8] << 4);
        int rx = rep[9] | ((rep[10] & 0xF) << 8), ry = (rep[10] >> 4) | (rep[11] << 4);
        int[] axes = { lx, ly, rx, ry };
        int bits = 0;
        for (int i = 0; i < 4; i++) {
            if (axes[i] < 2048 - 900) bits |= 1 << (2 * i);
            if (axes[i] > 2048 + 900) bits |= 2 << (2 * i);
        }
        return bits;
    }

    // `TvShell.exe pad-press <prev hex|-> <report hex>`: exits 1 for a press, 0 for none, 254 on
    // bad arguments. Lets the tests exercise Pressed without a controller.
    public static int Cli(string[] args) {
        if (args.Length != 3) return 254;
        byte[] prev = null, rep;
        if (args[1] != "-" && (prev = Hex(args[1])) == null) return 254;
        if ((rep = Hex(args[2])) == null || rep.Length == 0) return 254;
        return Pressed(prev, rep) ? 1 : 0;
    }

    public static byte[] Hex(string s) {
        if (s.Length % 2 != 0) return null;
        var b = new byte[s.Length / 2];
        for (int i = 0; i < b.Length; i++)
            if (!byte.TryParse(s.Substring(i * 2, 2), System.Globalization.NumberStyles.HexNumber, null, out b[i])) return null;
        return b;
    }
}

// The trace, `trace.log` beside tvshell.log: what the controller sent, what each press made the
// helper do and why, every focus change, and what the TV showed, each written when it changes.
// tvshell.log is the story and the health check's contract; this is the evidence behind it, for
// whoever has to find out why the couch got stuck. Nothing reads it automatically. It names desk
// windows by process only, like tvshell.log: their titles are the person's business.
static class Trace {
    public static string Dir = Cfg.Dir;
    public static long Max = 32L * 1024 * 1024;
    static readonly object gate = new object();
    public static string Current { get { return Path.Combine(Dir, "trace.log"); } }
    public static string Old { get { return Path.Combine(Dir, "trace.old.log"); } }

    // `yyyy-MM-dd HH:mm:ss.fff kind message`, one line; rotated to trace.old.log past Max. Queued
    // and written by a thread of its own: the helper's thread handles the controller and must
    // never wait on a file (a retry sleeps, and a held stick once wrote 30 lines a second).
    static readonly Queue<string> pending = new Queue<string>();
    static Thread writer;
    static int unwritten;
    public static void Write(string kind, string m) {
        var line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + kind.PadRight(5) + " "
            + (m ?? "").Replace("\r", "").Replace("\n", " | ") + Environment.NewLine;
        lock (gate) {
            pending.Enqueue(line); unwritten++;
            if (writer == null) { writer = new Thread(Drain) { IsBackground = true, Name = "trace" }; writer.Start(); }
            Monitor.PulseAll(gate);   // all: a Flush waits on the same lock and must not take the writer's wake
        }
    }
    static void Drain() {
        while (true) {
            var batch = new StringBuilder(); int n;
            lock (gate) {
                while (pending.Count == 0) Monitor.Wait(gate);
                n = pending.Count;
                while (pending.Count > 0) batch.Append(pending.Dequeue());
            }
            for (int i = 0; i < 5; i++) {
                try {
                    Directory.CreateDirectory(Dir);
                    var fi = new FileInfo(Current);
                    if (fi.Exists && fi.Length > Max) { File.Delete(Old); File.Move(Current, Old); }
                    File.AppendAllText(Current, batch.ToString());
                    break;
                } catch { Thread.Sleep(25); }
            }
            lock (gate) { unwritten -= n; Monitor.PulseAll(gate); }
        }
    }
    // Waits, at most `ms`, until every queued line is in the file. True when they all are.
    public static bool Flush(int ms) {
        var until = DateTime.Now.AddMilliseconds(ms);
        lock (gate) {
            while (unwritten > 0) {
                var left = until - DateTime.Now;
                if (left <= TimeSpan.Zero) return false;
                Monitor.Wait(gate, left);
            }
        }
        return true;
    }
    // `TvShell.exe trace <dir> <max bytes> <kind> <message>...`: writes one line there, exits 0,
    // 254 on bad arguments.
    public static int Cli(string[] args) {
        long max;
        if (args.Length < 5 || !long.TryParse(args[2], out max) || max < 0) return 254;
        Dir = args[1]; Max = max;
        Write(args[3], string.Join(" ", args.Skip(4)));
        return Flush(5000) ? 0 : 3;
    }
}

// The helper runs at normal priority, whoever started it. A process inherits its starter's
// priority class, and devkit's scheduled jobs run at Task Scheduler priority 7, below normal:
// every deploy started the helper below normal, and it stayed so until the next sign-in. With
// the game, Kodi and Chrome busy, Windows then gave it no CPU for seconds at a time. On
// 2026-12-10 that froze every thread in it (the stall watchdog's own included) for 5 to 49 s,
// in whatever step it was in, and the controller did nothing on the TV meanwhile. Normal was not
// enough: on 2026-12-12 at 16:39, with the game in front on the desk, the helper at normal froze
// 11.7 s and then 15 s, its watchdog thread too, with 0.0 s of CPU and 4 page faults across the
// second hold, and a focus change reached it 13 s late. Few faults and no CPU is starvation: the
// foreground game's threads, which Windows boosts, outranked it. So above normal, from whatever
// it started at. The helper uses almost no CPU, so this costs the game nothing measurable; it
// only lets the helper run at once when it has something to do.
static class OwnPriority {
    // Pure: the class to raise `current` to, or null to leave it.
    public static ProcessPriorityClass? Raise(ProcessPriorityClass current) {
        return current == ProcessPriorityClass.Idle || current == ProcessPriorityClass.BelowNormal || current == ProcessPriorityClass.Normal
            ? ProcessPriorityClass.AboveNormal : (ProcessPriorityClass?)null;
    }

    // Raises this process when Raise says so, and says so. The class it ends at.
    public static ProcessPriorityClass Ensure() {
        using (var me = Process.GetCurrentProcess()) {
            var was = me.PriorityClass;
            var to = Raise(was);
            if (to == null) return was;
            try {
                me.PriorityClass = to.Value;
                // Sign-in starts it at normal, so that raise is the story; below normal is worth knowing.
                if (was == ProcessPriorityClass.Normal) Cfg.Log("priority " + was + " -> " + to.Value);
                else Cfg.Warn("started at " + was + " priority (inherited from whoever started it; devkit's scheduled jobs run below normal) -> " + to.Value);
            } catch (Exception ex) {
                Cfg.Error("started at " + was + " priority and could not raise it to " + to.Value + ": " + ex.Message + "; with the game busy the helper can stall for seconds");
            }
            me.Refresh();
            return me.PriorityClass;
        }
    }

    // `TvShell.exe own-priority plan <class>`: exits 1 when Raise would raise a process at that
    // class (Idle, BelowNormal, Normal, AboveNormal, High, RealTime), 0 when not, 254 for an
    // unknown class. `own-priority ensure`: runs Ensure on this process, prints the class it
    // ends at and exits 0 when that is AboveNormal or higher, 1 when not.
    public static int Cli(string[] args) {
        if (args.Length == 2 && args[1] == "ensure") {
            var now = Ensure();
            Console.WriteLine(now);
            return Raise(now) == null ? 0 : 1;
        }
        if (args.Length != 3 || args[1] != "plan") return 254;
        ProcessPriorityClass c;
        if (!Enum.TryParse(args[2], true, out c) || !Enum.IsDefined(typeof(ProcessPriorityClass), c)) return 254;
        return Raise(c) == null ? 0 : 1;
    }
}

// The helper's pages stay in memory (`WorkingSetFloor`). On 2026-12-11 at 16:37, with the game
// loading and Docker running, the PC's free memory fell from 2.9 GB to 1.3 GB, Windows trimmed
// the helper from 29 MB to 17 MB, and its thread and the stall watchdog's both froze in whatever
// step they were in (the controller's report, the primary display, the game) for up to 58 s: a
// focus change reached it 118 s late and the controller did nothing on the TV. It ran at normal
// priority (OwnPriority) and every method was compiled (Warm), so what was left to wait on was
// the disk, for each trimmed page touched again. A hard minimum working set above everything the
// helper holds keeps Windows from trimming it; it costs the PC those few tens of MB.
static class WorkingSetFloor {
    public const long MinBytes = 96L * 1024 * 1024, MaxBytes = 512L * 1024 * 1024;
    const uint HardMinEnable = 0x1, HardMaxDisable = 0x8;
    [DllImport("kernel32.dll", SetLastError = true)] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool SetProcessWorkingSetSizeEx(IntPtr p, UIntPtr min, UIntPtr max, uint flags);
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GetProcessWorkingSetSizeEx(IntPtr p, out UIntPtr min, out UIntPtr max, out uint flags);

    // Pure: whether a process with this minimum and these flags is held at the floor.
    public static bool Held(long min, uint flags) { return (flags & HardMinEnable) != 0 && min >= MinBytes; }

    // Sets the floor and reads it back; true when Windows holds it. A refusal is an ERROR: the
    // helper then stalls again whenever the PC runs short of memory.
    public static bool Ensure() {
        var me = GetCurrentProcess();
        if (!SetProcessWorkingSetSizeEx(me, new UIntPtr((ulong)MinBytes), new UIntPtr((ulong)MaxBytes), HardMinEnable | HardMaxDisable)) {
            Cfg.Error("Windows refused the helper a working-set floor of " + MinBytes / (1024 * 1024) + " MB (error "
                + Marshal.GetLastWin32Error() + "); with the PC short of memory its thread can stall for a minute");
            return false;
        }
        UIntPtr min, max; uint flags;
        bool held = GetProcessWorkingSetSizeEx(me, out min, out max, out flags) && Held((long)min.ToUInt64(), flags);
        if (!held) Cfg.Error("the helper's working-set floor did not hold (minimum " + min.ToUInt64() / (1024 * 1024) + " MB, flags 0x" + flags.ToString("X") + ")");
        return held;
    }

    // `TvShell.exe working-set-floor held <min bytes> <flags>`: exits 1 when Held, 0 when not, 254
    // on bad arguments. `working-set-floor ensure`: runs Ensure on this process, exits 0 when the
    // floor holds, 1 when not.
    public static int Cli(string[] args) {
        if (args.Length == 2 && args[1] == "ensure") return Ensure() ? 0 : 1;
        long min; uint flags;
        if (args.Length != 4 || args[1] != "held" || !long.TryParse(args[2], out min) || !uint.TryParse(args[3], out flags)) return 254;
        return Held(min, flags) ? 1 : 0;
    }
}

// The speaker's sound switches, under one tray icon (a speaker: coloured with waves while any is
// on, grey and struck through while all are off) whose click opens a list of them, each a
// checkbox; the owner asked for that over an icon per switch (2026-12-12). On Pluto, music played
// far louder than dialogue: the dialogue is muffled and the music bright, 16-17 dB apart at
// 1-8 kHz (2026-12-11). Today the list is one switch, Multiband: tvshell/speaker.py's MULTIBAND
// (ReaXcomp pressing 1-8 kHz, then makeup gain under a ceiling). A broadband leveller beside it
// changed nothing measurable on the real audio and was removed at the owner's word. The speaker's
// section of Equalizer APO's config.txt includes a switch's Include, which holds its OnFile's text
// when on and a comment when off, and every deploy writes the OnFile. Equalizer APO reloads its
// config when a file in it changes, so a switch takes effect at once. A switch without its OnFile
// (no Equalizer APO, or no deploy yet) is not listed, and with none listed there is no icon.
sealed class SoundLeveller {
    public static readonly SoundLeveller Multiband = new SoundLeveller(
        "multiband", "Tame bright music (multiband)", Color.FromArgb(70, 150, 240));
    public static readonly SoundLeveller[] All = { Multiband };
    public static readonly string Dir = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), "EqualizerAPO", "config");

    public readonly string Name, Label, Include, OnFile, OffText;
    public readonly Color OnColour;
    SoundLeveller(string name, string label, Color onColour) {
        Name = name; Label = label; OnColour = onColour;
        Include = "tvshell-" + name + ".txt"; OnFile = "tvshell-" + name + ".on.txt";
        OffText = "# " + name + " off (TvShell tray). On: the text of " + OnFile + ".\r\n";
    }

    // The switch a mode names (`multiband`); null for anything else.
    public static SoundLeveller Named(string mode) {
        return All.FirstOrDefault(s => s.Name == mode);
    }

    // Pure: on when the include file holds the leveller's text, line endings and edge space aside.
    public static bool IsOn(string include, string on) {
        if (include == null || on == null || on.Trim().Length == 0) return false;
        return include.Replace("\r\n", "\n").Trim() == on.Replace("\r\n", "\n").Trim();
    }

    // On, off, or null when this PC has no leveller (no OnFile, or no reading it).
    public bool? State(string dir) {
        try {
            var on = Path.Combine(dir, OnFile);
            if (!File.Exists(on)) return null;
            var inc = Path.Combine(dir, Include);
            return IsOn(File.Exists(inc) ? File.ReadAllText(inc) : null, File.ReadAllText(on));
        } catch { return null; }
    }

    // Writes the include for on or off and reads it back; true when the file now says so.
    public bool Set(string dir, bool on) {
        try {
            File.WriteAllText(Path.Combine(dir, Include), on ? File.ReadAllText(Path.Combine(dir, OnFile)) : OffText);
        } catch (Exception ex) {
            Cfg.Warn("sound " + Name + ": cannot write " + Path.Combine(dir, Include) + ": " + ex.Message);
            return false;
        }
        return State(dir) == on;
    }

    // Flips it; the state now, or null when there is no leveller or the write did not take.
    public bool? Toggle(string dir) {
        var now = State(dir);
        if (now == null) return null;
        bool want = !now.Value;
        if (!Set(dir, want)) return null;
        Cfg.Log("sound " + Name + " -> " + (want ? "on" : "off") + " (tray)");
        return want;
    }

    // Its part of the icon's tooltip, which Windows cuts at 63 characters: "multiband ON".
    public string Tip(bool on) {
        return Name + (on ? " ON" : " OFF");
    }

    // The tray glyph: a speaker, in OnColour with sound waves when on, grey and struck through when off.
    public Bitmap Glyph(bool on) {
        var bmp = new Bitmap(32, 32);
        using (var g = Graphics.FromImage(bmp)) {
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.Clear(Color.Transparent);
            var colour = on ? OnColour : Color.FromArgb(150, 150, 150);
            using (var fill = new SolidBrush(colour))
            using (var pen = new Pen(colour, 3f)) {
                g.FillRectangle(fill, 3, 11, 7, 10);
                g.FillPolygon(fill, new[] { new Point(9, 11), new Point(18, 3), new Point(18, 29), new Point(9, 21) });
                if (on) {
                    g.DrawArc(pen, 14, 9, 10, 14, -50, 100);
                    g.DrawArc(pen, 13, 4, 16, 24, -50, 100);
                } else {
                    using (var slash = new Pen(Color.FromArgb(220, 60, 60), 3f)) g.DrawLine(slash, 21, 9, 30, 23);
                }
            }
        }
        return bmp;
    }

    public Icon TrayIcon(bool on) {
        using (var bmp = Glyph(on)) {
            IntPtr h = bmp.GetHicon();
            // Clone so the icon owns its own copy; the HICON from GetHicon is never freed otherwise.
            using (var tmp = Icon.FromHandle(h)) {
                var ico = (Icon)tmp.Clone();
                N.DestroyIcon(h);
                return ico;
            }
        }
    }

    // `TvShell.exe multiband state <dir>`: exits 1 on, 0 off, 2 when that switch is not
    // set up there. `... set <dir> on|off` and `... toggle <dir>`: the same codes for the state
    // after. `... is-on <include file> <on file>`: IsOn on those files' text, 1 or 0.
    // `... icon on|off`: 1 when the drawn icon is in the switch's own colour and has waves (on),
    // 0 when grey and struck through (off), 3 when it is neither or the tooltip does not name the
    // switch and its state. 254 on bad arguments.
    public static int Cli(string[] args) {
        var sw = args.Length > 0 ? Named(args[0].ToLowerInvariant()) : null;
        if (sw == null) return 254;
        if (args.Length == 3 && args[1] == "icon" && (args[2] == "on" || args[2] == "off")) {
            bool on = args[2] == "on";
            var tip = sw.Tip(on);   // the tooltip says which switch and its state too
            if (!tip.StartsWith(sw.Name) || !tip.EndsWith(on ? " ON" : " OFF")) return 3;
            Func<Color, bool> own = c => c.A > 100 && Math.Abs(c.R - sw.OnColour.R) < 40
                && Math.Abs(c.G - sw.OnColour.G) < 40 && Math.Abs(c.B - sw.OnColour.B) < 40;
            using (var ico = sw.TrayIcon(on))
            using (var bmp = ico.ToBitmap()) {
                // the speaker's cone, the outer wave's right edge, and the slash between the waves
                Color body = bmp.GetPixel(14, 16), wave = bmp.GetPixel(29, 16), slash = bmp.GetPixel(26, 17);
                bool grey = Math.Abs(body.R - body.G) < 10 && Math.Abs(body.G - body.B) < 10 && body.R > 100;
                bool struck = slash.A > 100 && slash.R > 180 && slash.G < 120;
                if (own(body) && own(wave) && !struck) return 1;
                if (grey && struck && !own(wave)) return 0;
                return 3;
            }
        }
        if (args.Length == 4 && args[1] == "is-on") {
            try { return IsOn(File.ReadAllText(args[2]), File.ReadAllText(args[3])) ? 1 : 0; } catch { return 254; }
        }
        bool? state;
        if (args.Length == 3 && args[1] == "state") state = sw.State(args[2]);
        else if (args.Length == 3 && args[1] == "toggle") state = sw.Toggle(args[2]) ?? sw.State(args[2]);
        else if (args.Length == 4 && args[1] == "set" && (args[3] == "on" || args[3] == "off")) {
            if (sw.State(args[2]) != null) sw.Set(args[2], args[3] == "on");
            state = sw.State(args[2]);
        } else return 254;
        return state == null ? 2 : state.Value ? 1 : 0;
    }
}

// What the helper's thread is doing, for when it stops answering. Each handler on that thread
// names its step (Enter) and puts back what was there when done (Leave: a handler can run inside
// another's call); a watchdog thread of its own traces a step held past LimitMs, once, with the
// windows Windows reports hung at that moment. On 2026-12-10 at 20:50 the thread was stuck 16 s
// and the trace had nothing between its last line and the late focus event: nothing named what
// it was waiting on, so the "stall" line is that evidence. At 22:50 the same evening it named
// "the controller's input" held 3.1 s, and the focus event behind the ERROR came 44 s late: the
// line said neither how long the step was held nor which part of it, so a step that was traced
// is traced again when the thread moves on (Moved), with how long it was held and what came
// next, and the controller's input is split into its parts.
static class Stall {
    public static int LimitMs = 3000;
    public sealed class Was { internal string Step; internal long Since; }
    static readonly object gate = new object();
    static string step, moved; static long since, serial, reported = -1;
    // Full garbage collections, page faults and CPU time when the held step was reported, for its
    // end line: on 2026-12-11 a 58 s hold named no hung window, and whether the thread was
    // running, waiting on the disk for its own pages or given no CPU at all was a guess.
    static int reportedGcs;
    static long reportedFaults, reportedCpuMs;
    static Thread watcher;
    // The Windows thread that entered the step, so the watchdog can say what Windows has it doing.
    static int heldThread;
    [DllImport("kernel32.dll")] static extern int GetCurrentThreadId();
    public static Was Enter(string s) {
        lock (gate) {
            var was = new Was { Step = step, Since = since };
            Moved(s);
            step = s; since = Stopwatch.GetTimestamp(); serial++; heldThread = GetCurrentThreadId();
            return was;
        }
    }
    public static void Leave(Was was) {
        lock (gate) {
            Moved(was == null ? null : was.Step);
            step = was == null ? null : was.Step; since = was == null ? 0 : was.Since; serial++;
        }
    }
    // Called under the lock before the step changes: a step already traced as held gets its end.
    static void Moved(string next) {
        if (step == null || reported != serial) return;
        moved = "the helper's thread was in " + step + " for " + Seconds(Since(since)) + " s ("
            + (GC.CollectionCount(2) - reportedGcs) + " full garbage collections, "
            + (PageFaults() - reportedFaults) + " page faults and " + Seconds(CpuMs() - reportedCpuMs)
            + " s of the helper's CPU since it was reported), then " + (next ?? "back to waiting for messages");
    }
    [StructLayout(LayoutKind.Sequential)]
    sealed class MemoryCounters {
        public uint Size = (uint)Marshal.SizeOf(typeof(MemoryCounters)); public uint PageFaultCount;
        public UIntPtr PeakWorkingSetSize, WorkingSetSize, QuotaPeakPagedPoolUsage, QuotaPagedPoolUsage,
            QuotaPeakNonPagedPoolUsage, QuotaNonPagedPoolUsage, PagefileUsage, PeakPagefileUsage;
    }
    [DllImport("kernel32.dll")] static extern IntPtr GetCurrentProcess();
    [DllImport("kernel32.dll", EntryPoint = "K32GetProcessMemoryInfo")] static extern bool GetProcessMemoryInfo(IntPtr p, [In, Out] MemoryCounters c, uint size);
    // The helper's page faults so far (soft and hard: many while the thread does little is the
    // disk), and the CPU time all its threads have had.
    public static long PageFaults() {
        var c = new MemoryCounters();
        return GetProcessMemoryInfo(GetCurrentProcess(), c, c.Size) ? c.PageFaultCount : 0;
    }
    public static long CpuMs() {
        try { using (var p = Process.GetCurrentProcess()) return (long)p.TotalProcessorTime.TotalMilliseconds; } catch { return 0; }
    }
    static long Since(long from) { return (Stopwatch.GetTimestamp() - from) * 1000 / Stopwatch.Frequency; }
    static string Seconds(long ms) { return (ms / 1000.0).ToString("0.0", System.Globalization.CultureInfo.InvariantCulture); }
    // The end of a held step, once, or null. Never waits on the helper's thread.
    public static string TakeMoved() {
        lock (gate) { var m = moved; moved = null; return m; }
    }
    // The line to trace now, or null: a step held at least LimitMs, not traced yet.
    public static string Check() {
        lock (gate) {
            if (step == null || reported == serial) return null;
            long ms = Since(since);
            if (ms < LimitMs) return null;
            reported = serial; reportedGcs = GC.CollectionCount(2); reportedFaults = PageFaults(); reportedCpuMs = CpuMs();
            return "the helper's thread has been in " + step + " for " + Seconds(ms) + " s";
        }
    }

    [StructLayout(LayoutKind.Sequential)]
    sealed class MemoryStatus {
        public uint Length = (uint)Marshal.SizeOf(typeof(MemoryStatus)); public uint Load;
        public ulong TotalPhys, AvailPhys, TotalPageFile, AvailPageFile, TotalVirtual, AvailVirtual, AvailExtendedVirtual;
    }
    [DllImport("kernel32.dll", SetLastError = true)] static extern bool GlobalMemoryStatusEx([In, Out] MemoryStatus m);
    // Whether the PC was short of memory, which a stall that names no hung window may come down to:
    // a thread whose pages were trimmed waits on the disk for each one it touches again.
    public static string Memory() {
        var m = new MemoryStatus();
        string free = GlobalMemoryStatusEx(m) ? (m.AvailPhys / (1024 * 1024)) + " MB of " + (m.TotalPhys / (1024 * 1024)) + " MB free" : "memory unreadable";
        long ws = 0;
        try { using (var p = Process.GetCurrentProcess()) ws = p.WorkingSet64 / (1024 * 1024); } catch { }
        return "the PC had " + free + ", the helper held " + ws + " MB";
    }
    // Top-level windows Windows reports hung (no message handled for 5 s); reading that never waits.
    public static string Hung() {
        var hung = new List<string>();
        N.EnumWindows((h, l) => {
            if (!N.IsWindowVisible(h) || !N.IsHungAppWindow(h)) return true;
            uint pid; N.GetWindowThreadProcessId(h, out pid);
            string name = "?";
            try { using (var p = Process.GetProcessById((int)pid)) name = p.ProcessName; } catch { }
            hung.Add(name + "[" + pid + "] 0x" + h.ToInt64().ToString("X") + " " + N.ClassOf(h));
            return true;
        }, IntPtr.Zero);
        return hung.Count == 0 ? "no window is reported hung" : "windows not answering: " + string.Join(", ", hung.Take(8));
    }
    // Pure: what Windows' scheduler has a thread doing, in the words that name a stall's cause. On
    // 2026-12-12 the helper froze 15 s with 0.0 s of CPU and 4 page faults, and whether it waited
    // for the CPU, the disk or another window was read from those numbers. Ready is starvation;
    // waiting on PageIn or FreePage is the disk; UserRequest or LpcReply is a call into another
    // process.
    public static string Scheduling(System.Diagnostics.ThreadState state, ThreadWaitReason reason) {
        if (state == System.Diagnostics.ThreadState.Ready || state == System.Diagnostics.ThreadState.Standby)
            return "ready to run and given no CPU (starved)";
        if (state == System.Diagnostics.ThreadState.Wait) return "waiting (" + reason + ")";
        if (state == System.Diagnostics.ThreadState.Running) return "running";
        return state.ToString().ToLowerInvariant();
    }
    // What the thread holding the step is doing now, read from Windows; never waits on it.
    public static string HeldThread() {
        int id; lock (gate) id = heldThread;
        try {
            using (var me = Process.GetCurrentProcess())
                foreach (ProcessThread t in me.Threads)
                    if (t.Id == id) {
                        var state = t.ThreadState;
                        return "the held thread is " + Scheduling(state, state == System.Diagnostics.ThreadState.Wait ? t.WaitReason : ThreadWaitReason.Unknown);
                    }
            return "the held thread is gone";
        } catch (Exception ex) { return "the held thread's state is unreadable (" + ex.Message + ")"; }
    }
    public static void Start(Action<string> sink) {
        if (watcher != null) return;
        watcher = new Thread(() => {
            while (true) {
                Thread.Sleep(250);
                try {
                    var end = TakeMoved(); if (end != null) sink(end + "; " + Memory());
                    var line = Check(); if (line != null) sink(line + "; " + HeldThread() + "; " + Hung() + "; " + Memory());
                } catch { }
            }
        }) { IsBackground = true, Name = "stall watch" };
        watcher.Start();
    }
    // `TvShell.exe stall-watch`: the watchdog against a step this thread holds. 0: passed; 1: a
    // fresh step was reported; 2: a step held past the limit was not; 3: it was reported twice;
    // 4: a step left was reported; 5: the step a nested one returned to was not; 6: the
    // watchdog thread did not trace a held step with the hung windows and free memory; 7: a held
    // step's end was not traced with how long it was held and what came next; 8: an end was
    // traced for a step never reported held, twice, or while the thread was still in it; 9: the
    // watchdog thread did not trace a held step's end with the free memory; 10: a held step's end
    // did not say the page faults and CPU time the helper had while it was held; 11: a held step
    // was traced without what Windows had the held thread doing (sleeping: ExecutionDelay); 12:
    // Scheduling named a starved, paging or running thread wrongly.
    public static int Cli() {
        if (!Scheduling(System.Diagnostics.ThreadState.Ready, ThreadWaitReason.Unknown).Contains("starved")
            || Scheduling(System.Diagnostics.ThreadState.Wait, ThreadWaitReason.PageIn) != "waiting (PageIn)"
            || Scheduling(System.Diagnostics.ThreadState.Running, ThreadWaitReason.Unknown) != "running") return 12;
        LimitMs = 300;
        var outer = Enter("a test step");
        if (Check() != null) return 1;
        Thread.Sleep(450);
        var line = Check();
        if (line == null || !line.Contains("a test step")) return 2;
        if (Check() != null) return 3;
        var inner = Enter("a nested step");
        var end = TakeMoved();
        if (end == null || !end.Contains("was in a test step for 0.") || !end.EndsWith("then a nested step")) return 7;
        if (!System.Text.RegularExpressions.Regex.IsMatch(end, @"\d+ page faults and \d+\.\d s of the helper's CPU since it was reported")) return 10;
        if (TakeMoved() != null) return 8;
        Leave(inner);
        if (TakeMoved() != null) return 8;
        Thread.Sleep(450);
        line = Check();
        if (line == null || !line.Contains("a test step")) return 5;
        Leave(outer);
        end = TakeMoved();
        if (end == null || !end.Contains("was in a test step for ") || !end.EndsWith("then back to waiting for messages")) return 7;
        Thread.Sleep(450);
        if (Check() != null) return 4;
        var lines = new List<string>();
        Start(l => { lock (lines) lines.Add(l); });
        var held = Enter("a watched step");
        Thread.Sleep(1200);
        string[] seen; lock (lines) seen = lines.ToArray();
        if (!seen.Any(l => l.Contains("has been in a watched step") && l.Contains("hung") && l.Contains("MB free"))) return 6;
        if (!seen.Any(l => l.Contains("has been in a watched step") && l.Contains("the held thread is waiting (ExecutionDelay)"))) return 11;
        if (seen.Any(l => l.Contains("was in a watched step"))) return 8;
        Leave(held);
        Thread.Sleep(600);
        lock (lines) seen = lines.ToArray();
        if (!seen.Any(l => l.Contains("was in a watched step for 1.") && l.Contains("then back to waiting for messages")
            && l.Contains("MB free"))) return 9;
        return 0;
    }
}

// Every method of the helper compiled at start, on a thread of its own. .NET compiles a method the
// first time it runs, on the thread that runs it, loading what it names from disk as it goes; on
// the helper's thread that is a handler hours after start, when Windows has trimmed the process.
// On 2026-12-10 at 22:50 the first controller report in the helper's 80 minutes held that thread
// 49 s between the raw input read and the first line of OnPadReport, which had never run, while
// the watchdog thread kept answering and no window was hung.
static class Warm {
    const System.Reflection.BindingFlags All = System.Reflection.BindingFlags.DeclaredOnly | System.Reflection.BindingFlags.Instance
        | System.Reflection.BindingFlags.Static | System.Reflection.BindingFlags.Public | System.Reflection.BindingFlags.NonPublic;
    // `Class.Method` of each method compiled; `failed` counts those that could not be.
    public static List<string> Run(IEnumerable<Type> types, out int failed) {
        var done = new List<string>(); failed = 0;
        foreach (var t in types) {
            if (t.ContainsGenericParameters) continue;
            var all = t.GetMethods(All).Cast<System.Reflection.MethodBase>().Concat(t.GetConstructors(All));
            foreach (var m in all) {
                if (m.IsAbstract || m.ContainsGenericParameters || (m.IsStatic && m.IsConstructor)
                    || (m.Attributes & System.Reflection.MethodAttributes.PinvokeImpl) != 0
                    || (m.GetMethodImplementationFlags() & (System.Reflection.MethodImplAttributes.InternalCall | System.Reflection.MethodImplAttributes.Runtime)) != 0) continue;
                try { System.Runtime.CompilerServices.RuntimeHelpers.PrepareMethod(m.MethodHandle); done.Add(t.Name + "." + m.Name); }
                catch { failed++; }
            }
        }
        return done;
    }
    public static void Start(Action<string> sink) {
        new Thread(() => {
            var clock = Stopwatch.StartNew(); int failed;
            try {
                var done = Run(typeof(Warm).Assembly.GetTypes(), out failed);
                sink("compiled " + done.Count + " of the helper's methods in " + clock.ElapsedMilliseconds + " ms" + (failed > 0 ? "; " + failed + " could not be" : ""));
            } catch (Exception ex) { sink("compiling the helper's methods failed: " + ex.Message); }
        }) { IsBackground = true, Name = "warm", Priority = ThreadPriority.BelowNormal }.Start();
    }
    // `TvShell.exe warm`: compiles every method as the helper does at start. 0: the controller's
    // path (Helper.OnPadReport, Helper.WndProc, PadNames.Of) was among them; 1: it was not;
    // 2: nothing was compiled.
    public static int Cli() {
        int failed;
        var done = Run(typeof(Warm).Assembly.GetTypes(), out failed);
        Console.WriteLine(done.Count + " compiled, " + failed + " could not be");
        if (done.Count == 0) return 2;
        return new[] { "Helper.OnPadReport", "Helper.WndProc", "PadNames.Of" }.All(done.Contains) ? 0 : 1;
    }
}

// Everything held on a Switch Pro controller, as the trace writes it: Nintendo's labels (A is the
// right face button), Home and Capture included, which Pad.Buttons masks off, and a stick pushed
// past the press threshold as a direction ("LS-left").
static class PadNames {
    static readonly string[] FullRight = { "Y", "X", "B", "A", null, null, "R", "ZR" };
    static readonly string[] Shared = { "Minus", "Plus", "RS", "LS", "Home", "Capture", null, null };
    static readonly string[] FullLeft = { "Down", "Up", "Right", "Left", null, null, "L", "ZL" };
    static readonly string[] SimpleFace = { "B", "A", "Y", "X", "L", "R", "ZL", "ZR" };
    static readonly string[] SimpleShared = { "Minus", "Plus", "LS", "RS", "Home", "Capture", null, null };
    static readonly string[] Hat = { "Up", "Up+Right", "Right", "Down+Right", "Down", "Down+Left", "Left", "Up+Left" };

    // "A+Home", "" with nothing held, null for a report this does not know.
    public static string Of(byte[] rep) {
        var held = new List<string>();
        if (rep.Length >= 12 && rep[0] == 0x30) {
            Bits(rep[3], FullRight, held); Bits(rep[4], Shared, held); Bits(rep[5], FullLeft, held);
            Stick("LS", rep[6] | ((rep[7] & 0xF) << 8), (rep[7] >> 4) | (rep[8] << 4), held);
            Stick("RS", rep[9] | ((rep[10] & 0xF) << 8), (rep[10] >> 4) | (rep[11] << 4), held);
        } else if (rep.Length >= 4 && rep[0] == 0x3F) {
            Bits(rep[1], SimpleFace, held); Bits(rep[2], SimpleShared, held);
            if (rep[3] < 8) held.Add(Hat[rep[3]]);
        } else return null;
        return string.Join("+", held);
    }
    static void Bits(int b, string[] names, List<string> held) {
        for (int i = 0; i < 8; i++) if ((b & (1 << i)) != 0 && names[i] != null) held.Add(names[i]);
    }
    // 12-bit axes centred near 2048; the same 900 as Pad.Pressed.
    static void Stick(string name, int x, int y, List<string> held) {
        if (x < 2048 - 900) held.Add(name + "-left");
        if (x > 2048 + 900) held.Add(name + "-right");
        if (y > 2048 + 900) held.Add(name + "-up");
        if (y < 2048 - 900) held.Add(name + "-down");
    }
    // The couch's "something is wrong now" (Mark): Minus and Plus held together.
    public static bool IsMark(string names) {
        var held = (names ?? "").Split('+');
        return held.Contains("Minus") && held.Contains("Plus");
    }
    // `TvShell.exe pad-names <hex report>`: prints the names ("-" for none), exits 1 when they are
    // the mark chord, 0 otherwise, 2 for a report it does not know, 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 2) return 254;
        var rep = Pad.Hex(args[1]);
        if (rep == null || rep.Length == 0) return 254;
        var names = Of(rep);
        if (names == null) { Console.WriteLine("unknown"); return 2; }
        Console.WriteLine(names == "" ? "-" : names);
        return IsMark(names) ? 1 : 0;
    }
}

// What the TV is showing, as Windows has it: what has focus, what is on top at the TV's centre,
// whether the picture is black, whether Steam's overlay process runs, and every visible top-level
// window over the TV, front first. Steam's in-game menu is drawn inside the game's own window, so
// only a screenshot (Shots) shows it.
static class TvView {
    public static string Snapshot(Rectangle tv) {
        var fg = N.GetForegroundWindow();
        var top = N.GetAncestor(N.WindowFromPoint(new N.POINT { X = tv.X + tv.Width / 2, Y = tv.Y + tv.Height / 2 }), 2);
        bool overlay = new[] { "gameoverlayui", "gameoverlayui64" }.Any(n => Process.GetProcessesByName(n).Length > 0);
        var windows = Windows(tv, fg);
        return "focus " + Who(fg, tv) + "; on top " + Who(top, tv) + "; picture " + Picture(tv)
            + "; overlay process " + (overlay ? "running" : "not running")
            + " || " + (windows.Count == 0 ? "no windows" : string.Join(" || ", windows));
    }
    // A window in a few words: process, pid, handle, and the display its centre is on.
    public static string Who(IntPtr h, Rectangle tv) {
        if (h == IntPtr.Zero) return "no window";
        uint pid; N.GetWindowThreadProcessId(h, out pid);
        string name = "?";
        try { using (var p = Process.GetProcessById((int)pid)) name = p.ProcessName; } catch { }
        var r = N.Rect(h);
        bool onTv = tv.Contains(new Point(r.X + r.Width / 2, r.Y + r.Height / 2));
        return name + "[" + pid + "] 0x" + h.ToInt64().ToString("X") + " on " + (onTv ? "tv" : "desk");
    }
    public static string Picture(Rectangle tv) {
        var px = BlankSteam.Sample(tv);
        return px.Length == 0 ? "unreadable" : BlankSteam.Dark(px) ? "black" : "not black";
    }
    // Front first, as EnumWindows lists them. A window counts once it covers a sixteenth of the
    // TV, so a maximised desk window's 8-pixel edge past the desk does not.
    public static List<string> Windows(Rectangle tv, IntPtr fg) {
        var lines = new List<string>();
        var names = new Dictionary<uint, string>();
        N.EnumWindows((h, l) => {
            if (!N.IsWindowVisible(h)) return true;
            var r = N.Rect(h);
            var over = Rectangle.Intersect(r, tv);
            if ((long)over.Width * over.Height * 16 < (long)tv.Width * tv.Height || tv.Width <= 0) return true;
            uint pid; N.GetWindowThreadProcessId(h, out pid);
            string name;
            if (!names.TryGetValue(pid, out name)) {
                name = "?";
                try { using (var p = Process.GetProcessById((int)pid)) name = p.ProcessName; } catch { }
                names[pid] = name;
            }
            var sb = new StringBuilder(256); N.GetWindowText(h, sb, 256);
            int ex = N.GetWindowLong(h, -20);
            var flags = new List<string>();
            if (h == fg) flags.Add("FOCUSED");
            if ((ex & 0x8) != 0) flags.Add("topmost");
            if (N.IsCloaked(h)) flags.Add("cloaked");
            if (N.IsIconic(h)) flags.Add("minimised");
            lines.Add(name + "[" + pid + "] 0x" + h.ToInt64().ToString("X") + " " + N.ClassOf(h) + " \"" + sb + "\" "
                + r.X + "," + r.Y + " " + r.Width + "x" + r.Height + (flags.Count > 0 ? " " + string.Join(",", flags) : ""));
            return true;
        }, IntPtr.Zero);
        return lines;
    }
    // `TvShell.exe tv-view <x> <y> <w> <h>`: prints the snapshot of that screen area, exits 0,
    // 254 on bad arguments.
    public static int Cli(string[] args) {
        int[] r;
        try { r = args.Skip(1).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
        if (r.Length != 4) return 254;
        Console.WriteLine(Snapshot(new Rectangle(r[0], r[1], r[2], r[3])));
        return 0;
    }
}

// Screenshots of the TV, half size, in tv-shots/: at a controller press (one per two seconds at
// most), when what the TV shows changes, and at a mark. The newest Keep are kept. The trace line
// of the moment names the file.
static class Shots {
    public static readonly string Dir = Path.Combine(Cfg.Dir, "tv-shots");
    public const int Keep = 1500;
    // Named by time, so the names sort oldest first: `20261126-203057-507-press.jpg`.
    public static string Name(string dir, string why, DateTime at) {
        var safe = new string((why ?? "").Where(c => char.IsLetterOrDigit(c) || c == '-').ToArray());
        return Path.Combine(dir, at.ToString("yyyyMMdd-HHmmss-fff") + "-" + (safe == "" ? "shot" : safe) + ".jpg");
    }
    // False when the screen cannot be read (a locked or secure desktop) or the area is empty.
    public static bool Save(string path, Rectangle area, int keep) {
        try {
            var dir = Path.GetDirectoryName(path);
            Directory.CreateDirectory(dir);
            using (var full = new Bitmap(area.Width, area.Height)) {
                using (var g = Graphics.FromImage(full)) g.CopyFromScreen(area.X, area.Y, 0, 0, full.Size);
                using (var half = new Bitmap(full, Math.Max(1, area.Width / 2), Math.Max(1, area.Height / 2))) {
                    var jpeg = System.Drawing.Imaging.ImageCodecInfo.GetImageEncoders().First(c => c.FormatID == System.Drawing.Imaging.ImageFormat.Jpeg.Guid);
                    var ps = new System.Drawing.Imaging.EncoderParameters(1);
                    ps.Param[0] = new System.Drawing.Imaging.EncoderParameter(System.Drawing.Imaging.Encoder.Quality, 70L);
                    half.Save(path, jpeg, ps);
                }
            }
            Prune(dir, keep);
            return true;
        } catch (Exception) { return false; }
    }
    public static void Prune(string dir, int keep) {
        foreach (var old in new DirectoryInfo(dir).GetFiles("*.jpg").OrderByDescending(f => f.Name).Skip(keep))
            try { old.Delete(); } catch { }
    }
    // `TvShell.exe tv-shot <dir> <keep> <x> <y> <w> <h> <why>`: saves one, prints its path, exits
    // 0, 4 when the screen could not be read, 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 8) return 254;
        int[] n;
        try { n = args.Skip(2).Take(5).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
        var path = Name(args[1], args[7], DateTime.Now);
        if (!Save(path, new Rectangle(n[1], n[2], n[3], n[4]), n[0])) return 4;
        Console.WriteLine(path);
        return 0;
    }
}

// "Something is wrong now", from the couch (Minus and Plus held together for two seconds) or from
// the tray menu. The person cannot say from the couch when it went wrong, and the evidence is
// pruned within hours, so a mark keeps it: one screenshot now, the last ones before it, and the
// last stretch of the trace, the helper's log and Kodi's log, in marks/<time>/, which nothing
// prunes. The helper then logs an ERROR naming that folder: what the person saw is a defect, and
// the health check carries it to the fix pass.
static class Mark {
    public static readonly string Dir = Path.Combine(Cfg.Dir, "marks");
    public const long Tail = 3L * 1024 * 1024;
    public const int ShotsKept = 30;
    // A mark's `why` from the tray's desk item; checks/desk_wake.py matches this text.
    public const string DeskWokeWrong = "the tray menu: a desk monitor woke with a wrong picture";
    public static string Now(string marksDir, string shotsDir, int shots, long tail, string why, string[] files, Rectangle tv) {
        var at = DateTime.Now;
        if (tv.Width > 0 && tv.Height > 0) Shots.Save(Shots.Name(shotsDir, "mark", at), tv, Shots.Keep);
        var dest = Path.Combine(marksDir, at.ToString("yyyyMMdd-HHmmss"));
        Directory.CreateDirectory(dest);
        File.WriteAllText(Path.Combine(dest, "why.txt"), at.ToString("yyyy-MM-dd HH:mm:ss.fff") + " " + why + Environment.NewLine);
        foreach (var f in files) CopyTail(f, Path.Combine(dest, Path.GetFileName(f)), tail);
        if (Directory.Exists(shotsDir))
            foreach (var s in new DirectoryInfo(shotsDir).GetFiles("*.jpg").OrderByDescending(x => x.Name).Take(shots))
                s.CopyTo(Path.Combine(dest, s.Name), true);
        return dest;
    }
    // The last `tail` bytes of a file another process may be writing; nothing for a missing one.
    static void CopyTail(string src, string dest, long tail) {
        if (!File.Exists(src)) return;
        using (var s = new FileStream(src, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete))
        using (var d = new FileStream(dest, FileMode.Create)) {
            s.Seek(Math.Max(0, s.Length - tail), SeekOrigin.Begin);
            s.CopyTo(d);
        }
    }
    // `TvShell.exe mark <marks dir> <shots dir> <shots> <tail bytes> <x> <y> <w> <h> <why> <file>...`:
    // prints the mark's folder, exits 0, 254 on bad arguments. Logs nothing: the ERROR is the helper's.
    public static int Cli(string[] args) {
        if (args.Length < 10) return 254;
        int shots; long tail; int[] r;
        if (!int.TryParse(args[3], out shots) || !long.TryParse(args[4], out tail)) return 254;
        try { r = args.Skip(5).Take(4).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
        Console.WriteLine(Now(args[1], args[2], shots, tail, args[9], args.Skip(10).ToArray(), new Rectangle(r[0], r[1], r[2], r[3])));
        return 0;
    }
}

// A mark sends a fixer at once. Its ERROR waits for devkit's health check, which runs on its
// half-hourly fire, and the owner asked for a fix the moment a problem is marked. So the mark starts
// that fire now (`e2e-pass.py run --due`): it runs the health check whether the PC is idle or not,
// the check turns red on the mark's ERROR, and devkit's fix trigger sends a fixer within minutes,
// through its own ledger, budget and dedupe. Not `run --no-wait tvshell`: that runs only the local
// test tier, which no longer reads health, so a mark on 2026-12-09 21:35 started a run that passed
// and sent no one. The helper starts nothing else and decides nothing about the fix. Without
// DEVKIT_DIR the mark waits for the scheduled run, as before.
static class MarkFix {
    public const string Project = "tvshell";

    // Pure: the program and arguments that start the run, or null without a devkit checkout.
    public static string[] Command(string devkitDir) {
        if (string.IsNullOrWhiteSpace(devkitDir)) return null;
        var script = Path.Combine(devkitDir.Trim(), "scripts", "e2e-pass.py");
        // `python`, started without a window: this PC has no pythonw on its PATH (2026-11-29 11:31,
        // "The system cannot find the file specified", and the mark sent no one).
        return new[] { "python", "\"" + script + "\" run --due" };
    }

    // The fixer itself, started by the mark. devkit's run above reaches a fixer only through its fix
    // pass, and on 2026-12-11 that pass was held behind its own harness work: marks taken at 16:40
    // and 16:42 had no fixer at 16:55. The owner's rule is that a mark is fixed at once, so the mark
    // starts a background Claude Code session in a worktree of its own, in the tvshell checkout
    // beside devkit's (the projects root devkit's pass uses), told where the mark is. devkit's run is
    // then only the fallback, when the session cannot start; its scheduled health check still sees
    // a mark no fixer resolved.
    public static string Checkout(string devkitDir) {
        if (string.IsNullOrWhiteSpace(devkitDir)) return null;
        var root = Path.GetDirectoryName(devkitDir.Trim().TrimEnd('\\', '/'));
        return string.IsNullOrEmpty(root) ? null : Path.Combine(root, Project);
    }

    // The command that gives the session's bare `claude --worktree` tree its .venv: devkit's own
    // (`project_env.SYNC_COMMAND`). The toolchain is in pyproject's `dev` extra, which a bare
    // `uv sync` leaves out: the 16:42 mark's session ran that, found no pytest, and spent two
    // turns finding the flags (devkit ledger ad134cbd, 2026-12-11).
    public const string Provision = "uv sync --all-extras --all-groups";

    // Pure: the opening prompt, one line. Its first sentence is the one devkit's fix pass opens a
    // fixer with, which is what exempts a fixer from session-scope.md (tests, provisioning).
    public static string Prompt(string markDir) {
        return "You are a fixer session, dispatched by the fix pass: TvShell started you the moment the owner marked a problem on the TV, "
            + "so the fix is wanted now. Read .claude/fixer.md first, then CLAUDE.md's 'Logging and the runtime health check'. "
            + "The mark is " + markDir + ": its why.txt, screenshots, trace.log, tvshell.log and kodi.log. "
            + "The worktree arrives with no .venv: provision it first with " + Provision + ". "
            + "Diagnose from the trace and the screenshots, write the regression test first, fix the helper, deploy it "
            + "(python -m tvshell.deploy --no-drill, someone is using the TV) and land it with /land. "
            + "Then write resolved.txt in the mark's folder saying what you found and what you changed, "
            + "or what blocks the fix if you could not make it.";
    }

    // Pure: the arguments to `claude` for the session (the program is `claude`, from the PATH). As
    // devkit starts a background fixer: no MCP servers (a browser server was a third of a fixer's
    // memory), and no AskUserQuestion, since nobody watches it. The worktree and the name carry the
    // mark's stamp, so `claude agents` shows which mark a session is at.
    public static string SessionArgs(string markDir) {
        var stamp = Path.GetFileName((markDir ?? "").TrimEnd('\\', '/'));
        if (stamp == "") return null;
        return "--bg --worktree mark-" + stamp + " --name \"tvshell mark " + stamp + "\" --strict-mcp-config"
            + " --disallowedTools AskUserQuestion -- \"" + Prompt(markDir).Replace("\"", "'") + "\"";
    }

    // Starts the fixer for the mark in `markDir`; falls back to devkit's run when it cannot. True
    // when either started.
    public static bool Start(string markDir) {
        var devkit = Environment.GetEnvironmentVariable("DEVKIT_DIR");
        var checkout = Checkout(devkit);
        var args = SessionArgs(markDir);
        if (checkout == null || !Directory.Exists(checkout)) Cfg.Warn("mark: no tvshell checkout beside DEVKIT_DIR (" + (checkout ?? "unset") + "), so no fixer session is started");
        else if (args == null) Cfg.Warn("mark: no mark folder, so no fixer session is started");
        else {
            try {
                var p = Process.Start(new ProcessStartInfo("claude", args) { UseShellExecute = false, CreateNoWindow = true, WorkingDirectory = checkout });
                // It inherits the helper's above-normal class (OwnPriority); a fixer's builds and
                // tests must not take time from the game.
                try { p.PriorityClass = ProcessPriorityClass.Normal; } catch { }
                Cfg.Log("mark: started a fixer session at " + markDir + " in " + checkout + " (claude pid " + p.Id + ")");
                return true;
            } catch (Exception ex) { Cfg.Warn("mark: cannot start a fixer session (claude " + args + "): " + ex.Message); }
        }
        return Start();
    }

    // Starts the run without waiting or showing a window; logs what it did. True when it started.
    public static bool Start() {
        var cmd = Command(Environment.GetEnvironmentVariable("DEVKIT_DIR"));
        if (cmd == null) { Cfg.Warn("mark: DEVKIT_DIR is not set, so no fixer is sent now; the scheduled run will see it"); return false; }
        try {
            var p = Process.Start(new ProcessStartInfo(cmd[0], cmd[1]) { UseShellExecute = false, CreateNoWindow = true });
            try { p.PriorityClass = ProcessPriorityClass.Normal; } catch { }   // not the helper's above normal
            Cfg.Log("mark: started devkit's health check for " + Project + " (pid " + p.Id + "), which sends a fixer at the mark");
            return true;
        } catch (Exception ex) { Cfg.Warn("mark: cannot start devkit's health check (" + cmd[0] + " " + cmd[1] + "): " + ex.Message); return false; }
    }

    // `TvShell.exe mark-fix-start`: Start against this process's DEVKIT_DIR; exits 0 when the run
    // started, 1 when not, 254 on bad arguments.
    public static int StartCli(string[] args) {
        if (args.Length != 1) return 254;
        return Start() ? 0 : 1;
    }

    // `TvShell.exe mark-fix-session <devkit dir> <mark dir>`: prints Checkout and SessionArgs on two
    // lines and exits 0, 1 when either is null; 254 on bad arguments.
    public static int SessionCli(string[] args) {
        if (args.Length != 3) return 254;
        var checkout = Checkout(args[1]); var session = SessionArgs(args[2]);
        if (checkout == null || session == null) return 1;
        Console.WriteLine(checkout);
        Console.WriteLine(session);
        return 0;
    }

    // `TvShell.exe mark-fix <devkit dir>`: prints Command's program and arguments on two lines and
    // exits 0, or exits 1 when it is null; 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 2) return 254;
        var cmd = Command(args[1]);
        if (cmd == null) return 1;
        Console.WriteLine(cmd[0]);
        Console.WriteLine(cmd[1]);
        return 0;
    }
}

// That a mark was taken, where the person is: a chime and a banner across the top of the TV for a
// few seconds. Without them, holding Minus and Plus did nothing anyone could see, and the person
// could not tell a mark taken from one missed. The banner never takes focus (the controller must
// stay with what it drives), lets clicks and WindowFromPoint through, and sits clear of the TV's
// centre, which Uncovered reads; it is the helper's own window, so TvSeat leaves it on the TV.
static class Cue {
    public static readonly string Chime = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Windows), @"Media\tada.wav");

    sealed class Banner : Form {
        protected override bool ShowWithoutActivation { get { return true; } }
        protected override CreateParams CreateParams {
            get {
                var p = base.CreateParams;
                p.ExStyle |= 0x8 /*TOPMOST*/ | 0x80 /*TOOLWINDOW*/ | 0x20 /*TRANSPARENT*/ | 0x80000 /*LAYERED*/ | 0x08000000 /*NOACTIVATE*/;
                return p;
            }
        }
    }

    // Shows the banner on `screen` and closes it after `ms`; returns it, already shown.
    public static Form Show(Rectangle screen, string text, int ms) {
        int h = Math.Max(60, screen.Height / 7);
        var f = new Banner {
            FormBorderStyle = FormBorderStyle.None, ShowInTaskbar = false, TopMost = true, StartPosition = FormStartPosition.Manual,
            BackColor = Color.FromArgb(20, 110, 60), Opacity = 0.92,
            Bounds = new Rectangle(screen.X, screen.Y + screen.Height / 12, screen.Width, h),
        };
        f.Controls.Add(new Label {
            Text = text, Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, ForeColor = Color.White,
            Font = new Font("Segoe UI", Math.Max(12, h / 3), FontStyle.Bold, GraphicsUnit.Pixel),
        });
        var t = new System.Windows.Forms.Timer { Interval = Math.Max(1, ms) };
        t.Tick += (s, e) => { t.Stop(); t.Dispose(); f.Close(); };
        f.Show();
        t.Start();
        return f;
    }

    // Plays `wav` without waiting; false when it cannot (no file, no audio device).
    public static bool Sound(string wav) {
        try { var p = new System.Media.SoundPlayer(wav); p.Load(); p.Play(); return true; } catch (Exception) { return false; }
    }

    // `TvShell.exe cue <x> <y> <w> <h> <ms> <wav|-> <text>`: shows the banner for `ms`, playing `wav`
    // first unless "-"; exits 0, 3 when the sound could not play, 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 8) return 254;
        int[] n;
        try { n = args.Skip(1).Take(5).Select(int.Parse).ToArray(); } catch (Exception) { return 254; }
        if (n[2] <= 0 || n[3] <= 0 || n[4] < 0) return 254;
        bool played = args[6] == "-" || Sound(args[6]);
        Application.Run(Show(new Rectangle(n[0], n[1], n[2], n[3]), args[7], n[4]));
        return played ? 0 : 3;
    }
}

// Who holds UDP ports. Windows' System log has recorded "all ephemeral UDP ports in use" (Tcpip
// 4266) once or twice a day for weeks, and an online game drops its connection when that
// happens; between spikes there are a few dozen endpoints, so a look afterwards names nobody.
// The helper counts them every few seconds and names the owners while the count is high.
static class Ports {
    [DllImport("iphlpapi.dll")] static extern uint GetExtendedUdpTable(IntPtr table, ref int size, bool sort, int af, int cls, uint reserved);
    // Endpoints per owning pid, IPv4 and IPv6; empty when Windows will not say.
    public static Dictionary<uint, int> UdpOwners() {
        var owners = new Dictionary<uint, int>();
        // MIB_UDPTABLE_OWNER_PID rows: address, port, pid (12 bytes); the IPv6 rows: address (16),
        // scope id, port, pid (28 bytes). The pid is each row's last field.
        foreach (var af in new[] { 2, 23 }) {
            int rowSize = af == 2 ? 12 : 28, size = 0;
            GetExtendedUdpTable(IntPtr.Zero, ref size, false, af, 1 /*UDP_TABLE_OWNER_PID*/, 0);
            if (size <= 0) continue;
            var buf = Marshal.AllocHGlobal(size);
            try {
                if (GetExtendedUdpTable(buf, ref size, false, af, 1, 0) != 0) continue;
                int n = Marshal.ReadInt32(buf);
                for (int i = 0; i < n; i++) {
                    uint pid = (uint)Marshal.ReadInt32(buf, 4 + i * rowSize + rowSize - 4);
                    int c; owners.TryGetValue(pid, out c); owners[pid] = c + 1;
                }
            } finally { Marshal.FreeHGlobal(buf); }
        }
        return owners;
    }
    // "1234 UDP endpoints: chrome[7324] 900, svchost[19024] 16, ..." - the `top` largest owners.
    public static string Describe(Dictionary<uint, int> owners, int top) {
        var parts = owners.OrderByDescending(kv => kv.Value).Take(top).Select(kv => {
            string name = "?";
            try { using (var p = Process.GetProcessById((int)kv.Key)) name = p.ProcessName; } catch { }
            return name + "[" + kv.Key + "] " + kv.Value;
        });
        return owners.Values.Sum() + " UDP endpoints: " + string.Join(", ", parts);
    }
    // `TvShell.exe udp-owners`: prints Describe for the five largest owners, exits 0.
    public static int Cli(string[] args) { Console.WriteLine(Describe(UdpOwners(), 5)); return 0; }
}

// Which windows may sit on the TV. Windows moves open windows around when the displays come back
// in a different layout, and an app (a browser, say) then saves that position and reopens on the
// TV, where the mouse - confined to the desk - cannot reach it. So an ordinary desk window found
// on the TV goes back to the desk. Only what the TV runs stays: Kodi, Steam (Big Picture and its
// menus), the YouTube browser, and the game and its store launcher.
static class TvSeat {
    static readonly string[] TvProcesses = { "kodi", "steam", "steamwebhelper", "gameoverlayui", "gameoverlayui64" };

    // `process` is the process name without ".exe"; `youTube` says the window is the YouTube
    // browser's, which is an ordinary chrome process told apart only by its profile.
    public static bool BelongsOnTv(string process, bool youTube, string game, string gameLauncher) {
        if (youTube) return true;
        var p = process ?? "";
        if (TvProcesses.Any(t => string.Equals(t, p, StringComparison.OrdinalIgnoreCase))) return true;
        return (game.Length > 0 && string.Equals(p, game, StringComparison.OrdinalIgnoreCase))
            || (gameLauncher.Length > 0 && string.Equals(p, gameLauncher, StringComparison.OrdinalIgnoreCase));
    }

    // The YouTube browser: chrome's main process (no --type= switch) on the TvShell profile. A
    // recorded PID alone is not enough: if the launcher is killed its PID file stays, and Windows
    // may give that PID to the person's own Chrome.
    public static bool IsYouTubeBrowser(string commandLine, string profile) {
        var cmd = commandLine ?? "";
        return profile.Length > 0 && cmd.IndexOf(profile, StringComparison.OrdinalIgnoreCase) >= 0
            && cmd.IndexOf("--type=", StringComparison.Ordinal) < 0;
    }

    // Where a window found on the TV goes on the desk: the same offset from the top-left corner,
    // its size kept but never larger than the desk, and wholly on the desk.
    public static Rectangle DeskRect(Rectangle win, Rectangle tv, Rectangle desk) {
        int w = Math.Min(win.Width, desk.Width), h = Math.Min(win.Height, desk.Height);
        int x = desk.X + Math.Max(0, Math.Min(win.X - tv.X, desk.Width - w));
        int y = desk.Y + Math.Max(0, Math.Min(win.Y - tv.Y, desk.Height - h));
        return new Rectangle(x, y, w, h);
    }

    // `TvShell.exe tv-seat belongs <process> <youtube 0|1> <game|-> <launcher|->`: exits 1 when
    // the window stays on the TV, 0 when it goes to the desk.
    // `TvShell.exe tv-seat youtube <command line> <profile>`: exits 1 for the YouTube browser.
    // `TvShell.exe tv-seat desk-rect <x,y,w,h win> <tv> <desk>`: prints x,y,w,h, exits 0.
    // All exit 254 on bad arguments. Lets the tests exercise these without windows or displays.
    public static int Cli(string[] args) {
        if (args.Length == 6 && args[1] == "belongs" && (args[3] == "0" || args[3] == "1"))
            return BelongsOnTv(args[2], args[3] == "1", args[4] == "-" ? "" : args[4], args[5] == "-" ? "" : args[5]) ? 1 : 0;
        if (args.Length == 4 && args[1] == "youtube") return IsYouTubeBrowser(args[2], args[3]) ? 1 : 0;
        if (args.Length == 5 && args[1] == "desk-rect") {
            Rectangle win, tv, desk;
            if (!ParseRect(args[2], out win) || !ParseRect(args[3], out tv) || !ParseRect(args[4], out desk)) return 254;
            var r = DeskRect(win, tv, desk);
            Console.WriteLine(r.X + "," + r.Y + "," + r.Width + "," + r.Height);
            return 0;
        }
        return 254;
    }
    static bool ParseRect(string s, out Rectangle r) {
        r = Rectangle.Empty;
        var p = s.Split(',');
        int x, y, w, h;
        if (p.Length != 4 || !int.TryParse(p[0], out x) || !int.TryParse(p[1], out y) || !int.TryParse(p[2], out w) || !int.TryParse(p[3], out h)) return false;
        r = new Rectangle(x, y, w, h);
        return true;
    }
}

static class N {
    public delegate bool EnumProc(IntPtr h, IntPtr l);
    [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr l);
    [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsIconic(IntPtr h);
    [DllImport("user32.dll")] public static extern bool IsZoomed(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetWindow(IntPtr h, uint cmd);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetClassName(IntPtr h, StringBuilder s, int n);
    [DllImport("dwmapi.dll")] public static extern int DwmGetWindowAttribute(IntPtr h, int attr, out int v, int size);
    public static bool IsCloaked(IntPtr h) { int c; return DwmGetWindowAttribute(h, 14 /*DWMWA_CLOAKED*/, out c, 4) == 0 && c != 0; }
    public static string ClassOf(IntPtr h) { var sb = new StringBuilder(256); GetClassName(h, sb, 256); return sb.ToString(); }
    [DllImport("user32.dll")] public static extern bool DestroyIcon(IntPtr h);
    [DllImport("user32.dll")] public static extern bool PostMessage(IntPtr h, uint msg, IntPtr w, IntPtr l);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int GetWindowText(IntPtr h, StringBuilder s, int n);
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, out uint p);
    [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint f);
    [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool ShowWindowAsync(IntPtr h, int cmd);
    [DllImport("user32.dll")] public static extern bool IsHungAppWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern bool SetProcessDpiAwarenessContext(IntPtr c);
    [DllImport("user32.dll")] public static extern bool RegisterHotKey(IntPtr h, int id, uint mod, uint vk);
    [DllImport("user32.dll")] public static extern bool UnregisterHotKey(IntPtr h, int id);
    [DllImport("user32.dll")] public static extern IntPtr WindowFromPoint(POINT p);
    [DllImport("user32.dll")] public static extern IntPtr GetAncestor(IntPtr h, uint flags);
    [DllImport("user32.dll")] public static extern int GetWindowLong(IntPtr h, int i);
    [DllImport("user32.dll")] public static extern int SetWindowLong(IntPtr h, int i, int v);
    [DllImport("user32.dll")] public static extern bool GetClientRect(IntPtr h, out RECT r);
    [DllImport("user32.dll")] public static extern bool ClientToScreen(IntPtr h, ref POINT p);
    public static Rectangle ClientScreenRect(IntPtr h) {
        RECT c; GetClientRect(h, out c); var p = new POINT();
        ClientToScreen(h, ref p);
        return new Rectangle(p.X, p.Y, c.R - c.L, c.B - c.T);
    }
    [DllImport("user32.dll")] public static extern bool ClipCursor(ref RECT r);
    [DllImport("user32.dll")] public static extern bool GetClipCursor(out RECT r);
    [DllImport("user32.dll")] public static extern bool SetCursorPos(int x, int y);
    [DllImport("user32.dll")] public static extern bool GetCursorInfo(ref CURSORINFO c);
    [StructLayout(LayoutKind.Sequential)] public struct CURSORINFO { public int Size, Flags; public IntPtr Cursor; public POINT At; }
    [DllImport("user32.dll")] public static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr h, IntPtr p);
    [DllImport("kernel32.dll")] public static extern uint GetCurrentThreadId();
    [DllImport("user32.dll")] public static extern bool AttachThreadInput(uint a, uint b, bool attach);
    [DllImport("user32.dll")] public static extern bool BringWindowToTop(IntPtr h);
    [DllImport("user32.dll")] public static extern void keybd_event(byte vk, byte scan, uint flags, UIntPtr extra);
    [DllImport("user32.dll", SetLastError = true)] public static extern bool RegisterRawInputDevices(RAWINPUTDEVICE[] d, uint n, uint size);
    public delegate void WinEventProc(IntPtr hook, uint ev, IntPtr h, int obj, int child, uint thread, uint time);
    [DllImport("user32.dll")] public static extern IntPtr SetWinEventHook(uint min, uint max, IntPtr mod, WinEventProc fn, uint pid, uint thread, uint flags);
    [DllImport("user32.dll")] public static extern bool UnhookWinEvent(IntPtr h);
    [DllImport("user32.dll")] public static extern uint GetRawInputData(IntPtr h, uint cmd, IntPtr data, ref uint size, uint hdr);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool EnumDisplayDevices(string dev, uint i, ref DISPLAY_DEVICE dd, uint flags);
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)] public struct DISPLAY_DEVICE {
        public int cb;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string DeviceName;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceString;
        public int StateFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceID;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string DeviceKey;
    }
    // The monitor's device interface path on a display output, e.g. \\?\DISPLAY#ABC1234#5&...#{...};
    // the second segment is the EDID's manufacturer+product code. "" when nothing is attached.
    public static string MonitorId(string output) {
        var dd = new DISPLAY_DEVICE(); dd.cb = Marshal.SizeOf(typeof(DISPLAY_DEVICE));
        return EnumDisplayDevices(output, 0, ref dd, 1 /*EDD_GET_DEVICE_INTERFACE_NAME*/) ? (dd.DeviceID ?? "") : "";
    }
    // Windows' display-configuration API; DeskPrimary reads the arrays as bytes.
    [DllImport("user32.dll")] public static extern int GetDisplayConfigBufferSizes(uint flags, out uint paths, out uint modes);
    [DllImport("user32.dll")] public static extern int QueryDisplayConfig(uint flags, ref uint nPaths, byte[] paths, ref uint nModes, byte[] modes, IntPtr topology);
    [DllImport("user32.dll")] public static extern int SetDisplayConfig(uint nPaths, byte[] paths, uint nModes, byte[] modes, uint flags);
    [DllImport("user32.dll")] public static extern int DisplayConfigGetDeviceInfo(byte[] packet);
    // TvMode's second way to set the TV's resolution.
    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    public struct DEVMODE {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string DeviceName;
        public short SpecVersion, DriverVersion, Size, DriverExtra;
        public int Fields, PositionX, PositionY, DisplayOrientation, DisplayFixedOutput;
        public short Color, Duplex, YResolution, TTOption, Collate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 32)] public string FormName;
        public short LogPixels;
        public int BitsPerPel, PelsWidth, PelsHeight, DisplayFlags, DisplayFrequency;
        public int ICMMethod, ICMIntent, MediaType, DitherType, Reserved1, Reserved2, PanningWidth, PanningHeight;
    }
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern bool EnumDisplaySettings(string device, int mode, ref DEVMODE dm);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)] public static extern int ChangeDisplaySettingsEx(string device, ref DEVMODE dm, IntPtr hwnd, int flags, IntPtr param);
    [StructLayout(LayoutKind.Sequential)] public struct RAWINPUTDEVICE { public ushort UsagePage, Usage; public uint Flags; public IntPtr Target; }
    [StructLayout(LayoutKind.Sequential)] public struct RECT { public int L, T, R, B; }
    [StructLayout(LayoutKind.Sequential)] public struct POINT { public int X, Y; }

    public delegate IntPtr HookProc(int code, IntPtr w, IntPtr l);
    [DllImport("user32.dll", SetLastError = true)] public static extern IntPtr SetWindowsHookEx(int id, HookProc fn, IntPtr mod, uint thread);
    [DllImport("user32.dll")] public static extern bool UnhookWindowsHookEx(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr CallNextHookEx(IntPtr h, int code, IntPtr w, IntPtr l);
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode)] public static extern IntPtr GetModuleHandle(string name);
    [DllImport("user32.dll")] public static extern bool IsWindow(IntPtr h);
    [DllImport("user32.dll")] public static extern IntPtr GetShellWindow();
    [DllImport("user32.dll")] public static extern void SwitchToThisWindow(IntPtr h, bool altTab);
    [StructLayout(LayoutKind.Sequential)] public struct KBDLLHOOKSTRUCT { public uint Vk, Scan, Flags, Time; public IntPtr Extra; }

    // Give focus to a window even though we are a background process. True when it took:
    // Windows can refuse a background process, and a silent refusal leaves the controller
    // (or the keyboard) talking to the other screen.
    public static bool Focus(IntPtr h) {
        var fg = GetForegroundWindow();
        if (fg == h) return true;
        uint me = GetCurrentThreadId(), fgThread = AttachTarget(fg, me);
        if (fgThread == 0 && fg != IntPtr.Zero && GetWindowThreadProcessId(fg, IntPtr.Zero) != me) {
            uint pid; GetWindowThreadProcessId(fg, out pid);
            Cfg.Log("focus: the focused window 0x" + fg.ToInt64().ToString("X") + " (pid " + pid + ") is not answering -> focusing without attaching to it");
        }
        bool att = fgThread != 0 && AttachThreadInput(me, fgThread, true);
        BringWindowToTop(h); SetForegroundWindow(h);
        if (att) AttachThreadInput(me, fgThread, false);
        if (Landed(h, GetForegroundWindow)) return true;
        SwitchToThisWindow(h, true);
        return Landed(h, GetForegroundWindow);
    }
    // The thread Focus attaches its input to: the focused window's, 0 for none. Attached, the
    // switch waits for that thread to take its deactivation, and a game that is busy (the game
    // changing screens answers nothing for 10 s) held the helper's thread 8 to 11 s on
    // 2026-12-08 and 12-09, every press and focus change behind it. So a window that does not
    // answer within 250 ms is not attached to; Windows may then refuse the switch, which
    // Focus reports, rather than hang on it.
    public static uint AttachTarget(IntPtr fg, uint me) {
        uint t = fg == IntPtr.Zero ? 0 : GetWindowThreadProcessId(fg, IntPtr.Zero);
        if (t == 0 || t == me) return 0;
        return Answers(fg, 250) ? t : 0;
    }
    [DllImport("user32.dll")] static extern IntPtr SendMessageTimeout(IntPtr h, uint msg, IntPtr w, IntPtr l, uint flags, uint ms, out IntPtr result);
    // Whether the window's thread handles a message within `ms` (WM_NULL; a hung one at once not).
    public static bool Answers(IntPtr h, uint ms) {
        IntPtr r;
        return SendMessageTimeout(h, 0 /*WM_NULL*/, IntPtr.Zero, IntPtr.Zero, 0x1 | 0x2 /*SMTO_BLOCK|SMTO_ABORTIFHUNG*/, ms, out r) != IntPtr.Zero;
    }
    // Holds a test window's thread busy, no message handled, until `asked` is set (10 s at most)
    // and for `late` ms more. Sleep, not an event's WaitOne, which handles sent messages.
    static void StayBusy(ref int asked, int late) {
        var held = Stopwatch.StartNew();
        while (Thread.VolatileRead(ref asked) == 0 && held.ElapsedMilliseconds < 10000) Thread.Sleep(20);
        Thread.Sleep(late);
    }
    // A busy-window check's verdict, taken again on a fresh window, three times at most, while it
    // is one of `waited`. Those are judged by the clock, and a stalled PC stretches a decision
    // past their 1 s too; a call that really waits for the busy thread does so every time.
    static int WaitedEveryTime(Func<int> check, params int[] waited) {
        int result = check();
        for (int i = 1; i < 3 && waited.Contains(result); i++) result = check();
        return result;
    }
    // `TvShell.exe focus-attach-busy [late ms]`: AttachTarget against a window whose thread answers
    // nothing, as the game's does while it changes screens, until it has been asked once (10 s at
    // most) and for `late` ms more. 0: not attached to it while busy, decided in under 1 s, and
    // attached once it answers; 1: attached to the busy thread (the stall); 2: the decision
    // waited; 3: not attached within 15 s to an answering thread. It is asked until then, not
    // once at a set time: on a stalled PC an answering thread can miss one 250 ms ask.
    public static int AttachBusyCli(string[] args) {
        int late = args.Length > 1 ? int.Parse(args[1]) : 0;
        return WaitedEveryTime(() => AttachBusy(late), 2);
    }
    static int AttachBusy(int late) {
        int asked = 0, done = 0;
        IntPtr h = IntPtr.Zero; uint thread = 0;
        var ready = new ManualResetEvent(false);
        var t = new Thread(() => {
            var f = new Form { FormBorderStyle = FormBorderStyle.None, StartPosition = FormStartPosition.Manual,
                Bounds = new Rectangle(0, 0, 200, 150), ShowInTaskbar = false, Opacity = 0 };
            f.Show(); h = f.Handle; thread = GetCurrentThreadId(); ready.Set();
            StayBusy(ref asked, late);
            while (Thread.VolatileRead(ref done) == 0) { Application.DoEvents(); Thread.Sleep(20); }
            f.Close();
        });
        t.SetApartmentState(ApartmentState.STA); t.IsBackground = true; t.Start();
        ready.WaitOne();
        uint me = GetCurrentThreadId();
        var sw = Stopwatch.StartNew();
        uint busy = AttachTarget(h, me);
        long took = sw.ElapsedMilliseconds;
        Thread.VolatileWrite(ref asked, 1);
        uint answering = 0;
        for (var asking = Stopwatch.StartNew(); answering == 0 && asking.ElapsedMilliseconds < 15000; Thread.Sleep(20))
            answering = AttachTarget(h, me);
        Thread.VolatileWrite(ref done, 1);
        t.Join();
        if (busy != 0) return 1;
        if (took >= 1000) return 2;
        return answering == thread && thread != 0 ? 0 : 3;
    }
    // A focus change completes asynchronously: mid-switch the foreground is no window at all, and
    // the target gets it some ms later. Reading it at once logged "refused (focus stays with no
    // window)" for switches that then succeeded, so wait while it is in flight (at most 300 ms).
    static bool Landed(IntPtr h, Func<IntPtr> foreground) {
        for (int i = 0; i < 15; i++) {
            var fg = foreground();
            if (fg == h) return true;
            if (fg != IntPtr.Zero && i >= 2) return false;   // settled on another window
            System.Threading.Thread.Sleep(20);
        }
        return foreground() == h;
    }
    // `TvShell.exe focus-landed <target> <foreground>...`: Landed against a scripted foreground, one
    // value per reading, the last one repeating (0 is no window). Exits 1 landed, 0 not, 254 on bad
    // arguments. Lets the tests exercise it without moving the focus.
    public static int LandedCli(string[] args) {
        long[] w;
        try { w = args.Skip(1).Select(long.Parse).ToArray(); } catch (Exception) { return 254; }
        if (w.Length < 2) return 254;
        int next = 1;
        return Landed(new IntPtr(w[0]), () => new IntPtr(w[Math.Min(next++, w.Length - 1)])) ? 1 : 0;
    }
    public const uint SWP_NOZORDER = 0x4, SWP_NOACTIVATE = 0x10, SWP_FRAMECHANGED = 0x20;

    public static List<IntPtr> WindowsOf(Func<uint, bool> pidOk, Func<string, bool> titleOk) {
        var res = new List<IntPtr>();
        EnumWindows((h, l) => {
            if (!IsWindowVisible(h)) return true;
            uint pid; GetWindowThreadProcessId(h, out pid);
            if (!pidOk(pid)) return true;
            var sb = new StringBuilder(256); GetWindowText(h, sb, 256);
            if (titleOk(sb.ToString())) res.Add(h);
            return true;
        }, IntPtr.Zero);
        return res;
    }
    public static Rectangle Rect(IntPtr h) { RECT r; GetWindowRect(h, out r); return Rectangle.FromLTRB(r.L, r.T, r.R, r.B); }
    // Asks the window's own thread to make the move (SWP_ASYNCWINDOWPOS) and returns at once. A
    // synchronous move waits for that thread, and a game still loading answers nothing: on
    // 2026-12-07 moving it to the desk held the helper's thread 9 and 11 s, every press and focus
    // change behind it. The same move is not asked again for 15 s while it has not landed, so a
    // busy window gets one request rather than one per tick. Returns whether it asked.
    static readonly Dictionary<IntPtr, KeyValuePair<Rectangle, DateTime>> placing = new Dictionary<IntPtr, KeyValuePair<Rectangle, DateTime>>();
    public const uint SWP_ASYNCWINDOWPOS = 0x4000;
    public static bool Place(IntPtr h, Rectangle b, bool activate) {
        lock (placing) {
            foreach (var gone in placing.Keys.Where(w => !IsWindow(w)).ToList()) placing.Remove(gone);
            KeyValuePair<Rectangle, DateTime> last;
            if (placing.TryGetValue(h, out last) && last.Key == b && (DateTime.Now - last.Value).TotalSeconds < 15) return false;
            placing[h] = new KeyValuePair<Rectangle, DateTime>(b, DateTime.Now);
        }
        if (IsIconic(h)) ShowWindowAsync(h, 9 /*SW_RESTORE*/);
        SetWindowPos(h, IntPtr.Zero, b.X, b.Y, b.Width, b.Height, SWP_ASYNCWINDOWPOS | SWP_NOZORDER | SWP_FRAMECHANGED | (activate ? 0 : SWP_NOACTIVATE));
        if (activate) SetForegroundWindow(h);
        return true;
    }

    // `TvShell.exe place-busy`: Place against a window whose thread stops answering for 3 s, as a
    // loading game's does. 0: Place returned at once, the move landed once the thread answered,
    // and the same move asked again meanwhile was not sent; 1: Place waited for the thread;
    // 2: the move never landed; 3: the repeat was sent.
    public static int PlaceBusyCli() { return WaitedEveryTime(PlaceBusy, 1); }
    static int PlaceBusy() {
        IntPtr h = IntPtr.Zero;
        Rectangle landed = Rectangle.Empty;
        var ready = new ManualResetEvent(false);
        var t = new Thread(() => {
            var f = new Form { FormBorderStyle = FormBorderStyle.None, StartPosition = FormStartPosition.Manual,
                Bounds = new Rectangle(0, 0, 200, 150), ShowInTaskbar = false, Opacity = 0 };
            f.Show(); h = f.Handle; ready.Set();
            Thread.Sleep(3000);   // busy: no message is handled
            var until = DateTime.Now.AddSeconds(2);
            while (DateTime.Now < until) { Application.DoEvents(); Thread.Sleep(20); }
            landed = Rect(h);
            f.Close();
        });
        t.SetApartmentState(ApartmentState.STA); t.IsBackground = true; t.Start();
        ready.WaitOne();
        var to = new Rectangle(40, 30, 220, 160);
        var sw = Stopwatch.StartNew();
        Place(h, to, false);
        long took = sw.ElapsedMilliseconds;
        bool again = Place(h, to, false);
        t.Join();
        if (took >= 1000) return 1;
        if (landed != to) return 2;
        return again ? 3 : 0;
    }

    // Changing another process's window waits for that window's thread: z-order and style changes
    // are messages it must handle, and SetWindowPos and SetWindowLong return only once it has. On
    // 2026-12-10 at 20:50 Kodi was loading its programme guide with its window unanswered, the
    // desk took focus, and the helper's thread was stuck 16 s, every press and focus change behind
    // it. So these ask first (Answers, 250 ms) and return false, doing nothing, for a busy window;
    // the next tick asks again.
    // Puts the window just below `after` (IntPtr.Zero: on top), without activating it.
    public static bool Raise(IntPtr h, IntPtr after) {
        if (!Answers(h, 250)) return false;
        SetWindowPos(h, after, 0, 0, 0, 0, 0x1 | 0x2 | SWP_NOACTIVATE /*NOSIZE|NOMOVE*/);
        return true;
    }
    // Strips the window's border and fits its client area to `b`.
    public static bool FitBorderless(IntPtr h, Rectangle b) {
        if (!Answers(h, 250)) return false;
        SetWindowLong(h, -16, GetWindowLong(h, -16) & ~0x00CF0000);
        SetWindowPos(h, IntPtr.Zero, b.X, b.Y, b.Width, b.Height, SWP_NOZORDER | SWP_FRAMECHANGED | SWP_NOACTIVATE);
        return true;
    }
    // `TvShell.exe window-busy [late ms]`: Raise and FitBorderless against a window whose thread
    // answers nothing (StayBusy), as Kodi's does loading its guide. 0: both returned false within
    // 1 s while it was busy and FitBorderless fitted it once it answered; 1: Raise waited or
    // claimed the busy window; 2: FitBorderless did; 3: the answering window was not fitted
    // within 15 s, asked again until then as the tick does.
    public static int WindowBusyCli(string[] args) {
        int late = args.Length > 1 ? int.Parse(args[1]) : 0;
        return WaitedEveryTime(() => WindowBusy(late), 1, 2);
    }
    static int WindowBusy(int late) {
        int asked = 0;
        IntPtr h = IntPtr.Zero;
        var ready = new ManualResetEvent(false);
        var done = new ManualResetEvent(false);
        var t = new Thread(() => {
            var f = new Form { FormBorderStyle = FormBorderStyle.Sizable, StartPosition = FormStartPosition.Manual,
                Bounds = new Rectangle(0, 0, 200, 150), ShowInTaskbar = false, Opacity = 0 };
            f.Show(); h = f.Handle; ready.Set();
            StayBusy(ref asked, late);
            while (!done.WaitOne(20)) Application.DoEvents();
            f.Close();
        });
        t.SetApartmentState(ApartmentState.STA); t.IsBackground = true; t.Start();
        ready.WaitOne();
        var to = new Rectangle(40, 30, 220, 160);
        var sw = Stopwatch.StartNew();
        bool raised = Raise(h, IntPtr.Zero);
        long raiseTook = sw.ElapsedMilliseconds;
        sw.Restart();
        bool fitted = FitBorderless(h, to);
        long fitTook = sw.ElapsedMilliseconds;
        Thread.VolatileWrite(ref asked, 1);
        bool fittedLater = false;
        for (var asking = Stopwatch.StartNew(); !fittedLater && asking.ElapsedMilliseconds < 15000; Thread.Sleep(20))
            fittedLater = FitBorderless(h, to);
        var client = ClientScreenRect(h);
        done.Set(); t.Join();
        if (raised || raiseTook >= 1000) return 1;
        if (fitted || fitTook >= 1000) return 2;
        return fittedLater && client == to ? 0 : 3;
    }
}

static class Program {
    [STAThread]
    static int Main(string[] args) {
        N.SetProcessDpiAwarenessContext(new IntPtr(-4)); // per-monitor v2: real pixel coordinates
        string mode = args.Length > 0 ? args[0].ToLowerInvariant() : "";
        Cfg.Role = mode == "" ? "helper" : mode;
        AppDomain.CurrentDomain.UnhandledException += (s, e) => Cfg.Error("unhandled exception, exiting: " + e.ExceptionObject);
        try {
            var gid = Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "steam-gameid.txt");
            if (File.Exists(gid)) Cfg.SteamGameId = File.ReadAllText(gid).Trim();
        } catch (Exception ex) { Cfg.Error("cannot read steam-gameid.txt: " + ex.Message); }
        Game.Load(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "game.cfg"));
        if (mode == "pick-tv") return TvDisplay.Cli(args);
        if (mode == "desk-area") return DeskArea.Cli(args);
        if (mode == "game-cursor") return GameCursor.Cli(args);
        if (mode == "plan-primary") return DeskPrimary.PlanCli(args);
        if (mode == "patch-addons") return Helper.PatchAddonsCli(args);
        if (mode == "blank-steam") return BlankSteam.Cli(args);
        if (mode == "pad-keys") return PadKeys.Cli(args);
        if (mode == "desk-key") return DeskKeys.Cli(args);
        if (mode == "desk-return") return DeskKeys.ReturnCli(args);
        if (mode == "close-store-launcher") return Launcher.CloseStoreLauncherCli();
        if (mode == "stop-kodi-video") return KodiLauncher.StopVideoCli(args);
        if (mode == "tile-launcher") return Launcher.TileLauncherCli(args);
        if (mode == "focus-landed") return N.LandedCli(args);
        if (mode == "place-busy") return N.PlaceBusyCli();
        if (mode == "focus-attach-busy") return N.AttachBusyCli(args);
        if (mode == "window-busy") return N.WindowBusyCli(args);
        if (mode == "stall-watch") return Stall.Cli();
        if (mode == "warm") return Warm.Cli();
        if (mode == "own-priority") return OwnPriority.Cli(args);
        if (mode == "working-set-floor") return WorkingSetFloor.Cli(args);
        if (mode == "multiband") return SoundLeveller.Cli(args);
        if (mode == "uncovered") return Uncovered.Cli(args);
        if (mode == "app-exit") return AppExit.Cli(args);
        if (mode == "bp-restart") return BpRestart.Cli(args);
        if (mode == "session-end") return SessionEnd.Cli(args);
        if (mode == "closed-by") return Helper.ClosedByCli(args);
        if (mode == "wait-out-kodi") return KodiLauncher.WaitOutCli(args);
        if (mode == "kodi-restart") return KodiLauncher.RestartCli(args);
        if (mode == "kodi-resume") return KodiLauncher.ResumeCli(args);
        if (mode == "kodi-sync-stuck") return KodiSync.StuckCli(args);
        if (mode == "kodi-sync-plan") return KodiSync.PlanCli(args);
        if (mode == "kodi-sync-tick") return KodiSync.TickCli(args);
        if (mode == "pad-press") return Pad.Cli(args);
        if (mode == "pad-focus") return PadFocus.Cli(args);
        if (mode == "pad-target") return PadFocus.TargetCli(args);
        if (mode == "pad-used-last") return PadFocus.UsedLastCli(args);
        if (mode == "tv-seat") return TvSeat.Cli(args);
        if (mode == "steam-game") return SteamGame.Cli(args);
        if (mode == "desk-blank") return DeskBlank.Cli(args);
        if (mode == "desk-video") return DeskVideo.Cli(args);
        if (mode == "tv-watch") return TvWatch.Cli(args);
        if (mode == "audio") return Audio.Cli(args);
        if (mode == "trace") return Trace.Cli(args);
        if (mode == "pad-names") return PadNames.Cli(args);
        if (mode == "tv-view") return TvView.Cli(args);
        if (mode == "tv-shot") return Shots.Cli(args);
        if (mode == "mark") return Mark.Cli(args);
        if (mode == "udp-owners") return Ports.Cli(args);
        if (mode == "cue") return Cue.Cli(args);
        if (mode == "steam-overlay-shown") return SteamMenu.ShownCli(args);
        if (mode == "steam-overlay-target") return SteamMenu.TargetCli(args);
        if (mode == "steam-menu-follow") return SteamMenu.FollowCli(args);
        if (mode == "big-picture-menu") return BigPictureMenu.Cli(args);
        if (mode == "pad-volume") return PadVolume.Cli(args);
        if (mode == "screenshot-button") return ScreenshotButton.Cli(args);
        if (mode == "steam-menu-open") return SteamMenu.OpenCli(args);
        if (mode == "steam-menu-open-for") return SteamMenu.OpenForCli(args);
        if (mode == "tile-tree") return TileTree.Cli(args);
        if (mode == "new-tv-app") return NewTvApp.Cli(args);
        if (mode == "close-tree") return TileTree.CloseCli(args);
        if (mode == "tile-order") return TileOrder.Cli(args);
        if (mode == "mark-fix") return MarkFix.Cli(args);
        if (mode == "mark-fix-start") return MarkFix.StartCli(args);
        if (mode == "mark-fix-session") return MarkFix.SessionCli(args);
        TvDisplay.Load(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "tv.cfg"));
        if (mode == "tile-order-notice") return TileOrder.NoticeCli(args);
        if (mode == "desk-primary") return DeskPrimary.Cli(args);
        if (mode == "tv-mode") return TvMode.Cli(args);
        if (mode == "launch") return Launcher.Run();
        if (mode == "kodi") return KodiLauncher.Run(args.Length > 1 ? args[1].ToLowerInvariant() : "tv");
        if (mode == "backwhen-app") return BackWhenApp.Run();
        if (mode == "web-app") return WebApp.Cli(args);
        var webApp = WebApp.ForMode(mode);
        if (webApp != null) return WebAppLauncher.Run(webApp);
        if (mode == "launch-desk") return Launcher.ViaSteam("desk");
        if (mode == "launch-tv") return Launcher.ViaSteam("tv");
        // Only no argument at all is the helper: a mistyped or not-yet-existing mode must not
        // start a second tray helper from wherever that exe happens to be.
        if (mode != "") { Cfg.Warn("unknown mode '" + mode + "', nothing started"); return 253; }
        bool created;
        using (var mtx = new Mutex(true, TrayHelper.MutexName, out created)) {
            if (!created) { Cfg.Log("helper already running, this one exits"); return 0; }
            OwnPriority.Ensure();
            WorkingSetFloor.Ensure();
            SessionEnd.GoFirst();
            Application.EnableVisualStyles();
            // An exception on the UI thread is logged and the helper keeps running.
            Application.SetUnhandledExceptionMode(UnhandledExceptionMode.CatchException);
            Application.ThreadException += (s, e) => Cfg.Error("UI thread exception: " + e.Exception);
            Application.Run(new Helper());
            Cfg.Log("helper exited");
        }
        return 0;
    }
}

static class Launcher {
    // Desktop shortcut path: leave a note for the Steam-launched instance, then ask Steam to run it.
    public static int ViaSteam(string target) {
        Directory.CreateDirectory(Cfg.Dir);
        File.WriteAllText(Cfg.NextFile, target);
        if (Cfg.SteamGameId == "") { Cfg.Error("launch-" + target + ": no steam-gameid.txt, the desktop shortcut cannot start the game"); return 1; }
        Cfg.Log("launch-" + target + ": asking Steam to run tile " + Cfg.SteamGameId);
        Process.Start(new ProcessStartInfo("steam://rungameid/" + Cfg.SteamGameId) { UseShellExecute = true });
        return 0;
    }

    // Steam shortcut target. Steam hooks this process and follows it into the store launcher and
    // from there into the game, which is what gives the game Steam's virtual Xbox controller.
    public static int Run() {
        if (!Game.Configured || !Game.HasLauncher) { Cfg.Error("launch: game.cfg needs process and launcher"); return 1; }
        Directory.CreateDirectory(Cfg.Dir);
        string target = "tv";
        try {
            var fi = new FileInfo(Cfg.NextFile);
            if (fi.Exists) {
                if ((DateTime.Now - fi.LastWriteTime).TotalSeconds < 60) target = File.ReadAllText(Cfg.NextFile).Trim();
                fi.Delete();
            }
        } catch { }
        File.WriteAllText(Cfg.ModeFile, target);
        Cfg.Log("launch: target=" + target);

        if (Game.Running().Length > 0) {
            Cfg.Log("launch: game already running, only moving it");
            // Steam Input follows only the process tree of the tile it launched. A game started
            // at the desk has no tile launcher waiting on it, so the controller never reaches it.
            if (!TileLauncherRunning())
                Cfg.Warn("launch: the game was started outside its Steam tile, so the controller will not reach it -> quit it and start it from the tile");
            return 0;
        }
        // The store launcher must be (re)started from here, otherwise the game is spawned by an
        // instance Steam is not watching and the controller won't work.
        CloseStoreLauncher("closing running store launcher");
        StartLauncher();

        // Wait for the game to appear (the store launcher may need to log in or update), then
        // for it to exit, so Steam shows the game as running for the whole session. A
        // cold-started store launcher can ignore its launch arguments until it is ready, so
        // keep re-sending them (the running instance handles the request).
        Process game = null;
        for (int i = 0; i < 600 && game == null; i++) {   // up to 5 minutes
            var ps = Game.Running();
            if (ps.Length > 0) { game = ps[0]; break; }
            if (i >= 16 && i % 16 == 0) { Cfg.Log("launch: re-sending launch request"); StartLauncher(); }
            Thread.Sleep(500);
        }
        if (game == null) { Cfg.Warn("launch: game never started within 5 minutes"); return 2; }
        bool held = Cfg.Hold(game);
        Cfg.Log("launch: game pid " + game.Id + " started" + (held ? "" : " (exit code will be unknown: no handle)"));
        try { game.WaitForExit(); } catch (Exception ex) { Cfg.Warn("launch: cannot wait for the game: " + ex.Message); }
        // The game is not this project's code, so its crash is worth knowing, not a TvShell defect.
        var gameExit = Cfg.ExitOf(game);
        if (held && game.HasExited && Cfg.IsCrash(game.ExitCode)) Cfg.Warn("launch: game exited (" + gameExit + ")");
        else Cfg.Log("launch: game exited (" + gameExit + ")");
        // Steam counts the tile as running while anything it started is alive, and the store
        // launcher stays open after the game: left running, the tile is stuck on "Resume".
        // Closing by name missed the store's helpers with other names (TileTree), so first
        // everything this launcher started, then by name for any the store respawned.
        TileTree.CloseDescendants(Process.GetCurrentProcess().Id, "closing what the tile started");
        if (!CloseStoreLauncher("closing store launcher so the tile ends"))
            Cfg.Error("launch: store launcher still running after 10 s, the tile will show Resume");
        return 0;
    }

    // Kills every process named launcher_process in game.cfg and waits up to 10 s for them to
    // go, killing any that starts meanwhile (the store launcher respawns its parts, and one
    // born after the first listing used to outlive it). True when none is left (or none is
    // configured).
    static bool CloseStoreLauncher(string why) {
        if (Game.LauncherProcess.Length == 0) return true;
        var running = Process.GetProcessesByName(Game.LauncherProcess);
        if (running.Length == 0) return true;
        Cfg.Log("launch: " + why + " (" + running.Length + " procs)");
        var killed = new HashSet<int>();
        for (int i = 0; i < 50; i++) {
            foreach (var p in running) {
                if (!killed.Add(p.Id)) continue;   // killed already, still on its way out
                if (i > 0) Cfg.Log("launch: store launcher pid " + p.Id + " started meanwhile, closing it too");
                try { p.Kill(); } catch (Exception ex) { Cfg.Warn("launch: cannot kill store launcher pid " + p.Id + ": " + ex.Message); }
            }
            Thread.Sleep(200);
            running = Process.GetProcessesByName(Game.LauncherProcess);
            if (running.Length == 0) return true;
        }
        Cfg.Warn("launch: store launcher left running: " + string.Join(", ", running.Select(p => "pid " + p.Id + (killed.Contains(p.Id) ? " (killed, not gone)" : " (just started)"))));
        return false;
    }

    // Another `TvShell.exe launch` still running: the one a tile started, waiting on the game.
    public static bool TileLauncherRunning() {
        int me = Process.GetCurrentProcess().Id;
        try {
            using (var q = new System.Management.ManagementObjectSearcher("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='TvShell.exe'"))
                foreach (System.Management.ManagementObject o in q.Get())
                    if (Convert.ToInt32(o["ProcessId"]) != me && IsGameLaunch(o["CommandLine"] as string)) return true;
        } catch (Exception ex) { Cfg.Warn("launch: cannot list TvShell processes: " + ex.Message); return true; }
        return false;
    }
    static bool IsGameLaunch(string cmd) {
        if (cmd == null) return false;
        var parts = cmd.Replace("\"", " ").Split(new[] { ' ' }, StringSplitOptions.RemoveEmptyEntries);
        for (int i = 0; i + 1 < parts.Length; i++)
            if (parts[i].EndsWith("TvShell.exe", StringComparison.OrdinalIgnoreCase)) return parts[i + 1].Equals("launch", StringComparison.OrdinalIgnoreCase);
        return false;
    }

    // `TvShell.exe tile-launcher`: TileLauncherRunning on this PC, exits 1 when one is running, else
    // 0. `TvShell.exe tile-launcher <command line>`: IsGameLaunch of that command line, same exits.
    public static int TileLauncherCli(string[] args) {
        return (args.Length > 1 ? IsGameLaunch(args[1]) : TileLauncherRunning()) ? 1 : 0;
    }

    // `TvShell.exe close-store-launcher`: runs CloseStoreLauncher, exits 0 when none is left.
    // Lets the tests exercise it against a stand-in launcher.
    public static int CloseStoreLauncherCli() { return CloseStoreLauncher("asked to close store launcher") ? 0 : 1; }

    static void StartLauncher() {
        try {
            Process.Start(new ProcessStartInfo(Game.Launcher, Game.LaunchArgs) {
                UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(Game.Launcher) });
        } catch (Exception ex) { Cfg.Error("launch: cannot start store launcher " + Game.Launcher + ": " + ex.Message); }
    }
}

// Steam counts a tile as running while anything it started is alive. Closing the store launcher
// by its process name left its update helper, a process with another name it had started, alive
// for hours (2026-11-28 14:26-17:35): Steam listed the game as running beside Kodi, its tile would
// not start again, and Home's menu went unseen. So the game's tile closes its whole process tree.
static class TileTree {
    // Pure. Every process descended from `root`, from parallel arrays of each process's id, parent
    // id and start time. A child must start no earlier than its parent: Windows reuses a dead
    // parent's id, and a process that names a reused id as its parent is not the new one's child.
    public static int[] Descendants(int root, int[] pid, int[] ppid, long[] start) {
        var startOf = new Dictionary<int, long>();
        for (int i = 0; i < pid.Length; i++) startOf[pid[i]] = start[i];
        var found = new List<int>();
        if (!startOf.ContainsKey(root)) return found.ToArray();
        var seen = new HashSet<int> { root };
        var queue = new Queue<int>();
        queue.Enqueue(root);
        while (queue.Count > 0) {
            int p = queue.Dequeue();
            for (int i = 0; i < pid.Length; i++) {
                if (ppid[i] != p || start[i] < startOf[p] || !seen.Add(pid[i])) continue;
                found.Add(pid[i]);
                queue.Enqueue(pid[i]);
            }
        }
        return found.ToArray();
    }

    // Kills every process descended from `root`, not `root` itself, and waits up to 5 s for them
    // to go. Returns how many are left.
    public static int CloseDescendants(int root, string why) {
        var pid = new List<int>(); var ppid = new List<int>(); var start = new List<long>();
        try {
            using (var q = new System.Management.ManagementObjectSearcher("SELECT ProcessId, ParentProcessId, CreationDate FROM Win32_Process"))
                foreach (System.Management.ManagementObject o in q.Get()) {
                    var created = o["CreationDate"] as string;
                    pid.Add(Convert.ToInt32(o["ProcessId"]));
                    ppid.Add(Convert.ToInt32(o["ParentProcessId"]));
                    start.Add(created == null ? 0 : System.Management.ManagementDateTimeConverter.ToDateTime(created).Ticks);
                }
        } catch (Exception ex) { Cfg.Warn("launch: cannot list processes to close the tile's: " + ex.Message); return 0; }
        var ids = Descendants(root, pid.ToArray(), ppid.ToArray(), start.ToArray());
        if (ids.Length == 0) return 0;
        var procs = new List<Process>();
        foreach (var id in ids) { try { procs.Add(Process.GetProcessById(id)); } catch (ArgumentException) { } }
        Cfg.Log("launch: " + why + " (" + string.Join(", ", procs.Select(Describe)) + ")");
        // Deepest first, so a parent is not left to start a replacement for a child just closed.
        for (int i = procs.Count - 1; i >= 0; i--) {
            try { procs[i].Kill(); }
            catch (Exception ex) {
                bool gone;
                try { gone = procs[i].HasExited; } catch (Exception) { gone = false; }
                if (!gone) Cfg.Warn("launch: cannot kill " + Describe(procs[i]) + ": " + ex.Message);
            }
        }
        var left = procs.Where(p => { try { return !p.WaitForExit(5000); } catch (Exception) { return false; } }).ToList();
        if (left.Count > 0)
            Cfg.Warn("launch: still running after closing what the tile started: " + string.Join(", ", left.Select(Describe)));
        return left.Count;
    }

    static string Describe(Process p) {
        string name;
        try { name = p.ProcessName; } catch (Exception) { name = "?"; }
        return name + "[" + p.Id + "]";
    }

    // `TvShell.exe tile-tree <root> <pid>:<parent>:<start>...`: prints Descendants, comma-separated
    // and sorted, and exits 0; 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length < 2) return 254;
        int root;
        if (!int.TryParse(args[1], out root)) return 254;
        var pid = new List<int>(); var ppid = new List<int>(); var start = new List<long>();
        foreach (var a in args.Skip(2)) {
            var f = a.Split(':');
            int p, pp; long s;
            if (f.Length != 3 || !int.TryParse(f[0], out p) || !int.TryParse(f[1], out pp) || !long.TryParse(f[2], out s)) return 254;
            pid.Add(p); ppid.Add(pp); start.Add(s);
        }
        var found = Descendants(root, pid.ToArray(), ppid.ToArray(), start.ToArray());
        Array.Sort(found);
        Console.WriteLine(string.Join(",", found));
        return 0;
    }

    // `TvShell.exe close-tree <pid>`: CloseDescendants of that process; exits with how many are left,
    // 254 on bad arguments.
    public static int CloseCli(string[] args) {
        int root;
        if (args.Length != 2 || !int.TryParse(args[1], out root)) return 254;
        return CloseDescendants(root, "asked to close the tree of " + root);
    }
}

// Steam's on-screen keyboard in the game works only while the game's tile is the most recently
// started tile still running. On 2026-11-28, with Live TV's tile started after the game, every
// press of the keyboard button after the first opened the keyboard and closed it again at once;
// closing Kodi fixed it, starting it again broke it, and restarting the game with Kodi still open
// fixed it again. Steam decides that, not the helper, so a TV app's tile that starts while the
// game's tile runs says so on the TV, with what to do. A Kodi restarted after a crash is the same
// tile and changes nothing, and a tile that only switches an open Kodi's section ends at once.
static class TileOrder {
    public const string Text = "Started after the game: the game's Steam keyboard will close itself. Restart the game to fix it.";
    const int BannerMs = 10000;

    // Pure: whether a TV app's tile starting now (`tileStays`: it keeps running) leaves the game's
    // tile behind it, by the game or its store launcher running.
    public static bool Breaks(bool gameRunning, bool storeLauncherRunning, bool tileStays) {
        return tileStays && (gameRunning || storeLauncherRunning);
    }

    // At a TV app tile's start: when Breaks, logs a WARN and shows Text on the TV (when there is
    // one) for ten seconds, without taking focus. Returns whether it warned.
    public static bool Notice(string tag, bool tileStays) {
        bool game = Game.Running().Length > 0;
        bool store = Game.LauncherProcess.Length > 0 && Process.GetProcessesByName(Game.LauncherProcess).Length > 0;
        if (!Breaks(game, store, tileStays)) return false;
        Cfg.Warn(tag + "started while the game's tile runs: Steam's keyboard in the game closes itself until the game is started again");
        var tv = TvDisplay.Find();
        if (tv == null) return true;
        var b = tv.Bounds;
        try {
            var self = System.Reflection.Assembly.GetExecutingAssembly().Location;
            Process.Start(new ProcessStartInfo(self, string.Format("cue {0} {1} {2} {3} {4} - \"{5}\"",
                b.X, b.Y, b.Width, b.Height, BannerMs, Text)) { UseShellExecute = false });
        } catch (Exception ex) { Cfg.Warn(tag + "cannot show the tile-order banner: " + ex.Message); }
        return true;
    }

    // `TvShell.exe tile-order <game running 0|1> <store launcher running 0|1> <tile stays 0|1>`:
    // Breaks; exits 1 when it does, 0 when not, 254 on bad arguments.
    public static int Cli(string[] args) {
        if (args.Length != 4 || args.Skip(1).Any(a => a != "0" && a != "1")) return 254;
        return Breaks(args[1] == "1", args[2] == "1", args[3] == "1") ? 1 : 0;
    }

    // `TvShell.exe tile-order-notice <tile stays 0|1>`: Notice against the processes running now and
    // the game.cfg beside the exe; exits 1 when it warned, 0 when not, 254 on bad arguments.
    public static int NoticeCli(string[] args) {
        if (args.Length != 2 || (args[1] != "0" && args[1] != "1")) return 254;
        return Notice("tile-order-notice: ", args[1] == "1") ? 1 : 0;
    }
}

// Pluto TV's live streams change period at every ad break, and now and then a change leaves Kodi's
// audio clock minutes away from the video's. Kodi then logs "large audio sync error" twenty times a
// second and shows one frozen frame for as long as nobody touches it: 55 minutes on 2026-12-08
// (15:43-16:36, inputstream.adaptive), and every Pluto channel that morning on Kodi's own demuxer.
// Stopping the channel and opening it again cleared it both times it was tried. So while Live TV
// plays, its launcher reads Kodi's log every second and does that itself.
static class KodiSync {
    // Stuck: sync errors from at least StuckSeconds ago up to the last few seconds, MinErrors of
    // them. An ordinary period change logs a handful, not hundreds.
    public const int StuckSeconds = 20, MinErrors = 100, CooldownSeconds = 60, MaxReopens = 3;
    static readonly TimeSpan Window = TimeSpan.FromMinutes(15);
    static readonly System.Text.RegularExpressions.Regex SyncLine = new System.Text.RegularExpressions.Regex(
        @"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}) .*ActiveAE - large audio sync error: ");
    static readonly List<DateTime> reopens = new List<DateTime>();
    static bool gaveUpLogged;

    // Pure: Kodi's log lines show its audio stuck out of sync at `now`.
    public static bool Stuck(IEnumerable<string> lines, DateTime now) {
        int n = 0; DateTime first = DateTime.MaxValue, last = DateTime.MinValue;
        foreach (var line in lines) {
            var m = SyncLine.Match(line);
            DateTime t;
            if (!m.Success || !DateTime.TryParseExact(m.Groups[1].Value, "yyyy-MM-dd HH:mm:ss.fff",
                    System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out t)) continue;
            if (t < now.AddSeconds(-StuckSeconds - 5) || t > now.AddSeconds(5)) continue;
            n++;
            if (t < first) first = t;
            if (t > last) last = t;
        }
        return n >= MinErrors && first <= now.AddSeconds(-StuckSeconds) && last >= now.AddSeconds(-3);
    }

    // Pure: reopen the channel now? Not again within CooldownSeconds (the old errors are still in
    // the log), and not more than MaxReopens in Window: a channel that keeps sticking is left to a person.
    public static bool ShouldReopen(bool stuck, double secondsSinceLast, int reopensInWindow) {
        return stuck && secondsSinceLast >= CooldownSeconds && reopensInWindow < MaxReopens;
    }

    // The last `bytes` of a log Kodi is still writing, as lines; none when it cannot be read.
    static string[] Tail(string path, int bytes) {
        try {
            using (var s = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete)) {
                s.Seek(Math.Max(0, s.Length - bytes), SeekOrigin.Begin);
                return new StreamReader(s).ReadToEnd().Split('\n');
            }
        } catch { return new string[0]; }
    }

    // How long Reopen waits for the stuck player to close, and for each open to start playing.
    const int CloseWaitMs = 10000, PlayWaitMs = 8000, MaxOpens = 3;

    // Polls `done` every half second for up to `ms`; true once it holds.
    internal static bool WaitFor(Func<bool> done, int ms) {
        for (var until = DateTime.Now.AddMilliseconds(ms); ; Thread.Sleep(500)) {
            if (done()) return true;
            if (DateTime.Now > until) return false;
        }
    }

    // Stops the playing channel and opens it again; true when it plays again. A video that is not a
    // channel (CBC Gem, a recording) is left alone. Kodi answers OK to a Player.Open that arrives while
    // the stuck player is still closing and then drops it: on 2026-12-09 the close took 1.8 s, the open
    // came at 1.5 s, and Live TV sat on Kodi's home screen until the owner found it eight minutes later.
    // So the open waits until Kodi has no player, and is sent again until Kodi reports one playing.
    static bool Reopen() {
        var m = System.Text.RegularExpressions.Regex.Match(
            KodiLauncher.Rpc("Player.GetItem", "{\"playerid\":1,\"properties\":[]}"),
            "\"id\":(\\d+)[^{}]*\"type\":\"channel\"");
        if (!m.Success) return false;
        string ch = m.Groups[1].Value;
        if (!KodiLauncher.Rpc("Player.Stop", "{\"playerid\":1}").Contains("\"OK\"")) return false;
        if (!WaitFor(() => !KodiLauncher.IsPlaying(), CloseWaitMs))
            Cfg.Warn("kodi launcher: Kodi's player was still closing " + CloseWaitMs / 1000 + " s after Player.Stop -> opening channel " + ch + " anyway");
        for (int i = 1; i <= MaxOpens; i++) {
            KodiLauncher.Rpc("Player.Open", "{\"item\":{\"channelid\":" + ch + "}}");
            if (WaitFor(KodiLauncher.IsPlaying, PlayWaitMs)) {
                Cfg.Log("kodi launcher: channel " + ch + " playing again" + (i > 1 ? " (open " + i + ")" : ""));
                return true;
            }
        }
        Cfg.Warn("kodi launcher: channel " + ch + " did not play again after " + MaxOpens + " opens");
        return false;
    }

    // One look at Kodi's log; reopens the channel when it is stuck. True when it reopened it.
    public static bool Tick(string log) {
        if (!Stuck(Tail(log, 64 * 1024), DateTime.Now)) return false;
        reopens.RemoveAll(t => DateTime.Now - t > Window);
        double since = reopens.Count == 0 ? double.MaxValue : (DateTime.Now - reopens[reopens.Count - 1]).TotalSeconds;
        if (!ShouldReopen(true, since, reopens.Count)) {
            if (reopens.Count >= MaxReopens && !gaveUpLogged) {
                gaveUpLogged = true;
                Cfg.Error("kodi launcher: Kodi's audio is stuck out of sync again after " + MaxReopens + " reopens in "
                    + (int)Window.TotalMinutes + " min -> left as it is");
            }
            return false;
        }
        reopens.Add(DateTime.Now);
        gaveUpLogged = false;
        Cfg.Warn("kodi launcher: Kodi's audio has been out of sync for " + StuckSeconds + " s -> reopening the channel");
        bool done = Reopen();
        if (!done) Cfg.Warn("kodi launcher: could not reopen the channel");
        return done;
    }

    // `TvShell.exe kodi-sync-stuck <log> <now yyyy-MM-ddTHH:mm:ss.fff>`: Stuck for that log at that
    // time; exits 1 stuck, 0 not, 254 on bad arguments.
    public static int StuckCli(string[] args) {
        DateTime now;
        if (args.Length != 3 || !DateTime.TryParseExact(args[2], "yyyy-MM-ddTHH:mm:ss.fff",
                System.Globalization.CultureInfo.InvariantCulture, System.Globalization.DateTimeStyles.None, out now)) return 254;
        return Stuck(Tail(args[1], 64 * 1024), now) ? 1 : 0;
    }

    // `TvShell.exe kodi-sync-plan <stuck 0|1> <seconds since the last reopen> <reopens in the window>`:
    // ShouldReopen; exits 1 to reopen, 0 not, 254 on bad arguments.
    public static int PlanCli(string[] args) {
        double since; int n;
        if (args.Length != 4 || (args[1] != "0" && args[1] != "1")
            || !double.TryParse(args[2], System.Globalization.NumberStyles.Float, System.Globalization.CultureInfo.InvariantCulture, out since)
            || !int.TryParse(args[3], out n) || n < 0) return 254;
        return ShouldReopen(args[1] == "1", since, n) ? 1 : 0;
    }

    // `TvShell.exe kodi-sync-tick <port> <log> [<ticks>]`: Tick against a Kodi on that local port, once
    // a second for `ticks` (default 1); exits with how many times it reopened, 254 on bad arguments.
    public static int TickCli(string[] args) {
        int port, ticks = 1;
        if ((args.Length != 3 && args.Length != 4) || !int.TryParse(args[1], out port) || port < 1 || port > 65535
            || (args.Length == 4 && (!int.TryParse(args[3], out ticks) || ticks < 1))) return 254;
        KodiLauncher.rpcPort = port;
        int done = 0;
        for (int i = 0; i < ticks; i++) {
            if (i > 0) Thread.Sleep(1000);
            if (Tick(args[2])) done++;
        }
        return done;
    }
}

// Steam tiles "Live TV", "Radio", "CBC Radio", "CBC Gem": start Kodi (as our child, so Steam's controller
// support follows it) and open the right section. If Kodi is already running, just switch section.
static class KodiLauncher {
    static readonly Dictionary<string, string> Sections = new Dictionary<string, string> {
        { "radio",    "ActivateWindow(Music,plugin://plugin.audio.radiobrowser/,return)" },
        { "cbcradio", "ActivateWindow(Music,plugin://plugin.audio.cbcradio/,return)" },
        { "gem",      "ActivateWindow(Videos,plugin://plugin.video.cbc/,return)" },
        { "prime",    "ActivateWindow(Videos,plugin://plugin.video.amazon-test/,return)" },
    };
    public static int Run(string target) {
        Func<Process> StartKodi = () => {
            try {
                return Process.Start(new ProcessStartInfo(Cfg.KodiExe) { UseShellExecute = false, WorkingDirectory = Path.GetDirectoryName(Cfg.KodiExe) });
            } catch (Exception ex) { Cfg.Error("kodi launcher: cannot start " + Cfg.KodiExe + ": " + ex.Message); return null; }
        };
        Action<string> Open = t => {
            if (t == "tv") ResumeChannel(ResumeWaitMs, ResumeOpens);
            else if (Sections.ContainsKey(t)) {
                Builtin("PlayerControl(Stop)"); Thread.Sleep(500);
                Builtin(Sections[t]);
            } else Cfg.Warn("kodi launcher: unknown section '" + t + "'");
        };
        Process kodi = Process.GetProcessesByName("kodi").FirstOrDefault();
        bool started = false;
        if (kodi == null) {
            if ((kodi = StartKodi()) == null) return 1;
            started = true;
        }
        Cfg.Log("kodi launcher: " + target + (started ? " (starting Kodi, pid " + kodi.Id + ")" : " (Kodi already running, pid " + kodi.Id + ")"));
        TileOrder.Notice("kodi launcher: ", started);
        if (!WaitForKodi(60)) { Cfg.Error("kodi launcher: Kodi never answered on its JSON-RPC port 9090 within 60 s"); return 1; }
        Open(target);
        // The helper is the one witness of how Kodi ends (crash log, ERROR); this is the tile's record.
        // Only the launcher that started Kodi is its parent, so only it waits and restarts it.
        if (!started) return 0;
        var restarts = new List<DateTime>();
        while (true) {
            Action watch = null;
            if (target == "tv") watch = () => KodiSync.Tick(Cfg.KodiLog);
            if (WaitOut(kodi, Cfg.KodiLog, HungAfterExitSeconds, watch)) { Cfg.Log("kodi launcher: Kodi ended by the launcher, the tile ends"); return 0; }
            string how = Cfg.ExitOf(kodi);
            int code; try { code = kodi.ExitCode; } catch { code = 0; }
            restarts.RemoveAll(t => DateTime.Now - t > RestartWindow);
            var kind = AppExit.Judge(code, Cfg.KodiLog, Cfg.KodiExitedLine, Cfg.KodiCoveredLine);
            if (!ShouldRestart(kind, restarts.Count)) {
                if (kind == AppExit.Kind.Crashed || kind == AppExit.Kind.CrashedCovered)
                    Cfg.Warn("kodi launcher: Kodi crashed (" + how + ") again after " + restarts.Count + " restarts in "
                        + (int)RestartWindow.TotalMinutes + " min -> left down, the tile ends");
                else Cfg.Log("kodi launcher: Kodi exited (" + how + "), the tile ends");
                return 0;
            }
            // Let the helper copy Kodi's log aside first: Kodi's next start overwrites it.
            Cfg.Log("kodi launcher: Kodi crashed (" + how + ") -> restarting it in " + RestartDelaySeconds + " s");
            Thread.Sleep(RestartDelaySeconds * 1000);
            restarts.Add(DateTime.Now);
            kodi.Dispose();
            if ((kodi = StartKodi()) == null) return 1;
            Cfg.Log("kodi launcher: " + target + " (restarted Kodi, pid " + kodi.Id + ")");
            if (!WaitForKodi(60)) { Cfg.Error("kodi launcher: restarted Kodi never answered on its JSON-RPC port 9090 within 60 s"); }
            else Open(target);
        }
    }

    // A crash mid-programme (not Kodi's own crash after it finished shutting down, which means it
    // was closed) restarts Kodi, and the tile resumes what it opened. A Kodi crashing over and over
    // is left down after MaxRestarts in RestartWindow, so a stream that crashes it is not retried forever.
    const int MaxRestarts = 3, RestartDelaySeconds = 5;
    static readonly TimeSpan RestartWindow = TimeSpan.FromMinutes(15);
    public static bool ShouldRestart(AppExit.Kind kind, int restartsInWindow) {
        return (kind == AppExit.Kind.Crashed || kind == AppExit.Kind.CrashedCovered) && restartsInWindow < MaxRestarts;
    }

    // `TvShell.exe kodi-restart <exit code> <log> <restarts in the window>`: ShouldRestart for that
    // exit, judged against that log; exits 1 to restart, 0 not to, 254 on bad arguments.
    public static int RestartCli(string[] args) {
        int code, n;
        if (args.Length != 4 || !int.TryParse(args[1], out code) || !int.TryParse(args[3], out n) || n < 0) return 254;
        return ShouldRestart(AppExit.Judge(code, args[2], Cfg.KodiExitedLine, Cfg.KodiCoveredLine), n) ? 1 : 0;
    }


    // Kodi 21.3 can hang in its last teardown after logging that it has finished (once for 13 hours,
    // crashing at the end), and Steam counts the tile as running for as long as it lingers. So once
    // Kodi's log has ended with its exited line for `grace` seconds and the process is still there,
    // the launcher ends it: everything was saved before that line. True when the launcher ended it.
    const int HungAfterExitSeconds = 30;
    // `tick`, when given, runs once a second while Kodi does (KodiSync.Tick for Live TV).
    public static bool WaitOut(Process kodi, string log, int grace, Action tick = null) {
        DateTime? exitedSince = null;
        try {
            while (!kodi.WaitForExit(1000)) {
                if (tick != null) {
                    try { tick(); } catch (Exception ex) { Cfg.Warn("kodi launcher: watch failed: " + ex.Message); }
                }
                if (!Cfg.LogEndsWith(log, Cfg.KodiExitedLine)) { exitedSince = null; continue; }
                if (exitedSince == null) exitedSince = DateTime.Now;
                if ((DateTime.Now - exitedSince.Value).TotalSeconds < grace) continue;
                Cfg.Warn("kodi launcher: Kodi finished shutting down " + grace + " s ago but process " + kodi.Id + " is still running -> ending it");
                try { kodi.Kill(); } catch (Exception ex) { Cfg.Error("kodi launcher: cannot end hung Kodi pid " + kodi.Id + ": " + ex.Message); }
                if (!kodi.WaitForExit(10000)) Cfg.Error("kodi launcher: hung Kodi pid " + kodi.Id + " did not end within 10 s");
                return true;
            }
        } catch (Exception ex) { Cfg.Warn("kodi launcher: cannot wait for Kodi: " + ex.Message); }
        return false;
    }

    // `TvShell.exe wait-out-kodi <pid> <log> <grace seconds>`: runs WaitOut on that process, exits 2
    // when it ended it and 0 when the process went by itself. Lets the tests drive it with a
    // stand-in process and log.
    public static int WaitOutCli(string[] args) {
        if (args.Length < 4) { Cfg.Error("wait-out-kodi: usage wait-out-kodi <pid> <log> <grace seconds>"); return 1; }
        Process p;
        try { p = Process.GetProcessById(int.Parse(args[1])); } catch (Exception ex) { Cfg.Warn("wait-out-kodi: no process " + args[1] + ": " + ex.Message); return 0; }
        return WaitOut(p, args[2], int.Parse(args[3])) ? 2 : 0;
    }
    static bool WaitForKodi(int seconds) {
        for (int i = 0; i < seconds * 2; i++) {
            try { using (var c = new System.Net.Sockets.TcpClient("127.0.0.1", 9090)) { Thread.Sleep(3000); return true; } }
            catch { Thread.Sleep(500); }
        }
        return false;
    }
    internal static bool IsPlaying() { return Rpc("Player.GetActivePlayers", "{}").Contains("playerid"); }

    // Stops Kodi's video player, if one is playing; true when it did. Audio (radio) is left alone.
    internal static bool StopVideo() {
        int player = VideoPlayer();
        return player >= 0 && Rpc("Player.Stop", "{\"playerid\":" + player + "}").Contains("\"OK\"");
    }

    // The id of the player with a video in it, -1 for none.
    internal static int VideoPlayer() {
        var m = System.Text.RegularExpressions.Regex.Match(Rpc("Player.GetActivePlayers", "{}"),
            "\\{[^{}]*\"playerid\":(\\d+)[^{}]*\"type\":\"video\"[^{}]*\\}");
        return m.Success ? int.Parse(m.Groups[1].Value) : -1;
    }

    // `TvShell.exe stop-kodi-video <port>`: StopVideo against a Kodi on that local port, exits 1 when
    // it stopped a video, 0 when not, 254 on bad arguments. Lets the tests use a stand-in Kodi.
    public static int StopVideoCli(string[] args) {
        int port;
        if (args.Length != 2 || !int.TryParse(args[1], out port) || port < 1 || port > 65535) return 254;
        rpcPort = port;
        return StopVideo() ? 1 : 0;
    }

    // Resumes the last-watched channel once Kodi has started; true once Kodi plays. PVR channels load
    // a few seconds after start, so the lookup is retried. An open Kodi accepted is not sent again
    // until `waitMs` has passed: Kodi resolves the channel's stream through its add-on after answering
    // OK, and a second open cancels the first one's. After the crash restart of 2026-12-10 12:41 that
    // resolve took longer than the 6 s the launcher then waited between opens, so each open cancelled
    // the last, all 15 were spent by 12:42:34, and Live TV sat on Kodi's home screen; Kodi played
    // the channel at 12:43:04, from opens still queued. An open Kodi did not accept is logged with
    // its answer and retried after `RetryMs`, as the channels may not be ready yet.
    const int ResumeWaitMs = 45000, ResumeOpens = 3, ResumeLookups = 15, RetryMs = 6000;
    internal static bool ResumeChannel(int waitMs, int maxOpens) {
        int opens = 0;
        for (int look = 0; look < ResumeLookups && opens < maxOpens; look++) {
            if (IsPlaying()) return true;
            int ch = LastChannel();
            if (ch <= 0) { Thread.Sleep(2000); continue; }
            string answer = Rpc("Player.Open", "{\"item\":{\"channelid\":" + ch + "}}");
            bool accepted = answer.Contains("\"OK\"");
            if (accepted) opens++;
            Cfg.Log("kodi launcher: playing channel " + ch + (accepted ? "" : " (Kodi answered: "
                + (answer.Length > 200 ? answer.Substring(0, 200) : answer) + ")"));
            if (KodiSync.WaitFor(IsPlaying, accepted ? waitMs : RetryMs)) return true;
        }
        Cfg.Warn("kodi launcher: no channel started playing after " + opens + " accepted opens, "
            + waitMs / 1000 + " s apart");
        return false;
    }

    // `TvShell.exe kodi-resume <port> [<wait ms> <opens>]`: ResumeChannel against a Kodi on that
    // local port; exits 1 when a channel plays, 0 when none did, 254 on bad arguments.
    public static int ResumeCli(string[] args) {
        int port, waitMs = ResumeWaitMs, opens = ResumeOpens;
        if ((args.Length != 2 && args.Length != 4) || !int.TryParse(args[1], out port) || port < 1 || port > 65535
            || (args.Length == 4 && (!int.TryParse(args[2], out waitMs) || waitMs < 0 || !int.TryParse(args[3], out opens) || opens < 1)))
            return 254;
        rpcPort = port;
        return ResumeChannel(waitMs, opens) ? 1 : 0;
    }

    // Most recently watched TV channel (or the first channel if none watched yet); 0 if channels aren't loaded.
    static int LastChannel() {
        var r = Rpc("PVR.GetChannels", "{\"channelgroupid\":\"alltv\",\"properties\":[\"lastplayed\"]}");
        int best = 0, first = 0; string bestTime = "";
        foreach (System.Text.RegularExpressions.Match m in System.Text.RegularExpressions.Regex.Matches(r,
                 "\"channelid\":(\\d+),\"label\":\"(?:[^\"\\\\]|\\\\.)*\",\"lastplayed\":\"([^\"]*)\"")) {
            int id = int.Parse(m.Groups[1].Value); if (first == 0) first = id;
            if (string.CompareOrdinal(m.Groups[2].Value, bestTime) > 0) { bestTime = m.Groups[2].Value; best = id; }
        }
        return best > 0 ? best : first;
    }

    // One JSON-RPC call to the local Kodi; returns the raw response ("" on failure).
    internal static int rpcPort = 9090;
    internal static string Rpc(string method, string prms) {
        try {
            using (var c = new System.Net.Sockets.TcpClient("127.0.0.1", rpcPort)) {
                var s = c.GetStream(); s.ReadTimeout = 5000;
                if (!method.StartsWith("Player.Get", StringComparison.Ordinal)) Cfg.Log("kodi rpc: " + method);
                var req = Encoding.UTF8.GetBytes("{\"jsonrpc\":\"2.0\",\"id\":7,\"method\":\"" + method + "\",\"params\":" + prms + "}");
                s.Write(req, 0, req.Length);
                var buf = new byte[1 << 20]; var sb = new StringBuilder(); int depth = 0; bool started = false;
                var until = DateTime.Now.AddSeconds(8);
                while (DateTime.Now < until) {
                    int n = s.Read(buf, 0, buf.Length); if (n <= 0) break;
                    var chunk = Encoding.UTF8.GetString(buf, 0, n); sb.Append(chunk);
                    foreach (var ch in chunk) { if (ch == '{') { depth++; started = true; } else if (ch == '}') depth--; }
                    if (started && depth == 0) {
                        if (sb.ToString().Contains("\"id\":7")) return sb.ToString();
                        sb.Clear(); started = false;   // a notification, keep reading
                    }
                }
                return sb.ToString();
            }
        } catch (Exception ex) { Cfg.Warn("kodi rpc " + method + " failed: " + ex.Message); return ""; }
    }
    // Kodi built-in command via its local EventServer (UDP 9777).
    static void Builtin(string cmd) {
        using (var u = new System.Net.Sockets.UdpClient()) {
            Func<int, byte[], byte[]> packet = (type, payload) => {
                var h = new byte[32];
                Encoding.ASCII.GetBytes("XBMC").CopyTo(h, 0); h[4] = 2; h[7] = (byte)type; h[11] = 1; h[15] = 1;
                h[16] = (byte)(payload.Length >> 8); h[17] = (byte)payload.Length; h[20] = 0x10; h[21] = 0x92;
                return h.Concat(payload).ToArray();
            };
            var helo = Encoding.UTF8.GetBytes("TvShell\0").Concat(new byte[11]).ToArray();
            var p = packet(1, helo); u.Send(p, p.Length, "127.0.0.1", 9777); Thread.Sleep(200);
            p = packet(10, new byte[] { 1 }.Concat(Encoding.UTF8.GetBytes(cmd + "\0")).ToArray()); u.Send(p, p.Length, "127.0.0.1", 9777);
        }
        Cfg.Log("kodi launcher: " + cmd);
    }
}

// A web app that runs in its own Chrome (separate profile, kiosk mode) on the TV.
class WebApp {
    public string Mode, Name, ProfileDir, Url, UserAgent, Switches;   // Switches: Chrome's, for this app alone
    // Set for an app that reads only the keyboard: the helper turns the controller into keys
    // (PadKeys), and this is the one that goes back in it. 0: Steam Input drives the app.
    public byte BackKey;
    public string PidFile { get { return Path.Combine(Cfg.Dir, Mode + ".pid"); } }
    public string Profile { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, ProfileDir); } }

    public static readonly WebApp[] All = {
        // Steam tile "YouTube". YouTube only serves its TV ("leanback") interface to TV devices,
        // so identify as one.
        new WebApp { Mode = "youtube", Name = "YouTube", ProfileDir = "yt-profile", Url = "https://www.youtube.com/tv",
            UserAgent = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 Cobalt/25.lts.30.1034943-gold (unlike Gecko), Unknown_TV_Unknown_0/Unknown (Unknown, Unknown)" },
        // Steam tile "Tubi": the interface Tubi serves Vizio TVs, one page per make of TV. Tried
        // 2026-12-25: the Android TV one hands a film to a player inside Android, so in Chrome every
        // film was a blank screen; the LG one plays, but no key a keyboard has goes back in it. This
        // one plays, and reads only the keyboard: the arrows, Enter, and Backspace to go back.
        new WebApp { Mode = "tubi", Name = "Tubi", ProfileDir = "tubi-profile", Url = "https://ott-vizio.tubitv.com/", BackKey = 0x08,
            // It asks for the TV's own services on this device, and Chrome's question about that took
            // every key, with nothing on the couch to answer it. Refused, the page works.
            Switches = "--deny-permission-prompts" },
    };
    public static WebApp ForMode(string mode) { return All.FirstOrDefault(a => a.Mode == mode); }

    // `TvShell.exe web-app <mode>`: prints that web app's name, profile folder, address, its back
    // key when the controller becomes keys for it, and its own Chrome switches, and exits 0; 2 for a mode that is no web app.
    public static int Cli(string[] args) {
        if (args.Length != 2) return 254;
        var app = ForMode(args[1]);
        if (app == null) return 2;
        Console.WriteLine(string.Join("|", app.Name, app.ProfileDir, app.Url, app.BackKey == 0 ? "no keys" : "back " + app.BackKey.ToString("X2"), app.Switches ?? ""));
        return 0;
    }

    // The app's browser window, from the PID its launcher records. The PID counts only while its
    // process really is this app's browser (see TvSeat.IsYouTubeBrowser): a killed launcher leaves
    // the file behind, and Windows reuses PIDs.
    uint badPid = 0;
    uint Pid() {
        try {
            if (!File.Exists(PidFile)) return 0;
            uint pid = uint.Parse(File.ReadAllText(PidFile).Trim());
            if (WebAppLauncher.IsBrowser((int)pid, Profile)) return pid;
            if (pid != badPid) { badPid = pid; Cfg.Log(Mode + ".pid names process " + pid + ", which is not the " + Name + " browser -> ignored"); }
            return 0;
        } catch { return 0; }
    }
    public IntPtr Window() {
        uint pid = Pid();
        if (pid == 0) return IntPtr.Zero;
        var w = N.WindowsOf(p => p == pid, t => t.Length > 0);
        return w.Count > 0 ? w[0] : IntPtr.Zero;
    }
}

// Steam tile "BackWhenTV App": BackWhenTV's own Windows app, the portable exe the user put in
// backwhentv-app\ beside this one. It opens full-screen on the primary display; the helper moves it.
// The portable exe stays running as the parent of the app, so Steam's controller support follows it.
static class BackWhenApp {
    public const string ProcessName = "BackWhenTV";
    static string Folder { get { return Path.Combine(AppDomain.CurrentDomain.BaseDirectory, "backwhentv-app"); } }

    // The newest BackWhenTV-Portable-<version>.exe there, or null.
    public static string Exe() {
        if (!Directory.Exists(Folder)) return null;
        return Directory.GetFiles(Folder, "BackWhenTV-Portable-*.exe").OrderByDescending(f => File.GetLastWriteTimeUtc(f)).FirstOrDefault();
    }

    public static int Run() {
        var exe = Exe();
        if (exe == null) { Cfg.Log("backwhen-app launcher: no BackWhenTV-Portable-*.exe in " + Folder); return 1; }
        if (Process.GetProcessesByName(ProcessName).Length > 0) { Cfg.Log("backwhen-app launcher: already running"); return 0; }
        var p = Process.Start(new ProcessStartInfo(exe) { UseShellExecute = false, WorkingDirectory = Folder });
        Cfg.Log("backwhen-app launcher: started " + Path.GetFileName(exe));
        TileOrder.Notice("backwhen-app launcher: ", true);
        try { p.WaitForExit(); } catch { }
        Cfg.Log("backwhen-app launcher: closed");
        return 0;
    }

    static HashSet<uint> Pids() { return new HashSet<uint>(Process.GetProcessesByName(ProcessName).Select(p => (uint)p.Id)); }
    public static IntPtr Window() {
        var pids = Pids();
        if (pids.Count == 0) return IntPtr.Zero;
        var w = N.WindowsOf(pids.Contains, t => t.Length > 0);
        return w.Count > 0 ? w[0] : IntPtr.Zero;
    }
    public static bool HasFocus() {
        uint fg; N.GetWindowThreadProcessId(N.GetForegroundWindow(), out fg);
        return fg != 0 && Pids().Contains(fg);
    }
}

// Steam tiles for the web apps: Chrome as our child (so Steam's controller support follows it).
static class WebAppLauncher {
    public static int Run(WebApp app) {
        string tag = app.Mode + " launcher: ";
        var tv = TvDisplay.Find();
        if (tv == null) { Cfg.Warn(tag + "no TV display, not opening"); return 1; }
        var b = tv.Bounds;
        var profile = app.Profile;
        var ua = string.IsNullOrEmpty(app.UserAgent) ? "" : "--user-agent=\"" + app.UserAgent + "\" ";
        // CalculateNativeWinOcclusion off: with Big Picture in front for Steam's menu (BigPictureMenu)
        // Chrome would tell the page it is hidden, and a page may stop its film for that.
        var args = string.Format("--user-data-dir=\"{0}\" --kiosk --window-position={1},{2} --window-size={3},{4} {5}" +
            "--no-first-run --no-default-browser-check --autoplay-policy=no-user-gesture-required --disable-features=Translate,CalculateNativeWinOcclusion {6} {7}",
            profile, b.X, b.Y, b.Width, b.Height, ua, app.Switches, app.Url);
        try { Process.Start(new ProcessStartInfo(Cfg.ChromeExe, args) { UseShellExecute = false }); }
        catch (Exception ex) { Cfg.Error(tag + "cannot start " + Cfg.ChromeExe + ": " + ex.Message); return 1; }
        // chrome.exe hands off to a new browser process and exits; find the real browser process
        // (the one using our profile without a --type= switch) and wait on that.
        Process browser = null;
        for (int i = 0; i < 40 && browser == null; i++) { Thread.Sleep(500); browser = FindBrowser(profile); }
        if (browser == null) { Cfg.Error(tag + "no Chrome browser process with the " + app.ProfileDir + " appeared within 20 s"); return 1; }
        Cfg.Hold(browser);
        Directory.CreateDirectory(Cfg.Dir); File.WriteAllText(app.PidFile, browser.Id.ToString());
        Cfg.Log(tag + "chrome browser pid " + browser.Id);
        TileOrder.Notice(tag, true);
        try { browser.WaitForExit(); } catch (Exception ex) { Cfg.Warn(tag + "cannot wait for Chrome: " + ex.Message); }
        try { File.Delete(app.PidFile); } catch { }
        Cfg.Log(tag + "closed (" + Cfg.ExitOf(browser) + ")");
        return 0;
    }
    static Process FindBrowser(string profile) {
        try {
            using (var q = new System.Management.ManagementObjectSearcher("SELECT ProcessId, CommandLine FROM Win32_Process WHERE Name='chrome.exe'"))
                foreach (System.Management.ManagementObject o in q.Get())
                    if (TvSeat.IsYouTubeBrowser(o["CommandLine"] as string, profile))
                        return Process.GetProcessById(Convert.ToInt32(o["ProcessId"]));
        } catch (Exception ex) { Cfg.Warn("web app launcher: process query failed: " + ex.Message); }
        return null;
    }
    // Whether a PID is the browser on a web app's profile, by its command line. Cached per process
    // (PID and start time, so a reused PID is checked afresh) so the once-a-second checks do not
    // query WMI each time.
    static readonly Dictionary<int, KeyValuePair<DateTime, string>> commandLines = new Dictionary<int, KeyValuePair<DateTime, string>>();
    public static bool IsBrowser(int pid, string profile) {
        try {
            var start = Process.GetProcessById(pid).StartTime;
            KeyValuePair<DateTime, string> c;
            if (!commandLines.TryGetValue(pid, out c) || c.Key != start) {
                string cmd = null;
                using (var q = new System.Management.ManagementObjectSearcher("SELECT CommandLine FROM Win32_Process WHERE ProcessId=" + pid))
                    foreach (System.Management.ManagementObject o in q.Get()) cmd = o["CommandLine"] as string;
                if (commandLines.Count > 200) commandLines.Clear();
                c = new KeyValuePair<DateTime, string>(start, cmd);
                commandLines[pid] = c;
            }
            return TvSeat.IsYouTubeBrowser(c.Value, profile);
        } catch { return false; }
    }
    // Whether a PID is any web app's browser.
    public static bool IsAnyBrowser(int pid) { return WebApp.All.Any(a => IsBrowser(pid, a.Profile)); }
}

class Helper : Form {
    NotifyIcon tray, soundTray;
    System.Windows.Forms.Timer timer;
    ToolStripMenuItem miTv, miDesk, miBp, miMouse, miDeskWin;
    bool keepBp = true, lockMouse = true, keepDeskOffTv = true;
    System.Windows.Forms.Timer mouseTimer;
    int reclips = 0; DateTime reclipLogged = DateTime.Now;
    byte[] padReport = null; DateTime lastPadFocus = DateTime.MinValue;
    string gameScreen = "desk";
    int gamePid = -1;
    DateTime modeFileSeen = DateTime.MinValue;
    DateTime bpMissingSince = DateTime.MinValue, lastBpOpen = DateTime.MinValue;
    readonly BpRestart bpRestart = new BpRestart();
    DateTime focusBpUntil = DateTime.MinValue;
    const int HOTKEY = 0x5456;

    public Helper() {
        ShowInTaskbar = false; FormBorderStyle = FormBorderStyle.None; Opacity = 0; Size = new Size(1, 1);
        var menu = new ContextMenuStrip();
        miTv = new ToolStripMenuItem("Game on TV", null, (s, e) => SetTarget("tv", true, "tray"));
        miDesk = new ToolStripMenuItem("Game on desk display", null, (s, e) => SetTarget("desk", true, "tray"));
        miBp = new ToolStripMenuItem("Keep Big Picture on TV", null, (s, e) => { keepBp = !keepBp; miBp.Checked = keepBp; }) { Checked = true };
        miMouse = new ToolStripMenuItem("Keep mouse on desk display", null, (s, e) => {
            lockMouse = !lockMouse; miMouse.Checked = lockMouse;
            if (!lockMouse) { N.RECT all = new N.RECT { L = -32000, T = -32000, R = 32000, B = 32000 }; N.ClipCursor(ref all); }
        }) { Checked = true };
        miDeskWin = new ToolStripMenuItem("Keep desk windows off the TV", null, (s, e) => {
            keepDeskOffTv = !keepDeskOffTv; miDeskWin.Checked = keepDeskOffTv; deskMoves.Clear();
        }) { Checked = true };
        // Off: the next tick wakes the desk if it is in standby (DeskBlank.Plan with no timeout).
        var miDeskOff = new ToolStripMenuItem("Desk monitors off when idle", null, (s, e) => {
            DeskBlank.Enabled = !DeskBlank.Enabled; ((ToolStripMenuItem)s).Checked = DeskBlank.Enabled;
            Cfg.Log("desk monitor standby when idle -> " + (DeskBlank.Enabled ? "on" : "off"));
        }) { Checked = true };
        menu.Items.AddRange(new ToolStripItem[] { miTv, miDesk, new ToolStripSeparator() });
        menu.Items.AddRange(new ToolStripItem[] { miBp, miMouse, miDeskWin, miDeskOff,
            new ToolStripMenuItem("Open log", null, (s, e) => { try { Process.Start("notepad.exe", Cfg.LogFile); } catch { } }),
            // The same as Minus and Plus held on the controller (Mark); the next tick takes it.
            new ToolStripMenuItem("Mark a problem on the TV now", null, (s, e) => { markWanted = "the tray menu"; }),
            // The owner's own eyes on the desk: nothing on the PC can see a Dell that wakes from
            // standby showing half its picture (2026-12-14), so this mark is the only record of
            // it, and the dell-wake check counts it (checks/desk_wake.py, Mark.DeskWokeWrong).
            new ToolStripMenuItem("A desk monitor woke with a wrong picture", null, (s, e) => { markWanted = Mark.DeskWokeWrong; }),
            new ToolStripSeparator(), new ToolStripMenuItem("Exit", null, (s, e) => { exitChosen = true; Close(); }) });
        Icon ico = SystemIcons.Application;
        try { ico = DrawTrayIcon(); } catch { }
        var tip = "TvShell (Ctrl+Alt+T: move the game)";
        tray = new NotifyIcon { Icon = ico, Text = tip, ContextMenuStrip = menu, Visible = true };
        // The sound switches' one icon (SoundLeveller): either click opens the list, a checkbox
        // per switch set up on this PC, and ticking one leaves the list open. No switch set up,
        // no icon. Its look is read from the files each time, so an edit by hand is not contradicted.
        var switches = SoundLeveller.All.Where(s => s.State(SoundLeveller.Dir) != null).ToArray();
        if (switches.Length > 0) {
            soundTray = new NotifyIcon { Visible = false };
            var soundMenu = new ContextMenuStrip();
            var items = new Dictionary<SoundLeveller, ToolStripMenuItem>();
            Action refresh = () => {
                var tips = new List<string>();
                SoundLeveller lit = null;
                foreach (var sw in switches) {
                    var now = sw.State(SoundLeveller.Dir);
                    items[sw].Checked = now == true;
                    items[sw].Enabled = now != null;
                    tips.Add(sw.Tip(now == true));
                    if (now == true && lit == null) lit = sw;
                }
                var old = soundTray.Icon;
                soundTray.Icon = (lit ?? switches[0]).TrayIcon(lit != null);
                var text = "Speaker: " + string.Join(", ", tips);
                soundTray.Text = text.Length > 63 ? text.Substring(0, 63) : text;
                if (old != null) old.Dispose();
            };
            foreach (var sw in switches) {
                var item = new ToolStripMenuItem(sw.Label);
                item.Click += (s, e) => { sw.Toggle(SoundLeveller.Dir); refresh(); };
                items[sw] = item;
                soundMenu.Items.Add(item);
            }
            soundMenu.Opening += (s, e) => refresh();
            soundMenu.Closing += (s, e) => {
                if (e.CloseReason == ToolStripDropDownCloseReason.ItemClicked) e.Cancel = true;
            };
            soundTray.ContextMenuStrip = soundMenu;
            refresh();
            soundTray.Visible = true;
            // NotifyIcon opens its menu only on a right click; its own method does it for the left.
            var showMenu = typeof(NotifyIcon).GetMethod("ShowContextMenu",
                System.Reflection.BindingFlags.Instance | System.Reflection.BindingFlags.NonPublic);
            soundTray.MouseClick += (s, e) => {
                if (e.Button != MouseButtons.Left) return;
                try { if (showMenu != null) showMenu.Invoke(soundTray, null); } catch { }
            };
        }
        CreateHandle(); // the form is never shown, so create its window explicitly for the hotkey
        timer = new System.Windows.Forms.Timer { Interval = 1000 };
        // A step held over 3 s on this thread goes to the trace with the hung windows (Stall).
        Stall.Start(line => Trace.Write("stall", line));
        // Nothing compiles on this thread later, in the middle of a press (Warm).
        Warm.Start(line => Trace.Write("warm", line));
        timer.Tick += (s, e) => { var was = Stall.Enter("the tick"); try { Tick(); } catch (Exception ex) { Fault("tick", ex); } finally { Stall.Leave(was); } };
        timer.Start();
        mouseTimer = new System.Windows.Forms.Timer { Interval = 100 };
        mouseTimer.Tick += (s, e) => { var was = Stall.Enter("the mouse timer"); try { KeepMouseOnDesk(); RememberDeskWindow(); } catch (Exception ex) { Fault("mouse", ex); } finally { Stall.Leave(was); } };
        mouseTimer.Start();
        keyHookProc = OnKey;   // held in a field: a collected delegate would crash the hook
        // On a thread of its own, with nothing else to do. Windows calls a low-level keyboard hook
        // on the thread that set it and holds every key on the PC until it returns; on this form's
        // thread, which also handles the controller and the tick, a backlog there (a held stick,
        // 2026-11-26) froze desk typing for 40 s, and Windows drops a hook that keeps timing out.
        int hookError = 0;
        var hookReady = new ManualResetEvent(false);
        var hookThread = new Thread(() => {
            keyHook = N.SetWindowsHookEx(13 /*WH_KEYBOARD_LL*/, keyHookProc, N.GetModuleHandle(null), 0);
            if (keyHook == IntPtr.Zero) hookError = Marshal.GetLastWin32Error();
            hookReady.Set();
            if (keyHook != IntPtr.Zero) Application.Run();   // the message loop the hook is called from
        }) { IsBackground = true, Name = "keyboard hook" };
        hookThread.SetApartmentState(ApartmentState.STA);
        hookThread.Start();
        hookReady.WaitOne(5000);
        if (keyHook == IntPtr.Zero) Cfg.Error("keyboard hook unavailable (error " + hookError + "): the keyboard will not return focus to the desk");
        // Every focus change, whoever caused it: without it, "the game lost focus" has no culprit.
        fgHookProc = (hook, ev, h, obj, child, thread, time) => {
            var was = Stall.Enter("the focus hook");
            try { OnForeground(hook, ev, h, obj, child, thread, time); } finally { Stall.Leave(was); }
        };
        fgHook = N.SetWinEventHook(3 /*EVENT_SYSTEM_FOREGROUND*/, 3, IntPtr.Zero, fgHookProc, 0, 0, 0x2 /*OUTOFCONTEXT|SKIPOWNPROCESS*/);
        if (fgHook == IntPtr.Zero) Cfg.Warn("focus-change hook unavailable: focus changes will not be logged");
        Microsoft.Win32.SystemEvents.DisplaySettingsChanged += OnDisplays;
        Microsoft.Win32.SystemEvents.PowerModeChanged += OnPower;
        Microsoft.Win32.SystemEvents.SessionSwitch += OnSession;
        string built = "?";
        try { built = File.GetLastWriteTime(Application.ExecutablePath).ToString("yyyy-MM-dd HH:mm"); } catch { }
        Cfg.Log("helper started: " + Application.ExecutablePath + " built " + built + "; displays " + DisplayList());
        DeskBlank.TakeOver(DeskBlank.HasEarly());
        EnsureAddonPatches();
        PadVolume.Start(Handle, () => Describe(N.GetForegroundWindow()), line => Trace.Write("volume", line));
        var steamLog = SteamMenu.SteamLog();
        if (steamLog != null) ScreenshotButton.Clear(Path.GetDirectoryName(Path.GetDirectoryName(steamLog)));
    }

    // An exception from a timer: full stack the first time, then at most once a minute per
    // place, so a fault that repeats every tick cannot flood the log or hide everything else.
    readonly Dictionary<string, DateTime> faultLogged = new Dictionary<string, DateTime>();
    readonly Dictionary<string, int> faultCount = new Dictionary<string, int>();
    void Fault(string where, Exception ex) {
        int n; faultCount.TryGetValue(where, out n); faultCount[where] = ++n;
        DateTime last;
        if (faultLogged.TryGetValue(where, out last) && (DateTime.Now - last).TotalMinutes < 1) return;
        faultLogged[where] = DateTime.Now;
        Cfg.Error(where + " error (" + n + "x so far): " + ex);
    }

    static string DisplayList() { return TvDisplay.List(); }
    void OnDisplays(object s, EventArgs e) { Cfg.Log("displays changed: " + DisplayList()); }
    // A desk monitor in DDC standby is woken before sleep (DeskBlank): after resume nothing would
    // know to wake it.
    void OnPower(object s, Microsoft.Win32.PowerModeChangedEventArgs e) {
        Cfg.Log("power: " + e.Mode);
        if (e.Mode == Microsoft.Win32.PowerModes.Resume) DeskBlank.LitAt = DateTime.Now;
        if (e.Mode == Microsoft.Win32.PowerModes.Suspend && DeskBlank.Stage != DeskBlank.StageNone) { DeskBlank.Power(DeskBlank.Stage == DeskBlank.StageEarly, DeskBlank.PowerOn); DeskBlank.Stage = DeskBlank.StageNone; Cfg.Log("sleep -> desk monitor woken first"); }
    }
    void OnSession(object s, Microsoft.Win32.SessionSwitchEventArgs e) { Cfg.Log("session: " + e.Reason); }

    IntPtr fgHook = IntPtr.Zero; N.WinEventProc fgHookProc;   // held in a field, like keyHookProc
    void OnForeground(IntPtr hook, uint ev, IntPtr h, int obj, int child, uint thread, uint time) {
        hookFg = h; hookFgAt = DateTime.Now;
        try { Cfg.Log("focus -> " + Describe(h)); } catch { }
        // The trace adds the window's class and place, and how late the event came: the hook's
        // events queue behind the controller's, which is how a press can read a switch half done.
        try {
            uint late = unchecked((uint)Environment.TickCount - time);
            Trace.Write("focus", Describe(h) + " 0x" + h.ToInt64().ToString("X") + " " + N.ClassOf(h) + " " + N.Rect(h)
                + ", event " + late + " ms old");
            // An event this late means this thread was stuck, and the controller and the focus
            // handling with it (40 s once, from a held stick). A defect: once per ten minutes.
            if (late > 5000 && late < 600000 && DateTime.Now - lateLogged > TimeSpan.FromMinutes(10)) {
                lateLogged = DateTime.Now;
                Cfg.Error("the helper's thread was stuck: a focus change reached it " + late / 1000 + " s late; the trace has what it was doing");
            }
        } catch { }
        try {
            uint pid; N.GetWindowThreadProcessId(h, out pid);
            bool isApp = h != IntPtr.Zero && tvApps.Any(a => a.Running && a.Proc != null && a.Proc.Id == (int)pid);
            tvAppUsedLast = PadFocus.UsedLast(h != IntPtr.Zero && h == gameHwnd, isApp, tvAppUsedLast);
        } catch { }
    }
    bool tvAppUsedLast = false;   // a TV app, not the game, was the last of the two focused (PadFocus)
    // The last focus change the hook delivered, and when. The hook's events queue behind raw
    // input, so a press can be handled before the event of the switch it is part of: a
    // foreground the hook has not reported yet is a switch still in flight (Uncovered).
    IntPtr hookFg = IntPtr.Zero; DateTime hookFgAt = DateTime.MinValue;
    static readonly TimeSpan FreshFocus = TimeSpan.FromSeconds(2);
    // The trace's state: what was last written, so each line is a change (Trace).
    string padTraced = null, tvTraced = null;
    DateTime lastPressShot = DateTime.MinValue, lastTvShot = DateTime.MinValue;
    DateTime markHeldSince = DateTime.MinValue; bool markTaken = false; string markWanted = null;
    DateTime lastUdpCount = DateTime.MinValue; int udpTraced = 0; bool udpWarned = false;
    string deskMediaLogged;   // what was last logged as playing on the desk, keeping it on (DeskBlank.MediaOnDesk)
    DateTime lateLogged = DateTime.MinValue;
    bool homeHeld = false;   // Home down in the last report: its press is the edge (SteamMenu)

    // A window as the log names it: process, pid, screen. The title only for windows on the TV;
    // desk titles (documents, browser tabs) are the person's business, not the log's.
    string Describe(IntPtr h) {
        if (h == IntPtr.Zero) return "no window";
        uint pid; N.GetWindowThreadProcessId(h, out pid);
        string name = "?";
        try { using (var p = Process.GetProcessById((int)pid)) name = p.ProcessName; } catch { }
        var r = N.Rect(h); var c = new Point(r.X + r.Width / 2, r.Y + r.Height / 2);
        bool onTv = !tvBounds.IsEmpty && tvBounds.Contains(c);
        string where = onTv ? "tv" : DeskArea.Holds(c) ? "desk" : "off-screen";
        string title = "";
        if (onTv) { var sb = new StringBuilder(256); N.GetWindowText(h, sb, 256); title = " \"" + sb + "\""; }
        return name + "[" + pid + "]" + title + " on " + where;
    }

    // The tray icon is drawn here, a plain TV set, and never borrows another program's icon (the
    // game's own icon belongs to the game's tile only). helper/TvShell.ico is the same picture, built
    // into the exe for Windows' Startup apps: change both together.
    static Icon DrawTrayIcon() {
        using (var bmp = new Bitmap(32, 32))
        using (var g = Graphics.FromImage(bmp)) {
            g.SmoothingMode = System.Drawing.Drawing2D.SmoothingMode.AntiAlias;
            g.Clear(Color.Transparent);
            using (var body = new SolidBrush(Color.FromArgb(235, 235, 235)))
            using (var screen = new SolidBrush(Color.FromArgb(40, 120, 220)))
            using (var stand = new Pen(Color.FromArgb(235, 235, 235), 3f)) {
                g.FillRectangle(body, 2, 5, 28, 19);
                g.FillRectangle(screen, 5, 8, 22, 13);
                g.DrawLine(stand, 16, 24, 16, 28);
                g.DrawLine(stand, 9, 29, 23, 29);
            }
            IntPtr h = bmp.GetHicon();
            // Clone so the icon owns its own copy; the HICON from GetHicon is never freed otherwise.
            using (var tmp = Icon.FromHandle(h)) {
                var ico = (Icon)tmp.Clone();
                N.DestroyIcon(h);
                return ico;
            }
        }
    }

    // Fixes to third-party Kodi add-ons, re-applied on every start because an add-on update
    // overwrites them. Each is independent: a missing add-on skips only its own patch.
    static void EnsureAddonPatches() {
        EnsureAddonPatches(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData), @"Kodi\addons"));
    }

    // `patch-addons <addons dir>`: apply the patches to the add-ons under that directory (the tests' fakes).
    internal static int PatchAddonsCli(string[] args) {
        if (args.Length != 2) return 254;
        EnsureAddonPatches(args[1]);
        return 0;
    }

    static void EnsureAddonPatches(string addons) {
        // SlyGuy's bandwidth cap only accepts whole Mbit/s; allow decimals (cap is 0.7 = Pluto's lowest stream).
        PatchAddon(addons, "SlyGuy decimal bandwidth cap", @"script.module.slyguy\resources\modules\slyguy\gui.py",
            "'max_bandwidth': settings.getInt('max_bandwidth', 0),",
            "'max_bandwidth': float(settings.get('max_bandwidth', 0) or 0),");
        // With no HLS stream under the cap, SlyGuy removed none and the player chose from all of them:
        // a cap below Pluto's lowest stream (0.5 under 0.7, 2026-12-11) lifted the cap instead of
        // lowering it. Then keep the lowest-bandwidth compatible stream(s) instead.
        PatchAddon(addons, "SlyGuy lowest stream under a too-low cap", @"script.module.slyguy\resources\lib\proxy.py",
            "        elif any(x['compatible'] and x['res_ok'] for x in streams):\n" +
            "            # skip quality, remove non-ok streams\n",
            "        elif any(x['compatible'] for x in streams):\n" +
            "            # skip quality, remove non-ok streams\n" +
            "            # TvShell: nothing under the cap keeps the lowest stream, not every stream\n" +
            "            if not any(x['compatible'] and x['res_ok'] for x in streams):\n" +
            "                lowest = min(x['bandwidth'] for x in streams if x['compatible'])\n" +
            "                for x in streams:\n" +
            "                    x['res_ok'] = x['compatible'] and x['bandwidth'] == lowest\n");
        // CBC's server stalls requests that identify as Python, so the CBC Radio add-on hangs forever.
        // Make it identify as a browser (and give up after 20 s instead of never).
        PatchAddon(addons, "CBC Radio browser identity", @"plugin.audio.cbcradio\now_playing.py",
            "response = urllib.request.urlopen(url)",
            "response = urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'}), timeout=20)");
    }

    static void PatchAddon(string addons, string name, string relative, string from, string to) {
        try {
            var f = Path.Combine(addons, relative);
            if (!File.Exists(f)) { Cfg.Log("add-on patch " + name + ": add-on not installed"); return; }
            var t = File.ReadAllText(f);
            if (t.Contains(from)) { File.WriteAllText(f, t.Replace(from, to)); Cfg.Log("add-on patch " + name + ": re-applied"); }
            else if (t.Contains(to)) Cfg.Log("add-on patch " + name + ": already in place");
            // Neither text: the add-on changed under the patch, which now does nothing.
            else Cfg.Error("add-on patch " + name + ": " + relative + " no longer contains the code it patches; update the patch");
        } catch (Exception ex) { Cfg.Error("add-on patch " + name + " failed: " + ex.Message); }
    }

    // Confine the cursor to the desk displays (DeskArea.Clip). A focused game clips the cursor to
    // its own window, so re-apply whenever the clip rectangle is not the one wanted.
    IntPtr gameHwnd = IntPtr.Zero;   // refreshed every second by Tick
    // The one exception is the controller playing the game on the TV, while the mouse is still
    // (GameCursor): then the cursor is confined to the TV instead.
    DateTime lastMouse = DateTime.MinValue;      // a hand on the mouse (WndProc), heard only while mouseHeard
    DateTime lastPadUse = DateTime.MinValue;     // the controller in use, held sticks included (OnPadReport)
    bool mouseHeard = false, mouseFailed = false, cursorLent = false;
    N.POINT deskCursor; bool deskCursorKnown = false;   // where the desk left the cursor
    string cursorTraced = "";
    void KeepMouseOnDesk() {
        bool gameHasTv = lockMouse && gameScreen == "tv" && gameHwnd != IntPtr.Zero && !tvBounds.IsEmpty
            && N.GetForegroundWindow() == gameHwnd;
        if (gameHasTv != mouseHeard && !mouseFailed) {
            if (GameCursor.Listen(Handle, gameHasTv)) mouseHeard = gameHasTv;
            else { mouseFailed = true; Cfg.Error("raw mouse input registration failed (error " + Marshal.GetLastWin32Error() + "): the controller's cursor stays off the TV"); }
        }
        if (!lockMouse) { cursorLent = false; return; }
        var d = DeskArea.Bounds();
        if (d.IsEmpty) d = Desk().Bounds;
        // Never lent unless the mouse can be heard to take it back.
        bool heard = mouseHeard && !mouseFailed;
        double sinceMouse = (DateTime.Now - lastMouse).TotalSeconds, sincePad = (DateTime.Now - lastPadUse).TotalSeconds;
        bool lend = heard && GameCursor.Lend(gameHasTv, sinceMouse, sincePad);
        var ci = new N.CURSORINFO { Size = Marshal.SizeOf(typeof(N.CURSORINFO)) };
        // Not while the stick may be what moved it: that left the Dell's edge as the place to go back to.
        if (!cursorLent && (!gameHasTv || sinceMouse < sincePad) && N.GetCursorInfo(ref ci) && d.Contains(ci.At.X, ci.At.Y)) { deskCursor = ci.At; deskCursorKnown = true; }
        var want = lend ? tvBounds : d;
        N.RECT cur; N.GetClipCursor(out cur);
        if (cur.L != want.Left || cur.T != want.Top || cur.R != want.Right || cur.B != want.Bottom) {
            var r = new N.RECT { L = want.Left, T = want.Top, R = want.Right, B = want.Bottom };
            N.ClipCursor(ref r);
            if (!lend) reclips++;
            if ((DateTime.Now - reclipLogged).TotalMinutes >= 10) { Cfg.Log("mouse re-confined " + reclips + "x in last period"); reclips = 0; reclipLogged = DateTime.Now; }
        }
        if (lend != cursorLent) {
            cursorLent = lend;
            // Clipping alone leaves the cursor on the nearest edge.
            if (lend) { N.SetCursorPos(want.X + want.Width / 2, want.Y + want.Height / 2); Trace.Write("cursor", "lent to the game"); }
            else {
                if (deskCursorKnown && d.Contains(deskCursor.X, deskCursor.Y)) N.SetCursorPos(deskCursor.X, deskCursor.Y);
                N.GetCursorInfo(ref ci);
                var where = (tvBounds.Contains(ci.At.X, ci.At.Y) ? "still on the TV" : "back on the desk") + " at " + ci.At.X + "," + ci.At.Y;
                if (sinceMouse >= 1) Trace.Write("cursor", "taken from the game: " + where);
                else if (tvBounds.Contains(ci.At.X, ci.At.Y)) Trace.Write("cursor", "mouse used: still on the TV at " + ci.At.X + "," + ci.At.Y);
                else Trace.Write("cursor", "mouse used: back on the desk at " + ci.At.X + "," + ci.At.Y);
            }
        }
        // What the controller's player sees, read back from Windows (checks/pad_cursor.py).
        // Its own seconds, never MouseStill's: judged by that, the 5 s it once was went unrecorded.
        bool padPlays = gameHasTv && sincePad < 5 && sincePad < sinceMouse && sinceMouse >= 1;
        string seen = "";
        if (padPlays && N.GetCursorInfo(ref ci))
            seen = (ci.Flags & 1) == 0 ? "hidden" : tvBounds.Contains(ci.At.X, ci.At.Y) ? "shown on the TV" : "shown off the TV";
        if (seen != cursorTraced) {
            cursorTraced = seen;
            if (seen != "") Trace.Write("cursor", seen + " at " + ci.At.X + "," + ci.At.Y);
        }
    }

    // The TV and the desk are separate seats: the controller drives the TV, the keyboard and
    // mouse the desk. Windows has one focused window, so each side takes focus back when its
    // own input is used. The desk window to go back to is remembered here.
    IntPtr lastDeskWindow = IntPtr.Zero;
    Rectangle tvBounds = Rectangle.Empty;   // refreshed every second by Tick; empty = no TV
    IntPtr keyHook = IntPtr.Zero; N.HookProc keyHookProc;
    DateTime lastKeyReturn = DateTime.MinValue;
    uint lastInjectedVk; DateTime lastInjectedAt = DateTime.MinValue;   // the trace's "key" lines (OnKey)

    void RememberDeskWindow() {
        var fg = N.GetForegroundWindow();
        if (fg != IntPtr.Zero && fg != Handle && FocusIsOnDesk()) lastDeskWindow = fg;
    }

    bool ForegroundOnTv() {
        if (tvBounds.IsEmpty) return false;
        var r = N.Rect(N.GetForegroundWindow());
        return tvBounds.Contains(new Point(r.X + r.Width / 2, r.Y + r.Height / 2));
    }

    // Low-level keyboard hook: runs before the key reaches any window, so a key pressed while
    // the TV has focus can be held back. It must return quickly, so the focus switch is queued.
    IntPtr OnKey(int code, IntPtr w, IntPtr l) {
        try {
            int msg = w.ToInt32();
            if (code >= 0 && (msg == 0x100 || msg == 0x104) /*WM_KEYDOWN, WM_SYSKEYDOWN*/ && ForegroundOnTv()) {
                var k = (N.KBDLLHOOKSTRUCT)Marshal.PtrToStructure(l, typeof(N.KBDLLHOOKSTRUCT));
                // Whether Steam Input turned presses into keys for the app on the TV: on 2026-12-11
                // 16:41 YouTube ignored a minute of presses with focus on it (mark
                // 20261211-164215), and nothing said whether any key was sent to it.
                if ((k.Flags & 0x12) != 0 && (k.Vk != lastInjectedVk || DateTime.Now - lastInjectedAt > TimeSpan.FromSeconds(1))) {
                    lastInjectedVk = k.Vk; lastInjectedAt = DateTime.Now;
                    Trace.Write("key", "injected key 0x" + k.Vk.ToString("X2") + " to 0x" + N.GetForegroundWindow().ToInt64().ToString("X") + " on the TV");
                }
                int act = DeskKeys.Classify(k.Vk, k.Flags);
                if (act != DeskKeys.Ignore) {
                    if ((DateTime.Now - lastKeyReturn).TotalMilliseconds > 300) { lastKeyReturn = DateTime.Now; BeginInvoke((Action)ReturnToDesk); }
                    if (act == DeskKeys.Hold) return new IntPtr(1);
                }
            }
        } catch { }
        return N.CallNextHookEx(keyHook, code, w, l);
    }

    void ReturnToDesk() {
        var target = lastDeskWindow;
        if (target != IntPtr.Zero && N.IsWindow(target) && !DeskKeys.ReturnTo(N.Rect(target), tvBounds)) {
            Cfg.Log("keyboard on desk -> the last desk window, " + Describe(target) + ", is on the TV now -> the desktop instead");
            target = IntPtr.Zero;
        }
        if (target == IntPtr.Zero || !N.IsWindow(target) || !N.IsWindowVisible(target)) target = N.GetShellWindow();
        if (target == IntPtr.Zero) return;
        if (N.Focus(target)) Cfg.Log("keyboard on desk -> focus back to the desk");
        else Cfg.Warn("keyboard on desk -> Windows refused the focus change (focus stays with " + Describe(N.GetForegroundWindow()) + ")");
    }

    // Controller press -> focus whatever is on the TV, because Steam only sends the controller
    // to the focused window.
    bool padSeen = false;
    void OnPadReport(byte[] rep) {
        if (!padSeen) { padSeen = true; Cfg.Log("first controller report: id 0x" + rep[0].ToString("X2") + ", " + rep.Length + " bytes"); }
        // The trace: every change in what is held, Home included. Holding Minus and Plus starts
        // the mark's two seconds (Mark); Tick takes it, since a simple report is sent only on a change.
        var held = PadNames.Of(rep);
        if (held != null) {
            var line = (rep[0] == 0x30 ? "full " : "simple ") + (held == "" ? "-" : held);
            if (line != padTraced) {
                padTraced = line;
                Trace.Write("pad", line);
                if (!PadNames.IsMark(held)) { markHeldSince = DateTime.MinValue; markTaken = false; }
                else if (markHeldSince == DateTime.MinValue) markHeldSince = DateTime.Now;
            }
            // Checked on every report too: a full report comes many times a second, so two
            // seconds held is two seconds, not up to three as on the tick alone.
            if (markHeldSince != DateTime.MinValue && !markTaken && DateTime.Now - markHeldSince >= TimeSpan.FromSeconds(2)) {
                markTaken = true; markWanted = "Minus and Plus held on the controller";
            }
            // Home going down: Steam opens its menu in the most recently started tile (SteamMenu).
            // Only with focus on the TV: with the desk focused Steam is not reading the controller.
            BigPictureMenu.Pad(held);
            bool home = held.Split('+').Contains("Home");
            if (home && !homeHeld && !tvBounds.IsEmpty && FocusIsOnTv()) {
                bool gameUp = GameWindow() != IntPtr.Zero;
                IntPtr fg = N.GetForegroundWindow(), bp = IntPtr.Zero;
                uint fgPid; N.GetWindowThreadProcessId(fg, out fgPid);
                bool overApp = tvApps.Any(a => a.Running && a.Proc != null && a.Proc.Id == (int)fgPid);
                if (overApp) bp = BigPictureWindows().FirstOrDefault();
                SteamMenu.Follow(tvBounds, offTvApp: gameScreen == "desk" && gameUp ? gamePid : 0, game: gameUp ? gamePid : 0,
                    tvApp: overApp ? fg : IntPtr.Zero, bigPicture: bp);
            }
            homeHeld = home;
        }
        // Screenshot held and the right stick pushed: Windows' volume, whatever has focus (PadVolume).
        PadVolume.On(rep);
        if (GameCursor.PadUsed(rep)) lastPadUse = DateTime.Now;
        bool asKeys = PadToKeys(rep);
        if (Pad.Buttons(rep) == null) return;
        bool pressed = Pad.Pressed(padReport, rep), volume = PadVolume.Takes(padReport, rep);
        padReport = rep;   // kept current while the presses are keys, so no stale report reads as a press later
        if (pressed) DeskBlank.LastPad = DateTime.Now;   // Windows' idle clock does not see a controller
        if (!pressed || volume) return;   // the volume moves no focus: whoever is at the desk keeps it
        // Every press, and what it made the helper do: "nothing works" is either no press arriving
        // or a decision here that sent it somewhere unseen, and the trace tells which.
        var fgAtPress = N.GetForegroundWindow();
        bool freshAtPress = fgAtPress != hookFg || DateTime.Now - hookFgAt < FreshFocus;
        string at = " | focus " + Describe(fgAtPress) + " 0x" + fgAtPress.ToInt64().ToString("X")
            + (freshAtPress ? " (just moved)" : "") + ", Steam in front " + SteamInFront();
        if (!tvBounds.IsEmpty && (DateTime.Now - lastPressShot).TotalSeconds >= 2) {
            lastPressShot = DateTime.Now;
            var area = tvBounds; var shot = Shots.Name(Shots.Dir, "press", DateTime.Now);
            ThreadPool.QueueUserWorkItem(_ => Shots.Save(shot, area, Shots.Keep));
            at += ", shot " + Path.GetFileName(shot);
        }
        if (asKeys) { Trace.Write("press", "made keys for the BackWhenTV app" + at); return; }
        if ((DateTime.Now - lastPadFocus).TotalSeconds < 1.5) { Trace.Write("press", "left alone: within 1.5 s of a focus change this made" + at); return; }
        // Already using something on the TV - leave it alone. A Steam window counts as the TV
        // unless it sits on the desk (the ordinary Steam client there must not keep the controller).
        // A press while no window has focus is mid-switch (PadFocus): leave it to whoever switches.
        // Steam's menu open in the game on the desk (Ctrl+Alt+T moved it there with the menu open,
        // or Home opened it there): the menu takes presses only while the game has focus, wherever
        // focus is now (PadFocus.Pick). Asked only with the game on the desk, so play on the TV
        // pays nothing for it.
        var deskGame = gameScreen == "desk" ? GameWindow() : IntPtr.Zero;
        if (deskGame != IntPtr.Zero && SteamMenu.OpenFor(gamePid)) {
            if (fgAtPress == deskGame) { Trace.Write("press", "left alone: Steam's menu is open in the game on the desk, which has focus" + at); return; }
            lastPadFocus = DateTime.Now;
            bool took = N.Focus(deskGame);
            if (took) Cfg.Log("controller press -> Steam's menu is open in the game on the desk -> focused the game (focus was with " + Describe(fgAtPress) + ")");
            else { lastPadFocus = DateTime.MinValue; Cfg.Warn("controller press -> Steam's menu is open in the game on the desk and Windows refused to focus it (focus stays with " + Describe(N.GetForegroundWindow()) + ")"); }
            Trace.Write("press", (took ? "focused" : "Windows refused to focus") + " the game on the desk: Steam's menu is open in it" + at);
            return;
        }
        bool onTvAtPress = FocusIsOnTv(), onDeskAtPress = FocusIsOnDesk();
        var act = PadFocus.Plan(fgAtPress != IntPtr.Zero, SteamInFront(), onTvAtPress, onDeskAtPress);
        if (act == PadFocus.Act.Leave) {
            Trace.Write("press", "left alone: " + (fgAtPress == IntPtr.Zero ? "no window has focus, a switch is under way"
                : SteamInFront() ? "a Steam window off the desk has focus (its menu in use)"
                : "the focused window is on neither display") + at);
            return;
        }
        if (act == PadFocus.Act.Uncover) {
            // ... except a window covered by another of ours: focus the one on top (Uncovered).
            var tv = Tv(); if (tv == null) { Trace.Write("press", "left alone: no TV" + at); return; }
            var centre = new N.POINT { X = tv.Bounds.X + tv.Bounds.Width / 2, Y = tv.Bounds.Y + tv.Bounds.Height / 2 };
            var top = N.GetAncestor(N.WindowFromPoint(centre), 2);
            var onGame = GameWindow();
            var fg = N.GetForegroundWindow();
            bool fresh = fg != hookFg || DateTime.Now - hookFgAt < FreshFocus;
            var app = TvAppWindow();
            var uncover = Uncovered.Plan(top, fg, onGame, app, fresh);
            string seen = "; on top " + TvView.Who(top, tv.Bounds) + ", game 0x" + onGame.ToInt64().ToString("X") + ", TV app 0x" + app.ToInt64().ToString("X");
            if (uncover == Uncovered.Act.Leave) {
                Trace.Write("press", "left alone: focus is on the TV and " + (top == fg ? "it is the window showing" : "not one the game and TV app swap between") + seen + at);
                return;
            }
            lastPadFocus = DateTime.Now;
            if (uncover == Uncovered.Act.RaiseFocused) {
                var chosen = fg == onGame ? "game" : "TV app";
                N.Raise(fg, IntPtr.Zero);   // not answering: left, and "not raised yet" says so
                bool shown = N.GetAncestor(N.WindowFromPoint(centre), 2) == fg;
                Cfg.Log("controller press -> focus just moved to the " + chosen + " behind the " + (top == onGame ? "game" : "TV app")
                    + " -> kept it, " + (shown ? "raised it" : "not raised yet"));
                Trace.Write("press", "raised the " + chosen + ", which focus just moved to: " + (shown ? "now on top" : "still not on top") + seen + at);
                return;
            }
            var covering = top == onGame ? "game" : "TV app";
            bool took = N.Focus(top);
            if (took) Cfg.Log("controller press -> focus was behind the " + covering + " -> focused it");
            else { lastPadFocus = DateTime.MinValue; Cfg.Warn("controller press -> focus is behind the " + covering + " and Windows refused to move it (focus stays with " + Describe(N.GetForegroundWindow()) + ")"); }
            Trace.Write("press", (took ? "focused the " : "Windows refused to focus the ") + covering + ", which covered the focused window" + seen + at);
            return;
        }
        lastPadFocus = DateTime.Now;
        // Which window the press took focus from, and where it sat: switching from the game to
        // Live TV in Steam's overlay reaches this branch although the game had focus on the TV.
        var from = N.GetForegroundWindow();
        var fromText = Describe(from) + " at " + N.Rect(from);
        RememberDeskWindow();
        IntPtr target = IntPtr.Zero;
        var game = GameWindow();
        var kodi = TvAppWindow();
        // The store launcher's window just focused: Steam switching to the game from its menu.
        bool launcherJustFocused = false;
        if (freshAtPress && Game.LauncherProcess.Length > 0) {
            uint fromPid; N.GetWindowThreadProcessId(from, out fromPid);
            try { using (var p = Process.GetProcessById((int)fromPid)) launcherJustFocused = string.Equals(p.ProcessName, Game.LauncherProcess, StringComparison.OrdinalIgnoreCase); } catch { }
        }
        bool menuInGame = game != IntPtr.Zero && SteamMenu.OpenFor(gamePid);
        var pick = PadFocus.Pick(game != IntPtr.Zero, gameScreen == "tv", kodi != IntPtr.Zero, tvAppUsedLast, launcherJustFocused, menuInGame);
        if (pick == PadFocus.Target.Game) target = game;
        else if (pick == PadFocus.Target.App) target = kodi;
        else if (pick == PadFocus.Target.None) { Trace.Write("press", "left alone: focus is on the desk and the game is on the desk too" + at); return; }
        else { var bp = BigPictureWindows(); if (bp.Count > 0) target = bp[0]; }
        var what = target == IntPtr.Zero ? "nothing" : target == game ? "game" : target == kodi ? "TV app" : "Big Picture";
        if (target == IntPtr.Zero) { Trace.Write("press", "nothing to take focus to the TV for: " + pick + " has no window" + at); return; }
        if (N.GetForegroundWindow() == target) { Trace.Write("press", "the " + what + " already has focus" + at); return; }
        bool focused = N.Focus(target);
        if (focused) Cfg.Log("controller press -> focused " + what + " (focus was with " + fromText + ")");
        else { lastPadFocus = DateTime.MinValue; Cfg.Warn("controller press -> Windows refused to focus " + what + " (focus stays with " + Describe(N.GetForegroundWindow()) + ")"); }
        Trace.Write("press", (focused ? "took focus from the desk to the " : "Windows refused focus from the desk to the ") + what
            + " 0x" + target.ToInt64().ToString("X") + " (" + pick + ")" + at);
    }

    // While a keyboard-only app (BackWhenTV, Tubi) has focus, newly pressed buttons become its keys.
    // True when the report was used that way.
    int padHeld = 0; bool padKeysLogged = false;
    bool PadToKeys(byte[] rep) {
        int now = PadKeys.Buttons(rep);
        if (now < 0) return false;
        int pressed = now & ~padHeld; padHeld = now;
        if (pressed == 0) return false;   // checking focus lists processes: only on a press
        var fg = N.GetForegroundWindow();
        var web = fg == IntPtr.Zero ? null : WebApp.All.FirstOrDefault(a => a.BackKey != 0 && a.Window() == fg);
        if (web == null && !BackWhenApp.HasFocus()) return false;
        foreach (var combo in web != null ? PadKeys.Keys(pressed, web.BackKey) : PadKeys.Keys(pressed)) PadKeys.Press(combo);
        if (!padKeysLogged) { padKeysLogged = true; Cfg.Log("controller -> keys for the " + (web != null ? web.Name : "BackWhenTV") + " app"); }
        return true;
    }

    // True when a Steam window (Big Picture, its in-game menu) is the focused window.
    static bool SteamInFront() {
        uint pid; N.GetWindowThreadProcessId(N.GetForegroundWindow(), out pid);
        try { var n = Process.GetProcessById((int)pid).ProcessName.ToLowerInvariant(); return n == "steamwebhelper" || n == "steam" || n == "gameoverlayui" || n == "gameoverlayui64"; } catch { return false; }
    }

    // True when the focused window sits on the TV (Kodi, Big Picture, Steam's menu, a game on the TV).
    // The helper only ever pulls focus away from the desk display, never between things on the TV.
    static bool FocusIsOnTv() {
        var tv = Tv(); if (tv == null) return false;
        var r = N.Rect(N.GetForegroundWindow());
        return tv.Bounds.Contains(new Point(r.X + r.Width / 2, r.Y + r.Height / 2));
    }

    internal static List<IntPtr> BigPictureWindows() {
        var web = new HashSet<uint>(Process.GetProcessesByName("steamwebhelper").Select(p => (uint)p.Id));
        return N.WindowsOf(web.Contains, t => t == "Steam Big Picture Mode");
    }

    protected override void SetVisibleCore(bool v) { base.SetVisibleCore(false); }
    protected override void OnHandleCreated(EventArgs e) {
        base.OnHandleCreated(e);
        if (!N.RegisterHotKey(Handle, HOTKEY, 0x1 | 0x2 | 0x4000 /*Alt|Ctrl|NoRepeat*/, (uint)Keys.T)) Cfg.Warn("hotkey Ctrl+Alt+T unavailable (another program holds it)");
        // Gamepads + joysticks, delivered even when we are in the background (RIDEV_INPUTSINK).
        var devs = new[] {
            new N.RAWINPUTDEVICE { UsagePage = 1, Usage = 5, Flags = 0x100, Target = Handle },
            new N.RAWINPUTDEVICE { UsagePage = 1, Usage = 4, Flags = 0x100, Target = Handle } };
        if (!N.RegisterRawInputDevices(devs, 2, (uint)Marshal.SizeOf(typeof(N.RAWINPUTDEVICE))))
            Cfg.Error("raw input registration failed (error " + Marshal.GetLastWin32Error() + "): a controller press will not focus the TV");
        // WM_POWERBROADCAST whenever the displays go on, off or dim; Windows sends the current state at once.
        if (DeskBlank.RegisterPowerSettingNotification(Handle, ref DeskBlank.ConsoleDisplayState, 0 /*DEVICE_NOTIFY_WINDOW_HANDLE*/) == IntPtr.Zero) Cfg.Warn("display-state notifications unavailable: the desk monitor will not go to standby while the TV plays");
    }
    protected override void WndProc(ref Message m) {
        var was = Stall.Enter(m.Msg == 0x00FF ? "the controller's input" : m.Msg == 0x312 ? "Ctrl+Alt+T" : "window message 0x" + m.Msg.ToString("X"));
        try {
        SessionEnd.On(Handle, m.Msg, m.WParam, m.LParam);   // Steam closed before Windows gets to it
        if (m.Msg == 0x312 && m.WParam.ToInt32() == HOTKEY) SetTarget(gameScreen == "tv" ? "desk" : "tv", true, "Ctrl+Alt+T");
        // WM_POWERBROADCAST / PBT_POWERSETTINGCHANGE: POWERBROADCAST_SETTING is the setting's GUID
        // (16 bytes), the data length, then the data - here the display state (DeskBlank.IsOn).
        if (m.Msg == 0x218 && m.WParam.ToInt32() == 0x8013) {
            try {
                bool on = DeskBlank.IsOn((uint)Marshal.ReadInt32(m.LParam, 20));
                if (on != DeskBlank.DisplayOn) Cfg.Log("Windows turned the displays " + (on ? "on" : "off or dimmed"));
                if (on && !DeskBlank.DisplayOn) {
                    DeskBlank.LitAt = DateTime.Now;   // before DisplayOn, which lets a standby be planned
                    Cfg.Log("displays lit again -> the desk's idle time starts now (last input " + Math.Round(DeskBlank.IdleSeconds())
                        + " s ago, monitor timeout " + DeskBlank.TimeoutSeconds() + " s)");   // checks/desk_resume.py reads it
                }
                DeskBlank.DisplayOn = on;
            } catch (Exception ex) { Fault("display state", ex); }
        }
        if (m.Msg == 0x00FF) {  // WM_INPUT
            // Each part named (Stall): one of these held the thread 49 s on 2026-12-10 22:50,
            // before the first report reached OnPadReport, and nothing said which.
            try {
                Stall.Enter("the controller's input: reading its size from Windows");
                uint hdr = (uint)(8 + 2 * IntPtr.Size), size = 0;
                N.GetRawInputData(m.LParam, 0x10000003, IntPtr.Zero, ref size, hdr);
                if (size > hdr + 8) {
                    IntPtr buf = Marshal.AllocHGlobal((int)size);
                    try {
                        Stall.Enter("the controller's input: reading " + size + " bytes from Windows");
                        bool read = N.GetRawInputData(m.LParam, 0x10000003, buf, ref size, hdr) == size;
                        // A hand on the mouse: no device means a program sent it (Steam Input, say).
                        if (read && Marshal.ReadInt32(buf) == 0 /*RIM_TYPEMOUSE*/ && Marshal.ReadIntPtr(buf, 8) != IntPtr.Zero) {
                            lastMouse = DateTime.Now; if (cursorLent) KeepMouseOnDesk();
                        }
                        if (read && Marshal.ReadInt32(buf) == 2 /*RIM_TYPEHID*/) {
                            int each = Marshal.ReadInt32(buf, (int)hdr), count = Marshal.ReadInt32(buf, (int)hdr + 4);
                            for (int i = 0; i < count && each > 0; i++) {
                                var rep = new byte[each];
                                Marshal.Copy(IntPtr.Add(buf, (int)hdr + 8 + i * each), rep, 0, each);
                                Stall.Enter("the controller's report " + (i + 1) + " of " + count + " (id 0x" + rep[0].ToString("X2") + ", " + each + " bytes)");
                                OnPadReport(rep);
                            }
                        }
                    } finally { Marshal.FreeHGlobal(buf); }
                }
            } catch (Exception ex) { Fault("raw input", ex); }
            Stall.Enter("the controller's input: Windows' default handling");
        }
        base.WndProc(ref m);
        } finally { Stall.Leave(was); }
    }
    // What closed the helper, for its last log line. The health check takes ExitChosen as the
    // person's own choice (HELPER_EXIT in tvshell/health.py), so nothing else may log it: a
    // WM_CLOSE from another program has the same CloseReason as the menu's Close().
    const string ExitChosen = "Exit from the tray menu";
    bool exitChosen = false;
    static string ClosedBy(CloseReason reason, bool chosen) {
        if (reason == CloseReason.WindowsShutDown) return "Windows is ending the session";
        return chosen ? ExitChosen : "not from the tray menu: " + reason;
    }
    // `TvShell.exe closed-by <CloseReason> <menu|other>`: prints what the log would say. Exits
    // 254 on bad arguments.
    public static int ClosedByCli(string[] args) {
        CloseReason reason;
        if (args.Length != 3 || !Enum.TryParse(args[1], out reason) || (args[2] != "menu" && args[2] != "other")) return 254;
        Console.WriteLine(ClosedBy(reason, args[2] == "menu"));
        return 0;
    }
    protected override void OnFormClosed(FormClosedEventArgs e) {
        N.UnregisterHotKey(Handle, HOTKEY);
        if (keyHook != IntPtr.Zero) N.UnhookWindowsHookEx(keyHook);
        if (fgHook != IntPtr.Zero) N.UnhookWinEvent(fgHook);
        // SystemEvents are static: a handler left on them outlives the form.
        Microsoft.Win32.SystemEvents.DisplaySettingsChanged -= OnDisplays;
        Microsoft.Win32.SystemEvents.PowerModeChanged -= OnPower;
        Microsoft.Win32.SystemEvents.SessionSwitch -= OnSession;
        Cfg.Log("helper closing (" + ClosedBy(e.CloseReason, exitChosen) + ")");
        Trace.Flush(2000);
        if (DeskBlank.Stage != DeskBlank.StageNone) { DeskBlank.Power(DeskBlank.Stage == DeskBlank.StageEarly, DeskBlank.PowerOn); DeskBlank.Stage = DeskBlank.StageNone; }   // never leave the desk dark behind us
        var all = new N.RECT { L = -32000, T = -32000, R = 32000, B = 32000 }; N.ClipCursor(ref all);
        tray.Visible = false; tray.Dispose();
        if (soundTray != null) { soundTray.Visible = false; soundTray.Dispose(); }
        base.OnFormClosed(e);
        Application.Exit();
    }

    static Screen Tv() { return TvDisplay.Find(); }
    // Where desk things are placed (the game moved to the desk, a stray window, the tray's cue):
    // the primary display. What counts as the desk is wider: DeskArea.
    static Screen Desk() { return Screen.PrimaryScreen; }

    // `why`: what asked, in the log, since three things move the game and "game screen -> desk"
    // alone left 2026-12-09 22:22 unexplained.
    void SetTarget(string t, bool activate, string why) {
        gameScreen = t;
        miTv.Checked = t == "tv"; miDesk.Checked = t == "desk";
        Cfg.Log("game screen -> " + t + " (" + why + ")");
        var h = GameWindow();
        if (h != IntPtr.Zero) MoveGame(h, activate);
    }

    static IntPtr KodiWindow() {
        var pids = new HashSet<uint>(Process.GetProcessesByName("kodi").Select(p => (uint)p.Id));
        if (pids.Count == 0) return IntPtr.Zero;
        var w = N.WindowsOf(pids.Contains, t => t == "Kodi");
        return w.Count > 0 ? w[0] : IntPtr.Zero;
    }

    // Kodi, else the BackWhenTV app, else the first web app (YouTube) that has a window.
    static IntPtr TvAppWindow() {
        var k = KodiWindow(); if (k != IntPtr.Zero) return k;
        var bw = BackWhenApp.Window(); if (bw != IntPtr.Zero) return bw;
        foreach (var a in WebApp.All) { var w = a.Window(); if (w != IntPtr.Zero) return w; }
        return IntPtr.Zero;
    }

    // Ordinary desk windows found on the TV go back to the desk (see TvSeat). Only top-level
    // app windows with a title bar: no tool windows, popups owned by another window (they follow
    // their owner), cloaked windows or the taskbar. A window Windows will not let us move (an
    // elevated one), or one that keeps going back, is left alone after a few tries.
    readonly Dictionary<IntPtr, int> deskMoves = new Dictionary<IntPtr, int>();
    void SendDeskWindowsHome(Screen tv) {
        if (!keepDeskOffTv) return;
        uint me = (uint)Process.GetCurrentProcess().Id;
        var desk = Desk().WorkingArea;
        var names = new Dictionary<uint, string>();
        var stray = new List<IntPtr>();
        N.EnumWindows((h, l) => {
            if (!N.IsWindowVisible(h) || N.IsIconic(h) || N.GetWindow(h, 4 /*GW_OWNER*/) != IntPtr.Zero) return true;
            int style = N.GetWindowLong(h, -16), ex = N.GetWindowLong(h, -20);
            if ((style & 0x00C00000 /*WS_CAPTION*/) != 0x00C00000 || (ex & 0x80 /*WS_EX_TOOLWINDOW*/) != 0) return true;
            var r = N.Rect(h);
            if (!tv.Bounds.Contains(new Point(r.X + r.Width / 2, r.Y + r.Height / 2))) return true;
            uint pid; N.GetWindowThreadProcessId(h, out pid);
            if (pid == me || N.IsCloaked(h)) return true;
            var cls = N.ClassOf(h);
            if (cls == "Shell_SecondaryTrayWnd" || cls == "Shell_TrayWnd" || cls == "Progman" || cls == "WorkerW") return true;
            string name;
            if (!names.TryGetValue(pid, out name)) {
                try { name = Process.GetProcessById((int)pid).ProcessName; } catch { name = ""; }
                names[pid] = name;
            }
            // A web app's browser by its own command line, not its PID file: the launcher writes
            // that file only once the window is already up.
            bool yt = string.Equals(name, "chrome", StringComparison.OrdinalIgnoreCase) && WebAppLauncher.IsAnyBrowser((int)pid);
            if (!TvSeat.BelongsOnTv(name, yt, Game.Process, Game.LauncherProcess)) stray.Add(h);
            return true;
        }, IntPtr.Zero);
        foreach (var dead in deskMoves.Keys.Where(h => !N.IsWindow(h)).ToList()) deskMoves.Remove(dead);
        foreach (var h in stray) {
            int tries; deskMoves.TryGetValue(h, out tries);
            if (tries >= 3) continue;
            // The moves below wait for the window's thread: a busy one is asked again next tick,
            // with no try counted (N.Raise says why).
            if (!N.Answers(h, 250)) continue;
            deskMoves[h] = ++tries;
            var sb = new StringBuilder(256); N.GetWindowText(h, sb, 256);
            uint pid; N.GetWindowThreadProcessId(h, out pid);
            var what = names[pid] + " '" + sb + "'";
            // A maximized window stays on its monitor, so un-maximize, move, maximize again. Both
            // ShowWindow calls activate it; focus goes back to where it was, so the move never
            // takes the controller's window away from the TV.
            var fg = N.GetForegroundWindow();
            bool max = N.IsZoomed(h);
            if (max) N.ShowWindow(h, 9 /*SW_RESTORE*/);
            var to = TvSeat.DeskRect(N.Rect(h), tv.Bounds, desk);
            bool ok = N.SetWindowPos(h, IntPtr.Zero, to.X, to.Y, to.Width, to.Height, N.SWP_NOZORDER | N.SWP_NOACTIVATE);
            if (max) N.ShowWindow(h, 3 /*SW_MAXIMIZE*/);
            if (fg != h && fg != IntPtr.Zero && N.GetForegroundWindow() != fg) N.Focus(fg);
            var now = N.Rect(h);
            ok = ok && !tv.Bounds.Contains(new Point(now.X + now.Width / 2, now.Y + now.Height / 2));
            if (ok) Cfg.Log("desk window on the TV -> moved to the desk: " + what);
            else Cfg.Log("desk window on the TV -> Windows refused the move (an elevated window?): " + what);
            if (tries == 3) Cfg.Log("desk window keeps returning to the TV -> left there: " + what);
        }
    }

    // On any desk display, not only the primary one (DeskArea).
    static bool FocusIsOnDesk() {
        var r = N.Rect(N.GetForegroundWindow());
        return DeskArea.Holds(new Point(r.X + r.Width / 2, r.Y + r.Height / 2));
    }

    // Apps that live on the TV (Kodi, BackWhenTV's app, the web apps): keep them there, focus them when
    // they start, never let Big Picture cover them, and bring Big Picture back when they close.
    // Proc is held from the moment its window appears, so its exit code can be read once it is
    // gone: that is what tells a crash from a close. CrashLog is the app's own log, kept on a crash;
    // ExitedLine is the last line the app logs once it has finished shutting down.
    // StopVideoWhenCovered: see KeepTvApp; CoveredSince and StopChecking are its state.
    class TvApp {
        public string Name, CrashLog, ExitedLine, CoveredLine; public Func<IntPtr> Find; public bool Borderless, StopVideoWhenCovered;
        public bool Running, FocusPending, CoveredLogged; public Process Proc;
        public DateTime CoveredSince = DateTime.MinValue; public volatile bool StopChecking;
        // When its window went, and whether the game had focus then: a crashed Kodi is restarted
        // by its launcher within seconds, and its new window takes focus by itself.
        public DateTime GoneAt = DateTime.MinValue; public bool GoneWithGameFocused;
    }
    static readonly TimeSpan RestartedWithin = TimeSpan.FromSeconds(90);
    static readonly TimeSpan CoveredVideoLimit = TimeSpan.FromSeconds(60);
    readonly List<TvApp> tvApps = new List<TvApp> {
        // Kodi runs windowed (its own monitor switching is unreliable): strip the border and make its
        // drawing area exactly cover the TV, so it renders full-screen there.
        // StopVideoWhenCovered is off by the owner's choice (2026-11-25): a programme playing behind
        // the game is listened to, and stopping it cut that off. Covered video can crash Kodi 21.3:
        // its launcher restarts it, and the crash is a WARN (CoveredLine), the cost the owner chose.
        // Setting it back to true restores the guard.
        new TvApp { Name = "Kodi", Find = KodiWindow, Borderless = true, StopVideoWhenCovered = false, CrashLog = Cfg.KodiLog, ExitedLine = Cfg.KodiExitedLine, CoveredLine = Cfg.KodiCoveredLine },
        // BackWhenTV's app opens borderless full-screen on the primary display: same treatment.
        new TvApp { Name = "BackWhenTV app", Find = BackWhenApp.Window, Borderless = true },
    }.Concat(WebApp.All.Select(a => new TvApp { Name = a.Name, Find = a.Window, Borderless = false })).ToList();

    // How a TV app's window went away, logged once. A crash is an ERROR, with the app's log kept.
    // Kodi takes up to ten seconds to end after its window goes, and can crash in them, so an app
    // still running is waited for off this timer's thread: without that its log was lost to its
    // next start and nobody could say whether the crash came after it had shut down.
    void TvAppGone(TvApp a) {
        var p = a.Proc; a.Proc = null;
        if (p == null) { Cfg.Log(a.Name + " closed (process unknown)"); return; }
        Action ended = () => {
            string how; int code;
            try { how = Cfg.ExitOf(p); code = p.ExitCode; }
            catch (Exception ex) { how = "exit code unknown: " + ex.Message; code = 0; }
            p.Dispose();
            var kind = AppExit.Judge(code, a.CrashLog, a.ExitedLine, a.CoveredLine);
            if (kind == AppExit.Kind.Closed) { Cfg.Log(a.Name + " closed (" + how + ")"); return; }
            var kept = a.CrashLog == null ? "" : Cfg.KeepCrashLog(a.Name.ToLowerInvariant(), a.CrashLog);
            if (kind == AppExit.Kind.CrashedAfterShutdown) {   // the app's defect: a WARN, not an ERROR
                Cfg.Warn(a.Name + " crashed after it finished shutting down (" + how + ")" + (kept != "" ? "; its log is kept at " + kept : ""));
                return;
            }
            if (kind == AppExit.Kind.CrashedCovered) {   // the app's defect, accepted by the owner: a WARN
                Cfg.Warn(a.Name + " crashed playing video it could not show behind another window (" + how + ")"
                    + (kept != "" ? "; its log is kept at " + kept : "") + "; the game " + (gamePid != -1 ? "was" : "was not") + " running");
                return;
            }
            Cfg.Error(a.Name + " crashed (" + how + ")" + (kept != "" ? "; its log is kept at " + kept : "")
                + "; the game " + (gamePid != -1 ? "was" : "was not") + " running");
        };
        try {
            if (!p.WaitForExit(2000)) {
                Cfg.Log(a.Name + " window gone, process " + p.Id + " still running");
                new Thread(() => { try { p.WaitForExit(); } catch { } ended(); }) { IsBackground = true }.Start();
                return;
            }
        } catch { }   // `ended` says what is not known
        ended();
    }
    // One TV app at a time, like a TV. A second one started from its tile closes the first:
    // left open, the first sits behind the second with its tile still "running", and the
    // controller (which goes to the first TV app it finds) never reaches the second. Apps
    // already open when the helper starts are left as they are.
    bool tvAppsSeen = false;
    // TV apps whose window was found not answering, traced once until it answers again (N.Raise).
    readonly HashSet<string> busyApps = new HashSet<string>();
    void KeepTvApps(Screen tv) {
        var started = new List<TvApp>();
        foreach (var a in tvApps) { Stall.Enter("the tick: keeping " + a.Name + " on the TV"); bool was = a.Running; KeepTvApp(a, tv); if (!was && a.Running) started.Add(a); }
        if (tvAppsSeen && started.Count == 1)
            foreach (var other in tvApps) {
                if (other == started[0] || !other.Running) continue;
                var h = other.Find();
                if (h == IntPtr.Zero) continue;
                N.PostMessage(h, 0x0010 /*WM_CLOSE*/, IntPtr.Zero, IntPtr.Zero);
                Cfg.Log(started[0].Name + " started -> closing " + other.Name + ", one TV app at a time");
            }
        tvAppsSeen = true;
        // Focus read again every tick, not only when it moves: a TV app's window takes focus as it
        // opens, before the tick above counts the app as running, so the hook saw "not a TV app"
        // and nothing moved focus again. On 2026-12-11 16:39 the BackWhenTV app was used for 40 s
        // with "TV app used last" false; a desk window then took focus, the next press handed the
        // TV to the game instead of the app in use, and the TV showed Big Picture (mark
        // 20261211-164039).
        var fg = N.GetForegroundWindow();
        if (fg != IntPtr.Zero) {
            uint fgPid; N.GetWindowThreadProcessId(fg, out fgPid);
            bool fgIsApp = tvApps.Any(a => a.Running && a.Proc != null && a.Proc.Id == (int)fgPid);
            tvAppUsedLast = PadFocus.UsedLast(fg == gameHwnd, fgIsApp, tvAppUsedLast);
        }
    }
    void KeepTvApp(TvApp a, Screen tv) {
        var h = a.Find();
        if (h == IntPtr.Zero) {
            if (a.Running) {
                a.Running = false;
                a.GoneAt = DateTime.Now;
                a.GoneWithGameFocused = gameHwnd != IntPtr.Zero && N.GetForegroundWindow() == gameHwnd;
                TvAppGone(a);
                // Not while the game runs: Steam hides Big Picture then, and reopening it would
                // cover the game. The game's own exit restarts it.
                if (Game.Playing().Length > 0) Cfg.Log(a.Name + " gone -> Big Picture left alone, the game is running");
                else if (TvAppWindow() == IntPtr.Zero) { bpRestart.Schedule(DateTime.Now); Cfg.Log(a.Name + " gone -> restarting Big Picture"); }
            }
            return;
        }
        bool foundAtStart = false;
        if (!a.Running) {
            a.Running = true; focusBpUntil = DateTime.MinValue; bpRestart.Drop();
            a.FocusPending = true;
            foundAtStart = !tvAppsSeen;
            uint pid; N.GetWindowThreadProcessId(h, out pid);
            try { a.Proc = Process.GetProcessById((int)pid); } catch { a.Proc = null; }
            bool held = Cfg.Hold(a.Proc);
            Cfg.Log(a.Name + " started (pid " + pid + (held ? "" : ", exit code will be unknown") + ")");
        }
        if (N.IsIconic(h)) N.ShowWindowAsync(h, 9);
        if (a.Borderless) {
            int style = N.GetWindowLong(h, -16);
            if ((style & 0x00CF0000) != 0 || N.ClientScreenRect(h) != tv.Bounds) {
                if (N.FitBorderless(h, tv.Bounds)) { busyApps.Remove(a.Name); Cfg.Log("placed " + a.Name + " on TV " + tv.Bounds); }
                else if (busyApps.Add(a.Name)) Trace.Write("tv", a.Name + " is not answering -> left as it is until it does");
            }
        } else {
            var r = N.Rect(h);
            if (!tv.Bounds.Contains(new Point(r.X + r.Width / 2, r.Y + r.Height / 2))) {
                if (N.Place(h, tv.Bounds, false)) Cfg.Log("moved " + a.Name + " to TV " + tv.Bounds);
            }
        }
        // Just started: put it in front once (Steam can leave Big Picture over it).
        if (a.FocusPending) {
            a.FocusPending = false;
            var mid = new N.POINT { X = tv.Bounds.X + tv.Bounds.Width / 2, Y = tv.Bounds.Y + tv.Bounds.Height / 2 };
            bool gameInFront = gameHwnd != IntPtr.Zero
                && (N.GetForegroundWindow() == gameHwnd || N.GetAncestor(N.WindowFromPoint(mid), 2) == gameHwnd);
            bool backFromGame = a.GoneWithGameFocused && DateTime.Now - a.GoneAt < RestartedWithin && gameHwnd != IntPtr.Zero;
            a.GoneWithGameFocused = false;
            switch (NewTvApp.Plan(foundAtStart, backFromGame, FocusIsOnDesk(), gameInFront)) {
                case NewTvApp.Act.BackToGame: {
                    // Regression (2026-11-29 12:09): Kodi crashed behind the game being played,
                    // its launcher restarted it, its new window took focus, and the helper then
                    // confirmed it. The game gets focus back and Kodi goes behind it.
                    if (!N.Raise(h, gameHwnd)) Trace.Write("tv", a.Name + " is not answering -> not put behind the game");
                    bool back = N.Focus(gameHwnd);
                    Cfg.Log(a.Name + " came back while the game was being played -> " + (back ? "focus back to the game, " + a.Name + " behind it"
                        : "could not focus the game (focus stays with " + Describe(N.GetForegroundWindow()) + ")"));
                    break;
                }
                case NewTvApp.Act.Focus:
                    if (N.Focus(h)) Cfg.Log("focused newly started " + a.Name);
                    else Cfg.Warn("Windows refused to focus newly started " + a.Name + " (focus stays with " + Describe(N.GetForegroundWindow()) + ")");
                    break;
                case NewTvApp.Act.LeaveFoundAtStart: Cfg.Log(a.Name + " was already open when the helper started -> focus left where it is"); break;
                case NewTvApp.Act.LeaveDesk: Cfg.Log(a.Name + " started while the desk has focus -> left unfocused"); break;
                case NewTvApp.Act.LeaveGame:
                    // Its first window can land on top without focus: the game would have the
                    // controller with Kodi drawn over it. Behind the game, without activating.
                    if (N.GetAncestor(N.WindowFromPoint(mid), 2) == h && !N.Raise(h, gameHwnd))
                        Trace.Write("tv", a.Name + " is not answering -> not put behind the game");
                    Cfg.Log(a.Name + " started while the game is in front on the TV -> left behind the game");
                    break;
            }
        }
        // Nothing (e.g. Big Picture) may sit on top of it on the TV - except Steam's menu while you use it,
        // and the game: a game on the TV is what the controller is for, and raising the app over
        // it left the app holding focus behind the game, where no press reached anything visible.
        // Raised without taking focus: this only runs while focus is on the desk, and taking it
        // would send the desk keyboard to the TV. The next controller press focuses it.
        var centre = new N.POINT { X = tv.Bounds.X + tv.Bounds.Width / 2, Y = tv.Bounds.Y + tv.Bounds.Height / 2 };
        var onTop = N.GetAncestor(N.WindowFromPoint(centre), 2);
        if (onTop != h && (onTop == IntPtr.Zero || onTop != gameHwnd) && !SteamInFront() && !FocusIsOnTv()) {
            if (!N.Raise(h, IntPtr.Zero)) {
                if (busyApps.Add(a.Name)) Trace.Write("tv", a.Name + " is covered and not answering -> raised once it answers");
            } else {
                busyApps.Remove(a.Name);
                bool raised = N.GetAncestor(N.WindowFromPoint(centre), 2) == h;
                if (raised || !a.CoveredLogged) Cfg.Log(a.Name + " was covered -> " + (raised ? "brought to front" : "stays covered until the controller is used"));
                a.CoveredLogged = !raised;
            }
        }
        // Kodi 21.3 playing video behind another window (the game, Big Picture) stops presenting
        // frames ("OutputPicture - timeout waiting for buffer" in its log) and minutes later crashes
        // in its video output. So video left covered for a minute is stopped; radio plays on. The
        // RPC runs off this timer's thread: it can wait seconds on a busy Kodi.
        if (a.StopVideoWhenCovered) {
            bool covered = N.GetAncestor(N.WindowFromPoint(centre), 2) != h;
            if (!covered) a.CoveredSince = DateTime.MinValue;
            else if (a.CoveredSince == DateTime.MinValue) a.CoveredSince = DateTime.Now;
            else if (DateTime.Now - a.CoveredSince >= CoveredVideoLimit && !a.StopChecking) {
                a.CoveredSince = DateTime.Now;   // still covered: checked again a minute later
                a.StopChecking = true;
                var app = a;
                ThreadPool.QueueUserWorkItem(_ => {
                    try {
                        if (KodiLauncher.StopVideo())
                            Cfg.Log(app.Name + " covered for " + (int)CoveredVideoLimit.TotalSeconds + " s while playing video -> stopped it, Kodi crashes rendering video it cannot show");
                    } catch (Exception ex) { Cfg.Warn("stopping covered " + app.Name + " video failed: " + ex.Message); }
                    finally { app.StopChecking = false; }
                });
            }
        }
    }

    static IntPtr GameWindow() {
        var pids = new HashSet<uint>(Game.Playing().Select(p => (uint)p.Id));
        if (pids.Count == 0) return IntPtr.Zero;
        var w = N.WindowsOf(pids.Contains, t => t.Length > 0);
        return w.Count > 0 ? w[0] : IntPtr.Zero;
    }

    void MoveGame(IntPtr h, bool activate) {
        var scr = gameScreen == "tv" ? Tv() : Desk();
        if (scr == null) return;
        // A Steam game in exclusive full screen stays where it is: moving it can end it (SteamGame).
        if (SteamGame.Is(gamePid) && N.Rect(h) != scr.Bounds && SteamGame.Exclusive(h)) {
            if (gameScreen == "tv") {
                Cfg.Warn("the game is in exclusive full screen on the desk and cannot be moved to the TV: set it to borderless window in its own settings");
                SetTarget("desk", false, "exclusive full screen");
            }
            return;
        }
        if (N.Rect(h) != scr.Bounds && N.Place(h, scr.Bounds, activate)) Cfg.Log("moved game to " + gameScreen + " " + scr.Bounds);
        else if (activate) N.SetForegroundWindow(h);
    }

    // Steam's window focused and black over the game or TV app -> focus that instead (BlankSteam).
    DateTime blankSince = DateTime.MinValue;
    void RetakeFromBlankSteam(Screen tv) {
        var game = GameWindow();
        bool onTv = game != IntPtr.Zero && gameScreen == "tv";
        IntPtr target = onTv ? game : TvAppWindow();
        string what = onTv ? "game" : "TV app";
        bool running = target != IntPtr.Zero;
        bool front = running && SteamInFront() && FocusIsOnTv();
        bool dark = front && BlankSteam.Dark(BlankSteam.Sample(tv.Bounds));
        if (!dark) { blankSince = DateTime.MinValue; return; }
        if (blankSince == DateTime.MinValue) blankSince = DateTime.Now;
        if (!BlankSteam.Plan(running, front, dark, (DateTime.Now - blankSince).TotalSeconds)) return;
        blankSince = DateTime.MinValue;
        if (N.Focus(target)) Cfg.Log("Steam's window was black over the " + what + " -> focused the " + what);
        else Cfg.Warn("Steam's window is black over the " + what + " -> Windows refused to focus the " + what);
    }

    void Tick() {
        // On 2026-12-22 a tick opened Big Picture 4.7 s into the shutdown.
        if (SessionEnd.Ending) return;
        // Each part names itself for the watchdog (Stall); the timer's handler puts its step back.
        Stall.Enter("the tick: the trace");
        // --- the trace (Trace) --- what the TV shows, each time it changes, with a screenshot
        // (one per two seconds at most); a mark asked for; and UDP ports (Ports). On its own,
        // like the desk below: recording must never stop the rest of the tick.
        try {
            var tvNow = Tv();
            if (tvNow == null) {
                if (tvTraced != "no TV") { tvTraced = "no TV"; Trace.Write("tv", "no TV display: " + DisplayList()); }
            } else {
                var view = TvView.Snapshot(tvNow.Bounds) + " | helper: game on " + gameScreen
                    + (gameHwnd != IntPtr.Zero ? ", game window 0x" + gameHwnd.ToInt64().ToString("X") : ", no game window")
                    + ", TV app used last " + tvAppUsedLast + ", desk keyboard back " + (lastKeyReturn == DateTime.MinValue ? "never" : lastKeyReturn.ToString("HH:mm:ss"));
                // The last field changes only when its own event happens, so a repeat is no change.
                if (view != tvTraced) {
                    tvTraced = view;
                    string shotNote = "";
                    if ((DateTime.Now - lastTvShot).TotalSeconds >= 2) {
                        lastTvShot = DateTime.Now;
                        var area = tvNow.Bounds; var shot = Shots.Name(Shots.Dir, "tv", DateTime.Now);
                        ThreadPool.QueueUserWorkItem(_ => Shots.Save(shot, area, Shots.Keep));
                        shotNote = " | shot " + Path.GetFileName(shot);
                    }
                    Trace.Write("tv", view + shotNote);
                }
            }
            if (markHeldSince != DateTime.MinValue && !markTaken && DateTime.Now - markHeldSince >= TimeSpan.FromSeconds(2)) {
                markTaken = true; markWanted = "Minus and Plus held on the controller";
            }
            if (markWanted != null) {
                var why = markWanted; markWanted = null;
                Trace.Write("mark", why);
                Trace.Flush(2000);   // the mark copies the trace's tail: the moment itself must be in it
                var dest = Mark.Now(Mark.Dir, Shots.Dir, Mark.ShotsKept, Mark.Tail, why,
                    new[] { Trace.Old, Trace.Current, Cfg.LogFile, Cfg.KodiLog }, tvNow == null ? Rectangle.Empty : tvNow.Bounds);
                Cfg.Error("problem marked on the TV (" + why + "): the screenshots and the last of the trace and logs are in " + dest);
                MarkFix.Start(dest);
                // The cue: a chime, and the banner where the person is - the TV for the
                // controller, the desk for the tray menu.
                if (!Cue.Sound(Cue.Chime)) Cfg.Warn("mark taken, but its chime could not play (" + Cue.Chime + ")");
                var cueOn = why.StartsWith("the tray menu", StringComparison.Ordinal) || tvNow == null ? Desk().Bounds : tvNow.Bounds;
                Cue.Show(cueOn, "Problem marked. The last few minutes are saved for the fix.", 4000);
            }
            if ((DateTime.Now - lastUdpCount).TotalSeconds >= 5) {
                lastUdpCount = DateTime.Now;
                var owners = Ports.UdpOwners();
                int total = owners.Values.Sum();
                // Traced on a change of 500 or more, and with the owners named while above 2000;
                // near exhaustion (16384 ports) once in the log, the trace has the rest.
                if (Math.Abs(total - udpTraced) >= 500 || (total >= 2000 && total != udpTraced)) { udpTraced = total; Trace.Write("udp", Ports.Describe(owners, 5)); }
                if (total >= 12000 && !udpWarned) { udpWarned = true; Cfg.Warn("UDP ports nearly exhausted, online games disconnect: " + Ports.Describe(owners, 5)); }
                else if (total < 8000) udpWarned = false;
            }
            TvWatch.Tick(() => KodiWindow() != IntPtr.Zero);
        } catch (Exception ex) { Fault("trace", ex); }

        Stall.Enter("the tick: the desk monitor's standby");
        // --- the desk monitor while the TV plays (DeskBlank) --- first, and on its own: a fault
        // here must not stop the rest of the tick, nor the rest of the tick stop a wake.
        try {
            int stage = DeskBlank.Stage;
            if (DeskBlank.Enabled || stage != DeskBlank.StageNone) {
                double idle = DeskBlank.IdleSeconds(), timeout = DeskBlank.Enabled ? DeskBlank.TimeoutSeconds() : 0;
                bool on = DeskBlank.DisplayOn, gameOnDesk = false;
                double sinceLit = (DateTime.Now - DeskBlank.LitAt).TotalSeconds;
                string media = null;
                // from Lead before the timeout, when the second desk monitor goes
                bool due = stage != DeskBlank.StageAll && on && timeout > 0 && Math.Min(idle, sinceLit) >= timeout - DeskBlank.Lead;
                bool hasEarly = due && DeskBlank.HasEarly();
                if (due && FocusIsOnDesk()) {
                    uint pid; N.GetWindowThreadProcessId(N.GetForegroundWindow(), out pid);
                    try { using (var p = Process.GetProcessById((int)pid)) { string path = ""; try { path = p.MainModule.FileName; } catch { } gameOnDesk = DeskBlank.IsGame(path, p.ProcessName, Game.Process); } } catch { }
                }
                // asked from before the timeout on, so a video is known by the time it is due
                var playing = DeskVideo.Tick(idle, timeout, on, stage == DeskBlank.StageAll);
                if (due && !gameOnDesk) media = playing;
                if (media != deskMediaLogged) {
                    if (media != null) Cfg.Log("desk idle, but " + media + " is playing on the desk -> desk monitors left on");
                    else if (due) Cfg.Log("nothing playing on the desk any more (" + deskMediaLogged + " was)");
                    deskMediaLogged = media;
                }
                var act = DeskBlank.Plan(idle, timeout, stage, on, gameOnDesk, media != null, hasEarly, sinceLit);
                // on a worker: a monitor waking from standby holds DDC/CI for seconds (DeskBlank.Begin)
                DeskBlank.Begin(act, stage, DeskBlank.TickPower, s => DeskBlank.Stage = s, s =>
                    DeskBlank.After(stage, s, DeskBlank.PowerEach, () => DeskBlank.Power(false, DeskBlank.PowerOn),
                        () => !DeskBlank.DisplayOn || DeskBlank.IdleSeconds() < 60, DeskBlank.AfterPause));
            } else DeskVideo.HoldDisplays(false);
        } catch (Exception ex) { Fault("desk blank", ex); }

        Stall.Enter("the tick: the primary display");
        DeskPrimary.Ensure();  // before anything is placed: the TV as primary display means "no TV"
        Stall.Enter("the tick: the TV's resolution");
        var tv = Tv();
        if (TvMode.Ensure(tv) == 2) tv = Tv();   // before anything is placed, on the TV's new bounds
        tvBounds = tv == null ? Rectangle.Empty : tv.Bounds;

        // --- the game ---
        Stall.Enter("the tick: the game");
        SteamGame.TvSize = tvBounds.Size;
        var procs = Game.Playing();
        if (procs.Length == 0) {
            // Big Picture often comes back black (and with the wrong controller layout) after a
            // game closes, so restart it a few seconds after the game exits - unless Kodi or
            // YouTube is open on the TV: Big Picture would come up over it, and its tile's
            // "Resume" cannot bring it back. That app's own close restarts Big Picture.
            if (gamePid != -1) {
                Cfg.Log("game process " + gamePid + " gone");
                if (TvAppWindow() == IntPtr.Zero) { bpRestart.Schedule(DateTime.Now); Cfg.Log("game closed -> restarting Big Picture"); }
                else Cfg.Log("game closed -> Big Picture left alone, a TV app is open");
            }
            gamePid = -1; gameHwnd = IntPtr.Zero;
            var due = bpRestart.Due(DateTime.Now);
            if (due == "close") Steam("close/bigpicture");
            else if (due == "open") {
                lastBpOpen = DateTime.Now; focusBpUntil = DateTime.Now.AddSeconds(15);
                Steam("open/bigpicture");
            }
        }
        else {
            var fi = new FileInfo(Cfg.ModeFile);
            if (procs[0].Id != gamePid) {
                if (bpRestart.Pending) { bpRestart.Drop(); Cfg.Log("game started -> pending Big Picture restart dropped"); }
                // New game session: use the launcher's choice if it is recent, else it was
                // started outside Steam, at the desk -> desk display.
                gamePid = procs[0].Id;
                // (Comparing to the process start time also keeps the right screen if this
                // helper is restarted mid-session.)
                string said = "";
                DateTime started = DateTime.Now;
                try { started = procs[0].StartTime; } catch { }
                if (fi.Exists && fi.LastWriteTime >= started.AddMinutes(-6)) said = File.ReadAllText(Cfg.ModeFile).Trim();
                modeFileSeen = fi.Exists ? fi.LastWriteTime : DateTime.MinValue;
                bool steamGame = SteamGame.Is(gamePid);
                SetTarget(SteamGame.StartScreen(steamGame, said), false, steamGame ? "a Steam game started" : "a new game session");
            } else if (fi.Exists && fi.LastWriteTime != modeFileSeen) {
                // Launched again from Steam/desktop while already running: just move it.
                modeFileSeen = fi.LastWriteTime;
                SetTarget(File.ReadAllText(Cfg.ModeFile).Trim(), true, "launched again");
            }
            var h = GameWindow();
            gameHwnd = h;
            if (h != IntPtr.Zero && !N.IsIconic(h)) MoveGame(h, false);
        }

        // --- Big Picture ---
        if (tv == null) return;
        Stall.Enter("the tick: a black Steam window");
        RetakeFromBlankSteam(tv);
        Stall.Enter("the tick: the TV apps");
        KeepTvApps(tv);
        Stall.Enter("the tick: desk windows on the TV");
        SendDeskWindowsHome(tv);
        Stall.Enter("the tick: Big Picture");
        var web = new HashSet<uint>(Process.GetProcessesByName("steamwebhelper").Select(p => (uint)p.Id));
        var bp = N.WindowsOf(web.Contains, t => t == "Steam Big Picture Mode");
        bool steamUp = Process.GetProcessesByName("steam").Length > 0;
        if (steamUp != steamSeen) { steamSeen = steamUp; Cfg.Log("Steam " + (steamUp ? "is running" : "is not running")); }
        if ((bp.Count > 0) != bpSeen) {
            bpSeen = bp.Count > 0;
            Cfg.Log("Big Picture window " + (bpSeen ? "present" : "gone") + (Game.Playing().Length > 0 ? " (game running)" : ""));
        }
        if (bp.Count > 0) {
            bpMissingSince = DateTime.MinValue;
            foreach (var h in bp)
                if (N.Rect(h) != tv.Bounds && N.Place(h, tv.Bounds, false)) Cfg.Log("moved Big Picture to TV " + tv.Bounds);
            bool tvAppRunning = TvAppWindow() != IntPtr.Zero || Game.Playing().Length > 0;
            if (tvAppRunning) focusBpUntil = DateTime.MinValue;   // never pull Big Picture over a running game/TV
            // Not while the desk has focus: the keyboard there would follow it to the TV.
            if (focusBpUntil > DateTime.Now && N.GetForegroundWindow() != bp[0] && !FocusIsOnDesk()) {
                focusBpUntil = DateTime.MinValue;
                if (N.Focus(bp[0])) Cfg.Log("focused restarted Big Picture");
                else Cfg.Warn("Windows refused to focus restarted Big Picture (focus stays with " + Describe(N.GetForegroundWindow()) + ")");
            }
        } else if (TvAppWindow() != IntPtr.Zero || Game.Playing().Length > 0) {
            // Steam hides Big Picture while a game runs - that's not "closed", so don't reopen it
            // (a reopened Big Picture would cover the game with a black screen).
            bpMissingSince = DateTime.MinValue;
        } else if (keepBp && steamUp) {
            if (bpMissingSince == DateTime.MinValue) bpMissingSince = DateTime.Now;
            if ((DateTime.Now - bpMissingSince).TotalSeconds > 10 && (DateTime.Now - lastBpOpen).TotalSeconds > 60) {
                lastBpOpen = DateTime.Now;
                Cfg.Log("Big Picture not open -> opening");
                Steam("open/bigpicture");
            }
        }
    }
    bool bpSeen = false, steamSeen = false;

    static void Steam(string command) {
        Cfg.Log("steam://" + command);
        try { Process.Start(new ProcessStartInfo("steam://" + command) { UseShellExecute = true }); }
        catch (Exception ex) { Cfg.Error("steam://" + command + " failed: " + ex.Message); }
    }
}
