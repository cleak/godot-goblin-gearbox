"""The kit's repository holds no game. A game at its root is what every project made from
the kit starts as, and what an agent then builds on: reference games live on branches of
their own. The one game here is the fixture the kit's own tests drive, hidden from Godot
and never installed."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
# Where the kit's own Godot files live. Anything else at the root would be a game's.
KIT_FOLDERS = ("addons/", "tools/", "test/kit/")
GAME_FILES = ("*.gd", "*.tscn", "*.scn", "*.tres", "*.res", "*.gdshader", "*.gdshaderinc")
FIXTURE = REPO / "tools" / "tests" / "fixtures"


def tracked(*patterns: str) -> list[str]:
    try:
        listed = subprocess.run(
            ["git", "ls-files", "-z", "--", *patterns],
            cwd=REPO,
            capture_output=True,
            check=False,
        )
    except OSError:
        pytest.skip("git is not here to list the kit's files")
    if listed.returncode != 0:
        pytest.skip("this copy of the kit is not a git checkout")
    return [name for name in listed.stdout.decode("utf-8").split("\0") if name]


def test_no_script_scene_or_resource_of_a_game_lies_outside_the_kit_s_folders() -> None:
    stray = [name for name in tracked(*GAME_FILES) if not name.startswith(KIT_FOLDERS)]
    assert stray == [], "a game's files at the root of the kit: " + ", ".join(stray)


def test_the_root_project_starts_no_game() -> None:
    settings = (REPO / "project.godot").read_text(encoding="utf-8")
    assert "run/main_scene" not in settings
    for folder in ("scripts", "scenes", "spec"):
        assert tracked(f"{folder}/*") == [], f"{folder}/ is a game's folder"


def test_the_fixture_game_is_hidden_from_godot_and_from_an_install() -> None:
    assert (FIXTURE / "sample_game" / "project.godot").is_file(), "the kit's tests drive it"
    # Godot skips a folder that holds this file: the fixture's classes are not the kit's.
    assert (FIXTURE / ".gdignore").is_file()
    # install.ps1 never copies tools/tests/: read its own word for it.
    installer = (REPO / "install.ps1").read_text(encoding="utf-8")
    assert "tools/tests/" in installer and "Not installed" in installer
