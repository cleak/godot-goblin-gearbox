"""tools/verify.py gate_tests: the record of the tests that check.ps1 -Report left, read back.

No Godot and no check.ps1 start here: the gate reads files a test wrote.
"""

from __future__ import annotations

import copy
import json
import sys
import types
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import kit_config  # noqa: E402
import suite_inventory  # noqa: E402
import test_shards  # noqa: E402
import verify  # noqa: E402
from verification import runner  # noqa: E402

TEST = "\n\n\nfunc test_x() -> void:\n\tpass\n"
REPORTS = "artifacts/check/gdunit"
INVENTORY = "artifacts/check/tests.json"


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _run(root: Path, evidence: dict, *, full: bool) -> types.SimpleNamespace:
    """What gate_tests reads of a verify.Run, and nothing else of one."""
    row = {"name": "tests", "result": "pass", "detail": ""}
    return types.SimpleNamespace(
        root=root,
        config=kit_config.load(root),
        full=full,
        inventory=None,
        check_report={"gates": [row], "tests": evidence},
    )


def _judged(run: types.SimpleNamespace) -> runner.Gate:
    gate = runner.Gate("tests", True)
    verify.gate_tests(run, gate)
    return gate


def _results(*suites: tuple[str, str]) -> str:
    """A gdUnit4 results.xml: one passed test_x for each (folder, file stem)."""
    rows = "".join(
        f'<testsuite name="{stem}" package="res://{folder}" tests="1" failures="0" errors="0" '
        f'time="0.1"><testcase name="test_x" time="0.1"/></testsuite>'
        for folder, stem in suites
    )
    return f"<testsuites>{rows}</testsuites>\n"


def test_two_suites_that_report_under_one_inherited_name_each_keep_their_result(
    tmp_path: Path,
) -> None:
    """A suite whose tests are all inherited reports under its base's file name. Two of
    them in one folder are two results with one name: one of the two was "never reported"
    in a full verification, though both ran and passed."""
    _write(
        tmp_path,
        {
            "project.godot": "",
            "test/support/contract.gd": "class_name Contract\nextends GdUnitTestSuite" + TEST,
            "test/unit/test_first.gd": "extends Contract\n",
            "test/unit/test_second.gd": "extends Contract\n",
            "test/unit/test_own.gd": "extends Contract" + TEST,
        },
    )
    ran = [
        ("test/support", "contract"),
        ("test/unit", "contract"),
        ("test/unit", "test_own"),
        ("test/unit", "contract"),
    ]
    _write(tmp_path, {f"{REPORTS}/report_1/results.xml": _results(*ran)})
    runner_before = test_shards.CONFIG
    run = _run(tmp_path, {"runner": "test.ps1", "reports": REPORTS}, full=True)
    gate = _judged(run)
    assert (gate.status, gate.problems) == (runner.PASS, [])
    assert gate.data["counts"]["executed"] == {"suites": 4, "cases": 4}
    assert all(row["reported"] for row in run.inventory["suites"])
    # One result short: one of the two is left without, and the gate names that one alone.
    _write(tmp_path, {f"{REPORTS}/report_1/results.xml": _results(*ran[:3])})
    gate = _judged(_run(tmp_path, {"runner": "test.ps1", "reports": REPORTS}, full=True))
    assert gate.status == runner.FAIL
    assert gate.problems == [
        "res://test/unit/test_second.gd: never reported (it did not load, or ran no test)"
    ]
    # The runner's module is a library here: the project it works on is as it was.
    assert test_shards.CONFIG is runner_before


def test_an_inventory_file_that_is_not_one_is_a_tool_error_and_is_not_kept(tmp_path: Path) -> None:
    """The gate stored what it read before it looked at it. A file without
    `counts.discovered` then broke the gate, and the report after it: no verdict at all."""
    suite = "res://test/unit/test_a.gd"
    _write(tmp_path, {"project.godot": "", "test/unit/test_a.gd": "extends GdUnitTestSuite" + TEST})
    config = kit_config.load(tmp_path)
    good = suite_inventory.build(
        config, [suite], {suite: "it changed"}, {suite: {"test_x": "passed"}}
    )
    evidence = {"runner": "test_shards.py", "report": INVENTORY}

    def judged(document: object) -> tuple[runner.Gate, types.SimpleNamespace]:
        _write(tmp_path, {INVENTORY: json.dumps(document)})
        run = _run(tmp_path, evidence, full=False)
        return _judged(run), run

    gate, run = judged(good)
    assert (gate.status, gate.problems) == (runner.PASS, [])
    assert run.inventory == {"counts": good["counts"], "suites": good["suites"]}

    def without(*keys: str) -> dict:
        broken = copy.deepcopy(good)
        held = broken
        for key in keys[:-1]:
            held = held[key]
        del held[keys[-1]]
        return broken

    no_cases = copy.deepcopy(good)
    del no_cases["suites"][0]["cases"]
    misfits = {
        '"counts.discovered" must hold "suites" and "cases"': without("counts", "discovered"),
        '"counts.skipped" must be a count': without("counts", "skipped"),
        '"suites" must be a list': dict(good, suites={}),
        '"suites[0].cases" must be an object': no_cases,
        "it is no JSON object": [good],
    }
    for said, document in misfits.items():
        gate, run = judged(document)
        assert gate.status == runner.TOOL_ERROR, said
        assert len(gate.problems) == 1, gate.problems
        assert gate.problems[0].startswith("the record of the tests cannot be read: "), said
        assert said in gate.problems[0]
        # Nothing for the gates after this one, or the run's report, to trip over.
        assert run.inventory is None, said
