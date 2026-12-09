"""The game the kit's tests drive: light three lamps on a 7x5 grid.

The repository root holds the kit and no game. The game lies in
tools/tests/fixtures/sample_game, at the paths a project made from the kit would give it
(project.godot, main.tscn, scripts/, spec/, test/, tools/ci/architecture_modules.json).
The .gdignore above it keeps it from the root project and from every gate run there. It is
no project by itself: the addons, the tools and the icon are the kit's.

    sample_project(tmp_path / "game")            # the kit with the game laid over it
    SAMPLE_GAME / "spec" / "requirements.json"   # one of its files, read where it lies
"""

from __future__ import annotations

import sys
from pathlib import Path

from _gate_fixtures import REPO

SAMPLE_GAME = REPO / "tools" / "tests" / "fixtures" / "sample_game"
# What a project made from the kit holds none of: the kit's own tests, this game among them.
KIT_TESTS = ("tools/tests/", "test/kit/")


def _input_files() -> list[str]:
    """Every file of this repository that git tracks or would: the rule of a verification
    run (tools/verification/runner.py), so no cache and no local setting is copied."""
    tools = str(REPO / "tools")
    if tools not in sys.path:
        sys.path.insert(0, tools)
    from verification import runner

    return runner.source_files(REPO)


def sample_files() -> list[str]:
    """The game's files, as paths inside the project they are laid over."""
    inside = SAMPLE_GAME.relative_to(REPO).as_posix() + "/"
    return [name.removeprefix(inside) for name in _input_files() if name.startswith(inside)]


def sample_project(root: Path, left_out: tuple[str, ...] = ()) -> None:
    """Write the kit into `root` and the sample game over it: the game's project.godot
    replaces the kit's. Never the kit's own tests. `left_out`: what else of the result is
    not written, as project-relative paths (a folder ends in "/")."""
    apart = (*KIT_TESTS, *left_out)
    game = sample_files()
    assert "main.tscn" in game, f"no sample game in {SAMPLE_GAME}"
    for source, names in ((REPO, _input_files()), (SAMPLE_GAME, game)):
        for name in names:
            if name.startswith(apart):
                continue
            target = root / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes((source / name).read_bytes())
