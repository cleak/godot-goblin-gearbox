# Verification roles

Five kinds of work on one change, each with its own inputs and its own proof of being done.
A role is used when its work is needed: nobody runs six agents all day. One agent may take
the roles in turn; what matters is that each role's output is checked by something it did
not write. The workflow: [verification.md](verification.md).

Every agent a role starts, every review, test run and repair counts toward the cost of the
change. Report it.

## Who does what

| Role | Gets | May write | Done when |
|---|---|---|---|
| Specifier | The released task, the active rules, the public interface | Registry entries, testable examples, questions; tests in a change of their own | Every assertion cites a released rule. Nothing was decided in silence |
| Implementer | The rules, their tests, the code | Production code and its unit and scene tests | The red was captured, the test is green, the quick run is clean, the game plays |
| Cleaner | A green tree, the layer rules | A refactor that preserves behaviour; observations on the architecture | Every test of the parent passes unchanged. No expected value moved |
| Hardener | A green tree, its tests, the fault classes | Property tests, sharper assertions, mutants, a mutation report | Each survivor found is killed, or explained to the owner |
| Runtime reviewer | The built candidate, the released task | Findings and the scenarios that back them, under `artifacts/` only | An ordinary-input path was played, state was captured, each picture was opened |

A sixth, the operator's verifier, is not a role of the development team. It runs the frozen
candidate against an evaluation the developers cannot read, in another environment, and
never patches production code. Its feedback comes back on the operator's schedule.

## What keeps the roles apart

- The hardener does not change production behaviour to make a test easier. A fix it
  proposes goes to the implementer and then through every check again.
- The cleaner starts from green and ends on green. A refactor that needs a changed
  expectation is a behaviour change: it goes back as a request of its own.
- The runtime reviewer writes findings, never code, and never approves a visual baseline.
  That approval is the owner's.
- Nobody but the owner retires a test or calls a mutant equivalent. A change to a gate's
  setting is the owner's to read: the `protected` gate lists it.
- Roles that share one model share its blind spots. A red on the parent, a mutant that
  dies, a replay that matches and an oracle written elsewhere are stronger than a second
  opinion from the same mind.

## Briefs

Copy one, fill the angle brackets, and add the lines of the runtime loop from
[devtools.md](devtools.md) where the role starts the game.

### Specifier

```text
You are the specifier for the released task <task file>. Read it, spec/requirements.json and
docs/verification.md. Do not read ahead: later tasks are not released.
Turn the task into numbered, observable requirements and add each to the registry with the
id the task gives it. For each: one sentence a test can check, the examples that pin it
down, the edge cases (boundaries, a failed operation that must leave nothing behind, the
input a player needs to reach it).
Name every earlier rule this task replaces, with a supersession entry that cites the task.
A rule the task leaves open and that changes what is correct is a question for the owner,
with two to four options. Do not pick one in silence. An answer goes to everyone.
You have no access to the evaluation the result is judged by, and you do not look for it.
Check: uv run python tools/verify.py plan --task <task file>
Final message: the ids added, the ids superseded, the open questions.
```

### Implementer

```text
You are the implementer for <requirement ids>. Read docs/verification.md.
Work in small steps, one rule at a time. For each new behaviour: write the test, add it to
the registry, and capture its red before you change the code it needs:
  uv run python tools/verify.py red --requirement <id> --test <suite>::<function>
A test that cannot load against the old code needs an adapter under "support", or an
exemption the owner can read. A parse error is not a red.
Then make it pass. Keep the game playable through its ordinary controls.
While you work: uv run python tools/verify.py run --changed
Do not edit the profile, a threshold, an exclusion, a test you did not write for this rule,
or anything docs/verification.md lists as protected. Fix the code or ask.
Final message: each command you ran with its last line, the run id, and what is not done.
```

### Cleaner

```text
You are the cleaner. Start from a tree where uv run python tools/verify.py run --changed is
clean, and say so first.
Reduce branching and duplication, and hold the code to the layers in docs/architecture.md.
Build nothing for a later task.
Set "classification" to "refactor" with the reason. You change no test function that
exists in the parent revision and no expected value: the requirements gate compares them.
If a change you want needs a new expectation, stop: that is a behaviour change, and you
hand it back as a request.
Show the tests before and after. Do not invent a failing test for a rule that did not change.
Final message: what was simplified, the two test counts, what you handed back.
```

### Hardener

```text
You are the hardener for <files or requirement ids>. The tree is green: say so first.
Challenge the assertions; do not count tests. Look for: boundaries, long action lists,
repeats, an event counted twice, an operation that fails halfway.
Add property tests with tools/verification/property_check.gd and list them under
"properties". Compare the rules with a model built from the released text only.
Write mutants for the fault classes of this change under <tests>/mutations/ and run them:
  uv run python tools/verify.py mutate --changed
For every survivor say which it is: an assertion that is missing (add it), a mutant that
changes nothing observable (the owner approves that, not you), or a broken patch (fix it).
You do not change production code. A fix you want goes to the implementer.
Final message: the counts by outcome with the denominator, each survivor and what it is,
the seconds the run took.
```

### Runtime reviewer

```text
You are a read-only reviewer of the running game. Do not edit the project. Write only
under <report folder>. The candidate: <commit>, run <run id>.
Play the released task through the game's ordinary input, and the fixtures the task
allows. Check that every required action can be reached and that the game shows what
happened. Open every screenshot you take and say what is in it.
Write your findings as one JSON file that fits
tools/verification/schemas/findings.schema.json. Each finding names its requirement, how
to reach it again (a sequence, a schedule or a trace, with the seed and the checkpoint), a
severity, and a fix that names the file. A finding you did not reproduce is not a finding.
You repair nothing and you approve no baseline.
Your session: <name>. Stop only the game you started. Final message: ten lines and the path.
```

## From a finding to its repair

1. The reviewer's finding carries its reproduction: a sequence or a schedule file, or a
   trace from `devtools.py trace-stop`.
2. The implementer turns it into a test that fails for that reason, registers it under the
   finding's requirement, and captures its red.
3. After the fix, the same reproduction is run again: the sequence passes, or
   `verify.py replay` on a trace recorded after the fix matches. The finding's `repair`
   names the commit, the test and what was replayed, and its `status` becomes `fixed`.
4. The next round opens with the status of every earlier finding: [critique.md](critique.md).
