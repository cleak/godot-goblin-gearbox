"""The verdict itself: `tools/verify.py run --full` on the kit with the sample game.

The repository root holds no game: it has no registry, no scenario and no scene to start,
so no full run there can pass. This is where "verify: PASSED" is proved. The kit and the
game (_sample_game.py) are written into a folder of their own, committed on `main`, and
judged by the documented command, with nothing stood in: check.ps1 and every gate of it,
each suite, the mutants, the game in a window.

It needs what a full run needs: Godot, PowerShell, uv, git, and a machine that renders a
frame in a window. Where no frame can be rendered (no display on Linux, a hosted runner
without a graphics driver) the test is skipped and says so: a skip proves nothing there.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _gate_fixtures import (
    LINUX,
    NEEDS_PWSH,
    NEEDS_UV,
    clean_env,
    forget,
    real_godot,
    user_data_env,
    write,
)
from _sample_game import SAMPLE_GAME, sample_project

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from verification import runner  # noqa: E402

# What a developer's shell may hold that would change what the run judges, or with what.
VERIFY_VARIABLES = (
    runner.PARENT_VARIABLE,
    runner.RUN_ID_VARIABLE,
    runner.ENVIRONMENT_VARIABLE,
    runner.PROFILE_HASH_VARIABLE,
    "VIRTUAL_ENV",
)
# Longer than the run takes on a slow machine; past it the whole tree is killed.
RUN_SECONDS = 2700

# Seconds a window may take to open, draw and close again.
WINDOW_SECONDS = 120
WINDOW_PROJECT = 'config_version=5\n\n[application]\n\nconfig/name="Window probe"\n'
WINDOW_SCENE = '[gd_scene format=3]\n\n[node name="Probe" type="Node2D"]\n'

pytestmark = [pytest.mark.real_godot, NEEDS_PWSH, NEEDS_UV]


def _git(root: Path, *args: str) -> None:
    identity = ["-c", "user.name=Kit Test", "-c", "user.email=kit@example.invalid"]
    # A developer who signs commits may have no key at hand here.
    identity += ["-c", "commit.gpgsign=false"]
    done = subprocess.run(
        ["git", *identity, *args], cwd=root, capture_output=True, text=True, check=False
    )
    assert done.returncode == 0, done.stdout + done.stderr


def _why_no_window(godot: str, folder: Path) -> str:
    """ "" when this Godot opens a window, draws and ends by itself on this machine; else
    why not. Asked of an empty scene and of nothing of the kit: a machine without a
    graphics driver (a hosted runner) leaves Godot at a dialog, or ends it with an error,
    and the run that follows would fail for the machine's reason, not for the game's."""
    probe = folder / "window probe"
    write(probe / "project.godot", WINDOW_PROJECT + 'run/main_scene="res://probe.tscn"\n')
    write(probe / "probe.tscn", WINDOW_SCENE)
    env = clean_env(**user_data_env(folder / "window probe user"))
    command = [godot, "--path", str(probe), "--audio-driver", "Dummy", "--quit-after", "3"]
    done = runner.run_process(command, WINDOW_SECONDS, probe, env)
    if done.timed_out:
        return f"Godot did not draw and end in {WINDOW_SECONDS} s"
    return "" if done.code == 0 else f"Godot ended with exit code {done.code}"


def test_a_full_run_passes_on_the_kit_with_the_sample_game(tmp_path: Path) -> None:
    godot = real_godot()
    if godot is None:
        pytest.skip("no Godot resolves here: run tools/install_godot.ps1 or set GODOT_BIN")
    if LINUX and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        # The runtime gate then ends "unsupported" and the run inconclusive: no verdict.
        pytest.skip("no display: a full run renders the game (xvfb-run -a gives one)")
    cannot = _why_no_window(godot, tmp_path)
    if cannot:
        pytest.skip(f"this machine renders no frame in a window ({cannot}): no verdict here")
    root = tmp_path / "game"
    sample_project(root)
    _git(root, "init", "--quiet", "--initial-branch=main")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "the kit with the sample game")

    env = clean_env(GODOT_BIN=godot)
    forget(env, *VERIFY_VARIABLES)
    uv = shutil.which("uv")
    assert uv is not None
    done = runner.run_process(
        [uv, "run", "python", "tools/verify.py", "run", "--full"], RUN_SECONDS, root, env
    )
    assert not done.timed_out, done.output
    runs = root / "artifacts" / "verify"
    assert (runs / runner.LATEST_NAME).is_file(), done.output
    latest = json.loads((runs / runner.LATEST_NAME).read_text("utf-8"))
    report = json.loads((runs / latest["report"]).read_text("utf-8"))
    judged = {gate["name"]: gate["status"] for gate in report["gates"] if gate["required"]}
    cannot_render = judged.pop("runtime") == runner.UNSUPPORTED
    if cannot_render and set(judged.values()) <= {runner.PASS, runner.NOT_APPLICABLE}:
        # Every other gate passed and this machine shows no frame: inconclusive, which is
        # no verdict and no failure of the kit. Not a pass either: the test did not run.
        assert done.code == runner.EXIT_INFRASTRUCTURE, done.output
        pytest.skip("the game renders no frame on this machine: the run is inconclusive")
    assert done.code == 0, done.output
    assert runner.last_line(done.output).startswith("verify: PASSED ("), done.output
    assert (report["status"], report["exit_code"]) == (runner.PASS, 0)
    assert (report["mode"], report["final"]) == ("full", True)
    # The tree that was judged is the commit: nothing was written into it on the way.
    assert report["candidate_commit"] == report["parent_commit"] != ""
    assert report["candidate_dirty"] is False
    gates = {gate["name"]: gate for gate in report["gates"]}
    for name, gate in gates.items():
        if gate["required"]:
            assert gate["status"] in (runner.PASS, runner.NOT_APPLICABLE), (name, gate)
    # A new test would ask for a red; this candidate is its own parent and adds none.
    assert gates["red-green"]["status"] == runner.NOT_APPLICABLE

    # check.ps1 judged the game and not an empty project: the gates that need a game
    # ran, and the one gate left out is the kit's own tests, which this project lacks.
    check = {row["name"]: row["status"] for row in gates["check"]["data"]["gates"]}
    for name in ("gdlint", "typecheck", "validate-all", "scenes", "architecture", "tests"):
        assert check[name] == runner.PASS, (name, check)
    assert check["pytest"] == runner.NOT_APPLICABLE

    # Every test function of the game ran: none skipped, none missing.
    counts = report["test_counts"]
    assert counts["executed"] == counts["discovered"] > 0 and counts["skipped"] == 0
    registry = json.loads((SAMPLE_GAME / "spec" / "requirements.json").read_text("utf-8"))
    held = gates["requirements"]["data"]["counts"]
    assert held["active"] == len(registry["requirements"]) and held["exemptions"] == 0
    # The property the registry promises, and each mutant the game defines, killed.
    assert any(run["id"] == "board-walk" for run in gates["properties"]["data"]["runs"])
    mutants = json.loads((SAMPLE_GAME / "test" / "mutations" / "board.json").read_text("utf-8"))
    killed = gates["mutation"]["data"]["counts"]
    assert killed["killed_behaviorally"] == len(mutants["mutants"]) > 0
    assert gates["mutation"]["data"]["unresolved"] == 0 and killed["survived"] == 0
    # Played through ordinary input, in a window, and a picture kept of it.
    played = gates["runtime"]["data"]
    assert [row["status"] for row in played["scenarios"]] == ["passed"]
    assert played["scenarios"][0]["scenario"] == "test/sequences/smoke.json"
    assert len(played["screenshots"]) == 1
    assert Path(played["screenshots"][0]["path"]).is_file()
