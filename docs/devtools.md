# DevTools

How an agent drives the running game: start it, press actions, assert state, look, quit.

`DevTools` is an autoload from `addons/agent_devtools/`. The client is `tools/devtools.py`.
They talk through files in the game's `user://` folder: no socket, no server. Debug builds
only; never in a headless `--script` run.

## The loop

Start the game in the background, under a session name of your own: letters, digits, `_ - .`

Windows, in pwsh:

```powershell
$env:GODOT_AGENT_SESSION = "fix-lamp-1"
$game = Start-Process pwsh "-NoProfile -File tools/godot.ps1" -PassThru
$game.Id                                      # write it down: the one process you may stop
```

Linux, in bash (macOS: the same lines, not run):

```bash
export GODOT_AGENT_SESSION=fix-lamp-1
mkdir -p artifacts
pwsh ./tools/godot.ps1 > artifacts/game.log 2>&1 < /dev/null &
```

Linux without a display (an ssh session, a container): under Xvfb, in place of the last line.

```bash
xvfb-run -a pwsh ./tools/godot.ps1 > artifacts/game.log 2>&1 < /dev/null &
```

Then, on every system:

```sh
uv run python tools/devtools.py wait
uv run python tools/devtools.py input sequence <tests>/sequences/<name>.json
uv run python tools/devtools.py screenshot --filename lamp_lit.png
uv run python tools/devtools.py performance
uv run python tools/devtools.py input clear
uv run python tools/devtools.py quit
```

- `wait` polls until the game answers (60 s) and prints its pid. The last two lines always,
  also after a failure: `input clear` releases what a failed run left held, `quit` ends
  the game. Each waits 5 s for a game that is gone, as `ping` does.
- `pwsh ./tools/godot.ps1` blocks until the game exits. The launch lines return at once; an
  agent's own background mode works too.
- `wait` after every launch. Only the game makes its mailbox, when it starts: a `ping` sent
  before that exits 3 at once.
- `wait` exits 3 and the game was started: its output says why. On Linux that is
  `artifacts/game.log` (`ERROR: X11 Display is not available`, for one). `wait` cannot tell a
  game that died at start from one still starting, and runs its whole timeout.
- Linux: the redirects and `< /dev/null` let an ssh command or an agent's shell return while
  the game runs. A fresh clone has no `artifacts/`. `-a` is required: plain `xvfb-run` takes
  display 99 and fails with `xvfb-run: error: Xvfb failed to start` when it is taken.
- The game reads `GODOT_AGENT_SESSION` when it starts, so set it before the launch. A client
  takes it from the variable or from `--session <name>`. A new shell has neither: set one.
  Without one, `quit` reaches only a game whose session is unset or cleans to nothing (`.`),
  such as the owner's run from the editor, closes it and exits 0; with no such game it exits 3
  (`GODOT_AGENT_SESSION=unset`). Yours runs on. Before a `quit` from a new shell, check
  that `ping` prints the pid `wait` printed.
- One session, one game. Two games on one session answer each other's commands.
- Open every screenshot. Each capture that was written prints `Screenshot saved: <path>`: the
  `screenshot` command, and every `screenshot` step of a sequence. One that could not be
  written prints `Screenshot not written: <path>` and fails. Check: the right scene and state,
  nothing clipped or off screen, text readable, the change you made visible.
- A game with a session writes to `<user data>/screenshots/<session>/`: two sessions never
  overwrite each other's `smoke.png`. Without a session it is `<user data>/screenshots/`.
- A look worth keeping: copy the PNG to a baseline and compare later captures with
  `uv run python tools/visual_diff/compare.py <baseline> <capture> --output-dir <dir>`
  (exit 1 when they differ).
- `<tests>` is `tests.root` in `kit.json` (`test`). A sequence file may live anywhere; the
  kit keeps them in `<tests>/sequences/`.
- Scripts load at launch. After an edit: `quit`, start again.
- `quit` got no answer. Windows: `taskkill /T /F /PID <the id you wrote down>`; it takes the
  game with it. Linux: `kill <the pid wait printed>`, Godot's own; `xvfb-run` then removes its
  Xvfb. Never stop Godot by name. A game that never answered `wait`:
  [platforms.md](platforms.md#stopping-a-game).

The same launch in pwsh on Linux without a display. `$game` is `xvfb-run`, not Godot: its id
is not the pid `wait` prints.

```powershell
$env:GODOT_AGENT_SESSION = "fix-lamp-2"
New-Item -ItemType Directory -Force artifacts | Out-Null
$game = Start-Process xvfb-run -ArgumentList '-a','pwsh','-NoProfile','-File','tools/godot.ps1' -PassThru -RedirectStandardOutput artifacts/game.log -RedirectStandardError artifacts/game.err
```

With a display, in pwsh on Linux: the same line without `xvfb-run`. The two redirects stay.
The Windows line without them starts the game too, but the game then holds the shell's
output open, and a shell that is captured (an agent's tool, an ssh command) does not return
until the game quits.

```powershell
$game = Start-Process pwsh -ArgumentList '-NoProfile','-File','tools/godot.ps1' -PassThru -RedirectStandardOutput artifacts/game.log -RedirectStandardError artifacts/game.err
```

One capture without the client (starts, captures, quits; exit 0 or 1). Linux without a
display: `xvfb-run -a` in front.

```sh
pwsh ./tools/godot.ps1 --user-args --devtools-screenshot --devtools-screenshot-name=boot.png
```

A game started with `--headless` needs no display and answers every command but
`screenshot`: it renders no frames.

## Commands

`uv run python tools/devtools.py <command>`. `--help` on any of them.

| Command | Does |
|---|---|
| `wait [--timeout <s>]` | Polls until the game answers (60 s). Use after every launch |
| `ping` | One try: which game answers, its pid, session, Godot version, mutation on or off, user data folder, screenshot folder |
| `screenshot [--filename <name.png>]` | The viewport to the session's screenshot folder. Prints the path and the size. A bare file name only |
| `scene-tree [--depth <n>]` | The current scene's nodes as JSON (10 levels) |
| `get-state [--node <path>] [--properties <a,b>]` | A node's properties as JSON: its script variables and stored properties. No path: the scene root. `--properties` reads exactly those, also values the engine works out (`global_position`) and indexed ones (`position:x`); a name the node lacks fails the command |
| `performance` | FPS, frame times, draw calls, memory, object, node and orphan counts |
| `validate --scene res://<scene>.tscn [--strict]` | Loads and instantiates one scene. Warns when the game has logged errors |
| `validate-all [--strict]` | The same for every authored scene |
| `logs [--tail <n>] [--category <name>]` | The session's DevTools log, each row with its reason. Works without the game. Category `error`: what the engine logged, and the commands the game dropped. No row to show: one line on stderr says so, exit 0 |
| `input list [--all]` | The project's actions and their keys; which are held. `--all` adds `ui_*` |
| `input press <action> [--strength <0-1>]` | Holds an action until released |
| `input release <action>` | |
| `input tap <action> [--hold <s>] [--strength <0-1>]` | Press and release. At least one process frame and one physics tick |
| `input clear` | Releases everything simulated |
| `input sequence <file> [--timeout <s>]` | Runs a sequence file and waits for the verdict (60 s of real time). Prints the path of each screenshot it wrote |
| `call <name> [key=value ...] [--timeout <s>]` | Any command, such as one the game registered. Values are JSON when they parse |
| `capabilities [--require <a,b>]` | What this game and build support: each clock and feature, and why a missing one is off. `--require`: exit 1 unless every named one is on; an unknown name fails too |
| `snapshot [--read <node>:<a,b>]...` | Every clock, whether the tree is paused, the event cursor, the state the game registered, the properties asked for, and one digest of state and properties |
| `events [--after <n>] [--limit <n>]` | The game's own events after a cursor. Warns when older ones are gone |
| `input schedule <file> [--timeout <s>]` | Runs a tick schedule and waits for the verdict. Prints the digest of each checkpoint |
| `input cancel` | Ends the running schedule and releases everything simulated |
| `trace-start [--setup <file>] [--clock <c>] [--every <n>] [--fixture <command>]... [--read ...]...` | Starts recording the inputs DevTools sends, with a snapshot every `<n>` steps. The fixture commands run first |
| `trace-stop [--output <file>]` | Stops, and saves the trace under `artifacts/traces/`. `--output`: another file under `artifacts/`. A trace that cannot be saved is printed whole, and the command exits 2 |
| `quit [--exit-code <n>]` | Closes the game |
| `set-state --node <path> --property <name> --value <json>` | Refused unless `devtools/allow_mutation=true`. Prints the value read back; fails when the property kept its old one (read-only, or its setter refused) |
| `run-method --node <path> --method <name> [--args <json array>]` | Refused unless `devtools/allow_mutation=true`. Then it calls any method of any node; `DevTools` as the target is refused, which stops a slip and nothing else (Safety) |

Options for every command, before or after it: `--session <name>`, `--json` (the reply as
one JSON object). Before the command only: `--project <folder>`, the game of another project.
`.claude/settings.json` pre-approves `devtools.py <command> ...`, which cannot hold it.

Exit codes: 0 ok. 1 the game answered and the command failed (an assert, a missing node, a
refusal, a scene that does not validate, a screenshot that was not written). 2 bad usage:
arguments, an unreadable file, no `project.godot`, no user data folder, a mailbox this user
may not write. 3 no answer in time, or at once when no game has made the session's mailbox.
Results go to stdout, diagnostics to stderr.

Node paths are relative to the current scene (`.` is its root, `Hud/Status` a child) or
absolute (`/root/Main`). Prefer relative: Git Bash on Windows rewrites an argument that
starts with `/`.
A property may be indexed: `position:x`.

Several clients can use one session at once (two shells, a shell and the MCP server): every
command and every reply is a file of its own.

## Sequences

A JSON file of steps. Prefer one to a string of single commands: it repeats, it asserts, and a
failed step releases every held action. For the sample game:

```json
{
  "description": "Reset, walk to a lamp, light it",
  "steps": [
    {"type": "call", "action": "reset"},
    {"type": "tap", "action": "move_right"},
    {"type": "tap", "action": "move_right"},
    {"type": "hold", "action": "move_up", "seconds": 1.0,
     "until": {"node": ".", "property": "player_cell", "equals": {"x": 5, "y": 1}}},
    {"type": "tap", "action": "interact"},
    {"type": "assert", "node": ".", "property": "lit_count", "equals": 1},
    {"type": "wait", "seconds": 2.0,
     "until": {"node": "Hud/Status", "property": "text", "equals": "Lamps 1/3   Moves 3"}},
    {"type": "screenshot", "filename": "lamp_lit.png"}
  ]
}
```

| `type` | Fields | Does |
|---|---|---|
| `press` | `action`, `strength`? | Holds the action |
| `release` | `action` | |
| `tap` | `action`, `seconds`?, `strength`? | Press, wait, release. At least one process frame and one physics tick |
| `hold` | `action`, `seconds`, `strength`?, `until`? | Holds for `seconds`, or until the condition is true |
| `wait` | `seconds`, `until`? | Waits. With `until`: fails when it never came true |
| `assert` | `node`, `property`, one of `equals`, `ge`, `le` | Fails the sequence when false |
| `screenshot` | `filename`? | |
| `clear` | | Releases everything simulated |
| `call` | `action`, `args`? | Runs a DevTools command; fails the sequence when it fails |

- `until` is `{"node", "property", "equals" | "ge" | "le"}`. `equals` takes any JSON value,
  read as the property's type. `ge` and `le` take numbers.
- `seconds` is game time. `--timeout` is real time, 60 s unless given: a sequence that plays
  longer, such as a whole timed round, needs a larger one. Each step checks the deadline as it
  starts and each wait or tap stops at it: `timed out at step <n>`. A `call` running when it
  passes finishes first.
- Start with a `call` to a command of your game that resets it. The sequence then passes
  however the game was left. The sample: `test/sequences/smoke.json`.
- While the kit's tests are kept, its `pytest` gate plays `smoke.json` headless
  (`tools/tests/test_devtools_cli.py`): its one `screenshot` step comes last, and every step
  before it passes with no window. Captures of each beat go in a sequence of their own. It
  copies only `project.godot`, `main.tscn`, `icon.svg`, `icon.svg.import`, `scripts/` and
  `addons/agent_devtools/` (`tools/tests/_running_game.py`): a game that loads other files fails
  it however its capture is placed.
- Where the path is not what a sequence proves (a menu, a grid, a hand of cards), steps that
  walk to fixed places break when a seed changes the layout. Reach the target by meaning: a
  `call` step to a command of your own (`"action": "focus", "args": {"item": "<id>"}`), then
  a `tap` of `interact`. One sequence walks by input, to prove the keys, and asserts what its
  first input acts on after the reset. After a layout change, run every sequence again.
- Assert state, not pixels. A screenshot is for how it looks.
- A `call` step cannot start another sequence.
- A failure is one line and exit 1. Steps are counted from 0:
  `Failed: Sequence a5164a2d failed at step 1 of 3 (counted from 0): Assertion failed:
  .:lit_count is 0, expected 5`.
- There is no repeat: thirty moves are thirty `tap` lines.

## Steps, snapshots, traces

A sequence waits in game time: two runs of it need not press on the same physics step. When
the step matters (a jump on the last frame of a ledge, a hit and a pause in one tick), name
it.

```sh
uv run python tools/devtools.py capabilities
uv run python tools/devtools.py snapshot --read .:player_cell,lit_count
uv run python tools/devtools.py input schedule <tests>/sequences/<name>.schedule.json
uv run python tools/devtools.py trace-start --fixture reset --every 30
uv run python tools/devtools.py trace-stop
uv run python tools/verify.py replay --trace artifacts/traces/<name>.json
```

- Four clocks, never one for another: `physics_tick`, `active_tick` (stands still while the
  scene tree is paused), `process_frame`, and `game_tick` when the game registered its own.
  `snapshot` prints them all.
- A schedule sends each input for a named step and reads each checkpoint after a named
  step, inside the game: no poll of the mailbox can overshoot. Ticks count from 1 when it
  begins. The sample: `test/sequences/lamp.schedule.json`.
- A clock that stands still ends the schedule as `blocked`, with the reason: the tree is
  paused, or the game's clock stopped at a choice. It never waits in silence and never
  dismisses a menu. `"on_block": "wait"` waits instead, and reports `blocked` meanwhile.
- Any end but `passed` releases every held action. So does `input cancel`.
- `trace-start` to `trace-stop` records what you then do, and `verify.py replay` plays it
  again and names the first step at which the two runs part.
- No exact stepping: nothing holds the simulation at the end of a step until released.
  `capabilities --require exact_step` fails and says so.

Files, fields and what a replay promises:
[verification-tools.md](verification-tools.md#clocks).

## JSON values

`equals`, `--value`, `--args` and `key=value` take JSON. A value becomes the type of the
property or parameter it is headed for.

| Godot | JSON |
|---|---|
| `Vector2`, `Vector2i` | `{"x": 1, "y": 2}` or `[1, 2]` |
| `Vector3`, `Vector3i` | `{"x": 1, "y": 2, "z": 3}` or `[1, 2, 3]` |
| `Color` | `{"r": 1, "g": 0, "b": 0, "a": 1}`, `[1, 0, 0, 1]`, `"red"`, `"#ff0000"` |
| `Rect2`, `Transform2D`, `Basis` and other math types | `{"type": "Rect2", "args": [0, 0, 4, 4]}` |
| `StringName`, `NodePath` | A string |
| `Array[int]`, `Array[Vector2i]` | A list; each item is read as the element type |
| `Dictionary[String, bool]` | An object; keys may be `String`, `StringName`, `int`, `float` |
| Objects, callables | Shown as text; cannot be sent |

An untyped target gets floats: JSON has one number type. A collection of objects can only be
sent empty, and an `Array[YourClass]` parameter not at all.

## Make the game drivable

- Keep the state worth asserting as plain properties on named nodes, never a `_name` a script
  may rename. The sample's scene root has `player_cell`, `lit_count` and `paused`.
- Register a `reset` command, so a sequence starts from a known state.
- Register what the state is: `DevTools.register_snapshot(callable)`, a function that
  returns the rules state as a Dictionary, each entity under an id that stays the same from
  run to run. Looks (a tween, a pulse) stay out. The sample: `scripts/game/dev_commands.gd`.
- A game with pauses, menus or choices of its own counts its simulation steps and tells
  DevTools: `DevTools.register_clock(callable)`. A schedule on `game_tick` then knows when
  the game stands still. DevTools keeps no gameplay clock of its own.
- Say what the rules did: `DevTools.trace_event("lamp_lit", {"cell": cell})`. A replay
  compares those rows too. Rules stay pure: the node that calls the rule adds the event.
- Input arrives as `InputEventAction`: code that polls (`Input.is_action_just_pressed`) and
  code that handles events (`_unhandled_input`) both see it. Code that tests
  `event is InputEventKey` does not: test the action.
- Every screen needs an action that moves on from it, or a menu stops the sequence.
- A game that captures the mouse (`Input.MOUSE_MODE_CAPTURED`) takes the owner's pointer
  while an agent drives it: give it a launch flag of its own that skips the capture, read
  from `OS.get_cmdline_user_args()`, and start agent runs with it.
- A run nobody listens to needs no sound: `--audio-driver Dummy` in front of `--user-args`.
- An automated interaction counts when it checks that it hit what it aimed at (the door it
  opened is open). A command that sets the state up proves nothing about the player's path.

## Your own commands

```gdscript
func _ready() -> void:
	DevTools.register_handler("spawn", _on_devtools_spawn)


func _exit_tree() -> void:
	DevTools.unregister_handler("spawn", _on_devtools_spawn)


func _on_devtools_spawn(args: Dictionary) -> Dictionary:
	var kind: String = str(args.get("kind", "slime"))
	return {"success": true, "message": "Spawned %s" % kind, "data": {"at": position}}
```

`uv run python tools/devtools.py call spawn kind=slime count=2`

- The handler takes the arguments and returns `success`, `message` and `data`. It may `await`.
  Reply data is converted to JSON (a `Vector2` becomes `{"x", "y"}`).
- `register_handler` returns `false` in a release build and for a built-in name, so the call
  can stay in.
- A script may name the `DevTools` autoload; `tools/typecheck.ps1` checks it like any other.
  The sample game's `scripts/game/dev_commands.gd` looks it up
  (`get_node_or_null("/root/DevTools")`), so the game also runs with the plugin off.
- Also there: `DevTools.log_event(category, message, data)`, `DevTools.is_enabled()`,
  `await DevTools.execute(action, args)`, and `register_snapshot`, `register_clock` and
  `trace_event` (Make the game drivable). Each has an `unregister_` twin where it registers.

## Errors

A game in the background prints where an agent does not look. DevTools records what the
engine logs (script errors, `push_error`, scripts that do not compile):

- `wait`, `ping`, `validate` and `validate-all` warn on stderr with the count since the game
  started.
- `logs --category error` lists them. One error is logged three times at most, counted always.
- A reply lists the ones logged while its command ran, and the client prints them to stderr.
  That is a time window: one may belong to the game, not to the command.
- `run-method` fails when the method raised a script error.

## Scene validation

| Severity | Fails | Codes |
|---|---|---|
| error | Always | `file_not_found`, `load_failed`, `instantiate_failed`, `missing_script`, `script_not_compiled`, `script_not_attached`, `invalid_connection`, `engine_error` |
| warning | With `--strict` | `missing_texture`, `missing_mesh`, `missing_shader`, `missing_collision_shape`, `missing_resource`, `invalid_animation_path` |
| info | Never | `relative_nodepath`, `missing_audio` |

A warning is something a game may fill in from code, such as a sprite's texture. Validating a
scene runs the `_init` of its scripts, so `validate` takes `res://` scenes only.

A scene is valid when its own scripts attach. A script it only uses by `class_name` may not
compile and the scene still passes: that shows in the error count and in
`logs --category error`.

## Launch flags

After `--user-args` with `tools/godot.ps1`.

| Flag | Does |
|---|---|
| `--devtools-screenshot` | Captures after a delay, prints the path, quits. Exit 0 or 1. The file goes to the session's folder, as every capture does |
| `--devtools-screenshot-delay=<seconds>` | That delay (0.5) |
| `--devtools-screenshot-name=<name.png>` | That file's name |
| `--devtools-validate` | Validates every scene, prints each issue, quits. Exit 0 or 1 |
| `--devtools-validate-strict` | The same; warnings fail too |

`--devtools-validate` works headless, and needs the project folder: in an exported build it
finds no scene. A screenshot does not work headless: that run renders nothing and the flag
exits 1 with `DevTools: screenshot failed: Nothing to capture: this run renders no frames
(headless)`.

Both start the game, so the project needs a main scene: without one `tools/godot.ps1` starts
nothing and says `godot.ps1: no main scene: ...` (exit 1). Or name a scene in front:
`pwsh ./tools/godot.ps1 --headless res://<scene>.tscn --user-args --devtools-validate`.

## MCP

Optional. The CLI is enough for any agent that runs shell commands.

`tools/mcp/server.py` offers the same commands as MCP tools over stdio, standard library
only. Copy `tools/mcp/.mcp.json.example` to `.mcp.json` at the project root and set
`GODOT_AGENT_SESSION` in its `env` to the session of the game you start. Tools: `wait`,
`ping`, `screenshot` (returns the image), `scene_tree`, `get_state`, `set_state`, `run_method`,
`performance`, `validate_scene`, `validate_all_scenes`, `input_actions`, `input_press`,
`input_release`, `input_tap`, `input_clear`, `input_sequence` (steps inline),
`input_schedule` (the schedule inline), `input_schedule_cancel`, `capabilities`, `snapshot`,
`events`, `trace_start`, `trace_stop` (returns the trace), `call`, `logs`, `quit`. A failed
command, a silent game and a mailbox nobody made or may write come back as
a tool result with `isError`, with the CLI's text; the server keeps running. The example
file is the same on every system.

## Files

`<user data>` is where Godot keeps `user://`; `ping` prints it. `<name>` is `config/name`.

| System | `<user data>` |
|---|---|
| Windows | `%APPDATA%\Godot\app_userdata\<name>` |
| Linux | `$XDG_DATA_HOME/godot/app_userdata/<name>` when that is an absolute path, else `$HOME/.local/share/godot/app_userdata/<name>` |
| macOS (from Godot's source, not run) | `$HOME/Library/Application Support/Godot/app_userdata/<name>` |

The game and the client each work it out from those variables: start both in the same
environment. Without them the client says so in one line (exit 2), for one
`Error: APPDATA is not set, so the game's user data folder cannot be found. Run this in the
environment the game was started in.`

| Path | Holds |
|---|---|
| `<user data>/devtools/`, or `<user data>/devtools_<session>/` with a session | The mailbox |
| `.../commands/<id>.json` | A command, `{"action", "args"}`, written by the client. The game removes it once read |
| `.../results/<id>.json` | The reply, `{"action", "id", "success", "message", "data", "errors"?}`. The client removes it once read |
| `.../log.jsonl` | The DevTools log, one JSON row per line. Past 5 MB it is set aside as `log.1.jsonl` at the next start |
| `<user data>/screenshots/`, or `<user data>/screenshots/<session>/` with a session | The captures |
| `<user data>/logs/godot.log` | Godot's own log |

A client of your own: `<id>` is any name of letters, digits, `_` and `-`, at most 64, that no
other client uses. Write the command under another name and rename it into place. Never
create the mailbox: only the game does, and a command goes in only once it is there. The
game removes leftovers when it starts, and replies nobody collected after a minute. A game
that is starting can take the file away before the rename: write it again, as
`tools/devtools.py` does, up to five times.

Session names that differ in letter case only are two mailboxes on Linux, one on Windows.

## Safety

- Off in release builds. Do not ship a debug build that carries the addon to people you do
  not trust.
- The mailbox has no authentication. Anything that can write to the user data folder can drive
  a running debug game.
- `set-state` and `run-method` are refused unless `devtools/allow_mutation=true` in
  `project.godot`. That is a guard against accidents, not a security boundary: a command your
  game registers does whatever you wrote. The committed value stays `false`;
  `pwsh ./tools/doctor.ps1` warns when it is `true`. An agent never sets it.
- With it `true`, whoever can write the user data folder can run code in the game:
  `run-method` calls any method of any node. It refuses `DevTools` as the target, and that is
  not a boundary: a method of another node (`propagate_call` on the root) calls `DevTools`
  all the same, past the two checks of the next line.
- `validate` refuses a path outside `res://`. `screenshot` refuses a name with a folder in it.
- Exporting: put `addons/gdUnit4/*, test/*, tools/*, kit.json` in the preset's exclude filter
  (your test folder for `test`), or the build ships them. `addons/agent_devtools` stays:
  `project.godot` names its autoload, which does nothing in a release build.

## No answer

| Symptom | Look at |
|---|---|
| `No response: no game has run with GODOT_AGENT_SESSION='<s>' here: its mailbox would be <folder>, and that folder does not exist` (exit 3, at once) | No game ever started on that session in this environment: a mistyped session, other letters on Linux, another `APPDATA`, `XDG_DATA_HOME` or `HOME` than the game's. `wait` after a launch polls for the folder |
| `No response: no reply to '<action>' after <n>s` (exit 3) | The mailbox is there and no game reads it. Is the game running? Same session? A debug build? Not a headless `--script` run? `ping`, `quit` and `input clear` wait 5 s, the others 30 s or their `--timeout` |
| `wait`: `the game did not answer within <n>s ... If it was started, its output says why` | The game died at start or is still starting. Read `artifacts/game.log`. Linux without a display: `xvfb-run -a` |
| `godot.ps1: no display: DISPLAY and WAYLAND_DISPLAY are not set` | Linux, no display. `xvfb-run -a` in front, or `--headless` |
| `godot.ps1: no main scene: project.godot sets no application/run/main_scene` | The project has no game to start. Set a main scene in the editor, or name one: `pwsh ./tools/godot.ps1 res://<scene>.tscn` |
| `Error: cannot write the mailbox <folder>: Permission denied` (exit 2, at once) | The mailbox takes no new file: the game runs as another user, or an access rule forbids it. After the colon is the system's own reason: a full disk says so |
| `input tap` changes nothing | Code that reads keys, not actions. A wrong action name fails with `Unknown action: <name>. List them: devtools.py input list` |
| Old behaviour after an edit | The game was not restarted |
| `Nothing to capture: this run renders no frames (headless)` | Start the game without `--headless`; on Linux without a display, under `xvfb-run -a` |
| `Nothing to capture: the window is not drawing. It is minimized, or on macOS covered by another window, on another Space, or behind a locked screen` | The window draws no frame. Restore it; on macOS (from Godot's source, not run) uncover it, switch to its Space, unlock the screen |
| `Screenshot not written: <path>` | The folder cannot be written. In `--json` that step's row is `"status": "error"` |
| `--node /root/Main` is not found from Git Bash | The shell rewrote the path. Use a relative path, or PowerShell |
| The game cannot be reached at all | Run every other gate. Report the runtime check as not run, with the command and its output |
