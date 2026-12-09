"""The sample game is a fixture (_sample_game.py): whole, and nothing of the root project.

The repository root is the kit's own Godot project and holds no game. Every gate run
there finds its files through one walk (tools/kit_config.py, .ps1 and .gd), which leaves
out what Godot does not scan: a folder with a .gdignore, and a folder with a project.godot
of its own. tools/tests/fixtures/ holds the first and the game the second: these tests
ask the root's gates for their files and find none of the game's.
"""

from __future__ import annotations

import dataclasses
import json
import re
import sys
from pathlib import Path

from _gate_fixtures import REPO
from _sample_game import SAMPLE_GAME, sample_files

sys.path.insert(0, str(REPO / "tools"))
sys.path.insert(0, str(REPO / "tools" / "ci"))
import check_architecture  # noqa: E402
import class_cache  # noqa: E402
import kit_config  # noqa: E402
import select_suites  # noqa: E402
import suites as suite_rules  # noqa: E402

INSIDE = SAMPLE_GAME.relative_to(REPO).as_posix() + "/"
# Everything a gate reads: scripts, scenes, resources, shaders, their sidecars.
GATE_SUFFIXES = (".gd", ".tscn", ".scn", ".tres", ".res", ".gdshader", ".gdshaderinc", ".uid")
SECTION = re.compile(r"^\[(\w+)\]\n(.*?)(?=^\[\w+\]\n|\Z)", re.MULTILINE | re.DOTALL)


def _relative(paths: list[Path]) -> list[str]:
    return [path.relative_to(REPO).as_posix() for path in paths]


def test_the_fixture_is_the_whole_game_at_the_paths_a_project_gives_it() -> None:
    files = set(sample_files())
    assert {
        "project.godot",
        "main.tscn",
        "scripts/core/board.gd",
        "scripts/game/game.gd",
        "scripts/game/dev_commands.gd",
        "spec/current.md",
        "spec/requirements.json",
        "test/mutations/board.json",
        "test/sequences/smoke.json",
        "test/sequences/lamp.schedule.json",
        check_architecture.MANIFEST,
    } <= files
    # Godot's ids travel with their scripts: a scene finds its script by them.
    scripts = {name for name in files if name.endswith(".gd")}
    assert len(scripts) == 6 and {name + ".uid" for name in scripts} <= files
    scene = (SAMPLE_GAME / "main.tscn").read_text(encoding="utf-8")
    for script in ("scripts/game/game.gd", "scripts/game/dev_commands.gd"):
        uid = (SAMPLE_GAME / (script + ".uid")).read_text(encoding="utf-8").strip()
        assert f'uid="{uid}" path="res://{script}"' in scene
    # What the registry and the mutants name is there.
    registry = json.loads((SAMPLE_GAME / "spec" / "requirements.json").read_text("utf-8"))
    named = {registry["task"]}
    for row in registry["requirements"]:
        named.update(test.split("::")[0] for test in row["tests"])
        named.update(row.get("scenarios", []))
    named.update(row["test"].split("::")[0] for row in registry["properties"])
    mutants = json.loads((SAMPLE_GAME / "test" / "mutations" / "board.json").read_text("utf-8"))
    for mutant in mutants["mutants"]:
        named.update([mutant["file"], *mutant["tests"]])
    assert named <= files, sorted(named - files)


def _sections(settings: Path) -> dict[str, str]:
    return dict(SECTION.findall(settings.read_text(encoding="utf-8")))


def test_the_game_is_judged_under_the_settings_the_kit_ships() -> None:
    """The game's project.godot replaces the kit's in the project that is judged. A strict
    warning, the autoload, a plugin or an input action the kit gains must reach the game
    too: the two files differ in the scene to start and in what they call themselves."""
    kit, game = _sections(REPO / "project.godot"), _sections(SAMPLE_GAME / "project.godot")
    assert sorted(kit) == sorted(game)
    assert {"application", "autoload", "debug", "devtools", "editor_plugins", "input"} <= set(kit)
    for name in kit:
        if name != "application":
            assert game[name] == kit[name], f"[{name}] of the sample game is not the kit's"
    scene = 'run/main_scene="res://main.tscn"\n'
    assert scene in game["application"] and "run/main_scene" not in kit["application"]
    described = re.compile(r"^config/description=.*\n", re.MULTILINE)
    rest = described.sub("", game["application"].replace(scene, ""))
    assert rest == described.sub("", kit["application"])


def test_the_walk_every_gate_uses_finds_nothing_of_the_fixture_at_the_root() -> None:
    config = kit_config.load(REPO)
    assert (SAMPLE_GAME.parent / ".gdignore").is_file()
    assert kit_config.is_skipped_dir(SAMPLE_GAME.parent, config)
    # The authored set: lint, the type check, validate-all, project-lint, slop, ternaries.
    authored = _relative(kit_config.source_files(GATE_SUFFIXES, config=config))
    assert authored and not [name for name in authored if name.startswith("tools/tests/")]
    # Asked for by name the game's files are found: the walk left them out for where they
    # lie, not because nothing is there.
    asked = _relative(kit_config.source_files((".gd",), path=SAMPLE_GAME, config=config))
    assert f"{INSIDE}scripts/core/board.gd" in asked
    # What Godot scans, addons and all: the class cache, the suites of the test runner.
    scanned = dataclasses.replace(config, source_exclude=(), source_include=())
    everything = _relative(kit_config.source_files(GATE_SUFFIXES, config=scanned))
    assert not [name for name in everything if name.startswith(INSIDE)]
    declared = {name for name, _path in class_cache.classes_on_disk(config)}
    assert "Board" not in declared and "GdUnitTestSuite" in declared
    # The test lint: the root's suites are the kit's own, and the game's suites are not
    # "suites outside the test folder, which never run" of this project.
    described = suite_rules.describe(config)
    assert described["outside"] == []
    suites = [row["path"] for row in described["scripts"] if row["kind"] == suite_rules.SUITE]
    assert suites and all(name.startswith("test/kit/") for name in suites)


def test_a_change_to_the_fixture_selects_no_suite_of_the_root_and_widens_nothing() -> None:
    config = kit_config.load(REPO)
    for name in ("scripts/core/board.gd", "test/unit/test_board.gd", "main.tscn", "project.godot"):
        changed = INSIDE + name
        assert (REPO / changed).is_file()
        assert not select_suites.is_source(changed, config), changed
        selection = select_suites.select(REPO, [changed])
        assert (selection.widened_by, selection.suites) == ("", {}), changed


def test_the_root_has_no_layers_to_check_and_says_so(capsys) -> None:
    """The layering rules are a game's. The root holds none, and the check does what its
    own first lines say of such a project: one line, exit 0. tools/check.ps1 lists the
    gate as skipped there."""
    assert not (REPO / check_architecture.MANIFEST).exists()
    assert not check_architecture.configured(REPO)
    assert check_architecture.main([], root=REPO) == 0
    said = capsys.readouterr().out.strip()
    assert said == f"architecture: not configured (no {check_architecture.MANIFEST})"
