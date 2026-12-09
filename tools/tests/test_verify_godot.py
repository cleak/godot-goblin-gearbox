"""tools/verification against a real Godot: a red on the parent revision, mutants in a
copy, and what tools/check.ps1 hands the verdict.

One copy of the kit with the sample game (_sample_game.py), committed once, is the parent
revision of every test here. The candidate adds a rule ("a move is one cell") the way a
change would: a test, the code, and beside them a test that cannot load against the old
code.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest
from _gate_fixtures import NEEDS_PWSH, REPO, clean_env, real_godot
from _sample_game import sample_project
from test_check_gate import _project as stub_project

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import kit_config  # noqa: E402
import test_shards  # noqa: E402
import verify  # noqa: E402
from verification import mutation, red_green, runner  # noqa: E402

# Besides the kit's own tests, which a copy of the sample game never holds.
LEFT_OUT = ("docs/", ".github/", ".claude/", "spec/")
ONE_CELL_RULE = "\tif absi(direction.x) + absi(direction.y) != 1:\n\t\treturn false\n"
ONE_CELL_TEST = """extends GdUnitTestSuite
## A move is one cell.

const LAMPS: Array[Vector2i] = []


func test_a_longer_move_is_refused() -> void:
	var board: Board = Board.new(Vector2i(5, 5), Vector2i(1, 1), LAMPS)
	assert_bool(board.move(Vector2i(2, 0))).is_false()
	assert_that(board.player).is_equal(Vector2i(1, 1))


func test_a_step_still_moves() -> void:
	var board: Board = Board.new(Vector2i(5, 5), Vector2i(1, 1), LAMPS)
	assert_bool(board.move(Vector2i.RIGHT)).is_true()
"""
NEW_API_TEST = """extends GdUnitTestSuite
## Asks the board something the parent revision cannot answer.


func test_dark_lamps_are_counted() -> void:
	var lamps: Array[Vector2i] = [Vector2i.ZERO]
	assert_int(Board.new(Vector2i(2, 2), Vector2i.ZERO, lamps).dark_count()).is_equal(1)
"""
DARK_COUNT = "\n\nfunc dark_count() -> int:\n\treturn _lamps.size() - lit_count()\n"

pytestmark = [pytest.mark.real_godot, NEEDS_PWSH]


def _git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=Kit Test", "-c", "user.email=kit@example.invalid"]
    done = subprocess.run(
        ["git", *identity, *args], cwd=root, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr


@pytest.fixture(scope="module")
def game(tmp_path_factory: pytest.TempPathFactory) -> dict:
    """The sample game with the kit, one commit old, and a candidate change on top."""
    godot = real_godot()
    if godot is None:
        pytest.skip("no Godot resolves here: run tools/install_godot.ps1 or set GODOT_BIN")
    root = tmp_path_factory.mktemp("verify") / "game"
    sample_project(root, LEFT_OUT)
    (root / ".gitattributes").write_text("* text=auto eol=lf\n", encoding="utf-8")
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "parent")
    parent = runner.head_commit(root)
    board = root / "scripts" / "core" / "board.gd"
    before = board.read_text(encoding="utf-8")
    after = before.replace(
        "\tvar target: Vector2i = player + direction\n",
        ONE_CELL_RULE + "\tvar target: Vector2i = player + direction\n",
    )
    assert after != before
    board.write_text(after + DARK_COUNT, encoding="utf-8", newline="\n")
    for name, text in (("test_one_cell.gd", ONE_CELL_TEST), ("test_dark_count.gd", NEW_API_TEST)):
        (root / "test" / "unit" / name).write_text(text, encoding="utf-8", newline="\n")
    config = kit_config.load(root)
    profile = runner.load_profile(root)
    return {
        "root": root,
        "godot": godot,
        "parent": parent,
        "config": config,
        "profile": profile,
        "board_before": before,
    }


def _capture(game: dict, test: str, work: Path, expect: str = "") -> dict:
    return red_green.capture(
        root=game["root"],
        config=game["config"],
        profile=game["profile"],
        registry={"support": []},
        manifest=runner.source_manifest(game["root"]),
        parent=game["parent"],
        requirement="P02-R01",
        test=test,
        godot=game["godot"],
        expect=expect,
        work=work,
    )


def test_a_real_red_qualifies_and_a_test_that_cannot_load_or_already_passes_does_not(
    game: dict, tmp_path: Path
) -> None:
    root = game["root"]
    manifest = runner.source_manifest(root)
    overlay = red_green.overlay_globs(game["profile"], game["config"], {"support": []})
    work = tmp_path / "parent"
    red_green.build_parent(root, game["parent"], manifest, overlay, work)
    # The copy holds the candidate's tests and the parent's rules.
    assert (work / "test" / "unit" / "test_one_cell.gd").is_file()
    assert "absi(direction.x)" not in (work / "scripts" / "core" / "board.gd").read_text("utf-8")

    red = _capture(game, "test/unit/test_one_cell.gd::test_a_longer_move_is_refused", work)
    assert red["red"]["qualifies"], red["red"]
    assert red["red"]["outcome"] == "failed"
    assert any("test_one_cell.gd" in line for line in red["red"]["signature"])
    # The rule was written before this red was captured: the record says so.
    assert red["chronology"] == red_green.AFTER
    assert red["production_changed_at_capture"] == ["scripts/core/board.gd"]
    assert red["parent_commit"] == game["parent"]

    passes = _capture(game, "test/unit/test_one_cell.gd::test_a_step_still_moves", work)
    assert not passes["red"]["qualifies"]
    assert "passes on the parent revision" in passes["red"]["reason"]

    # A method the parent does not have: the suite does not load, and that is no red.
    unloaded = _capture(game, "test/unit/test_dark_count.gd::test_dark_lamps_are_counted", work)
    assert not unloaded["red"]["qualifies"]
    assert unloaded["red"]["outcome"] == "not_run"
    assert "did not load or raised a script error" in unloaded["red"]["reason"]

    wrong = _capture(
        game, "test/unit/test_one_cell.gd::test_a_longer_move_is_refused", work, "no such text"
    )
    assert not wrong["red"]["qualifies"] and "expected signature" in wrong["red"]["reason"]

    # Captured with the rules as the parent has them, the same red is "before".
    board = root / "scripts" / "core" / "board.gd"
    with_rule = board.read_text(encoding="utf-8")
    board.write_text(game["board_before"], encoding="utf-8", newline="\n")
    try:
        first = _capture(game, "test/unit/test_one_cell.gd::test_a_longer_move_is_refused", work)
    finally:
        board.write_text(with_rule, encoding="utf-8", newline="\n")
    assert first["red"]["qualifies"] and first["chronology"] == red_green.BEFORE
    # Nothing of this touched the working tree.
    assert runner.digest(runner.source_manifest(root)) == runner.digest(manifest)


def test_mutants_run_in_a_copy_and_each_outcome_is_its_own(game: dict) -> None:
    root = game["root"]
    before = runner.source_manifest(root)
    mutants = [
        mutation.Mutant(
            id="edge-lets-you-out",
            file="scripts/core/board.gd",
            find="\tif not contains(target):\n",
            replace="\tif false:\n",
            fault="boundary",
            critical=True,
            tests=["test/unit/test_board.gd"],
        ),
        # No test reads the lamp's colour: the mutant lives.
        mutation.Mutant(
            id="lamp-colour",
            file="scripts/game/game.gd",
            find='Color("f2a93b")',
            replace='Color("f2a93c")',
            fault="presentation",
            critical=False,
            tests=["test/unit/test_board.gd"],
        ),
        mutation.Mutant(
            id="does-not-compile",
            file="scripts/core/board.gd",
            find="\tmoves += 1\n",
            replace="\tmoves += \n",
            fault="broken-patch",
            critical=False,
            tests=["test/unit/test_board.gd"],
        ),
        mutation.Mutant(
            id="outside-the-rules",
            file="tools/kit_config.gd",
            find="extends",
            replace="extend",
            fault="not-production",
            critical=False,
        ),
    ]
    results = mutation.run(
        root=root,
        config=game["config"],
        profile=game["profile"],
        manifest=before,
        mutants=mutants,
        godot=game["godot"],
        equivalent={},
    )
    outcome = {result.mutant.id: result for result in results}
    assert outcome["edge-lets-you-out"].outcome == mutation.KILLED, outcome["edge-lets-you-out"]
    killers = outcome["edge-lets-you-out"].killed_by
    assert "test/unit/test_board.gd::test_the_edge_blocks_a_move_and_does_not_count_it" in killers
    assert outcome["lamp-colour"].outcome == mutation.SURVIVED, outcome["lamp-colour"]
    assert outcome["does-not-compile"].outcome == mutation.INVALID
    assert "does not compile" in outcome["does-not-compile"].detail
    # Never applied: the profile lets a mutant change the game's scripts and nothing else.
    assert outcome["outside-the-rules"].outcome == mutation.INVALID
    assert "outside what the profile lets a mutant change" in outcome["outside-the-rules"].detail
    assert mutation.gate_problems(results) == [
        f"{name}: invalid_compile ({outcome[name].detail})"
        for name in ("does-not-compile", "outside-the-rules")
    ]
    # The owner's word turns that survivor, and only that one, into an approved equivalent.
    again = mutation.run(
        root=root,
        config=game["config"],
        profile=game["profile"],
        manifest=before,
        mutants=mutants[1:2],
        godot=game["godot"],
        equivalent={"lamp-colour": "one step of blue the eye cannot tell"},
    )
    assert again[0].outcome == mutation.EQUIVALENT
    assert "the eye cannot tell" in again[0].detail
    # The working tree is as it was: every patch went into the copy.
    assert runner.source_manifest(root) == before


def test_the_runner_says_what_it_found_chose_and_ran(game: dict) -> None:
    root = game["root"]
    report = root / "artifacts" / "inventory.json"
    done = subprocess.run(
        [
            sys.executable,
            str(root / "tools" / "test_shards.py"),
            "test/unit/test_one_cell.gd",
            "--case",
            "test_a_step_still_moves",
            "--inventory",
            "artifacts/inventory.json",
        ],
        cwd=root.parent,
        env=clean_env(GODOT_BIN=game["godot"]),
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    held = json.loads(report.read_text(encoding="utf-8"))
    assert (held["tool"], held["mode"], held["exit_code"]) == ("test_shards.py", "paths", 0)
    assert held["counts"]["discovered"] == {"suites": 1, "cases": 2}
    assert held["counts"]["executed"] == {"suites": 1, "cases": 1}
    assert held["suites"][0]["cases"] == {
        "test_a_longer_move_is_refused": "not selected",
        "test_a_step_still_moves": "passed",
    }
    assert held["suites"][0]["reason"] == "named on the command line"
    # A file that is not this tool's is never replaced.
    report.write_text('{"tool": "something else"}', encoding="utf-8")
    refused = subprocess.run(
        [
            sys.executable,
            str(root / "tools" / "test_shards.py"),
            "test/unit",
            "--inventory",
            "artifacts/inventory.json",
        ],
        cwd=root.parent,
        env=clean_env(GODOT_BIN=game["godot"]),
        capture_output=True,
        text=True,
        check=False,
    )
    assert refused.returncode == 2
    assert "would replace a file that is no test inventory" in refused.stderr
    report.unlink()


def _stub_run(root: Path, folder: Path, godot: str) -> verify.Run:
    return verify.Run(
        root=root,
        config=kit_config.load(root),
        profile=runner.load_profile(REPO),
        mode=verify.FULL,
        run_id="stub",
        folder=folder,
        parent="",
        manifest={},
        changed=None,
        authorization=verify.load_authorization("", root),
        args=verify.build_parser().parse_args(["run", "--full"]),
        godot=godot,
    )


def test_a_gate_check_skipped_and_a_run_with_no_test_cannot_pass(
    tmp_path: Path, monkeypatch
) -> None:
    """The stand-in project of test_check_gate.py: its gates pass or are skipped because
    their tools are not there, and its test runner runs no test. tools/check.ps1 calls
    that a pass. The profile does not."""
    # The gate points the runner's module at the project it judges: put that back after.
    monkeypatch.setattr(test_shards, "CONFIG", test_shards.CONFIG)
    root, env = stub_project(tmp_path)
    folder = root / "artifacts" / "verify" / "stub"
    folder.mkdir(parents=True)
    run = _stub_run(root, folder, env["GODOT_BIN"])
    check = runner.Gate("check", True)
    verify.gate_check(run, check)
    assert check.status == runner.FAIL
    assert check.exit_code == 0  # check.ps1 itself was content
    by_name = {row["name"]: row["status"] for row in check.data["gates"]}
    assert by_name["gdlint"] == runner.PASS
    # Skipped for the reason the profile declared in advance: no subject, no failure.
    assert by_name["shader-lint"] == runner.NOT_APPLICABLE
    assert by_name["pytest"] == runner.NOT_APPLICABLE
    # Skipped because the tool is gone: that is how a gate would be dodged.
    assert by_name["scenes"] == runner.FAIL
    assert (
        "wall-clock: skipped (tools/check_test_wallclock.py not present), and the profile "
        "requires it" in check.problems
    )
    assert run.check_report is not None
    assert run.check_report["tests"] == {"runner": "test.ps1", "reports": "artifacts/check/gdunit"}
    # The stub "ran the tests" and exited 0. Nothing ran: no verdict can rest on that.
    (root / "test" / "unit").mkdir(parents=True)
    suite = "extends GdUnitTestSuite\n\n\nfunc test_x() -> void:\n\tpass\n"
    (root / "test" / "unit" / "test_x.gd").write_text(suite, encoding="utf-8")
    tests = runner.Gate("tests", True)
    verify.gate_tests(run, tests)
    assert tests.status == runner.FAIL
    assert tests.problems[0] == "no test case ran"
    assert "res://test/unit/test_x.gd: never reported" in tests.problems[1]
