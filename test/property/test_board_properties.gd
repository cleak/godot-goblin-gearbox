extends GdUnitTestSuite
## Board rules that must hold for any walk, not only the ones somebody thought of: seeded
## action lists from tools/verification/property_check.gd.

const PropertyCheck := preload("res://tools/verification/property_check.gd")

const SIZE: Vector2i = Vector2i(4, 3)
const START: Vector2i = Vector2i(1, 1)
const LAMPS: Array[Vector2i] = [Vector2i(0, 0), Vector2i(3, 2), Vector2i(1, 1)]
const STEPS: Array[Vector2i] = [Vector2i.LEFT, Vector2i.RIGHT, Vector2i.UP, Vector2i.DOWN]
## An action past the four steps: interact.
const TOGGLE: int = 4


func test_no_walk_leaves_the_board_or_miscounts() -> void:
	var check: PropertyCheck = PropertyCheck.new("board-walk", 1)
	assert_str(check.run(_any_action, _walk_keeps_the_rules)).is_empty()


## The shortest failing list is what a person reads: a rule that breaks at once must come
## back as one action, whatever the list that first broke it.
func test_a_broken_rule_comes_back_as_its_shortest_walk() -> void:
	var check: PropertyCheck = PropertyCheck.new("board-walk-control", 1, 60, 30)
	var said: String = check.run(_any_action, _nobody_may_toggle)
	assert_str(said).contains("property board-walk-control broke at case")
	assert_str(said).contains("Shortest actions: [4]")
	assert_that(check.last_run["minimized"]).is_equal([TOGGLE])
	assert_str(str(check.last_run["outcome"])).is_equal("failed")


func test_a_case_is_the_same_walk_every_time() -> void:
	var first: PropertyCheck = PropertyCheck.new("board-walk", 1)
	var again: PropertyCheck = PropertyCheck.new("board-walk", 1)
	assert_that(again.actions_of(7, _any_action)).is_equal(first.actions_of(7, _any_action))
	assert_that(first.actions_of(8, _any_action)).is_not_equal(first.actions_of(7, _any_action))
	# Another property, or another base seed, is another schedule.
	assert_int(PropertyCheck.case_seed("other", first.base_seed, 7)).is_not_equal(
		PropertyCheck.case_seed("board-walk", first.base_seed, 7)
	)


func _any_action(rng: RandomNumberGenerator) -> Variant:
	return rng.randi_range(0, TOGGLE)


## Replays `actions` on a fresh board beside a model that knows only the rules as released
## (spec/current.md): "" when the board agrees with it after every action.
func _walk_keeps_the_rules(actions: Array) -> String:
	var board: Board = Board.new(SIZE, START, LAMPS)
	var cell: Vector2i = START
	var moves: int = 0
	var lit: Dictionary[Vector2i, bool] = {}
	for index: int in range(actions.size()):
		var action: int = actions[index]
		if action == TOGGLE:
			var on_lamp: bool = LAMPS.has(cell)
			if board.toggle_lamp() != on_lamp:
				return "action %d: toggle at %s answered %s" % [index, cell, not on_lamp]
			if on_lamp:
				lit[cell] = not lit.get(cell, false)
		else:
			var target: Vector2i = cell + STEPS[action]
			var inside: bool = Rect2i(Vector2i.ZERO, SIZE).has_point(target)
			if board.move(STEPS[action]) != inside:
				return "action %d: move to %s answered %s" % [index, target, not inside]
			if inside:
				cell = target
				moves += 1
		if board.player != cell or not board.contains(board.player):
			return "action %d: the player is at %s, the rules say %s" % [index, board.player, cell]
		if board.moves != moves:
			return "action %d: %d moves counted, the rules say %d" % [index, board.moves, moves]
		if board.lit_count() != lit.values().count(true):
			return "action %d: %d lamps lit, the rules say otherwise" % [index, board.lit_count()]
	return ""


## A rule the board breaks on purpose: no walk may toggle. One toggle is the shortest proof.
func _nobody_may_toggle(actions: Array) -> String:
	return "a toggle" if actions.has(TOGGLE) else ""
