"""tools/verify.py: what a gate says when the thing it reads is broken, missing or late.

A tool that broke is `tool_error`, never a pass and never the candidate's failure. No Godot
starts here: the programs a gate would run are stand-ins.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import kit_config  # noqa: E402
import verify  # noqa: E402
from verification import red_green, requirements, runner  # noqa: E402

REPO = TOOLS.parent
SUITE = "extends GdUnitTestSuite\n\n\nfunc test_a() -> void:\n\tassert_bool(true).is_true()\n"
TEST_B = "\n\nfunc test_b() -> void:\n\tassert_bool(true).is_true()\n"
RULES = "test/unit/test_rules.gd"
REGISTRY = "spec/requirements.json"
MUTANTS = "test/mutations/rules.json"


def _git(root: Path, *args: str) -> str:
    # The commits are a fixture's: they need neither the developer's name nor a signing key.
    settings = ["-c", "user.name=Kit Test", "-c", "user.email=kit@example.invalid"]
    settings += ["-c", "commit.gpgsign=false"]
    done = subprocess.run(
        ["git", *settings, *args], cwd=root, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr
    return done.stdout.strip()


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _registry(*tests: str) -> str:
    document = {
        "schema_version": 1,
        "phase": "P01",
        "task": "spec/current.md",
        "change": {"classification": "behavior", "reason": "adds a rule"},
        "requirements": [
            {
                "id": "P01-R01",
                "text": "one is one",
                "status": "active",
                "source": "spec/current.md",
                "tests": [f"{RULES}::{test}" for test in tests],
                "evidence": "red_green",
            }
        ],
        "supersessions": [],
    }
    return json.dumps(document, indent=2) + "\n"


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository with one commit on main: a script, a suite, a registry, the profile."""
    root = tmp_path / "game"
    _write(
        root,
        {
            "project.godot": "[application]\nname=1\n",
            "kit.json": "{}\n",
            "scripts/core/rules.gd": "extends RefCounted\n\n\nfunc one() -> int:\n\treturn 1\n",
            RULES: SUITE,
            MUTANTS: '{"schema_version": 1, "mutants": []}\n',
            "spec/current.md": "- P01-R01: one is one\n",
            REGISTRY: _registry("test_a"),
            runner.PROFILE_PATH: (REPO / runner.PROFILE_PATH).read_text("utf-8"),
            ".gitignore": "/artifacts/\n.godot/\n",
        },
    )
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "start")
    return root


def _run(repo: Path, tmp_path: Path, **overrides: object) -> verify.Run:
    parent = runner.resolve_parent(repo, "main", env={})
    settings: dict = {
        "root": repo,
        "config": kit_config.load(repo),
        "profile": runner.load_profile(repo),
        "mode": verify.FULL,
        "run_id": "t1",
        "folder": tmp_path / "run",
        "parent": parent,
        "manifest": runner.source_manifest(repo),
        "changed": runner.changed_since(repo, parent),
        "authorization": verify.load_authorization("", repo),
        "args": verify.build_parser().parse_args(["run", "--full"]),
    }
    settings.update(overrides)
    return verify.Run(**settings)


def _lose_blob(repo: Path, revision: str, path: str) -> None:
    """Take the bytes of `path` in `revision` out of the repository: its tree still lists
    the file, and git can no longer read it."""
    blob = _git(repo, "rev-parse", f"{revision}:{path}")
    stored = repo / ".git" / "objects" / blob[:2] / blob[2:]
    stored.chmod(0o666)  # git keeps its objects read-only, and Windows deletes no such file
    stored.unlink()


# ------------------------------------------------------------------- the parent revision


def test_a_file_git_cannot_read_is_not_a_file_the_parent_lacks(repo: Path, monkeypatch) -> None:
    start = runner.head_commit(repo)
    assert runner.file_at(repo, start, "kit.json") == b"{}\n"
    # Git says so itself: the revision is read, and it holds no such path.
    assert runner.file_at(repo, start, "nope.txt") is None
    assert runner.file_at(repo, start, "scripts/nowhere/rules.gd") is None
    # A revision git cannot read answers nothing about what it holds.
    with pytest.raises(runner.ToolFailure, match="git cannot read kit.json of the revision 0000"):
        runner.file_at(repo, "0" * 40, "kit.json")
    # The file is in the revision and its bytes are gone: that is not "it had none" either.
    _lose_blob(repo, start, "kit.json")
    with pytest.raises(runner.ToolFailure, match="git cannot read kit.json of the revision"):
        runner.file_at(repo, start, "kit.json")
    assert runner.file_at(repo, start, "nope.txt") is None

    def no_git(*_args: object, **_options: object) -> None:
        raise FileNotFoundError(2, "No such file or directory")

    monkeypatch.setattr(runner.subprocess, "run", no_git)
    with pytest.raises(runner.ToolFailure, match="cannot start git: No such file"):
        runner.file_at(repo, start, "nope.txt")


def test_a_parent_registry_that_cannot_be_read_is_a_tool_error_not_a_first_registry(
    repo: Path, tmp_path: Path
) -> None:
    # The candidate takes test_a away from the rule and puts a new test in its place.
    _write(repo, {RULES: SUITE + TEST_B, REGISTRY: _registry("test_b")})
    run = _run(repo, tmp_path)
    held = runner.Gate("requirements", True)
    verify.gate_requirements(run, held)
    assert held.status == runner.FAIL
    assert any("checked it in the parent revision and no longer does" in p for p in held.problems)
    # The same candidate, and git can no longer read the parent's registry. Taken for a
    # parent without one, the dropped test would never be seen.
    _lose_blob(repo, run.parent, REGISTRY)
    run.assessment = None
    blind = runner.Gate("requirements", True)
    verify.gate_requirements(run, blind)
    assert blind.status == runner.TOOL_ERROR
    assert len(blind.problems) == 1
    assert f"git cannot read {REGISTRY} of the revision {run.parent[:12]}" in blind.problems[0]
    assert run.assessment is None
    assert runner.verdict([blind]) == (runner.INCONCLUSIVE, 3)


def test_a_first_registry_is_still_judged(repo: Path, tmp_path: Path) -> None:
    # The parent is a commit that never had a registry: git says so, and nothing is refused.
    _git(repo, "rm", "--quiet", "--cached", REGISTRY)
    _git(repo, "commit", "--quiet", "--amend", "-m", "start")
    _write(repo, {RULES: SUITE + TEST_B, REGISTRY: _registry("test_a", "test_b")})
    gate = runner.Gate("requirements", True)
    run = _run(repo, tmp_path)
    assert runner.file_at(repo, run.parent, REGISTRY) is None
    verify.gate_requirements(run, gate)
    assert (gate.status, gate.problems) == (runner.PASS, [])
    assert gate.data["new_tests"] == [f"P01-R01 {RULES}::test_a", f"P01-R01 {RULES}::test_b"]


def test_a_mutant_file_git_cannot_read_in_the_parent_is_not_taken_for_a_new_one(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    # Mutant files are append-only: one the parent had is guarded, a new one is the candidate's.
    _write(repo, {MUTANTS: '{"schema_version": 1, "mutants": [], "description": "edited"}\n'})
    run = _run(repo, tmp_path)
    seen = runner.Gate("protected", True)
    verify.gate_protected(run, seen)
    assert seen.status == runner.FAIL and seen.data["changed"] == [MUTANTS]
    # Git cannot say whether the parent had it: that is no leave to edit it.
    _lose_blob(repo, run.parent, MUTANTS)
    monkeypatch.setitem(run.profile.data, "gates", [{"name": "protected", "required": True}])
    verify.run_gates(run)
    assert [gate.status for gate in run.gates] == [runner.TOOL_ERROR]
    assert f"git cannot read {MUTANTS} of the revision" in run.gates[0].problems[0]


# ------------------------------------------------------------------------------ run ids


def test_a_run_id_that_ends_in_a_line_end_names_no_folder() -> None:
    assert runner.new_run_id({runner.RUN_ID_VARIABLE: "pair-3"}) == "pair-3"
    for unsafe in ("pair-3\n", "pair-3\r\n", "\n"):
        with pytest.raises(runner.UsageError, match="letters, digits"):
            runner.new_run_id({runner.RUN_ID_VARIABLE: unsafe})


# ------------------------------------------------------------------------------- check


def _check_writes(monkeypatch, text: str | None) -> None:
    """Stand in for check.ps1: it ends at once, and leaves `text` as its -Report."""

    def ran(command: list[str], _timeout: float, _cwd: Path, _env: object) -> runner.Completed:
        if text is not None:
            Path(command[command.index("-Report") + 1]).write_text(text, encoding="utf-8")
        return runner.Completed(command, 1, "check: FAILED\n", "t0", "t1", 0.1)

    monkeypatch.setattr(runner, "run_process", ran)


def test_a_check_report_that_cannot_be_read_is_a_broken_tool_not_a_usage_error(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    # Cut short by a full disk or a killed process, or not the object a report is.
    for text in ('{"verdict": "passed", "argum', "", "[]", "null"):
        _check_writes(monkeypatch, text)
        run = _run(repo, tmp_path)
        gate = runner.Gate("check", True)
        verify.gate_check(run, gate)
        assert gate.status == runner.TOOL_ERROR, text
        assert len(gate.problems) == 1, text
        assert gate.problems[0].startswith("the report of check.ps1 cannot be read: "), text
        assert run.check_report is None
    # A report that can be read is judged as before: here it names no gate of the profile.
    whole = {
        "verdict": "failed",
        "arguments": {"skip_tests": False, "fix": False, "path": "", "changed": False},
        "gates": [],
    }
    _check_writes(monkeypatch, json.dumps(whole))
    run = _run(repo, tmp_path)
    gate = runner.Gate("check", True)
    verify.gate_check(run, gate)
    assert gate.status == runner.FAIL
    assert "gdlint: check.ps1 no longer runs this gate" in gate.problems
    assert run.check_report == whole
    # No report at all was a tool error already, and says what check.ps1 said last.
    _check_writes(monkeypatch, None)
    gate = runner.Gate("check", True)
    verify.gate_check(_run(repo, tmp_path, folder=tmp_path / "other"), gate)
    assert (gate.status, gate.problems) == (runner.TOOL_ERROR, ["no report: check: FAILED"])


def test_a_run_goes_on_and_reports_after_a_check_report_cut_short(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    _check_writes(monkeypatch, '{"verdict": ')
    run = _run(repo, tmp_path)
    monkeypatch.setitem(run.profile.data, "gates", [{"name": "check", "required": True}])
    verify.run_gates(run)
    assert [(gate.name, gate.status) for gate in run.gates] == [("check", runner.TOOL_ERROR)]
    assert verify.report_document(run, "t0")["exit_code"] == runner.EXIT_INFRASTRUCTURE


# ------------------------------------------------------------------------------ report


def test_a_stale_report_as_json_is_one_json_document_and_still_exit_1(
    repo: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    monkeypatch.setattr(kit_config, "REPO", repo)
    run = _run(repo, tmp_path)
    run.gates = [runner.Gate("identity", True, runner.PASS, started="t0", ended="t1", seconds=0.1)]
    runs = runner.runs_folder(repo, run.profile)
    runner.write_json(runs / "t1" / runner.REPORT_NAME, verify.report_document(run, "t0"))
    runner.write_json(
        runs / runner.LATEST_NAME, {"run_id": "t1", "report": f"t1/{runner.REPORT_NAME}"}
    )
    assert verify.main(["report", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["current"] is True
    _write(repo, {"scripts/core/rules.gd": "extends RefCounted\n# later\n"})
    assert verify.main(["report", "--json"]) == 1
    said = capsys.readouterr()
    # Whoever parses stdout gets the marker, not a parse error after the last brace.
    document = json.loads(said.out)
    assert document["current"] is False
    assert document["stale_because"][0].startswith("it is about the tree ")
    assert "verify: STALE: the last report proves nothing now: it is about" in said.err
    assert "Report: " in said.err
    # For a person nothing moved: the same two lines, on stdout, the last one the verdict.
    assert verify.main(["report"]) == 1
    said = capsys.readouterr()
    lines = said.out.strip().splitlines()
    assert lines[-2].startswith("Report: ")
    assert lines[-1].startswith("verify: STALE: the last report proves nothing now: it is about")
    assert said.err == ""


# --------------------------------------------------------------------------- red-green


def _suite_run(
    case: str = "failed", *, code: int | None = 1, written: bool = True, **report: object
) -> runner.SuiteRun:
    """How one test function ended on the parent, as tools/test_shards.py reports it."""
    process = runner.Completed(["python", "test_shards.py"], code, "usage: nope\n", "t0", "t1", 1.0)
    if not written:
        return runner.SuiteRun(process, None)
    failed = case != "passed"
    function = str(report.pop("function", "test_a"))
    failure = {
        "suite": f"res://{RULES}",
        "case": function,
        "kind": "failed",
        "detail": "Expecting: 2 but was 1",
    }
    document: dict = {
        "exit_code": code,
        "counts": {"executed": {"suites": 1, "cases": 1}, "failed": int(failed)},
        "suites": [{"path": f"res://{RULES}", "cases": {function: case}}],
        "failures": [failure] if failed else [],
        "never_reported": [],
        "broken_shards": ["shard 0: exit 100"] if failed else [],
    }
    document.update(report)
    return runner.SuiteRun(process, document)


def _red_green(
    repo: Path, tmp_path: Path, monkeypatch, on_parent: dict[str, runner.SuiteRun]
) -> runner.Gate:
    """The red-green gate of a full run in which every test passed, with `on_parent`
    saying how each new test function ended on the parent revision."""

    def ran(_copy: Path, _suites: list[str], *, cases: list[str], **_rest: object):
        return on_parent[cases[0]]

    monkeypatch.setattr(runner, "run_suite", ran)
    monkeypatch.setattr(red_green, "build_parent", lambda *_args: [])
    links = [requirements.Link("P01-R01", f"{RULES}::{name}", "red_green") for name in on_parent]
    passed = dict.fromkeys(on_parent, "passed")
    run = _run(
        repo,
        tmp_path,
        registry=json.loads(_registry(*on_parent)),
        assessment=requirements.Assessment(new_links=links),
        inventory={"suites": [{"path": f"res://{RULES}", "cases": passed}]},
    )
    gate = runner.Gate("red-green", True)
    verify.gate_red_green(run, gate)
    return gate


def test_a_parent_run_that_broke_is_a_tool_error_and_a_test_that_ran_there_is_judged(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    _write(repo, {RULES: SUITE + TEST_B})

    def judge(on_parent: dict[str, runner.SuiteRun]) -> runner.Gate:
        return _red_green(repo, tmp_path, monkeypatch, on_parent)

    red = judge({"test_a": _suite_run()})
    assert (red.status, red.problems) == (runner.PASS, [])
    # The runner left no report, or was killed at its limit: nothing was asserted on the
    # parent, so nothing is known about the test. That is the tool's failure.
    dead = judge({"test_a": _suite_run(code=2, written=False)})
    assert dead.status == runner.TOOL_ERROR
    assert dead.problems == [
        f"P01-R01 {RULES}::test_a: no red: the test runner wrote no report (exit 2): usage: nope"
    ]
    assert dead.data["tests"][0]["red"] is False
    hung = judge({"test_a": _suite_run(code=None, written=False)})
    assert hung.status == runner.TOOL_ERROR
    assert "no red: the run timed out" in hung.problems[0]
    assert runner.verdict([hung]) == (runner.INCONCLUSIVE, 3)
    # The test ran on the parent and passed, or never got as far as its assertion: judged,
    # and the candidate's to put right.
    green = judge({"test_a": _suite_run("passed", code=0)})
    assert green.status == runner.FAIL and "passes on the parent revision" in green.problems[0]
    unloaded = judge({"test_a": _suite_run(broken_shards=["shard 0: 'Parse Error' in output"])})
    assert unloaded.status == runner.FAIL and "did not load" in unloaded.problems[0]
    silent = judge({"test_a": _suite_run(never_reported=[f"res://{RULES}"])})
    assert silent.status == runner.FAIL and "never reported" in silent.problems[0]
    # One test that could not be judged does not hide one that was, and failed.
    both = judge(
        {
            "test_a": _suite_run(code=2, written=False),
            "test_b": _suite_run("passed", code=0, function="test_b"),
        }
    )
    assert both.status == runner.FAIL and len(both.problems) == 2


# ---------------------------------------------------------------------------- identity


def test_a_profile_that_changed_before_the_input_files_were_listed_fails_identity(
    repo: Path, tmp_path: Path
) -> None:
    steady = runner.Gate("identity", True)
    verify.gate_identity(_run(repo, tmp_path), steady)
    assert (steady.status, steady.data) == (runner.PASS, {"changed_during_run": []})
    # The run reads its profile first and lists the input files after. A profile edited in
    # between is in both listings with its new bytes: the listings agree, and the digest
    # would name a profile the gates were never held to.
    profile = runner.load_profile(repo)
    path = repo / runner.PROFILE_PATH
    path.write_bytes(path.read_bytes().replace(b'"max": 12', b'"max": 99'))
    late = _run(repo, tmp_path, profile=profile)
    assert late.manifest[runner.PROFILE_PATH] != profile.sha256
    gate = runner.Gate("identity", True)
    verify.gate_identity(late, gate)
    assert gate.status == runner.FAIL
    assert gate.data == {"changed_during_run": [runner.PROFILE_PATH]}
    assert gate.problems == [f"{runner.PROFILE_PATH}: changed while the run was under way"]


def test_a_classification_git_could_not_check_is_no_pass_and_no_fault(
    repo: Path, tmp_path: Path
) -> None:
    """A refactor promises that no test changed. Without the list of what changed that was
    not checked: the candidate is not at fault, and the gate does not pass either."""
    document = json.loads(_registry("test_a"))
    document["change"] = {"classification": "refactor", "reason": "moves code, changes nothing"}
    _write(repo, {REGISTRY: json.dumps(document, indent=2) + "\n"})
    seen = runner.Gate("requirements", True)
    verify.gate_requirements(_run(repo, tmp_path), seen)
    assert (seen.status, seen.problems) == (runner.PASS, [])
    blind = runner.Gate("requirements", True)
    verify.gate_requirements(_run(repo, tmp_path, changed=None), blind)
    assert blind.status == runner.UNSUPPORTED
    assert len(blind.problems) == 1 and "refactor" in blind.problems[0]
    assert runner.verdict([blind]) == (runner.INCONCLUSIVE, 3)
