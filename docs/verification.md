# Verification

When a change is done, and how that is proved. `tools/check.ps1` says the gates passed.
`tools/verify.py` asks what stands behind them: which released rule each test checks, whether
the test can fail, whether every test ran, and what the game looked like when it was played.
It answers from what it ran itself. A sentence that says the tests were run is not evidence.

Commands, fields and schemas: [verification-tools.md](verification-tools.md). Who does what:
[verification-roles.md](verification-roles.md).

## The loop

```sh
uv run python tools/verify.py plan --task <task file>
uv run python tools/verify.py red --requirement <id> --test <tests>/unit/test_<name>.gd::test_<what>
uv run python tools/verify.py run --changed
uv run python tools/verify.py mutate --changed
uv run python tools/verify.py run --full
uv run python tools/verify.py report
```

1. Read the released task, and only that one. `plan` lists its requirement ids beside the
   registry: what has no entry, no test, no evidence yet.
2. Per rule: write the test, add it to the registry, and capture its red (`red`) before
   the code that makes it pass exists. Then write the code.
3. `run --changed` while you work. It is quick and it is never a verdict: its last line
   says so.
4. `mutate --changed` when the rules changed: every mutant of a file you touched.
5. `run --full` before handoff: every gate, once. Its last line is the verdict, and
   `artifacts/verify/<run id>/report.json` is what you hand over.
6. `report` reads the last run back and refuses it when the tree changed since: a report
   about another tree proves nothing about this one.

`<tests>` is `tests.root` in `kit.json`. The parent revision, the one a change is measured
against, is `--parent <rev>`, else `VERIFY_PARENT`, else where the branch left the base
branch. Verification needs git: without a parent the gates that compare two revisions end
`unsupported`, and the run is inconclusive.

## The registry

`spec/requirements.json` is the project's own file, not the kit's. It maps each released
rule to the tests that check it. Its shape, with your own names in the angle brackets:

```json
{
  "schema_version": 1, "phase": "P01", "task": "<task file>",
  "change": {"classification": "behavior", "reason": "<what this change is>"},
  "requirements": [
    {"id": "P01-R01", "text": "<one observable sentence>", "status": "active",
     "source": "<task file>", "evidence": "red_green",
     "tests": ["<tests>/unit/test_<name>.gd::test_<what>"],
     "scenarios": ["<tests>/sequences/<name>.json"]}
  ]
}
```

| Field | Holds |
|---|---|
| `phase`, `task` | The released phase, and the task file its ids come from |
| `change` | `classification` and `reason`: what kind of change this candidate is |
| `requirements[].id`, `text`, `source` | The rule, one observable sentence, and the released file that states it |
| `requirements[].status` | `active`, or `superseded` |
| `requirements[].tests` | `<suite path>::<test function>`, one or more |
| `requirements[].scenarios` | Sequence files that play it through ordinary input |
| `requirements[].evidence` | `red_green`, `sensitivity` or `exemption`: what a new test of it must show |
| `supersessions[]` | `old`, `new`, `reason`, `source`: which rule replaced which |
| `properties[]` | `id`, `test`, `requirements`: the seeded properties the project promises |
| `support[]` | Files besides the tests that are laid over the parent for a red (an adapter, a fixture) |

What the `requirements` gate holds it to:

- Every id the task file names is registered, once.
- An active rule has a test, and each test is a function that exists, ran and passed.
- A rule that was active in the parent revision is still there. It stays active, or it is
  `superseded` by an entry that names the active rule and the released text that replaced
  it. Removing the rule, or one of its tests, is deleting a check: that fails. A test stops
  being held to a rule in two ways. The rule is superseded: the gate then asks for none of
  that rule's tests. Or the rule stays active and the owner's authorization file retires
  that test: nothing else does. The gate checks that the entry names an active rule and a
  file that exists. It does not read whether that text replaces the old rule: a reviewer
  does.
- The change is what it says it is (below).

Earlier rules stay active until a released task supersedes them: their tests run in every
full run.

## What kind of change

| `classification` | Must | Must not |
|---|---|---|
| `behavior`, `bugfix` | Add at least one test to a requirement; show its evidence | Add only tests the parent already held unchanged (checked once the parent has a registry) |
| `refactor`, `format` | Leave every test function of the parent exactly as it was | Change an expected value. A change that needs one is a `behavior` change |
| `docs` | | Change a script, a scene or a resource |

A refactor needs no invented failing test. Its proof is that the tests of the parent, unchanged,
still pass. Say why it is a refactor in `change.reason`.

## Red before green

A new test of a rule whose evidence is `red_green` must fail on the parent revision, by a
failed assertion. `red` builds that revision in a throwaway folder, lays the candidate's
tests, its `support` files and the kit over it, runs the one test function, and keeps the
record under `artifacts/verify/evidence/`.

| On the parent the test | Counts as red |
|---|---|
| Fails an assertion | Yes |
| Passes | No. Nothing was missing. A test of behaviour that is already there is `sensitivity` |
| Does not load: a parse error, a class that does not exist yet | No. It never reached its assertion |
| Raises a script error: a method that does not exist yet | No |
| Ends in an error, is skipped, never reports; no test ran | No |
| Times out, or the runner writes no report | No |

A test of a new function cannot load against the old code. Two honest ways out:

- An adapter. A small script listed under `support` that lets the test ask its question of
  the old code and of the new: the test calls the adapter, and on the parent the adapter
  answers what the old code can say. The record lists it. The implementation never goes
  into the adapter.
- An exemption. For a slice no test of the parent can reach: `"evidence": "exemption"`
  with a `reason` and an `acceptance` scenario that the `runtime` gate plays and somebody
  else reviews. Exemptions are counted in every report. They are not red evidence.

Green is the same test passing in the candidate's own run: the gate reads it from that
run's test results.

When a red was captured is a second measure, kept apart. A record says
`before_implementation` when no script, scene or resource differed from the parent at that
moment, not counting what is laid over the parent anyway: the tests, the `support` files and
the kit's own paths (`red_green.kit_paths` in the profile: `tools/` and the two addons). So
it does not say that only tests had changed: an edited adapter or addon script leaves it
standing, and the record lists what it did count (`production_changed_at_capture`). Else the
record says `after_implementation`, which shows the test is sensitive to the rule. It does
not show the test came first. When git could not list what differed the record says
`unknown`, and claims neither.

A record is bound to the parent commit, the test function, what else its suite file holds
besides test functions (a helper, a hook), and the support files. A helper in another file
of the test folder is bound only when `support` lists it. A quick
run reuses one that is current. A full run fails the test on the parent again, every time:
the red is rebuilt from the two commits, whatever a file says. A later capture keeps the
first red's answer and its time, together: running it again after the code exists keeps
`before_implementation`, and taking the code away does not earn it. The records are
the developer's own files, so an operator checks that claim against the commits.

## Tests that harden

A test of behaviour the parent already has passes there, and should. Its evidence is
`sensitivity`: a mutant that it kills.

A mutant is one patch to one script, written down in `<tests>/mutations/<name>.json`: the
text to find, the text that breaks one rule, and the kind of fault
(`"find": "\tscore += 1\n", "replace": "\tscore += 0\n", "fault": "accounting"`). `mutate`
copies the candidate, proves the copy green, applies one mutant at a time, runs the tests,
and puts the original back. The working tree and the tests are never touched.

| Outcome | Means |
|---|---|
| `killed_behaviorally` | A test failed by a failed assertion, in a run in which every suite reported |
| `survived` | Every test passed: an assertion is missing, or nothing observable changed |
| `invalid_compile` | The patched script does not compile, or raised a script error: a broken patch, not a good test |
| `equivalent_approved` | It survived, and the owner's authorization file calls it equivalent, with a rationale |
| `timeout`, `tool_error`, `not_run` | Unresolved. Never counted as killed |

The gate passes when every critical mutant is killed and no mutant is unresolved or broken.
A behaviour change to a rules file needs a critical mutant that targets that file. For each
survivor say which it is: a missing assertion (add it), an equivalent mutant (the owner
approves, nobody else), or a patch that should not have been written (fix the patch). The
score is kills over kills plus survivors, printed with every other count: a number without
its denominator says nothing.

Existing mutant files are append-only. Add mutants; an edit or a removal needs the owner.

## Properties

A property test checks a rule against many generated action lists. It is a test of your
own that uses `tools/verification/property_check.gd`; the registry names it under
`properties`.

- Seeded and bounded. The seed, the generator version, the case count and the longest list
  are in the log, and a failure comes back as the shortest list found.
- Compare the rules with a model that knows only the released text. A model that copies the
  implementation proves the implementation agrees with itself.
- Cover what examples miss: illegal actions, the edge, repeats, a failed operation that
  must leave nothing behind.
- A behaviour change to the rules promises at least one, under `properties`.

Two hundred cases of one generator are one experiment, not two hundred.

## Played, and seen

The `runtime` gate starts the game in a window, with a session and a user data folder of
its own, runs every scenario the registry names, and copies each screenshot into the run
folder.

- A scenario sets a state up with a `call` step and then does the thing under test through
  input actions. A command that writes the score proves nothing about scoring.
- It takes at least one screenshot: the run shows what it reached. Each screenshot step
  takes a file name of its own: two pictures under one name leave one image, which of the
  two is not promised, and the run counts that one.
- An engine error logged while the game ran fails the gate.
- No display, or a headless game: `unsupported`. Never a pass.

Open every picture the run prints. The report lists each one as not inspected, because a
hash proves which file it is, not that anybody looked. A reviewer records what they saw in
a findings file: [critique.md](critique.md).

For a failure that depends on timing, schedule the inputs on a clock and record the run:
[devtools.md](devtools.md).

## Not yours to change

Never weaken a gate to get a pass. Fix the code, or ask.

The `protected` gate shows where to look for that. It lists what a change touched, since
the parent revision, of the files that decide a verdict: the agent instructions, the kit's
tools and addons, the gates' settings (`kit.json`, `.gdlintrc`, the `[debug]` section of
`project.godot`), the workflow files, the profile, an approved visual baseline. The list of
paths is in `tools/verification/profile.json`.

It is advice: it judges nothing and asks for nothing. A kit is there to be changed, by its
owner and by whoever took it, and most changes to these files are that. The list is for
the reader of the change: a threshold that moved in a change about something else is the
line to read first. Nothing needs keeping up to date from one change to the next.

An owner who lets agents work unwatched can make the gate decide: set `protected` to
`"required": true` in the profile. A change to a listed file then fails the run unless an
authorization file, kept outside the project and passed with `--authorized <file>`, holds
the path with the SHA-256 of the content the owner allows.

The same file is how an owner retires a test from a rule that stays active, and calls a
surviving mutant equivalent, each with the reason. Those two are not advice: without them
the `requirements` and `mutation` gates fail. A file inside the project is refused.

## When a gate says no

| Gate | First look at |
|---|---|
| `tools` | `uv run python tools/verify.py doctor`: the file or program that is missing |
| `check` | `artifacts/check/<gate>.log`, as for `tools/check.ps1` alone |
| `tests` | The function named: `missing` did not run, `skipped` was skipped. Neither is a pass |
| `requirements` | Each line names the id and the rule broken. A dropped test: put it back, or supersede the rule |
| `protected` | Advice, so it does not say no: read the files it lists. Where a profile requires it: the path. Revert it, or ask the owner |
| `red-green` | The reason in the line. A test that passes on the parent wants `sensitivity`; one that does not load wants an adapter. `tool_error`: the run on the parent was killed at its limit or left no report, so no test was judged |
| `properties` | The seed, the case and the shortest action list in the line: make it a unit test first |
| `mutation` | `survived`: the assertion that is missing. `invalid_compile`: the patch. Unresolved: run it again with `mutate --id <id>` |
| `runtime` | The scenario's message, then `game.log` and the DevTools log in the run folder |
| `identity` | A file changed while the run was under way: stop editing, run again |

Three kinds of no. A product failure: the game is wrong. A policy failure: the evidence is
missing. Neither is fixed by running again. An inconclusive run
(exit 3): a tool broke or this machine cannot measure it. Say which it was. Never run a
flaky check until it passes and keep only that run: every attempt is a result, and a check
that fails one time in five is a finding.

## Done

1. The current requirements and the earlier active ones pass.
2. `pwsh ./tools/check.ps1` and `uv run python tools/verify.py run --full` pass on this
   tree: the last lines `check: PASSED` and `verify: PASSED`.
3. The runtime evidence was captured, and every screenshot it printed was opened.
4. Docs and the registry match what was released.
5. The report: the run id, the verdict, the test counts, what it cost, each exemption and
   each finding still open.

## What a pass proves

That this tree, under this profile, on this machine, passed these gates. Not more.

- The verdict is only as independent as where it ran. An agent that can edit the tools can
  edit the verdict. `verify.py` judges the tree it lies in and takes no other root: a copy
  of the tools alone would judge that copy, not the candidate. For a result that has to
  convince somebody else, an operator checks the candidate's commit out where the agent
  cannot write (a clone or a worktree: the parent revision has to be there), lays their
  frozen copy of the kit over it (the tools, the addons, the profile), runs the same command
  there, and compares the two reports: profile, tree digest, test inventory. A tree digest
  that differs: the agent's tree was not that commit, or its kit is not the frozen one.
  The inventory is a file of each run, `artifacts/verify/<run id>/test-inventory.json`:
  every suite and test function the `tests` gate judged, with how it ended. The report
  holds the counts (`test_counts`) and lists that file under `artifacts` with its SHA-256.
  Compare what the two files say of each test function (`suites[].cases`): the hash also
  covers why a suite was chosen, which a quick run records differently from a full one.
- Tests, mutants and reviews written by one model share its blind spots. An oracle written
  apart from the game is stronger than a second role name.
- A mutation score is about the mutants that were written. Coverage is not measured in this
  profile, and the report says `unsupported`, not a number.
- The kit's own CI runs `tools/check.ps1`. A game's workflow may run `verify.py run --full`
  once its runner can render a frame; that step is the owner's to add.
