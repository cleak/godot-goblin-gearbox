extends RefCounted
## Clocks, snapshots, game events and input recording for DevTools: what a client needs to
## say when something happened and to see the same run again.
##
## Four clocks, never mixed up:
##   physics_tick   Engine.get_physics_frames(): every physics step of the engine, also
##                  while the scene tree is paused
##   active_tick    physics steps since DevTools began to count in which the tree was not
##                  paused: it stands still while get_tree().paused is true
##   process_frame  Engine.get_process_frames(): rendered or idle frames; not a step count
##   game_tick      the game's own step count, when the game registered one with
##                  DevTools.register_clock; absent otherwise. This file keeps no gameplay
##                  clock of its own: it only reads the game's
##
## A step ends where `step_ended` fires: after the last node's _physics_process of a
## physics step, from a node that runs last (process_physics_priority) and is never paused.
## That edge is where a snapshot is read and where the input for the next step is sent:
## - The physics server integrates bodies after it, so a body's transform read there is the
##   one the step began with; what scripts changed in the step is all there.
## - An input the engine receives while a step runs is "pressed" at once and "just pressed"
##   only in the step after. Sent at the end of step k - 1 it is both for the first time in
##   step k, like a key that went down between two steps.
## - The engine has no priority above the tail's, and runs the nodes of one priority in tree
##   order: a node of the game with that same priority (2147483647) that comes after DevTools
##   in the tree runs after the tail, and what it changes is missing from the step's
##   checkpoint. A schedule or a recording does not begin while there is one. A node that is
##   given that priority later is not seen: the game must not use it.
##
## A snapshot is {"schema_version", "clocks", "paused", "event_cursor", "environment",
## "state", "nodes", "digest"}. "state" is what the game's snapshot provider returned
## (DevTools.register_snapshot; null without one): the game decides what its rules state is
## and gives its entities ids that stay. "nodes" holds the properties a caller asked for by
## name: {"nodes": [{"node": ".", "properties": ["score"]}]}. "digest" is the SHA-256 of
## "state" and "nodes" written as JSON with sorted keys and full precision, so two snapshots
## compare by one string. It is taken of the values themselves: a long list is shown cut
## (DevState.MAX_ITEMS) and digested to its last item.
##
## Game events are rows a game adds with DevTools.trace_event(kind, data): {"sequence",
## "kind", "data", "digest", "clocks"}. Sequence numbers start at 1 and never repeat; the
## last one is the cursor. "data" is shown with a long list cut, like a snapshot's state;
## "digest" is of all of it. Only the newest EVENTS_MAX are kept: a reader that asks for
## events after a cursor older than the oldest kept is told how many it lost ("gap",
## "dropped").
##
## Recording (trace_start, trace_stop) keeps every input DevTools sends while it runs, each
## with the step that first sees it ("tick"), and a snapshot every `every` steps. The trace
## it returns is what tools/verify.py replay runs again: {"schema_version", "clock",
## "fixture", "capture", "every", "engine", "project", "begin", "end", "ticks", "inputs",
## "checkpoints", "events", "events_complete", "truncated", "changed_after_last_step",
## "mid_step_inputs"}. An input sent in the middle of a step (a command handler that awaited
## a physics frame) is marked "mid_step": nodes that ran later in that step saw it held one
## step early, which a replay cannot repeat.
## - One recording at a time, and it holds its place while its fixture runs. One that
##   trace_stop is asked for meanwhile, or that DevTools stops under, does not begin.
## - A replay begins with nothing held, so a recording does not begin while DevTools holds
##   an action down.
## - An input sent after the last recorded step has a "tick" past "ticks": no step of the
##   trace saw it. A replay sends it once its last step is read, and waits for no step the
##   recording did not have.
## - While it runs, the state is also read at the end of every step, whatever `every` says,
##   and the newest reading kept: the last checkpoint of a trace is the state its last step
##   ended with, read then, not what trace_stop found later.
## - "changed_after_last_step" is true when the state at trace_stop is not the one the last
##   step ended with and no step ended in between (the clock stood still, or the recording
##   was stopped first): no checkpoint holds how the run ended, and a replay does not play
##   such a trace.
## - A recording fails, and trace_stop says why, when a checkpoint could not be read (a
##   captured node is gone) or the game's clock it counted on was removed.
##
## The commands of this file build their replies as JSON, and DevTools sends them as they
## are (`execute` in dev_tools.gd): a state or an event's data, converted once, is not cut a
## second time, and a trace holds every input it recorded. So a reply here holds only
## dictionaries, lists, text, numbers, booleans and null.
##
## Preload it; it declares no class_name.

signal step_ended
## The game's clock was taken away or replaced: what counted its steps on it cannot go on.
signal game_clock_lost

const DevCommand := preload("res://addons/agent_devtools/dev_command.gd")
const DevState := preload("res://addons/agent_devtools/dev_tools_state.gd")

const SCHEMA_VERSION: int = 1
const CLOCK_PHYSICS: String = "physics_tick"
const CLOCK_ACTIVE: String = "active_tick"
const CLOCK_PROCESS: String = "process_frame"
const CLOCK_GAME: String = "game_tick"
## The clocks that count simulation steps: a schedule or a recording runs on one of them.
const STEP_CLOCKS: PackedStringArray = [CLOCK_ACTIVE, CLOCK_PHYSICS, CLOCK_GAME]
const EVENTS_MAX: int = 1024
const EVENTS_PER_READ_MAX: int = 256
const RECORDED_INPUTS_MAX: int = 4096
const CHECKPOINTS_MAX: int = 256
const LAST: int = 2147483647
const OUTSIDE_TREE: String = "DevTools is outside the scene tree: no step to count"
const RECORDING_RUNS: String = "A recording is running: trace_stop ends it"
const RECORDING_STARTS: String = "A recording is starting: one at a time"
const STOPPED_STARTING: String = "The recording was stopped before it began"
const FIXTURE_STOPPED: String = "The fixture was stopped before its last command"
const CLOCK_LOST: String = "The game's clock was removed"


## Emits `stepped` from its _physics_process, after every other node of the physics step
## (the highest priority there is; see the top of this file for a node that shares it); it
## is never paused.
class StepTail:
	extends Node
	signal stepped

	func _init() -> void:
		process_physics_priority = LAST
		process_mode = Node.PROCESS_MODE_ALWAYS

	func _physics_process(_delta: float) -> void:
		stepped.emit()


var _host: Node = null
## Called with (action, args) for a fixture command; returns that command's reply. Await it.
var _execute: Callable = Callable()
var _tail: StepTail = null
var _active_ticks: int = 0
## Engine.get_physics_frames() at the last step end: tells the end of a step from its middle.
var _ended_frame: int = -1
## Returns the game's own step count (an int); invalid when the game registered none.
var _game_clock: Callable = Callable()
## Returns the game's rules state (a Dictionary); invalid when the game registered none.
var _snapshot_provider: Callable = Callable()
## The newest game events, oldest first.
var _events: Array[Dictionary] = []
var _next_sequence: int = 1
## The recording in progress; empty when none is.
var _recording: Dictionary = {}
## Returns the actions DevTools holds down (an Array[String]); invalid when nobody says.
var _held: Callable = Callable()
## The number of the trace_start that is running its fixture; 0 when none is. Each start
## has a number of its own, so one that DevTools stopped under is told from the next.
var _starting: int = 0
var _starts: int = 0


## `host` is a node inside the tree (the DevTools autoload).
func _init(host: Node, execute: Callable, held: Callable = Callable()) -> void:
	_host = host
	_execute = execute
	_held = held


## The recording commands, by action name.
func handlers() -> Dictionary:
	return {
		DevCommand.SNAPSHOT: _cmd_snapshot,
		DevCommand.EVENTS: _cmd_events,
		DevCommand.TRACE_START: _cmd_trace_start,
		DevCommand.TRACE_STOP: _cmd_trace_stop,
	}


## Starts counting steps. False while the host is outside the tree: no step reaches it.
func attach() -> bool:
	if _tail != null:
		return true
	if not _host.is_inside_tree():
		return false
	_tail = StepTail.new()
	_tail.name = "StepTail"
	_host.add_child(_tail)
	_tail.stepped.connect(_on_tail_stepped)
	return true


## Stops counting and frees the node that marks the end of a step. A recording ends with
## it, and so does one that was still running its fixture: it does not begin afterwards.
func detach() -> void:
	if _tail != null and is_instance_valid(_tail):
		_tail.queue_free()
	_tail = null
	_recording = {}
	_starting = 0


## True between two steps: outside a physics step, or at the end of one. False in the
## middle of a step, where an input would be seen held by the nodes that have yet to run.
func between_steps() -> bool:
	return not Engine.is_in_physics_frame() or Engine.get_physics_frames() == _ended_frame


## Runs `raw` as a fixture at the edge of a step and returns between two steps: tick 0 is
## then the fixture's state and nothing half a step added to it, and tick 1 is the next
## whole step. Asked in the middle of a step, it first lets that step end. Returns "" or
## the fixture's problem; `ran` gets each command that ran. A fixture with a malformed step
## or one a fixture may not run (_fixture_error) runs none of its steps, and nothing begins
## while a node of the game would run after the end of a step (the top of this file). A
## command that fails when it runs ends the fixture there: what the commands before it did
## stays. `stopped` (() -> bool) is asked before each command: true once the caller no longer
## holds the place it ran the fixture for, and the commands still to come do not run. Call
## it after attach().
func begin_at_step_edge(
	raw: Variant, ran: Array[Dictionary], stopped: Callable = Callable()
) -> String:
	var problem: String = _fixture_error(raw)
	if problem.is_empty():
		problem = _step_order_error()
	if not problem.is_empty():
		return problem
	if not between_steps():
		await step_ended
	var steps: Array = raw
	problem = await _run_fixture(steps, ran, stopped)
	if problem.is_empty() and not between_steps():
		await step_ended
	return problem


## Also called with an invalid Callable, to take the clock away. A recording that counted
## its steps on the clock that goes fails, and `game_clock_lost` tells a schedule.
func set_game_clock(provider: Callable) -> void:
	var lost: bool = not _game_clock.is_null() and _game_clock != provider
	_game_clock = provider
	if not lost:
		return
	if is_recording() and _recording["clock"] == CLOCK_GAME:
		_fail_recording("%s: the recording counted its steps on it" % CLOCK_LOST)
	game_clock_lost.emit()


func game_clock() -> Callable:
	return _game_clock


func set_snapshot_provider(provider: Callable) -> void:
	_snapshot_provider = provider


func snapshot_provider() -> Callable:
	return _snapshot_provider


## True when `clock` can be read in this game right now.
func supports(clock: String) -> bool:
	if clock == CLOCK_GAME:
		return _game_clock.is_valid()
	return clock == CLOCK_PHYSICS or clock == CLOCK_ACTIVE or clock == CLOCK_PROCESS


## Why a schedule or a recording cannot count its steps on `clock`; "" when it can.
func step_clock_error(clock: String) -> String:
	if not STEP_CLOCKS.has(clock):
		return "Unknown clock: %s. One of %s" % [clock, ", ".join(STEP_CLOCKS)]
	if not supports(clock):
		return "Unsupported clock: %s (the game registered none)" % clock
	return ""


## The value of `clock`; -1 for one this game does not have.
func clock_value(clock: String) -> int:
	match clock:
		CLOCK_PHYSICS:
			return Engine.get_physics_frames()
		CLOCK_ACTIVE:
			return _active_ticks
		CLOCK_PROCESS:
			return Engine.get_process_frames()
		CLOCK_GAME:
			if _game_clock.is_valid():
				var raw: Variant = _game_clock.call()
				if raw is int:
					var ticks: int = raw
					return ticks
	return -1


## Every clock by name; game_tick is null when the game registered none.
func clocks() -> Dictionary:
	var game: Variant = null
	if _game_clock.is_valid():
		game = clock_value(CLOCK_GAME)
	return {
		CLOCK_PHYSICS: clock_value(CLOCK_PHYSICS),
		CLOCK_ACTIVE: _active_ticks,
		CLOCK_PROCESS: clock_value(CLOCK_PROCESS),
		CLOCK_GAME: game,
	}


## Why `clock` stands still right now; "" when nothing known holds it.
func standstill(clock: String) -> String:
	if clock == CLOCK_ACTIVE and _host.get_tree().paused:
		return "the scene tree is paused"
	if clock == CLOCK_GAME:
		return "the game clock stopped at %d: paused, or waiting for a choice" % clock_value(clock)
	return ""


## Adds a game event and returns its sequence number.
func add_event(kind: String, data: Variant) -> int:
	var sequence: int = _next_sequence
	_next_sequence += 1
	# "data" is cut for a reader; the digest tells two payloads apart past the cut.
	var row: Dictionary = {
		"sequence": sequence,
		"kind": kind,
		"data": DevState.to_json(data),
		"digest": DevState.digest(data),
		"clocks": clocks(),
	}
	_events.append(row)
	if _events.size() > EVENTS_MAX:
		_events.pop_front()
	return sequence


## The sequence number of the newest event; 0 before the first.
func cursor() -> int:
	return _next_sequence - 1


## The events after sequence number `after`, at most `limit`. "dropped" counts the ones
## that are gone because the buffer is bounded; "more" says the reader should ask again.
func events_after(after: int, limit: int) -> Dictionary:
	var oldest: int = _next_sequence - _events.size()
	var dropped: int = maxi(0, oldest - (after + 1))
	var found: Array[Dictionary] = []
	for event: Dictionary in _events:
		var sequence: int = event["sequence"]
		if sequence > after and found.size() < limit:
			found.append(event)
	var last: int = after + dropped
	if not found.is_empty():
		last = found[-1]["sequence"]
	return {
		"events": found,
		"cursor": last,
		"newest": cursor(),
		"oldest": oldest if not _events.is_empty() else 0,
		"gap": dropped > 0,
		"dropped": dropped,
		"more": last < cursor(),
	}


## "" when `capture` is a usable {"nodes": [{"node", "properties"}]} (or empty); else why not.
static func capture_error(capture: Variant) -> String:
	if not capture is Dictionary:
		return "'capture' must be an object"
	var spec: Dictionary = capture
	if spec.is_empty():
		return ""
	if spec.size() != 1 or not spec.get("nodes") is Array:
		return "'capture' takes only 'nodes' (a list of {node, properties})"
	var rows: Array = spec["nodes"]
	for row: Variant in rows:
		if not row is Dictionary:
			return "'capture': each of 'nodes' is {node, properties}"
		var entry: Dictionary = row
		if not entry.get("node") is String or not entry.get("properties") is Array:
			return "'capture': each of 'nodes' is {node, properties}"
	return ""


## The engine build by name. A trace says which engine and which project recorded it, `ping`
## says which ones answer, and tools/verify.py replay plays a trace only where the two agree:
## every place that names either one asks here.
static func engine_name() -> String:
	return str(Engine.get_version_info()["string"])


## The project by name (see engine_name).
static func project_name() -> String:
	return str(ProjectSettings.get_setting("application/config/name", ""))


## True in a run that renders no frames.
static func is_headless() -> bool:
	return DisplayServer.get_name() == "headless"


## The game as it is now (see the top of this file). `capture` names node properties to
## include. A missing node or property is the snapshot's "error", and it then has no digest.
func snapshot(capture: Dictionary = {}) -> Dictionary:
	var scene: Node = _host.get_tree().current_scene
	var taken: Dictionary = {
		"schema_version": SCHEMA_VERSION,
		"clocks": clocks(),
		"paused": _host.get_tree().paused,
		"event_cursor": cursor(),
		"environment":
		{
			"godot": engine_name(),
			"project": project_name(),
			"scene": scene.scene_file_path if scene != null else "",
			"headless": is_headless(),
			"physics_ticks_per_second": Engine.physics_ticks_per_second,
			"time_scale": Engine.time_scale,
		},
		"state": null,
		"nodes": {},
	}
	# The snapshot shows each value as JSON with a long list cut. The digest is taken of
	# all of each: every value written whole on its own, so it reads exactly as deep as
	# the snapshot shows it.
	var whole_state: String = ""
	var whole_nodes: Dictionary = {}
	if _snapshot_provider.is_valid():
		var raw_state: Variant = _snapshot_provider.call()
		if not raw_state is Dictionary:
			taken["error"] = "The game's snapshot provider must return a Dictionary"
			return taken
		taken["state"] = DevState.to_json(raw_state)
		whole_state = DevState.canonical(raw_state)
	var rows: Array = capture.get("nodes", [])
	var nodes: Dictionary = {}
	for row: Dictionary in rows:
		var node_path: String = row["node"]
		var names: Array = row["properties"]
		var values: Dictionary = {}
		var whole_values: Dictionary = {}
		for name: Variant in names:
			var read: DevState.Decoded = DevState.read(_host.get_tree(), node_path, str(name))
			if not read.error.is_empty():
				taken["error"] = read.error
				return taken
			values[str(name)] = DevState.to_json(read.value)
			whole_values[str(name)] = DevState.canonical(read.value)
		nodes[node_path] = values
		whole_nodes[node_path] = whole_values
	taken["nodes"] = nodes
	# Two lists that differ only past the place a snapshot cuts them at are two states.
	taken["digest"] = DevState.digest({"state": whole_state, "nodes": whole_nodes})
	return taken


## True while a recording runs.
func is_recording() -> bool:
	return not _recording.is_empty()


## Keeps an input DevTools sent, when a recording runs: `tick` is the first step that sees
## it as just pressed or just released, counted from 1 at the recording's start.
func record_input(action: String, pressed: bool, strength: float) -> void:
	if _recording.is_empty() or _recording["failure"] != "":
		return
	var inputs: Array = _recording["inputs"]
	if inputs.size() >= RECORDED_INPUTS_MAX:
		_recording["truncated"] = true
		return
	var row: Dictionary = {
		"tick": _recorded_ticks() + 1, "action": action, "pressed": pressed, "strength": strength
	}
	if not between_steps():
		# The step in progress is not done yet: the engine shows this input a step later.
		# Counted from the steps that were done when it began, not from the clock as it
		# reads now: the engine's own count has the step in progress in it already, the
		# active count not yet, and a game's clock one or the other.
		var done: int = _recording["done"]
		row["tick"] = done + 2
		row["mid_step"] = true
		var count: int = _recording["mid_step_inputs"]
		_recording["mid_step_inputs"] = count + 1
	inputs.append(row)


func _on_tail_stepped() -> void:
	_ended_frame = Engine.get_physics_frames()
	if not _host.get_tree().paused:
		_active_ticks += 1
	if not _game_clock.is_null() and not _game_clock.is_valid():
		# Its node is gone and never said so.
		set_game_clock(Callable())
	if not _recording.is_empty():
		_checkpoint_recording()
	step_ended.emit()


func _recorded_ticks() -> int:
	var clock: String = _recording["clock"]
	var base: int = _recording["base"]
	return clock_value(clock) - base


## Ends what the recording keeps from here on: trace_stop then says `why`, the first reason
## there was, and returns no trace.
func _fail_recording(why: String) -> void:
	if _recording["failure"] == "":
		_recording["failure"] = why


func _checkpoint_recording() -> void:
	if _recording["failure"] != "":
		return
	var every: int = _recording["every"]
	var ticks: int = _recorded_ticks()
	var done: int = _recording["done"]
	_recording["done"] = ticks
	if ticks == done:
		# The clock stood still: no step of the recording ended here.
		return
	# Read at the end of every step, whatever `every` says, and the last one kept: the
	# recording may stop after any step, and what trace_stop reads then may be later than
	# the step's end (_trace_of).
	var capture: Dictionary = _recording["capture"]
	var taken: Dictionary = snapshot(capture)
	_recording["step_end"] = {"tick": ticks, "snapshot": taken}
	var last: int = _recording["last_checkpoint"]
	if every <= 0 or ticks == last or ticks % every != 0:
		return
	_recording["last_checkpoint"] = ticks
	var checkpoints: Array = _recording["checkpoints"]
	if checkpoints.size() >= CHECKPOINTS_MAX:
		_recording["truncated"] = true
		return
	if taken.has("error"):
		# Without a digest it is no checkpoint, and a trace that holds it cannot be played.
		_fail_recording("The checkpoint of tick %d could not be read: %s" % [ticks, taken["error"]])
		return
	checkpoints.append({"tick": ticks, "snapshot": taken})


## Why no step would end where the tail says; "" when every one does (the top of this file).
func _step_order_error() -> String:
	if _tail == null:
		return OUTSIDE_TREE
	var late: Node = _node_after_tail(_host.get_tree().root)
	if late == null:
		return ""
	var named: String = "%s has process_physics_priority %d" % [late.get_path(), LAST]
	return "%s and comes after DevTools in the tree: it would run after the end of a step" % named


## The first node under `node`, itself included, that the engine runs after the tail.
func _node_after_tail(node: Node) -> Node:
	if node != _tail and node.process_physics_priority == LAST and node.is_greater_than(_tail):
		return node
	for index: int in range(node.get_child_count()):
		var found: Node = _node_after_tail(node.get_child(index))
		if found != null:
			return found
	return null


## Why a recording cannot begin with what DevTools holds down; "" when it holds nothing.
func _held_error() -> String:
	var held: Array = []
	if _held.is_valid():
		held = _held.call()
	if held.is_empty():
		return ""
	var names: String = ", ".join(PackedStringArray(held))
	return (
		"DevTools holds %s: release it first (input clear), a replay begins with nothing held"
		% names
	)


func _cmd_snapshot(args: Dictionary) -> Dictionary:
	var capture: Variant = args.get("capture", {})
	var problem: String = capture_error(capture)
	if not problem.is_empty():
		return DevCommand.reply(false, problem)
	attach()
	var spec: Dictionary = capture
	var taken: Dictionary = snapshot(spec)
	if taken.has("error"):
		return DevCommand.reply(false, str(taken["error"]), taken)
	return DevCommand.reply(true, "Snapshot taken", taken)


func _cmd_events(args: Dictionary) -> Dictionary:
	var after: Variant = args.get("after", 0)
	var limit: Variant = args.get("limit", EVENTS_PER_READ_MAX)
	if not DevState.is_number(after) or not DevState.is_number(limit):
		return DevCommand.reply(false, "'after' and 'limit' must be numbers")
	var after_number: float = after
	var limit_number: float = limit
	var from: int = int(after_number)
	var most: int = clampi(int(limit_number), 1, EVENTS_PER_READ_MAX)
	if from < 0 or from > cursor():
		var newest: String = "The newest event is %d" % cursor()
		return DevCommand.reply(
			false, "No such cursor: %d. %s" % [from, newest], {"newest": cursor()}
		)
	var found: Dictionary = events_after(from, most)
	var listed: Array = found["events"]
	var message: String = "%d event(s) after %d" % [listed.size(), from]
	if found["gap"]:
		message += "; %d older one(s) are gone" % found["dropped"]
	return DevCommand.reply(true, message, found)


## Why a recording on `clock` cannot start with these arguments; "" when it can.
func _recording_refusal(args: Dictionary, clock: String) -> String:
	if is_recording() or _starting != 0:
		return RECORDING_RUNS if is_recording() else RECORDING_STARTS
	var clock_problem: String = step_clock_error(clock)
	if not clock_problem.is_empty():
		return clock_problem
	var every: Variant = args.get("every", 0)
	if not DevState.is_number(every) or every < 0:
		return "'every' must be a number, zero or more"
	if not attach():
		return OUTSIDE_TREE
	var capture_problem: String = capture_error(args.get("capture", {}))
	return capture_problem if not capture_problem.is_empty() else _held_error()


func _cmd_trace_start(args: Dictionary) -> Dictionary:
	var clock: String = str(args.get("clock", CLOCK_ACTIVE))
	var problem: String = _recording_refusal(args, clock)
	var fixture: Array[Dictionary] = []
	if problem.is_empty():
		# The place is held from here on: the fixture may take frames, and a recording that
		# began meanwhile would have the rest of this one's fixture run under it.
		_starts += 1
		var mine: int = _starts
		_starting = mine
		# Let go of while a command ran: the rest of the fixture would run under whatever
		# recording began since.
		var let_go: Callable = func() -> bool: return _starting != mine
		problem = await begin_at_step_edge(args.get("fixture", []), fixture, let_go)
		if _starting == mine:
			_starting = 0
		else:
			# Let go of meanwhile: trace_stop was asked, or DevTools stopped (detach) and
			# may have started again since.
			problem = STOPPED_STARTING
	if problem.is_empty():
		# The fixture may have taken the game's clock away with the scene that had it.
		problem = step_clock_error(clock)
	if problem.is_empty():
		# A client may have pressed an action while the fixture ran.
		problem = _held_error()
	var spec: Dictionary = {}
	var first: Dictionary = {}
	if problem.is_empty():
		spec = args.get("capture", {})
		first = snapshot(spec)
		problem = str(first.get("error", ""))
	if not problem.is_empty():
		return DevCommand.reply(false, problem)
	var every: float = args.get("every", 0)
	_recording = {
		"clock": clock,
		"base": clock_value(clock),
		"fixture": fixture,
		"capture": spec,
		"every": int(every),
		"begin": clocks(),
		"first_event": cursor(),
		"inputs": [],
		"checkpoints": [{"tick": 0, "snapshot": first}],
		"last_checkpoint": 0,
		# The steps that were done at the end of the last one.
		"done": 0,
		# The state that step ended with: {"tick", "snapshot"}, read when it ended.
		"step_end": {"tick": 0, "snapshot": first},
		"truncated": false,
		"mid_step_inputs": 0,
		# Why the recording cannot be played; "" while it can (_fail_recording).
		"failure": "",
	}
	return DevCommand.reply(true, "Recording on %s" % clock, {"clock": clock, "begin": clocks()})


## The recording ends here whatever it says: one that failed returns its reason and no trace,
## and one that is still running its fixture does not begin.
func _cmd_trace_stop(_args: Dictionary) -> Dictionary:
	if _starting != 0:
		# A fixture that never ends must not hold the place of every later recording.
		_starting = 0
		return DevCommand.reply(false, STOPPED_STARTING)
	if not is_recording():
		return DevCommand.reply(false, "No recording is running")
	var recording: Dictionary = _recording
	var ticks: int = _recorded_ticks()
	var capture: Dictionary = recording["capture"]
	# Read whether or not a checkpoint of this step is there already: the state may have
	# changed since without a step.
	var ending: Dictionary = snapshot(capture)
	var failure: String = recording["failure"]
	if failure.is_empty() and not supports(str(recording["clock"])):
		failure = "%s: the recording counted its steps on it" % CLOCK_LOST
	if failure.is_empty() and ending.has("error"):
		failure = "The state the recording ended with could not be read: %s" % ending["error"]
	_recording = {}
	if not failure.is_empty():
		return DevCommand.reply(false, failure)
	var trace: Dictionary = _trace_of(recording, ticks, ending)
	var inputs: Array = trace["inputs"]
	var message: String = "Recorded %d input(s) over %d step(s)" % [inputs.size(), ticks]
	var changed: bool = trace["changed_after_last_step"]
	if changed:
		message += "; the state changed after the last step and no step followed: not replayable"
	return DevCommand.reply(true, message, trace)


## The trace of `recording`, which ends after `ticks` steps in the state `ending`.
func _trace_of(recording: Dictionary, ticks: int, ending: Dictionary) -> Dictionary:
	var checkpoints: Array = recording["checkpoints"]
	var last: int = recording["last_checkpoint"]
	var truncated: bool = recording["truncated"]
	var changed: bool = false
	if ticks != last and checkpoints.size() < CHECKPOINTS_MAX:
		# No checkpoint of the last step yet (`every` did not ask for one). A replay reads
		# at the end of that step, so the checkpoint is what was read there, and a state
		# that is another one by now is said like a change while the clock stood still.
		var final: Dictionary = ending
		var seen: Dictionary = recording["step_end"]
		if seen["tick"] == ticks:
			var at_end: Dictionary = seen["snapshot"]
			changed = at_end.get("digest") != ending["digest"]
			if at_end.has("digest"):
				final = at_end
		elif not between_steps():
			# The clock counts a step that has not ended yet (trace_stop was asked from inside
			# it): what is read now is half a step, and no checkpoint a replay could meet.
			changed = true
		checkpoints.append({"tick": ticks, "snapshot": final})
	elif ticks != last:
		# No room for the state the recording ended with: a replay would have nothing to
		# compare its last steps with, and one checkpoint more than a schedule takes.
		truncated = true
	else:
		# No step ended since the last checkpoint: the clock stood still, or the recording
		# stops right after a step. A change since then has no step a checkpoint could
		# name, and a replay, which reads at the end of steps, would never see it.
		var kept: Dictionary = checkpoints[-1]
		var kept_state: Dictionary = kept["snapshot"]
		changed = kept["tick"] == ticks and kept_state["digest"] != ending["digest"]
	var first_event: int = recording["first_event"]
	var read: Dictionary = events_after(first_event, EVENTS_PER_READ_MAX)
	var more: bool = read["more"]
	var gap: bool = read["gap"]
	return {
		"schema_version": SCHEMA_VERSION,
		"clock": recording["clock"],
		"fixture": recording["fixture"],
		"capture": recording["capture"],
		"every": recording["every"],
		"engine": engine_name(),
		"project": project_name(),
		"begin": recording["begin"],
		"end": clocks(),
		"ticks": ticks,
		"inputs": recording["inputs"],
		"checkpoints": checkpoints,
		"events": read["events"],
		# False when the recording had more events than a trace keeps, or the buffer had
		# let its oldest go: a replay then compares the kept ones and says so.
		"events_complete": not more and not gap,
		"truncated": truncated,
		"changed_after_last_step": changed,
		"mid_step_inputs": recording["mid_step_inputs"],
	}


## "" when `raw` is a fixture ({"action", "args"?} each) whose every step may run; else why
## not. Asked before the first step runs: a fixture with a malformed step, or with an input
## or a recording command, changes nothing. It reads the fixture and runs none of it, so it
## does not know whether a command exists or will succeed (_run_fixture finds out).
static func _fixture_error(raw: Variant) -> String:
	if not raw is Array:
		return "'fixture' must be a list of {action, args}"
	var steps: Array = raw
	for step: Variant in steps:
		if not step is Dictionary:
			return "'fixture': each step is {action, args}"
		var entry: Dictionary = step
		if not entry.get("action") is String or not entry.get("args", {}) is Dictionary:
			return "'fixture': each step is {action, args}"
		var action: String = entry["action"]
		if action.begins_with("input_") or action.begins_with("trace_"):
			return "'fixture' sets the game up: it cannot run %s" % action
	return ""


## Runs the commands of a fixture _fixture_error let through, in order, appending each to
## `ran` as it was run. Returns "" or why the fixture did not complete: a command that is
## unknown or fails ends it, and the commands before it are not undone. `stopped` is
## begin_at_step_edge's: the schedule or recording that let go of its place while a command
## ran must not run the rest under the one that holds it now.
func _run_fixture(steps: Array, ran: Array[Dictionary], stopped: Callable) -> String:
	for entry: Dictionary in steps:
		if stopped.is_valid():
			var let_go: bool = stopped.call()
			if let_go:
				return FIXTURE_STOPPED
		var action: String = entry["action"]
		var args_map: Dictionary = entry.get("args", {})
		var answer: Dictionary = await _execute.call(action, args_map)
		if not answer["success"]:
			return "Fixture command '%s' failed: %s" % [action, answer["message"]]
		ran.append({"action": action, "args": args_map})
	return ""
