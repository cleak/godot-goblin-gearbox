extends GdUnitTestSuite
## A tick schedule between the command that asks for it and its first step: a fixture it was
## cancelled under, a time limit its fixture used up, and a cancel meant for another schedule.

const DevToolsScript := preload("res://addons/agent_devtools/dev_tools.gd")
const ACTION: String = "interact"
## Physics ticks a test waits for a schedule before it gives up (10 seconds).
const SCHEDULE_TICKS_MAX: int = 600

## Unique per process: several test runs may share one user:// folder.
var _session: String = "gdunit_schedule_start_%d" % OS.get_process_id()
var _dev_tools: DevToolsScript = null
## How often the fixture command `_slow` ran.
var _slow_calls: int = 0


func before_test() -> void:
	_dev_tools = auto_free(DevToolsScript.new())
	add_child(_dev_tools)
	_dev_tools.stop()
	_slow_calls = 0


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


## A cancelled schedule lets go of its place, and another may take it while the command the
## first one waits for still runs: the commands left of that fixture would then set up the
## game under the second schedule.
func test_a_schedule_cancelled_in_its_fixture_runs_none_of_the_commands_left() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_slow", _slow)
	await get_tree().process_frame
	var slow: Dictionary = {"action": "gdunit_slow"}
	var replies: Array[Dictionary] = []
	_send("input_schedule", {"fixture": [slow, slow, slow], "checkpoints": [1]}, replies)
	assert_int(_slow_calls).is_equal(1)
	var cancelled: Dictionary = await _dev_tools.execute("input_schedule_cancel")
	assert_bool(cancelled["success"]).is_true()
	var next: Dictionary = await _dev_tools.execute("input_schedule", {"checkpoints": [100000]})
	assert_bool(next["success"]).is_true()
	await _frames(12)
	assert_int(replies.size()).is_equal(1)
	assert_str(str(replies[0]["message"])).is_equal(
		"The schedule was cancelled before it began: asked by a client"
	)
	assert_int(_slow_calls).is_equal(1)
	var status: Dictionary = await _status(str(next["data"]["schedule_id"]))
	assert_str(str(status["status"])).is_equal("running")


## The time a schedule may take is counted from before its fixture. One whose fixture took
## all of it sent its first input all the same, and with a single step it passed.
func test_a_schedule_whose_fixture_used_up_its_time_sends_nothing() -> void:
	_dev_tools.start(_session)
	_dev_tools.register_handler("gdunit_late", _late)
	await get_tree().process_frame
	var late: Dictionary = {"action": "gdunit_late"}
	var reply: Dictionary = await _dev_tools.execute(
		"input_schedule", {"fixture": [late], "events": [_event(1, true)], "timeout": 0.001}
	)
	assert_bool(reply["success"]).is_false()
	assert_str(str(reply["message"])).starts_with("The schedule timed out before it began")
	assert_bool(Input.is_action_pressed(ACTION)).is_false()
	# It holds no place, and the same fixture inside its time starts a schedule as before.
	var started: Dictionary = await _dev_tools.execute(
		"input_schedule", {"fixture": [late], "checkpoints": [1]}
	)
	assert_bool(started["success"]).is_true()
	var status: Dictionary = await _finished(str(started["data"]["schedule_id"]))
	assert_str(str(status["status"])).is_equal("passed")


## A client that lost track of its schedule cancels it by name: by then it may be over, and
## the one that runs is another client's.
func test_a_cancel_that_names_another_schedule_leaves_the_running_one_alone() -> void:
	await get_tree().process_frame
	var first: Dictionary = await _dev_tools.execute("input_schedule", {})
	var first_id: String = first["data"]["schedule_id"]
	assert_str(str((await _status(first_id))["status"])).is_equal("passed")
	var second: Dictionary = await _dev_tools.execute(
		"input_schedule", {"events": [_event(1, true), _event(100000, false)]}
	)
	var second_id: String = second["data"]["schedule_id"]
	await get_tree().physics_frame
	await get_tree().physics_frame
	var stale: Dictionary = await _dev_tools.execute(
		"input_schedule_cancel", {"schedule_id": first_id}
	)
	assert_bool(stale["success"]).is_true()
	assert_str(str(stale["message"])).is_equal(
		"Schedule %s is not running: nothing was cancelled" % first_id
	)
	assert_str(str(stale["data"]["status"])).is_equal("passed")
	var unknown: Dictionary = await _dev_tools.execute(
		"input_schedule_cancel", {"schedule_id": "nope"}
	)
	assert_bool(unknown["success"]).is_false()
	assert_str(str(unknown["message"])).is_equal("Unknown schedule: 'nope'")
	# Neither ended the schedule that runs, nor released what it holds.
	assert_str(str((await _status(second_id))["status"])).is_equal("running")
	assert_bool(Input.is_action_pressed(ACTION)).is_true()
	var mine: Dictionary = await _dev_tools.execute(
		"input_schedule_cancel", {"schedule_id": second_id}
	)
	assert_bool(mine["success"]).is_true()
	assert_str(str(mine["data"]["status"])).is_equal("cancelled")
	assert_that(mine["data"]["cleared_actions"]).is_equal(["interact"])
	assert_bool(Input.is_action_pressed(ACTION)).is_false()


## Lets `count` process frames pass.
## A client that names its schedule before the start can cancel it by that name even when
## the reply to the start never arrived, and ends no schedule another client runs.
func test_a_schedule_takes_the_id_its_client_chose() -> void:
	await get_tree().process_frame
	var mine: String = "0123456789abcdef"
	var started: Dictionary = await _dev_tools.execute(
		"input_schedule", {"schedule_id": mine, "events": [_event(1, true), _event(100000, false)]}
	)
	assert_bool(started["success"]).is_true()
	assert_str(str(started["data"]["schedule_id"])).is_equal(mine)
	await get_tree().physics_frame
	await get_tree().physics_frame
	assert_bool(Input.is_action_pressed(ACTION)).is_true()
	# An id names one schedule, and is hex digits: nothing else is taken.
	for refused: String in [mine, "not-hex!", "abc"]:
		var again: Dictionary = await _dev_tools.execute("input_schedule", {"schedule_id": refused})
		assert_bool(again["success"]).is_false()
	var ended: Dictionary = await _dev_tools.execute("input_schedule_cancel", {"schedule_id": mine})
	assert_bool(ended["success"]).is_true()
	assert_str(str((await _status(mine))["status"])).is_equal("cancelled")
	assert_bool(Input.is_action_pressed(ACTION)).is_false()


## An id stays used when the status of its schedule is no longer kept: a cancel that comes
## late and names it must never find another schedule under that name.
func test_an_id_is_not_given_out_again_after_its_status_is_gone() -> void:
	await get_tree().process_frame
	var mine: String = "00000000deadbeef"
	var first: Dictionary = await _dev_tools.execute("input_schedule", {"schedule_id": mine})
	assert_bool(first["success"]).is_true()
	for _other: int in range(33):
		await _dev_tools.execute("input_schedule", {})
	var gone: Dictionary = await _dev_tools.execute("input_schedule_status", {"schedule_id": mine})
	assert_bool(gone["success"]).is_false()
	var again: Dictionary = await _dev_tools.execute("input_schedule", {"schedule_id": mine})
	assert_bool(again["success"]).is_false()
	assert_str(str(again["message"])).is_equal(
		"Schedule %s exists already: an id names one schedule" % mine
	)


func _frames(count: int) -> void:
	for _frame: int in range(count):
		await get_tree().process_frame


## A fixture command that takes a few frames, as a game's own `reset` may.
func _slow(_args: Dictionary) -> Dictionary:
	_slow_calls += 1
	await _frames(3)
	return {"success": true, "message": "slow", "data": null}


## A fixture command that takes longer than the shortest time a schedule may be given.
func _late(_args: Dictionary) -> Dictionary:
	OS.delay_msec(5)  # wallclock-ok: the limit under test is real time, and this spends it
	return {"success": true, "message": "late", "data": null}


## Sends a command without waiting for it: its reply is in `replies` once it ended.
func _send(action: String, args: Dictionary, replies: Array[Dictionary]) -> void:
	replies.append(await _dev_tools.execute(action, args))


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


func _event(tick: int, pressed: bool) -> Dictionary:
	return {"tick": tick, "action": ACTION, "pressed": pressed}
