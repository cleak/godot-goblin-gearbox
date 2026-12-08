extends RefCounted
## Tick-scheduled input for DevTools: inputs sent for named simulation steps and snapshots
## read after named steps, all inside the game, so no poll of the mailbox can overshoot the
## step it wanted.
##
## input_schedule takes
##   clock        "active_tick" (the default), "physics_tick" or "game_tick": the step count
##                the ticks below are measured on (dev_tools_trace.gd names the clocks)
##   fixture      commands that set the game up first, {"action", "args"?} each, such as the
##                game's own "reset"; one that fails stops the schedule before it starts,
##                and what the commands before it did stays (dev_tools_trace.gd)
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
## does input_schedule_cancel. With {"schedule_id"} that command ends that schedule only:
## when it is not the one that runs, nothing is cancelled and nothing released. One schedule
## runs at a time, and it holds its place from before its fixture runs: a fixture may take
## frames. One that is cancelled meanwhile, or that DevTools stops under, does not begin and
## runs no further command of its fixture; nor does one whose fixture took the whole
## `timeout`, which is counted from before it. A schedule on "game_tick" fails when the game
## takes that clock away: a clock that is gone is not one that stands still.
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
	## Why it was cancelled while its fixture ran, before it began; "" when it was not.
	var cancelled: String = ""
	## True once the game took its clock away: the clock no longer says how far it came.
	var clock_lost: bool = false


var _host: Node = null
var _input: InputSimulator = null
var _trace: Trace = null
## Called with (category, message, data) for each log row.
var _log: Callable = Callable()
var _run: Run = null
## The schedule that is running its fixture and has not begun: it holds the place of the one
## schedule there may be. Null when none is.
var _starting: Run = null
## Schedule id -> its status, oldest first.
var _schedules: Dictionary = {}
## Every id a start was given, for as long as DevTools runs: an id names one schedule, also
## one that was cancelled before it began or whose status is no longer kept. A cancel that
## comes late and names it finds no other schedule under that name.
var _used_ids: Dictionary = {}


## `host` is a node inside the tree (the DevTools autoload).
func _init(host: Node, input: InputSimulator, trace: Trace, log_event: Callable) -> void:
	_host = host
	_input = input
	_trace = trace
	_log = log_event
	_trace.step_ended.connect(_on_step_ended)
	_trace.game_clock_lost.connect(_on_game_clock_lost)


## The schedule commands, by action name.
func handlers() -> Dictionary:
	return {
		DevCommand.INPUT_SCHEDULE: _cmd_schedule,
		DevCommand.INPUT_SCHEDULE_STATUS: _cmd_status,
		DevCommand.INPUT_SCHEDULE_CANCEL: _cmd_cancel,
	}


## Ends the running schedule as cancelled and releases every held action. One that is still
## running its fixture does not begin when that is done.
func cancel(reason: String) -> void:
	if _starting != null:
		_starting.cancelled = reason
		_starting = null
	if _run != null:
		_finish(STATUS_CANCELLED, "Schedule %s cancelled: %s" % [_run.id, reason])


func _cmd_schedule(args: Dictionary) -> Dictionary:
	var run: Run = Run.new()
	var problem: String = _busy()
	if problem.is_empty():
		problem = _parse(args, run)
	if problem.is_empty():
		problem = _take_id(args, run)
	if problem.is_empty() and not _trace.attach():
		problem = Trace.OUTSIDE_TREE
	if problem.is_empty():
		# The place is held from here on: the fixture may take frames, and a schedule that
		# began meanwhile would have the rest of this one's fixture run under it.
		_starting = run
		# Cancelled while a command ran: the place is free, and the rest of the fixture
		# would run under the schedule that took it.
		var let_go: Callable = func() -> bool: return not run.cancelled.is_empty()
		var fixture: Variant = args.get("fixture", [])
		problem = await _trace.begin_at_step_edge(fixture, run.fixture, let_go)
		if _starting == run:
			_starting = null
		if not run.cancelled.is_empty():
			# Cancelled, or DevTools stopped: what it would press nothing would release.
			problem = "The schedule was cancelled before it began: %s" % run.cancelled
		elif problem.is_empty() and Time.get_ticks_msec() >= run.deadline_msec:
			# The time it may take is counted from before the fixture: with none left, no
			# input is sent, and a short schedule does not pass on time it did not have.
			problem = "The schedule timed out before it began: setting up took the time it may take"
	if problem.is_empty():
		# The fixture may have taken the game's clock away with the scene that had it.
		problem = _trace.step_clock_error(run.clock)
	var first: Dictionary = {}
	if problem.is_empty():
		first = _trace.snapshot(run.capture)
		problem = str(first.get("error", ""))
	if not problem.is_empty():
		return DevCommand.reply(false, problem)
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


## Gives `run` its id: the one the client chose ("schedule_id": 8 to 32 hex digits), so that
## it can name the schedule in a cancel even when the reply to its start never arrived; else
## a new one. Returns "" or why the id cannot be taken.
func _take_id(args: Dictionary, run: Run) -> String:
	var chosen: String = str(args.get("schedule_id", ""))
	if chosen.is_empty():
		chosen = "%08x" % (randi() & 0xFFFFFFFF)
		while _used_ids.has(chosen):
			chosen = "%08x" % (randi() & 0xFFFFFFFF)
	elif chosen.length() < 8 or chosen.length() > 32 or not chosen.is_valid_hex_number():
		return "'schedule_id' is 8 to 32 hex digits"
	elif _used_ids.has(chosen):
		return "Schedule %s exists already: an id names one schedule" % chosen
	_used_ids[chosen] = true
	run.id = chosen
	return ""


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


## With "schedule_id", only that schedule is ended: a client that lost track of its own must
## not end the one another client started since, nor release what that one holds.
func _cmd_cancel(args: Dictionary) -> Dictionary:
	var only: String = str(args.get("schedule_id", ""))
	var current: Run = _run if _run != null else _starting
	if not only.is_empty() and (current == null or current.id != only):
		if not _schedules.has(only):
			return DevCommand.reply(false, "Unknown schedule: '%s'" % only)
		var ended: String = "Schedule %s is not running: nothing was cancelled" % only
		return DevCommand.reply(true, ended, _schedules[only])
	if _run == null:
		# One that is still running its fixture is not running yet, and never will.
		cancel("asked by a client")
		var released: Array[String] = _input.release_all()
		return DevCommand.reply(true, "No schedule is running", {"cleared_actions": released})
	var schedule_id: String = _run.id
	cancel("asked by a client")
	return DevCommand.reply(true, "Schedule %s cancelled" % schedule_id, _schedules[schedule_id])


## Why no schedule can start right now; "" when one can.
func _busy() -> String:
	if _starting != null:
		return "Schedule %s is starting: one at a time" % _starting.id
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


## The game took its clock away, or put another in its place: a schedule that counts its
## steps on it has nothing left to count, and waiting would not bring it back.
func _on_game_clock_lost() -> void:
	if _run == null or _run.clock != Trace.CLOCK_GAME:
		return
	var run: Run = _run
	run.clock_lost = true
	var at: String = "at tick %d of %d" % [run.done, run.last_tick]
	var failed: String = "Schedule %s failed: the game's clock was removed %s" % [run.id, at]
	_finish(InputSimulator.STATUS_FAILED, failed)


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
	# A clock that is gone says nothing: the steps that were done when the last one ended.
	var completed: int = run.done
	if not run.clock_lost:
		completed = _trace.clock_value(run.clock) - run.base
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
		"completed_ticks": completed,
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
