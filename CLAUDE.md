# Tvshell

A TV media centre on a second display: Steam Big Picture runs full-screen on the TV,
the desk monitor stays an ordinary desktop, and a game controller drives the TV side.
Big Picture tiles launch Kodi (live TV, radio, CBC Gem, Prime Video), YouTube's and Tubi's TV
interfaces and, optionally, BackWhenTV's Windows app and one game. The app's tile appears once its portable
exe is in `backwhentv-app/` in the install directory; the repository does not download it.
BackWhenTV's web player was tried and dropped: it streams raw tape rips from the Internet
Archive that the archive serves slower than they play, so its channels never start. Its
tile is in `tiles.RETIRED_TILES`, which `steam_shortcuts` removes.

**The repository names no game.** The game is whatever the local `game.cfg` in the install
directory says (process, store launcher, launch arguments, tile name, icon); without that
file the game features are off. Keep it that way: no game, publisher or store name in
code, tests, docs or commit messages. Log lines and readings copied from this PC carry the
game's process name: write `thegame` in its place. Nothing checks this before a merge.

## Tech Stack

| Layer | Choice |
| --- | --- |
| The helper | C#, one file (`helper/TvShell.cs`), built by .NET Framework's `csc.exe` |
| Tooling | Python 3.12, standard library only (`tvshell/`) |
| Tests | pytest; the `ci_e2e` tier (`scripts/e2e.py --ci`, on a Windows runner) compiles and runs the helper |
| Lint | ruff, mypy |

## Two places: the source and the install

The repository is the **source**. What runs is installed outside it, in
`tiles.INSTALL_DIR` (`~/TvShell`): Windows startup (HKCU `Run` value `TvShell`), every
Steam tile and the desktop shortcut point at `~/TvShell/TvShell.exe`, so a checkout can
move or be deleted without breaking the TV. Every deploy writes that `Run` value
(`tvshell/startup.py`), and `verify` reports it missing or pointing elsewhere: it had only
ever been set by hand, it went, and a reboot left the TV with no helper and nothing saying
so. **Switched off in Windows' Startup apps is the owner's choice, never a fault**: then no
deploy starts a helper that is not running, and no check reports it. `python -m tvshell.deploy` builds the helper
from `helper/` and swaps it in; a launcher still running from the old exe (a game or
Kodi in progress) keeps running. A deploy from a branch puts back a helper without what
other branches merged, so devkit's scheduled job installs `origin/main`'s helper through
`scripts/deploy.py` within the half hour of a merge, idle PC or not, from a tree of its
own whatever branch the checkout is on; `scripts/e2e.py` installing it after its tests
is the fallback. Both leave a session's own deploy alone for `deploy.TRY_HOLD`, half an
hour: to try a branch on the TV for longer, deploy it again.

**The speaker's sound is the repository's too** (`tvshell/speaker.py`): the Bose Revolve
II's section of Equalizer APO's `config.txt` is `speaker.CHAIN`, and every deploy writes
it, with the multiband compressor the tray switches beside it (`SoundLeveller`, in
`.claude/rules/helper.md`). That
compressor is what brings dialogue and music close in level (`checks/speaker-levels.toml`);
hand edits had replaced the chain, and a limiter added in its place widened the gap. Change the chain there, never in `config.txt`.

The install directory also holds runtime state the helper owns: the YouTube Chrome
profile (`yt-profile/`), `steam-gameid.txt`, and its log under
`%LOCALAPPDATA%/TvShell/`.

**Which display is the TV** comes from `tv.cfg` there: `monitor=<EDID code>`, the
segment after `DISPLAY#` in the monitor's device path (the log prints every display's
path when the TV is not found). Without it the TV is the non-primary display only
when there are exactly two. No match means no TV, and the helper moves nothing. It
never guesses, because after a bad boot the driver can bring the displays up in a
different layout.

**The TV's resolution is kept at `mode=` in `tv.cfg`** (`TvMode`), e.g. `mode=1280x768`.
Windows keeps a layout for each set of monitors, and a new set starts from a mode Windows
picks: the second Dell (2026-12-10) made one with the plasma at 1024x768, which it shows
with the right side off the screen, while every window the helper placed fitted it. When
the TV is in another mode the helper sets it back, keeping the TV's edge against the desk,
through `ChangeDisplaySettingsEx` on the TV alone and then `SetDisplayConfig`, each read
back (`TvAloneFirst`). `SetDisplayConfig` re-applies every display's path: the drill doing
that at 06:30 on 2026-12-14, the desk asleep, was followed by the second Dell (the Intel
output) waking with the left half of its picture stretched, until it was power-cycled. It
goes first only when the TV is in a mode it does not list (852x480), which
`ChangeDisplaySettingsEx` refuses. Three times
in ten minutes and it leaves it with an ERROR. Without `mode=` it never touches the TV's
resolution. `verify` checks it, and its drill puts the TV in 1024x768 for real.

**The desk is the primary display, and the helper keeps it so** (`DeskPrimary`). The
plasma reports its own identity when it is on at boot and its adapter's when it is not,
Windows keeps a separate layout for each, and one of them had the TV as primary: taskbar
and sign-in on a screen nobody at the desk can see. When the display `tv.cfg` names is
the primary one of exactly two, the helper makes the other primary with the TV to its
right. That and the TV's `mode=` are the only display settings it changes, and this one
only then: with no `tv.cfg`, or any other number of displays, it leaves them alone. It uses `SetDisplayConfig`, because
`ChangeDisplaySettingsEx` refuses any change naming the TV while Windows has it in a
mode that is not in its mode list (852x480, the default it picked for the plasma).

**The desk is every display but the TV** (`DeskArea`): since 2026-12-10 there are two Dell
desk monitors beside the plasma. The mouse is confined to the rectangle around them all,
a window on either counts as on the desk, and the helper alone switches both to standby
(`DeskBlank`, in `.claude/rules/helper.md`). With no TV
found, only the primary display is the desk. Things placed on the desk (the game moved
there, a window sent off the TV) still go to the primary display. With three displays
`DeskPrimary` does nothing, so a boot that makes the TV primary is not undone.

## What the helper does, and why each part exists

**Read `.claude/rules/helper.md` before changing or diagnosing the helper**: focus, the
controller, Steam's menu, Kodi's crashes, the desk monitors' standby, the sound switches
and shutdown, each with the incident behind it. It loads by itself with a file under
`helper/`, `tvshell/`, `checks/` or `tests/`. A new constraint of the helper goes there,
not here: this file reached its 500-line limit on them.

## Logging and the runtime health check

The helper and every launcher write one shared log, `%LOCALAPPDATA%/TvShell/tvshell.log`,
rotated to `tvshell.old.log` at 4 MB. Each line is `time LEVEL role[pid] message`, and
the level is a contract: **ERROR means a defect someone has to fix**, WARN is worth
knowing, INFO is the story. Every focus change is logged with the process that took it,
so a "lost focus" has a culprit; every TV app's exit is logged with its exit code; a
crash is an ERROR, and Kodi's own log is copied to `crashes/` before its next start
overwrites it.

**The trace is the evidence behind the story** (`trace.log` beside it, 32 MB, rotated to
`trace.old.log`). Each line is written when something changes: what the controller holds
(`pad`, Home included), every press with what the helper decided and why (`press`, never
silent), every focus change with how late its event came (`focus`), what the TV shows
(`tv`: focus, the window on top, whether the picture is black, every window over the TV
front first), UDP endpoint owners (`udp`), and the keys Steam Input injects while the TV has
focus (`key`: a press with no key after it never reached the app). Presses and TV changes save a half-size
screenshot to `tv-shots/` (the newest 1500), and the trace line names the file. Look at
the screenshots: Steam's menu is drawn inside the window under it, so window data says
Kodi is on top while the TV shows Steam's menu. **Diagnose from the trace and the
screenshots before changing the helper**; a fix from tvshell.log alone is a guess.

**Marks.** Minus and Plus held together for two seconds on the controller, or "Mark a
problem on the TV now" in the tray, copies a screenshot, the last screenshots and the tails
of the trace, this log and Kodi's to `marks/<time>/`, which nothing prunes, and logs an
ERROR naming that folder. A taken mark plays Windows' `tada.wav` and shows a green banner
for four seconds (`Cue`): on the TV, or on the desk for the tray. Start a fix there. **A mark
starts its fixer itself, at once** (`MarkFix.Start`): `claude --bg --worktree mark-<time>` in the
tvshell checkout beside `$DEVKIT_DIR`, told the mark's folder. Waiting on devkit's fix pass left
two marks unfixed for 15 minutes on 2026-12-11, behind the pass's own harness work, and the owner
wants a mark fixed now. Only when that session cannot start does the mark fall back to devkit's
half-hourly fire (`e2e-pass.py run --due`), whose health check goes red on the ERROR. **A mark stays red
until a fixer resolves it**: the health check reports every mark of the last 24 hours with
no `marks/<time>/resolved.txt` as one `health::mark::helper/marks/<oldest open time>` finding,
whatever was deployed since (a deploy once cut a pending mark out of the window and no fixer
went). The id names a mark, not the class: devkit counts fixers per id, and one id for every
mark read each resolved mark's fixer as one that left the next mark red (`mark_finding`). A
fixer sent at it writes `resolved.txt` in each mark's folder it dealt with, saying what it
found and what it changed.

`tvshell/health.py` reads all of that, plus the Windows Application log's crash events,
and devkit runs it every half hour on this PC as `scripts/health.py` (the runtime health
contract in `.claude/rules/local-e2e.md`), right after its deploy, idle PC or not. Each
problem is a `FAILED health::<kind>::<where>` line: a crash (app, module, exception code),
an ERROR line (role and the message with its numbers taken out), Windows refusing most
focus changes, the helper not running (a note when the person chose Exit in its tray menu
since signing in). No time, count or pid is in the id, so forty of
one crash send one fixer. That is how a problem on the TV reaches the fix pass with
nobody reporting it; the `local` e2e tier no longer runs it, or each crash went twice.
A Kodi crash after Kodi's own last log line ("Exiting the application...") is a WARN and
a note in the artifact, not a crash: Kodi 21.3 corrupts its heap in its final teardown on
most exits, after saving everything, and only Kodi can fix that.
The evidence is in `logs/runtime-health.json`; `python -m tvshell.health` runs it by hand.
The window is the last 24 hours, cut at `DEVKIT_HEALTH_SINCE` (when devkit installed the
code it runs) when set, else at the installed helper's build time, so a deployed fix
clears what came before it. A PC that never ran the helper is healthy. Log an ERROR only for what a fixer should act on, or the
tier stays red over noise.

## Commands

```bash
python -m tvshell.deploy                    # build the helper, install it at once, test and check it meanwhile
python -m tvshell.deploy --no-drill         # the same without the display drill (someone is watching the TV)
python -m tvshell.verify                    # is the TV side right, right now? read-only; --drill adds the drill
python -m tvshell.steam_shortcuts --vdf <Steam userdata/<id>/config/shortcuts.vdf>   # Steam closed
python -m tvshell.kodi install <addon id>   # Kodi running; answers its prompts
python -m tvshell.slyguy set max_bandwidth 0.7   # Kodi closed
python scripts/health.py                    # the TV's last 24 h: crashes, errors, focus (devkit's half-hourly run)
python scripts/e2e.py                       # the local tier: the desk is primary, the TV is found
python scripts/e2e.py --ci                  # the CI tier: the helper compiles and its tests pass
```

**A deploy installs in seconds and then tests for minutes, in one call.** Run it with
`run_in_background`, not piped to `tail`, which holds every line back until the end. Then
end the turn: its notice comes with the tests' verdict and the check that the new helper
is installed and running, so never `sleep` and read `tvshell.log` for that. To use the new
helper sooner, `Monitor` the deploy's output file for `installed and restarted`, printed
before the tests end. If Claude Code stops the job "because the system is running low on
memory", the installed helper keeps running and only the verdict is lost: deploy again in
the foreground, with a timeout of 600000 ms, since a second background job is stopped too.

## Tooling

### Scripts and the vendored harness

Both are covered by **`.claude/rules/engineering.md`** — script conventions (pure
importable functions, stdlib-only hooks, tests in the same change), the failure-artifact
rule, and how the `.devkit.toml` seam works. That file is vendored from
[devkit](https://github.com/alexandrec90/devkit) and drift-gated, so it is the
authority; this file does not repeat it.

### VS Code tasks

- A task lives in the workspace file and dispatches through devkit's
  `devkit_project.py`, never in `.vscode/tasks.json`; that file's comment says why.
- A script a task runs starts as `python <script>` under the machine's `python`, not
  this project's `.venv`, with no console. It imports only the standard library until
  it has handed itself to the `.venv`, as `scripts/run-tests.py` does, and it cannot
  rely on Ctrl+C: a task that serves until stopped has to watch for its parent going.
- Use `"type": "process"` so VS Code monitors the process directly — that is what
  makes the spinner stop and the exit-code icon appear reliably.
- Set `"close": false` in `presentation` so the terminal stays open for review.
- **Wrap with `notify-wrap.py`** for the completion toast; never call `notify.py`
  from inside a script. Notifications are a task-layer concern only.
- Label convention: `"Domain: Title Case Action"`, and **every task carries a
  `detail`** — that is the second line in the quick-pick, and the only place a
  one-click action can state its cost or blast radius.

### Failure artifacts (fix from a file, not from the terminal)

Any task or script whose failures an agent is expected to act on must persist the
failure to a **parseable artifact file** under `logs/`. Never rely on streamed
terminal output — it scrolls away and buries the signal. Keep the terminal to a
status line plus the artifact path; put everything needed to diagnose in the file.
Write the artifact on failure too, not just success, and overwrite per run.

## Testing

**`.claude/rules/engineering.md`** is the authority: tests ship in the same commit,
every testable unit of logic is covered, regression test first, targeted runs locally
and full runs in CI.

Add this project's specifics *below* — fixtures, isolation rules, markers, what to mock
and where — but do not restate the policy above. It is vendored and drift-gated; a copy
here is a fork that will disagree with it the first time either is edited.

- **No test touches the real Steam, Kodi or Windows.** Kodi's sockets are faked with a
  local TCP/UDP server on port 0 (`tests/test_kodi.py`); Steam's file and SlyGuy's
  database live in `tmp_path`; process listing and `taskkill` are monkeypatched.
- **`local` marks what needs this PC**: the installed helper's read of the real displays.
  `addopts` deselects it; `scripts/e2e.py` runs it. The runtime health check is not a
  test: `scripts/health.py` runs it, and `tests/test_health*.py` test its logic on fakes.
- **`ci_e2e` marks what needs only Windows and `csc.exe`**: compiling the helper and every
  test that runs it, which a `windows-latest` runner has. `addopts` deselects it;
  `scripts/e2e.py --ci` runs it, in the `E2E` job of `.github/workflows/pr-gate.yml` on
  the default branch.
- **A helper decision is tested through a mode of the exe.** The decision is a pure
  static function (`TvDisplay.Pick`, `DeskPrimary.Plan`), a mode runs it from the command
  line (`pick-tv`, `plan-primary`), and a test passes cases to the built exe through the
  `exe` fixture and reads the exit code. `tests/conftest.py` marks every such test
  `helper` and `ci_e2e`.
- **No test holds a fix back; every deploy says what it broke.** The owner's rule: a
  fix goes onto the TV at once, and testing and repairing happen beside it. So
  `python -m tvshell.deploy` installs as soon as the helper compiles, with every
  `helper` test running against that binary in the background, and delivery is
  `direct` in `.devkit.toml` (merge first, checks after). Do not add a step that
  refuses an install or a merge on a red test. After the install the deploy runs
  `tvshell/verify.py` against the installed helper: it is running, the desk is the
  primary display, Windows starts it at sign-in, no ERROR since it started, and the **display drill**, which makes
  the TV primary for real and requires the running helper to restore the exact layout.
  A red is exit 1 with the new helper in place, and the next thing to fix. The `helper`
  job in `.github/workflows/pr-gate.yml` runs the same tests on a Windows runner for a
  pull request; on the default branch the `E2E` job runs them, with the rest of `ci_e2e`.
- **Every helper function has a test or is on a list that only shrinks.**
  `tests/test_helper_coverage.py` reads `helper/TvShell.cs` in the plain suite: each
  method and mode must be named in the `COVERS` tuple of a test module that runs the
  exe, or be in `tests/helper-untested.txt`, whose length is pinned in that test. A new
  function is never added to the list; it comes with a test. A `COVERS` entry is a
  claim the check cannot judge, so make it true.
- **A fix for something seen on the TV is not done until it has run against the real
  fault.** The pure tests for `DeskPrimary` were green while Windows refused the change
  on the actual plasma. Reproduce the fault on this PC, run the fix, and read the state
  back with something other than the code under test.
- **The helper's tests write to the real log** (`%LOCALAPPDATA%/TvShell/tvshell.log`):
  a mode run from a test logs as its mode name. Read `role[pid]` before taking a line
  for the TV's own.

## Guardrails

Baseline guardrails — including the instruction-file feedback loop (**never silently
work around a bad instruction**) — are in `.claude/rules/engineering.md`. Rules for
writing skills and rules themselves are in `.claude/rules/authoring.md`. Cross-reference
this project's own scoped rules here, one line each.

- `.claude/rules/helper.md`: what each part of the helper does, and why.
