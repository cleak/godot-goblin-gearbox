"""Red before green: proof that a test fails for the missing behaviour and for nothing else.

A new test of a requirement whose evidence is "red_green" must fail on the parent
revision, by a failed assertion. `capture` builds that revision in a disposable copy:

1. the project as it is in the parent commit (git archive);
2. over it, from the candidate: the test folder, the files the registry lists under
   "support" (a fixture, an adapter that lets the test load against the old code), and
   the kit itself (the profile's red_green.kit_paths), so the runner is the trusted one;
3. the one test function, run by the copy's tools/test_shards.py --case.

The red qualifies when that function ended "failed": gdUnit4 reported a failed assertion
for it and nothing else went wrong. It does not qualify when

- the test passes on the parent (nothing was missing; a test that hardens behaviour the
  parent already has is evidence "sensitivity", proved by a mutant, not by this);
- a script did not load, or raised a script error (a parse error, a class or a method
  that does not exist yet: the test never got as far as its assertion);
- the function ended in an error, was skipped, or never reported; no test case ran; the
  runner wrote no report; the run timed out;
- `expect` was given and no failure text holds it.

Green is not recorded here: it is the same test passing in the candidate's own run, which
tools/verify.py run reads from that run's inventory.

A record is kept as artifacts/verify/evidence/<requirement>/<suite>__<function>.json
(requirements.evidence_name; the registry may not give two tests of one requirement the
same name there). It is bound to the parent commit, to the test, to the source of its
function, to what else its suite file holds besides test functions, and to the support
files: `current` refuses a record when any of them moved. Another file of the test
folder that the test uses is not bound unless the registry lists it under "support". A
quick run reuses a record that is current; a full run fails the test on the parent
again, every time, so anybody can rebuild the red from the two commits alone.

When the red was captured is a second, separate measure. `chronology` is
"before_implementation" when no script, scene or resource outside the test folder
differed from the parent at capture time, else "after_implementation": such a record
shows the test is sensitive to the behaviour, not that it was written first. It is
"unknown" when git could not list what differed: the red may still qualify, and nothing
is said about when. A later capture of the same test against the same parent keeps the
first red's answer and its time, the two together (`carry`): running the red again after
the code exists does not unwrite that it was red before, and taking the code away for a
second capture does not make a red from before. The files are the developer's own, so
this is a measure an operator checks against the commits, not a proof.
"""

from __future__ import annotations

import shutil
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

import kit_config

from verification import requirements, runner, schema

sys.path.insert(0, str(runner.TOOLS / "ci"))
import suite_inventory  # noqa: E402

RECORD_KIND = "red_green"
EVIDENCE_FOLDER = "evidence"
BEFORE = "before_implementation"
AFTER = "after_implementation"
# Git could not list what differed from the parent when the red was captured: no claim.
UNKNOWN = "unknown"
CHRONOLOGIES = (BEFORE, AFTER, UNKNOWN)


@dataclass(frozen=True)
class Outcome:
    """How the test function ended on the parent, and whether that is a red."""

    qualifies: bool
    outcome: str
    reason: str
    signature: list[str]


def judge(run: runner.SuiteRun, suite: str, function: str, expect: str = "") -> Outcome:
    """Whether a run of `function` (of the project-relative `suite`) on the parent
    revision is the red the rules at the top of this file ask for."""
    if run.process.timed_out:
        return Outcome(False, "timeout", "the run timed out: a hang is not a failed assertion", [])
    broken = runner.load_error(run)
    if broken:
        return Outcome(False, "not_run", broken, [])
    assert run.report is not None  # load_error covers a missing report
    row = next((row for row in run.report["suites"] if row["path"] == f"res://{suite}"), None)
    outcome = (row or {"cases": {}})["cases"].get(function, suite_inventory.MISSING)
    failures = [
        failure
        for failure in run.report["failures"]
        if failure["suite"] == f"res://{suite}" and failure["case"] == function
    ]
    signature = [failure["detail"] for failure in failures]
    if outcome == suite_inventory.PASSED:
        reason = (
            "the test passes on the parent revision: nothing it asserts was missing. A test "
            "of behaviour the parent already has is evidence 'sensitivity'"
        )
        return Outcome(False, outcome, reason, signature)
    if outcome != suite_inventory.FAILED or any(
        failure["kind"] != suite_inventory.FAILED for failure in failures
    ):
        reason = f"the test ended '{outcome}' on the parent revision, not by a failed assertion"
        return Outcome(False, outcome, reason, signature)
    if expect and not any(expect in line for line in signature):
        reason = f"it failed, and no failure text holds the expected signature {expect!r}"
        return Outcome(False, outcome, reason, signature)
    return Outcome(True, outcome, "", signature)


def record_path(runs: Path, requirement: str, test: str) -> Path:
    """Where the record of `test` for `requirement` is kept. Raises runner.UsageError for
    an id that is no folder name: it comes from a command line or from the registry, and
    a record is written below the evidence folder and nowhere else."""
    if not runner.RUN_ID.fullmatch(requirement):
        raise runner.UsageError(
            f"the requirement id {requirement!r} cannot name a folder of records: letters, "
            "digits, '_', '-' and '.' only"
        )
    return runs / EVIDENCE_FOLDER / requirement / f"{requirements.evidence_name(test)}.json"


def kept_record(path: Path) -> dict | None:
    """The record at `path`; None when there is none, it cannot be read, or it does not
    fit its schema. A file that is half a record, or a record of another shape, is no
    record: the red is captured again and replaces it."""
    if not path.is_file():
        return None
    try:
        held = runner.read_json(path)
    except runner.UsageError:
        return None
    return None if schema.problems(held, "red_green") else held


def overlay_globs(
    profile: runner.Profile, config: kit_config.KitConfig, registry: Mapping
) -> list[str]:
    """What is laid over the parent revision: the tests, the support files, the kit."""
    kit = profile.expanded(profile.data["red_green"]["kit_paths"], config)
    return [f"{config.test_root}/**", *registry.get("support", []), *kit]


def production_changes(changed: list[str], overlay: list[str]) -> list[str]:
    """The scripts, scenes and resources that differ from the parent and are not laid
    over it: the candidate's implementation so far."""
    return [
        path
        for path in changed
        if path.lower().endswith(requirements.PRODUCTION_SUFFIXES)
        and not runner.matches(path, overlay)
    ]


def binding(root: Path, manifest: Mapping[str, str], support: list[str], test: str) -> dict:
    """What a record is bound to in the candidate: the test it is of, the source of the
    test function, what else its suite file holds besides test functions (a helper the
    test calls, a hook, a constant: requirements.shared_source), and the support files
    (the registry's "support"). A record whose binding moved is stale. Another test added
    beside it does not move it, and neither does another file of the test folder: a
    helper kept there is bound once the registry lists it under "support"."""
    suite, function = requirements.split_test(test)
    script = root / suite
    text = script.read_text("utf-8", errors="replace") if script.is_file() else ""
    laid = {name: manifest[name] for name in manifest if runner.matches(name, support)}
    shared = requirements.shared_source(text)
    return {
        # Two tests can share one record path (requirements.evidence_name): the record of
        # one is never taken for the other's.
        "test": requirements.normal(test),
        "test_function_sha256": requirements.function_sha256(text, function),
        "suite_shared_sha256": runner.sha256_bytes(shared.encode("utf-8")),
        "support_sha256": runner.digest(laid),
    }


def carry(record: dict, earlier: Mapping | None) -> dict:
    """`record` with the chronology and the time of `earlier`, a record of the same test
    against the same parent (the caller checked `current`), when `earlier` was a red. The
    first red's answer and its time stay together: what was red before the implementation
    stays so when the red is run again after it, and a red first captured after it is not
    turned into one from before by taking the code away and capturing again. An earlier
    run that was no red gives neither."""
    if earlier is None or not earlier.get("red", {}).get("qualifies"):
        return record
    first = earlier.get("first_captured_at") or earlier.get("captured_at")
    if not first or earlier.get("chronology") not in CHRONOLOGIES:
        return record
    record["chronology"] = earlier["chronology"]
    record["first_captured_at"] = first
    return record


def current(record: Mapping | None, parent: str, bound: Mapping) -> bool:
    """True when `record` is about this parent commit and this version of the test."""
    return (
        isinstance(record, Mapping)
        and record.get("kind") == RECORD_KIND
        and record.get("parent_commit") == parent
        and all(record.get(key) == value for key, value in bound.items())
    )


def capture(
    *,
    root: Path,
    config: kit_config.KitConfig,
    profile: runner.Profile,
    registry: Mapping,
    manifest: Mapping[str, str],
    parent: str,
    requirement: str,
    test: str,
    godot: str,
    expect: str = "",
    work: Path | None = None,
) -> dict:
    """Run one test on the parent revision and return the record (see the top of this
    file). `work` is a folder that already holds the parent with the overlay, for a
    caller that captures several tests; without it a temporary one is made and removed.
    Raises runner.ToolFailure when the copy cannot be built."""
    suite, function = requirements.split_test(test)
    overlay = overlay_globs(profile, config, registry)
    # None: git could not say. Not an empty list, which says nothing changed.
    changed = runner.changed_since(root, parent)
    made = work is None
    copy = Path(tempfile.mkdtemp(prefix="verify_red_")) if work is None else work
    try:
        if made:
            build_parent(root, parent, manifest, overlay, copy)
        timeout = profile.data["red_green"]["test_timeout_seconds"]
        run = runner.run_suite(copy, [suite], cases=[function], timeout=timeout, godot=godot)
    finally:
        if made:
            shutil.rmtree(copy, ignore_errors=True)
    judged = judge(run, suite, function, expect)
    implemented = production_changes(changed or [], overlay)
    chronology = UNKNOWN if changed is None else AFTER if implemented else BEFORE
    return {
        "schema_version": runner.SCHEMA_VERSION,
        "kind": RECORD_KIND,
        "requirement": requirement,
        "test": requirements.normal(test),
        "parent_commit": parent,
        **binding(root, manifest, list(registry.get("support", [])), test),
        "expect": expect,
        "red": {
            "qualifies": judged.qualifies,
            "outcome": judged.outcome,
            "reason": judged.reason,
            "signature": judged.signature,
            "command": run.process.command,
            "exit_code": run.process.code,
            "started": run.process.started,
            "ended": run.process.ended,
            "seconds": run.process.seconds,
        },
        "captured_at": runner.utc_now(),
        "chronology": chronology,
        "production_changed_at_capture": implemented,
        "candidate_commit": runner.head_commit(root),
        "source_tree_sha256": runner.digest(manifest),
    }


def build_parent(
    root: Path, parent: str, manifest: Mapping[str, str], overlay: list[str], copy: Path
) -> list[str]:
    """Fill `copy` with the parent revision and lay the candidate's tests, support files
    and kit over it. Returns what the overlay wrote or removed."""
    runner.export_commit(root, parent, copy)
    return runner.overlay(root, manifest, copy, overlay)
