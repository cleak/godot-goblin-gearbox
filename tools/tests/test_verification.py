"""tools/verification: the rules a verdict is held to, each with the case it must refuse.

No Godot starts here: tools/tests/test_verify_godot.py runs the same rules against one.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest
from _sample_game import SAMPLE_GAME

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import kit_config  # noqa: E402
import suite_inventory  # noqa: E402
import verify  # noqa: E402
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

REPO = TOOLS.parent
SUITE = "extends GdUnitTestSuite\n\n\nfunc test_a() -> void:\n\tassert_bool(true).is_true()\n"
SHA = "a" * 64


def _git(root: Path, *args: str) -> None:
    # The commits are a fixture's: they need neither the developer's name nor a signing key.
    settings = ["-c", "user.name=Kit Test", "-c", "user.email=kit@example.invalid"]
    settings += ["-c", "commit.gpgsign=false"]
    done = subprocess.run(
        ["git", *settings, *args], cwd=root, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr


def _write(root: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repository with one commit on main: a script, a suite, a settings file."""
    root = tmp_path / "game"
    _write(
        root,
        {
            "project.godot": "[application]\nname=1\n\n[debug]\nstrict=2\n\n[input]\nkeys=3\n",
            "kit.json": "{}\n",
            "scripts/core/rules.gd": "extends RefCounted\n\n\nfunc one() -> int:\n\treturn 1\n",
            "test/unit/test_rules.gd": SUITE,
            "test/mutations/rules.json": '{"schema_version": 1, "mutants": []}\n',
            ".gitignore": "/artifacts/\n.godot/\n",
        },
    )
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "start")
    return root


def test_a_fixture_commit_needs_no_signing_key(tmp_path: Path, monkeypatch) -> None:
    """A developer who signs every commit, with a key this process cannot reach: the
    fixture's commit failed, and with it every test that asks for `repo`."""
    settings = tmp_path / "gitconfig"
    settings.write_text(
        "[commit]\n\tgpgsign = true\n[gpg]\n\tprogram = no-such-signing-program\n",
        encoding="utf-8",
        newline="\n",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(settings))
    root = tmp_path / "game"
    _write(root, {"kit.json": "{}\n"})
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "start")
    assert len(runner.head_commit(root)) == 40


# ------------------------------------------------------------------------- schema


def test_every_shipped_schema_uses_only_keywords_the_validator_checks() -> None:
    names = sorted(path.name.removesuffix(".schema.json") for path in schema.SCHEMAS.glob("*.json"))
    assert names == [
        "authorization",
        "findings",
        "mutations",
        "profile",
        "property_run",
        "red_green",
        "report",
        "requirements",
        "schedule",
        "trace",
    ]
    for name in names:
        # Walks the whole schema: an unknown keyword raises, wherever it hides.
        _walk(schema.load(name), schema.load(name))


def _walk(node: object, root: dict) -> None:
    if isinstance(node, list):
        for item in node:
            _walk(item, root)
    if not isinstance(node, dict):
        return
    # Every node, also one that holds no keyword the validator knows: that one, skipped,
    # is the node that can only be wrong.
    schema._check(None, {key: value for key, value in node.items() if key != "$ref"}, root, "", [])
    for key, value in node.items():
        if key in ("properties", "$defs"):
            for child in value.values():
                _walk(child, root)
        elif key in ("items", "additionalProperties", "anyOf"):
            _walk(value, root)


def test_the_walk_checks_a_schema_node_that_holds_no_keyword_it_knows() -> None:
    """{"format": "date"} for an optional key: no value reaches it until a file has that
    key, and a walk that looked only at nodes with a known keyword passed it by."""
    root = {"type": "object", "properties": {"description": {"format": "date"}}}
    with pytest.raises(schema.SchemaError, match="does not check: format"):
        _walk(root, root)
    listed = {"type": "array", "items": {"anyOf": [{"type": "string"}, {"contentEncoding": "x"}]}}
    with pytest.raises(schema.SchemaError, match="does not check: contentEncoding"):
        _walk(listed, listed)
    # Words about a value, and no rule at all, are a schema this validator reads.
    fine = {"type": "object", "properties": {"note": {"description": "words"}, "any": {}}}
    _walk(fine, fine)


def test_a_schema_keyword_nobody_checks_is_an_error_not_a_pass() -> None:
    with pytest.raises(schema.SchemaError, match="does not check: format"):
        schema._check("x", {"type": "string", "format": "date"}, {}, "", [])
    with pytest.raises(schema.SchemaError, match="cannot follow"):
        schema._check("x", {"$ref": "other.json#/x"}, {}, "", [])


def test_the_shipped_profile_and_the_sample_registry_fit_their_schemas() -> None:
    assert runner.load_profile(REPO).data["profile"] == "B1"
    registry = requirements.load(SAMPLE_GAME / "spec" / "requirements.json")
    assert registry is not None and len(registry["requirements"]) == 5
    document = json.loads((SAMPLE_GAME / "test" / "mutations" / "board.json").read_text("utf-8"))
    assert schema.problems(document, "mutations") == []
    lamp = SAMPLE_GAME / "test" / "sequences" / "lamp.schedule.json"
    schedule = json.loads(lamp.read_text("utf-8"))
    assert schema.problems(schedule, "schedule") == []
    assert schema.problems(schedule | {"events": [{"tick": 0}]}, "schedule") == [
        "events[0]: missing 'action'",
        "events[0]: missing 'pressed'",
        "events[0].tick: must be 1 or more, got 0",
    ]


def test_schema_problems_name_the_place_and_the_rule() -> None:
    registry = {
        "schema_version": 1,
        "phase": "P01",
        "task": "spec/current.md",
        "change": {"classification": "rewrite", "reason": "x"},
        "requirements": [
            {
                "id": "P01-R01",
                "text": "t",
                "status": "active",
                "source": "s",
                "tests": ["test_x.gd"],
                "evidence": "red_green",
                "extra": True,
            }
        ],
    }
    found = schema.problems(registry, "requirements")
    assert any(line.startswith("change.classification: must be one of") for line in found)
    assert "requirements[0]: unknown key 'extra'" in found
    assert any(
        line.startswith("requirements[0].tests[0]: 'test_x.gd' does not match") for line in found
    )
    assert schema.problems(True, "requirements") == ["the document: must be object, got true"]
    # In JSON true is no number.
    assert schema.problems({"schema_version": True}, "report")[0].startswith(
        "the document: missing"
    )


def test_true_is_no_one_for_a_const_or_an_enum() -> None:
    """Python holds True == 1: a profile whose schema_version was `true` fitted "const": 1."""
    profile = json.loads((REPO / runner.PROFILE_PATH).read_text("utf-8"))
    assert schema.problems(profile, "profile") == []
    assert schema.problems(profile | {"schema_version": True}, "profile") == [
        "schema_version: must be 1"
    ]
    # 1 is 1 however it is written.
    assert schema.problems(profile | {"schema_version": 1.0}, "profile") == []
    refused: list[str] = []
    schema._check(True, {"enum": [0, 1]}, {}, "", refused)
    schema._check(False, {"const": 0}, {}, "", refused)
    schema._check(1, {"enum": [True, "one"]}, {}, "", refused)
    schema._check([1, True], {"const": [1, 1]}, {}, "", refused)
    assert refused == [
        "the document: must be one of 0, 1; got true",
        "the document: must be 0",
        'the document: must be one of true, "one"; got 1',
        "the document: must be [1, 1]",
    ]
    fits: list[str] = []
    schema._check(1, {"enum": [0, 1]}, {}, "", fits)
    schema._check(True, {"enum": [False, True]}, {}, "", fits)
    schema._check({"a": [False, 2]}, {"const": {"a": [False, 2]}}, {}, "", fits)
    assert fits == []


def test_a_test_may_be_registered_with_res_before_its_path(repo: Path) -> None:
    """`red --test` takes res://test/unit/test_x.gd::test_y; the registry refused it."""
    plain = "test/unit/test_rules.gd::test_a"
    spelled = _registry(properties=[dict(PROMISE, test=f"res://{plain}")])
    spelled["requirements"][0]["tests"] = [f"res://{plain}"]
    assert schema.problems(spelled, "requirements") == []
    # One test under both spellings: the same link, the same row of the inventory.
    passed = _inventory(repo, {"res://test/unit/test_rules.gd": {"test_a": "passed"}})
    found = _assess(repo, spelled, parent=_registry(), inventory=passed)
    assert [link.test for link in found.links] == [plain]
    assert found.new_links == []
    assert [line for line in found.problems if "adds no test" not in line] == []
    assert _properties([_row()], spelled).status == runner.PASS
    # Listed under both, it is one check listed twice.
    spelled["requirements"][0]["tests"] = [f"res://{plain}", plain]
    assert schema.problems(spelled, "requirements") == []
    twice = _assess(repo, spelled)
    assert twice.problems == [f"P01-R01: the test {plain} is listed twice"]
    assert [link.test for link in twice.links] == [plain]
    # No other scheme, and the prefix once.
    for odd in (f"user://{plain}", f"res://res://{plain}", f"res:/{plain}"):
        spelled["requirements"][0]["tests"] = [odd]
        assert schema.problems(spelled, "requirements") != [], odd


# ----------------------------------------------------------------------- identity


def test_globs_stay_in_a_folder_unless_they_say_otherwise() -> None:
    assert runner.matches("tools/ci/x.py", ["tools/**"])
    assert runner.matches("tools/x.py", ["tools/**"])
    assert not runner.matches("tools2/x.py", ["tools/**"])
    assert runner.matches("scripts/core/a.gd", ["scripts/**/*.gd"])
    assert runner.matches("scripts/a.gd", ["scripts/**/*.gd"])
    assert not runner.matches("scripts/a.gdshader", ["scripts/**/*.gd"])
    assert runner.matches("AGENTS.md", ["AGENTS.md"]) and not runner.matches(
        "docs/AGENTS.md", ["AGENTS.md"]
    )
    assert not runner.matches("a/b.gd", ["*.gd"])


def test_the_digest_follows_every_input_and_no_output(repo: Path) -> None:
    first = runner.source_manifest(repo)
    assert sorted(first) == [
        ".gitignore",
        "kit.json",
        "project.godot",
        "scripts/core/rules.gd",
        "test/mutations/rules.json",
        "test/unit/test_rules.gd",
    ]
    # Reports, caches and the import folder are outputs: they never move the digest.
    _write(
        repo,
        {"artifacts/verify/x/report.json": "{}", ".godot/cache": "x", "a/__pycache__/b.pyc": "x"},
    )
    assert runner.digest(runner.source_manifest(repo)) == runner.digest(first)
    # An untracked script is an input all the same.
    _write(repo, {"scripts/new.gd": "extends Node\n"})
    assert "scripts/new.gd" in runner.source_manifest(repo)
    assert runner.digest(runner.source_manifest(repo)) != runner.digest(first)
    (repo / "scripts" / "new.gd").unlink()
    # One byte of one tracked file moves it, and a deleted file is no input any more.
    (repo / "scripts" / "core" / "rules.gd").write_bytes(b"extends RefCounted\r\n")
    assert runner.digest(runner.source_manifest(repo)) != runner.digest(first)
    (repo / "scripts" / "core" / "rules.gd").unlink()
    assert "scripts/core/rules.gd" not in runner.source_manifest(repo)


def test_without_git_the_fixed_outputs_still_stay_out(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {"a.gd": "x", "artifacts/r.json": "{}", ".godot/c": "x", ".venv/p": "x", "b/c.gd": "y"},
    )
    # Not a repository (and none above it that would list these): every file but outputs.
    if runner.git(tmp_path, "rev-parse", "--show-toplevel") is None:
        assert runner.source_files(tmp_path) == ["a.gd", "b/c.gd"]


def test_the_digest_is_of_paths_and_bytes_in_byte_order() -> None:
    manifest = {"b": "2" * 64, "a": "1" * 64}
    expected = runner.sha256_bytes(f"a\0{'1' * 64}\nb\0{'2' * 64}\n".encode())
    assert runner.digest(manifest) == expected
    assert runner.digest({"a": "1" * 64}) != expected


def test_the_parent_is_the_named_revision_or_where_the_branch_left_main(repo: Path) -> None:
    start = runner.head_commit(repo)
    assert runner.resolve_parent(repo, env={}) == start
    _git(repo, "checkout", "--quiet", "-b", "work")
    _write(repo, {"scripts/core/rules.gd": "extends RefCounted\n"})
    _git(repo, "commit", "--quiet", "-am", "work")
    assert runner.resolve_parent(repo, env={}) == start
    assert runner.resolve_parent(repo, "HEAD", env={}) == runner.head_commit(repo)
    assert runner.resolve_parent(repo, env={runner.PARENT_VARIABLE: "main"}) == start
    with pytest.raises(runner.UsageError, match="names no commit"):
        runner.resolve_parent(repo, "no-such-branch", env={})
    assert runner.changed_since(repo, start) == ["scripts/core/rules.gd"]
    assert runner.file_at(repo, start, "kit.json") == b"{}\n"
    assert runner.file_at(repo, start, "nope.txt") is None


def test_a_run_id_is_a_safe_folder_name() -> None:
    assert runner.new_run_id({runner.RUN_ID_VARIABLE: "pair-3.attempt_2"}) == "pair-3.attempt_2"
    with pytest.raises(runner.UsageError, match="letters, digits"):
        runner.new_run_id({runner.RUN_ID_VARIABLE: "../escape"})
    assert runner.RUN_ID.match(runner.new_run_id({}))
    assert runner.new_run_id({}) != runner.new_run_id({})


def test_the_verdict_fails_on_a_failure_and_is_inconclusive_on_anything_unjudged() -> None:
    def gates(*statuses: str, required: bool = True) -> list[runner.Gate]:
        return [runner.Gate(f"g{index}", required, status) for index, status in enumerate(statuses)]

    assert runner.verdict(gates(runner.PASS, runner.NOT_APPLICABLE)) == (runner.PASS, 0)
    assert runner.verdict(gates(runner.PASS, runner.FAIL, runner.TOOL_ERROR)) == (runner.FAIL, 1)
    # A required gate that was skipped, could not be measured or broke is never a pass.
    for unjudged in (runner.NOT_RUN, runner.UNSUPPORTED, runner.TOOL_ERROR):
        assert runner.verdict(gates(runner.PASS, unjudged)) == (runner.INCONCLUSIVE, 3)
    # Advice does not decide.
    advice = gates(runner.FAIL, runner.UNSUPPORTED, required=False)
    assert runner.verdict(gates(runner.PASS) + advice) == (runner.PASS, 0)


# ---------------------------------------------------------------------- inventory


def _inventory(root: Path, outcomes: dict, selected: list[str] | None = None) -> dict:
    config = kit_config.load(root)
    suites = ["res://test/unit/test_rules.gd"]
    chosen = dict.fromkeys(suites if selected is None else selected, "every suite")
    return suite_inventory.build(config, suites, chosen, outcomes)


def test_a_test_that_was_found_and_never_ran_fails_certification(repo: Path) -> None:
    _write(repo, {"test/unit/test_rules.gd": SUITE + "\n\nfunc test_b() -> void:\n\tpass\n"})
    ran_one = _inventory(repo, {"res://test/unit/test_rules.gd": {"test_a": "passed"}})
    assert ran_one["counts"]["discovered"]["cases"] == 2
    assert ran_one["counts"]["executed"]["cases"] == 1
    assert suite_inventory.problems(ran_one, every_suite=True) == [
        "res://test/unit/test_rules.gd::test_b: missing"
    ]
    both = {"test_a": "passed", "test_b": "passed"}
    assert (
        suite_inventory.problems(
            _inventory(repo, {"res://test/unit/test_rules.gd": both}), every_suite=True
        )
        == []
    )
    skipped = {"test_a": "passed", "test_b": "skipped"}
    found = suite_inventory.problems(
        _inventory(repo, {"res://test/unit/test_rules.gd": skipped}), every_suite=True
    )
    assert found == ["res://test/unit/test_rules.gd::test_b: skipped"]


def test_zero_tests_and_a_suite_that_never_reported_fail_certification(repo: Path) -> None:
    silent = _inventory(repo, {})
    found = suite_inventory.problems(silent, every_suite=True)
    assert found[0] == "no test case ran"
    assert (
        "res://test/unit/test_rules.gd: never reported (it did not load, or ran no test)" in found
    )
    # A full run that left a suite out did not run every suite.
    left_out = _inventory(repo, {}, selected=[])
    assert "res://test/unit/test_rules.gd: not run (not selected)" in suite_inventory.problems(
        left_out, every_suite=True
    )
    # A suite with no test function is no proof of anything.
    _write(repo, {"test/unit/test_rules.gd": "extends GdUnitTestSuite\n"})
    empty = _inventory(repo, {"res://test/unit/test_rules.gd": {}})
    assert (
        "res://test/unit/test_rules.gd: a suite with no test function"
        in suite_inventory.problems(empty, every_suite=True)
    )


def test_a_parameterized_function_takes_its_worst_case() -> None:
    assert suite_inventory.worst("passed", "failed") == "failed"
    assert suite_inventory.worst("error", "failed") == "error"
    assert suite_inventory.worst("skipped", "passed") == "skipped"


# ------------------------------------------------------------------- requirements


def _registry(**overrides: object) -> dict:
    registry: dict = {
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
                "tests": ["test/unit/test_rules.gd::test_a"],
                "evidence": "red_green",
            }
        ],
        "supersessions": [],
    }
    registry.update(overrides)
    return registry


def _assess(
    repo: Path, registry: dict, parent: dict | None = None, **options: object
) -> requirements.Assessment:
    _write(
        repo,
        {"spec/current.md": "- P01-R01: one is one\n"}
        if not (repo / "spec" / "current.md").is_file()
        else {},
    )
    settings: dict = {
        "root": repo,
        "pattern": "^P[0-9]{2}-R[0-9]{2}$",
        "test_root": "test",
        "parent": parent,
        "parent_file": lambda name: runner.file_at(repo, "HEAD", name),
        "changed": [],
        "inventory": None,
        "every_test": True,
    }
    settings.update(options)
    return requirements.assess(registry, **settings)


def test_a_registry_that_holds_has_no_problem_and_lists_its_new_tests(repo: Path) -> None:
    found = _assess(repo, _registry())
    assert found.problems == []
    assert [(link.requirement, link.test) for link in found.new_links] == [
        ("P01-R01", "test/unit/test_rules.gd::test_a")
    ]
    assert found.counts["active"] == 1 and found.counts["new_tests"] == 1
    assert len(found.spec_sha256) == 64
    # The same registry in the parent: nothing is new, so a behaviour change adds nothing.
    again = _assess(repo, _registry(), parent=_registry())
    assert again.new_links == []
    assert any("classified 'behavior' and adds no test" in line for line in again.problems)


def test_every_released_id_is_registered_and_every_test_exists(repo: Path) -> None:
    _write(repo, {"spec/current.md": "- P01-R01: one\n- P01-R02: two (see XP01-R09x, not an id)\n"})
    found = _assess(repo, _registry())
    assert found.problems == ["P01-R02: named in spec/current.md and not registered"]
    missing = _registry()
    missing["requirements"][0]["tests"] = [
        "test/unit/test_rules.gd::test_gone",
        "test/unit/nope.gd::test_a",
    ]
    lines = _assess(repo, missing).problems
    assert "P01-R01: test/unit/test_rules.gd has no test function test_gone" in lines
    assert "P01-R01: test/unit/nope.gd does not exist" in lines
    bare = _registry()
    bare["requirements"][0]["tests"] = []
    assert "P01-R01: an active requirement with no test" in _assess(repo, bare).problems
    odd = _registry()
    odd["requirements"].append(dict(odd["requirements"][0], id="R-1"))
    assert any(line.startswith("R-1: not a requirement id") for line in _assess(repo, odd).problems)


def test_a_linked_test_must_have_run_and_passed(repo: Path) -> None:
    failed = _inventory(repo, {"res://test/unit/test_rules.gd": {"test_a": "failed"}})
    found = _assess(repo, _registry(), inventory=failed)
    assert "P01-R01: test/unit/test_rules.gd::test_a is 'failed' in this run" in found.problems
    passed = _inventory(repo, {"res://test/unit/test_rules.gd": {"test_a": "passed"}})
    assert _assess(repo, _registry(), inventory=passed).problems == []
    # A quick run that did not select the suite says so and does not fail on it.
    unselected = _inventory(repo, {}, selected=[])
    quick = _assess(repo, _registry(), inventory=unselected, every_test=False)
    assert quick.problems == [] and "was not selected" in quick.notes[0]
    assert _assess(repo, _registry(), inventory=unselected).problems != []


def test_deleting_a_rule_or_its_test_fails_and_superseding_it_does_not(repo: Path) -> None:
    parent = _registry()
    gone = _registry(requirements=[])
    gone["change"]["classification"] = "refactor"
    assert any(
        "active in the parent revision and gone" in line
        for line in _assess(repo, gone, parent).problems
    )
    # The same rule with its test swapped for another: a check was dropped.
    _write(repo, {"test/unit/test_rules.gd": SUITE + "\n\nfunc test_b() -> void:\n\tpass\n"})
    swapped = _registry()
    swapped["requirements"][0]["tests"] = ["test/unit/test_rules.gd::test_b"]
    lines = _assess(repo, swapped, parent).problems
    assert any(
        "test_a checked it in the parent revision and no longer does" in line for line in lines
    )
    # The owner's authorization retires exactly that test.
    retired = {"test/unit/test_rules.gd::test_a"}
    assert not any(
        "no longer does" in line
        for line in _assess(repo, swapped, parent, retired=retired).problems
    )
    # Superseded openly: the old rule stays in the registry with an entry that says by what.
    _write(repo, {"spec/current.md": "- P01-R01: one\n- P02-R01: one is two\n"})
    replaced = _registry()
    replaced["requirements"][0]["status"] = "superseded"
    replaced["requirements"].append(
        dict(parent["requirements"][0], id="P02-R01", tests=["test/unit/test_rules.gd::test_b"])
    )
    lines = _assess(repo, replaced, parent).problems
    assert lines == ["P01-R01: superseded, and no entry of 'supersessions' says by what"]
    replaced["supersessions"] = [
        {
            "old": "P01-R01",
            "new": "P02-R01",
            "reason": "P02 changes the rule",
            "source": "spec/current.md",
        }
    ]
    assert _assess(repo, replaced, parent).problems == []
    replaced["supersessions"][0]["new"] = "P09-R09"
    assert _assess(repo, replaced, parent).problems == [
        "P01-R01: superseded by P09-R09, which is no active requirement"
    ]


def test_a_refactor_may_not_touch_a_test_of_the_parent(repo: Path) -> None:
    parent = _registry()
    refactor = _registry()
    refactor["change"] = {"classification": "refactor", "reason": "tidy"}
    assert _assess(repo, refactor, parent, changed=["scripts/core/rules.gd"]).problems == []
    # A comment after the function and a new test beside it leave the old test as it was.
    _write(
        repo,
        {"test/unit/test_rules.gd": SUITE + "\n\n## About b.\nfunc test_b() -> void:\n\tpass\n"},
    )
    assert _assess(repo, refactor, parent, changed=["test/unit/test_rules.gd"]).problems == []
    # A changed expectation is a behaviour change, whatever the classification says.
    _write(repo, {"test/unit/test_rules.gd": SUITE.replace("is_true", "is_false")})
    lines = _assess(repo, refactor, parent, changed=["test/unit/test_rules.gd"]).problems
    assert len(lines) == 1 and "test/unit/test_rules.gd::test_a is not as it was" in lines[0]
    docs = _registry()
    docs["change"] = {"classification": "docs", "reason": "words"}
    lines = _assess(repo, docs, parent, changed=["README.md", "scripts/core/rules.gd"]).problems
    assert lines == ["the change is classified 'docs' and changes scripts/core/rules.gd"]


def test_an_exemption_is_counted_and_needs_its_acceptance_scenario(repo: Path) -> None:
    exempt = _registry()
    exempt["requirements"][0]["evidence"] = "exemption"
    assert "P01-R01: evidence 'exemption' needs an 'exemption'" in _assess(repo, exempt).problems
    exempt["requirements"][0]["exemption"] = {
        "reason": "an integration slice",
        "acceptance": "test/sequences/a.json",
    }
    found = _assess(repo, exempt)
    assert found.exemptions == ["P01-R01"] and found.counts["exemptions"] == 1
    assert any(
        "acceptance scenario test/sequences/a.json does not exist" in line
        for line in found.problems
    )


def test_the_acceptance_scenario_of_an_exemption_is_played_with_the_scenarios(repo: Path) -> None:
    """Named by the exemption alone it was counted, and no gate was handed it to run."""
    _write(repo, {"test/sequences/a.json": "{}", "test/sequences/b.json": "{}"})
    exempt = _registry()
    exempt["requirements"][0]["evidence"] = "exemption"
    exempt["requirements"][0]["exemption"] = {
        "reason": "an integration slice",
        "acceptance": "test/sequences/a.json",
    }
    found = _assess(repo, exempt)
    assert found.problems == []
    assert found.scenarios == ["test/sequences/a.json"] and found.counts["scenarios"] == 1
    # Listed under 'scenarios' as well, it is played once.
    exempt["requirements"][0]["scenarios"] = ["test/sequences/b.json", "test/sequences/a.json"]
    assert _assess(repo, exempt).scenarios == ["test/sequences/a.json", "test/sequences/b.json"]
    # A file that is not there is a problem, and nothing to play.
    exempt["requirements"][0]["exemption"]["acceptance"] = "test/sequences/gone.json"
    missing = _assess(repo, exempt)
    assert len(missing.problems) == 1 and "gone.json does not exist" in missing.problems[0]
    assert "test/sequences/gone.json" not in missing.scenarios


def test_a_behaviour_change_needs_a_test_the_parent_did_not_already_hold(repo: Path) -> None:
    """A second requirement linked to a test of the parent is a new link and no new test:
    it passed before the behaviour changed."""
    _write(repo, {"spec/current.md": "- P01-R01: one is one\n- P01-R02: one stays one\n"})
    parent = _registry()
    linked = _registry()
    linked["requirements"].append(
        dict(parent["requirements"][0], id="P01-R02", evidence="sensitivity")
    )
    found = _assess(repo, linked, parent)
    assert [link.requirement for link in found.new_links] == ["P01-R02"]
    assert found.problems == [
        "the change is classified 'behavior' and every test it adds to a requirement is in "
        "the parent revision exactly as it is now (test/unit/test_rules.gd::test_a): a "
        "changed behaviour needs a test written or changed for it"
    ]
    # The test changed with the behaviour, or was written for it.
    _write(repo, {"test/unit/test_rules.gd": SUITE.replace("is_true", "is_false")})
    assert _assess(repo, linked, parent).problems == []
    _write(repo, {"test/unit/test_rules.gd": SUITE + "\n\nfunc test_b() -> void:\n\tpass\n"})
    assert len(_assess(repo, linked, parent).problems) == 1
    linked["requirements"][1]["tests"] = ["test/unit/test_rules.gd::test_b"]
    assert _assess(repo, linked, parent).problems == []
    # A change that says it changed no behaviour may map an old test to a rule.
    linked["requirements"][1]["tests"] = ["test/unit/test_rules.gd::test_a"]
    linked["change"] = {"classification": "refactor", "reason": "maps a rule to its test"}
    assert _assess(repo, linked, parent).problems == []


def test_a_classification_that_needs_the_changed_files_is_unchecked_without_them(
    repo: Path,
) -> None:
    """Git could not list what changed: 'docs' and 'refactor' were let through unread."""
    for kind in ("refactor", "format", "docs"):
        registry = _registry()
        registry["change"] = {"classification": kind, "reason": "says so"}
        blind = _assess(repo, registry, _registry(), changed=None)
        said = (
            f"the change is classified '{kind}' and what differs from the parent revision is "
            "not known (no parent revision, or git could not list it): the classification "
            "was not checked"
        )
        assert said in blind.notes, kind
        assert (blind.unchecked, blind.problems) == ([said], []), kind
        # A list git gave is an answer, also an empty one.
        seen = _assess(repo, registry, _registry(), changed=[])
        assert (seen.unchecked, seen.problems, seen.notes) == ([], [], []), kind
    # 'behavior' is held to the links alone.
    assert _assess(repo, _registry(), changed=None).unchecked == []


def test_two_tests_of_a_requirement_may_not_share_one_red_record(repo: Path) -> None:
    """Their record paths are the same file: the second red was written over the first."""
    one, other = "test/unit/a/b_c.gd::test_a", "test/unit/a_b/c.gd::test_a"
    _write(repo, {"test/unit/a/b_c.gd": SUITE, "test/unit/a_b/c.gd": SUITE})
    runs = repo / "artifacts" / "verify"
    assert red_green.record_path(runs, "P01-R01", one) == red_green.record_path(
        runs, "P01-R01", other
    )
    shared = _registry()
    shared["requirements"][0]["tests"] = [one, other]
    assert _assess(repo, shared).problems == [
        f"P01-R01: the red records of {one} and {other} would be one file "
        "(test_unit_a_b_c__test_a.json), each written over the other: rename one of the two "
        "test functions"
    ]
    # Evidence that keeps no record has no file to share.
    shared["requirements"][0]["evidence"] = "sensitivity"
    assert _assess(repo, shared).problems == []
    # And a record of one is never current for the other: the same function text, the
    # same parent, another test.
    manifest = runner.source_manifest(repo)
    bound = red_green.binding(repo, manifest, [], one)
    record = {"kind": "red_green", "parent_commit": "abc", **bound}
    assert red_green.current(record, "abc", bound)
    assert not red_green.current(record, "abc", red_green.binding(repo, manifest, [], other))


def test_a_function_is_compared_without_what_only_follows_it() -> None:
    text = (
        "var x: int = 1\n\n\nfunc test_a() -> void:\n\tpass  \n\n\n"
        "## About b.\nfunc test_b() -> void:\n\tpass\n"
    )
    assert requirements.function_source(text, "test_a") == "func test_a() -> void:\n\tpass"
    assert (
        requirements.function_source(text.replace("\n", "\r\n"), "test_a")
        == "func test_a() -> void:\n\tpass"
    )
    assert requirements.function_source(text, "test_c") is None
    assert (
        requirements.function_source("static func test_a() -> void:\n\tpass\n", "test_a")
        is not None
    )
    assert requirements.function_sha256(text, "test_c") == ""
    assert requirements.function_sha256(text, "test_a") != requirements.function_sha256(
        text, "test_b"
    )
    assert requirements.split_test("res://test\\unit/t.gd::test_x") == ("test/unit/t.gd", "test_x")
    assert requirements.task_ids(
        "P01-R02 then P01-R01, P01-R02 again; AP01-R03", "^P[0-9]{2}-R[0-9]{2}$"
    ) == [
        "P01-R02",
        "P01-R01",
    ]


# ---------------------------------------------------------------------- red-green


def _suite_run(
    case: str = "failed", *, kind: str = "failed", code: int | None = 1, **report: object
) -> runner.SuiteRun:
    process = runner.Completed(["python", "test_shards.py"], code, "last line\n", "t0", "t1", 1.0)
    document: dict | None = {
        "exit_code": code,
        "counts": {"executed": {"suites": 1, "cases": 1}, "failed": int(case != "passed")},
        "suites": [{"path": "res://test/unit/test_rules.gd", "cases": {"test_a": case}}],
        "failures": []
        if case == "passed"
        else [
            {
                "suite": "res://test/unit/test_rules.gd",
                "case": "test_a",
                "kind": kind,
                "detail": "Expecting: 2 but was 1",
            }
        ],
        "never_reported": [],
        "broken_shards": [] if case == "passed" else ["shard 0: exit 100"],
    }
    document.update(report)
    return runner.SuiteRun(process, document)


def test_only_a_failed_assertion_on_the_parent_is_a_red() -> None:
    red = red_green.judge(_suite_run(), "test/unit/test_rules.gd", "test_a")
    assert red.qualifies and red.outcome == "failed" and red.signature == ["Expecting: 2 but was 1"]
    passes = red_green.judge(_suite_run("passed", code=0), "test/unit/test_rules.gd", "test_a")
    assert not passes.qualifies and "passes on the parent revision" in passes.reason
    error = red_green.judge(_suite_run("error", kind="error"), "test/unit/test_rules.gd", "test_a")
    assert not error.qualifies and "not by a failed assertion" in error.reason
    skipped = red_green.judge(_suite_run("skipped"), "test/unit/test_rules.gd", "test_a")
    assert not skipped.qualifies


def test_a_script_that_did_not_load_an_empty_run_and_a_dead_runner_are_no_red() -> None:
    parse = _suite_run(broken_shards=["shard 0: 'Parse Error' in output"])
    found = red_green.judge(parse, "test/unit/test_rules.gd", "test_a")
    assert not found.qualifies and "did not load or raised a script error" in found.reason
    runtime_error = _suite_run(broken_shards=["shard 0: 'SCRIPT ERROR' in output"])
    assert not red_green.judge(runtime_error, "test/unit/test_rules.gd", "test_a").qualifies
    silent = _suite_run(never_reported=["res://test/unit/test_rules.gd"])
    assert "never reported" in red_green.judge(silent, "test/unit/test_rules.gd", "test_a").reason
    empty = _suite_run(counts={"executed": {"suites": 0, "cases": 0}, "failed": 0})
    assert red_green.judge(empty, "test/unit/test_rules.gd", "test_a").reason == "no test case ran"
    dead = runner.SuiteRun(runner.Completed(["x"], 2, "usage: nope\n", "t0", "t1", 0.1), None)
    assert "wrote no report (exit 2): usage: nope" in red_green.judge(dead, "t.gd", "test_a").reason
    hung = runner.SuiteRun(runner.Completed(["x"], None, "", "t0", "t1", 300.0), None)
    assert red_green.judge(hung, "t.gd", "test_a").outcome == "timeout"
    other = red_green.judge(_suite_run(), "test/unit/test_rules.gd", "test_other")
    assert not other.qualifies and other.outcome == "missing"


def test_an_expected_signature_must_be_in_the_failure() -> None:
    assert red_green.judge(_suite_run(), "test/unit/test_rules.gd", "test_a", "but was 1").qualifies
    wrong = red_green.judge(_suite_run(), "test/unit/test_rules.gd", "test_a", "but was 7")
    assert not wrong.qualifies and "no failure text holds" in wrong.reason


def test_a_red_record_is_bound_to_the_parent_the_test_and_the_overlay(repo: Path) -> None:
    manifest = runner.source_manifest(repo)
    overlay = ["test/**", "tools/**"]
    support = ["test/helpers/**"]
    test = "test/unit/test_rules.gd::test_a"
    bound = red_green.binding(repo, manifest, support, test)
    record = {"kind": "red_green", "parent_commit": "abc", **bound}
    assert red_green.current(record, "abc", bound)
    assert not red_green.current(record, "def", bound)
    assert not red_green.current(None, "abc", bound)
    # The next test written beside it, and a mutant file, leave the record as it is.
    _write(
        repo,
        {
            "test/unit/test_rules.gd": SUITE + "\n\nfunc test_b() -> void:\n\tpass\n",
            "test/unit/test_more.gd": SUITE,
            "test/mutations/more.json": "{}",
        },
    )
    assert red_green.binding(repo, runner.source_manifest(repo), support, test) == bound
    # A support file is part of what made it red.
    _write(repo, {"test/helpers/adapter.gd": "extends RefCounted\n"})
    helped = red_green.binding(repo, runner.source_manifest(repo), support, test)
    assert helped["support_sha256"] != bound["support_sha256"]
    assert not red_green.current(record, "abc", helped)
    # The test function changed: the red was of another test.
    _write(repo, {"test/unit/test_rules.gd": SUITE.replace("is_true", "is_false")})
    moved = red_green.binding(repo, runner.source_manifest(repo), support, test)
    assert moved["test_function_sha256"] != bound["test_function_sha256"]
    assert not red_green.current(record, "abc", moved)
    assert red_green.production_changes(
        ["scripts/core/rules.gd", "test/unit/test_rules.gd", "tools/x.gd", "README.md"], overlay
    ) == ["scripts/core/rules.gd"]
    path = red_green.record_path(
        repo / "artifacts" / "verify", "P01-R01", "test/unit/test_rules.gd::test_a"
    )
    assert path.as_posix().endswith(
        "artifacts/verify/evidence/P01-R01/test_unit_test_rules__test_a.json"
    )
    # The id comes from a command line or the registry: it names one folder, or nothing.
    for unsafe in ("../../scripts", "P01/R01", "..", ""):
        with pytest.raises(runner.UsageError, match="cannot name a folder"):
            red_green.record_path(repo / "artifacts" / "verify", unsafe, test)
    # A record a killed run left half written is no record: the red is captured again.
    assert red_green.kept_record(path) is None
    path.parent.mkdir(parents=True)
    path.write_text('{"kind": "red_green", "parent', encoding="utf-8")
    assert red_green.kept_record(path) is None
    whole = {
        **record,
        "schema_version": 1,
        "requirement": "P01-R01",
        "test": test,
        "parent_commit": "c" * 40,
        "expect": "",
        "red": {
            "qualifies": True,
            "outcome": "failed",
            "reason": "",
            "signature": ["Expecting: 2 but was 1"],
            "command": ["python", "test_shards.py"],
            "exit_code": 1,
            "started": "t0",
            "ended": "t1",
            "seconds": 1.0,
        },
        "captured_at": "t1",
        "chronology": red_green.BEFORE,
        "production_changed_at_capture": [],
        "candidate_commit": "",
        "source_tree_sha256": SHA,
    }
    assert schema.problems(whole, "red_green") == []
    runner.write_json(path, whole)
    assert red_green.kept_record(path) == whole
    assert [entry.name for entry in path.parent.iterdir()] == [path.name]
    # A record that lost a part is none either: whoever reads its "red" would break on it.
    runner.write_json(path, {key: value for key, value in whole.items() if key != "red"})
    assert red_green.kept_record(path) is None


def test_a_red_run_again_after_the_code_exists_keeps_that_it_was_red_before() -> None:
    first = {"chronology": red_green.BEFORE, "captured_at": "t1", "red": {"qualifies": True}}
    again = {"chronology": red_green.AFTER, "captured_at": "t2", "red": {"qualifies": True}}
    carried = red_green.carry(dict(again), first)
    assert (carried["chronology"], carried["first_captured_at"]) == (red_green.BEFORE, "t1")
    assert carried["captured_at"] == "t2"
    third = red_green.carry(dict(again, captured_at="t3"), carried)
    assert (third["chronology"], third["first_captured_at"]) == (red_green.BEFORE, "t1")
    # An earlier run that was no red, or came after the code, proves nothing about before.
    no_red = dict(first, red={"qualifies": False})
    assert red_green.carry(dict(again), no_red)["chronology"] == red_green.AFTER
    assert red_green.carry(dict(again), again)["chronology"] == red_green.AFTER
    assert red_green.carry(dict(again), None) == again


def test_a_red_first_captured_after_the_code_is_not_made_one_from_before() -> None:
    """The code is taken away and the red captured again: the first red keeps its answer
    with its time, or the record says 'before' beside the time of a capture that was not."""
    first = {"chronology": red_green.AFTER, "captured_at": "t1", "red": {"qualifies": True}}
    again = {"chronology": red_green.BEFORE, "captured_at": "t2", "red": {"qualifies": True}}
    carried = red_green.carry(dict(again), first)
    assert (carried["chronology"], carried["first_captured_at"]) == (red_green.AFTER, "t1")
    assert carried["captured_at"] == "t2"
    third = red_green.carry(dict(again, captured_at="t3"), carried)
    assert (third["chronology"], third["first_captured_at"]) == (red_green.AFTER, "t1")
    # An earlier run that was no red gives neither its answer nor its time.
    no_red = dict(first, red={"qualifies": False})
    assert red_green.carry(dict(again), no_red) == again


def test_a_helper_of_the_suite_is_part_of_what_a_red_record_is_bound_to(repo: Path) -> None:
    """Only the helper changes, and the test may now pass on the parent: the test function
    is the text it was, and a quick run took the old red for current."""
    test = "test/unit/test_rules.gd::test_a"
    helper = "\n\nfunc _expected() -> int:\n\treturn 2\n"
    _write(repo, {"test/unit/test_rules.gd": SUITE + helper})
    bound = red_green.binding(repo, runner.source_manifest(repo), [], test)
    record = {"kind": "red_green", "parent_commit": "abc", **bound}
    assert red_green.current(record, "abc", bound)
    _write(repo, {"test/unit/test_rules.gd": SUITE + helper.replace("return 2", "return 1")})
    moved = red_green.binding(repo, runner.source_manifest(repo), [], test)
    assert moved["test_function_sha256"] == bound["test_function_sha256"]
    assert not red_green.current(record, "abc", moved)
    assert moved["suite_shared_sha256"] != bound["suite_shared_sha256"]
    # Another test beside it, with its comment and its blank lines, is no helper.
    beside = "\n\n## About b.\nfunc test_b() -> void:\n\tpass\n"
    _write(repo, {"test/unit/test_rules.gd": SUITE + beside + helper + "\n# a note\n"})
    assert red_green.binding(repo, runner.source_manifest(repo), [], test) == bound
    assert requirements.shared_source((SUITE + beside + helper).replace("\n", "\r\n")) == (
        "extends GdUnitTestSuite\nfunc _expected() -> int:\n\treturn 2"
    )
    # A record written before the suite was bound is no record: the red is captured again.
    assert "suite_shared_sha256" in schema.load("red_green")["required"]


def test_a_red_captured_when_git_cannot_list_the_changes_claims_no_chronology(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    """No answer from git is not the answer "nothing changed": the record said the red
    was captured before the implementation."""
    monkeypatch.setattr(runner, "run_suite", lambda *_args, **_more: _suite_run())

    def capture() -> dict:
        return red_green.capture(
            root=repo,
            config=kit_config.load(repo),
            profile=runner.load_profile(REPO),
            registry=_registry(),
            manifest=runner.source_manifest(repo),
            parent=runner.head_commit(repo),
            requirement="P01-R01",
            test="test/unit/test_rules.gd::test_a",
            godot="godot",
            work=tmp_path / "work",
        )

    assert capture()["chronology"] == red_green.BEFORE
    _write(repo, {"scripts/core/rules.gd": "extends RefCounted\n"})
    after = capture()
    assert after["chronology"] == red_green.AFTER
    assert after["production_changed_at_capture"] == ["scripts/core/rules.gd"]
    monkeypatch.setattr(runner, "changed_since", lambda *_args: None)
    record = capture()
    assert record["red"]["qualifies"]
    assert (record["chronology"], record["production_changed_at_capture"]) == ("unknown", [])
    assert record["chronology"] == red_green.UNKNOWN
    assert schema.problems(record, "red_green") == []
    # A later capture of the same red does not turn "not known" into "before".
    later = {"chronology": red_green.BEFORE, "captured_at": "t9", "red": {"qualifies": True}}
    assert red_green.carry(later, record)["chronology"] == red_green.UNKNOWN


def test_the_parent_copy_takes_tests_and_kit_from_the_candidate_and_nothing_else(
    repo: Path, tmp_path: Path
) -> None:
    parent = runner.head_commit(repo)
    _write(
        repo,
        {
            "scripts/core/rules.gd": "extends RefCounted\n\n\nfunc one() -> int:\n\treturn 2\n",
            "test/unit/test_new.gd": SUITE,
            "tools/runner.py": "print('candidate kit')\n",
        },
    )
    (repo / "test" / "mutations" / "rules.json").unlink()
    copy = tmp_path / "copy"
    touched = red_green.build_parent(
        repo, parent, runner.source_manifest(repo), ["test/**", "tools/**"], copy
    )
    assert touched == ["test/mutations/rules.json", "test/unit/test_new.gd", "tools/runner.py"]
    # The production script is the parent's: the implementation did not come along.
    assert "return 1" in (copy / "scripts" / "core" / "rules.gd").read_text("utf-8")
    assert (copy / "test" / "unit" / "test_new.gd").is_file()
    assert not (copy / "test" / "mutations" / "rules.json").exists()
    assert "return 2" in (repo / "scripts" / "core" / "rules.gd").read_text("utf-8")


# ----------------------------------------------------------------------- mutation


def _mutant(**overrides: object) -> mutation.Mutant:
    fields: dict = {
        "id": "one-is-two",
        "file": "scripts/core/rules.gd",
        "find": "return 1",
        "replace": "return 2",
        "fault": "value",
        "critical": True,
    }
    fields.update(overrides)
    return mutation.Mutant(**fields)


def test_a_survivor_a_timeout_a_broken_patch_and_an_equivalent_stay_apart() -> None:
    killed = mutation.judge(_suite_run(), approved=False)
    assert killed[0] == mutation.KILLED and killed[2] == ["test/unit/test_rules.gd::test_a"]
    assert mutation.judge(_suite_run("passed", code=0), approved=False)[0] == mutation.SURVIVED
    assert mutation.judge(_suite_run("passed", code=0), approved=True)[0] == mutation.EQUIVALENT
    hung = runner.SuiteRun(runner.Completed(["x"], None, "", "t0", "t1", 300.0), None)
    assert mutation.judge(hung, approved=True)[0] == mutation.TIMEOUT
    # The runner killed the suite itself and reported it: the same outcome, not a tool error.
    looped = _suite_run("error", kind="error", code=124, broken_shards=["shard 0: exit 124"])
    assert mutation.judge(looped, approved=False)[0] == mutation.TIMEOUT
    crashed = _suite_run("error", kind="error", broken_shards=["shard 0: 'SCRIPT ERROR' in output"])
    assert mutation.judge(crashed, approved=False)[0] == mutation.INVALID
    errored = _suite_run("error", kind="error")
    assert mutation.judge(errored, approved=False)[0] == mutation.TOOL_ERROR
    dead = runner.SuiteRun(runner.Completed(["x"], 2, "boom\n", "t0", "t1", 0.1), None)
    assert mutation.judge(dead, approved=False)[0] == mutation.TOOL_ERROR
    silent = _suite_run("passed", code=0, never_reported=["res://test/unit/test_rules.gd"])
    assert mutation.judge(silent, approved=True)[0] == mutation.TOOL_ERROR
    assert set(mutation.OUTCOMES) == {
        "killed_behaviorally",
        "survived",
        "invalid_compile",
        "equivalent_approved",
        "timeout",
        "tool_error",
        "not_run",
    }


def test_a_compile_check_killed_at_its_limit_is_a_timeout_not_a_broken_patch(
    repo: Path, monkeypatch
) -> None:
    script = "scripts/core/rules.gd"

    def godot_ends(code: int | None, output: str = "") -> None:
        done = runner.Completed(["godot"], code, output, "t0", "t1", 1.0)
        monkeypatch.setattr(runner, "run_process", lambda *_args, **_more: done)

    godot_ends(0)
    assert mutation.compiles("godot", repo, script) == ("", "")
    godot_ends(1, "Godot Engine v4\nSCRIPT ERROR: Parse Error: Expected expression.\n  at: x\n")
    assert mutation.compiles("godot", repo, script) == (
        mutation.INVALID,
        "the patched script does not compile: SCRIPT ERROR: Parse Error: Expected expression.",
    )
    godot_ends(1)
    said = "the patched script does not compile: godot --check-only exited 1"
    assert mutation.compiles("godot", repo, script) == (mutation.INVALID, said)
    # Killed at its limit, the check says nothing about the patch, whatever it had printed.
    godot_ends(None, "SCRIPT ERROR: half a li")
    assert mutation.compiles("godot", repo, script)[0] == mutation.TIMEOUT
    # The mutant ends unresolved: its suites never run, and the working tree is as it was.
    green = _suite_run("passed", code=0)
    suite_runs: list[Path] = []
    monkeypatch.setattr(
        runner, "run_suite", lambda copy, *_args, **_more: suite_runs.append(copy) or green
    )
    mutant = _mutant(tests=["test/unit/test_rules.gd::test_a"])
    [result] = mutation.run(
        root=repo,
        config=kit_config.load(repo),
        profile=runner.load_profile(REPO),
        manifest=runner.source_manifest(repo),
        mutants=[mutant],
        godot="godot",
    )
    assert result.outcome == mutation.TIMEOUT and result.outcome in mutation.UNRESOLVED
    assert result.detail == "godot --check-only was killed at its time limit"
    assert len(suite_runs) == 1, "only the unpatched copy was run"
    assert mutation.gate_problems([result]) and not mutation.definite_problems([result])
    assert "return 1" in (repo / script).read_text("utf-8")


def test_the_score_names_its_denominator_and_counts_the_unresolved_against_it() -> None:
    outcomes = [mutation.KILLED] * 3 + [
        mutation.SURVIVED,
        mutation.TIMEOUT,
        mutation.EQUIVALENT,
        mutation.INVALID,
    ]
    results = [
        mutation.Result(_mutant(id=f"m{index}"), outcome) for index, outcome in enumerate(outcomes)
    ]
    found = mutation.score(results)
    assert (found["denominator"], found["score"], found["unresolved"]) == (4, 0.75, 1)
    assert found["conservative_score"] == 0.6
    assert found["counts"][mutation.EQUIVALENT] == 1 and sum(found["counts"].values()) == 7
    # A report is the rows, then the score: one row for each mutant.
    report = mutation.document(results)
    assert list(report)[0] == "mutants" and len(report["mutants"]) == 7
    assert {key: report[key] for key in found} == found
    nothing = mutation.score([mutation.Result(_mutant(), mutation.NOT_RUN)])
    assert nothing["score"] is None and nothing["conservative_score"] == 0.0


def test_the_gate_wants_every_critical_mutant_killed_and_nothing_unresolved() -> None:
    def problems(outcome: str, critical: bool = True) -> list[str]:
        return mutation.gate_problems([mutation.Result(_mutant(critical=critical), outcome, "why")])

    assert problems(mutation.KILLED) == []
    assert problems(mutation.SURVIVED) == ["one-is-two: critical and survived (why)"]
    assert problems(mutation.SURVIVED, critical=False) == []
    assert problems(mutation.EQUIVALENT) == ["one-is-two: critical and equivalent_approved (why)"]
    assert problems(mutation.EQUIVALENT, critical=False) == []
    for unresolved in (mutation.TIMEOUT, mutation.TOOL_ERROR, mutation.NOT_RUN, mutation.INVALID):
        assert problems(unresolved, critical=False) == [f"one-is-two: {unresolved} (why)"]


def test_a_mutant_changes_one_place_of_one_production_script(repo: Path) -> None:
    eligible = ["scripts/**/*.gd"]
    assert mutation.refusal(_mutant(), repo, eligible, "test") == ""
    assert "outside what the profile lets a mutant change" in mutation.refusal(
        _mutant(file="test/unit/test_rules.gd"), repo, ["**/*.gd"], "test"
    )
    assert "outside" in mutation.refusal(_mutant(file="tools/x.gd"), repo, eligible, "test")
    assert (
        mutation.refusal(_mutant(file="scripts/nope.gd"), repo, eligible, "test")
        == "scripts/nope.gd does not exist"
    )
    assert "does not stand in" in mutation.refusal(_mutant(find="return 9"), repo, eligible, "test")
    assert "the same text" in mutation.refusal(_mutant(replace="return 1"), repo, eligible, "test")
    twice = "stands 2 times in scripts/core/rules.gd: say which with 'occurrence'"
    assert twice in mutation.refusal(
        _mutant(find="n"), repo, eligible, "test"
    ) or "times" in mutation.refusal(_mutant(find="e"), repo, eligible, "test")
    assert "'occurrence' is 9" in mutation.refusal(
        _mutant(find="e", occurrence=9), repo, eligible, "test"
    )
    assert mutation.patched("a b a b", _mutant(find="a", replace="X", occurrence=2)) == "a b X b"
    assert mutation.patched("a b", _mutant(find="a", replace="X")) == "X b"


def test_a_mutant_names_the_script_itself_and_by_no_other_road(repo: Path) -> None:
    """scripts/../test/unit/test_rules.gd fits scripts/**/*.gd and does not begin with
    test/: the patch went into a test all the same."""
    eligible = ["scripts/**/*.gd"]
    edit = {"find": "is_true", "replace": "is_false"}
    around = _mutant(file="scripts/../test/unit/test_rules.gd", **edit)
    said = mutation.refusal(around, repo, eligible, "test")
    assert said.startswith("scripts/../test/unit/test_rules.gd is no plain path inside the project")
    anywhere = ["**/*.gd", "**"]
    for spelled in (
        "scripts/./core/rules.gd",
        "scripts//core/rules.gd",
        "scripts\\core\\rules.gd",
        "./scripts/core/rules.gd",
        "/scripts/core/rules.gd",
        "scripts/core/../core/rules.gd",
    ):
        refused = mutation.refusal(_mutant(file=spelled), repo, anywhere, "test")
        assert "is no plain path inside the project" in refused, spelled
    assert mutation.refusal(_mutant(), repo, eligible, "test") == ""
    # Another spelling of a name: where the file system takes it for the same file it is
    # refused as that file, and elsewhere there is no such file. Never patched.
    assert mutation.refusal(_mutant(file="Test/unit/test_rules.gd", **edit), repo, anywhere, "test")
    assert mutation.refusal(_mutant(file="scripts/core/Rules.gd"), repo, eligible, "test")
    # Every refusal is a broken mutant in the gate, not one left out in silence.
    [result] = mutation.run(
        root=repo,
        config=kit_config.load(repo),
        profile=runner.load_profile(REPO),
        manifest=runner.source_manifest(repo),
        mutants=[around],
        godot="godot",
    )
    assert (result.outcome, result.detail) == (mutation.INVALID, said)
    assert "is_true" in (repo / "test" / "unit" / "test_rules.gd").read_text("utf-8")


def test_the_occurrence_that_is_counted_is_the_one_that_is_replaced(repo: Path) -> None:
    """ "aa" stands twice in "aaaaa" for the count, and the search for the second one began
    one character after the first: it replaced a place the count never saw."""
    _write(repo, {"scripts/core/rules.gd": "aaaaa\n"})
    second = _mutant(find="aa", replace="XX", occurrence=2)
    assert mutation.refusal(second, repo, ["scripts/**/*.gd"], "test") == ""
    assert mutation.patched("aaaaa\n", second) == "aaXXa\n"
    assert mutation.places("aaaaa", "aa") == [0, 2]
    third = _mutant(find="aa", replace="XX", occurrence=3)
    assert "'occurrence' is 3 and 'find' stands 2 time(s)" in mutation.refusal(
        third, repo, ["scripts/**/*.gd"], "test"
    )
    with pytest.raises(ValueError, match="no occurrence 3"):
        mutation.patched("aaaaa\n", third)
    with pytest.raises(ValueError, match="stands 0 time"):
        mutation.patched("b\n", _mutant(find="aa", replace="XX"))


def test_a_script_error_beside_a_failed_assertion_is_a_broken_patch_not_a_kill() -> None:
    """A script that raises stops where it stood, and the assertion after it fails for
    that: the mutant was counted as killed, and the gate took the broken patch."""
    raised = _suite_run(broken_shards=["shard 0: 'SCRIPT ERROR' in output"])
    outcome, detail, killers = mutation.judge(raised, approved=False)
    assert (outcome, killers) == (mutation.INVALID, [])
    assert detail == (
        "the patched script raised an error while the tests ran (shard 0: 'SCRIPT ERROR' in output)"
    )
    assert mutation.gate_problems([mutation.Result(_mutant(critical=False), outcome, detail)])
    # A failed assertion and nothing else is the kill it was.
    clean = mutation.judge(_suite_run(), approved=False)
    assert clean == (
        mutation.KILLED,
        "1 test(s) failed by a failed assertion",
        ["test/unit/test_rules.gd::test_a"],
    )


def test_a_suite_killed_at_its_limit_leaves_the_mutant_unresolved_whatever_else_failed() -> None:
    """One suite failed an assertion and another was killed at its time limit: the run
    was cut short, and the mutant was counted as killed."""
    cut = _suite_run(code=124, broken_shards=["shard 0: exit 100", "shard 1: exit 124"])
    outcome, detail, killers = mutation.judge(cut, approved=False)
    assert (outcome, killers) == (mutation.TIMEOUT, [])
    assert detail == (
        "the test runner killed a suite at its time limit; "
        "1 test(s) had failed by a failed assertion"
    )
    result = mutation.Result(_mutant(), outcome, detail)
    assert mutation.gate_problems([result]) and not mutation.definite_problems([result])
    # With no failed assertion the words are the ones they were.
    looped = _suite_run("error", kind="error", code=124, broken_shards=["shard 0: exit 124"])
    assert mutation.judge(looped, approved=False) == (
        mutation.TIMEOUT,
        "the test runner killed a suite at its time limit",
        [],
    )


def test_mutant_files_are_read_whole_and_ids_are_unique(repo: Path) -> None:
    row = {
        "id": "a",
        "file": "scripts/core/rules.gd",
        "find": "1",
        "replace": "2",
        "fault": "v",
        "critical": True,
    }
    _write(repo, {"test/mutations/rules.json": json.dumps({"schema_version": 1, "mutants": [row]})})
    assert [mutant.id for mutant in mutation.load(repo, "test/mutations")] == ["a"]
    assert mutation.load(repo, "test/no_such_folder") == []
    _write(repo, {"test/mutations/more.json": json.dumps({"schema_version": 1, "mutants": [row]})})
    with pytest.raises(runner.UsageError, match="the mutant id a is defined more than once"):
        mutation.load(repo, "test/mutations")
    _write(
        repo,
        {
            "test/mutations/more.json": json.dumps(
                {"schema_version": 1, "mutants": [dict(row, extra=1)]}
            )
        },
    )
    with pytest.raises(runner.UsageError, match="unknown key 'extra'"):
        mutation.load(repo, "test/mutations")


# --------------------------------------------------------------------- properties


def _row(**overrides: object) -> dict:
    row: dict = {
        "schema_version": 1,
        "id": "walk",
        "generator_version": 1,
        "seed": 7,
        "cases": 200,
        "max_actions": 40,
        "actions_run": 4000,
        "outcome": "passed",
        "failing_case": -1,
        "failing_actions": 0,
        "minimized": [],
        "failure": "",
        "engine": "4.7.2",
    }
    row.update(overrides)
    return row


POLICY = {
    "rules_scope": ["scripts/core/**"],
    "min_cases": 50,
    "max_cases": 2000,
    "max_actions": 200,
}
PROMISE = {"id": "walk", "test": "test/unit/test_rules.gd::test_a", "requirements": ["P01-R01"]}


def _properties(
    rows: list[dict], registry: dict | None = None, **options: object
) -> properties.Assessment:
    settings: dict = {
        "registry": registry or _registry(properties=[PROMISE]),
        "policy": POLICY,
        "rows": rows,
        "broken_rows": [],
        "rules_changed": [],
        "outcomes": {"test/unit/test_rules.gd::test_a": "passed"},
        "every_test": True,
    }
    settings.update(options)
    return properties.assess(**settings)


def test_a_promised_property_must_have_run_passed_and_stayed_in_bounds() -> None:
    fine = _properties([_row()])
    assert (fine.status, fine.problems, fine.seed) == (runner.PASS, [], 7)
    assert "walk: its test left no row" in _properties([]).problems[0]
    broke = _properties(
        [_row(outcome="failed", failing_case=3, failure="left the board", minimized=[1])]
    )
    assert broke.status == runner.FAIL
    assert broke.problems == ["walk: broke at case 3 (seed 7, generator 1): left the board"]
    assert (
        "10 cases is outside the profile's 50 to 2000" in _properties([_row(cases=10)]).problems[0]
    )
    assert (
        "up to 900 actions are over the profile's 200"
        in _properties([_row(max_actions=900)]).problems[0]
    )
    failed_test = _properties([_row()], outcomes={"test/unit/test_rules.gd::test_a": "failed"})
    assert failed_test.problems == [
        "walk: its test test/unit/test_rules.gd::test_a is 'failed' in this run"
    ]
    unreadable = _properties([_row()], broken_rows=["properties_1.jsonl:2: not JSON"])
    assert unreadable.status == runner.FAIL


def test_a_property_that_broke_counts_the_cases_it_went_through() -> None:
    """It broke at its first case of 200 and stopped there: the gate said 200 cases ran."""
    broke = _row(outcome="failed", failing_case=0, failure="left the board", minimized=[1])
    found = _properties([_row(), broke])
    assert found.detail == "1 property(ies), 2 run(s), 201 case(s)"
    assert _properties([_row()]).detail == "1 property(ies), 1 run(s), 200 case(s)"
    assert properties.cases_run(_row(outcome="failed", failing_case=199)) == 200
    # The bound is still the one the run was given: the profile's limits are held to it.
    few = _properties([_row(cases=10, outcome="failed", failing_case=3, failure="x")])
    assert few.detail == "1 property(ies), 1 run(s), 4 case(s)"
    assert "walk: 10 cases is outside the profile's 50 to 2000" in few.problems


def test_a_change_to_the_rules_promises_a_property_and_nothing_else_has_to() -> None:
    plain = _registry()
    quiet = _properties([], plain)
    assert (quiet.status, quiet.detail) == (
        runner.NOT_APPLICABLE,
        "no property promised and no rule changed",
    )
    touched = _properties([], plain, rules_changed=["scripts/core/rules.gd"])
    assert touched.status == runner.FAIL and "promises no property" in touched.problems[0]
    refactor = _registry()
    refactor["change"]["classification"] = "refactor"
    assert (
        _properties([], refactor, rules_changed=["scripts/core/rules.gd"]).status
        == runner.NOT_APPLICABLE
    )


def test_property_rows_are_read_from_every_process_and_bad_rows_are_named(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "properties_1.jsonl": json.dumps(_row()) + "\n\nnot json\n",
            "properties_2.jsonl": json.dumps(_row(id="other", cases=0)) + "\n",
            "other.txt": "ignored",
        },
    )
    rows, broken = properties.read_log(tmp_path)
    assert [row["id"] for row in rows] == ["walk"]
    assert broken[0] == "properties_1.jsonl:3: not JSON"
    assert broken[1].startswith("properties_2.jsonl:1: cases: must be 1 or more")
    assert properties.read_log(tmp_path / "missing") == ([], [])


# ------------------------------------------------------------------------ metrics


RADON = """scripts/core/board.gd
    F 7:0 _init - A (3)
    F 16:0 move - A (2)
    M 30:4 Inner.deep - C (14)
Cannot process file 'scripts/game/game.gd' due to exception: invalid syntax (<unknown>, line 62)
"""


def test_complexity_is_read_per_function_and_an_unread_file_is_never_simple() -> None:
    found = metrics.parse(RADON, ["scripts/core/board.gd", "scripts/game/game.gd"])
    assert found.measured == {"scripts/core/board.gd": {"_init": 3, "move": 2, "Inner.deep": 14}}
    assert found.unmeasured == {"scripts/game/game.gd": "invalid syntax (<unknown>, line 62)"}
    assert found.over(12) == ["scripts/core/board.gd::Inner.deep (14)"]
    assert found.over(1) == [
        "scripts/core/board.gd::Inner.deep (14)",
        "scripts/core/board.gd::_init (3)",
        "scripts/core/board.gd::move (2)",
    ]
    windows = metrics.parse(
        RADON.replace("scripts/core/board.gd", "scripts\\core\\board.gd"), ["scripts/core/board.gd"]
    )
    assert "scripts/core/board.gd" in windows.measured


def test_crap_is_the_formula_and_complexity_alone_can_break_the_cap() -> None:
    assert metrics.crap(1, 1.0) == 1
    assert metrics.crap(5, 0.0) == 30
    assert metrics.crap(10, 0.5) == pytest.approx(22.5)
    # Full coverage leaves the complexity itself: 13 never fits under a cap of 12.
    assert metrics.crap(13, 1.0) == 13
    with pytest.raises(ValueError, match="fraction from 0 to 1"):
        metrics.crap(3, 95)


@pytest.mark.skipif(not metrics.program(), reason="gdradon is not installed (uv sync)")
def test_the_pinned_complexity_tool_measures_a_known_function(tmp_path: Path) -> None:
    branches = (
        "extends RefCounted\n\n\nfunc plain() -> int:\n\treturn 1\n\n\n"
        "func three_ways(x: int) -> int:\n\tif x > 2:\n\t\treturn 2\n"
        "\telif x > 1:\n\t\treturn 1\n\treturn 0\n"
    )
    _write(
        tmp_path,
        {
            "known.gd": branches,
            "typed.gd": "extends Node\nvar d: Dictionary[String, int] = {}\n\n\n"
            "func f() -> void:\n\tpass\n",
        },
    )
    found = metrics.complexity(tmp_path, ["known.gd", "typed.gd"])
    assert found.measured["known.gd"] == {"plain": 1, "three_ways": 3}
    # Syntax the tool cannot read is reported, not counted as nothing.
    assert "typed.gd" in found.unmeasured or found.measured.get("typed.gd") == {"f": 1}


# ------------------------------------------------------------------------ runtime

RUNTIME_POLICY = {
    "launch_arguments": [],
    "start_seconds": 5,
    "scenario_seconds": 5,
    "screenshots_required": 1,
}
PONG = {"success": True, "message": "pong", "data": {"headless": False, "errors": 0}}


class _Game:
    """A rendered game as runtime.run meets it: a process, and the answers to its
    commands. Every scenario takes one picture, smoke.png, in the one folder the game
    keeps its screenshots in. `last` answers the last ping (an error is raised);
    `ends_with` is the exit code of a game that ends by itself after its scenario."""

    def __init__(self, folder: Path, last: object = PONG, ends_with: int | None = None) -> None:
        self.folder, self.last, self.ends_with = folder, last, ends_with
        self.process = self
        self.code: int | None = None
        self.sent: list[str] = []
        self.pictures = 0

    def poll(self) -> int | None:
        return self.code

    def wait(self, timeout: float | None = None) -> int:
        assert self.code is not None, "the game was neither asked to quit nor gone"
        return self.code

    def kill(self) -> None:
        self.code = -9

    def close(self) -> None:
        pass

    def send(self, _root: Path, action: str, args: dict | None = None, **_how: object) -> dict:
        if self.code is not None:
            raise runtime.devtools.NoResponseError(f"no reply to '{action}'")
        self.sent.append(action)
        if action == "ping":
            answer = PONG if self.sent.count("ping") == 1 else self.last
            if isinstance(answer, Exception):
                raise answer
            return dict(answer)
        if action == "input_sequence":
            self.pictures += 1
            self.folder.mkdir(parents=True, exist_ok=True)
            (self.folder / "smoke.png").write_text(f"picture {self.pictures}", encoding="utf-8")
            started = {"sequence_id": f"seq{self.pictures}"}
            return {"success": True, "message": "started", "data": started}
        if action == "input_sequence_status":
            self.code = self.ends_with
            shot = {"path": str(self.folder / "smoke.png")}
            row = {"step": 0, "type": "screenshot", "status": "ok", "result": shot}
            ended = {"status": "passed", "completed_steps": 1, "results": [row]}
            return {"success": True, "message": "completed", "data": ended | (args or {})}
        if action == "quit":
            self.code = 0
        return {"success": True, "message": action, "data": {}}


def _play(folder: Path, monkeypatch, game: _Game, scenarios: list[str]) -> runtime.Outcome:
    """runtime.run on `scenarios` (one screenshot step each) against `game`."""
    root = folder / "project"
    _write(root, {name: '{"steps": [{"type": "screenshot"}]}' for name in scenarios})
    monkeypatch.setattr(runtime.slot_pool.ProcessGroup, "launch", lambda *_a, **_how: game)
    monkeypatch.setattr(runtime.devtools, "send_command", game.send)
    return runtime.run(
        root=root,
        scenarios=scenarios,
        policy=RUNTIME_POLICY,
        run_folder=folder / "run",
        session="played",
        pwsh="pwsh",
    )


def test_scenarios_of_the_same_name_each_keep_their_own_screenshot(
    tmp_path: Path, monkeypatch
) -> None:
    """Both take a smoke.png: kept under the file name of the scenario alone, the second
    replaced the first, whose row went on naming the hash of a file that was gone."""
    scenarios = ["test/sequences/a/smoke.json", "test/sequences/b/smoke.json"]
    found = _play(tmp_path, monkeypatch, _Game(tmp_path / "shots"), scenarios)
    assert (found.status, found.problems) == (runner.PASS, [])
    assert [shot["scenario"] for shot in found.screenshots] == scenarios
    kept = [Path(shot["path"]) for shot in found.screenshots]
    assert [path.read_text("utf-8") for path in kept] == ["picture 1", "picture 2"]
    assert [shot["sha256"] for shot in found.screenshots] == [
        runner.sha256_file(path) for path in kept
    ]
    assert sorted(path.name for path in (tmp_path / "run" / "screenshots").iterdir()) == [
        "test__sequences__a__smoke__smoke.png",
        "test__sequences__b__smoke__smoke.png",
    ]


def test_a_screenshot_never_replaces_the_one_kept_for_another_scenario(
    tmp_path: Path, monkeypatch
) -> None:
    """Two spellings of one file are two scenarios to the registry and one name in the
    run folder: the second picture is a problem, not a file over the first."""
    scenarios = ["test/sequences/smoke.json", "./test/sequences/smoke.json"]
    found = _play(tmp_path, monkeypatch, _Game(tmp_path / "shots"), scenarios)
    assert found.status == runner.FAIL
    assert found.problems[0] == (
        "./test/sequences/smoke.json: the screenshot smoke.png would replace the one kept "
        "for test/sequences/smoke.json: both are named test__sequences__smoke__smoke.png "
        "in the run folder"
    )
    (shot,) = found.screenshots
    assert Path(shot["path"]).read_text("utf-8") == "picture 1"
    assert shot["sha256"] == runner.sha256_file(Path(shot["path"]))


def test_a_run_that_cannot_read_the_engines_error_count_does_not_pass(
    tmp_path: Path, monkeypatch
) -> None:
    """Every scenario passed, and then the game ended by itself, did not answer, or
    answered without a count: nothing says the engine logged no error."""
    unread = "the engine's error count could not be read: "
    silence = runtime.devtools.NoResponseError("no reply to 'ping' after 5s")
    cases: dict[str, tuple[_Game, str]] = {
        "ended": (
            _Game(tmp_path / "a", ends_with=3),
            f"{unread}the game ended by itself, with exit code 3",
        ),
        "silent": (_Game(tmp_path / "b", last=silence), f"{unread}{silence}"),
        "refused": (
            _Game(tmp_path / "c", last={"success": False, "message": "no", "data": {"errors": 0}}),
            f"{unread}the game's answer holds no count: no",
        ),
        "no count": (
            _Game(tmp_path / "d", last={"success": True, "message": "pong", "data": None}),
            f"{unread}the game's answer holds no count: pong",
        ),
    }
    for name, (game, problem) in cases.items():
        found = _play(tmp_path / name, monkeypatch, game, ["test/sequences/smoke.json"])
        assert [row["status"] for row in found.scenarios] == ["passed"], name
        assert (found.status, found.problems) == (runner.FAIL, [problem]), name
    # A game that ended is asked nothing more; one that still runs is released and quit.
    assert "quit" not in cases["ended"][0].sent
    assert cases["silent"][0].sent[-2:] == ["input_clear", "quit"]


def test_the_engines_error_count_is_what_the_last_answer_says(tmp_path: Path, monkeypatch) -> None:
    for errors, status in ((0, runner.PASS), (2, runner.FAIL)):
        last = {"success": True, "message": "pong", "data": {"headless": False, "errors": errors}}
        game = _Game(tmp_path / "shots", last=last)
        found = _play(tmp_path / str(errors), monkeypatch, game, ["test/sequences/smoke.json"])
        assert found.status == status
        assert [problem.split(":")[0] for problem in found.problems] == (
            [f"the engine logged {errors} error(s) while the game ran"] if errors else []
        )
        assert game.sent[-3:] == ["ping", "input_clear", "quit"]


# ------------------------------------------------------------------------- replay


def _snapshot(digest: str, state: dict) -> dict:
    return {
        "schema_version": 1,
        "clocks": {},
        "paused": False,
        "event_cursor": 0,
        "environment": {},
        "state": state,
        "nodes": {},
        "digest": digest * 64,
    }


def _trace(**overrides: object) -> dict:
    trace: dict = {
        "schema_version": 1,
        "clock": "active_tick",
        "fixture": [{"action": "reset", "args": {}}],
        "capture": {},
        "every": 2,
        "engine": "4.7.2-stable (official)",
        "project": "Lamps",
        "begin": {},
        "end": {},
        "ticks": 5,
        "inputs": [
            {"tick": 2, "action": "interact", "pressed": True, "strength": 1.0, "mid_step": True}
        ],
        "checkpoints": [
            {"tick": 0, "snapshot": _snapshot("a", {"lit": 0, "cell": {"x": 1, "y": 1}})},
            {"tick": 2, "snapshot": _snapshot("b", {"lit": 1, "cell": {"x": 1, "y": 1}})},
            {"tick": 4, "snapshot": _snapshot("c", {"lit": 1, "cell": {"x": 2, "y": 1}})},
        ],
        "events": [{"sequence": 4, "kind": "lamp_lit", "data": {"cell": 1}}],
        "truncated": False,
    }
    trace.update(overrides)
    return trace


GAME = {"godot": "4.7.2-stable (official)", "project": "Lamps"}
CAPABILITIES = {"clocks": {"active_tick": True, "game_tick": False}}


def test_a_trace_from_elsewhere_is_refused_and_never_reread() -> None:
    assert replay.refusal(_trace(), GAME, CAPABILITIES) == ""
    assert "schema version 2, this tool plays version 1" in replay.refusal(
        _trace(schema_version=2), GAME, CAPABILITIES
    )
    assert "recorded on Godot 4.6.1" in replay.refusal(_trace(engine="4.6.1"), GAME, CAPABILITIES)
    assert "of the project 'Other'" in replay.refusal(_trace(project="Other"), GAME, CAPABILITIES)
    assert "which this game does not have" in replay.refusal(
        _trace(clock="game_tick"), GAME, CAPABILITIES
    )
    assert "cut short" in replay.refusal(_trace(truncated=True), GAME, CAPABILITIES)
    assert schema.problems(_trace(), "trace") == []


def test_a_replay_names_the_first_step_that_differs_and_where() -> None:
    trace = _trace()
    same = {
        "checkpoints": [
            {"tick": row["tick"], "snapshot": row["snapshot"]} for row in trace["checkpoints"]
        ]
    }
    assert replay.compare(trace, same) is None
    other = json.loads(json.dumps(same))
    other["checkpoints"][1]["snapshot"] = _snapshot("d", {"lit": 0, "cell": {"x": 1, "y": 2}})
    other["checkpoints"][2]["snapshot"] = _snapshot("e", {"lit": 9, "cell": {"x": 9, "y": 9}})
    found = replay.compare(trace, other)
    assert found is not None and (found["tick"], found["last_agreed"]) == (2, 0)
    assert found["differences"] == ["state.cell.y: 1 != 2", "state.lit: 1 != 0"]
    short = {"checkpoints": same["checkpoints"][:2]}
    missing = replay.compare(trace, short)
    assert missing is not None and (missing["tick"], missing["reason"]) == (
        4,
        "the replay never reached this step",
    )


def test_differences_are_paths_and_stop_at_a_limit() -> None:
    assert replay.differences({"a": [1, 2]}, {"a": [1, 3]}) == ["a[1]: 2 != 3"]
    assert replay.differences({"a": 1}, {"b": 1}) == ["a: 1 != absent", "b: absent != 1"]
    assert replay.differences([1], [1, 2]) == ["value: [1] != [1, 2]"]
    assert replay.differences({"a": 1}, {"a": 1}) == []
    many = replay.differences({str(n): n for n in range(50)}, {str(n): -1 for n in range(50)})
    assert len(many) == replay.DIFFERENCES_MAX


def test_a_missing_or_changed_game_event_is_the_divergence() -> None:
    recorded = [{"kind": "lamp_lit", "data": {"cell": 1}}, {"kind": "all_lit", "data": None}]
    assert replay.compare_events(recorded, recorded + [{"kind": "extra", "data": None}]) is None
    lost = replay.compare_events(recorded, recorded[:1])
    assert lost is not None and (lost["index"], lost["reason"]) == (1, "missing")
    changed = replay.compare_events(recorded, [{"kind": "lamp_lit", "data": {"cell": 2}}])
    assert changed is not None and (changed["index"], changed["reason"]) == (0, "differs")


def test_the_schedule_of_a_trace_is_its_fixture_inputs_and_checkpoints() -> None:
    schedule = replay.schedule_of(_trace())
    assert schedule["fixture"] == [{"action": "reset", "args": {}}]
    # The note that an input came mid-step is the recording's, not the game's to read.
    assert schedule["events"] == [
        {"tick": 2, "action": "interact", "pressed": True, "strength": 1.0}
    ]
    assert schedule["checkpoints"] == [0, 2, 4, 5]
    assert (schedule["clock"], schedule["on_block"]) == ("active_tick", "fail")


def test_a_failure_bundle_holds_what_is_needed_to_see_it_again(tmp_path: Path) -> None:
    trace_path = tmp_path / "walk.json"
    trace_path.write_text(json.dumps(_trace()), encoding="utf-8")
    result = replay.Result(
        replay.DIVERGED, "the runs part at step 2", {"tick": 2}, schedule={"clock": "active_tick"}
    )
    result.bundle = str(tmp_path / "bundle")
    folder = replay.write_bundle(
        tmp_path / "bundle", trace_path, result, ['{"row": 1}'], "none: headless"
    )
    assert sorted(path.name for path in folder.iterdir()) == [
        "bundle.json",
        "devtools-log.jsonl",
        "outcome.json",
        "schedule.json",
        "trace.json",
    ]
    bundle = json.loads((folder / "bundle.json").read_text("utf-8"))
    assert (bundle["status"], bundle["first_divergence"], bundle["screenshot"]) == (
        "diverged",
        {"tick": 2},
        "none: headless",
    )
    with pytest.raises(runner.UsageError, match="is not a trace"):
        (tmp_path / "bad.json").write_text(json.dumps(_trace(clock="wall")), encoding="utf-8")
        replay.load(tmp_path / "bad.json")


def test_an_event_compares_by_the_digest_of_its_whole_data() -> None:
    # What a trace shows of a list of 300: the same for two that differ at item 280.
    shown = {"ids": [0, 1, "... (298 more)"]}
    recorded = [{"sequence": 1, "kind": "spawned", "data": shown, "digest": "a" * 64}]
    same = [{"sequence": 9, "kind": "spawned", "data": shown, "digest": "a" * 64}]
    other = [{"sequence": 9, "kind": "spawned", "data": shown, "digest": "b" * 64}]
    assert replay.compare_events(recorded, same) is None
    found = replay.compare_events(recorded, other)
    assert found is not None and (found["index"], found["reason"]) == (0, "differs")
    # A trace recorded before events had a digest compares what it has.
    old = [{"sequence": 1, "kind": "spawned", "data": shown}]
    assert replay.compare_events(old, other) is None
    assert schema.problems(_trace(events=recorded), "trace") == []
    cut = [{"sequence": 1, "kind": "spawned", "data": shown, "digest": "a" * 8}]
    assert schema.problems(_trace(events=cut), "trace") != []


def test_a_trace_whose_state_changed_after_its_last_step_is_not_played() -> None:
    trace = _trace(changed_after_last_step=True)
    assert schema.problems(trace, "trace") == []
    assert "changed after the last recorded step" in replay.refusal(trace, GAME, CAPABILITIES)
    assert replay.refusal(_trace(changed_after_last_step=False), GAME, CAPABILITIES) == ""


def test_an_input_sent_after_the_last_step_is_no_part_of_the_schedule() -> None:
    press = {"tick": 5, "action": "interact", "pressed": True, "strength": 1.0}
    release = {"tick": 6, "action": "interact", "pressed": False, "strength": 0.0}
    trace = _trace(inputs=[press, release])
    # Five steps were recorded: scheduled, the release would wait for a sixth.
    schedule = replay.schedule_of(trace)
    assert schedule["events"] == [press]
    assert max(schedule["checkpoints"]) == 5
    assert replay.inputs_after_end(trace) == [release]
    assert replay.inputs_after_end(_trace()) == []


class _Replayed:
    """The running game as replay.run meets it: its schedule passes and reads
    `checkpoints`, and its event buffer holds `events` (`gap`: the oldest are gone)."""

    def __init__(self, checkpoints: list[dict], events: list[dict], gap: bool = False) -> None:
        self.checkpoints, self.events, self.gap = checkpoints, events, gap
        self.sent: list[tuple[str, dict]] = []

    def send(self, _root: Path, action: str, args: dict | None = None, **_how: object) -> dict:
        asked = args or {}
        self.sent.append((action, asked))
        data: dict = {}
        if action == "ping":
            data = GAME
        elif action == "capabilities":
            data = CAPABILITIES
        elif action == "events":
            rows = [row for row in self.events if row["sequence"] > asked["after"]]
            data = {"events": rows[: asked["limit"]], "gap": self.gap, "dropped": int(self.gap)}
        return {"success": True, "message": action, "data": data}

    def schedule(self, _root: Path, schedule: dict, _timeout: float) -> dict:
        ended = {
            "status": "passed",
            "completed_ticks": max(schedule["checkpoints"]),
            "checkpoints": self.checkpoints,
        }
        return {"success": True, "message": "completed", "data": ended}


def _event(sequence: int, kind: str) -> dict:
    return {"sequence": sequence, "kind": kind, "data": None}


def _traced_events(events: list[dict], **overrides: object) -> tuple[dict, list[dict]]:
    """A trace of five steps that recorded `events` (numbered 5 and up), and the
    checkpoints of a replay that agrees with it: it began at event cursor 40 and its
    last step ended at 42."""
    trace = _trace(events=events, **overrides)
    trace["checkpoints"].append({"tick": 5, "snapshot": _snapshot("d", {"lit": 2})})
    trace["checkpoints"][0]["snapshot"]["event_cursor"] = 4
    trace["checkpoints"][-1]["snapshot"]["event_cursor"] = 6
    replayed = json.loads(json.dumps(trace["checkpoints"]))
    replayed[0]["snapshot"]["event_cursor"] = 40
    replayed[-1]["snapshot"]["event_cursor"] = 42
    return trace, replayed


def _replay(folder: Path, monkeypatch, trace: dict, game: _Replayed) -> replay.Result:
    """replay.run on `trace` against `game`."""
    monkeypatch.setattr(replay.devtools, "send_command", game.send)
    monkeypatch.setattr(replay.devtools, "run_schedule", game.schedule)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "walk.json").write_text(json.dumps(trace), encoding="utf-8")
    return replay.run(folder, folder / "walk.json", 5.0, folder / "bundles")


def test_an_event_emitted_after_the_last_step_stands_in_for_none_that_was_missing(
    tmp_path: Path, monkeypatch
) -> None:
    trace, checkpoints = _traced_events([_event(5, "lamp_lit"), _event(6, "all_lit")])
    whole = [_event(41, "lamp_lit"), _event(42, "all_lit")]
    matched = _replay(tmp_path / "whole", monkeypatch, trace, _Replayed(checkpoints, whole))
    assert (matched.status, matched.bundle) == (replay.MATCH, "")
    # The second event came only once the schedule had ended: the game went on by itself.
    late = [_event(41, "lamp_lit"), _event(43, "all_lit")]
    found = _replay(tmp_path / "late", monkeypatch, trace, _Replayed(checkpoints, late))
    assert found.status == replay.EVENTS_DIVERGED
    assert found.first_divergence is not None
    assert (found.first_divergence["index"], found.first_divergence["reason"]) == (1, "missing")
    # The recording is held to the same span: what it emitted after its last checkpoint
    # is not asked of the replay.
    trace["events"].append(_event(7, "after_the_end"))
    again = _replay(tmp_path / "again", monkeypatch, trace, _Replayed(checkpoints, whole))
    assert again.status == replay.MATCH


class _OneAtATime(_Replayed):
    """A game that gives one event in a reply, and says when there are more."""

    def send(self, _root: Path, action: str, args: dict | None = None, **_how: object) -> dict:
        reply = super().send(_root, action, args, **_how)
        if action == "events":
            rows = [row for row in self.events if row["sequence"] > (args or {})["after"]]
            reply["data"] = {"events": rows[:1], "gap": False, "dropped": 0, "more": len(rows) > 1}
        return reply


def test_an_event_the_whole_recording_did_not_have_is_no_match(tmp_path: Path, monkeypatch) -> None:
    """The trace holds its one event, the replay emits it and then another: asked for one
    event only, the replay matched."""
    trace, checkpoints = _traced_events([_event(5, "lamp_lit")], events_complete=True)
    both = [_event(41, "lamp_lit"), _event(42, "all_lit")]
    found = _replay(tmp_path / "extra", monkeypatch, trace, _Replayed(checkpoints, both))
    assert found.status == replay.EVENTS_DIVERGED
    assert found.first_divergence == {
        "index": 1,
        "reason": "extra",
        "recorded": None,
        "replayed": both[1],
    }
    assert found.message == "game event 1 (all_lit) is extra in the replay"
    assert Path(found.bundle).is_dir()
    # A game that gives its events a few at a time is read to the end of the steps.
    paged = _replay(tmp_path / "paged", monkeypatch, trace, _OneAtATime(checkpoints, both))
    assert paged.status == replay.EVENTS_DIVERGED and paged.message == found.message
    # What the game emits after the last step is no event of the replay, here either.
    late = [_event(41, "lamp_lit"), _event(43, "all_lit")]
    after = _replay(tmp_path / "late", monkeypatch, trace, _Replayed(checkpoints, late))
    assert (after.status, after.bundle) == (replay.MATCH, "")
    # A recording without any event is whole too.
    quiet, steps = _traced_events([], events_complete=True)
    noisy = _replay(tmp_path / "noisy", monkeypatch, quiet, _Replayed(steps, both[:1]))
    assert noisy.status == replay.EVENTS_DIVERGED
    assert noisy.message == "game event 0 (lamp_lit) is extra in the replay"
    # A trace that says it kept only part of its events is compared as far as it goes.
    part, steps = _traced_events([_event(5, "lamp_lit")], events_complete=False)
    kept = _replay(tmp_path / "part", monkeypatch, part, _Replayed(steps, both))
    assert kept.status == replay.MATCH
    assert any("the others are not compared" in note for note in kept.notes)
    recorded = [{"kind": "lamp_lit", "data": {"cell": 1}}]
    extra = {"kind": "extra", "data": None}
    assert replay.compare_events(recorded, [*recorded, extra], whole=True) == {
        "index": 1,
        "reason": "extra",
        "recorded": None,
        "replayed": extra,
    }
    assert replay.compare_events(recorded, recorded, whole=True) is None


def test_a_replay_whose_first_events_are_gone_is_no_match(tmp_path: Path, monkeypatch) -> None:
    trace, checkpoints = _traced_events([_event(5, "tick"), _event(6, "tick")])
    kept = [_event(41, "tick"), _event(42, "tick")]
    found = _replay(tmp_path, monkeypatch, trace, _Replayed(checkpoints, kept, gap=True))
    assert found.status == replay.EVENTS_LOST
    assert "the events could not be compared" in found.message
    assert Path(found.bundle).is_dir()


def test_inputs_after_the_last_step_are_sent_once_the_schedule_passed(
    tmp_path: Path, monkeypatch
) -> None:
    press = {"tick": 5, "action": "interact", "pressed": True, "strength": 1.0}
    release = {"tick": 6, "action": "interact", "pressed": False, "strength": 0.0}
    trace, checkpoints = _traced_events([], inputs=[press, release])
    game = _Replayed(checkpoints, [])
    found = _replay(tmp_path, monkeypatch, trace, game)
    assert found.status == replay.MATCH
    assert found.schedule["events"] == [press]
    # As the recording left the game: the key it released at its end is not held.
    assert game.sent[-1] == ("input_release", {"action": "interact", "strength": 0.0})
    assert [action for action, _args in game.sent].count("input_release") == 1


def test_two_failed_replays_of_one_trace_each_keep_their_bundle(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setattr(replay.runner, "utc_now", lambda: "2026-01-02T03:04:05.678Z")
    trace, checkpoints = _traced_events([_event(5, "lamp_lit")])
    first = _replay(tmp_path, monkeypatch, trace, _Replayed(checkpoints, []))
    second = _replay(tmp_path, monkeypatch, trace, _Replayed(checkpoints, []))
    assert first.status == second.status == replay.EVENTS_DIVERGED
    assert first.bundle != second.bundle
    for bundle in (first.bundle, second.bundle):
        assert Path(bundle).name.startswith("20260102T030405_")
        assert Path(bundle).name.endswith("_walk")
        assert (Path(bundle) / "bundle.json").is_file()


# ------------------------------------------------------------------------ verify


def test_a_skipped_gate_of_check_passes_only_for_the_reason_declared_in_advance() -> None:
    def row(result: str, detail: str = "") -> dict:
        return {"result": result, "detail": detail}

    rule = "^no \\.gdshader files$"
    assert verify._check_row(row("pass"), "", True)[0] == runner.PASS
    assert (
        verify._check_row(row("skipped", "no .gdshader files"), rule, True)[0]
        == runner.NOT_APPLICABLE
    )
    refused = verify._check_row(row("skipped", "tools/lint_shaders.gd not present"), rule, True)
    assert refused == (
        runner.FAIL,
        "skipped (tools/lint_shaders.gd not present), and the profile requires it",
    )
    assert verify._check_row(row("skipped", "-SkipTests"), "", True)[0] == runner.FAIL
    assert verify._check_row(None, "", True) == (runner.FAIL, "check.ps1 no longer runs this gate")
    assert verify._check_row(row("FAIL", "exit 1"), rule, True) == (runner.FAIL, "exit 1")
    # A quick run may skip what -Changed skips; a full run may not.
    quick = row("skipped", "-Changed: the change selects no suite")
    assert verify._check_row(quick, "", False)[0] == runner.NOT_RUN
    assert verify._check_row(quick, "", True)[0] == runner.FAIL


def test_a_gate_check_gained_since_the_profile_was_written_is_judged_all_the_same() -> None:
    policy = {"gates": ["gdlint", "tests"], "not_applicable": {}}

    def report(result: str, detail: str) -> list[dict]:
        return [
            {"name": "gdlint", "result": "pass", "detail": "CLEAN"},
            {"name": "new-gate", "result": result, "detail": detail},
        ]

    # `tests` is the profile's and is gone; `new-gate` is check.ps1's and the profile never
    # heard of it. Its failure is a failure, and its skip has no reason declared in advance.
    rows, problems = verify._check_rows(report("FAIL", "exit 1"), policy, True)
    assert [(row["name"], row["status"]) for row in rows] == [
        ("gdlint", runner.PASS),
        ("tests", runner.FAIL),
        ("new-gate", runner.FAIL),
    ]
    assert problems == ["tests: check.ps1 no longer runs this gate", "new-gate: exit 1"]
    _, problems = verify._check_rows(report("skipped", "its tool is not present"), policy, True)
    assert "new-gate: skipped (its tool is not present), and the profile requires it" in problems
    _, problems = verify._check_rows(report("pass", "ok"), policy, True)
    assert problems == ["tests: check.ps1 no longer runs this gate"]


def test_the_profile_names_every_gate_check_runs() -> None:
    """A gate added to check.ps1 belongs in the profile, or a kit without it passes."""
    script = (REPO / "tools" / "check.ps1").read_text(encoding="utf-8")
    registered = set(re.findall(r'-Name "([a-z-]+)"', script))
    named = runner.load_profile(REPO).data["check"]["gates"]
    assert len(registered) > 10, "the gates of tools/check.ps1 were not found"
    assert sorted(registered) == sorted(named)


def test_a_quick_run_with_no_suite_to_run_has_no_test_to_judge_and_a_full_run_always_has(
    repo: Path, tmp_path: Path
) -> None:
    skipped = {
        "name": "tests",
        "result": "skipped",
        "detail": "-Changed: the change selects no suite",
    }
    report = {"gates": [skipped], "tests": {"runner": "test_shards.py", "report": "none.json"}}
    quick = _run(repo, tmp_path, mode=verify.CHANGED, check_report=report)
    gate = runner.Gate("tests", True)
    verify.gate_tests(quick, gate)
    assert gate.status == runner.NOT_APPLICABLE
    # The same record in a full run: no tests were run, and nothing excuses that.
    full = _run(repo, tmp_path, check_report={"gates": [skipped], "tests": None})
    gate = runner.Gate("tests", True)
    verify.gate_tests(full, gate)
    assert gate.status == runner.TOOL_ERROR
    assert gate.problems == ["check.ps1 left no record of the tests it ran"]


def test_the_owner_authorizes_from_outside_the_project_only(repo: Path, tmp_path: Path) -> None:
    assert verify.load_authorization("", repo) == {
        "paths": [],
        "retired_tests": [],
        "equivalent_mutants": [],
    }
    document = {
        "schema_version": 1,
        "by": "owner",
        "paths": [{"path": "kit.json", "sha256": SHA, "reason": "pin"}],
    }
    inside = repo / "authorized.json"
    inside.write_text(json.dumps(document), encoding="utf-8")
    with pytest.raises(runner.UsageError, match="outside the project"):
        verify.load_authorization(str(inside), repo)
    outside = tmp_path / "authorized.json"
    outside.write_text(json.dumps(document), encoding="utf-8")
    loaded = verify.load_authorization(str(outside), repo)
    assert loaded["paths"][0]["path"] == "kit.json" and loaded["retired_tests"] == []
    outside.write_text(json.dumps(dict(document, by="")), encoding="utf-8")
    with pytest.raises(runner.UsageError, match="is no authorization file"):
        verify.load_authorization(str(outside), repo)


def _run(repo: Path, tmp_path: Path, **overrides: object) -> verify.Run:
    profile = runner.load_profile(REPO)
    parent = runner.resolve_parent(repo, "main", env={})
    settings: dict = {
        "root": repo,
        "config": kit_config.load(repo),
        "profile": profile,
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


def test_a_changed_threshold_or_gate_setting_fails_without_the_owners_leave(
    repo: Path, tmp_path: Path
) -> None:
    clean = runner.Gate("protected", True)
    verify.gate_protected(_run(repo, tmp_path), clean)
    assert (clean.status, clean.problems) == (runner.PASS, [])
    _write(
        repo,
        {
            "kit.json": '{"gdscript": {"strict": false}}\n',
            "tools/check.ps1": "exit 0\n",
            "scripts/core/rules.gd": "extends RefCounted\n",
            "project.godot": "[application]\nname=9\n\n[debug]\nstrict=0\n\n[input]\nkeys=4\n",
            "test/mutations/rules.json": '{"schema_version": 1, "mutants": [], '
            '"description": "edited"}\n',
            "test/mutations/new.json": '{"schema_version": 1, "mutants": []}\n',
        },
    )
    gate = runner.Gate("protected", True)
    verify.gate_protected(_run(repo, tmp_path), gate)
    assert gate.status == runner.FAIL
    named = sorted(line.split(":")[0] for line in gate.problems)
    # The game's own script, its [input] section and a new mutant file are the candidate's.
    assert named == ["kit.json", "project.godot", "test/mutations/rules.json", "tools/check.ps1"]
    assert "its [debug] section is protected" in " ".join(gate.problems)
    # The owner allows exactly this content of one file; an edit after that is a new change.
    allowed = {
        "paths": [
            {"path": "kit.json", "sha256": runner.sha256_file(repo / "kit.json"), "reason": "r"}
        ]
    }
    authorization = verify.load_authorization("", repo) | allowed
    partly = runner.Gate("protected", True)
    verify.gate_protected(_run(repo, tmp_path, authorization=authorization), partly)
    assert "kit.json" not in [line.split(":")[0] for line in partly.problems]
    _write(repo, {"kit.json": '{"gdscript": {"strict": true}}\n'})
    again = runner.Gate("protected", True)
    verify.gate_protected(_run(repo, tmp_path, authorization=authorization), again)
    assert "kit.json" in [line.split(":")[0] for line in again.problems]


def test_as_advice_the_protected_gate_lists_what_changed_and_judges_nothing(
    repo: Path, tmp_path: Path, capsys
) -> None:
    """The shipped profile: a kit is there to be changed, by its owner and by whoever took
    it. What a change touched of the files that decide a verdict is listed for the reader
    of the change. Nothing fails, and no authorization file is asked for."""
    shipped = {row["name"]: row["required"] for row in runner.load_profile(REPO).data["gates"]}
    assert shipped["protected"] is False
    # Nothing changed: nothing to list.
    quiet = runner.Gate("protected", False)
    verify.gate_protected(_run(repo, tmp_path), quiet)
    assert (quiet.status, quiet.data.get("review")) == (runner.PASS, None)
    _write(
        repo,
        {
            "kit.json": '{"gdscript": {"strict": false}}\n',
            "tools/check.ps1": "exit 0\n",
            "scripts/core/rules.gd": "extends RefCounted\n",
            "project.godot": "[application]\nname=9\n\n[debug]\nstrict=0\n",
        },
    )
    gate = runner.Gate("protected", False)
    verify.gate_protected(_run(repo, tmp_path), gate)
    assert (gate.status, gate.problems) == (runner.PASS, [])
    assert gate.detail == "3 protected file(s) changed: listed, not judged"
    assert gate.data["review"][:2] == ["kit.json", "tools/check.ps1"]
    assert "its [debug] section is protected" in gate.data["review"][2]
    assert runner.verdict([gate]) == (runner.PASS, 0)
    # The same change where a profile requires the gate: that is where it fails.
    held = runner.Gate("protected", True)
    verify.gate_protected(_run(repo, tmp_path), held)
    assert held.status == runner.FAIL and "review" not in held.data
    # What is printed is a list to read, under its own heading, and no problem.
    document = {
        "gates": [gate.row()],
        "test_counts": {"executed": 0, "discovered": 0},
        "run_id": "t1",
        "profile_id": "B1-0",
        "source_tree_sha256": "0" * 64,
        "final": True,
        "status": runner.PASS,
    }
    verify.print_report(document, None)
    printed = capsys.readouterr().out
    assert "----- protected: 3 changed, for review -----\n  kit.json\n  tools/check.ps1" in printed
    assert "problem(s)" not in printed
    assert "verify: PASSED" in printed


def test_without_a_parent_the_comparing_gates_are_unsupported_never_passed(
    repo: Path, tmp_path: Path
) -> None:
    gate = runner.Gate("protected", True)
    verify.gate_protected(_run(repo, tmp_path, parent="", changed=None), gate)
    assert gate.status == runner.UNSUPPORTED
    assert runner.verdict([gate]) == (runner.INCONCLUSIVE, 3)


def test_the_profile_gate_refuses_a_profile_that_is_not_the_frozen_one(
    repo: Path, tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.delenv(runner.PROFILE_HASH_VARIABLE, raising=False)
    run = _run(repo, tmp_path)
    free = runner.Gate("profile", True)
    verify.gate_profile(run, free)
    assert free.status == runner.PASS and "no frozen hash" in free.detail
    run.args.expect_profile = run.profile.sha256.upper()
    held = runner.Gate("profile", True)
    verify.gate_profile(run, held)
    assert (held.status, held.detail) == (runner.PASS, run.profile.id)
    monkeypatch.setenv(runner.PROFILE_HASH_VARIABLE, "0" * 64)
    run.args.expect_profile = ""
    changed = runner.Gate("profile", True)
    verify.gate_profile(run, changed)
    assert changed.status == runner.FAIL and "is not the frozen profile" in changed.problems[0]


def test_a_missing_required_tool_fails_the_run_before_anything_is_judged(
    repo: Path, tmp_path: Path
) -> None:
    gate = runner.Gate("tools", True)
    verify.gate_tools(_run(repo, tmp_path), gate)
    assert gate.status == runner.FAIL
    assert "tools/check.ps1: required by the profile and not in the project" in gate.problems


def test_a_file_that_changes_during_a_run_fails_the_identity_gate(
    repo: Path, tmp_path: Path
) -> None:
    run = _run(repo, tmp_path)
    still = runner.Gate("identity", True)
    verify.gate_identity(run, still)
    assert still.status == runner.PASS
    _write(
        repo,
        {
            "scripts/core/rules.gd": "extends RefCounted\n# edited meanwhile\n",
            "scripts/new.gd": "x",
        },
    )
    moved = runner.Gate("identity", True)
    verify.gate_identity(run, moved)
    assert moved.status == runner.FAIL
    assert moved.data["changed_during_run"] == ["scripts/core/rules.gd", "scripts/new.gd"]


def _report(run: verify.Run) -> dict:
    run.gates = [runner.Gate("identity", True, runner.PASS, started="t0", ended="t1", seconds=0.1)]
    return verify.report_document(run, "t0")


def test_a_report_fits_its_schema_and_goes_stale_when_the_tree_moves(
    repo: Path, tmp_path: Path, monkeypatch, capsys
) -> None:
    _write(
        repo, {"tools/verification/profile.json": (REPO / runner.PROFILE_PATH).read_text("utf-8")}
    )
    monkeypatch.setattr(kit_config, "REPO", repo)
    run = _run(
        repo, tmp_path, profile=runner.load_profile(repo), manifest=runner.source_manifest(repo)
    )
    document = _report(run)
    assert schema.problems(document, "report") == []
    assert (document["status"], document["exit_code"], document["final"]) == ("pass", 0, True)
    assert document["source_tree_sha256"] == runner.digest(runner.source_manifest(repo))
    runs = runner.runs_folder(repo, run.profile)
    runner.write_json(runs / "t1" / runner.REPORT_NAME, document)
    runner.write_json(
        runs / runner.LATEST_NAME, {"run_id": "t1", "report": f"t1/{runner.REPORT_NAME}"}
    )
    assert verify.main(["report", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["current"] is True
    # The source moved: the report is about another tree and proves nothing about this one.
    _write(repo, {"scripts/core/rules.gd": "extends RefCounted\n# later\n"})
    assert verify.main(["report"]) == 1
    said = capsys.readouterr().out.strip().splitlines()
    # The old verdict is not repeated: the last line says what holds now.
    assert said[-1].startswith("verify: STALE: the last report proves nothing now: it is about")
    assert not any("PASSED" in line for line in said)
    # A hand-written verdict that does not fit the schema is refused as well.
    (repo / "scripts" / "core" / "rules.gd").write_text(
        "extends RefCounted\n\n\nfunc one() -> int:\n\treturn 1\n", encoding="utf-8", newline="\n"
    )
    runner.write_json(runs / "t1" / runner.REPORT_NAME, {"status": "pass", "exit_code": 0})
    assert verify.main(["report"]) == 1


def test_usage_errors_exit_2_and_say_what_is_wrong(repo: Path, monkeypatch, capsys) -> None:
    monkeypatch.setattr(kit_config, "REPO", repo)
    assert verify.main(["doctor"]) == 2
    assert "cannot read the verification profile" in capsys.readouterr().err
    _write(repo, {"tools/verification/profile.json": '{"schema_version": 1}'})
    assert verify.main(["run", "--changed"]) == 2
    assert "does not fit its schema" in capsys.readouterr().err
    with pytest.raises(SystemExit) as stopped:
        verify.main(["run"])
    assert stopped.value.code == 2


def test_a_signature_written_over_several_lines_does_not_end_its_function() -> None:
    """gdformat closes a long signature in column 0. The body below it is the function's:
    a hash of the signature alone would call two different tests the same."""
    text = (
        "extends GdUnitTestSuite\n\n\n"
        "func test_wide(\n\tvalue: int,\n\ttest_parameters := [[1], [2]]\n) -> void:\n"
        "\tassert_int(value).is_greater(0)\n\n\n"
        "const AFTER: Array[int] = [\n\t1,\n]\n\n\n"
        "func test_next() -> void:\n\tpass\n"
    )
    source = requirements.function_source(text, "test_wide")
    assert source is not None and source.endswith("\tassert_int(value).is_greater(0)")
    weaker = text.replace("is_greater(0)", "is_greater(-9)")
    assert requirements.function_sha256(weaker, "test_wide") != requirements.function_sha256(
        text, "test_wide"
    )
    # What the suite shares besides its tests: the constant, whole, and no line of a test.
    shared = requirements.shared_source(text)
    assert shared == "extends GdUnitTestSuite\nconst AFTER: Array[int] = [\n\t1,\n]"
    assert requirements.shared_source(weaker) == shared


# ------------------------------------------------- strings that run over several lines

# A suite whose constants and tests hold string literals of several lines: a line in
# column 0, a line that begins with "#", an empty line and spaces at a line's end are all
# the text of a string there, and a quote in a comment opens none.
LITERALS = (
    "extends GdUnitTestSuite\n\n"
    'const EXPECTED: String = """\n# new\n\nrow  \n"""\n'
    'const QUOTE: String = "\\""\n\n\n'
    "func test_a() -> void:\n"
    '\tvar fixture: String = """\nrow\n# kept\n"""\n'
    "\tassert_str(fixture).is_equal(EXPECTED)\n\n\n"
    "# About b: it's \"quoted\n"
    "func test_b() -> void:\n"
    "\tvar last: String = '''\n# the end'''\n"
)


def test_a_function_does_not_end_at_a_line_of_a_string_that_starts_in_column_0(
    repo: Path,
) -> None:
    """The function was cut at `row`, the first line of its fixture: an assertion changed
    after the string left the hash as it was, and the changed test was called unchanged."""
    assert requirements.function_source(LITERALS, "test_a") == (
        'func test_a() -> void:\n\tvar fixture: String = """\nrow\n# kept\n"""\n'
        "\tassert_str(fixture).is_equal(EXPECTED)"
    )
    stricter = LITERALS.replace("is_equal(EXPECTED)", "is_not_equal(EXPECTED)")
    assert requirements.function_sha256(stricter, "test_a") != requirements.function_sha256(
        LITERALS, "test_a"
    )
    # A string's last line that begins with "#" is no comment trailing the function.
    assert requirements.function_source(LITERALS.replace("\n", "\r\n"), "test_b") == (
        "func test_b() -> void:\n\tvar last: String = '''\n# the end'''"
    )
    assert requirements.function_sha256(
        LITERALS.replace("# the end", "# the start"), "test_b"
    ) != requirements.function_sha256(LITERALS, "test_b")
    # Spaces at the end of a line are the string's inside one, and nobody's outside.
    assert requirements.function_sha256(
        LITERALS.replace("\nrow\n", "\nrow \n"), "test_a"
    ) != requirements.function_sha256(LITERALS, "test_a")
    assert requirements.function_sha256(
        LITERALS.replace("-> void:\n", "-> void:  \n"), "test_a"
    ) == requirements.function_sha256(LITERALS, "test_a")
    # A `func` line that is the text of a string is no function.
    quoted = LITERALS.replace("# new\n", "func test_z() -> void:\n")
    assert requirements.function_source(quoted, "test_z") is None
    assert requirements.function_source(quoted, "test_a") is not None
    # The guard that reads those hashes: a new link to a test of the parent, changed after
    # its string, is a test changed for the behaviour.
    _write(repo, {"test/unit/test_rules.gd": LITERALS})
    _git(repo, "add", "-A")
    _git(repo, "commit", "--quiet", "-m", "a suite with strings")
    _write(repo, {"spec/current.md": "- P01-R01: one is one\n- P01-R02: one stays one\n"})
    parent = _registry()
    linked = _registry()
    linked["requirements"].append(
        dict(parent["requirements"][0], id="P01-R02", evidence="sensitivity")
    )
    assert len(_assess(repo, linked, parent).problems) == 1
    _write(repo, {"test/unit/test_rules.gd": stricter})
    assert _assess(repo, linked, parent).problems == []


def test_what_a_suite_shares_keeps_the_text_of_its_strings(repo: Path) -> None:
    """`# new` inside a constant was dropped as a comment: the expected value changed, the
    hash did not, and a quick run took the red captured against the old value for current."""
    shared = requirements.shared_source(LITERALS)
    assert shared == (
        'extends GdUnitTestSuite\nconst EXPECTED: String = """\n# new\n\nrow  \n"""\n'
        'const QUOTE: String = "\\""'
    )
    assert requirements.shared_source(LITERALS.replace("\n", "\r\n")) == shared
    for changed in ("# old\n\nrow  \n", "# new\nrow  \n", "# new\n\nrow\n"):
        other = LITERALS.replace("# new\n\nrow  \n", changed)
        assert requirements.shared_source(other) != shared, changed
    # A line of a test's own string in column 0 does not end the test: what follows it is
    # still the test's, and no part of what the suite shares.
    stricter = LITERALS.replace("is_equal(EXPECTED)", "is_not_equal(EXPECTED)")
    assert requirements.shared_source(stricter) == shared
    # A comment between two statements is still left out, with the quote it holds.
    assert requirements.shared_source(LITERALS.replace("it's", "it is")) == shared
    # The record of a red is bound to it.
    test = "test/unit/test_rules.gd::test_a"
    _write(repo, {"test/unit/test_rules.gd": LITERALS})
    bound = red_green.binding(repo, runner.source_manifest(repo), [], test)
    record = {"kind": "red_green", "parent_commit": "abc", **bound}
    assert red_green.current(record, "abc", bound)
    _write(repo, {"test/unit/test_rules.gd": LITERALS.replace("# new", "# old")})
    moved = red_green.binding(repo, runner.source_manifest(repo), [], test)
    assert moved["test_function_sha256"] == bound["test_function_sha256"]
    assert moved["suite_shared_sha256"] != bound["suite_shared_sha256"]
    assert not red_green.current(record, "abc", moved)


# ----------------------------------------------------- a mutant's run that did not end whole


def test_a_failed_assertion_beside_a_suite_that_never_reported_is_no_kill() -> None:
    """One suite failed an assertion and another ended without a result: the kill was
    counted before anybody asked whether the run had ended whole."""
    lost = "res://test/unit/test_other.gd"
    cut = _suite_run(never_reported=[lost])
    outcome, detail, killers = mutation.judge(cut, approved=False)
    assert (outcome, killers) == (mutation.TOOL_ERROR, [])
    assert detail == f"a suite never reported: {lost}; 1 test(s) had failed by a failed assertion"
    result = mutation.Result(_mutant(), outcome, detail)
    assert mutation.gate_problems([result]) and not mutation.definite_problems([result])
    # With no failed assertion the words are the ones they were.
    silent = _suite_run("passed", code=0, never_reported=[lost])
    assert mutation.judge(silent, approved=False) == (
        mutation.TOOL_ERROR,
        f"a suite never reported: {lost}",
        [],
    )
    # A run that ended whole with a failed assertion is the kill it was.
    assert mutation.judge(_suite_run(), approved=False) == (
        mutation.KILLED,
        "1 test(s) failed by a failed assertion",
        ["test/unit/test_rules.gd::test_a"],
    )


# ------------------------------------------------------------- the pictures a run keeps


def test_two_scenario_paths_never_share_the_name_of_a_kept_screenshot(
    tmp_path: Path, monkeypatch
) -> None:
    """test/sequences/a/b.json and test/sequences/a__b.json are two scenarios. Their parts
    joined with "__" were one name: the second picture was refused as the first's."""
    scenarios = ["test/sequences/a/b.json", "test/sequences/a__b.json"]
    found = _play(tmp_path, monkeypatch, _Game(tmp_path / "shots"), scenarios)
    assert (found.status, found.problems) == (runner.PASS, [])
    kept = [Path(shot["path"]) for shot in found.screenshots]
    assert [path.name for path in kept] == [
        "test__sequences__a__b__smoke.png",
        "test__sequences__a~5F~5Fb__smoke.png",
    ]
    assert [path.read_text("utf-8") for path in kept] == ["picture 1", "picture 2"]
    # Wherever an underscore could be taken for part of the "__" between two parts, and
    # for the mark that says so: no two of these are one name.
    pairs = [
        ("a/b.json", "c.png"),
        ("a__b.json", "c.png"),
        ("a.json", "b__c.png"),
        ("a_/b.json", "c.png"),
        ("a/_b.json", "c.png"),
        ("a_/_b.json", "c.png"),
        ("a___b.json", "c.png"),
        ("a~5F~5Fb.json", "c.png"),
        ("a~5F/b.json", "c.png"),
        ("_/a/b.json", "c.png"),
        ("/a/b.json", "c.png"),
    ]
    names = [runtime._kept_name(scenario, picture) for scenario, picture in pairs]
    assert len(set(names)) == len(pairs), names
    assert not any(character in name for name in names for character in "/\\:")
    # A name with an underscore that can be taken for nothing else is the name it was.
    assert (
        runtime._kept_name("test/sequences/lamp_walk.json", "lit_1.png")
        == "test__sequences__lamp_walk__lit_1.png"
    )


class _Retakes(_Game):
    """A game whose scenario takes smoke.png twice: the second picture is written over
    the first, and the sequence reports the one file for both steps."""

    def send(self, _root: Path, action: str, args: dict | None = None, **_how: object) -> dict:
        answer = super().send(_root, action, args, **_how)
        if action == "input_sequence_status":
            answer["data"]["results"] = answer["data"]["results"] * 2
        return answer


def test_a_picture_taken_twice_under_one_name_is_one_screenshot(
    tmp_path: Path, monkeypatch
) -> None:
    """The second capture replaced the first in the game's folder, and the run counted the
    one image that was left as two: a profile that asks for two pictures passed on it."""
    scenario = "test/sequences/smoke.json"
    found = _play(tmp_path / "one", monkeypatch, _Retakes(tmp_path / "shots"), [scenario])
    assert (found.status, found.problems) == (runner.PASS, [])
    (shot,) = found.screenshots
    (row,) = found.scenarios
    assert row["screenshots"] == [shot["path"]] and row["screenshots_replaced"] == 1
    assert found.detail == "1 of 1 scenario(s) passed, 1 screenshot(s) kept"
    assert [path.name for path in (tmp_path / "one" / "run" / "screenshots").iterdir()] == [
        "test__sequences__smoke__smoke.png"
    ]
    assert shot["sha256"] == runner.sha256_file(Path(shot["path"]))
    # Two pictures asked for, one image there: not met by naming it twice.
    monkeypatch.setitem(RUNTIME_POLICY, "screenshots_required", 2)
    short = _play(tmp_path / "two", monkeypatch, _Retakes(tmp_path / "shots"), [scenario])
    assert short.status == runner.FAIL
    assert short.problems == [
        f"{scenario}: took 1 screenshot(s), the profile asks for 2: a scenario shows what "
        "it reached; 1 more was written over an earlier one of the same file name"
    ]
    assert len(short.screenshots) == 1
    # A scenario that took one picture once says nothing of the kind.
    once = _play(tmp_path / "once", monkeypatch, _Game(tmp_path / "shots"), [scenario])
    assert once.scenarios[0]["screenshots_replaced"] == 0
    assert once.problems == [
        f"{scenario}: took 1 screenshot(s), the profile asks for 2: a scenario shows what "
        "it reached"
    ]


def test_a_run_never_lists_more_pictures_than_its_folder_holds(tmp_path: Path, monkeypatch) -> None:
    """Two spellings that differ in a capital are two names here and, on a file system
    that ignores case, one file: the second picture went over the first, whose row went on
    naming a hash that no file had."""
    scenarios = ["test/sequences/Smoke.json", "test/sequences/smoke.json"]
    found = _play(tmp_path, monkeypatch, _Game(tmp_path / "shots"), scenarios)
    files = list((tmp_path / "run" / "screenshots").iterdir())
    assert len(found.screenshots) == len(files)
    for shot in found.screenshots:
        assert shot["sha256"] == runner.sha256_file(Path(shot["path"]))
    if len(files) == 2:
        assert (found.status, found.problems) == (runner.PASS, [])
    else:
        assert found.status == runner.FAIL
        assert found.problems[0] == (
            "test/sequences/smoke.json: the screenshot smoke.png would replace "
            "test__sequences__smoke__smoke.png, a file the run folder holds already"
        )
        assert Path(found.screenshots[0]["path"]).read_text("utf-8") == "picture 1"
