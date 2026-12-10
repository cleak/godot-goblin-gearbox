# Changelog

## Unreleased

The kit is installed into a project. It holds no game, and a project no longer starts as a
copy of this repository.

- **No game at the root.** The repository's root is the kit's own workbench project: no main
  scene, no game script, and `test/` holds only `test/kit/`. The sample game left it:
  reference content biases what an agent builds. The two showcases stay on their branches,
  `showcase-2d` and `showcase-3d`.
- **The kit's test game.** The lamp game is a fixture for the kit's own tests,
  `tools/tests/fixtures/sample_game/`: hidden from Godot by a `.gdignore`, never installed.
  `verify.py run --full` has nothing to judge at the root; a kit test runs it on the fixture
  game, end to end.
- **install.ps1 -New.** `pwsh ./install.ps1 -New <folder> [-Title "<Title>"] [-DryRun]` makes
  an empty Godot 4.7 project (a minimal `project.godot`, an icon, no scene, no script) and
  installs the kit into it: the strict type check on, the default layers in
  `tools/ci/architecture_modules.json`, `git init` on `main` when git is found and the
  folder is in no repository. Then `pwsh ./tools/setup.ps1 -InstallGodot`,
  `pwsh ./tools/check.ps1`, the blanks of `AGENTS.md`, the first commit. `-Target <folder>`
  installs into a project you have and updates the kit, as before.
- **install.ps1 with no arguments** asks which of the two, then for the folder, and for a
  title when the project is new. With input redirected it prints the two forms and exits 1.
  The message for a folder with no `project.godot` names `-New`; it used to say to use the
  kit itself as the template.
- **AGENTS.md.** The project sections that described the sample game are blanks marked
  `(undecided)`: while one remains the game is undecided, agents ask the owner before they
  invent its design, and `tools/doctor.ps1` warns. A `(sample)` section in a project made
  from an older kit is read the same way.
- **Pages.** `README.md` presents the kit as something to install. The pages of `docs/`,
  which go into every project, describe no game: an example uses placeholders in angle
  brackets, or a line that no one game runs through. `docs/customizing-agents-md.md`
  explains `(undecided)`; `docs/tools.md` has `-New`. `CONTRIBUTING.md` says how the kit
  itself is developed.
- **Upgrading.** A game that began as a copy of the repository (kit 0.2 or older) keeps its
  path: once, the `install.ps1` of the kit version in its `VERSION`, then this one.

Verification, profile B1: a change is done when its behaviour, its regressions and its
evidence pass checks tied to the source tree they ran on. Godot 4.7.2, gdUnit4 6.2.2, as
before; no new dependency. `docs/verification.md`, `docs/verification-tools.md`,
`docs/verification-roles.md`.

- **verify.py.** `tools/verify.py run --full` runs the unweakened `check.ps1` once and, on
  top of it: every test function found was run and passed; the requirement registry
  (`spec/requirements.json`) holds, and no rule or test of the parent revision was dropped
  without a supersession; each new test failed on the parent revision by a failed assertion
  (a parse error is no red); the promised seeded properties ran inside their bounds; the
  controlled mutants (`<tests>/mutations/`) were killed, in a copy of the candidate; the
  scenarios passed in a rendered game with ordinary input, with a screenshot. As advice, it
  lists the gate settings, tools and instruction files the change touched: nothing fails on
  that, and an owner can make it decide in the profile. The report
  (`artifacts/verify/<run id>/report.json`) names the candidate commit, the SHA-256 of
  every input file, the Godot binary and the profile. `report` refuses it once the tree
  moved. Also `doctor`, `plan`, `red`, `mutate`, `replay`, `run --changed`. Exit 0 passed,
  1 failed, 2 usage, 3 could not be judged.
- **What is not measured says so.** Line and branch coverage and CRAP are `unsupported` in
  this profile, never a number. Complexity (`gdradon cc`) is advice, and a file the tool
  cannot read is unmeasured, not simple. Exact stepping is unsupported.
- **check.ps1 -Report**, **test.ps1 -ReportDirectory**, **test_shards.py --inventory** and
  **--case**: the run as JSON (per gate its command, exit code, result and log; per suite
  and test function what was found, chosen and run, and why). What is printed and the exit
  codes are as before.
- **DevTools.** `capabilities` (what this game and build support, and why not);
  `snapshot` (four named clocks, the state the game registered, one digest); `events` (the
  game's own events after a cursor, with the count of what a slow reader lost);
  `input schedule` (inputs for named simulation steps and checkpoints after named steps,
  read inside the game; a clock that stands still ends it as `blocked`, with the reason);
  `trace-start` and `trace-stop` (a recording `verify.py replay` plays again, naming the
  first step that differs). A game adds `DevTools.register_snapshot`, `register_clock` and
  `trace_event`. The same as MCP tools.
- **The kit's test game** carries the pattern: a registry, a property test, mutants, a tick
  schedule, and a snapshot of its rules state.
- **AGENTS.md.** A `Verified workflow (default)` section, and `Done (default)` asks for the
  verifier's report. Both are the owner's to confirm, as every `(default)` section is.
- **Slop.** `docs/slop.md`: everything that moves, glows, takes a colour or says something
  answers an event, a state the player must notice now, or a choice written down for this game
  (its fiction or reference). It gives the smells by area, each with a fix and an example. Two
  checks stand behind it. A gate, `slop` (`tools/check_slop.py`), fails only what a script can
  tell for certain: an emoji in a script or in text the game's data shows; filler, file paths
  and kit words in scene text, translations and the window title; template colours. The slop
  review does the rest: the diff, the captures and the gate's output are read against the page
  by the author, a compared capture or a fresh subagent, as its paths say, and each finding is
  settled by a fix or by naming its answer. Exceptions to the gate: a `# slop-ok: <reason>`
  mark, or a `path | rule | reason` line in the owner's `slop_allowlist.txt` under `tools/ci/`.
  The `new_game.ps1` examples name the game `<Title>`: the gate fails a window title of `My
  Game`. `.claude/settings.json` pre-approves the gate.
- **AGENTS.md.** Quality says the rule above in five lines and names `docs/slop.md`. The Kit
  part runs the slop review before Done, after the runtime loop on a player-visible change, so
  a project with its own Project part hears of it.
- **Feel and critique.** `docs/feel.md`: a cue answers an event, a state or a choice written
  down for this game, and is sized by its weight; UI is still at rest. `docs/critique.md`: the
  visual critic's slop pass; decoration is no fix for dull; new marks are read.
  `docs/assets.md`: a look anyone could have made.
- **Lessons from a UI-heavy game.** `docs/feel.md`: the spring sample steps in pieces of at most
  1/240 s, so one slow frame no longer throws it; pause holds every beat in flight; a view that
  only reports a result holds it for its payoff, and one the player acts on never lags; nothing
  that pops up or leaves covers the next read; each cue still shows with every scale at 0, and
  a scale's preview is no stronger than play; a font size taken from motion is clamped.
  `docs/slop.md`: among cues of like weight, the more frequent is quieter; no HUD loop all
  game; one notation for each quantity; a fix that moves or resizes something is captured again.
  `docs/critique.md`: new critics each round, the report as the critic's final message, and
  the rate at which input that ignores the screen wins. `docs/devtools.md` and
  `docs/gotchas.md`: a `quit` with no session, long sequences and `--timeout`, captures kept
  out of a sequence a headless run must pass, sequences that reach a target by meaning, one
  press acting on two scenes in a test, the 20-method limit on a suite, and two PowerShell
  traps.
- **Kit test.** `test/kit/devtools/test_devtools_state.gd` named the `Board` class of the
  sample game that kit 0.2 had at its root, so a project that replaced that game failed the
  type check on a kit test. It uses `GdUnitTestSuite`.
- **The kit's test game.** Its own palette, written down beside the colours in its
  `game.gd`: lamps at night, a flagstone floor, cold iron lamps, the lit lamp the one warm
  colour, the player the one bright blue. The night around the board is the clear colour in
  its `project.godot`. The old floor and lamp colours were flatuicolors.com swatches.

Screens, and process that fits the change: a page for menus and the HUD, and a review that
asks less of a small change.

- **UI.** `docs/ui.md`, for a screen the player reads or drives. It starts from the task in one
  line and the nearest screen's theme. A menu opens on the safe choice, is reached and left by
  the `ui_*` actions alone, wraps a one-row list, and takes `ui_cancel` (a submenu goes back,
  pause resumes, other menus ignore it); a key shared with play acts only as the `ui_*` action
  while it is open. A menu that opens by itself during play becomes whole on the first press and
  picks only after a settle; a retry that opens whole takes the first press. Each state that can
  happen is built and captured: no data, empty, longest, unavailable, working, failed, done, pad
  lost. Checked by `tap` steps and an asserted `focused_id`, gdUnit4 for keys and pads, contrast
  of 4.5:1; what no tool checks is reported. `docs/slop.md` adds a badge on a state that never
  changes, an icon beside every label, colour alone, text on busy art, a task constraint shown
  as a feature, and a button labelled `OK`. `docs/critique.md`: critics walk each screen by the
  `ui_*` actions and capture it empty and at its longest.
- **Proportionate process.** The slop review has three paths: nothing a player sees, hears or
  reads, or a string the owner gave word for word (the author reads the words); one size or
  position of a Control nothing animates (captures before and after, compared by
  `compare.py`); and the rest (the reviewer subagent). It runs before the last
  `verify.py run --full`. `AGENTS.md` asks for the `docs/feel.md` checklist only where
  something moves or sounds and the `docs/ui.md` checklist for a new screen, and says to stop
  and ask when a bug's test passes unfixed. The rules for a menu that opens by itself during
  play moved from `docs/feel.md` to `docs/ui.md`; restated rules became links; the hardest
  passages were rewritten. One new rule: a detail that sets the game's mood is cut only when no
  written fiction or reference names it and the owner agrees.

## 0.2.0

Fixes and lessons from using the kit since 0.1.0. Godot 4.7.2, gdUnit4 6.2.2, as before.

- **DevTools.** `get-state --properties a,b` (MCP: `properties`) reads exactly the named
  properties of a node, values the engine works out (`global_position`) and indexed ones
  (`position:x`) too; a name the node lacks fails the command. Without it the reply is as
  before. The client finds the user data folder of a project that names it per system
  (`config/custom_user_dir_name.windows`, `config/use_custom_user_dir.linux`), as Godot
  does, checked against a real Godot.
- **Project lint.** `lint_project.gd` fails an `ext_resource` outside the project (`C:/...`,
  `/home/...`, `user://`), which loads only on the machine that saved it; it used to read
  such a path as relative and report a file that does not exist. It also fails an autoload
  whose script or scene is gone.
- **Test lint.** `lint_tests.ps1` fails `await x.ready` after `add_child(x)` in the same
  function: the await never returns. Awaiting before the node is added stays allowed.
- **CI.** After `check.ps1` the workflow fails when `git status --porcelain` lists anything:
  a script's `.uid` the import wrote and nobody committed is green on one machine only.
- **File walks.** A link whose target is gone is no source file, in the Python, PowerShell
  and GDScript loaders alike: a gate no longer stops on it.
- **Exports.** `tools/godot.ps1` treats `++` like `--`: an `--export-*` after it is the game's
  argument and creates no folder.
- **The kit's own tests.** A test that takes a permission away is skipped, with the reason,
  where an access rule does not hold for this Windows user (backup and restore rights, as on
  GitHub's runners), as it is for root. One no longer depends on the order Linux lists a
  folder in.
- **Pages.** `docs/tools.md`: testing `@tool` scripts and editor plugins in a headless editor,
  counting physics frames, gdUnit4's exit codes 103 and 104, the CI step. `docs/devtools.md`:
  a launch flag that skips mouse capture, `--audio-driver Dummy`, interactions that check
  what they hit. `docs/gotchas.md`: the two new lint messages, and a Jolt setting that falls
  back to Godot Physics without a word. `docs/critique.md`: scored rounds. `AGENTS.md`: its
  Reference table sends `@tool` code to `docs/tools.md`.

## 0.1.0

The first public version. Godot 4.7 (4.7.2 pinned), standard build, GDScript, PowerShell 7,
Python 3.12 through uv.

**Systems.** Run and checked on Windows x86_64 (Windows 11) and Linux x86_64 (Ubuntu 24.04,
the game under Xvfb). Written and unit-tested for Linux arm64 and macOS, never run there.
PowerShell 7.0 or newer on Windows, 7.2 or newer on Linux and macOS. `docs/platforms.md`.
The full check on both: 1,232 pytest cases (64 skipped on Windows, 16 on Linux as another
system's) and 126 gdUnit4 cases, in 210 to 230 s on Windows and about 220 s on Linux.

- **One check.** `tools/check.ps1` runs fifteen gates and prints one table: BOM-less ASCII
  scripts, gdformat and gdlint, the engine's strict type check, uid and scene lint, shader
  lint, load-every-resource, instantiate-every-scene, test lint, ruff, the kit's own pytest
  suite, the layering check, typed ternaries, no wall-clock waits in tests, the `AGENTS.md`
  lint, gdUnit4. A gate that checked nothing is `skipped`, never `pass`. `-Changed` runs the
  tests the diff can affect and leaves the kit's own tests out; `-Fix` formats first. No gate
  needs a display. A gate over its time limit is killed with everything it started. The last
  line is the verdict, `check: PASSED: ...` or `check: FAILED (<gates>): ...`.
- **Setup.** `tools/setup.ps1`, `tools/doctor.ps1` (each problem with its fix, in the
  system's own words: winget, brew, a package manager), `tools/install_godot.ps1` (the pinned
  build for this machine, SHA-512 checked), `tools/new_game.ps1` (names the game;
  `-RemoveKitTests` deletes the kit's own tests). Godot is looked for only where you say:
  `GODOT_BIN`, `.tools/godot/`, `godot.search_roots`, `PATH`. In a linked git worktree the
  tools find the Godot the main worktree downloaded.
- **Runtime.** The `addons/agent_devtools` autoload and `tools/devtools.py`: screenshots,
  scene tree, node state, performance, input press and tap, sequences with asserts, scene
  validation, the engine's errors, your own commands. Plain files, no server. One mailbox and
  one screenshot folder per `GODOT_AGENT_SESSION`. Mutation is off unless the project turns it
  on. An MCP server is optional. On Linux without a display the game runs under
  `xvfb-run -a`; `tools/godot.ps1` says so in one line where a window cannot open.
- **Tests.** gdUnit4 6.2.2, vendored unmodified and pinned by hash. `tools/test_shards.py`:
  parallel processes, the suites a diff can affect, a machine-wide slot pool.
  `tools/test.ps1`: one process. Both run in a `user://` of their own, and both fail a suite
  that does not parse and a run without a test case.
- **Drop-in.** `install.ps1` puts the kit into an existing Godot 4.7 project and updates it
  later. It edits `project.godot` as text and never overwrites a file of yours. Starter files
  (`docs/`, `CLAUDE.md`, lint, Python and CI config) follow the kit until you change them.
  `tools/kit_manifest.json` records what it installed and every edit it made: enough to
  remove the kit by hand. `-StrictWarnings` sets the strict warnings in `project.godot`.
- **A quality bar.** A `Quality (default)` section in `AGENTS.md` and three pages behind it:
  `docs/feel.md` (the twelve principles of animation, juice, starting numbers, how to prove
  it), `docs/assets.md` (batches with review sheets and rules as code, fixing a look at its
  source) with `docs/provenance.md` to fill, `docs/critique.md` (read-only critics, evidence
  for every finding, rounds, design panels).
- **Configuration.** `kit.json`: the Godot pin with a SHA-512 per system, the gdUnit4 pin,
  which folders are your code, where tests live, `gdscript.strict`. No folder layout is
  assumed.
- **Godot script tools.** `lint_project.gd` (`--fix` repairs uids), `lint_shaders.gd`,
  `validate_all.gd`, `add_input_action.gd`, all on `tools/headless_tool.gd`, which exits 3
  when the tool itself broke. A path given to one never leaves the project.
- **For agents.** `AGENTS.md` with a Project part to edit and a Kit part that ships;
  `CLAUDE.md`, a Copilot pointer and Claude Code permissions that name each pre-approved
  command; `docs/`; a sample game with tests and an input sequence; a CI workflow that runs
  `setup.ps1` and `check.ps1` on `ubuntu-latest` and `windows-latest`.

Behaviour worth knowing:

- **Installer.** No file of the project is written in place: each is written beside its
  place as `.<name>.kit-new` and renamed when complete, so a killed run leaves every file
  whole and the next run finishes it. A rewritten file keeps its permission bits and is a new
  file: a hard link to the old one keeps the old content. `.gitignore` is written whole,
  your bytes first.
  On Windows a file another program holds open stops the run at that file. Ctrl+C while it
  writes is one line and exit 1; the same command finishes the job. `tests.root` of a
  new `kit.json` keeps your folder's spelling (`Tests`). On Linux a name that differs from
  the kit's in letter case only (`Tools/`) is refused; on Windows the kit goes into that
  folder and a note says to rename it, since the `agents-md` gate fails until then (`...
  is spelled Tools/check.ps1 in the project`). A game in a folder below its repository's
  root gets a note: GitHub and pre-commit read their files at the root only. A
  `project.godot` that cannot be read is refused with the system's reason.
- **DevTools client.** Only the game makes a session's mailbox. A command to a session no
  game has started exits 3 at once and writes nothing: `wait` after every launch.
  `Screenshot saved` is printed only for a file that was written. A mailbox this user may
  not write is one line, exit 2. A command written while a starting game empties its command
  folder is written again. `input clear` waits 5 s for a game that is gone, as `ping` and
  `quit` do. A window that draws nothing says why a capture failed: minimized, or on macOS
  covered or behind a locked screen.
- **No main scene.** `check.ps1` lists `scenes` as `skipped`, and `tools/godot.ps1` refuses
  a run of the game in one line, exit 1: Godot would say so in a dialog and wait for a
  click, with `--headless` too.
- **Test runner.** `GODOT_TEST_SLOT_DIR` must be an absolute path. Every slot file is opened
  when a run starts: a slot folder that cannot take them fails the run then, exit 2. On Linux
  and macOS the slot folder is `/tmp/godot_test_slots`, mode 1777, shared by every user.
  Ctrl+C (one line, exit 130), SIGTERM, SIGHUP and SIGQUIT stop a run cleanly; a second
  signal during the cleanup is ignored. On Linux a process a passing shard left running is
  ended and named; on Windows that shard runs into its timeout. Programs the runner starts
  on Linux and macOS carry `GODOT_PROCESS_GROUP` in their environment. The log of a shard
  that broke (a suite that does not parse) shows each Godot error once, without its
  backtrace; `--verbose` shows all of it.
- **Godot lookup.** Blanks around `GODOT_BIN` and `GODOT4_EXE` are not part of the path. On
  Linux and macOS a Godot this user may not execute is refused with the `chmod +x` line. An
  export preset is matched by its exact name. A main scene is read past a description that
  runs over several lines. Called from a session, `tools/godot.ps1` keeps Godot's output on
  the pipeline; under PowerShell before 7.3 a run with a double quote inside an argument, or
  an empty one, writes to the console only.
- **PowerShell.** `setup.ps1`, `install_godot.ps1` and `install.ps1` refuse 7.0 and 7.1 on
  Linux and macOS in one line. `check.ps1` starts its script gates with
  `DOTNET_MultiCoreJitNoProfileGather=1`: none rewrites PowerShell's startup profile, which
  two PowerShells ending at the same moment can leave mixed on Linux; the next `pwsh` then
  runs nothing and exits 0 (`docs/gotchas.md`). On Linux and macOS also with
  `DOTNET_EnableDiagnostics=0`: no debugger attaches to a gate. `doctor.ps1` looks for gdlint
  and gdformat only where this system's `uv sync` puts them, and on macOS warns about
  Apple's placeholder for git (not run).
- **CI.** The workflow starts `setup.ps1` and `check.ps1` from bash and passes a step on the
  script's last line (`setup: ready`, `check: PASSED`), not on exit 0. It uploads the logs of
  a cancelled job too, and keys the Godot cache by system and processor.
- **The kit's own tests.** A passing test's temp folder is removed when it ends; the
  folders of failed tests stay until a later run fails too.
- **Pages.** No command in a `sh` or `bash` block carries a `# comment`: a zsh somebody
  types into hands it over as arguments.

Not in it: C#, Godot versions other than 4.7, an uninstaller.
