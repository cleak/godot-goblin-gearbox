#!/usr/bin/env python3
"""verify.py - is this source tree done? One verdict, tied to the tree it was reached on.

tools/check.ps1 says the gates passed. This asks the questions behind a change being
complete, and answers each from what it ran itself, never from what somebody says ran:

    uv run python tools/verify.py doctor                # tools, profile, what can be measured
    uv run python tools/verify.py plan --task spec/current.md   # released ids vs the registry
    uv run python tools/verify.py red --requirement P02-R01 --test test/unit/test_x.gd::test_y
    uv run python tools/verify.py run --changed         # while you work: never a verdict
    uv run python tools/verify.py mutate --changed      # the mutants of the files you changed
    uv run python tools/verify.py replay --trace artifacts/traces/<name>.json
    uv run python tools/verify.py run --full            # the verdict, before handoff
    uv run python tools/verify.py report --json         # the last run, if it is still current

`run --full` runs, once each and in this order:

    tools          every file and program the profile needs is there
    profile        the profile is the frozen one (--expect-profile, $VERIFY_PROFILE_SHA256)
    check          the unweakened tools/check.ps1, read from its -Report: every gate, and a
                   skipped gate only where the profile declared in advance that it may be
    tests          every test function found was run and passed: none skipped, none missing
    requirements   the registry holds: tools/verification/requirements.py
    protected      advice in this profile: the gate, threshold and instruction files the
                   change touched since the parent revision, listed for review. Where a
                   profile requires it, one changed without the owner's --authorized
                   file fails
    red-green      each new test failed on the parent revision by a failed assertion:
                   tools/verification/red_green.py
    properties     the promised seeded properties ran inside the profile's bounds
    mutation       the controlled mutants: tools/verification/mutation.py
    runtime        the scenarios in a rendered game: tools/verification/runtime.py
    complexity, coverage, crap   measured risk; advice in this profile, and "unsupported"
                   where nothing measures it: tools/verification/metrics.py
    identity       no input file changed while all this ran

`run --changed` uses check.ps1 -Changed and leaves out the gates the profile lists under
"changed_leaves_out": its last line says it is no verdict.

A run writes artifacts/verify/<run id>/report.json (docs/verification-tools.md lists
the fields) and prints one row per gate. Beside it, test-inventory.json keeps the suites
and test functions the `tests` gate judged: the report holds their counts. The parent
revision is --parent, else $VERIFY_PARENT, else where the branch left the base branch.

Exit codes: 0 every required gate passed. 1 a required gate failed: the product, or a
policy. 2 usage or configuration: arguments, the profile, the registry. 3 no required
gate failed and one could not be judged: a tool broke, or this machine cannot measure it.

The verdict is only as independent as the place it runs in. An agent that can edit this
file can edit its verdict. This file judges the tree it lies in and takes no other root:
a copy of the tools alone would judge that copy. So an operator checks the candidate's
commit out where the agent cannot write, lays their frozen copy of the kit over it, runs
the same command there and compares the two reports: docs/verification.md.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import devtools  # noqa: E402
import gate_support  # noqa: E402
import godot_binary  # noqa: E402
import kit_config  # noqa: E402
import suite_inventory  # noqa: E402
import test_shards  # noqa: E402
from verification import (  # noqa: E402
    metrics,
    mutation,
    properties,
    red_green,
    replay,
    requirements,
    runner,
    runtime,
    schema,
)

FULL = "full"
CHANGED = "changed"
CHECK_REPORT = "check.json"
MANIFEST_NAME = "source-manifest.json"
INVENTORY_NAME = "test-inventory.json"
PROPERTY_LOGS = "properties"
MUTATION_REPORT = "mutation.json"
PROBLEMS_SHOWN = 12
SECTION = r"^\[{name}\]\s*$(.*?)(?=^\[|\Z)"


@dataclass
class Run:
    """Everything one `run` knows: the candidate, the policy, and what the gates found."""

    root: Path
    config: kit_config.KitConfig
    profile: runner.Profile
    mode: str
    run_id: str
    folder: Path
    parent: str
    manifest: dict[str, str]
    changed: list[str] | None
    authorization: dict
    args: argparse.Namespace
    godot: str = ""
    registry: dict | None = None
    assessment: requirements.Assessment | None = None
    inventory: dict | None = None
    # What check.ps1 -Report wrote; None until the check gate ran.
    check_report: dict | None = None
    gates: list[runner.Gate] = field(default_factory=list)

    @property
    def full(self) -> bool:
        return self.mode == FULL

    @property
    def left_out(self) -> set[str]:
        """The gates a quick run leaves to run --full; none in a full run."""
        return set() if self.full else set(self.profile.data["changed_leaves_out"])

    def outcomes(self) -> dict[str, str] | None:
        """ "<suite>::<function>" -> how it ended in this run; None when no test ran."""
        if self.inventory is None:
            return None
        return suite_inventory.case_outcomes(self.inventory)


# -------------------------------------------------------------------- authorization


def load_authorization(path: str, root: Path) -> dict:
    """The owner's authorization file: what a candidate may change that it otherwise may
    not. It must lie outside the project: a candidate cannot authorize itself. Raises
    runner.UsageError when it does not, or does not fit its schema."""
    if not path:
        return {"paths": [], "retired_tests": [], "equivalent_mutants": []}
    full = Path(path).resolve()
    if full == root or root in full.parents:
        raise runner.UsageError(
            f"--authorized must name a file outside the project, not {path}: a candidate "
            "does not authorize its own changes"
        )
    document = runner.read_json(full)
    runner.require_fit(document, "authorization", f"{path} is no authorization file")
    for key in ("paths", "retired_tests", "equivalent_mutants"):
        document.setdefault(key, [])
    return document


# ---------------------------------------------------------------------------- gates


def gate_tools(run: Run, gate: runner.Gate) -> None:
    missing = [
        name for name in run.profile.data["required_tools"] if not (run.root / name).is_file()
    ]
    programs = {name: runner.find_program(name) for name in ("pwsh", "git", "uv")}
    absent = [name for name, found in programs.items() if not found]
    try:
        run.godot = godot_binary.resolve(run.config)
    except (FileNotFoundError, RuntimeError) as error:
        absent.append(f"Godot ({str(error).splitlines()[0]})")
    gate.data = {
        "files": run.profile.data["required_tools"],
        "programs": programs,
        "godot": run.godot,
    }
    gate.problems = [f"{name}: required by the profile and not in the project" for name in missing]
    gate.problems += [f"{name}: not found on this machine" for name in absent]
    if missing:
        gate.status = runner.FAIL
    elif absent:
        gate.status = runner.TOOL_ERROR
    else:
        gate.status = runner.PASS
    gate.detail = f"{len(gate.data['files'])} file(s), {len(programs) + 1} program(s)"


def gate_profile(run: Run, gate: runner.Gate) -> None:
    expected = run.args.expect_profile or os.environ.get(runner.PROFILE_HASH_VARIABLE, "")
    gate.data = {"profile_id": run.profile.id, "sha256": run.profile.sha256, "expected": expected}
    if expected and expected.lower() != run.profile.sha256:
        gate.status = runner.FAIL
        gate.problems.append(
            f"{runner.PROFILE_PATH} is not the frozen profile: its SHA-256 is "
            f"{run.profile.sha256}, the one expected is {expected.lower()}"
        )
    else:
        gate.status = runner.PASS
    gate.detail = run.profile.id if expected else f"{run.profile.id} (no frozen hash to hold it to)"


def gate_check(run: Run, gate: runner.Gate) -> None:
    report = run.folder / CHECK_REPORT
    pwsh = runner.find_program("pwsh")
    command = [
        pwsh,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(run.root / "tools" / "check.ps1"),
    ]
    command += ["-Report", str(report)]
    if not run.full:
        command.append("-Changed")
    logs = run.folder / PROPERTY_LOGS
    logs.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ) | {properties.LOG_VARIABLE: str(logs), "GODOT_BIN": run.godot}
    if run.args.seed is not None:
        env[properties.SEED_VARIABLE] = str(run.args.seed)
    done = runner.run_process(command, run.profile.data["budgets"]["check_seconds"], run.root, env)
    gate.took(done)
    (run.folder / "check.log").write_text(done.output, encoding="utf-8", newline="\n")
    gate.artifacts.append(runner.artifact(run.root, run.folder / "check.log"))
    if done.timed_out or not report.is_file():
        gate.status = runner.TOOL_ERROR
        last = runner.last_line(done.output)
        gate.problems.append(
            "check.ps1 was killed at its time limit" if done.timed_out else f"no report: {last}"
        )
        return
    gate.artifacts.append(runner.artifact(run.root, report))
    try:
        document = runner.read_json(report)
        if not isinstance(document, dict):
            raise runner.UsageError(f"{report} holds no JSON object")
    except runner.UsageError as error:
        # check.ps1 wrote this file, not the user: one it cut short is a broken tool, and
        # the run goes on to its report. A usage error would end the run without one.
        gate.status = runner.TOOL_ERROR
        gate.problems.append(f"the report of check.ps1 cannot be read: {error}")
        return
    gate.data = {"verdict": document["verdict"], "arguments": document["arguments"], "gates": []}
    asked = document["arguments"]
    if asked["skip_tests"] or asked["fix"] or asked["path"] or asked["changed"] == run.full:
        gate.problems.append(f"check.ps1 did not run as asked: {json.dumps(asked)}")
    gate.data["gates"], found = _check_rows(document["gates"], run.profile.data["check"], run.full)
    gate.problems += found
    passed = sum(1 for row in gate.data["gates"] if row["status"] == runner.PASS)
    gate.detail = f"{passed} of {len(gate.data['gates'])} gate(s) passed"
    gate.scope = "every gate" if run.full else "check.ps1 -Changed"
    gate.status = runner.FAIL if gate.problems else runner.PASS
    run.check_report = document


def _check_rows(reported: list[dict], policy: dict, full: bool) -> tuple[list[dict], list[str]]:
    """(rows, problems): each gate of check.ps1 under the profile. The profile's gates
    must be there. A gate check.ps1 ran and the profile does not name is judged by the
    same rule: a kit that gained a gate does not get to fail it unseen."""
    rows = {row["name"]: row for row in reported}
    names = list(policy["gates"]) + [name for name in rows if name not in policy["gates"]]
    judged: list[dict] = []
    problems: list[str] = []
    for name in names:
        row = rows.get(name)
        status, why = _check_row(row, policy["not_applicable"].get(name, ""), full)
        judged.append({"name": name, "status": status, "detail": (row or {}).get("detail", why)})
        if status == runner.FAIL:
            problems.append(f"{name}: {why}")
    return judged, problems


def _check_row(row: dict | None, may_skip: str, full: bool) -> tuple[str, str]:
    """(status, why) of one gate of check.ps1 under the profile. A skipped gate passes
    as not_applicable only for the reason the profile declared; a quick run may also
    skip what -Changed skips."""
    if row is None:
        return runner.FAIL, "check.ps1 no longer runs this gate"
    if row["result"] == "pass":
        return runner.PASS, ""
    if row["result"] == "skipped":
        if may_skip and re.search(may_skip, row["detail"]):
            return runner.NOT_APPLICABLE, ""
        if not full and row["detail"].startswith("-Changed"):
            return runner.NOT_RUN, ""
        return runner.FAIL, f"skipped ({row['detail']}), and the profile requires it"
    return runner.FAIL, row["detail"] or "failed"


def gate_tests(run: Run, gate: runner.Gate) -> None:
    document = run.check_report
    evidence = (document or {}).get("tests")
    row = next((row for row in (document or {}).get("gates", []) if row["name"] == "tests"), None)
    if not run.full and row is not None and row["result"] == "skipped":
        # check.ps1 -Changed found no suite the change can affect. A full run has no such way out.
        gate.status = runner.NOT_APPLICABLE
        gate.detail = "the change selects no suite: a quick run has no test to judge"
        return
    if not evidence:
        gate.status = runner.TOOL_ERROR
        gate.problems.append("check.ps1 left no record of the tests it ran")
        return
    try:
        if evidence["runner"] == "test.ps1":
            inventory = _inventory_of_reports(run, run.root / evidence["reports"])
        else:
            held = runner.read_json(run.root / evidence["report"])
            misfit = suite_inventory.shape_problem(held)
            if misfit:
                raise ValueError(f"{evidence['report']} is no test inventory: {misfit}")
            inventory = {"counts": held["counts"], "suites": held["suites"]}
    except (runner.UsageError, ValueError, KeyError) as error:
        gate.status = runner.TOOL_ERROR
        gate.problems.append(f"the record of the tests cannot be read: {error}")
        return
    # Kept only once it can be read: the gates after this one and the run's report read it too.
    run.inventory = inventory
    counts = run.inventory["counts"]
    gate.data = {"counts": counts, "runner": evidence["runner"]}
    gate.problems = suite_inventory.problems(run.inventory, every_suite=run.full)
    gate.scope = "every suite" if run.full else "the suites the change selects"
    gate.detail = (
        f"{counts['executed']['cases']} of {counts['discovered']['cases']} test function(s) "
        f"ran, {counts['failed']} failed, {counts['skipped']} skipped"
    )
    gate.status = runner.FAIL if gate.problems else runner.PASS


def _inventory_of_reports(run: Run, reports: Path) -> dict:
    """The inventory of a full run, from gdUnit4's results.xml under `reports`. The test
    runner matches results to suites, as for a run of its own."""
    return test_shards.inventory_of_reports(run.config, reports)


def keep_inventory(run: Run, gate: runner.Gate) -> None:
    """Keep the inventory the `tests` gate judged in the run folder, as an artifact of
    that gate: every suite and every test function, each with how it ended. The report
    holds the counts alone, and the files the gate read are check.ps1's, gone with its
    next run: without this, two reports cannot show that the same functions ran. Nothing
    is kept when the gate read no inventory. What the gate found stands as it is; only a
    pass whose record could not be written is no pass (tool_error)."""
    if run.inventory is None:
        return
    kept = run.folder / INVENTORY_NAME
    held = {"counts": run.inventory["counts"], "suites": run.inventory["suites"]}
    try:
        runner.write_json(kept, held)
        gate.artifacts.append(runner.artifact(run.root, kept))
    except OSError as error:
        gate.problems.append(f"the test inventory could not be kept: {error.strerror or error}")
        if gate.status == runner.PASS:
            gate.status = runner.TOOL_ERROR


def gate_requirements(run: Run, gate: runner.Gate) -> None:
    path = run.root / run.profile.data["paths"]["requirements"]
    shown = run.profile.data["paths"]["requirements"]
    run.registry = requirements.load(path)
    if run.registry is None:
        gate.status = runner.FAIL
        gate.problems.append(
            f"no requirement registry at {shown}: verify.py plan lists what it needs"
        )
        return
    retired = {requirements.normal(row["test"]) for row in run.authorization["retired_tests"]}
    try:
        before = runner.file_at(run.root, run.parent, shown) if run.parent else None
        parent_registry = None
        if before is not None:
            try:
                parent_registry = requirements.parse(before, f"{shown} of the parent revision")
            except runner.UsageError as error:
                # Git read it, and it is no registry. That is not a parent without one:
                # judged as a first registry, a dropped rule and a dropped test would pass
                # unseen. Nothing broke and nothing is the candidate's fault: what the
                # gate compares with cannot be read here.
                gate.status = runner.UNSUPPORTED
                gate.problems.append(
                    f"{error}: what the parent revision checked is not known, and nothing "
                    "was compared with it"
                )
                return
        run.assessment = requirements.assess(
            run.registry,
            root=run.root,
            pattern=run.profile.data["requirement_id"],
            test_root=run.config.test_root,
            parent=parent_registry,
            parent_file=lambda name: (
                runner.file_at(run.root, run.parent, name) if run.parent else None
            ),
            changed=run.changed,
            inventory=run.inventory,
            every_test=run.full,
            retired=retired,
        )
    except runner.ToolFailure as error:
        # Git could not read the parent revision. Judged as a parent without a registry,
        # or without the file, a dropped rule and a changed test would pass unseen.
        gate.status = runner.TOOL_ERROR
        gate.problems.append(str(error))
        return
    found = run.assessment
    gate.data = {
        "counts": found.counts,
        "phase": run.registry["phase"],
        "classification": run.registry["change"]["classification"],
        "new_tests": [f"{link.requirement} {link.test}" for link in found.new_links],
        "exemptions": found.exemptions,
        "notes": found.notes,
    }
    gate.problems = found.problems
    gate.detail = (
        f"{found.counts['active']} active, {found.counts['tests']} test(s), "
        f"{found.counts['new_tests']} new, {found.counts['exemptions']} exemption(s)"
    )
    if found.problems:
        gate.status = runner.FAIL
    elif found.unchecked:
        # Git could not list the changes, so what the classification promises was not
        # checked: no fault of the candidate's, and no pass either.
        gate.status = runner.UNSUPPORTED
        gate.problems = list(found.unchecked)
    else:
        gate.status = runner.PASS


def gate_protected(run: Run, gate: runner.Gate) -> None:
    """Which files that decide a verdict the change touched. Where the profile requires the
    gate, one that changed without the owner's authorization fails it. Where it is advice
    (the shipped profile), nothing is judged and no authorization is asked for: the files
    are listed, for whoever reviews the change to look at first."""
    if not run.parent or run.changed is None:
        gate.status = runner.UNSUPPORTED
        gate.detail = "no parent revision to compare with: not a git repository, or no base"
        return
    policy = run.profile.data["protected"]
    allowed = {row["path"]: row["sha256"] for row in run.authorization["paths"]}
    globs = run.profile.expanded(policy["paths"], run.config)
    additions = run.profile.expanded(policy["append_only"], run.config)
    touched: list[str] = []
    unauthorized: list[dict[str, str]] = []
    for name in run.changed:
        # Append-only: a new file there is the candidate's, one the parent had is guarded.
        guarded = runner.matches(name, globs) or (
            runner.matches(name, additions)
            and runner.file_at(run.root, run.parent, name) is not None
        )
        if not guarded:
            continue
        touched.append(name)
        now = runner.sha256_file(run.root / name) if (run.root / name).is_file() else "deleted"
        if allowed.get(name) != now:
            # What the owner would have to allow, to the byte: theirs to copy or to refuse.
            unauthorized.append({"path": name, "sha256": now})
            gate.problems.append(
                f"{name}: protected, and it differs from the parent revision without the "
                "owner's authorization for this content"
            )
    in_sections: list[str] = []
    for name, sections in policy["sections"].items():
        if name in run.changed:
            in_sections += _section_problems(run, name, sections, allowed)
    gate.problems += in_sections
    gate.data = {"changed": touched, "authorized": sorted(allowed), "unauthorized": unauthorized}
    if gate.required or not gate.problems:
        gate.detail = (
            f"{len(touched)} protected file(s) changed, {len(gate.problems)} without leave"
        )
        gate.status = runner.FAIL if gate.problems else runner.PASS
        return
    # Advice: a list to read, not a finding against the candidate. In a kit that is meant
    # to be changed, most changes to these files are the owner's own work.
    gate.data["review"] = [row["path"] for row in unauthorized] + in_sections
    gate.detail = f"{len(gate.data['review'])} protected file(s) changed: listed, not judged"
    gate.problems = []
    gate.status = runner.PASS


def _section_problems(run: Run, name: str, sections: list[str], allowed: dict) -> list[str]:
    """The protected [sections] of a settings file that differ from the parent revision."""
    current = run.root / name
    # The file's exact bytes, as for every other protected path: reading it as text turns
    # CRLF into LF, and the hash the owner allowed would never be met.
    if allowed.get(name) == (runner.sha256_file(current) if current.is_file() else "deleted"):
        return []
    now = current.read_text("utf-8", errors="replace") if current.is_file() else ""
    before = (runner.file_at(run.root, run.parent, name) or b"").decode("utf-8", errors="replace")
    found = []
    for section in sections:
        pattern = re.compile(SECTION.format(name=re.escape(section)), re.MULTILINE | re.DOTALL)
        old, new = (
            pattern.search(before.replace("\r\n", "\n")),
            pattern.search(now.replace("\r\n", "\n")),
        )
        if (old.group(1).strip() if old else "") != (new.group(1).strip() if new else ""):
            found.append(
                f"{name}: its [{section}] section is protected and differs from the parent revision"
            )
    return found


def gate_red_green(run: Run, gate: runner.Gate) -> None:
    links = [
        link
        for link in (run.assessment.new_links if run.assessment else [])
        if link.evidence == "red_green"
    ]
    if run.assessment is None:
        gate.status = runner.NOT_RUN
        gate.detail = "the requirement registry could not be assessed"
        return
    if not links:
        gate.status = runner.NOT_APPLICABLE
        gate.detail = "no new test asks for red-green evidence"
        return
    if not run.parent:
        gate.status = runner.UNSUPPORTED
        gate.detail = "no parent revision to fail on: not a git repository, or no base"
        return
    assert run.registry is not None
    overlay = red_green.overlay_globs(run.profile, run.config, run.registry)
    outcomes = run.outcomes() or {}
    rows: list[dict] = []
    # The problems that say only that a run on the parent judged nothing.
    broke = 0
    work: Path | None = None
    try:
        for link in links:
            try:
                where = red_green.record_path(
                    runner.runs_folder(run.root, run.profile), link.requirement, link.test
                )
            except runner.UsageError as error:
                # The requirements gate names the id too; here it has no red.
                gate.problems.append(f"{link.requirement} {link.test}: no red: {error}")
                continue
            support = list(run.registry.get("support", []))
            bound = red_green.binding(run.root, run.manifest, support, link.test)
            earlier = red_green.kept_record(where)
            if not red_green.current(earlier, run.parent, bound):
                earlier = None
            record = earlier
            # A quick run trusts a current record; the verdict fails the test on the
            # parent again, whatever a file under artifacts/ says.
            reused = not run.full and earlier is not None and earlier["red"]["qualifies"]
            if not reused:
                if work is None:
                    work = Path(tempfile.mkdtemp(prefix="verify_red_"))
                    red_green.build_parent(run.root, run.parent, run.manifest, overlay, work)
                record = red_green.capture(
                    root=run.root,
                    config=run.config,
                    profile=run.profile,
                    registry=run.registry,
                    manifest=run.manifest,
                    parent=run.parent,
                    requirement=link.requirement,
                    test=link.test,
                    godot=run.godot,
                    work=work,
                )
                runner.write_json(where, red_green.carry(record, earlier))
            assert record is not None
            green = outcomes.get(link.test, suite_inventory.MISSING)
            rows.append(
                {
                    "requirement": link.requirement,
                    "test": link.test,
                    "red": record["red"]["qualifies"],
                    "reason": record["red"]["reason"],
                    "signature": record["red"]["signature"],
                    "chronology": record["chronology"],
                    "reused_record": bool(reused),
                    "green": green,
                    "record": runner.artifact(run.root, where)["path"],
                }
            )
            if not record["red"]["qualifies"]:
                broke += _parent_run_broke(record["red"])
                gate.problems.append(
                    f"{link.requirement} {link.test}: no red: {record['red']['reason']}"
                )
            elif green != suite_inventory.PASSED and (
                run.full or green != suite_inventory.NOT_SELECTED
            ):
                gate.problems.append(
                    f"{link.requirement} {link.test}: red, and '{green}' in this run"
                )
            gate.artifacts.append(runner.artifact(run.root, where))
    except runner.ToolFailure as error:
        gate.status = runner.TOOL_ERROR
        gate.problems.append(str(error))
        return
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
    before = sum(1 for row in rows if row["chronology"] == red_green.BEFORE)
    gate.data = {
        "tests": rows,
        "captured_before_implementation": before,
        "exemptions": run.assessment.exemptions,
    }
    gate.detail = f"{len(rows)} new test(s), {before} with a red captured before the implementation"
    gate.scope = f"against {run.parent[:12]}"
    if not gate.problems:
        gate.status = runner.PASS
    else:
        # A tool that broke on the parent is no finding about a test: only when every
        # problem is of that kind. One test that was judged and has no red fails the gate.
        gate.status = runner.TOOL_ERROR if broke == len(gate.problems) else runner.FAIL


def _parent_run_broke(red: dict) -> bool:
    """True when the run of a test on the parent revision judged nothing because the tool
    broke: it was killed at its limit, or the runner left no report. A test that passed
    there, and a script that did not load, were judged: the candidate puts those right."""
    return red["outcome"] == "timeout" or red["reason"].startswith(runner.NO_REPORT)


def gate_properties(run: Run, gate: runner.Gate) -> None:
    if run.registry is None:
        gate.status = runner.NOT_RUN
        gate.detail = "no requirement registry"
        return
    policy = run.profile.data["properties"]
    rules = run.profile.expanded(policy["rules_scope"], run.config)
    rules_changed = [name for name in run.changed or [] if runner.matches(name, rules)]
    rows, broken = properties.read_log(run.folder / PROPERTY_LOGS)
    found = properties.assess(
        registry=run.registry,
        policy=policy,
        rows=rows,
        broken_rows=broken,
        rules_changed=rules_changed,
        outcomes=run.outcomes(),
        every_test=run.full,
    )
    gate.status, gate.detail, gate.problems, gate.seed = (
        found.status,
        found.detail,
        found.problems,
        found.seed,
    )
    gate.data = {"runs": rows, "rules_changed": rules_changed}


def gate_mutation(run: Run, gate: runner.Gate) -> None:
    try:
        mutants = mutation.load(run.root, mutation.definitions_folder(run.profile, run.config))
    except runner.UsageError as error:
        gate.status = runner.FAIL
        gate.problems.append(str(error))
        return
    assessment = run.assessment
    wanted = [
        link
        for link in (assessment.new_links if assessment else [])
        if link.evidence == "sensitivity"
    ]
    uncovered = _rules_without_a_mutant(run, mutants)
    if not mutants and not wanted and not uncovered:
        gate.status = runner.NOT_APPLICABLE
        gate.detail = "no mutant defined, no new test asks for sensitivity, no rule changed"
        return
    try:
        results = mutation.run(
            root=run.root,
            config=run.config,
            profile=run.profile,
            manifest=run.manifest,
            mutants=mutants,
            godot=run.godot,
            equivalent=mutation.approved_equivalents(run.authorization),
        )
    except runner.ToolFailure as error:
        gate.status = runner.TOOL_ERROR
        gate.problems.append(str(error))
        return
    document = mutation.document(results)
    runner.write_json(run.folder / MUTATION_REPORT, document)
    gate.artifacts.append(runner.artifact(run.root, run.folder / MUTATION_REPORT))
    killers = {test for result in results for test in result.killed_by}
    gate.problems = mutation.gate_problems(results)
    gate.problems += [
        f"{link.requirement} {link.test}: asks for sensitivity evidence and killed no mutant"
        for link in wanted
        if link.test not in killers
    ]
    gate.problems += [
        f"{name}: a rule changed and no critical mutant targets it" for name in uncovered
    ]
    counts = document["counts"]
    gate.data = {
        key: document[key]
        for key in ("counts", "denominator", "score", "unresolved", "conservative_score")
    }
    gate.detail = (
        f"{counts[mutation.KILLED]} killed, {counts[mutation.SURVIVED]} survived, "
        f"{document['unresolved']} unresolved of {len(results)} mutant(s)"
    )
    gate.scope = "every defined mutant"
    only_unresolved = bool(gate.problems) and not mutation.definite_problems(results)
    if not gate.problems:
        gate.status = runner.PASS
    elif only_unresolved and not uncovered and all(link.test in killers for link in wanted):
        gate.status = runner.TOOL_ERROR
    else:
        gate.status = runner.FAIL


def _rules_without_a_mutant(run: Run, mutants: list[mutation.Mutant]) -> list[str]:
    """Changed rule files of a behavioural change that no critical mutant targets."""
    if (
        run.registry is None
        or run.registry["change"]["classification"] not in requirements.BEHAVIORAL
    ):
        return []
    rules = run.profile.expanded(run.profile.data["properties"]["rules_scope"], run.config)
    targeted = {mutant.file for mutant in mutants if mutant.critical}
    return [
        name
        for name in run.changed or []
        if runner.matches(name, rules)
        and name.endswith(".gd")
        and name not in targeted
        and (run.root / name).is_file()
    ]


def gate_runtime(run: Run, gate: runner.Gate) -> None:
    policy = run.profile.data["runtime"]
    if run.assessment is None:
        # No registry was assessed, so nobody knows which scenarios it names: that is no
        # scenario count to fail on, and nothing to play.
        gate.status = runner.NOT_RUN
        gate.detail = "the requirement registry could not be assessed"
        return
    scenarios = run.assessment.scenarios
    if len(scenarios) < policy["scenarios_required"]:
        gate.status = runner.FAIL
        gate.problems.append(
            f"the registry names {len(scenarios)} scenario(s) and the profile asks for "
            f"{policy['scenarios_required']}: a requirement lists the sequence that plays it"
        )
        return
    found = runtime.run(
        root=run.root,
        scenarios=scenarios,
        policy=policy,
        run_folder=run.folder,
        session=f"verify-{run.run_id}",
        pwsh=runner.find_program("pwsh"),
    )
    gate.status, gate.detail, gate.problems = found.status, found.detail, found.problems
    gate.command = found.command
    gate.scope = "ordinary input in a rendered game"
    gate.data = {"scenarios": found.scenarios, "screenshots": found.screenshots, "game": found.game}
    gate.artifacts = [
        {"path": shot["path"], "sha256": shot["sha256"]} for shot in found.screenshots
    ]
    if found.log.is_file():
        gate.artifacts.append(runner.artifact(run.root, found.log))


def gate_complexity(run: Run, gate: runner.Gate) -> None:
    policy = run.profile.data["complexity"]
    scope = run.profile.expanded(policy["scope"], run.config)
    files = [
        name
        for name in run.manifest
        if runner.matches(name, scope) and not name.startswith(f"{run.config.test_root}/")
    ]
    try:
        found = metrics.complexity(run.root, files)
    except runner.ToolFailure as error:
        gate.status = runner.UNSUPPORTED
        gate.detail = str(error)
        return
    over = found.over(policy["max"])
    gate.data = {
        "max": policy["max"],
        "measured": found.measured,
        "unmeasured": found.unmeasured,
        "over": over,
    }
    gate.scope = f"{len(files)} script(s)"
    gate.problems = [f"{row}: over {policy['max']}" for row in over]
    gate.problems += [f"{name}: not measured ({why})" for name, why in found.unmeasured.items()]
    gate.detail = (
        f"{len(found.measured)} measured, {len(found.unmeasured)} not, "
        f"{len(over)} over {policy['max']}"
    )
    if over:
        gate.status = runner.FAIL
    else:
        gate.status = runner.UNSUPPORTED if found.unmeasured else runner.PASS


def gate_coverage(run: Run, gate: runner.Gate) -> None:
    gate.status = runner.UNSUPPORTED
    gate.detail = run.profile.data["coverage"]["reason"]


def gate_crap(run: Run, gate: runner.Gate) -> None:
    gate.status = runner.UNSUPPORTED
    gate.detail = "CRAP needs a coverage fraction for each function, and coverage is not measured"


def gate_identity(run: Run, gate: runner.Gate) -> None:
    after = runner.source_manifest(run.root)
    changed = {
        name for name in set(run.manifest) | set(after) if run.manifest.get(name) != after.get(name)
    }
    # The profile was read before the first listing. One edited in between is in both
    # listings with its new bytes, and the digest would name a profile no gate was held to.
    if run.manifest.get(runner.PROFILE_PATH, run.profile.sha256) != run.profile.sha256:
        changed.add(runner.PROFILE_PATH)
    moved = sorted(changed)
    gate.data = {"changed_during_run": moved}
    gate.detail = f"{len(run.manifest)} input file(s), SHA-256 {runner.digest(run.manifest)[:16]}"
    if moved:
        gate.status = runner.FAIL
        gate.problems = [f"{name}: changed while the run was under way" for name in moved]
    else:
        gate.status = runner.PASS


GATES: dict[str, Callable[[Run, runner.Gate], None]] = {
    "tools": gate_tools,
    "profile": gate_profile,
    "check": gate_check,
    "tests": gate_tests,
    "requirements": gate_requirements,
    "protected": gate_protected,
    "red-green": gate_red_green,
    "properties": gate_properties,
    "mutation": gate_mutation,
    "runtime": gate_runtime,
    "complexity": gate_complexity,
    "coverage": gate_coverage,
    "crap": gate_crap,
    "identity": gate_identity,
}


# --------------------------------------------------------------------------- report


def run_gates(run: Run) -> None:
    left_out = run.left_out
    usable = True
    for entry in run.profile.data["gates"]:
        gate = runner.Gate(entry["name"], bool(entry["required"]))
        run.gates.append(gate)
        if entry["name"] in left_out:
            gate.detail = "left to run --full, or to its own command"
            continue
        if not usable and entry["name"] != "identity":
            gate.detail = "not run: a tool the run needs is missing"
            continue
        gate.started = runner.utc_now()
        began = time.monotonic()
        print(f"{gate.name} ...", end=" ", flush=True)
        try:
            GATES[entry["name"]](run, gate)
            if entry["name"] == "tests":
                keep_inventory(run, gate)
        except runner.UsageError:
            raise
        except (runner.ToolFailure, OSError, KeyError, ValueError) as error:
            gate.status = runner.TOOL_ERROR
            gate.problems.append(f"the gate itself broke: {type(error).__name__}: {error}")
        gate.ended = gate.ended or runner.utc_now()
        if gate.seconds is None:
            gate.seconds = round(time.monotonic() - began, 1)
        print(f"{gate.status} ({gate.seconds:.1f}s)", flush=True)
        if entry["name"] == "tools" and gate.status != runner.PASS:
            usable = False


def report_document(run: Run, started: str) -> dict:
    left_out = run.left_out
    judged = [gate for gate in run.gates if gate.name not in left_out]
    status, code = runner.verdict(judged)
    counts = (run.inventory or {}).get("counts")
    identity = runner.engine_identity(run.godot) if run.godot else {}
    lock = run.root / "uv.lock"
    registry = run.registry or {}
    return {
        "schema_version": runner.SCHEMA_VERSION,
        "tool": runner.REPORT_TOOL,
        "run_id": run.run_id,
        "profile_id": run.profile.id,
        "profile_sha256": run.profile.sha256,
        "mode": run.mode,
        "final": run.full,
        "phase_id": registry.get("phase", ""),
        "spec_sha256": run.assessment.spec_sha256 if run.assessment else "",
        "candidate_commit": runner.head_commit(run.root),
        "candidate_dirty": bool(runner.git(run.root, "status", "--porcelain")),
        "source_tree_sha256": runner.digest(run.manifest),
        "source_files": len(run.manifest),
        "parent_commit": run.parent,
        "engine_binary": identity.get("engine_binary", ""),
        "engine_binary_sha256": identity.get("engine_binary_sha256", ""),
        "engine_version": identity.get("engine_version", ""),
        "dependency_lock_sha256": runner.sha256_file(lock) if lock.is_file() else "",
        "environment_id": runner.environment_id(),
        "started": started,
        "ended": runner.utc_now(),
        "gates": [gate.row() for gate in run.gates],
        "test_counts": {
            "discovered": counts["discovered"]["cases"] if counts else 0,
            "selected": counts["selected"]["cases"] if counts else 0,
            "executed": counts["executed"]["cases"] if counts else 0,
            "skipped": counts["skipped"] if counts else 0,
        },
        "artifacts": [entry for gate in run.gates for entry in gate.artifacts],
        "status": status,
        "exit_code": code,
    }


def print_report(document: dict, where: Path | None) -> None:
    rows = document["gates"]
    width = max(len(row["name"]) for row in rows)
    print()
    print(f"{'Gate':<{width}}  {'Status':<14}  {'Seconds':>7}  Detail")
    print(f"{'----':<{width}}  {'------':<14}  {'-------':>7}  ------")
    for row in rows:
        seconds = "-" if row["seconds"] is None else f"{row['seconds']:.1f}"
        status = row["status"] + ("" if row["required"] else " *")
        print(f"{row['name']:<{width}}  {status:<14}  {seconds:>7}  {row['detail'][:90]}")
    if any(not row["required"] for row in rows):
        print("* advice in this profile: it does not decide the verdict")
    for row in rows:
        if not row["problems"]:
            continue
        print(f"\n----- {row['name']}: {len(row['problems'])} problem(s) -----")
        for problem in row["problems"][:PROBLEMS_SHOWN]:
            print(f"  {problem}")
        if len(row["problems"]) > PROBLEMS_SHOWN:
            print(f"  ... {len(row['problems']) - PROBLEMS_SHOWN} more in the report")
    for row in rows:
        listed = row["data"].get("review", [])
        if not listed:
            continue
        # Not problems: what a reviewer of the change may want to look at first.
        print(f"\n----- {row['name']}: {len(listed)} changed, for review -----")
        for line in listed[:PROBLEMS_SHOWN]:
            print(f"  {line}")
        if len(listed) > PROBLEMS_SHOWN:
            print(f"  ... {len(listed) - PROBLEMS_SHOWN} more in the report")
    shots = [entry for row in rows for entry in row["data"].get("screenshots", [])]
    for shot in shots:
        print(f"Screenshot saved: {shot['path']}")
    if shots:
        print("Open each one: a hash proves which file it is, not that anyone looked.")
    print()
    counts = document["test_counts"]
    summary = (
        f"run {document['run_id']}, profile {document['profile_id']}, "
        f"tree {document['source_tree_sha256'][:12]}, {counts['executed']} of "
        f"{counts['discovered']} test function(s) ran"
    )
    if where is not None:
        print(f"Report: {where}")
    if not document["final"]:
        word = (
            "no problem found" if document["status"] == runner.PASS else document["status"].upper()
        )
        print(f"verify: {word} in a quick run. Not a verdict: run --full gives one ({summary})")
    else:
        word = {runner.PASS: "PASSED", runner.FAIL: "FAILED"}.get(
            document["status"], "INCONCLUSIVE"
        )
        print(f"verify: {word} ({summary})")


# ------------------------------------------------------------------------- commands


def context() -> tuple[Path, kit_config.KitConfig, runner.Profile]:
    try:
        config = kit_config.load()
    except kit_config.ConfigError as error:
        raise runner.UsageError(str(error)) from error
    return config.root, config, runner.load_profile(config.root)


def cmd_run(args: argparse.Namespace) -> int:
    root, config, profile = context()
    parent = runner.resolve_parent(root, args.parent)
    # Before the run's folder is made: a usage error must not use up the run id.
    authorization = load_authorization(args.authorized, root)
    run_id = runner.new_run_id()
    folder = runner.runs_folder(root, profile) / run_id
    if folder.exists():
        raise runner.UsageError(f"the run {run_id} exists already: a run never reuses a folder")
    folder.mkdir(parents=True)
    gate_support.ensure_gdignore(root / "artifacts")
    manifest = runner.source_manifest(root)
    runner.write_json(folder / MANIFEST_NAME, manifest)
    run = Run(
        root=root,
        config=config,
        profile=profile,
        mode=FULL if args.full else CHANGED,
        run_id=run_id,
        folder=folder,
        parent=parent,
        manifest=manifest,
        changed=runner.changed_since(root, parent),
        authorization=authorization,
        args=args,
    )
    started = runner.utc_now()
    print(f"verify: {root} ({run.mode}, profile {profile.id})")
    print(f"parent: {parent or 'none'}; tree: {runner.digest(manifest)[:16]}; run: {run_id}")
    run_gates(run)
    document = report_document(run, started)
    runner.require_fit(
        document, "report", "the report does not fit its own schema", runner.ToolFailure
    )
    runner.write_json(folder / runner.REPORT_NAME, document)
    latest = {"run_id": run_id, "report": f"{run_id}/{runner.REPORT_NAME}"}
    runner.write_json(runner.runs_folder(root, profile) / runner.LATEST_NAME, latest)
    print_report(document, folder / runner.REPORT_NAME)
    return document["exit_code"]


def cmd_report(args: argparse.Namespace) -> int:
    root, _config, profile = context()
    runs = runner.runs_folder(root, profile)
    if not (runs / runner.LATEST_NAME).is_file():
        print("verify: no run to report: run --full makes one", file=sys.stderr)
        return runner.EXIT_FAILED
    latest = runner.read_json(runs / runner.LATEST_NAME)
    path = runs / latest["report"]
    document = runner.read_json(path)
    found = schema.problems(document, "report")
    if found:
        # Not a report this tool wrote: there is no verdict in it to print or to trust.
        print(f"verify: {path} is not a report of a run: {found[0]}", file=sys.stderr)
        return runner.EXIT_FAILED
    now = runner.digest(runner.source_manifest(root))
    stale = []
    if document["source_tree_sha256"] != now:
        stale.append(
            f"it is about the tree {document['source_tree_sha256'][:12]} and the "
            f"tree is now {now[:12]}: the source changed since"
        )
    if document["profile_sha256"] != profile.sha256:
        stale.append("the profile changed since")
    if args.json:
        print(json.dumps(document | {"current": not stale, "stale_because": stale}, indent=2))
    if stale:
        # Its old verdict is not printed: the last line of a report is what holds now.
        # With --json stdout is the one document, which says so itself (`current`).
        said = sys.stderr if args.json else sys.stdout
        print(f"Report: {path}", file=said)
        print(f"verify: STALE: the last report proves nothing now: {'; '.join(stale)}", file=said)
        return runner.EXIT_FAILED
    if not args.json:
        print_report(document, path)
    return int(document["exit_code"])


def cmd_doctor(args: argparse.Namespace) -> int:
    root, config, profile = context()
    if args.profile and args.profile != profile.data["profile"]:
        raise runner.UsageError(
            f"this project holds the profile {profile.data['profile']}, not {args.profile}"
        )
    print(f"verify doctor: {root}")
    print(f"[ok]   profile {profile.id} ({runner.PROFILE_PATH})")
    print(f"       sha256 {profile.sha256}")
    failed = 0
    for name in profile.data["required_tools"]:
        there = (root / name).is_file()
        failed += not there
        print(f"[{'ok' if there else 'FAIL'}]   {name}")
    for name in ("pwsh", "git", "uv"):
        found = runner.find_program(name)
        failed += not found
        print(f"[{'ok' if found else 'FAIL'}]   {name}: {found or 'not found'}")
    try:
        godot = godot_binary.resolve(config)
        identity = runner.engine_identity(godot)
        print(f"[ok]   Godot {identity['engine_version']} (pinned {config.godot_version})")
        print(f"       {godot}")
        print(f"       sha256 {identity['engine_binary_sha256']}")
    except (FileNotFoundError, RuntimeError) as error:
        failed += 1
        print(f"[FAIL] Godot: {str(error).splitlines()[0]}")
    parent = runner.resolve_parent(root, args.parent)
    print(
        f"[{'ok' if parent else 'warn'}]   parent revision: "
        f"{parent or 'none: protected and red-green cannot be judged'}"
    )
    registry = root / profile.data["paths"]["requirements"]
    there = registry.is_file()
    print(
        f"[{'ok' if there else 'warn'}]   requirement registry: "
        f"{profile.data['paths']['requirements']}" + ("" if there else " (not there yet)")
    )
    print("Measured in this profile:")
    radon = metrics.program()
    print(
        "  complexity   "
        + (
            "gdradon cc, per file; a file it cannot read is unmeasured"
            if radon
            else "unsupported: gdradon is not installed"
        )
    )
    print(f"  coverage     unsupported: {profile.data['coverage']['reason']}")
    print("  crap         unsupported: it needs coverage")
    print("  mutation     controlled patches from " + mutation.definitions_folder(profile, config))
    print(
        "  exact step   unsupported: schedule inputs and checkpoints on a clock "
        "(devtools.py capabilities)"
    )
    for entry in profile.data["gates"]:
        print(f"  gate {entry['name']:<13}{'required' if entry['required'] else 'advice'}")
    if failed:
        print(f"verify doctor: NOT READY: {failed} missing")
        return runner.EXIT_INFRASTRUCTURE
    print("verify doctor: READY")
    return runner.EXIT_OK


def cmd_plan(args: argparse.Namespace) -> int:
    root, config, profile = context()
    task = root / args.task
    if not task.is_file():
        raise runner.UsageError(f"the task file {args.task} does not exist")
    pattern = profile.data["requirement_id"]
    released = requirements.task_ids(task.read_text("utf-8", errors="replace"), pattern)
    shown = profile.data["paths"]["requirements"]
    registry = requirements.load(root / shown) or {"requirements": []}
    rows = {row["id"]: row for row in registry["requirements"]}
    parent = runner.resolve_parent(root, args.parent)
    before = runner.file_at(root, parent, shown) if parent else None
    old_links: set[tuple[str, str]] = set()
    if before is not None:
        with contextlib.suppress(runner.UsageError):
            old = requirements.parse(before, shown)
            old_links = {
                (row["id"], requirements.normal(test))
                for row in old["requirements"]
                for test in row["tests"]
            }
    print(f"plan: {args.task} names {len(released)} requirement(s); registry: {shown}")
    todo = 0
    for requirement in released:
        row = rows.get(requirement)
        if row is None:
            todo += 1
            print(
                f"  {requirement}  TODO  not registered: add it with its text, a test "
                "and its evidence"
            )
            continue
        if row["status"] != requirements.ACTIVE:
            print(f"  {requirement}  superseded")
            continue
        if not row["tests"]:
            todo += 1
            print(f"  {requirement}  TODO  no test")
        for test in row["tests"]:
            new = (requirement, requirements.normal(test)) not in old_links
            need = (
                f"new: needs {row['evidence']} evidence" if new else "kept from the parent revision"
            )
            print(f"  {requirement}  {requirements.normal(test)}  ({need})")
    extra = [
        name
        for name in rows
        if name not in released and rows[name]["status"] == requirements.ACTIVE
    ]
    if extra:
        print(f"  active from earlier tasks, still to pass: {', '.join(sorted(extra))}")
    print(f"plan: {todo} requirement(s) of this task still need a registry entry or a test")
    return runner.EXIT_OK


def cmd_red(args: argparse.Namespace) -> int:
    root, config, profile = context()
    parent = runner.resolve_parent(root, args.parent)
    if not parent:
        raise runner.UsageError(
            "no parent revision: red needs a git repository and a base, or --parent"
        )
    registry = requirements.load(root / profile.data["paths"]["requirements"]) or {"support": []}
    godot = godot_binary.resolve(config)
    manifest = runner.source_manifest(root)
    test = requirements.normal(args.test)
    suite, function = requirements.split_test(test)
    script = root / suite
    if (
        not script.is_file()
        or requirements.function_source(script.read_text("utf-8", errors="replace"), function)
        is None
    ):
        raise runner.UsageError(f"{suite} has no test function {function}")
    # Before the test runs: an id that cannot name the record's folder is a usage error.
    where = red_green.record_path(runner.runs_folder(root, profile), args.requirement, test)
    print(f"red: {args.requirement} {test} against {parent[:12]} ...", flush=True)
    record = red_green.capture(
        root=root,
        config=config,
        profile=profile,
        registry=registry,
        manifest=manifest,
        parent=parent,
        requirement=args.requirement,
        test=test,
        godot=godot,
        expect=args.expect or "",
    )
    earlier = red_green.kept_record(where)
    bound = red_green.binding(root, manifest, list(registry.get("support", [])), test)
    if red_green.current(earlier, parent, bound):
        red_green.carry(record, earlier)
    runner.write_json(where, record)
    if args.json:
        print(json.dumps(record, indent=2))
    red = record["red"]
    for line in red["signature"]:
        print(f"  {line}")
    print(f"Record: {where}")
    if red["qualifies"]:
        when = {
            red_green.BEFORE: "captured before the implementation",
            red_green.AFTER: "captured after the implementation",
        }.get(
            record["chronology"],
            "whether before or after the implementation is not known: git could not list "
            "the changes",
        )
        print(f"red: QUALIFIES: it fails on the parent by a failed assertion ({when})")
        return runner.EXIT_OK
    print(f"red: NO RED: {red['reason']}")
    return runner.EXIT_FAILED


def cmd_mutate(args: argparse.Namespace) -> int:
    root, config, profile = context()
    mutants = mutation.load(root, mutation.definitions_folder(profile, config))
    if args.id:
        unknown = sorted(set(args.id) - {mutant.id for mutant in mutants})
        if unknown:
            raise runner.UsageError(f"no mutant has the id {unknown[0]}")
        mutants = [mutant for mutant in mutants if mutant.id in args.id]
    elif not args.all:
        changed = runner.changed_since(root, runner.resolve_parent(root, args.parent))
        if changed is None:
            raise runner.UsageError(
                "git cannot say what changed: name the mutants (--id) or use --all"
            )
        mutants = [mutant for mutant in mutants if mutant.file in changed]
    if not mutants:
        print("mutate: no mutant to run")
        return runner.EXIT_OK
    equivalent = mutation.approved_equivalents(load_authorization(args.authorized, root))
    godot = godot_binary.resolve(config)
    before = runner.source_manifest(root)
    print(
        f"mutate: {len(mutants)} mutant(s), one at a time, in a copy of the candidate ...",
        flush=True,
    )
    results = mutation.run(
        root=root,
        config=config,
        profile=profile,
        manifest=before,
        mutants=mutants,
        godot=godot,
        equivalent=equivalent,
    )
    document = mutation.document(results)
    where = runner.runs_folder(root, profile) / "mutation" / f"{runner.new_run_id()}.json"
    runner.write_json(where, document)
    if args.json:
        print(json.dumps(document, indent=2))
    for result in results:
        mark = "critical" if result.mutant.critical else ""
        print(f"  {result.mutant.id:<32} {result.outcome:<20} {mark:<9} {result.detail[:70]}")
    counts = document["counts"]
    print(
        f"mutate: {counts[mutation.KILLED]} killed, {counts[mutation.SURVIVED]} survived, "
        f"{document['unresolved']} unresolved; score {document['score']} of "
        f"{document['denominator']} "
        f"judged (conservative {document['conservative_score']})"
    )
    print(f"Report: {where}")
    if runner.digest(runner.source_manifest(root)) != runner.digest(before):
        print(
            "mutate: the working tree changed while the mutants ran: nothing above is proven",
            file=sys.stderr,
        )
        return runner.EXIT_INFRASTRUCTURE
    if not mutation.gate_problems(results):
        return runner.EXIT_OK
    definite = mutation.definite_problems(results)
    return runner.EXIT_FAILED if definite else runner.EXIT_INFRASTRUCTURE


def cmd_replay(args: argparse.Namespace) -> int:
    root, _config, profile = context()
    devtools.use_session(args.session)
    trace = Path(args.trace)
    result = replay.run(
        root,
        trace if trace.is_absolute() else root / trace,
        args.timeout,
        runner.runs_folder(root, profile) / replay.BUNDLES,
    )
    if args.json:
        print(json.dumps(result.document(), indent=2))
    for note in result.notes:
        print(f"Note: {note}", file=sys.stderr)
    if result.status == replay.MATCH:
        print(f"replay: MATCH: {result.message}")
        return runner.EXIT_OK
    if result.first_divergence:
        for line in result.first_divergence.get("differences", []):
            print(f"  {line}")
    if result.bundle:
        print(f"Failure bundle: {result.bundle}")
    print(f"replay: {result.status.upper()}: {result.message}")
    # A trace that cannot be played and events that were lost say nothing about the game.
    could_not_judge = result.status in (replay.UNSUPPORTED, replay.EVENTS_LOST)
    return runner.EXIT_INFRASTRUCTURE if could_not_judge else runner.EXIT_FAILED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Is this source tree done? One verdict, tied to the tree it was reached on.",
        epilog="Exit codes: 0 passed, 1 a required gate failed, 2 usage, 3 could not be judged.",
        allow_abbrev=False,
    )
    commands = parser.add_subparsers(dest="command", required=True)

    def add(name: str, handler: Callable, help_text: str) -> argparse.ArgumentParser:
        command = commands.add_parser(name, help=help_text, allow_abbrev=False)
        command.set_defaults(func=handler)
        command.add_argument("--parent", default="", help="the revision to measure against")
        return command

    command = add("doctor", cmd_doctor, "tools, profile and what can be measured here")
    command.add_argument("--profile", help="fail unless the project holds this profile")
    command = add("plan", cmd_plan, "the released requirement ids against the registry")
    command.add_argument("--task", required=True, help="the released task file")
    command = add("red", cmd_red, "prove one test fails on the parent revision")
    command.add_argument("--requirement", required=True, help="the requirement id")
    command.add_argument("--test", required=True, help="<suite path>::<test function>")
    command.add_argument("--expect", help="text the failure must hold")
    command.add_argument("--json", action="store_true", help="print the record as JSON too")
    command = add("run", cmd_run, "run the gates and write the report")
    modes = command.add_mutually_exclusive_group(required=True)
    modes.add_argument("--changed", action="store_true", help="the quick run: never a verdict")
    modes.add_argument("--full", action="store_true", help="every gate: the verdict")
    command.add_argument("--authorized", default="", help="the owner's authorization file")
    command.add_argument("--expect-profile", default="", help="the frozen profile's SHA-256")
    command.add_argument("--seed", type=int, help="the base seed of the property tests")
    command = add("mutate", cmd_mutate, "run controlled mutants in a copy of the candidate")
    modes = command.add_mutually_exclusive_group(required=True)
    modes.add_argument("--changed", action="store_true", help="the mutants of changed files")
    modes.add_argument("--all", action="store_true", help="every defined mutant")
    modes.add_argument("--id", action="append", help="this mutant; may be repeated")
    command.add_argument("--authorized", default="", help="the owner's authorization file")
    command.add_argument("--json", action="store_true", help="print the report as JSON too")
    command = add("replay", cmd_replay, "play a recorded trace in the running game")
    command.add_argument("--trace", required=True, help="the trace file")
    command.add_argument("--timeout", type=float, default=120.0, help="seconds (default 120)")
    command.add_argument(
        "--session", default=os.environ.get(devtools.SESSION_ENV, ""), help="the game's session"
    )
    command.add_argument("--json", action="store_true", help="print the result as JSON too")
    command = add("report", cmd_report, "the last run, if it is still about this tree")
    command.add_argument("--json", action="store_true", help="print the report as JSON")
    return parser


def main(argv: list[str] | None = None) -> int:
    gate_support.plain_output()
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (runner.UsageError, devtools.UsageError) as error:
        print(f"verify: {error}", file=sys.stderr)
        return runner.EXIT_USAGE
    except (runner.ToolFailure, FileNotFoundError, RuntimeError) as error:
        print(f"verify: could not judge: {error}", file=sys.stderr)
        return runner.EXIT_INFRASTRUCTURE
    except devtools.NoResponseError as error:
        print(f"verify: no response: {error}", file=sys.stderr)
        return runner.EXIT_INFRASTRUCTURE


if __name__ == "__main__":
    sys.exit(main())
