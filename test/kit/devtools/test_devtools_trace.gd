extends GdUnitTestSuite
## Clocks, capabilities, snapshots, game events, and a recorded run played again.

const DevToolsScript := preload("res://addons/agent_devtools/dev_tools.gd")
const Trace := preload("res://addons/agent_devtools/dev_tools_trace.gd")
const ACTION: String = "interact"
## Physics ticks a test waits for a schedule before it gives up (10 seconds).
const SCHEDULE_TICKS_MAX: int = 600


## State that depends on the exact step each press and release arrived in.
class Probe:
	extends Node
	var ticks: int = 0
	var held: int = 0
	## Mixes in `held` on every step: two runs agree only if every step agreed.
	var mix: int = 0
	var cell: Vector2i = Vector2i(2, 3)
	## Longer than a snapshot shows of a list, in the tests that fill it.
	var trail: Array[int] = []

	func _physics_process(_delta: float) -> void:
		ticks += 1
		if Input.is_action_pressed(ACTION):
			held += 1
		mix = (mix * 31 + held + 7) % 1000003

	func reset() -> void:
		ticks = 0
		held = 0
		mix = 0

	func state() -> Dictionary:
		return {"entities": {"probe": {"ticks": ticks, "held": held, "cell": cell}}, "mix": mix}


## Unique per process: several test runs may share one user:// folder.
var _session: String = "gdunit_trace_%d" % OS.get_process_id()
var _dev_tools: DevToolsScript = null
var _probe: Probe = null
var _probe_path: String = ""


func before_test() -> void:
	_dev_tools = auto_free(DevToolsScript.new())
	add_child(_dev_tools)
	_dev_tools.stop()
	_probe = auto_free(Probe.new())
	add_child(_probe)
	_probe_path = str(_probe.get_path())


func after_test() -> void:
	get_tree().paused = false
	_dev_tools.stop()
	Input.action_release(ACTION)
	# The mailbox folder of a test that started DevTools.
	var folder: String = OS.get_user_data_dir().path_join("devtools_" + _session)
	for part: String in ["commands", "results", ""]:
		if DirAccess.dir_exists_absolute(folder.path_join(part)):
			for file: String in DirAccess.get_files_at(folder.path_join(part)):
				DirAccess.remove_absolute(folder.path_join(part).path_join(file))
			DirAccess.remove_absolute(folder.path_join(part))


func test_capabilities_name_what_is_on_and_why_the_rest_is_off() -> void:
	var reply: Dictionary = await _dev_tools.execute("capabilities")
	assert_bool(reply["success"]).is_true()
	var data: Dictionary = reply["data"]
	assert_that(data["clocks"]).is_equal(
		{"physics_tick": true, "active_tick": true, "process_frame": true, "game_tick": false}
	)
	var features: Dictionary = data["features"]
	for feature: String in ["tick_scheduled_input", "scheduled_checkpoints", "snapshot", "events"]:
		assert_bool(features[feature]).is_true()
	assert_bool(features["exact_step"]).is_false()
	assert_bool(features["snapshot_provider"]).is_false()
	# Every capability that is off carries its reason.
	var off: Dictionary = data["unsupported"]
	assert_str(str(off["exact_step"])).contains("no end-of-step barrier")
	assert_str(str(off["game_tick"])).contains("register_clock")
	assert_bool(off.has("snapshot")).is_false()


func test_requiring_a_capability_that_is_off_or_unknown_fails_by_name() -> void:
	var fine: Dictionary = await _dev_tools.execute(
		"capabilities", {"require": ["active_tick", "tick_scheduled_input"]}
	)
	assert_bool(fine["success"]).is_true()
	var off: Dictionary = await _dev_tools.execute("capabilities", {"require": ["exact_step"]})
	assert_bool(off["success"]).is_false()
	assert_str(str(off["message"])).starts_with("Unsupported: exact_step (")
	var unknown: Dictionary = await _dev_tools.execute("capabilities", {"require": ["warp"]})
	assert_str(str(unknown["message"])).is_equal("Unknown capability: warp")
	var malformed: Dictionary = await _dev_tools.execute("capabilities", {"require": "all"})
	assert_str(str(malformed["message"])).is_equal("'require' must be a list of capability names")


## The suites run headless: this is the run a screenshot cannot be taken in.
func test_a_headless_run_says_a_screenshot_is_unsupported() -> void:
	if DisplayServer.get_name() != "headless":
		assert_bool(true).is_true()
		return
	var listed: Dictionary = await _dev_tools.execute("capabilities")
	assert_bool(listed["data"]["features"]["screenshot"]).is_false()
	var required: Dictionary = await _dev_tools.execute("capabilities", {"require": ["screenshot"]})
	assert_str(str(required["message"])).is_equal(
		"Unsupported: screenshot (this run renders no frames (headless))"
	)
	var capture: Dictionary = await _dev_tools.execute("screenshot", {"filename": "none.png"})
	assert_bool(capture["success"]).is_false()
	assert_str(str(capture["message"])).contains("this run renders no frames (headless)")


func test_the_active_clock_stands_still_while_the_tree_is_paused() -> void:
	await get_tree().physics_frame
	var earlier: Dictionary = await _clocks()
	await _steps(3)
	var running: Dictionary = await _clocks()
	assert_int(running["active_tick"] - earlier["active_tick"]).is_equal(3)
	assert_int(running["physics_tick"] - earlier["physics_tick"]).is_equal(3)
	get_tree().paused = true
	await _steps(3)
	# The engine steps on and DevTools still answers; only the game's time stands still.
	var paused: Dictionary = await _clocks()
	assert_int(paused["active_tick"]).is_equal(running["active_tick"])
	assert_int(paused["physics_tick"] - running["physics_tick"]).is_equal(3)
	var reply: Dictionary = await _dev_tools.execute("snapshot")
	assert_bool(reply["data"]["paused"]).is_true()
	get_tree().paused = false
	await _steps(2)
	var resumed: Dictionary = await _clocks()
	assert_int(resumed["active_tick"] - paused["active_tick"]).is_equal(2)


func test_a_snapshot_holds_the_asked_properties_and_one_digest_for_them() -> void:
	var capture: Dictionary = {"nodes": [{"node": _probe_path, "properties": ["cell", "mix"]}]}
	_probe.set_physics_process(false)
	var first: Dictionary = (await _dev_tools.execute("snapshot", {"capture": capture}))["data"]
	var again: Dictionary = (await _dev_tools.execute("snapshot", {"capture": capture}))["data"]
	assert_that(first["nodes"][_probe_path]["cell"]).is_equal({"x": 2, "y": 3})
	assert_int(first["schema_version"]).is_equal(1)
	assert_that(first["state"]).is_null()
	assert_str(str(first["digest"])).has_length(64)
	# The same state gives the same digest, whatever the clocks say meanwhile.
	assert_str(str(again["digest"])).is_equal(str(first["digest"]))
	_probe.cell = Vector2i(2, 4)
	var moved: Dictionary = (await _dev_tools.execute("snapshot", {"capture": capture}))["data"]
	assert_str(str(moved["digest"])).is_not_equal(str(first["digest"]))
	var missing: Dictionary = await _dev_tools.execute(
		"snapshot", {"capture": {"nodes": [{"node": _probe_path, "properties": ["no_such"]}]}}
	)
	assert_bool(missing["success"]).is_false()
	assert_str(str(missing["message"])).starts_with("Property not found: 'no_such'")


func test_a_snapshot_holds_the_state_the_game_registered() -> void:
	_dev_tools.start(_session)
	assert_bool(_dev_tools.register_snapshot(_probe.state)).is_true()
	# One provider at a time: a second one would make two games of one.
	assert_bool(_dev_tools.register_snapshot(_probe.reset)).is_false()
	_probe.set_physics_process(false)
	var taken: Dictionary = (await _dev_tools.execute("snapshot"))["data"]
	assert_that(taken["state"]["entities"]["probe"]["cell"]).is_equal({"x": 2, "y": 3})
	(
		assert_bool(
			(await _dev_tools.execute("capabilities"))["data"]["features"]["snapshot_provider"]
		)
		. is_true()
	)
	_dev_tools.unregister_snapshot(_probe.state)
	var bare: Dictionary = (await _dev_tools.execute("snapshot"))["data"]
	assert_that(bare["state"]).is_null()
	assert_str(str(bare["digest"])).is_not_equal(str(taken["digest"]))


func test_a_snapshot_provider_that_returns_no_dictionary_fails_the_snapshot() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_snapshot(func() -> int: return 3)
	var reply: Dictionary = await _dev_tools.execute("snapshot")
	assert_bool(reply["success"]).is_false()
	assert_str(str(reply["message"])).is_equal(
		"The game's snapshot provider must return a Dictionary"
	)


## A snapshot cuts a long list and says how much it left out: the digest must hold that count
## too, or two lists of different lengths would compare as one state.
func test_the_digest_of_a_cut_list_still_tells_its_length() -> void:
	_dev_tools.start(_session)
	var items: Array[int] = []
	items.resize(300)
	_dev_tools.register_snapshot(func() -> Dictionary: return {"items": items})
	var shorter: Dictionary = (await _dev_tools.execute("snapshot"))["data"]
	items.append(0)
	var longer: Dictionary = (await _dev_tools.execute("snapshot"))["data"]
	assert_str(str(shorter["state"]["items"][256])).is_equal("... (44 more)")
	assert_str(str(longer["state"]["items"][256])).is_equal("... (45 more)")
	assert_str(str(longer["digest"])).is_not_equal(str(shorter["digest"]))


## The digest is of the whole state, not of what a snapshot shows of it: two long lists that
## differ only past the place they are cut at are two states, and a replay must tell them apart.
func test_the_digest_tells_long_lists_apart_past_where_a_snapshot_cuts_them() -> void:
	_dev_tools.start(_session)
	var items: Array[int] = []
	items.resize(300)
	_probe.trail.resize(300)
	_dev_tools.register_snapshot(func() -> Dictionary: return {"items": items})
	var args: Dictionary = {"capture": {"nodes": [{"node": _probe_path, "properties": ["trail"]}]}}
	var first: Dictionary = (await _dev_tools.execute("snapshot", args))["data"]
	items[280] = 1
	var other_state: Dictionary = (await _dev_tools.execute("snapshot", args))["data"]
	items[280] = 0
	_probe.trail[280] = 1
	var other_node: Dictionary = (await _dev_tools.execute("snapshot", args))["data"]
	_probe.trail[280] = 0
	var again: Dictionary = (await _dev_tools.execute("snapshot", args))["data"]
	# All four show the same 256 items and "... (44 more)": only the digest can tell.
	assert_that(other_state["state"]).is_equal(first["state"])
	assert_that(other_node["nodes"]).is_equal(first["nodes"])
	assert_str(str(other_state["digest"])).is_not_equal(str(first["digest"]))
	assert_str(str(other_node["digest"])).is_not_equal(str(first["digest"]))
	assert_str(str(again["digest"])).is_equal(str(first["digest"]))


func test_events_are_read_after_a_cursor_in_order() -> void:
	_dev_tools.start(_session)
	assert_int(_dev_tools.trace_event("lamp_lit", {"cell": Vector2i(1, 1)})).is_equal(1)
	assert_int(_dev_tools.trace_event("moved")).is_equal(2)
	assert_int(_dev_tools.trace_event("lamp_lit", {"cell": Vector2i(5, 1)})).is_equal(3)
	var all: Dictionary = (await _dev_tools.execute("events"))["data"]
	assert_int(_size(all["events"])).is_equal(3)
	assert_that(all["events"][0]["data"]).is_equal({"cell": {"x": 1, "y": 1}})
	assert_int(all["cursor"]).is_equal(3)
	assert_bool(all["gap"]).is_false()
	assert_bool(all["more"]).is_false()
	var later: Dictionary = (await _dev_tools.execute("events", {"after": 2}))["data"]
	assert_int(_size(later["events"])).is_equal(1)
	assert_str(str(later["events"][0]["kind"])).is_equal("lamp_lit")
	var one: Dictionary = (await _dev_tools.execute("events", {"after": 0, "limit": 1}))["data"]
	assert_int(one["cursor"]).is_equal(1)
	assert_bool(one["more"]).is_true()
	var none: Dictionary = (await _dev_tools.execute("events", {"after": 3}))["data"]
	assert_that(none["events"]).is_equal([])
	assert_int(none["cursor"]).is_equal(3)


func test_a_reader_that_fell_behind_is_told_how_many_events_it_lost() -> void:
	_dev_tools.start(_session)
	for index: int in range(Trace.EVENTS_MAX + 5):
		_dev_tools.trace_event("tick", index)
	var read: Dictionary = (await _dev_tools.execute("events", {"after": 0, "limit": 2}))["data"]
	assert_bool(read["gap"]).is_true()
	assert_int(read["dropped"]).is_equal(5)
	assert_int(read["oldest"]).is_equal(6)
	assert_int(read["events"][0]["sequence"]).is_equal(6)
	assert_int(read["newest"]).is_equal(Trace.EVENTS_MAX + 5)
	var ahead: Dictionary = await _dev_tools.execute("events", {"after": Trace.EVENTS_MAX + 6})
	assert_bool(ahead["success"]).is_false()
	assert_str(str(ahead["message"])).starts_with("No such cursor:")


func test_a_recorded_run_played_again_reaches_the_same_state_at_every_checkpoint() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_snapshot(_probe.state)
	_dev_tools.register_handler(
		"gdunit_reset",
		func(_args: Dictionary) -> Dictionary:
			_probe.reset()
			return {"success": true, "message": "reset", "data": null}
	)
	var started: Dictionary = await _dev_tools.execute(
		"trace_start", {"fixture": [{"action": "gdunit_reset"}], "every": 2}
	)
	assert_bool(started["success"]).is_true()
	# A client's input arrives between two frames, never in the middle of a step.
	await _steps(3)
	await get_tree().process_frame
	await _dev_tools.execute("input_press", {"action": ACTION})
	await _steps(4)
	await get_tree().process_frame
	await _dev_tools.execute("input_release", {"action": ACTION})
	await _steps(3)
	await get_tree().process_frame
	var trace: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_int(_size(trace["inputs"])).is_equal(2)
	var pressed_tick: int = trace["inputs"][0]["tick"]
	var released_tick: int = trace["inputs"][1]["tick"]
	assert_int(pressed_tick).is_greater_equal(3)
	assert_int(released_tick).is_greater(pressed_tick)
	assert_int(trace["mid_step_inputs"]).is_zero()
	assert_bool(trace["truncated"]).is_false()
	assert_that(trace["fixture"]).is_equal([{"action": "gdunit_reset", "args": {}}])
	var recorded: Dictionary = _digests(trace["checkpoints"])
	var last_tick: int = trace["ticks"]
	assert_int(last_tick).is_greater(released_tick)
	assert_bool(recorded.has(0) and recorded.has(2) and recorded.has(last_tick)).is_true()
	# The state the probe mixed up depends on the step of every input: it is what is compared.
	assert_int(_probe.held).is_equal(released_tick - pressed_tick)

	# Leave the game somewhere else, then play the trace: fixture, inputs, checkpoints.
	_probe.mix = 99
	await _steps(5)
	var replay: Dictionary = await _run(
		{
			"fixture": trace["fixture"],
			"events": trace["inputs"],
			"checkpoints": recorded.keys(),
		}
	)
	assert_str(str(replay["status"])).is_equal("passed")
	assert_that(_digests(replay["checkpoints"])).is_equal(recorded)

	# One press a step later, and the runs part ways at the first checkpoint after it.
	var inputs: Array = trace["inputs"]
	var shifted: Array = inputs.duplicate(true)
	shifted[0]["tick"] = pressed_tick + 1
	var other: Dictionary = await _run(
		{"fixture": trace["fixture"], "events": shifted, "checkpoints": recorded.keys()}
	)
	var differing: Dictionary = _digests(other["checkpoints"])
	assert_str(str(differing[0])).is_equal(str(recorded[0]))
	assert_str(str(differing[last_tick])).is_not_equal(str(recorded[last_tick]))


## An event's data is cut once, when the game adds it. Read back, it is what a trace holds
## for it: cut a second time, a replay would compare two different lists.
func test_an_event_reads_back_with_the_data_a_trace_holds_for_it() -> void:
	_dev_tools.start(_session)
	await _dev_tools.execute("trace_start")
	var ids: Array = range(300)
	_dev_tools.trace_event("spawned", {"ids": ids})
	var read: Dictionary = (await _dev_tools.execute("events"))["data"]
	var trace: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	var read_back: Dictionary = read["events"][0]["data"]
	assert_int(_size(read_back["ids"])).is_equal(257)
	assert_str(str(read_back["ids"][256])).is_equal("... (44 more)")
	assert_that(read_back).is_equal(trace["events"][0]["data"])


func test_an_input_sent_in_the_middle_of_a_step_is_recorded_as_such() -> void:
	await get_tree().process_frame
	await _dev_tools.execute("trace_start")
	# The physics_frame signal fires inside a step, before its nodes run.
	await get_tree().physics_frame
	await _dev_tools.execute("input_press", {"action": ACTION})
	await get_tree().process_frame
	await _dev_tools.execute("input_release", {"action": ACTION})
	var trace: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	var pressed: Dictionary = trace["inputs"][0]
	var released: Dictionary = trace["inputs"][1]
	assert_bool(pressed.get("mid_step", false)).is_true()
	assert_bool(released.has("mid_step")).is_false()
	assert_int(trace["mid_step_inputs"]).is_equal(1)


## A reply cuts a long list for a reader (DevState.MAX_ITEMS). A trace is played again, not
## read: it holds every input it recorded, or a replay would stop where the list was cut.
func test_a_trace_holds_every_input_also_past_what_a_reply_list_shows() -> void:
	await get_tree().process_frame
	await _dev_tools.execute("trace_start")
	for _tap: int in range(150):
		await _dev_tools.execute("input_press", {"action": ACTION})
		await _dev_tools.execute("input_release", {"action": ACTION})
	var trace: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_bool(trace["truncated"]).is_false()
	assert_int(_size(trace["inputs"])).is_equal(300)
	assert_that(trace["inputs"][299]["pressed"]).is_equal(false)


func test_recording_commands_refuse_what_they_cannot_do() -> void:
	var idle: Dictionary = await _dev_tools.execute("trace_stop")
	assert_str(str(idle["message"])).is_equal("No recording is running")
	var bad_clock: Dictionary = await _dev_tools.execute("trace_start", {"clock": "game_tick"})
	assert_str(str(bad_clock["message"])).starts_with("Unsupported clock: game_tick")
	var bad_every: Dictionary = await _dev_tools.execute("trace_start", {"every": -1})
	assert_str(str(bad_every["message"])).is_equal("'every' must be a number, zero or more")
	var first: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(first["success"]).is_true()
	var second: Dictionary = await _dev_tools.execute("trace_start")
	assert_str(str(second["message"])).is_equal("A recording is running: trace_stop ends it")


## An event's data is shown cut, like a snapshot's lists; its digest is of all of it.
func test_the_digest_of_an_event_tells_long_data_apart_past_where_it_is_cut() -> void:
	_dev_tools.start(_session)
	var ids: Array = range(300)
	_dev_tools.trace_event("spawned", {"ids": ids})
	ids[280] = -1
	_dev_tools.trace_event("spawned", {"ids": ids})
	ids[280] = 280
	_dev_tools.trace_event("spawned", {"ids": ids})
	var rows: Array = (await _dev_tools.execute("events"))["data"]["events"]
	var first: Dictionary = rows[0]
	var other: Dictionary = rows[1]
	var again: Dictionary = rows[2]
	assert_that(other["data"]).is_equal(first["data"])
	assert_str(str(first.get("digest", ""))).has_length(64)
	assert_str(str(other.get("digest", ""))).is_not_equal(str(first.get("digest", "")))
	assert_str(str(again.get("digest", ""))).is_equal(str(first.get("digest", "")))


func _clocks() -> Dictionary:
	var reply: Dictionary = await _dev_tools.execute("snapshot")
	return reply["data"]["clocks"]


## Lets `count` whole physics steps run.
func _steps(count: int) -> void:
	for _step: int in range(count):
		await get_tree().physics_frame


## Starts a schedule and returns its status once it ended.
func _run(args: Dictionary) -> Dictionary:
	var started: Dictionary = await _dev_tools.execute("input_schedule", args)
	assert_str(str(started["message"])).contains("started")
	var schedule_id: String = started["data"]["schedule_id"]
	var status: Dictionary = {}
	for _tick: int in range(SCHEDULE_TICKS_MAX):
		var reply: Dictionary = await _dev_tools.execute(
			"input_schedule_status", {"schedule_id": schedule_id}
		)
		status = reply["data"]
		if status["status"] != "running":
			break
		await get_tree().physics_frame
	return status


func _size(list: Variant) -> int:
	var items: Array = list
	return items.size()


## Tick -> the digest of the snapshot read at that tick.
func _digests(checkpoints: Variant) -> Dictionary:
	var by_tick: Dictionary = {}
	var rows: Array = checkpoints
	for row: Dictionary in rows:
		var tick: int = row["tick"]
		by_tick[tick] = row["snapshot"]["digest"]
	return by_tick
