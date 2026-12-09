extends GdUnitTestSuite
## What a recording refuses to begin with, where it ends, and when it fails instead of
## returning a trace that cannot be played.

const DevToolsScript := preload("res://addons/agent_devtools/dev_tools.gd")
const Trace := preload("res://addons/agent_devtools/dev_tools_trace.gd")
const ACTION: String = "interact"


## A node whose property a recording captures.
class Probe:
	extends Node
	var cell: Vector2i = Vector2i(2, 3)


## Says in which of its steps it first saw ACTION as just pressed, and counts steps as a
## game's own clock does: it stands still while `frozen`.
class Watcher:
	extends Node
	var ticks: int = 0
	var pressed_at: int = -1
	var game_ticks: int = 0
	var frozen: bool = false

	func _physics_process(_delta: float) -> void:
		ticks += 1
		if not frozen:
			game_ticks += 1
		if Input.is_action_just_pressed(ACTION):
			pressed_at = ticks

	func game_clock() -> int:
		return game_ticks


## Unique per process: several test runs may share one user:// folder.
var _session: String = "gdunit_recording_%d" % OS.get_process_id()
var _dev_tools: DevToolsScript = null
var _probe: Probe = null
var _probe_path: String = ""
## How often the fixture command `_slow` ran.
var _slow_calls: int = 0


func before_test() -> void:
	_dev_tools = auto_free(DevToolsScript.new())
	add_child(_dev_tools)
	_dev_tools.stop()
	_probe = auto_free(Probe.new())
	add_child(_probe)
	_probe_path = str(_probe.get_path())


func after_test() -> void:
	_dev_tools.stop()
	Input.action_release(ACTION)
	# The mailbox folder of a test that started DevTools.
	var folder: String = OS.get_user_data_dir().path_join("devtools_" + _session)
	for part: String in ["commands", "results", ""]:
		if DirAccess.dir_exists_absolute(folder.path_join(part)):
			for file: String in DirAccess.get_files_at(folder.path_join(part)):
				DirAccess.remove_absolute(folder.path_join(part).path_join(file))
			DirAccess.remove_absolute(folder.path_join(part))


## A fixture that takes its time (a game's own reset may await) leaves a gap between the
## check and the start: the first recording holds its place through it.
func test_a_recording_that_runs_its_fixture_holds_its_place() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	_slow_calls = 0
	await get_tree().process_frame
	var replies: Array[Dictionary] = []
	_send("trace_start", {"fixture": [{"action": "gdunit_slow"}]}, replies)
	var second: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(second["success"]).is_false()
	assert_str(str(second["message"])).is_equal("A recording is starting: one at a time")
	await _frames(6)
	assert_int(replies.size()).is_equal(1)
	assert_bool(replies[0]["success"]).is_true()
	assert_int(_slow_calls).is_equal(1)


func test_a_recording_still_starting_when_devtools_stops_does_not_begin() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	await get_tree().process_frame
	var replies: Array[Dictionary] = []
	_send("trace_start", {"fixture": [{"action": "gdunit_slow"}]}, replies)
	_dev_tools.stop()
	# Started again before the fixture is done: the old start is still not this one's.
	_dev_tools.start(_session)
	await _frames(6)
	assert_int(replies.size()).is_equal(1)
	assert_bool(replies[0]["success"]).is_false()
	assert_str(str(replies[0]["message"])).is_equal("The recording was stopped before it began")
	var idle: Dictionary = await _dev_tools.execute("trace_stop")
	assert_str(str(idle["message"])).is_equal("No recording is running")


## A fixture that never ended would hold the place of every later recording: trace_stop
## lets go of it.
func test_trace_stop_ends_a_recording_that_is_still_setting_up() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	await get_tree().process_frame
	var replies: Array[Dictionary] = []
	_send("trace_start", {"fixture": [{"action": "gdunit_slow"}]}, replies)
	var stopped: Dictionary = await _dev_tools.execute("trace_stop")
	assert_bool(stopped["success"]).is_false()
	assert_str(str(stopped["message"])).is_equal("The recording was stopped before it began")
	await _frames(6)
	assert_int(replies.size()).is_equal(1)
	assert_bool(replies[0]["success"]).is_false()
	assert_str(str(replies[0]["message"])).is_equal("The recording was stopped before it began")
	var next: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(next["success"]).is_true()


## A replay begins with nothing held: an action that is down when the recording begins would
## be held in its first step and in no step of the replay.
func test_a_recording_does_not_start_while_devtools_holds_an_action() -> void:
	await get_tree().process_frame
	await _dev_tools.execute("input_press", {"action": ACTION})
	var held: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(held["success"]).is_false()
	assert_str(str(held["message"])).starts_with("DevTools holds interact: release it first")
	await _dev_tools.execute("input_release", {"action": ACTION})
	var free: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(free["success"]).is_true()


func test_a_node_that_would_run_after_the_end_of_a_step_is_refused() -> void:
	var late: Node = auto_free(Node.new())
	late.process_physics_priority = Trace.LAST
	add_child(late)
	var recording: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(recording["success"]).is_false()
	assert_str(str(recording["message"])).contains("has process_physics_priority 2147483647")
	var schedule: Dictionary = await _dev_tools.execute("input_schedule", {"checkpoints": [1]})
	assert_bool(schedule["success"]).is_false()
	assert_str(str(schedule["message"])).contains("has process_physics_priority 2147483647")
	late.process_physics_priority = Trace.LAST - 1
	var fine: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(fine["success"]).is_true()


## The tick of an input is the first step that sees it as just pressed, on every clock. The
## engine counts a physics step when it begins, DevTools an active one when it ends.
func test_a_mid_step_input_is_recorded_for_the_step_that_first_sees_it_pressed() -> void:
	var watcher: Watcher = _watcher()
	for clock: String in ["active_tick", "physics_tick"]:
		await get_tree().process_frame
		await _dev_tools.execute("trace_start", {"clock": clock})
		var first: int = watcher.ticks
		# The physics_frame signal fires inside a step, before its nodes run.
		await get_tree().physics_frame
		await _dev_tools.execute("input_press", {"action": ACTION})
		await _steps(2)
		await get_tree().process_frame
		await _dev_tools.execute("input_release", {"action": ACTION})
		var trace: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
		var pressed: Dictionary = trace["inputs"][0]
		assert_bool(pressed.get("mid_step", false)).is_true()
		# Held at once, in the step it arrived in; just pressed in the step after.
		assert_int(watcher.pressed_at - first).is_equal(2)
		var on_clock: String = "on %s" % clock
		assert_int(pressed["tick"]).override_failure_message(on_clock).is_equal(2)


func test_a_recording_whose_checkpoint_cannot_be_read_fails_when_it_stops() -> void:
	var extra: Watcher = Watcher.new()
	add_child(extra)
	var capture: Dictionary = {"nodes": [{"node": str(extra.get_path()), "properties": ["ticks"]}]}
	await get_tree().process_frame
	var started: Dictionary = await _dev_tools.execute(
		"trace_start", {"capture": capture, "every": 1}
	)
	assert_bool(started["success"]).is_true()
	await _steps(2)
	extra.free()
	await _steps(2)
	await get_tree().process_frame
	var stopped: Dictionary = await _dev_tools.execute("trace_stop")
	assert_bool(stopped["success"]).is_false()
	assert_str(str(stopped["message"])).contains("could not be read: Node not found")
	# It ended all the same: nothing is left recording.
	var idle: Dictionary = await _dev_tools.execute("trace_stop")
	assert_str(str(idle["message"])).is_equal("No recording is running")


## With the clock standing still no step ends, and no checkpoint follows a change: the
## trace says that its last checkpoint is not how the run ended.
func test_a_change_after_the_last_step_while_the_clock_stands_still_is_said() -> void:
	_dev_tools.start(_session)
	var watcher: Watcher = _watcher()
	watcher.frozen = true
	_dev_tools.register_clock(watcher.game_clock)
	var args: Dictionary = {
		"clock": "game_tick", "capture": {"nodes": [{"node": _probe_path, "properties": ["cell"]}]}
	}
	await get_tree().process_frame
	await _dev_tools.execute("trace_start", args)
	await _steps(2)
	await get_tree().process_frame
	var still: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_bool(still.get("changed_after_last_step", true)).is_false()
	await _dev_tools.execute("trace_start", args)
	_probe.cell = Vector2i(5, 5)
	await _steps(2)
	await get_tree().process_frame
	var changed: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_int(changed["ticks"]).is_zero()
	assert_int(_size(changed["checkpoints"])).is_equal(1)
	assert_bool(changed.get("changed_after_last_step", false)).is_true()


## No recorded step saw it, and its tick says so: that is how a replay tells it from the
## inputs of the steps it plays (tools/verification/replay.py), and waits for no step more.
func test_an_input_sent_after_the_last_recorded_step_has_a_tick_past_the_end() -> void:
	await get_tree().process_frame
	await _dev_tools.execute("trace_start")
	await _steps(3)
	await get_tree().process_frame
	await _dev_tools.execute("input_press", {"action": ACTION})
	var trace: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	var ticks: int = trace["ticks"]
	assert_int(ticks).is_greater(0)
	assert_int(_size(trace["inputs"])).is_equal(1)
	assert_int(trace["inputs"][0]["tick"]).is_equal(ticks + 1)


func test_a_fixture_with_a_step_it_cannot_run_runs_none_of_its_steps() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	_slow_calls = 0
	var first: Dictionary = {"action": "gdunit_slow"}
	var refused: Dictionary = await _dev_tools.execute(
		"trace_start", {"fixture": [first, {"action": "input_press", "args": {"action": ACTION}}]}
	)
	assert_str(str(refused["message"])).is_equal(
		"'fixture' sets the game up: it cannot run input_press"
	)
	var malformed: Dictionary = await _dev_tools.execute(
		"input_schedule", {"fixture": [first, "reset"]}
	)
	assert_str(str(malformed["message"])).is_equal("'fixture': each step is {action, args}")
	assert_int(_slow_calls).is_zero()


func test_a_recording_on_the_games_clock_fails_when_that_clock_is_removed() -> void:
	_dev_tools.start(_session)
	var watcher: Watcher = _watcher()
	_dev_tools.register_clock(watcher.game_clock)
	await get_tree().process_frame
	var started: Dictionary = await _dev_tools.execute("trace_start", {"clock": "game_tick"})
	assert_bool(started["success"]).is_true()
	await _steps(2)
	_dev_tools.unregister_clock(watcher.game_clock)
	await _steps(2)
	await get_tree().process_frame
	var stopped: Dictionary = await _dev_tools.execute("trace_stop")
	assert_bool(stopped["success"]).is_false()
	assert_str(str(stopped["message"])).starts_with("The game's clock was removed")
	# A clock whose node is gone without a word is as lost.
	var other: Watcher = Watcher.new()
	add_child(other)
	assert_bool(_dev_tools.register_clock(other.game_clock)).is_true()
	started = await _dev_tools.execute("trace_start", {"clock": "game_tick"})
	assert_bool(started["success"]).is_true()
	await _steps(2)
	other.free()
	await _steps(2)
	await get_tree().process_frame
	stopped = await _dev_tools.execute("trace_stop")
	assert_bool(stopped["success"]).is_false()
	assert_str(str(stopped["message"])).starts_with("The game's clock was removed")


## Without `every` no checkpoint is read while the recording runs. The one of its last step
## is still the state that step ended with: read at trace_stop, a change made after the step
## was taken for the step's own, and a replay compared its step with it.
func test_a_change_after_the_last_step_is_said_without_periodic_checkpoints() -> void:
	_dev_tools.start(_session)
	var watcher: Watcher = _watcher()
	_dev_tools.register_clock(watcher.game_clock)
	var args: Dictionary = {
		"clock": "game_tick", "capture": {"nodes": [{"node": _probe_path, "properties": ["cell"]}]}
	}
	await get_tree().process_frame
	await _dev_tools.execute("trace_start", args)
	await _steps(3)
	watcher.frozen = true
	await _steps(2)
	await get_tree().process_frame
	var still: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_int(still["ticks"]).is_greater(0)
	assert_int(_size(still["checkpoints"])).is_equal(2)
	assert_int(still["checkpoints"][1]["tick"]).is_equal(still["ticks"])
	# Nothing changed after the step: the trace can be played.
	assert_bool(still.get("changed_after_last_step", true)).is_false()
	watcher.frozen = false
	await _dev_tools.execute("trace_start", args)
	await _steps(3)
	watcher.frozen = true
	await _steps(2)
	await get_tree().process_frame
	_probe.cell = Vector2i(5, 5)
	var changed: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_int(changed["ticks"]).is_greater(0)
	assert_bool(changed.get("changed_after_last_step", false)).is_true()
	# The checkpoint of the last step holds what that step ended with, not the change.
	var rows: Array = changed["checkpoints"]
	assert_int(rows.size()).is_equal(2)
	assert_int(rows[1]["tick"]).is_equal(changed["ticks"])
	assert_str(str(rows[1]["snapshot"]["digest"])).is_equal(str(rows[0]["snapshot"]["digest"]))


## A recording that trace_stop ended while its fixture ran lets go of its place, and another
## may begin: the commands left of that fixture would set the game up under the second one.
func test_a_recording_stopped_in_its_fixture_runs_none_of_the_commands_left() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	_slow_calls = 0
	await get_tree().process_frame
	var slow: Dictionary = {"action": "gdunit_slow"}
	var replies: Array[Dictionary] = []
	_send("trace_start", {"fixture": [slow, slow, slow]}, replies)
	assert_int(_slow_calls).is_equal(1)
	await _dev_tools.execute("trace_stop")
	var next: Dictionary = await _dev_tools.execute("trace_start")
	assert_bool(next["success"]).is_true()
	await _frames(12)
	assert_int(replies.size()).is_equal(1)
	assert_str(str(replies[0]["message"])).is_equal("The recording was stopped before it began")
	assert_int(_slow_calls).is_equal(1)


## Lets `count` process frames pass.
## The engine's clock counts a step when it begins. A recording stopped from inside one has
## a last step that never ended, and what is read then is half of it.
func test_a_recording_stopped_in_the_middle_of_a_step_says_so() -> void:
	_dev_tools.start(_session)
	await get_tree().process_frame
	await _dev_tools.execute("trace_start", {"clock": "physics_tick"})
	await _steps(3)
	assert_bool(Engine.is_in_physics_frame()).is_true()
	var cut: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_bool(cut["changed_after_last_step"]).is_true()
	await get_tree().process_frame
	await _dev_tools.execute("trace_start", {"clock": "physics_tick"})
	await _steps(3)
	await get_tree().process_frame
	var whole: Dictionary = (await _dev_tools.execute("trace_stop"))["data"]
	assert_bool(whole["changed_after_last_step"]).is_false()


func _frames(count: int) -> void:
	for _frame: int in range(count):
		await get_tree().process_frame


func _watcher() -> Watcher:
	var watcher: Watcher = auto_free(Watcher.new())
	add_child(watcher)
	return watcher


## A fixture command that takes a few frames, as a game's own `reset` may.
func _slow(_args: Dictionary) -> Dictionary:
	_slow_calls += 1
	await _frames(3)
	return {"success": true, "message": "slow", "data": null}


## Sends a command without waiting for it: its reply is in `replies` once it ended.
func _send(action: String, args: Dictionary, replies: Array[Dictionary]) -> void:
	replies.append(await _dev_tools.execute(action, args))


## Lets `count` whole physics steps run.
func _steps(count: int) -> void:
	for _step: int in range(count):
		await get_tree().physics_frame


func _size(list: Variant) -> int:
	var items: Array = list
	return items.size()
