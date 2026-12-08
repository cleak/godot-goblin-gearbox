extends RefCounted
## Tick-scheduled input for DevTools: inputs sent for named simulation steps and snapshots
## read after named steps, all inside the game, so no poll of the mailbox can overshoot the
## step it wanted.
##
## input_schedule takes
##   clock        "active_tick" (the default), "physics_tick" or "game_tick": the step count
##                the ticks below are measured on (dev_tools_trace.gd names the clocks)
##   fixture      commands that set the game up first, {"action", "args"?} each, such as the
##                game's own "reset"; one that fails stops the schedule before it starts
##   events       {"tick", "action", "pressed", "strength"?} each. Ticks count from 1 at the
##                moment the schedule begins, which is always between two steps. An event of
##                tick k is sent when k - 1 steps are done, at the end of that step: step k
##                is the first to see it, as held and as just pressed (dev_tools_trace.gd)
##   checkpoints  ticks to snapshot. A checkpoint of tick k is read when k steps are done, at
##                the end of that step and before the events of tick k + 1 are sent; tick 0
##                is the state the schedule began with
##   capture      what a snapshot reads besides the game's own state: {"nodes": [...]}
##   on_block     "fail" (the default) or "wait": what to do when the clock stands still
##   block_ticks  physics steps without progress that count as standing still (120)
##   timeout      seconds of real time the schedule may take (60)
##
## The reply names the schedule; input_schedule_status reports {"status", "clock", "begin",
## "end", "last_tick", "completed_ticks", "blocked", "blocked_reason", "wait_when_blocked",
## "sent", "checkpoints", "pending_events", "pending_checkpoints", "cleared_actions"}.
## "begin" and "end" hold every clock, so the step range is known on each.
##
## A clock that stands still is said, never waited out in silence and never worked around:
## "active_tick" stops while the scene tree is paused, "game_tick" while the game says so (a
## pause, a choice on screen). An event whose step is the next one is still sent, which is
## how a schedule presses the action that resumes the game. With on_block "fail" the
## schedule then ends as "blocked"; with "wait" it goes on waiting, reports "blocked": true
## meanwhile, and ends at its timeout if nothing moves.
##
## A schedule that ends any way but "passed" releases every action DevTools holds, and so
## does input_schedule_cancel. One schedule runs at a time.
##
## Exact for code that reads input in _physics_process or in _input. Code that polls in
## _process sees a press only if it is still held when the next frame is processed.
##
## The commands of this file build their replies as JSON, and DevTools sends them as they
## are (`execute` in dev_tools.gd): "sent" may hold more rows than a reply shows of a list,
## and a checkpoint's state, converted once, is not cut a second time. So a reply here holds
## only dictionaries, lists, text, numbers, booleans and null.
##
## Preload it; it declares no class_name.

const DevCommand := preload("res://addons/agent_devtools/dev_command.gd")
const DevState := preload("res://addons/agent_devtools/dev_tools_state.gd")
const InputSimulator := preload("res://addons/agent_devtools/dev_tools_input.gd")
const Trace := preload("res://addons/agent_devtools/dev_tools_trace.gd")

## A schedule's own two endings; the other statuses are a sequence's (InputSimulator).
const STATUS_BLOCKED: String = "blocked"
const STATUS_CANCELLED: String = "cancelled"
const ON_BLOCK: PackedStringArray = ["fail", "wait"]
const DEFAULT_TIMEOUT_SECONDS: float = 60.0
const DEFAULT_BLOCK_TICKS: int = 120
const EVENTS_MAX: int = 4096
## Finished schedules whose status is kept for input_schedule_status.
const KEPT_SCHEDULES: int = 32


## One schedule while it runs.
class Run:
	extends RefCounted
	var id: String = ""
	var clock: String = ""
	## The clock's value when the schedule began: ticks are counted from it.
	var base: int = 0
	var begin: Dictionary = {}
	var last_tick: int = 0
	## Not sent yet, by tick.
	var events: Array[Dictionary] = []
	## Not read yet, ascending.
	var checkpoints: Array[int] = []
	var capture: Dictionary = {}
	var fixture: Array[Dictionary] = []
	var wait_when_blocked: bool = false
	var block_ticks: int = DEFAULT_BLOCK_TICKS
	var deadline_msec: int = 0
	var sent: Array[Dictionary] = []
	var taken: Array[Dictionary] = []
	var done: int = 0
	var stalled: int = 0
	## Why the clock stands still; "" while it moves.
	var blocked_reason: String = ""


var _host: Node = null
var _input: InputSimulator = null
var _trace: Trace = null
## Called with (category, message, data) for each log row.
var _log: Callable = Callable()
var _run: Run = null
## Schedule id -> its status, oldest first.
var _schedules: Dictionary = {}


## `host` is a node inside the tree (the DevTools autoload).
func _init(host: Node, input: InputSimulator, trace: Trace, log_event: Callable) -> void:
	_host = host
	_input = input
	_trace = trace
	_log = log_event
	_trace.step_ended.connect(_on_step_ended)


## The schedule commands, by action name.
func handlers() -> Dictionary:
	return {
		DevCommand.INPUT_SCHEDULE: _cmd_schedule,
		DevCommand.INPUT_SCHEDULE_STATUS: _cmd_status,
		DevCommand.INPUT_SCHEDULE_CANCEL: _cmd_cancel,
	}


## Ends the running schedule as cancelled and releases every held action.
func cancel(reason: String) -> void:
	if _run != null:
		_finish(STATUS_CANCELLED, "Schedule %s cancelled: %s" % [_run.id, reason])


func _cmd_schedule(args: Dictionary) -> Dictionary:
	var run: Run = Run.new()
	var problem: String = _busy()
	if problem.is_empty():
		problem = _parse(args, run)
	if problem.is_empty() and not _trace.attach():
		problem = Trace.OUTSIDE_TREE
	if problem.is_empty():
		problem = await _trace.begin_at_step_edge(args.get("fixture", []), run.fixture)
	if problem.is_empty():
		# The fixture and the wait took time: another client's schedule can have begun.
		problem = _busy()
	var first: Dictionary = {}
	if problem.is_empty():
		first = _trace.snapshot(run.capture)
		problem = str(first.get("error", ""))
	if not problem.is_empty():
		return DevCommand.reply(false, problem)
	run.id = "%08x" % (randi() & 0xFFFFFFFF)
	run.base = _trace.clock_value(run.clock)
	run.begin = _trace.clocks()
	if not run.checkpoints.is_empty() and run.checkpoints[0] == 0:
		run.checkpoints.pop_front()
		run.taken.append({"tick": 0, "exact": true, "snapshot": first})
	_run = run
	_keep(InputSimulator.STATUS_RUNNING, "Schedule %s is running" % run.id)
	var data: Dictionary = {
		"schedule_id": run.id, "clock": run.clock, "begin": run.begin, "last_tick": run.last_tick
	}
	_log.call("input", "Starting schedule %s on %s" % [run.id, run.clock], data)
	if run.last_tick == 0:
		_finish(InputSimulator.STATUS_PASSED, "Schedule %s completed" % run.id)
	else:
		_send_due(run, 0)
	return DevCommand.reply(true, "Schedule %s started on %s" % [run.id, run.clock], data)


## A client asks ten times a second while a schedule runs, so the reply is the kept status
## itself, not a copy: a kept status is never written to again (_keep), and a reply is
## written out or read at once.
func _cmd_status(args: Dictionary) -> Dictionary:
	var schedule_id: String = str(args.get("schedule_id", ""))
	if not _schedules.has(schedule_id):
		return DevCommand.reply(false, "Unknown schedule: '%s'" % schedule_id)
	if _run != null and _run.id == schedule_id:
		_keep(InputSimulator.STATUS_RUNNING, "Schedule %s is running" % schedule_id)
	var status: Dictionary = _schedules[schedule_id]
	var running: bool = status["status"] == InputSimulator.STATUS_RUNNING
	var success: bool = status["success"]
	return DevCommand.reply(running or success, str(status["message"]), status)


func _cmd_cancel(_args: Dictionary) -> Dictionary:
	if _run == null:
		var released: Array[String] = _input.release_all()
		return DevCommand.reply(true, "No schedule is running", {"cleared_actions": released})
	var schedule_id: String = _run.id
	cancel("asked by a client")
	return DevCommand.reply(true, "Schedule %s cancelled" % schedule_id, _schedules[schedule_id])


## Why no schedule can start right now; "" when one can.
func _busy() -> String:
	return "" if _run == null else "Schedule %s is running: one at a time" % _run.id


## Reads `args` into `run`. Returns "" or why the schedule cannot start.
func _parse(args: Dictionary, run: Run) -> String:
	run.clock = str(args.get("clock", Trace.CLOCK_ACTIVE))
	var problems: PackedStringArray = [_trace.step_clock_error(run.clock)]
	problems.append(_parse_events(args.get("events", []), run))
	problems.append(_parse_checkpoints(args.get("checkpoints", []), run))
	problems.append(Trace.capture_error(args.get("capture", {})))
	problems.append(_parse_limits(args, run))
	for problem: String in problems:
		if not problem.is_empty():
			return problem
	run.capture = args.get("capture", {})
	return ""


## Reads on_block, block_ticks and timeout into `run`.
func _parse_limits(args: Dictionary, run: Run) -> String:
	var on_block: String = str(args.get("on_block", ON_BLOCK[0]))
	var block_ticks: float = DevState.number_at(args, "block_ticks", DEFAULT_BLOCK_TICKS)
	var timeout: float = DevState.number_at(args, "timeout", DEFAULT_TIMEOUT_SECONDS)
	var problem: String = ""
	if not ON_BLOCK.has(on_block):
		problem = "'on_block' is one of %s" % ", ".join(ON_BLOCK)
	elif is_nan(block_ticks) or block_ticks < 1.0:
		problem = "'block_ticks' must be a number, 1 or more"
	elif is_nan(timeout) or timeout <= 0.0:
		problem = "'timeout' must be a number greater than zero"
	else:
		run.wait_when_blocked = on_block == "wait"
		run.block_ticks = int(block_ticks)
		run.deadline_msec = Time.get_ticks_msec() + maxi(1, int(timeout * 1000.0))
	return problem


func _parse_events(raw: Variant, run: Run) -> String:
	if not raw is Array:
		return "'events' must be a list of {tick, action, pressed}"
	var rows: Array = raw
	if rows.size() > EVENTS_MAX:
		return "'events' holds %d, at most %d fit one schedule" % [rows.size(), EVENTS_MAX]
	for index: int in range(rows.size()):
		var event: Dictionary = {}
		var problem: String = _parse_event(rows[index], event)
		if not problem.is_empty():
			return "Event %d: %s" % [index, problem]
		var tick: int = event["tick"]
		# After the events of the same or an earlier tick: one tick keeps the written order.
		var at: int = run.events.size()
		while at > 0 and run.events[at - 1]["tick"] > tick:
			at -= 1
		run.events.insert(at, event)
		run.last_tick = maxi(run.last_tick, tick)
	return ""


## Reads one event into `event`. Returns "" or what is wrong with it.
func _parse_event(raw: Variant, event: Dictionary) -> String:
	var row: Dictionary = {}
	if raw is Dictionary:
		row = raw
	var tick: float = DevState.number_at(row, "tick", NAN)
	var strength: float = DevState.number_at(row, "strength", 1.0)
	var problem: String = ""
	if row.is_empty():
		problem = "must be {tick, action, pressed}"
	elif is_nan(tick) or tick < 1.0 or tick != floorf(tick):
		problem = "'tick' must be a whole number, 1 or more"
	elif not row.get("action") is String or not InputMap.has_action(str(row["action"])):
		problem = "unknown action: %s" % row.get("action")
	elif not row.get("pressed") is bool:
		problem = "'pressed' must be true or false"
	elif is_nan(strength):
		problem = "'strength' must be a number"
	else:
		event["tick"] = int(tick)
		event["action"] = row["action"]
		event["pressed"] = row["pressed"]
		event["strength"] = clampf(strength, 0.0, 1.0)
	return problem


func _parse_checkpoints(raw: Variant, run: Run) -> String:
	var rows: Array = []
	if raw is Array:
		rows = raw
	var problem: String = ""
	if not raw is Array:
		problem = "'checkpoints' must be a list of ticks"
	elif rows.size() > Trace.CHECKPOINTS_MAX:
		problem = "'checkpoints' holds %d, at most %d fit" % [rows.size(), Trace.CHECKPOINTS_MAX]
	for value: Variant in rows:
		if not problem.is_empty():
			break
		if not DevState.is_number(value):
			problem = "'checkpoints' must be a list of ticks"
			break
		var tick: float = value
		if tick < 0.0 or tick != floorf(tick):
			problem = "'checkpoints': a tick is a whole number, zero or more"
		elif not run.checkpoints.has(int(tick)):
			run.checkpoints.append(int(tick))
		run.last_tick = maxi(run.last_tick, int(tick))
	run.checkpoints.sort()
	return problem


## Sends the events of the step after `done` steps: called between two steps, so that step
## is the first to see them.
func _send_due(run: Run, done: int) -> void:
	while not run.events.is_empty() and run.events[0]["tick"] <= done + 1:
		var event: Dictionary = run.events.pop_front()
		var action: String = event["action"]
		var pressed: bool = event["pressed"]
		var strength: float = event["strength"]
		_input.send(action, pressed, strength)
		var row: Dictionary = event.duplicate()
		row["at"] = _trace.clocks()
		run.sent.append(row)


## After the nodes of a physics step ran: read what is due, see whether it is over, and if
## it is not, send what the next step is to see.
func _on_step_ended() -> void:
	if _run == null:
		return
	var run: Run = _run
	var done: int = _trace.clock_value(run.clock) - run.base
	var where: String = "Schedule %s" % run.id
	# What the clock went past, the first of it: a checkpoint before an event.
	var skipped: String = ""
	while not run.checkpoints.is_empty() and run.checkpoints[0] <= done:
		var tick: int = run.checkpoints.pop_front()
		var snapshot: Dictionary = _trace.snapshot(run.capture)
		run.taken.append({"tick": tick, "exact": tick == done, "snapshot": snapshot})
		if snapshot.has("error"):
			_finish(InputSimulator.STATUS_FAILED, "%s failed: %s" % [where, snapshot["error"]])
			return
		if tick != done and skipped.is_empty():
			skipped = "the checkpoint of tick %d was read at tick %d" % [tick, done]
	# An event of tick k goes out when k - 1 steps are done. One still waiting when k or
	# more are done missed its step: the clock went past it.
	if skipped.is_empty() and not run.events.is_empty():
		var next_tick: int = run.events[0]["tick"]
		if next_tick <= done:
			skipped = "the event of tick %d was still unsent at tick %d" % [next_tick, done]
	if done == run.done:
		run.stalled += 1
	else:
		run.stalled = 0
		run.blocked_reason = ""
	run.done = done
	if not skipped.is_empty():
		var failed: String = "%s failed: %s: the clock moved several steps at once"
		_finish(InputSimulator.STATUS_FAILED, failed % [where, skipped])
	elif done >= run.last_tick and run.events.is_empty() and run.checkpoints.is_empty():
		_finish(InputSimulator.STATUS_PASSED, "%s completed" % where)
	elif Time.get_ticks_msec() >= run.deadline_msec:
		var timed_out: String = "%s timed out at tick %d of %d" % [where, done, run.last_tick]
		_finish(InputSimulator.STATUS_TIMED_OUT, timed_out)
	elif run.stalled >= run.block_ticks:
		run.blocked_reason = _trace.standstill(run.clock)
		if run.blocked_reason.is_empty():
			run.blocked_reason = "%s stands still" % run.clock
		if not run.wait_when_blocked:
			var at: String = "blocked at tick %d of %d" % [done, run.last_tick]
			_finish(STATUS_BLOCKED, "%s %s: %s" % [where, at, run.blocked_reason])
	if _run == run:
		_send_due(run, done)


func _finish(status: String, message: String) -> void:
	var released: Array[String] = []
	if status != InputSimulator.STATUS_PASSED:
		released = _input.release_all()
	_keep(status, message, released)
	_log.call("input", message, {"status": status, "cleared_actions": released})
	_run = null


## Writes the running schedule's status as it is now: a new one each time, and a kept one is
## never written to. It has its own lists of the rows sent and read so far, so a later row
## does not show up in it; the rows are the run's own, which never writes to a row once it
## is appended.
func _keep(status: String, message: String, released: Array[String] = []) -> void:
	var run: Run = _run
	_schedules[run.id] = {
		"schedule_id": run.id,
		"status": status,
		"success": status == InputSimulator.STATUS_PASSED,
		"message": message,
		"clock": run.clock,
		"fixture": run.fixture,
		"begin": run.begin,
		"end": _trace.clocks(),
		"last_tick": run.last_tick,
		"completed_ticks": _trace.clock_value(run.clock) - run.base,
		"blocked": not run.blocked_reason.is_empty(),
		"blocked_reason": run.blocked_reason,
		"wait_when_blocked": run.wait_when_blocked,
		"sent": run.sent.duplicate(),
		"checkpoints": run.taken.duplicate(),
		"pending_events": run.events.size(),
		"pending_checkpoints": run.checkpoints.size(),
		"cleared_actions": released,
	}
	while _schedules.size() > KEPT_SCHEDULES:
		_schedules.erase(_schedules.keys()[0])
