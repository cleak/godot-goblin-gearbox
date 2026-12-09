"""The rendered lane: start the game in a window, drive it with ordinary input, keep what
it showed.

Headless tests prove no picture, no shader and no reachable control. `run` starts the
project the way an agent's runtime loop does (tools/godot.ps1, a session and a user data
folder of its own, both thrown away afterwards), runs each scenario (a DevTools sequence
file: press, wait, assert, screenshot) and copies every screenshot into the run folder
with its SHA-256. One image is one screenshot: a picture a scenario took twice under one
file name is the later one, counted once, and no kept picture is ever written over.

A hash proves which file it is, not that anybody looked: the report lists each picture
as "inspected": false, and opening them stays the reviewer's job.

It ends "unsupported", never "pass", where no frame can be rendered: no display, or a
game that answers as headless. It fails when a scenario fails, when one took no
screenshot although the profile asks for one, and when the engine logged an error while
the game ran, or the game can no longer say how many (it ended by itself, or does not
answer). Whatever happens the simulated inputs are released, the game is asked to
quit, and what does not quit is killed: the process tree this started, by its handle,
and nothing else.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

import devtools
import test_shards

from verification import runner

sys.path.insert(0, str(runner.TOOLS / "ci"))
import slot_pool  # noqa: E402

NO_DISPLAY = "no display"
QUIT_SECONDS = 15.0
# In one part of a kept screenshot's name, what `_kept_name` writes as "~" and two hex
# digits: "~", "/" and ":", and an underscore at either end of the part or beside another.
AMBIGUOUS = re.compile(r"[~/:]|(?<![^_])_|_(?![^_])")


@dataclass
class Outcome:
    # The file the game's output goes to.
    log: Path
    status: str = runner.NOT_RUN
    detail: str = ""
    problems: list[str] = field(default_factory=list)
    scenarios: list[dict] = field(default_factory=list)
    screenshots: list[dict] = field(default_factory=list)
    game: dict = field(default_factory=dict)
    command: list[str] = field(default_factory=list)


@contextlib.contextmanager
def user_data_at(folder: Path) -> Iterator[dict[str, str]]:
    """Make `folder` the place Godot keeps user:// for the game about to start, and for
    the client code in this process that has to find the game's mailbox there. Yields
    the environment for the game; this process's own is put back afterwards."""
    variable = test_shards.user_data_variable()
    before = os.environ.get(variable)
    os.environ[variable] = str(folder)
    try:
        yield dict(os.environ)
    finally:
        if before is None:
            os.environ.pop(variable, None)
        else:
            os.environ[variable] = before


def launch_command(root: Path, pwsh: str, arguments: list[str]) -> list[str]:
    return [
        pwsh,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(root / "tools" / "godot.ps1"),
        *arguments,
    ]


def _tail(path: Path, lines: int = 12) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.strip().splitlines()[-lines:])


def _wait(root: Path, group: slot_pool.ProcessGroup, seconds: float) -> dict | None:
    """The game's first answer; None when it ended, or the time ran out, before one."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline and group.process.poll() is None:
        try:
            return devtools.send_command(root, "ping", timeout=2.0)
        except devtools.NoMailboxError:
            time.sleep(0.2)
        except devtools.NoResponseError:
            continue
    return None


def _kept_name(scenario: str, picture: str) -> str:
    """The file name a scenario's screenshot is kept under: the parts of the scenario's
    path, without its ".json", then the picture's own name, with "__" between them.
    test/sequences/a/smoke.json and test/sequences/b/smoke.json both take a smoke.png,
    and each keeps its own. Two paths never share a name: an underscore that could be read
    as part of a "__" between two parts (at either end of a part, or beside another) is
    written "~5F", and "~", "/" and ":" as "~7E", "~2F" and "~3A". So a/b.json is kept as
    a__b__smoke.png and a__b.json as a~5F~5Fb__smoke.png."""
    parts = PurePosixPath(scenario.replace("\\", "/")).with_suffix("").parts
    return "__".join(
        AMBIGUOUS.sub(lambda mark: f"~{ord(mark.group()):02X}", part) for part in (*parts, picture)
    )


def _run_scenario(root: Path, scenario: str, seconds: float, shots: Path, found: Outcome) -> None:
    row: dict = {
        "scenario": scenario,
        "status": "failed",
        "message": "",
        "screenshots": [],
        # Pictures the game wrote over an earlier one of this scenario: they are not kept.
        "screenshots_replaced": 0,
    }
    found.scenarios.append(row)
    try:
        steps = devtools.load_sequence(root / scenario)["steps"]
        started = devtools.send_command(
            root, "input_sequence", {"steps": steps, "timeout": seconds}
        )
        sequence_id = (started.get("data") or {}).get("sequence_id")
        if not started.get("success") or not isinstance(sequence_id, str):
            row["message"] = str(started.get("message", "the sequence did not start"))
            found.problems.append(f"{scenario}: {row['message']}")
            return
        result = devtools.wait_for_sequence_result(root, sequence_id, seconds + 15.0)
    except (devtools.UsageError, devtools.NoResponseError, RuntimeError) as error:
        row["message"] = str(error)
        found.problems.append(f"{scenario}: {error}")
        return
    outcome = result.get("data") or {}
    row["status"] = str(outcome.get("status", "failed"))
    row["message"] = str(result.get("message", ""))
    row["completed_steps"] = outcome.get("completed_steps", 0)
    if row["status"] != "passed":
        found.problems.append(f"{scenario}: {row['message']}")
    taken: set[Path] = set()
    for written in devtools.sequence_screenshots(outcome):
        source = Path(written)
        if not source.is_file():
            found.problems.append(f"{scenario}: the screenshot {source.name} is not on disk")
            continue
        if source in taken:
            # This scenario took the file before: the game wrote the later picture over
            # the earlier one, and the one image that is left is one screenshot.
            row["screenshots_replaced"] += 1
            continue
        taken.add(source)
        target = shots / _kept_name(scenario, source.name)
        kept = {shot["path"]: shot["scenario"] for shot in found.screenshots}
        other = kept.get(str(target))
        if other is not None:
            found.problems.append(
                f"{scenario}: the screenshot {source.name} would replace the one kept for "
                f"{other}: both are named {target.name} in the run folder"
            )
            continue
        if target.exists():
            # Not one of the names above, and one file all the same: a file system that
            # ignores case, or a folder a run had before. A kept picture is never replaced.
            found.problems.append(
                f"{scenario}: the screenshot {source.name} would replace {target.name}, "
                "a file the run folder holds already"
            )
            continue
        shots.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        entry = {
            "scenario": scenario,
            "path": str(target),
            "sha256": runner.sha256_file(target),
            "bytes": target.stat().st_size,
            "inspected": False,
        }
        row["screenshots"].append(entry["path"])
        found.screenshots.append(entry)


def _stop(root: Path, group: slot_pool.ProcessGroup, found: Outcome) -> None:
    """Release, ask to quit, wait; then end what is left of the tree this started."""
    for action in ("input_clear", "quit"):
        if group.process.poll() is None:
            with contextlib.suppress(devtools.NoResponseError, devtools.UsageError):
                devtools.send_command(root, action, timeout=5.0)
    try:
        group.process.wait(timeout=QUIT_SECONDS)
    except subprocess.TimeoutExpired:
        found.problems.append(f"the game did not quit within {QUIT_SECONDS:g} s and was killed")
        group.kill()
    group.close()


def _keep_log(root: Path, run_folder: Path) -> None:
    """Copy the game's DevTools log out of the user data folder before that is removed."""
    with contextlib.suppress(devtools.UsageError, OSError):
        log = devtools.get_mailbox_paths(devtools.get_user_data_path(root))["log"]
        if log.is_file():
            shutil.copyfile(log, run_folder / "devtools-log.jsonl")


def run(
    *,
    root: Path,
    scenarios: list[str],
    policy: dict,
    run_folder: Path,
    session: str,
    pwsh: str,
) -> Outcome:
    """Run `scenarios` in a rendered game (see the top of this file). `policy` is the
    profile's "runtime"; `run_folder` takes the game's log, user data and screenshots."""
    found = Outcome(log=run_folder / "game.log")
    user_data = run_folder / "runtime-user"
    user_data.mkdir(parents=True, exist_ok=True)
    found.command = launch_command(root, pwsh, policy["launch_arguments"])
    before = devtools.use_session(session)
    try:
        with user_data_at(user_data) as environment, found.log.open("wb") as log:
            environment[devtools.SESSION_ENV] = session
            try:
                group = slot_pool.ProcessGroup.launch(
                    found.command,
                    cwd=root,
                    env=environment,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            except OSError as error:
                found.status = runner.TOOL_ERROR
                found.detail = f"cannot start the game: {error.strerror or error}"
                return found
            try:
                _drive(root, group, scenarios, policy, run_folder, found)
            finally:
                _stop(root, group, found)
                _keep_log(root, run_folder)
    finally:
        devtools.use_session(before)
        shutil.rmtree(user_data, ignore_errors=True)
    if found.status == runner.NOT_RUN:
        found.status = runner.FAIL if found.problems else runner.PASS
        passed = sum(1 for row in found.scenarios if row["status"] == "passed")
        found.detail = (
            f"{passed} of {len(found.scenarios)} scenario(s) passed, "
            f"{len(found.screenshots)} screenshot(s) kept"
        )
    return found


def _drive(
    root: Path,
    group: slot_pool.ProcessGroup,
    scenarios: list[str],
    policy: dict,
    run_folder: Path,
    found: Outcome,
) -> None:
    answer = _wait(root, group, policy["start_seconds"])
    said = _tail(found.log)
    if answer is None or not answer.get("success"):
        if NO_DISPLAY in said:
            found.status = runner.UNSUPPORTED
            found.detail = "no display on this machine: nothing can be rendered here"
        else:
            found.status = runner.FAIL
            found.detail = "the game did not answer after its start"
            found.problems.append(f"the game did not answer; its output ends:\n{said}")
        return
    found.game = answer.get("data") or {}
    if found.game.get("headless"):
        found.status = runner.UNSUPPORTED
        found.detail = "the game runs headless: it renders no frames"
        return
    for scenario in scenarios:
        _run_scenario(root, scenario, policy["scenario_seconds"], run_folder / "screenshots", found)
    for row in found.scenarios:
        wanted = policy["screenshots_required"]
        if row["status"] == "passed" and len(row["screenshots"]) < wanted:
            replaced = row["screenshots_replaced"]
            found.problems.append(
                f"{row['scenario']}: took {len(row['screenshots'])} screenshot(s), the "
                f"profile asks for {wanted}: a scenario shows what it reached"
                + (
                    f"; {replaced} more was written over an earlier one of the same file name"
                    if replaced
                    else ""
                )
            )
    _read_engine_errors(root, group, found)


def _read_engine_errors(root: Path, group: slot_pool.ProcessGroup, found: Outcome) -> None:
    """Ask the game, last of all, how many errors the engine logged. A run that cannot
    learn the number has a problem and never a pass: the game ended by itself, it did
    not answer, or its answer holds no count."""
    last: dict = {}
    why = ""
    if group.process.poll() is None:
        try:
            last = devtools.send_command(root, "ping", timeout=5.0)
        except (devtools.NoResponseError, devtools.UsageError) as error:
            why = str(error)
    data = last.get("data")
    errors = data.get("errors") if last.get("success") and isinstance(data, dict) else None
    if isinstance(errors, bool) or not isinstance(errors, int | float):
        code = group.process.poll()
        if code is not None:
            why = f"the game ended by itself, with exit code {code}"
        elif last:
            why = f"the game's answer holds no count: {last.get('message', '')}"
        found.problems.append(f"the engine's error count could not be read: {why}")
    elif errors:
        found.problems.append(
            f"the engine logged {errors} error(s) while the game ran: "
            "devtools.py logs --category error"
        )
