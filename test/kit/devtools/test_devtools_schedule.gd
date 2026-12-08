extends GdUnitTestSuite
## Tick-scheduled input: which step sees a press, what a checkpoint reads, and what a clock
## that stands still does to a schedule.

const DevToolsScript := preload("res://addons/agent_devtools/dev_tools.gd")
const ACTION: String = "interact"
const OTHER_ACTION: String = "pause"
## Physics ticks a test waits for a schedule before it gives up (10 seconds).
const SCHEDULE_TICKS_MAX: int = 600


## Counts its own physics steps and what it sees of ACTION in each.
class Probe:
	extends Node
	var ticks: int = 0
	var held_ticks: int = 0
	var presses: int = 0
	## The value of `ticks` in the step that saw the last press.
	var pressed_at: int = -1
	## The game's own step count: stands still while `frozen`.
	var game_ticks: int = 0
	var frozen: bool = false
	## How far `game_ticks` moves in one physics step.
	var stride: int = 1

	func _physics_process(_delta: float) -> void:
		ticks += 1
		if not frozen:
			game_ticks += stride
		if Input.is_action_just_pressed(ACTION):
			presses += 1
			pressed_at = ticks
		if Input.is_action_pressed(ACTION):
			held_ticks += 1

	func game_clock() -> int:
		return game_ticks


## Unique per process: several test runs may share one user:// folder.
var _session: String = "gdunit_schedule_%d" % OS.get_process_id()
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
	get_tree().paused = false
	_dev_tools.stop()
	Input.action_release(ACTION)
	Input.action_release(OTHER_ACTION)
	# The mailbox folder of a test that started DevTools.
	var folder: String = OS.get_user_data_dir().path_join("devtools_" + _session)
	for part: String in ["commands", "results", ""]:
		if DirAccess.dir_exists_absolute(folder.path_join(part)):
			for file: String in DirAccess.get_files_at(folder.path_join(part)):
				DirAccess.remove_absolute(folder.path_join(part).path_join(file))
			DirAccess.remove_absolute(folder.path_join(part))


func test_a_press_reaches_exactly_the_step_it_was_scheduled_before() -> void:
	var status: Dictionary = await _run(
		{
			"events": [_event(3, true), _event(5, false)],
			"checkpoints": [0, 2, 3, 4, 5],
			"capture": _capture(["ticks", "held_ticks", "presses", "pressed_at"]),
		}
	)
	assert_str(str(status["status"])).is_equal("passed")
	var at: Dictionary = _checkpoints(status)
	var first: int = at[0]["ticks"]
	# A checkpoint of tick k is read when k steps are done: no more, no fewer.
	for tick: int in [2, 3, 4, 5]:
		assert_int(at[tick]["ticks"]).is_equal(first + tick)
	assert_int(at[2]["presses"]).is_zero()
	# Sent before step 3, so step 3 is the one that sees it pressed.
	assert_int(at[3]["presses"]).is_equal(1)
	assert_int(at[3]["pressed_at"]).is_equal(first + 3)
	assert_int(at[3]["held_ticks"]).is_equal(1)
	assert_int(at[4]["held_ticks"]).is_equal(2)
	# Released before step 5: that step no longer sees it held.
	assert_int(at[5]["held_ticks"]).is_equal(2)
	assert_int(at[5]["presses"]).is_equal(1)
	assert_bool(Input.is_action_pressed(ACTION)).is_false()


func test_every_checkpoint_says_it_was_read_at_its_own_step() -> void:
	var status: Dictionary = await _run({"checkpoints": [1, 4], "capture": _capture(["ticks"])})
	var rows: Array = status["checkpoints"]
	assert_int(rows.size()).is_equal(2)
	for row: Dictionary in rows:
		assert_bool(row["exact"]).is_true()
	assert_int(status["completed_ticks"]).is_equal(4)
	assert_int(status["last_tick"]).is_equal(4)
	# Begin and end hold every clock: the same range is known on each.
	var begin: Dictionary = status["begin"]
	var end: Dictionary = status["end"]
	assert_int(end["active_tick"] - begin["active_tick"]).is_equal(4)
	assert_int(end["physics_tick"] - begin["physics_tick"]).is_equal(4)


func test_events_of_one_tick_are_sent_in_the_order_written() -> void:
	var status: Dictionary = await _run(
		{"events": [_event(2, true), _event(1, true, OTHER_ACTION), _event(2, false)]}
	)
	assert_str(str(status["status"])).is_equal("passed")
	var order: Array = []
	var rows: Array = status["sent"]
	for row: Dictionary in rows:
		order.append("%d %s %s" % [row["tick"], row["action"], row["pressed"]])
	assert_that(order).is_equal(["1 pause true", "2 interact true", "2 interact false"])


func test_a_paused_tree_blocks_the_schedule_and_it_says_so() -> void:
	get_tree().paused = true
	var ticks_when_paused: int = _probe.ticks
	var status: Dictionary = await _run(
		{"events": [_event(1, true), _event(3, false)], "block_ticks": 4}
	)
	assert_str(str(status["status"])).is_equal("blocked")
	assert_bool(status["success"]).is_false()
	assert_bool(status["blocked"]).is_true()
	assert_str(str(status["blocked_reason"])).is_equal("the scene tree is paused")
	assert_str(str(status["message"])).contains("blocked at tick 0 of 3")
	# The event of the next step was sent all the same: that is how a schedule resumes a game.
	assert_int(_size(status["sent"])).is_equal(1)
	assert_int(status["pending_events"]).is_equal(1)
	# And what it held is released: a blocked schedule leaves no key down.
	assert_that(status["cleared_actions"]).is_equal(["interact"])
	assert_bool(Input.is_action_pressed(ACTION)).is_false()
	assert_int(_probe.ticks).is_equal(ticks_when_paused)


func test_a_schedule_told_to_wait_reports_blocked_and_goes_on_when_the_clock_does() -> void:
	get_tree().paused = true
	var started: Dictionary = await _dev_tools.execute(
		"input_schedule", {"checkpoints": [2], "on_block": "wait", "block_ticks": 3}
	)
	var schedule_id: String = started["data"]["schedule_id"]
	var status: Dictionary = {}
	for _tick: int in range(SCHEDULE_TICKS_MAX):
		status = await _status(schedule_id)
		if status["blocked"]:
			break
		await get_tree().physics_frame
	assert_str(str(status["status"])).is_equal("running")
	assert_bool(status["blocked"]).is_true()
	assert_int(status["completed_ticks"]).is_zero()
	get_tree().paused = false
	status = await _finished(schedule_id)
	assert_str(str(status["status"])).is_equal("passed")
	assert_bool(status["blocked"]).is_false()


func test_a_schedule_out_of_real_time_ends_and_releases_what_it_held() -> void:
	var status: Dictionary = await _run(
		{
			"clock": "physics_tick",
			"events": [_event(1, true), _event(100000, false)],
			"timeout": 0.05
		}
	)
	assert_str(str(status["status"])).is_equal("timed_out")
	assert_str(str(status["message"])).contains("timed out at tick")
	assert_that(status["cleared_actions"]).is_equal(["interact"])
	assert_bool(Input.is_action_pressed(ACTION)).is_false()


func test_cancel_ends_the_schedule_and_releases_what_it_held() -> void:
	var started: Dictionary = await _dev_tools.execute(
		"input_schedule", {"events": [_event(1, true), _event(100000, false)]}
	)
	assert_bool(started["success"]).is_true()
	await get_tree().physics_frame
	await get_tree().physics_frame
	assert_bool(Input.is_action_pressed(ACTION)).is_true()
	var reply: Dictionary = await _dev_tools.execute("input_schedule_cancel")
	assert_bool(reply["success"]).is_true()
	assert_str(str(reply["data"]["status"])).is_equal("cancelled")
	assert_that(reply["data"]["cleared_actions"]).is_equal(["interact"])
	assert_bool(Input.is_action_pressed(ACTION)).is_false()
	var idle: Dictionary = await _dev_tools.execute("input_schedule_cancel")
	assert_str(str(idle["message"])).is_equal("No schedule is running")


func test_only_one_schedule_runs_at_a_time() -> void:
	var first: Dictionary = await _dev_tools.execute("input_schedule", {"checkpoints": [100000]})
	assert_bool(first["success"]).is_true()
	var second: Dictionary = await _dev_tools.execute("input_schedule", {"checkpoints": [1]})
	assert_bool(second["success"]).is_false()
	assert_str(str(second["message"])).contains("is running: one at a time")


func test_a_malformed_schedule_does_not_start() -> void:
	var bad: Dictionary = {
		"Unknown clock: wall. One of": {"clock": "wall"},
		"Unsupported clock: game_tick (the game registered none)": {"clock": "game_tick"},
		"'events' must be a list": {"events": {}},
		"Event 0: must be {tick, action, pressed}": {"events": [3]},
		"Event 0: 'tick' must be a whole number, 1 or more": {"events": [_event(0, true)]},
		"Event 1: unknown action: no_such":
		{"events": [_event(1, true), {"tick": 2, "action": "no_such", "pressed": true}]},
		"Event 0: 'pressed' must be true or false":
		{"events": [{"tick": 1, "action": ACTION, "pressed": 1}]},
		"Event 0: 'strength' must be a number":
		{"events": [{"tick": 1, "action": ACTION, "pressed": true, "strength": "hard"}]},
		"'checkpoints' must be a list of ticks": {"checkpoints": ["soon"]},
		"'checkpoints': a tick is a whole number, zero or more": {"checkpoints": [1.5]},
		"'capture' takes only 'nodes'": {"capture": {"node": "."}},
		"'on_block' is one of fail, wait": {"on_block": "skip"},
		"'block_ticks' must be a number, 1 or more": {"block_ticks": 0},
		"'timeout' must be a number greater than zero": {"timeout": 0},
		"'fixture': each step is {action, args}": {"fixture": ["reset"]},
		"'fixture' sets the game up: it cannot run input_press":
		{"fixture": [{"action": "input_press", "args": {"action": ACTION}}]},
		"Fixture command 'no_such' failed: Unknown command: no_such":
		{"fixture": [{"action": "no_such"}]},
		"Property not found: 'no_such'": {"capture": _capture(["no_such"])},
	}
	for expected: String in bad:
		var args: Dictionary = bad[expected]
		var reply: Dictionary = await _dev_tools.execute("input_schedule", args)
		assert_bool(reply["success"]).is_false()
		assert_str(str(reply["message"])).starts_with(expected)
	assert_bool(Input.is_action_pressed(ACTION)).is_false()


func test_the_games_own_clock_counts_the_ticks_when_it_registered_one() -> void:
	_dev_tools.start(_session)
	assert_bool(_dev_tools.register_clock(_probe.game_clock)).is_true()
	_probe.game_ticks = 40
	var status: Dictionary = await _run(
		{"clock": "game_tick", "checkpoints": [0, 3], "capture": _capture(["game_ticks"])}
	)
	assert_str(str(status["status"])).is_equal("passed")
	var at: Dictionary = _checkpoints(status)
	# The schedule begins between two steps: at once, or at the end of the step in progress.
	var first: int = at[0]["game_ticks"]
	assert_int(first).is_between(40, 41)
	assert_int(at[3]["game_ticks"]).is_equal(first + 3)
	assert_int(status["end"]["game_tick"] - status["begin"]["game_tick"]).is_equal(3)


func test_a_game_clock_that_stops_blocks_the_schedule() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_clock(_probe.game_clock)
	_probe.frozen = true
	var status: Dictionary = await _run(
		{"clock": "game_tick", "checkpoints": [2], "block_ticks": 3}
	)
	assert_str(str(status["status"])).is_equal("blocked")
	assert_str(str(status["blocked_reason"])).contains("the game clock stopped at 0")


func test_a_clock_that_skips_a_checkpoint_fails_the_schedule_instead_of_guessing() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_clock(_probe.game_clock)
	_probe.stride = 2
	var status: Dictionary = await _run({"clock": "game_tick", "checkpoints": [3]})
	assert_str(str(status["status"])).is_equal("failed")
	assert_str(str(status["message"])).contains("the checkpoint of tick 3 was read at tick 4")
	assert_bool(status["checkpoints"][0]["exact"]).is_false()


func test_a_clock_that_skips_an_event_fails_the_schedule_instead_of_sending_it_late() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_clock(_probe.game_clock)
	_probe.stride = 2
	var status: Dictionary = await _run({"clock": "game_tick", "events": [_event(2, true)]})
	assert_str(str(status["status"])).is_equal("failed")
	assert_str(str(status["message"])).contains("the event of tick 2 was still unsent at tick 2")
	# Step 2 is over: pressing now would show the press to step 3 under the name of step 2.
	assert_int(_size(status["sent"])).is_zero()
	assert_bool(Input.is_action_pressed(ACTION)).is_false()


func test_status_of_an_unknown_schedule_is_an_error() -> void:
	var reply: Dictionary = await _dev_tools.execute(
		"input_schedule_status", {"schedule_id": "nope"}
	)
	assert_bool(reply["success"]).is_false()
	assert_str(str(reply["message"])).is_equal("Unknown schedule: 'nope'")


## A fixture that takes its time (a game's own reset may await) leaves a gap between the
## check and the start: a second schedule that slipped in would have its board reset by the
## rest of the first one's fixture.
func test_a_schedule_that_runs_its_fixture_holds_its_place() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	_slow_calls = 0
	await get_tree().process_frame
	var slow: Dictionary = {"action": "gdunit_slow"}
	var replies: Array[Dictionary] = []
	_send("input_schedule", {"fixture": [slow, slow], "checkpoints": [1]}, replies)
	var second: Dictionary = await _dev_tools.execute("input_schedule", {"checkpoints": [1]})
	assert_bool(second["success"]).is_false()
	assert_str(str(second["message"])).contains("is starting: one at a time")
	await _frames(10)
	assert_int(replies.size()).is_equal(1)
	assert_bool(replies[0]["success"]).is_true()
	assert_int(_slow_calls).is_equal(2)


## Stopping releases every action and ends the count of steps: a schedule that began after
## it would press an action nothing is left to release.
func test_a_schedule_still_starting_when_devtools_stops_sends_nothing() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	await get_tree().process_frame
	var replies: Array[Dictionary] = []
	var args: Dictionary = {
		"fixture": [{"action": "gdunit_slow"}], "events": [_event(1, true), _event(100000, false)]
	}
	_send("input_schedule", args, replies)
	_dev_tools.stop()
	await _frames(6)
	assert_int(replies.size()).is_equal(1)
	assert_bool(replies[0]["success"]).is_false()
	assert_str(str(replies[0]["message"])).is_equal(
		"The schedule was cancelled before it began: DevTools stopped"
	)
	assert_bool(Input.is_action_pressed(ACTION)).is_false()


func test_cancel_also_ends_a_schedule_that_is_still_setting_up() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	await get_tree().process_frame
	var replies: Array[Dictionary] = []
	var args: Dictionary = {"fixture": [{"action": "gdunit_slow"}], "events": [_event(1, true)]}
	_send("input_schedule", args, replies)
	var cancelled: Dictionary = await _dev_tools.execute("input_schedule_cancel")
	assert_bool(cancelled["success"]).is_true()
	await _frames(6)
	assert_int(replies.size()).is_equal(1)
	assert_bool(replies[0]["success"]).is_false()
	assert_str(str(replies[0]["message"])).is_equal(
		"The schedule was cancelled before it began: asked by a client"
	)
	assert_bool(Input.is_action_pressed(ACTION)).is_false()
	# Nothing is left holding the place of a schedule.
	var next: Dictionary = await _dev_tools.execute("input_schedule", {})
	assert_bool(next["success"]).is_true()


## A clock that is gone is not one that stands still: no waiting will bring it back.
func test_a_schedule_on_the_games_clock_fails_when_that_clock_is_removed() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_clock(_probe.game_clock)
	var started: Dictionary = await _dev_tools.execute(
		"input_schedule", {"clock": "game_tick", "checkpoints": [100000], "block_ticks": 3}
	)
	assert_bool(started["success"]).is_true()
	var schedule_id: String = started["data"]["schedule_id"]
	await get_tree().physics_frame
	await get_tree().physics_frame
	_dev_tools.unregister_clock(_probe.game_clock)
	var status: Dictionary = await _finished(schedule_id)
	assert_str(str(status["status"])).is_equal("failed")
	assert_str(str(status["message"])).contains("the game's clock was removed")
	assert_int(status["completed_ticks"]).is_greater_equal(0)
	assert_bool(status["blocked"]).is_false()


## Lets `count` process frames pass.
func _frames(count: int) -> void:
	for _frame: int in range(count):
		await get_tree().process_frame


## A fixture command that takes a few frames, as a game's own `reset` may.
func _slow(_args: Dictionary) -> Dictionary:
	_slow_calls += 1
	await _frames(3)
	return {"success": true, "message": "slow", "data": null}


## Sends a command without waiting for it: its reply is in `replies` once it ended.
func _send(action: String, args: Dictionary, replies: Array[Dictionary]) -> void:
	replies.append(await _dev_tools.execute(action, args))


## Starts a schedule and returns its status once it ended.
func _run(args: Dictionary) -> Dictionary:
	var started: Dictionary = await _dev_tools.execute("input_schedule", args)
	assert_str(str(started["message"])).contains("started")
	var schedule_id: String = started["data"]["schedule_id"]
	return await _finished(schedule_id)


func _finished(schedule_id: String) -> Dictionary:
	var status: Dictionary = {}
	for _tick: int in range(SCHEDULE_TICKS_MAX):
		status = await _status(schedule_id)
		if status["status"] != "running":
			break
		await get_tree().physics_frame
	return status


func _status(schedule_id: String) -> Dictionary:
	var reply: Dictionary = await _dev_tools.execute(
		"input_schedule_status", {"schedule_id": schedule_id}
	)
	return reply["data"]


func _event(tick: int, pressed: bool, action: String = ACTION) -> Dictionary:
	return {"tick": tick, "action": action, "pressed": pressed}


func _capture(properties: Array) -> Dictionary:
	return {"nodes": [{"node": _probe_path, "properties": properties}]}


func _size(list: Variant) -> int:
	var items: Array = list
	return items.size()


## Tick -> the probe's captured properties at that checkpoint.
func _checkpoints(status: Dictionary) -> Dictionary:
	var by_tick: Dictionary = {}
	var rows: Array = status["checkpoints"]
	for row: Dictionary in rows:
		var tick: int = row["tick"]
		by_tick[tick] = row["snapshot"]["nodes"][_probe_path]
	return by_tick
