# AGENTS.md

Godot 4.7 Standard (non-Mono), typed GDScript, PowerShell 7 (`pwsh`), Python 3.12 via `uv`.
Windows, Linux, macOS: `docs/platforms.md`.
Project is the owner's and overrides Kit.
An `(undecided)` section is a blank the owner fills: while one remains the game is undecided.
Ask the owner before inventing its design. No answer: the smallest reading, each choice reported.
A `(default)` section is a starting rule the owner has not confirmed.

# Project

## Mission (undecided)

Not decided. Ask the owner what the game is: what the player does, and what a first
playable shows. Write the answer here, in their words, and take the mark off the heading.

## Fixed decisions (undecided)

- Not decided: 2D or 3D, the renderer, the players, the input devices and their actions, the
  window sizes.
- Ask first: C#, GDExtension, a new addon, a new autoload.

## Layout (undecided)

A starting layout. Keep it or write the one this game uses, then take the mark off.

| Path | Holds | May name |
|---|---|---|
| `scripts/core/` | Rules: pure `RefCounted`, no nodes | nothing |
| `scripts/game/`, the scenes | Nodes: input, drawing, DevTools commands | core |
| `<tests>/unit/`, `<tests>/sequences/` | gdUnit4 suites; DevTools sequences (JSON) | any |
| `spec/`, `<tests>/property/`, `<tests>/mutations/` | Requirement map; properties; mutants | |
| `tools/`, `addons/`, `kit.json` | The kit and its config. `addons/gdUnit4/`: never edit | |

## Architecture (default)

- Rules are pure `RefCounted`: no nodes, signals or autoloads. Nodes read state, call rules.
- Randomness and time arrive as arguments: a seeded `RandomNumberGenerator`, a tick count.
- State worth asserting is a plain property of a named node: tests and sequences read it.
- Ids are explicit, never built from names or paths. Saved enums: append only.
- `assert` invariants, `push_error` bad setup. No silent fallback.

## Quality (default)

- What moves, glows, takes a colour or says something answers an event, a state the player
  must notice now, or a choice written down for this game. Generic is a defect: `docs/slop.md`.
- Motion gets the twelve principles and juice: `docs/feel.md`. It never changes game state,
  and the player can turn it down. No placeholder ships. Judging the game: `docs/critique.md`.
- Assets and a look that is off: `docs/assets.md`; each source in `docs/provenance.md`.

## Git (default)

- Commit and push only when asked. Never force-push.
- Keep changes that are not yours. No `git stash`: worktrees share it.

## Verified workflow (default)

- Read the current released task and `docs/verification.md`. Do not anticipate later tasks.
- Map each changed behavior to a requirement ID and an executable public check.
- For a new behavior or bug fix, record a behavioral failure before its implementation.
  A parse error, missing fixture, empty suite or tool crash is not the required red.
- Keep previously accepted requirements active unless the released task supersedes them.
- Run narrow checks while iterating. Before handoff run the full verification profile.
- Use ordinary input for at least one playable path. Fixture setup is not player evidence.
- Record every seed, tick range and candidate identity needed to reproduce a failure.
- Do not edit thresholds, exclusions, protected acceptance tests or visual approvals.
- A refactor may use green-before/green-after evidence; explain the classification.
- A required skipped, unsupported or inconclusive gate cannot be reported as passing.
- Completion requires the verifier's current report, not a hand-written test summary.

## Done (default)

1. Current requirements and their regression checks pass. A bug fix began with a failing test.
2. `pwsh ./tools/check.ps1` green, no `-Changed`, no `-SkipTests`, and
   `uv run python tools/verify.py run --full` passes on this source tree.
3. Player-visible: runtime evidence captured, each screenshot opened and described.
   Moves or sounds: `docs/feel.md` checklist. A new screen: `docs/ui.md` checklist.
4. Docs the change made false are fixed, this file and the requirement map included.
5. Report: the candidate and run id, the verdict, actual test counts, costs, unresolved
   findings, each command with its outcome, what did not run and why.

# Kit

Ships with the kit; the owner updates it from there. A project rule goes in Project.

## Every change

1. New clone or worktree: `pwsh ./tools/setup.ps1`, then `pwsh ./tools/check.ps1`. Red before
   you changed anything: report it, fix it only if asked.
2. Read nearby code and tests. Changing an enum, signal, saved field or action: find every user.
3. Test first. Bug: its test fails an assertion before the fix. It passes unfixed: stop and ask.
4. Narrowest check first. Player-visible: runtime loop. Then the review in `docs/slop.md`.

## Commands

```powershell
pwsh ./tools/check.ps1 -Changed  # iterating: the gates; tests only for what the diff can affect
pwsh ./tools/check.ps1           # handoff: every gate, every suite. -Fix formats first
pwsh ./tools/lint_gdscript.ps1 -Path <file or folder>   # style; -Fix formats
pwsh ./tools/typecheck.ps1 -Path <file or folder>       # the strict type check
uv run python tools/test_shards.py <tests>/unit/test_<name>.gd   # <tests>: tests.root in kit.json
pwsh ./tools/godot.ps1 --headless --script res://tools/lint_project.gd --user-args --fix
pwsh ./tools/godot.ps1 --headless --import   # after a new script or shader: writes its .uid
pwsh ./tools/doctor.ps1          # a tool is missing or odd: prints the fix
```

- `skipped` in the table is not a pass: report it. Full output: `artifacts/check/<gate>.log`.
- `pytest` tests the kit, not the game: minutes. The owner's call: `new_game.ps1 -RemoveKitTests`.
- Arguments of a `tools/*.gd` script go after `--user-args`, never a bare `--`.
- Moved or renamed a file: move its `.uid` and `.import` too. `lint_project.gd --fix` (above)
  repairs scene uids and moved paths: never type a `uid://`. Commit every `*.uid`.
- No proof: `--import` exit 0 (broken scripts pass). A green check proves no look, feel, GPU shader.

## Runtime loop

```sh
$env:GODOT_AGENT_SESSION = "<unique>"   # Windows (pwsh)
$game = Start-Process pwsh "-NoProfile -File tools/godot.ps1" -PassThru   # note $game.Id
# Linux, macOS (bash). Linux without a display: xvfb-run -a pwsh ./tools/godot.ps1 ...
export GODOT_AGENT_SESSION="<unique>"; mkdir -p artifacts
pwsh ./tools/godot.ps1 > artifacts/game.log 2>&1 < /dev/null &
# Every system. A new shell has no session: set it again, or --session <unique>
uv run python tools/devtools.py wait             # after every launch; prints the game's pid
uv run python tools/devtools.py input sequence <tests>/sequences/<name>.json   # steps, asserts
uv run python tools/devtools.py screenshot --filename <feature>_<state>.png
uv run python tools/devtools.py input clear      # always, also after a failure
uv run python tools/devtools.py quit             # always
```

- Open every PNG a capture or a sequence prints (`Screenshot saved: <path>`): say what you see.
- A player-visible feature ships `<tests>/sequences/<name>.json`: assert state, screenshot looks.
- `wait` warns when the game logged errors: `devtools.py logs --category error`.
- Scripts load at launch: quit, relaunch after an edit. No answer: same session as the game?
- `quit` unanswered: Windows `taskkill /T /F /PID <that id>`, else `kill <pid wait printed>`.

## GDScript

- `[debug]` warnings are errors: type every variable, parameter and return. A real exception:
  `@warning_ignore("<name>")` on the line above that one statement, with the reason.
- A method call on a `Variant` fails the gate. A property read (`d["pos"].x`) passes unchecked
  and fails at run time. Copy into a typed local first.
- Only `map()` returns an untyped array (`filter()` keeps the type): `out.assign(xs.map(f))`.
- A failed `as` is a silent `null`: check with `is`, then assign to a typed local.
- `add_child()` before `global_position`: the other order is silent on a `Node2D`.
- An editor save or `ProjectSettings.save()` drops default-valued keys: `git diff project.godot`.

## Tests

- Every test asserts; loops are bounded; no clock waits. A rerun never turns red into green.
- After `add_child()`, `await node.ready` hangs (it already fired): await a frame.
- A local named `before`, `after`, `before_test` or `after_test` shadows a hook: a type error.
- Use only `test_shards.py` or `tools/test.ps1`: bare gdUnit4 exits 0 when no test ran. Read counts.
- A failed string compare prints both strings interleaved: its `but was` text is not the value.
- `Input.action_press()` sets state only, `_input()` never runs: use `Input.parse_input_event()`.

## Shared machine

- Others share this machine. One Godot per agent: quit your game before tests or `check.ps1`.
- Stop only a process you started, by id: `pkill`, `Stop-Process -Name` end the owner's editor too.
- Tests wait for a machine-wide slot pool (`GODOT_TEST_SLOTS`): never raise it, no `--slots 0`.
- One worktree per agent. One `GODOT_AGENT_SESSION` per game, or they share mailbox and screenshots.

## Safety

- Never weaken a gate to get green: no edits to `[debug]`, `.gdlintrc`, `kit.json`, CI, timeouts
  or allowlists; no deleted or skipped test; no `git commit --no-verify`. Fix the code or ask.
- Passed: the last line has `check: PASSED`, not exit 0 alone. Never report a check you did not run.
- Never set `devtools/allow_mutation` (`set-state`, `run-method`): use input and `devtools.py call`.
- Never run downloaded scripts. Never commit secrets, `.env*`, `artifacts/`, `.godot/`, `.tools/`.

## Reference (open only what the task needs)

| When | Open |
|---|---|
| One gate alone, flags, exit codes; `kit.json`; an input action; `@tool` code | `docs/tools.md` |
| Driving the game: commands, sequence steps, your own command, no answer | `docs/devtools.md` |
| A screen the player reads or drives: a menu, the HUD | `docs/ui.md` |
| A message you do not recognise; scenes and uids; shells | `docs/gotchas.md` |
| Linux, macOS: what differs, what was never run, stopping a game | `docs/platforms.md` |
| A new folder or layer; what `check_architecture.py` enforces | `docs/architecture.md` |
| Changing this file (owner) | `docs/customizing-agents-md.md` |
