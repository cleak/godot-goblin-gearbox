extends RefCounted
## Seeded property checks for a gdUnit4 suite: many generated action lists, one rule that
## must hold for each, and the shortest list found when it does not.
##
##     const PropertyCheck := preload("res://tools/verification/property_check.gd")
##
##     func test_<the rule that always holds>() -> void:
##         var check: PropertyCheck = PropertyCheck.new("<property>", 1)
##         assert_str(check.run(_any_action, _rule_holds)).is_empty()
##
##     func _any_action(rng: RandomNumberGenerator) -> Variant:
##         return rng.randi_range(0, 3)
##
##     func _rule_holds(actions: Array) -> String:
##         ...                                  # "" when the rule held, else what broke
##
## `run` makes `cases` lists of 1 to `max_actions` actions. Each case has a seed of its own,
## worked out from the property's id, the base seed and the case number, so one case can be
## made again without the ones before it. The base seed is DEFAULT_SEED unless the
## environment variable VERIFY_PROPERTY_SEED holds a whole number.
##
## The rule is called again for every list tried, so it must start from a fresh state each
## time and use no randomness of its own: give it what it needs through the actions.
##
## When a list breaks the rule, `run` looks for a shorter one that still does (it drops
## runs of actions, halving the run each round, MINIMIZE_TRIES tries at most) and returns
## one line with the seed, the case and that list as JSON. Bump `generator_version` when the
## generator changes: an old seed then no longer names the same lists.
##
## With VERIFY_PROPERTY_LOG_DIR set (tools/verify.py sets it) every `run` appends one JSON
## row to properties_<process id>.jsonl in that folder: tools/verification/properties.py
## reads them, and docs/verification-tools.md lists the fields.
##
## Preload it; it declares no class_name.

const SCHEMA_VERSION: int = 1
const DEFAULT_SEED: int = 20261129
const DEFAULT_CASES: int = 200
const DEFAULT_MAX_ACTIONS: int = 40
const MINIMIZE_TRIES: int = 400
const SEED_VARIABLE: String = "VERIFY_PROPERTY_SEED"
const LOG_VARIABLE: String = "VERIFY_PROPERTY_LOG_DIR"
const PASSED: String = "passed"
const FAILED: String = "failed"

var id: String = ""
var generator_version: int = 1
var cases: int = DEFAULT_CASES
var max_actions: int = DEFAULT_MAX_ACTIONS
var base_seed: int = DEFAULT_SEED
## What the last run did: the row that went to the log.
var last_run: Dictionary = {}


func _init(
	property_id: String,
	version: int,
	case_count: int = DEFAULT_CASES,
	longest: int = DEFAULT_MAX_ACTIONS
) -> void:
	assert(not property_id.is_empty(), "a property needs an id")
	assert(case_count > 0 and longest > 0, "a property needs cases and actions")
	id = property_id
	generator_version = version
	cases = case_count
	max_actions = longest
	var asked: String = OS.get_environment(SEED_VARIABLE)
	if asked.is_valid_int():
		base_seed = asked.to_int()


## The seed of case number `case` of the property `property_id` under the base seed `base`.
static func case_seed(property_id: String, base: int, case: int) -> int:
	return ("%s:%d:%d" % [property_id, base, case]).hash()


## The actions of case number `case`: `generate` is called with the case's generator once
## for each action and returns it (a value JSON can hold).
func actions_of(case: int, generate: Callable) -> Array:
	var rng: RandomNumberGenerator = RandomNumberGenerator.new()
	rng.seed = case_seed(id, base_seed, case)
	var actions: Array = []
	for _index: int in range(rng.randi_range(1, max_actions)):
		actions.append(generate.call(rng))
	return actions


## Checks every case. `holds` takes a list of actions and returns "" when the rule held for
## it, else what broke. Returns "" when it held for every case; else one line that says how
## to see it break again.
func run(generate: Callable, holds: Callable) -> String:
	var actions_run: int = 0
	for case: int in range(cases):
		var actions: Array = actions_of(case, generate)
		actions_run += actions.size()
		var broke: String = _verdict(holds, actions)
		if broke.is_empty():
			continue
		var shortest: Array = minimize(actions, holds)
		var message: String = _verdict(holds, shortest)
		_record(FAILED, actions_run, case, actions.size(), shortest, message)
		return (
			"property %s broke at case %d (seed %d, generator %d): %s. Shortest actions: %s"
			% [id, case, base_seed, generator_version, message, JSON.stringify(shortest)]
		)
	_record(PASSED, actions_run, -1, 0, [], "")
	return ""


## A list no longer than `actions` that still breaks the rule: runs of actions are dropped
## while the rule stays broken, the run halved each round.
func minimize(actions: Array, holds: Callable) -> Array:
	var shortest: Array = actions.duplicate()
	var tries: int = 0
	var chunk: int = maxi(1, shortest.size() >> 1)
	while chunk >= 1 and tries < MINIMIZE_TRIES:
		var start: int = 0
		while start < shortest.size() and tries < MINIMIZE_TRIES:
			var candidate: Array = shortest.slice(0, start) + shortest.slice(start + chunk)
			tries += 1
			if not candidate.is_empty() and not _verdict(holds, candidate).is_empty():
				shortest = candidate
			else:
				start += chunk
		if chunk == 1:
			break
		chunk = maxi(1, chunk >> 1)
	return shortest


## What `holds` says about `actions`: "" or the failure. A rule that returns anything but
## text is a broken rule, and says so.
func _verdict(holds: Callable, actions: Array) -> String:
	var said: Variant = holds.call(actions.duplicate(true))
	if said is String:
		var text: String = said
		return text
	return "the rule of property %s must return a String, got %s" % [id, type_string(typeof(said))]


func _record(
	outcome: String, actions_run: int, case: int, found_at: int, shortest: Array, failure: String
) -> void:
	last_run = {
		"schema_version": SCHEMA_VERSION,
		"id": id,
		"generator_version": generator_version,
		"seed": base_seed,
		"cases": cases,
		"max_actions": max_actions,
		"actions_run": actions_run,
		"outcome": outcome,
		"failing_case": case,
		"failing_actions": found_at,
		"minimized": shortest,
		"failure": failure,
		"engine": str(Engine.get_version_info()["string"]),
	}
	var folder: String = OS.get_environment(LOG_VARIABLE)
	if folder.is_empty():
		return
	var path: String = folder.path_join("properties_%d.jsonl" % OS.get_process_id())
	var mode: FileAccess.ModeFlags = FileAccess.READ_WRITE
	if not FileAccess.file_exists(path):
		mode = FileAccess.WRITE
	var file: FileAccess = FileAccess.open(path, mode)
	if file == null:
		push_error("property %s: cannot write its row to %s" % [id, path])
		return
	file.seek_end()
	file.store_line(JSON.stringify(last_run))
	file.close()
