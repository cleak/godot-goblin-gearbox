"""tools/verification/replay.py: which game events of a replay are compared with which of
a trace, what a lost event costs, and an input after the last step that the game refuses.

No Godot starts here: the game is a stand-in that keeps its events as DevTools does (the
newest only, and it says how many a reader lost).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
from verification import replay  # noqa: E402

GAME = {"godot": "4.7.2-stable (official)", "project": "Lamps"}
TICKS = 5


def snapshot(digest: str, event_cursor: int) -> dict:
    return {
        "schema_version": 1,
        "clocks": {},
        "paused": False,
        "event_cursor": event_cursor,
        "environment": {},
        "state": {"lit": 0},
        "nodes": {},
        "digest": digest * 64,
    }


def event(sequence: int, kind: str) -> dict:
    return {"sequence": sequence, "kind": kind, "data": None}


def numbered(first: int, last: int, base: int) -> list[dict]:
    """The events numbered `first` to `last`, each named by its place after `base`: two
    runs that emit the same events give them the same names and other numbers."""
    return [event(sequence, f"event_{sequence - base}") for sequence in range(first, last + 1)]


def trace_of(events: list[dict], first: int, last: int, **more: object) -> dict:
    """A trace of TICKS steps whose first checkpoint was read at event cursor `first`
    and whose last one at `last`, and that keeps `events`."""
    trace: dict = {
        "schema_version": 1,
        "clock": "active_tick",
        "fixture": [],
        "capture": {},
        "every": 0,
        "engine": GAME["godot"],
        "project": GAME["project"],
        "begin": {},
        "end": {},
        "ticks": TICKS,
        "inputs": [],
        "checkpoints": [
            {"tick": 0, "snapshot": snapshot("a", first)},
            {"tick": TICKS, "snapshot": snapshot("b", last)},
        ],
        "events": events,
        "truncated": False,
    }
    trace.update(more)
    return trace


class Game:
    """The running game as replay.run meets it. Its schedule passes with the recorded
    state, read at the event cursors `begin` and `end`; `events` is what its buffer
    still holds, and a reader that asks for older ones is told how many are gone, as
    `events_after` in dev_tools_trace.gd tells it. It refuses the actions in `gone`."""

    def __init__(self, begin: int, end: int, events: list[dict], gone: tuple[str, ...] = ()):
        self.begin, self.end, self.events, self.gone = begin, end, events, gone
        self.sent: list[tuple[str, dict]] = []

    def send(self, _root: Path, action: str, args: dict | None = None, **_how: object) -> dict:
        asked = args or {}
        self.sent.append((action, asked))
        if action == "ping":
            return {"success": True, "message": "pong", "data": GAME}
        if action == "capabilities":
            return {"success": True, "message": "", "data": {"clocks": {"active_tick": True}}}
        if action == "events":
            return {"success": True, "message": "", "data": self.events_after(**asked)}
        if action in ("input_press", "input_release") and asked["action"] in self.gone:
            return {"success": False, "message": f"Unknown action: {asked['action']}"}
        return {"success": action != "screenshot", "message": action, "data": {}}

    def events_after(self, after: int, limit: int) -> dict:
        oldest = self.events[0]["sequence"] if self.events else after + 1
        dropped = max(0, oldest - (after + 1))
        found = [row for row in self.events if row["sequence"] > after][:limit]
        last = found[-1]["sequence"] if found else after + dropped
        newest = self.events[-1]["sequence"] if self.events else after
        return {"events": found, "gap": dropped > 0, "dropped": dropped, "more": last < newest}

    def schedule(self, _root: Path, _schedule: dict, _timeout: float) -> dict:
        checkpoints = [
            {"tick": 0, "snapshot": snapshot("a", self.begin)},
            {"tick": TICKS, "snapshot": snapshot("b", self.end)},
        ]
        ended = {"status": "passed", "completed_ticks": TICKS, "checkpoints": checkpoints}
        return {"success": True, "message": "completed", "data": ended}

    def asked_for_events(self) -> list[dict]:
        return [asked for action, asked in self.sent if action == "events"]


def play(folder: Path, monkeypatch, trace: dict, game: Game) -> replay.Result:
    """replay.run on `trace` against `game`."""
    monkeypatch.setattr(replay.devtools, "send_command", game.send)
    monkeypatch.setattr(replay.devtools, "run_schedule", game.schedule)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "walk.json").write_text(json.dumps(trace), encoding="utf-8")
    return replay.run(folder, folder / "walk.json", 5.0, folder / "bundles")


def test_a_trace_that_holds_every_event_of_its_steps_is_whole_whatever_came_after(
    tmp_path: Path, monkeypatch
) -> None:
    """The recording emitted one event in its steps and more than a trace keeps after
    them, so it says `events_complete` false. Read as "part of the steps is missing",
    the replay was asked for one event, and one more in its steps went unseen."""
    after_the_end = numbered(6, 9, 4)
    trace = trace_of([event(5, "lamp_lit"), *after_the_end], 4, 5, events_complete=False)
    both = [event(41, "lamp_lit"), event(42, "all_lit")]
    found = play(tmp_path / "extra", monkeypatch, trace, Game(40, 42, both))
    assert found.status == replay.EVENTS_DIVERGED
    assert found.first_divergence == {
        "index": 1,
        "reason": "extra",
        "recorded": None,
        "replayed": both[1],
    }
    assert not any("not compared" in note for note in found.notes)
    assert replay.events_of_steps(trace) == replay.StepEvents([event(5, "lamp_lit")], 0, True)
    same = play(tmp_path / "same", monkeypatch, trace, Game(40, 41, both))
    assert (same.status, same.notes) == (replay.MATCH, [])
    # A trace that lacks an event of its steps is still compared as far as it goes: the
    # cursors say the steps had two events, and it keeps the first.
    part = trace_of([event(5, "lamp_lit")], 4, 6, events_complete=False)
    assert replay.events_of_steps(part).whole is False
    kept = play(tmp_path / "part", monkeypatch, part, Game(40, 42, both))
    assert kept.status == replay.MATCH
    assert any("the others are not compared" in note for note in kept.notes)


def test_kept_events_meet_the_replays_events_at_the_same_place_in_the_steps(
    tmp_path: Path, monkeypatch
) -> None:
    """A hundred events in the steps and a thousand after: the game had let go of the
    first 76 when the recording stopped. The trace's first event is the 77th of its
    steps, and it was compared with the replay's first."""
    trace = trace_of(numbered(77, 332, 0), 0, 100, events_complete=False)
    game = Game(1000, 1100, numbered(1001, 1100, 1000))
    found = play(tmp_path / "same", monkeypatch, trace, game)
    assert found.status == replay.MATCH
    assert game.asked_for_events() == [{"after": 1076, "limit": 24}]
    steps = replay.events_of_steps(trace)
    assert (len(steps.kept), steps.before, steps.whole) == (24, 76, False)
    # An event that differs is counted from the first one of the steps.
    other = numbered(1001, 1100, 1000)
    other[79] = event(1080, "something_else")
    found = play(tmp_path / "other", monkeypatch, trace, Game(1000, 1100, other))
    assert found.status == replay.EVENTS_DIVERGED
    assert found.first_divergence is not None
    assert (found.first_divergence["index"], found.first_divergence["reason"]) == (79, "differs")
    assert found.message == "game event 79 (event_80) is differs in the replay"
    # The replay's events at that place are gone: nothing to compare, and no divergence.
    late = Game(1000, 1100, numbered(1090, 2113, 1000))
    found = play(tmp_path / "gone", monkeypatch, trace, late)
    assert found.status == replay.EVENTS_LOST
    # A replay that emitted fewer events than that place did not emit this one.
    short = play(tmp_path / "short", monkeypatch, trace, Game(1000, 1050, other[:50]))
    assert short.status == replay.EVENTS_DIVERGED
    assert short.first_divergence is not None
    assert (short.first_divergence["index"], short.first_divergence["reason"]) == (76, "missing")


def test_an_event_the_game_lost_after_the_last_step_was_none_that_was_needed(
    tmp_path: Path, monkeypatch
) -> None:
    """The replay emitted nothing in its steps and more than the game keeps after them:
    the read of "one event after cursor 40" came back with a gap, and the replay was
    reported as lost although no event of its steps was."""
    quiet = trace_of([], 4, 4)
    noisy = Game(40, 40, numbered(42, 1065, 40))
    found = play(tmp_path / "quiet", monkeypatch, quiet, noisy)
    assert (found.status, found.bundle) == (replay.MATCH, "")
    assert noisy.asked_for_events() == []
    # Read to the end of the steps, the replay asks for no more: what is gone past them
    # is not asked about.
    one = trace_of([event(5, "lamp_lit")], 4, 5)
    kept = Game(40, 41, [event(41, "lamp_lit"), *numbered(42, 1064, 40)])
    found = play(tmp_path / "one", monkeypatch, one, kept)
    assert found.status == replay.MATCH
    assert len(kept.asked_for_events()) == 1
    # An event of the steps that is gone is still a loss.
    found = play(tmp_path / "lost", monkeypatch, one, Game(40, 41, numbered(42, 1065, 40)))
    assert found.status == replay.EVENTS_LOST
    assert "the events could not be compared" in found.message
    assert Path(found.bundle).is_dir()


def test_an_input_after_the_last_step_that_the_game_refuses_is_no_match(
    tmp_path: Path, monkeypatch
) -> None:
    """Its tick is past the trace's steps, so no schedule checked its action: the game
    answered "unknown action", nobody read the answer, and the replay matched."""
    press = {"tick": TICKS + 1, "action": "old_action", "pressed": True, "strength": 1.0}
    release = {"tick": TICKS + 1, "action": "interact", "pressed": False, "strength": 0.0}
    trace = trace_of([], 4, 4, inputs=[press, release])
    taken = Game(40, 40, [])
    matched = play(tmp_path / "taken", monkeypatch, trace, taken)
    assert (matched.status, matched.bundle) == (replay.MATCH, "")
    # Outside the schedule, which would wait for a step the recording did not have.
    assert matched.schedule["events"] == []
    assert max(matched.schedule["checkpoints"]) == TICKS
    refusing = Game(40, 40, [], gone=("old_action",))
    found = play(tmp_path / "refused", monkeypatch, trace, refusing)
    assert found.status == "failed"
    assert replay.FAILED == "failed"
    assert "the press of 'old_action': Unknown action: old_action" in found.message
    bundle = json.loads((Path(found.bundle) / "bundle.json").read_text("utf-8"))
    assert (bundle["status"], bundle["message"]) == ("failed", found.message)
    # The inputs after it are sent all the same.
    inputs = [action for action, _asked in refusing.sent if action.startswith("input_")]
    assert inputs == ["input_press", "input_release"]
    # What the runs parted over before stays the verdict, and the refusal is said beside it.
    noted = trace_of([event(5, "lamp_lit")], 4, 5, inputs=[press])
    parted = play(tmp_path / "both", monkeypatch, noted, Game(40, 40, [], gone=("old_action",)))
    assert parted.status == replay.EVENTS_DIVERGED
    assert parted.first_divergence is not None and parted.first_divergence["reason"] == "missing"
    assert any("the press of 'old_action'" in note for note in parted.notes)
    bundle = json.loads((Path(parted.bundle) / "bundle.json").read_text("utf-8"))
    assert bundle["notes"] == parted.notes and bundle["status"] == replay.EVENTS_DIVERGED
