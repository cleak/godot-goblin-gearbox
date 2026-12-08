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
## "kind", "data", "clocks"}. Sequence numbers start at 1 and never repeat; the last one is
## the cursor. Only the newest EVENTS_MAX are kept: a reader that asks for events after a
## cursor older than the oldest kept is told how many it lost ("gap", "dropped").
##
## Recording (trace_start, trace_stop) keeps every input DevTools sends while it runs, each
## with the step that first sees it ("tick"), and a snapshot every `every` steps. The trace
## it returns is what tools/verify.py replay runs again: {"schema_version", "clock",
## "fixture", "capture", "every", "engine", "project", "begin", "end", "ticks", "inputs",
## "checkpoints", "events", "truncated", "mid_step_inputs"}. An input sent in the middle of
## a step (a command handler that awaited a physics frame) is marked "mid_step": nodes that
## ran later in that step saw it held one step early, which a replay cannot repeat.
##
## The commands of this file build their replies as JSON, and DevTools sends them as they
## are (`execute` in dev_tools.gd): a state or an event's data, converted once, is not cut a
## second time, and a trace holds every input it recorded. So a reply here holds only
## dictionaries, lists, text, numbers, booleans and null.
##
## Preload it; it declares no class_name.

signal step_ended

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


## Emits `stepped` from its _physics_process, after every other node of the physics step
## (the highest priority there is); it is never paused.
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


## `host` is a node inside the tree (the DevTools autoload).
func _init(host: Node, execute: Callable) -> void:
	_host = host
	_execute = execute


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


## Stops counting and frees the node that marks the end of a step.
func detach() -> void:
	if _tail != null and is_instance_valid(_tail):
		_tail.queue_free()
	_tail = null
	_recording = {}


## True between two steps: outside a physics step, or at the end of one. False in the
## middle of a step, where an input would be seen held by the nodes that have yet to run.
func between_steps() -> bool:
	return not Engine.is_in_physics_frame() or Engine.get_physics_frames() == _ended_frame


## Runs `raw` as a fixture at the edge of a step and returns between two steps: tick 0 is
## then the fixture's state and nothing half a step added to it, and tick 1 is the next
## whole step. Asked in the middle of a step, it first lets that step end. Returns "" or
## the fixture's problem; `ran` gets each command that ran.
func begin_at_step_edge(raw: Variant, ran: Array[Dictionary]) -> String:
	if not between_steps():
		await step_ended
	var problem: String = await _run_fixture(raw, ran)
	if problem.is_empty() and not between_steps():
		await step_ended
	return problem


func set_game_clock(provider: Callable) -> void:
	_game_clock = provider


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
	_events.append(
		{"sequence": sequence, "kind": kind, "data": DevState.to_json(data), "clocks": clocks()}
	)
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
	if _recording.is_empty():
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
		row["tick"] = _recorded_ticks() + 2
		row["mid_step"] = true
		var count: int = _recording["mid_step_inputs"]
		_recording["mid_step_inputs"] = count + 1
	inputs.append(row)


func _on_tail_stepped() -> void:
	_ended_frame = Engine.get_physics_frames()
	if not _host.get_tree().paused:
		_active_ticks += 1
	if not _recording.is_empty():
		_checkpoint_recording()
	step_ended.emit()


func _recorded_ticks() -> int:
	var clock: String = _recording["clock"]
	var base: int = _recording["base"]
	return clock_value(clock) - base


func _checkpoint_recording() -> void:
	var every: int = _recording["every"]
	var ticks: int = _recorded_ticks()
	var last: int = _recording["last_checkpoint"]
	if every <= 0 or ticks == last or ticks % every != 0:
		return
	_recording["last_checkpoint"] = ticks
	var checkpoints: Array = _recording["checkpoints"]
	if checkpoints.size() >= CHECKPOINTS_MAX:
		_recording["truncated"] = true
		return
	var capture: Dictionary = _recording["capture"]
	checkpoints.append({"tick": ticks, "snapshot": snapshot(capture)})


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
	if is_recording():
		return RECORDING_RUNS
	var clock_problem: String = step_clock_error(clock)
	if not clock_problem.is_empty():
		return clock_problem
	var every: Variant = args.get("every", 0)
	if not DevState.is_number(every) or every < 0:
		return "'every' must be a number, zero or more"
	if not attach():
		return OUTSIDE_TREE
	return capture_error(args.get("capture", {}))


func _cmd_trace_start(args: Dictionary) -> Dictionary:
	var clock: String = str(args.get("clock", CLOCK_ACTIVE))
	var problem: String = _recording_refusal(args, clock)
	var fixture: Array[Dictionary] = []
	if problem.is_empty():
		problem = await begin_at_step_edge(args.get("fixture", []), fixture)
	if problem.is_empty() and is_recording():
		problem = RECORDING_RUNS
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
		"truncated": false,
		"mid_step_inputs": 0,
	}
	return DevCommand.reply(true, "Recording on %s" % clock, {"clock": clock, "begin": clocks()})


func _cmd_trace_stop(_args: Dictionary) -> Dictionary:
	if not is_recording():
		return DevCommand.reply(false, "No recording is running")
	var ticks: int = _recorded_ticks()
	var capture: Dictionary = _recording["capture"]
	var checkpoints: Array = _recording["checkpoints"]
	var last: int = _recording["last_checkpoint"]
	if ticks != last and checkpoints.size() < CHECKPOINTS_MAX:
		checkpoints.append({"tick": ticks, "snapshot": snapshot(capture)})
	elif ticks != last:
		# No room for the state the recording ended with: a replay would have nothing to
		# compare its last steps with, and one checkpoint more than a schedule takes.
		_recording["truncated"] = true
	var first_event: int = _recording["first_event"]
	var read: Dictionary = events_after(first_event, EVENTS_PER_READ_MAX)
	var more: bool = read["more"]
	var gap: bool = read["gap"]
	var trace: Dictionary = {
		"schema_version": SCHEMA_VERSION,
		"clock": _recording["clock"],
		"fixture": _recording["fixture"],
		"capture": capture,
		"every": _recording["every"],
		"engine": engine_name(),
		"project": project_name(),
		"begin": _recording["begin"],
		"end": clocks(),
		"ticks": ticks,
		"inputs": _recording["inputs"],
		"checkpoints": checkpoints,
		"events": read["events"],
		# False when the recording had more events than a trace keeps, or the buffer had
		# let its oldest go: a replay then compares the kept ones and says so.
		"events_complete": not more and not gap,
		"truncated": _recording["truncated"],
		"mid_step_inputs": _recording["mid_step_inputs"],
	}
	_recording = {}
	var inputs: Array = trace["inputs"]
	var message: String = "Recorded %d input(s) over %d step(s)" % [inputs.size(), ticks]
	return DevCommand.reply(true, message, trace)


## Runs the commands of a fixture ({"action", "args"?} each) in order, appending each to
## `ran` as it was run. Returns "" or why the fixture did not complete.
func _run_fixture(raw: Variant, ran: Array[Dictionary]) -> String:
	if not raw is Array:
		return "'fixture' must be a list of {action, args}"
	var steps: Array = raw
	for step: Variant in steps:
		if not step is Dictionary:
			return "'fixture': each step is {action, args}"
		var entry: Dictionary = step
		var command_args: Variant = entry.get("args", {})
		if not entry.get("action") is String or not command_args is Dictionary:
			return "'fixture': each step is {action, args}"
		var action: String = entry["action"]
		if action.begins_with("input_") or action.begins_with("trace_"):
			return "'fixture' sets the game up: it cannot run %s" % action
		var args_map: Dictionary = command_args
		var answer: Dictionary = await _execute.call(action, args_map)
		if not answer["success"]:
			return "Fixture command '%s' failed: %s" % [action, answer["message"]]
		ran.append({"action": action, "args": args_map})
	return ""
