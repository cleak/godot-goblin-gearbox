# Verification tools

The reference for `tools/verify.py` and what it is built on: commands, files, fields, clocks,
what is measured and what is not. The workflow is in [verification.md](verification.md).

## verify.py

`uv run python tools/verify.py <command>`. `--help` on any of them.

| Command | Does |
|---|---|
| `doctor [--profile <name>]` | The profile and its hash, the files and programs it needs, the Godot binary and its hash, the parent revision, what can be measured. Exit 3 when something is missing |
| `plan --task <file>` | The requirement ids the task file names, beside the registry: unregistered, without a test, new since the parent. Changes nothing |
| `red --requirement <id> --test <suite>::<function> [--expect <text>]` | Runs one test on the parent revision and keeps the record. Exit 0 when it is a red, 1 when it is not |
| `run --changed` | `tools/check.ps1 -Changed` and the gates that are quick. Never a verdict |
| `run --full` | Every gate, once. The verdict |
| `mutate --changed` \| `--all` \| `--id <id>` | Mutants in a copy of the candidate: of the changed files, all, or the named ones |
| `replay --trace <file> [--timeout <s>] [--session <name>]` | Plays a recorded trace in the running game and names the first step at which the runs part |
| `report [--json]` | The last run. When the tree or the profile changed since: exit 1, and the last line is `verify: STALE`, not the old verdict. With `--json`, stdout stays one JSON document: it holds `current` (false) and `stale_because`, and the `STALE` line goes to stderr |

Every command takes `--parent <rev>`. `run` also takes `--authorized <file>` (the owner's
authorization, outside the project: a retired test, an equivalent mutant), `--expect-profile <sha256>` and `--seed <n>` (the base
seed of the property tests). `red`, `mutate`, `replay` and `report` take `--json`.

Exit codes: 0 every required gate passed. 1 a required gate failed: the product, or a
policy. 2 usage or configuration: arguments, the profile, the registry. 3 no required gate
failed and one could not be judged. The report keeps the finer status of each gate.

`.claude/settings.json` pre-approves `doctor`, `plan`, `report`, `red`, `mutate`, `replay`
and `run --changed`. `run --full` starts the game, so it asks, as starting the game does.

## Gates

In the order `run --full` runs them. `run --changed` leaves out the ones marked quick: no.

| Gate | Quick | Passes when |
|---|---|---|
| `tools` | yes | Every file under `required_tools` exists; `pwsh`, `git`, `uv` and Godot are found. A missing file fails; a missing program is `tool_error` |
| `profile` | yes | The profile's SHA-256 is the one given with `--expect-profile` or `VERIFY_PROFILE_SHA256`. With none given it passes and says nothing held it |
| `check` | yes | `tools/check.ps1 -Report` ran without `-SkipTests`, `-Fix` or `-Path`, and every gate passed: the ones the profile lists, which must be there, and any other gate `check.ps1` ran. A skipped gate counts only for the reason the profile declared (`check.not_applicable`). A quick run also lets through a gate that `-Changed` skipped (`pytest` when no kit file changed, `tests` when the change selects no suite): its row says `not_run`, and `check` passing there does not say that every gate ran. A full run fails on the same skip. No report, or one that cannot be read, is `tool_error` |
| `tests` | yes | Every test function found was run and passed: none `missing`, none `skipped` |
| `requirements` | yes | The registry holds: [verification.md](verification.md#the-registry) |
| `protected` | no | Advice. Lists each protected path, section and existing mutant file that differs from the parent, under `review`. It judges nothing and needs no authorization. Set to required in the profile, it fails for each one the owner's authorization file does not hold |
| `red-green` | yes | Each new test of a `red_green` rule has a red on the parent and passed in this run. A run on the parent that was killed at its limit or left no report judged nothing: `tool_error`, unless another new test was judged and has no red |
| `properties` | yes | Each promised property left a passing row inside the profile's bounds |
| `mutation` | no | Every critical mutant killed, none unresolved or broken, each new `sensitivity` test killed one |
| `runtime` | no | Every scenario passed in a rendered game, with a screenshot, and no engine error |
| `complexity` | no | Advice. No function above the profile's maximum; `unsupported` when a file could not be measured |
| `coverage`, `crap` | no | Advice. `unsupported`: see What is measured |
| `identity` | yes | The input files are, after the gates, what they were before them, and the profile the run read is the one listed: [the source digest](#the-source-digest) says what that proves |

A gate's status is `pass`, `fail`, `tool_error` (the tool broke: nothing was judged),
`unsupported` (this machine or stack cannot judge it), `not_applicable` (a rule declared
before the run says it has no subject) or `not_run`. Only `pass` and `not_applicable` let a
required gate through. `tools/verification/profile.json` says which gates are required.

A gate that compares with the parent revision (`requirements`, `protected`) is `tool_error`
when git cannot read a file of that revision. Only git's own answer that the revision holds
no such file counts as "the parent had none": a first registry, a new file. A registry git
did read there that is not valid JSON, or does not fit its schema, is not "none" either:
`requirements` ends `unsupported` and compares nothing, since what the parent checked is not
known.

## The report

`artifacts/verify/<run id>/report.json`, checked against
`tools/verification/schemas/report.schema.json` before it is written.
`artifacts/verify/latest.json` names the last one.

| Field | Holds |
|---|---|
| `run_id` | `VERIFY_RUN_ID` when an operator assigns one, else the UTC time and a random tail. A run never reuses a folder |
| `profile_id`, `profile_sha256` | `<profile name>-<first 16 hex digits>`, and the SHA-256 of the profile file |
| `mode`, `final` | `full` or `changed`; `final` is true for `full` only |
| `phase_id`, `spec_sha256` | The registry's phase, and the SHA-256 of its task file |
| `candidate_commit`, `candidate_dirty` | `HEAD`, and whether the tree differs from it |
| `source_tree_sha256`, `source_files` | The digest of the input files (below), and how many |
| `parent_commit` | The revision the candidate was measured against |
| `engine_binary`, `engine_binary_sha256`, `engine_version` | The Godot used. On Windows the hash is of the engine the console program starts |
| `dependency_lock_sha256` | The SHA-256 of `uv.lock` |
| `environment_id` | `VERIFY_ENVIRONMENT_ID`, else the system, processor and Python version |
| `gates[]` | `name`, `required`, `status`, `detail`, `command`, `exit_code`, `started`, `ended`, `seconds`, `scope`, `seed`, `problems`, `data`, `artifacts` |
| `test_counts` | `discovered`, `selected`, `executed`, `skipped`: test functions |
| `artifacts[]` | `path` and `sha256` of every file a gate wrote |
| `status`, `exit_code` | `pass`, `fail` or `inconclusive`; 0, 1 or 3 |

The run folder also holds `artifacts/verify/<run id>/source-manifest.json` (every input file and its SHA-256), the
report and log of `check.ps1`, the property rows, the mutation report, the game's log and
its screenshots, and `artifacts/verify/<run id>/test-inventory.json`: `counts` and `suites[]`
as the `tests` gate judged them, in the shape of a [runner report](#runner-reports). The
report holds the counts alone, and the files that gate read are gone with the next
`check.ps1`.

### The source digest

Every input file, as its project-relative path and the SHA-256 of its exact bytes. The digest
is the SHA-256 over `<path>` NUL `<sha256>` newline for each path in byte order.

- In a git repository the input files are what git tracks plus what it neither tracks nor
  ignores: an untracked script counts.
- Elsewhere, every file.
- Never: `.git`, `.godot`, `.venv`, `.tools`, `artifacts`, and Python's caches. Reports,
  caches and the import folder are outputs.

The digest is taken before the gates and compared after them. Line endings are part of the
bytes: `.gitattributes` keeps them the same on every system.

What the `identity` gate proves, and what it cannot. The gates read the working tree, not a
frozen copy of it; the files are listed once before the first gate and once after the last.

- Proved: at both moments every input file had the listed bytes, and the profile the run
  read at its start is the listed one. A profile edited between that read and the first
  listing fails the gate.
- Not proved: that no file changed in between. A file edited while a gate ran and put back
  before the second listing leaves both listings equal, and a gate may have judged the other
  bytes. `kit.json` is read before the first listing as well, and nothing compares it.
- So: nobody edits the tree during a run. Where that cannot be taken on trust, the run
  belongs in a checkout nobody else writes: [verification.md](verification.md#what-a-pass-proves).

## The profile

`tools/verification/profile.json`, checked against
`tools/verification/schemas/profile.schema.json`. It is a kit file: an install updates it,
and a change that edits it is listed by `protected`.

| Key | Holds |
|---|---|
| `profile` | Its name: `B1`, the verification pilot |
| `paths` | The registry, the mutant folder, the run folder. `<tests>` stands for `tests.root` |
| `requirement_id` | The pattern an id fits |
| `required_tools` | Files that must exist |
| `gates` | Each gate and whether it is required |
| `changed_leaves_out` | The gates a quick run does not run |
| `check` | The gates of `check.ps1` that must be there, and the one reason each may be skipped for |
| `protected` | `paths`, `sections` of settings files, `append_only` folders |
| `red_green` | The kit paths laid over the parent; the time limit of one test |
| `properties` | `rules_scope`, and the bounds on cases and list length |
| `mutation` | The scripts a mutant may change, the most mutants one run takes, the time limit of one |
| `runtime` | Scenarios and screenshots required, start and scenario time limits, launch arguments |
| `complexity`, `coverage` | The scope and maximum; why coverage is unsupported |
| `budgets` | The time limit of `check.ps1` |

Two profiles are never pooled. A stricter one is a new file with a new name and a new hash.

## What is measured

| Measure | In this profile | How, and its limits |
|---|---|---|
| Tests found, chosen, run | Yes | `tools/ci/suite_inventory.py`: functions read from the text beside gdUnit4's results. A parameterized function is one function |
| Requirement coverage | Yes | The registry: every active rule has a passing test. Not line coverage |
| Red on the parent | Yes | `tools/verification/red_green.py` |
| Controlled mutants | Yes | `tools/verification/mutation.py`: explicit patches, text replacement. A selected set, not the whole program |
| Seeded properties | Yes | `tools/verification/property_check.gd` |
| Cyclomatic complexity | Advice | `gdradon cc`, shipped with the pinned gdtoolkit. It cannot read some Godot 4 syntax (typed dictionaries, for one) and says so: such a file is unmeasured, and the gate `unsupported` |
| Line and branch coverage | Unsupported | No route is qualified for the pinned Godot and gdUnit4. Not estimated |
| CRAP | Unsupported | `c^2 * (1 - t)^3 + c` needs a coverage fraction per function. Never 0, never guessed |
| Differential mutation backend | Not yet | `gdmutant` is unqualified against the pins |
| Performance | Not yet | `devtools.py performance` reads counters; no calibrated lane |
| Visual baselines | By hand | `tools/visual_diff/compare.py`; approved baselines live under `<tests>/baselines/` and are protected |
| Exact stepping | Unsupported | No end-of-step barrier holds the simulation. Inputs and checkpoints are scheduled on a clock instead |
| Screenshot in a headless run | Unsupported | It renders no frames, and the command says so |

A stricter profile that claims a number first proves the measurement on a script with known
branches and a known answer. Until then the row stays `unsupported`.

## Runner reports

`pwsh ./tools/check.ps1 -Report <file>` writes the run as JSON, beside what it prints.

| Field | Holds |
|---|---|
| `tool`, `schema_version` | `check.ps1`, 1 |
| `arguments` | `fix`, `skip_tests`, `changed`, `path`, `gate_timeout_seconds`, `test_timeout_seconds` |
| `godot`, `started`, `ended`, `seconds` | The binary and the times |
| `verdict`, `exit_code`, `counts` | `passed` or `failed`; `passed`, `failed`, `skipped` gates |
| `gates[]` | `name`, `result` (`pass`, `FAIL`, `skipped`), `seconds`, `detail`, `command`, `exit_code` (`null` for a gate that was decided without a program, or whose program could not start), `timed_out`, `ended`, `log` |
| `tests` | `runner` and where its results are: `reports` (gdUnit4's results under `artifacts/check/gdunit/`) or `report` (`artifacts/check/tests.json`, with `-Changed`) |

The report may not be one of the files the run writes itself (`artifacts/check/tests.json`, the results under `artifacts/check/gdunit/`, a gate's log). Two `-Report` runs in one checkout must not overlap: they share those files.

`uv run python tools/test_shards.py --inventory <file>` writes what it found, chose and ran. A run that could not start (exit 2) writes none and leaves no older one. A run that was stopped still says what its finished shards reported, and names the others under `broken_shards`.

| Field | Holds |
|---|---|
| `tool`, `exit_code`, `mode`, `seconds` | `test_shards.py`; `changed`, `dev`, `all` or `paths` |
| `selection` | `base`, `changed`, `ignored`, `widened_by` |
| `config` | `godot`, `shards`, `slots`, `timeout`, `heavy_seconds`, `skip_slow`, `cases`, `paths` |
| `counts` | `discovered`, `selected`, `executed` (each `suites` and `cases`), `passed`, `failed`, `skipped`, `missing` |
| `suites[]` | `path`, `selected`, `reason`, `reported`, `cases`: function to `passed`, `skipped`, `failed`, `error`, `missing` or `not selected` |
| `failures[]` | `suite`, `case`, `kind` (`failed`: an assertion; `error`: anything else), `detail` |
| `never_reported`, `broken_shards` | Suites with no result; shards that broke and why |

`--case <function>` with one suite path runs only that function. Both files must lie inside
the project and replace only a file the same tool wrote.

## Files a project writes

| File | Schema | Holds |
|---|---|---|
| `spec/requirements.json` | `tools/verification/schemas/requirements.schema.json` | The registry |
| `<tests>/mutations/<name>.json` | `tools/verification/schemas/mutations.schema.json` | Mutants: `id`, `file`, `find`, `replace`, `occurrence`?, `fault`, `critical`, `requirements`?, `tests`? |
| `artifacts/verify/evidence/<id>/<test>.json` | `tools/verification/schemas/red_green.schema.json` | A red record |
| A findings file | `tools/verification/schemas/findings.schema.json` | A reviewer's findings: [critique.md](critique.md) |
| `<tests>/sequences/<name>.schedule.json` | `tools/verification/schemas/schedule.schema.json` | A tick schedule (below) |
| The owner's authorization, outside the project | `tools/verification/schemas/authorization.schema.json` | `by`, `paths[]` (`path`, `sha256` or `deleted`, `reason`), `retired_tests[]`, `equivalent_mutants[]` |

The schemas use the part of JSON Schema that `tools/verification/schema.py` checks. A keyword
it does not know is an error, never a rule that silently passed.

A property row, one line of `properties_<pid>.jsonl` in the run folder
(`tools/verification/schemas/property_run.schema.json`): `id`, `generator_version`, `seed`,
`cases`, `max_actions`, `actions_run`, `outcome`, `failing_case`, `failing_actions`,
`minimized`, `failure`, `engine`.

## Clocks

DevTools names four, and never one for another. `devtools.py snapshot` prints them all.

| Clock | Counts | While paused |
|---|---|---|
| `physics_tick` | Every physics step of the engine | Goes on |
| `active_tick` | Physics steps in which the scene tree was not paused, since DevTools began to count | Stands still |
| `process_frame` | Rendered or idle frames. Not a step count | Goes on |
| `game_tick` | The game's own step count, when it registered one with `DevTools.register_clock` | As the game says |

DevTools keeps no gameplay clock of its own. A game with pauses and choices of its own
registers its step count; the scene tree's pause is known without that.

A step ends after the last node's `_physics_process`. That edge is where a checkpoint is
read and where the input for the next step is sent.

- The physics server integrates bodies after it: a body's transform read there is the one
  the step began with. What scripts changed in the step is all there.
- Godot shows an input it receives while a step runs as held at once and as just pressed
  only in the step after. Sent at the end of step k - 1, it is both for the first time in
  step k.
- Exact for code that reads input in `_physics_process` or `_input`. Code that polls in
  `_process` sees a press only if it is still held when the next frame is processed.
- DevTools marks the edge from a node with the highest `process_physics_priority` there is
  (2147483647), and the engine runs nodes of one priority in tree order. A node of the game
  with that same priority runs after the edge: a schedule or a recording does not begin while
  the tree holds one, and names it. One that gets the priority later is not seen: do not
  use it.

## Tick schedules and traces

A schedule file for `devtools.py input schedule <file>`. Its shape, with your game's names
in the angle brackets:

```json
{
  "clock": "active_tick",
  "fixture": [{"action": "<your reset command>"}],
  "events": [
    {"tick": 1, "action": "<action>", "pressed": true},
    {"tick": 2, "action": "<action>", "pressed": false}
  ],
  "checkpoints": [0, 1, 2],
  "capture": {"nodes": [{"node": ".", "properties": ["<property>"]}]}
}
```

| Key | Holds |
|---|---|
| `clock` | `active_tick` (default), `physics_tick` or `game_tick` |
| `fixture` | Commands that set the game up first: `{"action", "args"?}` each. No input, no recording |
| `events` | `{"tick", "action", "pressed", "strength"?}`. Ticks count from 1 when the schedule begins, always between two steps. Step `tick` is the first to see the event |
| `checkpoints` | Ticks to snapshot: tick k is read when k steps are done. 0 is the state it began with |
| `capture` | Node properties a snapshot also reads: `{"nodes": [{"node", "properties"}]}` |
| `on_block`, `block_ticks` | `fail` (default) or `wait`; how many steps without progress count as standing still (120) |

The time limit is the command's `--timeout`, not a key of the file: the schema refuses a
`timeout` there, which the command would replace with its own.

The status holds `status` (`passed`, `failed`, `blocked`, `timed_out`, `cancelled`), `begin`
and `end` with every clock, `completed_ticks`, `blocked` and `blocked_reason`, each event
`sent` with the clocks at that moment, and each checkpoint with `exact` and its snapshot.

- A clock that stands still is said. `blocked` names the reason: the tree is paused, or the
  game's clock stopped. It is never waited out in silence, and no menu is dismissed.
- The event of the very next step is still sent while the clock stands: that is how a
  schedule presses the action that resumes.
- A clock that moves several steps at once makes a checkpoint or an event late: the schedule
  fails and says which, never a snapshot of the wrong step under the right name, nor an
  input sent after its step.
- Any end but `passed` releases every held action. So does `input cancel`.
- The client names each schedule before it starts (`schedule_id`, hex digits). A cancel it
  sends after a lost reply names that schedule, and ends no other. A client that
  gives up on its own schedule cancels it by name (`input_schedule_cancel` with
  `schedule_id`): when that one is over and another runs, nothing is cancelled or released.
- One schedule at a time, and it holds its place while its fixture runs. A schedule
  cancelled while its fixture runs does not begin, and runs none of the fixture's commands
  that are left. Nor does one begin whose fixture took the whole time limit, which is counted
  from before the fixture: it sends no input.
- Before a fixture runs, only its form is checked: each step is `{"action", "args"?}`, and
  none is an input or a recording command. A fixture that fails this runs none of its steps.
  Whether a command exists and succeeds is known only when it runs: a fixture whose second
  command is unknown, or fails, has run its first by then, and what that did stays. The
  schedule or recording does not begin, and the reply names the command.
- A schedule on `game_tick` fails when the game takes that clock away
  (`DevTools.unregister_clock`, or the node that had it is gone): `failed`, not `blocked`.

A snapshot: `schema_version`, `clocks`, `paused`, `event_cursor`, `environment`, `state`,
`nodes`, `digest`. `state` is what the game registered with `DevTools.register_snapshot`: its
rules state, with ids that stay the same from run to run. `digest` is the SHA-256 of `state`
and `nodes` as JSON with sorted keys and full precision. It is taken of every item: a
snapshot shows a list cut at 256 items, and the digest still tells two such lists apart.

A schedule and a recording begin at the edge of a step: asked in the middle of one, they let
it end, then run the fixture. Tick 0 is the fixture's state; tick 1 is the next whole step.

A trace (`tools/verification/schemas/trace.schema.json`): `clock`, `fixture`, `capture`,
`every`, `engine`, `project`, `begin`, `end`, `ticks`, `inputs[]` (`tick`, `action`,
`pressed`, `strength`, `mid_step`?), `checkpoints[]`, `events[]` (`sequence`, `kind`, `data`,
`digest`, `clocks`), `events_complete` (false when the recording had more game events than a
trace keeps), `truncated`, `changed_after_last_step`, `mid_step_inputs`, `addon_sha256`.

- A recording does not begin while DevTools holds an action down: a replay begins with
  nothing held. `input clear` first.
- An input sent after the last recorded step has a `tick` past `ticks`: no step of the trace
  saw it. A replay sends it once its schedule passed, and waits for no step the recording did
  not have. One the game refuses (its action is gone) makes a replay that matched until then `failed`, exit 1; after another verdict it is a note in the bundle, and that verdict stays.
- A recording reads the state at the end of every step, whatever `every` says, and keeps the
  newest reading: the last checkpoint is the state the last step ended with, read then.
- `changed_after_last_step` is true when the state at `trace-stop` is not the one the last
  step ended with and no step ended in between: the clock stood still, or the recording was
  stopped first. No checkpoint holds how the run ended.
- `trace-stop` fails, and saves no trace, when a checkpoint could not be read (a captured
  node is gone) or the game took away the `game_tick` clock the recording counted on.
- A trace whose file cannot be written is printed whole to stdout (with `--json`: the reply
  that holds it), and `trace-stop` exits 2: the game let go of the recording when it answered.
- An event's `data` shows a long list cut, as a snapshot does; its `digest` is of all of it.

### What a replay promises

| For | Promise |
|---|---|
| Rules state: integers, ids, counts, what the game puts in its snapshot | The same inputs on the same steps give the same digest at every checkpoint, on the same engine build. Otherwise the replay names the first step that differs and the paths that differ, or says that the difference lies past where a snapshot cuts a list |
| Game events | The recorded events come again, in order, with the same data: compared by `digest`, so also past where `data` is shown cut. Those of the steps count, from the first checkpoint to the last on both sides: what the game emits after the schedule ended stands in for nothing. How many events the steps of a recording had is read from the event cursors of its first and last checkpoint. A trace that keeps them all is whole, also when `events_complete` is false for what came after the last step: an event the replay emits in its steps beyond the recorded ones is a difference too. Of a trace that kept only part, each kept event is compared with the replay's event at the same place in the steps, and no more. `events_lost`, exit 3, when the game let go of an event of the replay's steps before it was read (it keeps the newest 1024); one lost that came after the last step is not asked for |
| Bodies the physics engine moves | Nothing across engine builds, settings or platforms. A fixed step and a seed do not make physics bitwise equal. Keep positions out of the snapshot and assert them with a range in a sequence |
| Randomness | Only what the snapshot holds. A game that restores a run in the middle keeps its generator's state there, not the first seed, and keeps gameplay and cosmetic generators apart |
| Another schema version; another engine or project by name; a clock the game lacks; a cut-short recording; one with `changed_after_last_step` | `unsupported`, exit 3. Not tried, never reread as something else. The engine is told by the version string it reports (`4.7.2-stable (official)`), the project by its configured name. Neither the engine binary nor the project's files are compared: a custom build that reports the same string, or a changed project of the same name, is played. A changed DevTools addon is a note |
| An input recorded in the middle of a step | A note: nodes that ran later in that step saw it held a step early, which a replay cannot repeat. A client's input never is: the mailbox is read between frames |

A replay that does not match leaves a failure bundle under `artifacts/verify/bundles/`, each
in a folder of its own: the trace, the schedule sent, the outcome (every checkpoint the
replay read), the first divergence, the end of the DevTools log, and a screenshot or the
reason there is none. Only a state divergence holds both snapshots of the step where the runs
part. An event divergence holds the two event rows instead, and a schedule that ended before
a checkpoint has no replay snapshot of that step.

## Environment variables

| Variable | Does |
|---|---|
| `VERIFY_PARENT` | The parent revision, when `--parent` is not given |
| `VERIFY_RUN_ID` | The run's id, assigned by an operator |
| `VERIFY_ENVIRONMENT_ID` | The name of a frozen worker, for the report |
| `VERIFY_PROFILE_SHA256` | The frozen profile's hash, as `--expect-profile` |
| `VERIFY_PROPERTY_SEED` | The base seed of the property tests; `run --seed` sets it |
| `VERIFY_PROPERTY_LOG_DIR` | Where property rows go; `run` sets it |

## Where it lives

| File | Does |
|---|---|
| `tools/verify.py` | The commands, the gates, the report |
| `tools/verification/runner.py` | Identity, the profile, supervised processes, throwaway copies, gate records |
| `tools/verification/schema.py` | Checks JSON against the schemas |
| `tools/verification/requirements.py` | The registry and its rules |
| `tools/verification/red_green.py` | A test on the parent revision |
| `tools/verification/properties.py`, `tools/verification/property_check.gd` | Property rows and their bounds; the generator, the shrinker, the log |
| `tools/verification/mutation.py` | Mutants and their outcomes |
| `tools/verification/metrics.py` | Complexity; the CRAP formula |
| `tools/verification/runtime.py` | The rendered lane |
| `tools/verification/replay.py` | Replay, first divergence, failure bundles |
| `tools/ci/suite_inventory.py` | Found, chosen, run |
| `addons/agent_devtools/dev_tools_trace.gd` | Clocks, snapshots, game events, recording |
| `addons/agent_devtools/dev_tools_schedule.gd` | Tick schedules |
