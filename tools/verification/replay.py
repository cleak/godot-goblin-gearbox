"""Play a recorded trace again and say where the two runs part.

A trace (`devtools.py trace-start` ... `trace-stop`) holds the fixture commands that set
the game up, every input with the step that first saw it, and a snapshot at steps along
the way. `run` hands the running game one tick schedule made from it (fixture, inputs,
a checkpoint at each recorded step) and compares what comes back:

    match                every checkpoint has the recorded digest, and the game's events
                         came in the recorded order
    diverged             a checkpoint differs. The first one is named, with the paths in
                         the state that differ: where the runs part, not that they did
    events_diverged      the snapshots agree and the game's events do not
    events_lost          the snapshots agree, and the game let go of events of the
                         replay's steps before they were read (it keeps the newest
                         only): they could not be compared, so it is no match
    blocked, timed_out,
    failed               the schedule did not reach its last step, and why; or it did,
                         everything agreed, and the game then refused an input the
                         recording sent after its last step
    unsupported          this trace cannot be played here, and it is not tried: another
                         schema version, another engine or project by name (below), a
                         clock the game does not have, a recording cut short, or one
                         whose state changed after its last step. An old trace is never
                         read as a new one

The events compared are those of the steps: from the first checkpoint to the last one,
in the recording and in the replay alike. What the game emits once the schedule ended
cannot stand in for an event that was missing during it, and an event the game lost
that was emitted after the last step is none that was needed. An event compares by its
kind and by the digest of its whole data; "data" itself shows a long list cut. How many
events the steps of a recording had is read from the event cursors of its first and its
last checkpoint. A trace that holds them all is whole, also when it says
`events_complete` false for what came after the last step: an event the replay emitted
in that span beyond the recorded ones is a difference too ("extra"). Of a trace that
kept only part, each kept event is compared with the replay's event at the same place
in the steps (a trace that lost its first 76 begins at the replay's 77th), and no more.

An input the recording sent after its last step has a tick past the trace's `ticks`. No
recorded step saw it, so it is no part of the schedule, which would wait for a step the
recording did not have: it is sent once the schedule passed, as the recording sent it.
One the game refuses (its action is gone) is said: the replay is then no match.

What "the same" promises. For rules state (integers, ids, counts, what the game puts in
its snapshot) the digests are equal or the replay diverged. A body the physics engine
moves depends on the engine build and its settings: only the pinned build is compared,
and a game that wants tolerance for positions leaves them out of its snapshot and
asserts them with a range in a sequence. Seeds belong in the snapshot: a game that
restores a run in the middle keeps its generator's state there, not the first seed.

What is checked before a trace is played is two names: the version string the engine
reports ("4.7.2-stable (official)") and the project's configured name. Neither the
engine binary nor the project's files are compared: a custom build that reports the
same string, or a changed project of the same name, is played, and what differs shows
as a divergence or not at all. A changed DevTools addon is a note (`addon_sha256`).

A replay that does not match leaves a failure bundle: a folder with the trace, the
schedule that was sent, the outcome (every checkpoint the replay read), the first
divergence, the end of the DevTools log, and a screenshot when the game renders
(otherwise the reason there is none). Only a state divergence holds both snapshots of
the step where the runs part, and names the last step that agreed. An event divergence
holds the two event rows instead, and a schedule that ended before a checkpoint has no
replay snapshot of that step.
"""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import devtools

from verification import runner, schema

TRACE_VERSION = 1
MATCH = "match"
DIVERGED = "diverged"
EVENTS_DIVERGED = "events_diverged"
EVENTS_LOST = "events_lost"
FAILED = "failed"
UNSUPPORTED = "unsupported"
DIFFERENCES_MAX = 20
LOG_ROWS = 200
BUNDLES = "bundles"


@dataclass
class Result:
    status: str
    message: str
    first_divergence: dict | None = None
    notes: list[str] = field(default_factory=list)
    schedule: dict = field(default_factory=dict)
    outcome: dict = field(default_factory=dict)
    bundle: str = ""

    def document(self) -> dict:
        return {
            "schema_version": runner.SCHEMA_VERSION,
            "status": self.status,
            "message": self.message,
            "first_divergence": self.first_divergence,
            "notes": self.notes,
            "bundle": self.bundle,
        }


def load(path: Path) -> dict:
    """The trace at `path`. Raises runner.UsageError when it is not one."""
    trace = runner.read_json(path)
    if not isinstance(trace, dict):
        raise runner.UsageError(f"{path} does not hold a trace (a JSON object)")
    if trace.get("schema_version") == TRACE_VERSION:
        found = schema.problems(trace, "trace")
        if found:
            raise runner.UsageError(f"{path} is not a trace: " + "; ".join(found[:5]))
    return trace


def refusal(trace: dict, game: dict, capabilities: dict) -> str:
    """Why this trace cannot be played in this game; "" when it can. `game` is the data
    of the game's ping, `capabilities` of its capabilities."""
    version = trace.get("schema_version")
    if version != TRACE_VERSION:
        return (
            f"the trace is schema version {version}, this tool plays version "
            f"{TRACE_VERSION}: record it again, or migrate it"
        )
    if trace["engine"] != game.get("godot"):
        return (
            f"the trace was recorded on Godot {trace['engine']} and the game runs "
            f"{game.get('godot')}: a replay across engine builds proves nothing"
        )
    if trace["project"] != game.get("project"):
        return f"the trace is of the project '{trace['project']}', not '{game.get('project')}'"
    if not capabilities.get("clocks", {}).get(trace["clock"], False):
        return f"the trace runs on the clock {trace['clock']}, which this game does not have"
    if trace["truncated"]:
        return "the recording filled up and was cut short: there is no whole run to play"
    if trace.get("changed_after_last_step"):
        return (
            "the state changed after the last recorded step and no step followed (the "
            "clock stood still, or the recording was stopped first): no checkpoint holds "
            "how the run ended"
        )
    return ""


def schedule_of(trace: dict) -> dict:
    """The tick schedule that plays `trace`: its fixture, the inputs of its steps, and a
    checkpoint at every step the recording took one. An input sent after the last step
    is not in it (`inputs_after_end`)."""
    events = [
        {key: row[key] for key in ("tick", "action", "pressed", "strength")}
        for row in trace["inputs"]
        if row["tick"] <= trace["ticks"]
    ]
    return {
        "clock": trace["clock"],
        "fixture": trace["fixture"],
        "events": events,
        "checkpoints": sorted({row["tick"] for row in trace["checkpoints"]} | {trace["ticks"]}),
        "capture": trace["capture"],
        "on_block": "fail",
    }


def inputs_after_end(trace: dict) -> list[dict]:
    """The inputs the recording sent after its last step, in the order sent. No recorded
    step saw them: scheduled, each would make the replay wait for a step the recording
    did not have, and a recording that ended with the clock standing still could not be
    played at all."""
    return [row for row in trace["inputs"] if row["tick"] > trace["ticks"]]


def differences(recorded: Any, replayed: Any, path: str = "") -> list[str]:
    """The places two JSON values differ, as "<path>: <recorded> != <replayed>", the
    shallowest first within each branch; at most DIFFERENCES_MAX."""
    found: list[str] = []
    _differences(recorded, replayed, path, found)
    return found[:DIFFERENCES_MAX]


def _differences(recorded: Any, replayed: Any, path: str, found: list[str]) -> None:
    if len(found) >= DIFFERENCES_MAX or recorded == replayed:
        return
    if isinstance(recorded, dict) and isinstance(replayed, dict):
        for key in sorted(set(recorded) | set(replayed)):
            # A node path is a key too ("." is the scene root): quoted, it stays readable.
            name = str(key) if str(key).replace("_", "a").isalnum() else f"[{json.dumps(key)}]"
            where = f"{path}.{name}".replace(".[", "[") if path else name
            if key not in recorded:
                found.append(f"{where}: absent != {json.dumps(replayed[key])[:80]}")
            elif key not in replayed:
                found.append(f"{where}: {json.dumps(recorded[key])[:80]} != absent")
            else:
                _differences(recorded[key], replayed[key], where, found)
        return
    if isinstance(recorded, list) and isinstance(replayed, list) and len(recorded) == len(replayed):
        for index, (old, new) in enumerate(zip(recorded, replayed, strict=True)):
            _differences(old, new, f"{path}[{index}]", found)
        return
    found.append(f"{path or 'value'}: {json.dumps(recorded)[:80]} != {json.dumps(replayed)[:80]}")


def _state(snapshot: dict) -> dict:
    return {"state": snapshot.get("state"), "nodes": snapshot.get("nodes")}


def compare(trace: dict, outcome: dict) -> dict | None:
    """The first step at which the replay's checkpoint is not the recorded one, or None
    when every recorded checkpoint was read and agrees. `outcome` is the data of the
    schedule's final status."""
    replayed = {row["tick"]: row["snapshot"] for row in outcome.get("checkpoints", [])}
    agreed = None
    for row in sorted(trace["checkpoints"], key=lambda row: row["tick"]):
        tick, recorded = row["tick"], row["snapshot"]
        again = replayed.get(tick)
        if again is None:
            return {
                "tick": tick,
                "reason": "the replay never reached this step",
                "last_agreed": agreed,
            }
        if again.get("digest") != recorded.get("digest"):
            found = differences(_state(recorded), _state(again))
            # The digest is of the whole state; a snapshot shows a long list cut.
            where = "" if found else " where a snapshot does not show it (past a cut list)"
            return {
                "tick": tick,
                "reason": f"the state differs{where}",
                "last_agreed": agreed,
                "differences": found,
                "recorded": recorded,
                "replayed": again,
            }
        agreed = tick
    return None


def _same_event(old: dict, new: dict) -> bool:
    if old["kind"] != new["kind"]:
        return False
    if "digest" in old and "digest" in new:
        # Of the whole data: "data" shows a long list cut, and two that differ only past
        # the cut look the same there.
        return old["digest"] == new["digest"]
    # A trace recorded before events had a digest: what is shown is all there is.
    return old["data"] == new["data"]


def compare_events(recorded: list[dict], replayed: list[dict], whole: bool = False) -> dict | None:
    """The first game event that is not the recorded one (kind and data, in order), or
    None when the recorded events all came again. `whole`: `recorded` is every event of
    its span, so one the replay emitted beyond them is "extra", and no match either."""
    for index, old in enumerate(recorded):
        if index >= len(replayed):
            return {"index": index, "reason": "missing", "recorded": old, "replayed": None}
        new = replayed[index]
        if not _same_event(old, new):
            return {"index": index, "reason": "differs", "recorded": old, "replayed": new}
    if whole and len(replayed) > len(recorded):
        extra = replayed[len(recorded)]
        return {"index": len(recorded), "reason": "extra", "recorded": None, "replayed": extra}
    return None


def events_until(events: list[dict], cursor: int) -> list[dict]:
    """The events up to the one numbered `cursor`: those a run had emitted when the
    snapshot with that event cursor was read."""
    return [row for row in events if row["sequence"] <= cursor]


@dataclass
class StepEvents:
    """The game events a trace keeps of its steps, the first checkpoint to the last."""

    kept: list[dict]
    # How many events of the steps came before the first kept one: the game lets go of
    # its oldest events, so a trace may begin in the middle.
    before: int
    # `kept` is every event of the steps: one more in the replay is a difference.
    whole: bool


def _event_cursor(checkpoint: dict) -> int:
    return (checkpoint.get("snapshot") or {}).get("event_cursor", 0)


def events_of_steps(trace: dict) -> StepEvents:
    """What `trace` keeps of the events of its steps. The event cursors of its first and
    its last checkpoint say which events the steps had: a trace that keeps each of them
    is whole whatever it emitted afterwards, and so is one that does not say
    `events_complete` false."""
    rows = sorted(trace["checkpoints"], key=lambda row: row["tick"])
    first, last = _event_cursor(rows[0]), _event_cursor(rows[-1])
    kept = [row for row in trace["events"] if first < row["sequence"] <= last]
    covered = [row["sequence"] for row in kept] == list(range(first + 1, last + 1))
    before = kept[0]["sequence"] - first - 1 if kept else 0
    return StepEvents(kept, before, covered or trace.get("events_complete") is not False)


def new_bundle_folder(bundles: Path, stem: str) -> Path:
    """Make the folder of one failed replay and return it: the UTC time, a random tail,
    the trace's name. It is never one that exists, so two replays of one trace that fail
    in the same second each keep their own."""
    stamp = runner.utc_now().replace(":", "").replace("-", "")[:15]
    while True:
        folder = bundles / f"{stamp}_{uuid.uuid4().hex[:8]}_{stem}"
        try:
            folder.mkdir(parents=True)
        except FileExistsError:
            continue
        return folder


def write_bundle(
    folder: Path, trace_path: Path, result: Result, log_rows: list[str], screenshot: str
) -> Path:
    """Write a failure bundle (see the top of this file) into `folder` and return it."""
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(trace_path, folder / "trace.json")
    runner.write_json(folder / "schedule.json", result.schedule)
    runner.write_json(folder / "outcome.json", result.outcome)
    (folder / "devtools-log.jsonl").write_text(
        "\n".join(log_rows) + "\n", encoding="utf-8", newline="\n"
    )
    document = result.document() | {"trace": str(trace_path), "screenshot": screenshot}
    runner.write_json(folder / "bundle.json", document)
    return folder


def run(project: Path, trace_path: Path, timeout: float, bundles: Path) -> Result:
    """Play the trace at `trace_path` in the running game of `project` (the session is
    devtools.py's). Raises devtools.NoResponseError when no game answers, and
    runner.UsageError for a file that is no trace."""
    trace = load(trace_path)
    game = devtools.send_command(project, "ping", timeout=5.0).get("data") or {}
    capabilities = devtools.send_command(project, "capabilities").get("data") or {}
    why = refusal(trace, game, capabilities)
    if why:
        return Result(UNSUPPORTED, why)
    result = Result(MATCH, "", schedule=schedule_of(trace))
    if trace.get("mid_step_inputs"):
        result.notes.append(
            f"{trace['mid_step_inputs']} input(s) of the recording arrived in the middle "
            "of a step: nodes that ran later in that step saw them a step early, which a "
            "replay cannot repeat"
        )
    recorded = events_of_steps(trace)
    if not recorded.whole:
        result.notes.append(
            f"the trace keeps {len(recorded.kept)} game event(s) of its steps and the "
            "recording had more: the others are not compared"
        )
    recorded_by = trace.get("addon_sha256", "")
    if recorded_by and recorded_by != devtools.addon_digest(project):
        result.notes.append("the DevTools addon changed since the trace was recorded")
    reply = devtools.run_schedule(project, result.schedule, timeout)
    result.outcome = reply.get("data") or {}
    status = result.outcome.get("status", "failed")
    result.first_divergence = compare(trace, result.outcome)
    if result.first_divergence is not None and status == "passed":
        tick = result.first_divergence["tick"]
        said = "; ".join(result.first_divergence.get("differences", [])[:3])
        result.status = DIVERGED
        result.message = (
            f"the runs part at step {tick}: {said or result.first_divergence['reason']}"
        )
    elif status != "passed":
        result.status = status
        result.message = str(reply.get("message", "the schedule did not complete"))
    else:
        _compare_events(project, recorded, result)
    if result.status == MATCH:
        steps = result.outcome.get("completed_ticks", 0)
        count = len(trace["checkpoints"])
        result.message = f"{count} checkpoint(s) over {steps} step(s) agree"
    else:
        _leave_bundle(project, trace_path, result, bundles)
    if status == "passed":
        # After the bundle, whose screenshot is of the last step. The game is left as the
        # recording left it: a key the recording released at its end is not held here.
        refused = _send_inputs_after_end(project, trace)
        if refused and result.status == MATCH:
            result.status, result.message = FAILED, refused
            _leave_bundle(project, trace_path, result, bundles)
        elif refused:
            # What the runs parted over stays the verdict: this is said beside it.
            result.notes.append(refused)
            document = runner.read_json(Path(result.bundle) / "bundle.json")
            runner.write_json(
                Path(result.bundle) / "bundle.json", document | {"notes": result.notes}
            )
    return result


def _send_inputs_after_end(project: Path, trace: dict) -> str:
    """Send the inputs the recording sent after its last step, each of them: "" when the
    game took them all, else which it refused and why (an action it no longer has)."""
    refused: list[str] = []
    for row in inputs_after_end(trace):
        command = "input_press" if row["pressed"] else "input_release"
        asked = {"action": row["action"], "strength": row["strength"]}
        reply = devtools.send_command(project, command, asked)
        if not reply.get("success", False):
            what = "press" if row["pressed"] else "release"
            why = reply.get("message", "no reason given")
            refused.append(f"the {what} of '{row['action']}': {why}")
    if not refused:
        return ""
    return (
        "the game refused an input the recording sent after its last step ("
        + "; ".join(refused)
        + ")"
    )


def _compare_events(project: Path, recorded: StepEvents, result: Result) -> None:
    taken = result.outcome.get("checkpoints") or [{}]
    begin = _event_cursor(taken[0])
    # The same span on both sides, the first checkpoint to the last: the game goes on
    # after the schedule, and what it emits then is no event of the replay.
    end = (taken[-1].get("snapshot") or {}).get("event_cursor", begin)
    # A trace that kept only part of the events of its steps is compared as far as it
    # goes. A whole one holds every event of its steps: one more in the replay differs.
    if not recorded.kept and not recorded.whole:
        return
    # As many as the trace holds: the game reads back no more in one reply than a trace
    # keeps. One more of a whole recording: the event that would be extra.
    wanted = len(recorded.kept) + (1 if recorded.whole else 0)
    replayed: list[dict] = []
    # Each kept event meets the replay's event at the same place in the steps: a trace
    # that lost its first events begins as many events into the replay's.
    after = begin + recorded.before
    # Nothing is asked once the span is read, or when it is empty: an event the game let
    # go of that came after the last step is no event that was needed.
    while len(replayed) < wanted and after < end:
        asked = {"after": after, "limit": wanted - len(replayed)}
        data = devtools.send_command(project, "events", asked).get("data") or {}
        if data.get("gap"):
            # The event right after `after` is gone, and it is one of the steps (`after`
            # is before `end`): what came back begins somewhere past it, and compared
            # with the recording's events it would differ, or agree, by chance.
            result.status = EVENTS_LOST
            result.message = (
                f"the game let go of {data.get('dropped', 'some')} event(s) of the replay "
                "before they were read (it keeps the newest only): the snapshots agree, the "
                "events could not be compared"
            )
            return
        rows = data.get("events", [])
        page = events_until(rows, end)
        replayed += page
        # The game gives no more in one reply than it says ("more"): ask on until the
        # span is read. Every round adds an event, so the loop ends.
        if not page or len(page) < len(rows) or not data.get("more"):
            break
        after = page[-1]["sequence"]
    odd = compare_events(recorded.kept, replayed, recorded.whole)
    if odd is not None:
        # Counted from the first event of the steps, in a trace that begins later too.
        odd["index"] += recorded.before
        result.status = EVENTS_DIVERGED
        result.first_divergence = odd
        what = (odd["recorded"] or odd["replayed"])["kind"]
        result.message = f"game event {odd['index']} ({what}) is {odd['reason']} in the replay"


def _leave_bundle(project: Path, trace_path: Path, result: Result, bundles: Path) -> None:
    folder = new_bundle_folder(bundles, trace_path.stem)
    # The time and the random tail: the capture of one bundle is never another's.
    shot_name = f"replay_{folder.name[:24]}.png"
    rows: list[str] = []
    screenshot = ""
    try:
        log = devtools.get_mailbox_paths(devtools.get_user_data_path(project))["log"]
        if log.is_file():
            rows = [line for line, _row in devtools.read_log(log, LOG_ROWS)]
        shot = devtools.send_command(project, "screenshot", {"filename": shot_name})
        if shot.get("success"):
            copied = folder / "screenshot.png"
            shutil.copyfile(shot["data"]["path"], copied)
            screenshot = str(copied)
        else:
            screenshot = f"none: {shot.get('message', 'the capture failed')}"
    except (devtools.NoResponseError, devtools.UsageError, OSError) as error:
        screenshot = screenshot or f"none: {error}"
    result.bundle = str(folder)
    write_bundle(folder, trace_path, result, rows, screenshot)
