---
description: What each part of the TV helper does and the incident or constraint behind it
paths:
  - helper/**
  - tvshell/**
  - checks/**
  - tests/**
---

# Rule: What the helper does, and why each part exists

`helper/TvShell.cs` is one exe in several modes — no argument is the tray helper, an
argument is a launcher a Steam tile runs. The non-obvious constraints:

- **The helper raises itself above normal priority** (`OwnPriority`). devkit's scheduled jobs
  run below normal (Task Scheduler priority 7), and the helper a deploy starts inherits
  that. With the game busy, Windows then gave it no CPU for seconds: on 2026-12-10 every
  thread in it froze for 5 to 49 s, in whatever step it was in, and the controller did
  nothing on the TV. At normal it still froze 15 s on 2026-12-12 with the game in front, so
  above normal; what it starts for a mark's fixer goes back to normal. A stall that names a
  different step each time is that, not one slow call; a stall line says what Windows had
  the held thread doing (ready and starved, waiting on what, running).
- **Windows cannot trim the helper's memory** (`WorkingSetFloor`, a hard 96 MB minimum
  working set). On 2026-12-11, at normal priority, the game loading took the PC to 1.3 GB
  free, Windows trimmed the helper to 17 MB, and both its threads froze up to 58 s on the
  disk. A stall's end line now says the page faults and CPU time the helper had meanwhile:
  many faults and little CPU is paging, no faults and no CPU is starvation.

- **A launcher must be the parent of what it starts.** Steam's controller translation
  (Steam Input) follows the process tree of the tile it launched, so the game goes
  through its store launcher *started by the TvShell launcher* (an already-running store
  launcher is closed first), and Kodi and Chrome are its children.
- **Steam only sends the controller to the focused window**, so a controller press
  focuses the app on the TV — but only when focus is on the desk display. Pulling focus
  between windows already on the TV fights Steam's own menu (Home button).
- **The TV and the desk are separate seats.** Windows has one focused window, so each
  side takes it back when its own input is used: a controller press focuses the TV, a
  physical key focuses the last desk window (a low-level keyboard hook holds that first
  key back so it never types on the TV), and the mouse is confined to the desk. The pointer
  the controller moves in the game's menus is that same Windows cursor (`GameCursor`): kept
  on the desk it slid along the second Dell's edge, unseen on the TV (2026-12-16), and left
  to the game whenever it had focus it was trapped there, both Dells out of the mouse's
  reach (2026-12-11). So the seat used last has it: the game on the TV once the
  controller is used and the mouse has been still for half a second (5 s stranded it on the
  Dell's edge again), the desk at any real mouse movement (raw input, which the game
  placing the cursor does not send), back where the mouse left it. Keys
  Steam Input injects for the controller never count. Nothing automatic (a TV app
  covered, Big Picture restarted) takes focus while the desk has it. Steam switches the
  controller's report format as focus moves, so a press is only ever read against the
  previous report of the same format; across formats, every focus change looked like one.
- **Any game Steam installed plays on the TV too** (`SteamGame`, `Game.Playing`), with no line
  in `game.cfg`: one started from Big Picture opened on the primary Dell and stayed there
  (2026-12-21). It is known by its exe's `steamapps/common` path and a window with no title bar
  at least the TV's size, so a game's own launcher stays on the desk, in the mouse's reach.
  Ctrl+Alt+T moves it as it does the configured game. A game in **exclusive** full screen picks
  its own display, and one restored from outside quit on the spot, so the helper leaves it with
  a WARN: set such a game to borderless window, at the TV's `mode=`, in its own settings.
- **One TV app at a time.** A TV app started from its tile closes the other one;
  otherwise the first hides the second and the controller never reaches it.
- **Steam counts a tile as running while anything it started is alive**, and then its
  "Resume" does nothing useful. So the game launcher closes its whole process tree when the
  game exits (`TileTree`), then the store launcher by name for any part it respawned: by name
  alone, a helper the store started under another name kept the tile running for hours, and
  it would not start again. Big Picture is not restarted over a TV app still open on the TV.
- **Where Home opens Steam's menu cannot be predicted, so the helper reads it.** It is not the
  focused app: with the game's tile started after Kodi's, the menu opened in the game behind
  Kodi, unseen. It is not always the newest tile either: once Live TV had been chosen in that
  menu, it opened in Kodi, and a helper that focused the game on that guess left the menu on
  screen with nothing reaching it. So after Home the helper watches Steam's
  `logs/webhelper.txt` for `gamepadoverlay_uid<overlay pid>-'SP Overlay': WasHidden 0`, takes
  the app that overlay serves from its `-pid` argument, and focuses that app's window on the TV
  (`SteamMenu.Follow`). While an overlay stays shown, Steam writes only its menu view's line,
  `MainMenu_uid<popup>` (or `QuickAccess_`), and the overlay that view belongs to is found by the
  `browser:` both were created in (`SteamMenu.MenuOverlays`): on 2026-12-11 the game's overlay stayed
  shown for twelve minutes after BackWhenTV was picked in its menu, and Home over BackWhenTV opened
  the menu in the game behind it, unseen. When Home writes nothing at all and Steam's UI is left
  open in the game (YouTube over the game, the same day), the game is focused: the menu is there.
- **Steam draws no menu in Tubi or YouTube; Home opens it in Big Picture, behind them**
  (`BigPictureMenu`): Chrome has no `gameoverlayui` process, and Steam logs that menu as shown only
  once Big Picture is uncovered. So Home let go over a TV app without an overlay brings Big Picture
  to the front, Ctrl+1 opens its menu if quick Homes left it closed, and Home or B closing the menu
  focuses the app again. A picks something and Big Picture stays; Home twice is then the way back.
  `webhelper.txt` holds many runs of Steam, each numbering its popups afresh, so only the last run's
  lines are read (`SteamMenu.ThisRun`): Big Picture's menu 24 was once taken for an old overlay's.
  Chrome runs without `CalculateNativeWinOcclusion`, or the page is told it is hidden.
- **Screenshot held and the right stick is Windows' volume** (`PadVolume`), whatever has focus, as
  `WM_APPCOMMAND` from the helper's own window: a volume key goes to the focused app, and Kodi keeps
  it. That stick then moves no focus. Every start takes Steam's screenshot off the button in its
  Switch Pro layouts (`ScreenshotButton`), keeping their size, which Steam checks; a game's layout
  with its keyboard there keeps it. Every deploy takes the right stick off Kodi's own volume
  (`tvshell/kodi_keymap.py`).
- **Steam's menu open in the game reaches the game wherever it is.** Ctrl+Alt+T (or the tray)
  moves the game between the TV and the desk, and the owner uses it. Moved to the desk with
  Steam's menu open in it, the menu stayed on the TV while every press went to Kodi: nothing on
  the couch could close it. So while Steam's log leaves the game's overlay shown
  (`SteamMenu.OpenFor`), a controller press focuses the game, on the desk too, and Home that opens
  the menu in a game on the desk focuses it there. Every "game screen ->" line says what moved it.
- **The game's Steam keyboard works only while the game's tile is the newest one running.**
  With Live TV's tile started after the game, every keyboard press after the first opened the
  keyboard and closed it at once; restarting the game with Kodi open fixed it. Steam decides
  that, so a TV app's tile started while the game's tile runs logs a WARN and says on the TV
  to restart the game (`TileOrder`). Start Kodi first, then the game.
- **Steam switches to the game by focusing the store launcher's window**, the first of the
  tile's process tree, on the desk, not the game's. A press that finds the store launcher
  focused within the last two seconds therefore goes to the game (`PadFocus.Pick`); handing
  it to the TV app used last kept Kodi in front with the game's menu open unseen behind it.
- **Steam hides Big Picture while a game runs**; that is not "closed". Reopening it then
  covers the game with a black screen. It often comes back black after the game exits, so
  the helper closes it 3 s after the exit and opens it 4 s later (`BpRestart`); a game or TV
  app started meanwhile drops both. A game started again within those 7 s once left the
  open pending, and the next exit opened, closed and opened Big Picture (2026-12-12).
- **Steam's window can end up focused and black over the game or TV app**: after its menu
  is closed, or when a second running tile ends. Its "Resume" does not bring the app
  back, and a controller press is never taken from a focused Steam window (that would
  fight the menu in use), so there was no way out from the couch. The helper reads the
  TV's pixels (`BlankSteam`): a Steam window showing only black for two seconds is not
  a menu in use, and focus goes back to what is running.
- **Kodi cannot be placed on a monitor reliably**, so it runs windowed and the helper
  strips the border and fits the client area to the TV.
- **Kodi plays on behind the game, and that can crash it.** Kodi 21.3 playing video behind
  another window (the game, Big Picture) stops presenting frames ("OutputPicture - timeout
  waiting for buffer") and sometimes crashes in its video output minutes later. The helper
  can stop covered video after a minute over JSON-RPC (`StopVideoWhenCovered`), but the
  owner turned that off for Kodi: a programme is listened to behind the game, and stopping
  it cut that off; do not turn the guard back on without asking. Such a crash, Kodi's log
  ending on "OutputPicture - timeout waiting for buffer" (`Cfg.KodiCoveredLine`), is
  restarted like any crash but logged as a WARN, and the health check records it as a note,
  not a finding: it is the accepted cost, and a fixer sent at it has nothing to fix.
- **A Kodi crash mid-programme restarts Kodi** (`KodiLauncher.ShouldRestart`). The launcher
  that started Kodi is its parent, so it restarts it (Steam Input keeps following it) and
  reopens what its tile opened, the last channel for Live TV (`ResumeChannel`: an open Kodi
  accepted is not resent for 45 s, since a second open cancels the add-on's resolve of the
  first, and resent every 6 s that left Live TV on Kodi's home screen). It waits 5 s first so the
  helper can copy the crash log aside, and gives up after three restarts in 15 minutes. A
  crash after Kodi's own last log line is a close and is not restarted. The crash is
  still an ERROR in the health check. A restarted Kodi, like any TV app the helper finds
  open when it starts (a deploy mid-game), never takes focus from the game (`NewTvApp`):
  one did, over a game played online. Live TV's own crash is in inputstream.adaptive 21.5.25,
  which SlyGuy uses for live HLS (Pluto TV, Samsung TV Plus, Plex Live) while
  `use_ia_hls_live` is on. **Keep it on** (every deploy stores it, `slyguy.REQUIRED`,
  `slyguy.ensure`): Kodi's own demuxer cannot play Pluto, whose audio is a separate rendition
  its ad breaks knock out of sync, so with it off every Pluto channel froze "caching" at 0 %.
  A crash restarts on the same channel; a frozen channel never does. Pluto still sticks
  sometimes on inputstream.adaptive too: an ad break leaves the audio clock minutes off, Kodi
  logs "large audio sync error" twenty times a second over one frozen frame (55 minutes on
  2026-12-08), and only reopening the channel clears it. So the Live TV launcher reads Kodi's
  log every second and, after 20 s of that, stops and reopens the channel (`KodiSync`). The open
  waits until Kodi has no player and is repeated until one plays: Kodi answers OK to an open sent
  while the stuck player is still closing and drops it, which left Live TV on Kodi's home screen. A
  WARN,
  at most once a minute and three times in 15 minutes, then an ERROR. A restarted Kodi's window takes focus by itself before
  the helper sees it, so the helper remembers whether the game had focus when Kodi's window
  went, and gives it back to the game, with Kodi behind it, when Kodi returns within 90 s.
- **The BackWhenTV app reads only the keyboard**, and Steam Input's keyboard bindings did
  not reach its web player's window either, so the helper turns controller presses into
  keys itself (`PadKeys`), only while the app has focus. Its tile keeps Steam's default
  (key-less) layout so no press lands twice. Tubi's page is the same, with
  Backspace as its back key (`WebApp.BackKey`). Tubi serves one page per make of TV, and the
  tile opens Vizio's: Android TV's browses the same but every film is a blank screen in Chrome,
  and a preview clip playing there is not a film playing.
- **Prime Video is Kodi's Amazon VOD add-on** (`plugin.video.amazon-test`, from Sandmann79's
  repository, not Amazon's): its website has no TV interface a controller could drive. The
  add-on is installed by hand, not by the deploy. Its 1.2.4 release predates Amazon's new
  sign-in, so 1.2.5 beta 3 was installed from the author's source on 2026-12-25, which also
  signs in by a QR code scanned with a phone.
- **What plays on Tubi and Prime Video goes to `tv-watch.log`, a line a minute** (`TvWatch`), the
  evidence of the `tubi-prime` check: never write to it by hand. Tubi plays while its player page
  makes sound, Prime Video while Kodi's position moves. Not by the picture: a Tubi film under DRM
  reads as black from the screen while it plays, so a black screenshot of one is no blank film.
- **Chrome hands off to a new browser process and exits**; the web-app launcher
  (`WebApp`, YouTube and Tubi) finds the real one by its profile path. Everywhere else the YouTube browser is also told
  apart from the person's own Chrome by that profile on its command line, never by
  `youtube.pid` alone: a killed launcher leaves the file behind and Windows reuses PIDs.
- **Only the TV's own windows stay on the TV.** When the displays come back in a
  different layout Windows moves open windows around, and an app that lands on the TV
  saves that position and reopens there, out of reach of the confined mouse. So any
  other titled top-level window found on the TV goes back to the desk (`TvSeat`); a
  tray toggle turns that off, and a window that refuses the move or keeps returning
  is left alone after three tries.

- **The desk monitors sleep when idle, even while the TV plays** (`DeskBlank`). A playing app holds
  "display required", so Windows' monitor timeout never fires. Who holds it cannot be read
  without admin (the execution state shows only the caller's own requests), so a hold is
  inferred: the timeout has passed by 30 s with no keyboard, mouse or controller input and
  Windows still reports the displays on. That time starts again when Windows lights the
  displays (`DeskBlank.LitAt`): its idle clock runs on through a sleep, and both Dells were
  ordered dark as the owner woke the PC (2026-12-20). **Media playing on the desk keeps it on** (the owner,
  2026-12-14): a desk video holds the displays exactly as Kodi does, so an active Windows audio
  session whose app has its main window on the desk stops the standby (`MediaOnDesk`; Chrome
  plays from a windowless child, so such a process stands for its parent). A muted
  video is seen by its picture (`DeskVideo`); one whose picture hardly moves is only heard. For
  either the helper holds the displays on itself, and media counts for 3 minutes after it was last
  seen or heard. Each such minute, lit or dark, goes to `desk-video.log`,
  the evidence of the `desk-media` check: never write to it by hand. Otherwise every desk monitor goes to DDC/CI standby and
  wakes at the next input; the display layout is never touched. Ahead of that, 30 s before
  the timeout (`Lead`), the desk monitors but the primary go to standby alone (stage `Early`):
  the second Dell, on the Intel output, stays lit when Windows switches the screens off. Media
  on the desk stops that standby too, and wakes the Dell if it starts after it. The
  early standby was host-scripts' `monitor-idle-off.ps1` until 2026-12-14, and two programs sending one
  monitor power commands raced: its wake reached nothing. **Never once Windows has switched
  the screens off:** a DDC "off" after Windows had cut the signal left the primary cycling its
  colour self-test (2026-12-11) and the second Dell showing the left half of its picture
  stretched (2026-12-14), each until its power button. A wake goes only to the monitors the
  stage put in standby, retried until they read back as on. The stage is on disk too
  (`desk-standby.txt`, `DeskBlank.TakeOver`): a deploy kills the helper, and the next one, not
  knowing of the standby, left the second Dell dark (2026-12-25). "desk monitor to standby" in the log
  means one monitor took it; `desk monitors after the standby:` (or `the wake:`) has each one's
  own state (`DeskBlank.After`). The DDC/CI calls run on a
  worker (`DeskBlank.Begin`): a wake from standby held the helper's thread 19.7 s on
  2026-12-13, and focus changes reached it 11 s late. **Open question:** once,
  the Dell U2412M left in standby for three hours reported itself on after the wake but
  showed no picture until its power button was pressed. Short reproductions all recovered,
  so the cause is unknown; if it recurs, replace standby with brightness 0 and a black
  window, which never changes the monitor's power state.

- **The speaker's sound switches share one tray icon** (`SoundLeveller`), a speaker whose click
  opens a list of checkboxes; the owner asked for that over an icon per switch. Today the
  list is one switch, the multiband compressor. The speaker's section (`speaker.CHAIN`) is the
  tone EQ and `Include: tvshell-multiband.txt`; on, that holds `speaker.MULTIBAND` (which each
  deploy writes to `tvshell-multiband.on.txt`), off a comment, and a deploy never turns it back
  on. No `.on.txt`, no icon. On Pluto the dialogue is muffled and the music bright, 16-17 dB
  apart at 1-8 kHz (2026-12-11), so single-band compressors, judging speech by its peaks
  and total energy, changed nothing the owner could hear although they passed on test
  tones; ReaXcomp pressing 1-8 kHz did. A broadband ReaComp leveller after it moved the gap by
  under a decibel either way and was removed (2026-12-12). Judge any change on the recorded
  Kodi audio.

- **Steam is closed before Windows closes programs** (`SessionEnd`). At a shutdown Windows closed
  Steam's web helper first and Steam started another mid-shutdown: an untitled window the owner had
  to click through. Windows closes programs one at a time by shutdown level, so the helper takes the
  highest (0x3FF) and holds its answer to `WM_ENDSESSION`, up to 20 s, until Steam is gone; the
  shutdown screen says "Closing Steam". **Start no process once the session is ending**: a
  `steam.exe` started then never reached Steam, and Windows fails such starts with an 0xC0000142
  box. So the helper writes `-shutdown` to Steam's `TempAppCmdLine` registry value and sets its
  event, as a second `steam.exe` does, and removes the value if Steam did not take it, or the next
  Steam would close as it starts. `Tick` does nothing while the session ends: it opened Big Picture
  4.7 s into the 2026-12-22 shutdown. `checks/steam-shutdown.toml` counts the owner's shutdowns.

It also re-applies two patches to third-party Kodi add-ons on every start, because an
add-on update overwrites them (`EnsureAddonPatches`): SlyGuy's bandwidth cap accepting
decimals, SlyGuy keeping the lowest stream when none is under the cap (unpatched, a cap
below the lowest stream kept every stream, so 0.5 under Pluto's lowest 0.7 lifted the cap),
and a browser User-Agent for CBC Radio, whose server stalls Python's default
one. A patch whose target code has changed logs an ERROR, since it then does nothing.
