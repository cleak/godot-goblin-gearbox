"""Controlled mutants: does a test notice when the rule it checks is broken on purpose?

A mutant is one explicit patch to one production script, written down in a file of
<tests>/mutations/ (the profile's paths.mutations):

    {"schema_version": 1, "mutants": [
      {"id": "<what goes wrong>", "file": "scripts/core/<rules>.gd",
       "find": "<a line of the script>", "replace": "<the same line, broken>",
       "fault": "boundary", "critical": true, "requirements": ["P01-R02"],
       "tests": ["<tests>/unit/test_<rules>.gd"]}]}

`file` is the script's own project-relative path: no "..", no link, no other spelling.
`find` must stand in the file exactly once, or `occurrence` says which one (from 1),
counted from the left with no place overlapping the one before.
`tests` names the suites to run; without it the suites the reference graph selects for
the file run (tools/ci/select_suites.py), and every suite when it selects none.

Nothing here touches the working tree or a test. `run` copies the candidate's input
files to a disposable folder, proves the unpatched copy green on the suites it will use,
and then, one mutant at a time: patches the copy, asks Godot whether the script still
compiles, runs the suites with the copy's own tools/test_shards.py (a slot of the
machine's pool, like every test run), and puts the original bytes back.

Every mutant ends as exactly one of:

    killed_behaviorally   a test failed by a failed assertion, in a run that ended whole
                          and raised no script error
    survived              every test passed: an assertion is missing, or the mutant
                          changes nothing a player could observe
    invalid_compile       the patched script does not compile, or raised a script error
                          while the tests ran: the patch is broken, not the tests good,
                          also when an assertion failed beside the error
    equivalent_approved   it survived, and the owner's authorization file says it is
                          equivalent, with a rationale
    timeout               the run, or one suite of it, was killed at its time limit; not
                          a kill, also when another suite failed an assertion
    tool_error            the run says nothing: no report, a suite that never reported
                          (also when another suite failed an assertion), a test that
                          ended in an error with no failed assertion
    not_run               left out: over the profile's max_mutants, or the run stopped

The score is kills / (kills + survivors), reported with every other count beside it. A
timeout, a tool_error or a not_run is unresolved: `conservative_score` counts each as a
survivor, and the gate does not pass while a critical mutant is anything but killed or
any mutant is unresolved.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

import kit_config
import test_shards

from verification import requirements, runner

sys.path.insert(0, str(runner.TOOLS / "ci"))
import select_suites  # noqa: E402

KILLED = "killed_behaviorally"
SURVIVED = "survived"
INVALID = "invalid_compile"
EQUIVALENT = "equivalent_approved"
TIMEOUT = "timeout"
TOOL_ERROR = "tool_error"
NOT_RUN = "not_run"
OUTCOMES = (KILLED, SURVIVED, INVALID, EQUIVALENT, TIMEOUT, TOOL_ERROR, NOT_RUN)
UNRESOLVED = (TIMEOUT, TOOL_ERROR, NOT_RUN)
COMPILE_SECONDS = 120


@dataclass
class Mutant:
    id: str
    file: str
    find: str
    replace: str
    fault: str
    critical: bool
    occurrence: int = 0
    requirements: list[str] = field(default_factory=list)
    tests: list[str] = field(default_factory=list)
    defined_in: str = ""


@dataclass
class Result:
    mutant: Mutant
    outcome: str = NOT_RUN
    detail: str = ""
    suites: list[str] = field(default_factory=list)
    killed_by: list[str] = field(default_factory=list)
    seconds: float = 0.0

    def row(self) -> dict:
        return {
            "id": self.mutant.id,
            "file": self.mutant.file,
            "fault": self.mutant.fault,
            "critical": self.mutant.critical,
            "requirements": self.mutant.requirements,
            "defined_in": self.mutant.defined_in,
            "outcome": self.outcome,
            "detail": self.detail,
            "suites": self.suites,
            "killed_by": self.killed_by,
            "seconds": self.seconds,
        }


def definitions_folder(profile: runner.Profile, config: kit_config.KitConfig) -> str:
    return profile.expand(profile.data["paths"]["mutations"], config)


def load(root: Path, folder: str) -> list[Mutant]:
    """Every mutant defined under the project-relative `folder`, sorted by id. Raises
    runner.UsageError for a file that is not JSON or does not fit its schema, and for an
    id that two definitions share."""
    mutants: list[Mutant] = []
    base = root / folder
    for path in sorted(base.rglob("*.json")) if base.is_dir() else []:
        shown = path.relative_to(root).as_posix()
        document = runner.read_json(path)
        runner.require_fit(document, "mutations", f"{shown} does not fit its schema")
        mutants += [Mutant(**row, defined_in=shown) for row in document["mutants"]]
    ids = [mutant.id for mutant in mutants]
    repeated = sorted({name for name in ids if ids.count(name) > 1})
    if repeated:
        raise runner.UsageError(f"the mutant id {repeated[0]} is defined more than once")
    return sorted(mutants, key=lambda mutant: mutant.id)


def _plain(file: str) -> bool:
    """True when `file` is spelled as one project-relative path, the way the profile's
    globs and the test folder are compared with it: "scripts/../test/unit/test_x.gd" fits
    "scripts/**/*.gd" and is a test all the same."""
    parts = file.split("/")
    return "\\" not in file and ":" not in file and not any(p in ("", ".", "..") for p in parts)


def _on_disk(root: Path, file: str) -> str:
    """The project-relative path of the file that `file` reaches: links followed, and each
    part spelled as its folder lists it (a file system that ignores case opens
    "Test/x.gd" as test/x.gd, and not every system says so when asked for the real path).
    "" when that file lies outside the project."""
    try:
        folder = root.resolve()
        reached = (root / file).resolve().relative_to(folder)
        spelled: list[str] = []
        for part in reached.parts:
            listed = os.listdir(folder)
            kept = [name for name in listed if name.lower() == part.lower()]
            spelled.append(part if part in listed or not kept else kept[0])
            folder = folder / part
    except (OSError, ValueError):
        return ""
    return "/".join(spelled)


def places(text: str, find: str) -> list[int]:
    """Where `find` stands in `text`, from the left, each place after the end of the one
    before: what `str.count` counts. `refusal` counts this list and `patched` picks from
    it, so the occurrence one accepts is the one the other replaces."""
    found: list[int] = []
    position = text.find(find)
    while position != -1:
        found.append(position)
        position = text.find(find, position + max(1, len(find)))
    return found


def refusal(mutant: Mutant, root: Path, eligible: Iterable[str], test_root: str) -> str:
    """Why this mutant may not be applied; "" when it may. A mutant changes a production
    script the profile lets it change, at exactly one place, and changes something."""
    if not _plain(mutant.file):
        return (
            f"{mutant.file} is no plain path inside the project: no '..', '.', empty part, "
            "'\\' or ':'"
        )
    if mutant.file.startswith(f"{test_root}/") or not runner.matches(mutant.file, eligible):
        return f"{mutant.file} is outside what the profile lets a mutant change"
    path = root / mutant.file
    if not path.is_file():
        return f"{mutant.file} does not exist"
    reached = _on_disk(root, mutant.file)
    if reached != mutant.file:
        # A link, or another spelling of a name the file system takes for the same: what
        # the profile's globs were asked about is not the file that would be patched.
        where = reached or "a file outside the project"
        return f"{mutant.file} reaches {where}: a mutant names the script itself"
    if mutant.find == mutant.replace:
        return "'find' and 'replace' are the same text"
    count = len(
        places(path.read_text("utf-8", errors="replace").replace("\r\n", "\n"), mutant.find)
    )
    if count == 0:
        return f"'find' does not stand in {mutant.file}"
    if mutant.occurrence == 0 and count > 1:
        return f"'find' stands {count} times in {mutant.file}: say which with 'occurrence'"
    if mutant.occurrence > count:
        return f"'occurrence' is {mutant.occurrence} and 'find' stands {count} time(s)"
    return ""


def patched(text: str, mutant: Mutant) -> str:
    """`text` with the mutant's one replacement made, at the place `refusal` counted.
    Raises ValueError when `find` does not stand there that often."""
    found = places(text, mutant.find)
    wanted = max(1, mutant.occurrence)
    if wanted > len(found):
        raise ValueError(f"'find' stands {len(found)} time(s): no occurrence {wanted}")
    position = found[wanted - 1]
    return text[:position] + mutant.replace + text[position + len(mutant.find) :]


def suites_for(
    mutant: Mutant, copy: Path, selected: dict[str, list[str]] | None = None
) -> list[str]:
    """The suites that judge a mutant, as res:// paths: the ones it names, else the ones
    its file selects, else none (the caller then runs them all). `selected` keeps what
    each file selects from one call to the next: a caller with several mutants of one
    file passes the same dict, and the reference graph is built once for the file."""
    if mutant.tests:
        return sorted(f"res://{requirements.split_test(test)[0]}" for test in mutant.tests)
    known = {} if selected is None else selected
    if mutant.file not in known:
        known[mutant.file] = sorted(select_suites.select(copy, [mutant.file]).suites)
    return list(known[mutant.file])


def judge(run: runner.SuiteRun, approved: bool) -> tuple[str, str, list[str]]:
    """(outcome, detail, the tests that killed it) of one mutant's suite run."""
    if run.process.timed_out:
        return TIMEOUT, "the run was killed at its time limit", []
    report = run.report
    if report is None:
        return TOOL_ERROR, runner.load_error(run), []
    kills = sorted(
        {
            f"{failure['suite'].removeprefix('res://')}::{failure['case']}"
            for failure in report["failures"]
            if failure["kind"] == "failed"
        }
    )
    script_error = runner.script_errors(report)
    if script_error:
        # Before a kill is counted: a script that raised an error stops where it stood, and
        # the assertion that failed after it failed for the broken patch, not for the rule.
        detail = f"the patched script raised an error while the tests ran ({script_error[0]})"
        return INVALID, detail, []
    if report["exit_code"] == test_shards.EXIT_TIMEOUT:
        # The runner killed a suite at its own limit and lived to report it: a mutant that
        # loops for ever, most often. A timeout all the same, not a tool that said nothing.
        # Before a kill is counted as well: a run cut short is unresolved, whatever the
        # suites that ended had to say.
        detail = "the test runner killed a suite at its time limit"
        if kills:
            detail += f"; {len(kills)} test(s) had failed by a failed assertion"
        return TIMEOUT, detail, []
    broken = runner.load_error(run)
    if broken:
        # Before a kill is counted, as above: a suite that never reported ended nobody
        # knows how, and a kill is a failed assertion in a run that ended whole.
        if kills:
            broken += f"; {len(kills)} test(s) had failed by a failed assertion"
        return TOOL_ERROR, broken, []
    if kills:
        return KILLED, f"{len(kills)} test(s) failed by a failed assertion", kills
    if report["counts"]["failed"] or report["exit_code"] != 0:
        detail = (
            f"the tests ended in an error with no failed assertion (exit {report['exit_code']})"
        )
        return TOOL_ERROR, detail, []
    if approved:
        return EQUIVALENT, "every test passed; approved as equivalent by the owner", []
    return SURVIVED, "every test passed", []


def compiles(godot: str, copy: Path, file: str) -> tuple[str, str]:
    """Whether the patched script still loads, by Godot's own answer: ("", "") when it
    does, else the mutant's outcome and why. INVALID with Godot's first error line when
    it does not compile; TIMEOUT when the check was killed at its time limit, which says
    nothing about the patch."""
    command = [
        godot,
        "--headless",
        "--path",
        str(copy),
        "--check-only",
        "--script",
        f"res://{file}",
    ]
    done = runner.run_process(command, COMPILE_SECONDS, copy)
    if done.code == 0:
        return "", ""
    if done.timed_out:
        return TIMEOUT, "godot --check-only was killed at its time limit"
    errors = [line.strip() for line in done.output.splitlines() if "ERROR" in line]
    said = errors[0] if errors else f"godot --check-only exited {done.code}"
    return INVALID, f"the patched script does not compile: {said}"


def score(results: Iterable[Result]) -> dict:
    """The counts by outcome, the score and its conservative lower bound."""
    rows = list(results)
    counts = {outcome: sum(1 for row in rows if row.outcome == outcome) for outcome in OUTCOMES}
    judged = counts[KILLED] + counts[SURVIVED]
    unresolved = sum(counts[outcome] for outcome in UNRESOLVED)
    return {
        "counts": counts,
        "denominator": judged,
        "score": round(counts[KILLED] / judged, 4) if judged else None,
        "unresolved": unresolved,
        "conservative_score": (
            round(counts[KILLED] / (judged + unresolved), 4) if judged + unresolved else None
        ),
    }


def gate_problems(results: Iterable[Result]) -> list[str]:
    """Why the mutation gate does not pass: a critical mutant that was not killed, and
    any mutant whose outcome is unresolved or whose patch is broken."""
    found: list[str] = []
    for result in results:
        mutant = result.mutant
        if result.outcome in UNRESOLVED or result.outcome == INVALID:
            found.append(f"{mutant.id}: {result.outcome} ({result.detail})")
        elif mutant.critical and result.outcome != KILLED:
            found.append(f"{mutant.id}: critical and {result.outcome} ({result.detail})")
    return found


def definite_problems(results: Iterable[Result]) -> list[str]:
    """The `gate_problems` of the mutants whose outcome is resolved: what running them
    again cannot clear. Empty while `gate_problems` is not: nothing was judged wrong,
    something could not be judged."""
    return gate_problems(result for result in results if result.outcome not in UNRESOLVED)


def document(results: Iterable[Result]) -> dict:
    """What a mutation report holds: one row per mutant, then the `score`."""
    rows = list(results)
    return {"mutants": [result.row() for result in rows]} | score(rows)


def approved_equivalents(authorization: Mapping) -> dict[str, str]:
    """Mutant id -> the owner's rationale, for the mutants an authorization file approves
    as equivalent: the `equivalent` of `run`."""
    return {row["id"]: row["rationale"] for row in authorization["equivalent_mutants"]}


def run(
    *,
    root: Path,
    config: kit_config.KitConfig,
    profile: runner.Profile,
    manifest: Mapping[str, str],
    mutants: list[Mutant],
    godot: str,
    equivalent: Mapping[str, str] | None = None,
) -> list[Result]:
    """Run `mutants` against a disposable copy of the candidate (see the top of this
    file). `equivalent` maps the ids the owner approved as equivalent to the rationale.
    The working tree is read and never written. Raises runner.ToolFailure when the copy
    cannot be made or the unpatched copy is not green."""
    policy = profile.data["mutation"]
    eligible = profile.expanded(policy["eligible"], config)
    # Critical first, then by id: what a cap leaves out is the same on every run.
    ordered = sorted(mutants, key=lambda mutant: (not mutant.critical, mutant.id))
    results = [Result(mutant) for mutant in ordered]
    runnable: list[Result] = []
    for index, result in enumerate(results):
        why = refusal(result.mutant, root, eligible, config.test_root)
        if why:
            result.outcome, result.detail = INVALID, why
        elif index >= policy["max_mutants"]:
            result.detail = f"over the profile's limit of {policy['max_mutants']} mutants"
        else:
            runnable.append(result)
    if not runnable:
        return results
    copy = Path(tempfile.mkdtemp(prefix="verify_mutants_"))
    try:
        runner.copy_candidate(root, manifest, copy)
        selected: dict[str, list[str]] = {}
        for result in runnable:
            result.suites = suites_for(result.mutant, copy, selected)
        _prove_green(copy, runnable, policy["mutant_timeout_seconds"], godot)
        for result in runnable:
            _run_one(copy, result, policy["mutant_timeout_seconds"], godot, equivalent or {})
    finally:
        shutil.rmtree(copy, ignore_errors=True)
    return results


def _prove_green(copy: Path, runnable: list[Result], timeout: int, godot: str) -> None:
    """The suites the mutants use pass on the unpatched copy: else a failure there would
    be counted as a kill."""
    every = any(not result.suites for result in runnable)
    suites = [] if every else sorted({suite for result in runnable for suite in result.suites})
    baseline = runner.run_suite(copy, suites, timeout=timeout, godot=godot)
    broken = runner.load_error(baseline)
    code = None if baseline.report is None else baseline.report["exit_code"]
    if baseline.process.timed_out or broken or code != 0:
        why = broken or ("it timed out" if baseline.process.timed_out else f"exit {code}")
        raise runner.ToolFailure(
            f"the unpatched copy is not green on the suites the mutants use ({why}): "
            "no mutant was judged"
        )


def _run_one(
    copy: Path, result: Result, timeout: int, godot: str, equivalent: Mapping[str, str]
) -> None:
    mutant = result.mutant
    target = copy / mutant.file
    original = target.read_bytes()
    began = time.monotonic()
    try:
        text = original.decode("utf-8", errors="replace").replace("\r\n", "\n")
        target.write_text(patched(text, mutant), encoding="utf-8", newline="\n")
        broken, why = compiles(godot, copy, mutant.file)
        if broken:
            result.outcome, result.detail = broken, why
            return
        run_ = runner.run_suite(copy, result.suites, timeout=timeout, godot=godot)
        approved = mutant.id in equivalent
        result.outcome, result.detail, result.killed_by = judge(run_, approved)
        if result.outcome == EQUIVALENT:
            result.detail += f": {equivalent[mutant.id]}"
    finally:
        target.write_bytes(original)
        result.seconds = round(time.monotonic() - began, 1)
