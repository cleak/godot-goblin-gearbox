# Feel

For anything the player sees or hears move: the twelve principles of animation (Thomas and
Johnston, *The Illusion of Life*), and juice.

Three rules for every player-visible change:

1. Apply the twelve principles wherever they apply: characters, props, camera, UI, effects.
2. Add juice, in code first: springs, curves, particles and sound before hand-keyed animation.
3. Every cue answers an event (or the player's input), a state the player must notice now (low
   health, time running out, whose turn it is), or a choice written down for this game (its
   fiction or reference). Name it; a cue with no answer is cut: [slop.md](slop.md).

## Limits

- Feel is presentation. It reads game state and never writes it: with every effect off, the
  rules, the saves and the tests give the same result.
- Its size follows the event's weight. Shake, hit-stop and a full-screen flash are for the
  rarest, heaviest events; a common event gets a small, local cue. One loud thing per moment.
- UI at rest is still. A Control moves for a focus, value or panel change, briefly; it loops
  only while a process is in flight, one input is awaited, or a state the player must notice
  now holds.
- It never blocks input for more than about 0.12 s, with one exception: a choice that opens
  while play keys may still be pressed (a results screen, a tally, a reward pick). It takes a
  pick only after a short settle ([Starting numbers](#starting-numbers)) from the moment it is
  whole. If it shows its content over time, the first press makes it whole and picks nothing.
  Its pace and the settle are game time, the same at every motion scale: they decide what a
  press does. Its focus starts on the choice a mashed key may take safely (continue, retry;
  never quit or spend). Where that choice is what a mashed key wants (a retry after a death) and
  it opens whole, the first press takes it; one still showing its content becomes whole on that
  press, as above.
- It uses its own random numbers, never the seeded generator the rules use.
- Every intensity has a scale the player can lower: motion, flash, shake, sound. With every
  scale at 0, each cue that carries information still shows: a shape, a number or a word, or a
  colour beside one of them. A scale's preview (a shake sample) is no stronger than its
  strongest use in play.
- With more than one player it is local: one player's hit-stop or shake never slows or moves
  another's game. Never change `Engine.time_scale` for it.
- Where the rules move on at once (the next round, the next card), a view that only reports the
  result holds it for its payoff, then follows. A view the player reads or acts on next shows
  the rules' content at once (which item sits where, the value to beat); where it also reports
  the result, the result plays over it as a stamp or pop-up. It may still move into place, and a
  press acts on the item drawn under the focus.
- Pause holds every beat in flight with the rules: each tween, timer, animation and process
  callback (`_process`, `_physics_process`) of a view of play ([In Godot](#in-godot)). The pause
  menu, and any view the player uses while paused, runs on.
- A UI panel, card, message or HUD pop-up never covers the next read: what the player must read
  or act on next (the new card, the focused control, the counter that just changed). One
  finished while it still slides in shows its result at its resting place. One that leaves heads
  where it goes (off-screen, a pile, a counter) on a path clear of the next read, and is gone
  within its beat.

## The twelve principles

| Principle | In a game |
|---|---|
| Squash and stretch | Scale about the feet, volume kept: x and z take `1 / sqrt(y)`. Hops, landings, hits, UI pops on a focus or value change |
| Anticipation | A wind-up before every attack, jump, throw and heavy swing. On an enemy it is also fairness: the player can read what is coming |
| Staging | One clear read per moment: light, silhouette or a highlight on what matters; quiet the rest |
| Straight ahead and pose to pose | Key poses are authored; springs and noise add life on top |
| Follow through and overlapping action | Damped springs on whatever hangs or trails: cloth, tails, hair, lanterns, weapons |
| Slow in and slow out | No linear tween for motion. Ease curves and springs |
| Arcs | Jumps, thrown things, drops, projectiles and pop-up numbers travel on arcs |
| Secondary action | Breathing, blinks, a glance at a threat, drifting dust, a flickering flame: on things in the world, not on the HUD or a menu, each answering a choice written down for this game (its fiction or reference) |
| Timing | Heavy is slow, light is snappy. Durations are data, tuned per thing |
| Exaggeration | Push hits, kills and rare rewards past realistic; the common stays small |
| Solid drawing | One light direction and one sense of volume across every view of a thing |
| Appeal | A silhouette that reads at the game's real zoom; one accent that carries personality |

## Starting numbers

Tune each one in play. They are where to begin, not a standard.

| Beat | Start with |
|---|---|
| Hit-stop | 50 to 60 ms on contact, about 120 ms on a critical hit. Freeze the two things involved, not the game, then let them catch up with the rules |
| Screen shake | Keep a `trauma` from 0 to 1 that decays by about 1.8 a second; shake by `trauma * trauma`. A hit taken adds 0.25, a kill 0.2, the heaviest slam 0.6. A small offset, at most 0.6 degrees of roll. Never for walking |
| Hit flash | White for 60 ms, the damage colour for 100 ms, a short knockback, a squash |
| Hop or step | Squash to y 0.82 for 40 ms, stretch to 1.12, the arc, land at 0.85, settle through 1.03 |
| Attack | Lean back 80 ms, strike 60 ms, hit-stop, ease out to rest in 150 ms |
| Death | Collapse with an ease in, then dissolve. Leave something behind where it is cheap |
| Pop-up number | Scale 0 to 1.4 to 1 in 120 ms, rise on an arc, fade after 0.5 s |
| Drop and pickup | Fall on an arc, bounce, squash; fly to the player on a curve |
| Alert mark | Scale 0 to 1.3 to 1 with a small wobble |
| Something placed or built | A snap on a spring, a squash on landing, a puff, a thud |
| Reveal settle | 0.35 s from a reveal being whole until a press picks |
| Sound | Every beat has one, as loud as the beat is heavy: UI quieter than game events. Vary its pitch by 5 to 10 percent |

## In Godot

A tween that eases: a `Tween` is linear until told otherwise, and linear is wrong for
motion. The node's origin is at its feet. Keep the tween and `kill()` it before the next
squash, or two will fight over `scale`:

```gdscript
## Squashes to `y`, widening by 1 / sqrt(y), then settles through 1.
func squash(node: Node2D, y: float = 0.82, seconds: float = 0.04) -> Tween:
	var tween: Tween = node.create_tween()
	tween.set_trans(Tween.TRANS_QUAD).set_ease(Tween.EASE_OUT)
	tween.tween_property(node, ^"scale", Vector2(1.0 / sqrt(y), y), seconds)
	var settle: PropertyTweener = tween.tween_property(node, ^"scale", Vector2.ONE, 0.22)
	settle.set_trans(Tween.TRANS_BACK)
	return tween
```

A damped spring for whatever follows something else. Call it once a frame with that frame's
`delta` and keep both numbers. Stiffness 180 with damping 14 overshoots once, by about 14
percent, and stays within 3 percent of the target from about 0.4 s on. It steps in pieces of at
most 1/240 s and counts at most 0.25 s of a frame. Stepped once a frame instead, this spring
diverges on frames over about 0.09 s, and a stiffer one sooner:

```gdscript
## Returns the new value in x and the new velocity in y. Any `delta` is safe.
static func spring_step(
	value: float,
	velocity: float,
	target: float,
	delta: float,
	stiffness: float = 180.0,
	damping: float = 14.0
) -> Vector2:
	var left: float = minf(delta, 0.25)
	while left > 0.0:
		var piece: float = minf(left, 1.0 / 240.0)
		var acceleration: float = stiffness * (target - value) - damping * velocity
		velocity += acceleration * piece
		value += velocity * piece
		left -= piece
	if not (is_finite(value) and is_finite(velocity)):
		return Vector2(target, 0.0)
	return Vector2(value, velocity)
```

Clamp a font size taken from motion to a fixed range: each size caches its glyphs, and a
runaway size slows the very frames that drive it.

Pause: `set_process(false)` stops a view's `_process` and nothing else: not
`_physics_process`, an `AnimationPlayer` or particles. `process_mode =
Node.PROCESS_MODE_DISABLED`, or `get_tree().paused` on a pausable node, also stops the children
that inherit its mode, their `Timer` nodes and the tweens they made with `create_tween()`. A
`get_tree().create_tween()` or `create_timer()` ignores `process_mode`, so neither stops for a
view's pause. The tween stops with `get_tree().paused`; the timer runs on unless made with
`process_always` (its second argument) false. So time a beat with a node's own `create_tween()`
(`tween_interval`, then `tween_callback`); where that node runs on while paused, `pause()` the
tween with the game, `play()` it on resume.

## Proving it

One screenshot holds one frame, and motion is several. A sequence takes the beats:

```json
{
  "steps": [
    {"type": "call", "action": "<your reset command>"},
    {"type": "screenshot", "filename": "hit_0_before.png"},
    {"type": "tap", "action": "<the action>"},
    {"type": "screenshot", "filename": "hit_1_windup.png"},
    {"type": "wait", "seconds": 0.14},
    {"type": "screenshot", "filename": "hit_2_contact.png"},
    {"type": "wait", "seconds": 0.5},
    {"type": "screenshot", "filename": "hit_3_settled.png"},
    {"type": "assert", "node": ".", "property": "<state the rules own>", "equals": 1}
  ]
}
```

- Time the waits to your own durations: `seconds` is game time. Capture 0.3 to 1.0 s after
  each event that sends something away or pops something up: it is still on screen then, over
  the next read or not.
- Open every picture and say what each one shows: [devtools.md](devtools.md).
- Keep each scale and each hold a plain property of a named node (`motion_scale`,
  `flash_scale`, `holding`): a sequence can assert it and a test can set a scale.
- Prove the first limit with a test: the same inputs with motion at 0 and at 1 leave the
  rules in the same state.
- Prove pause with a test, with no clock wait: start a beat, pause, and assert each view of play
  cannot advance, by the means it was paused (`can_process()` false under `process_mode` or a
  paused tree; `is_processing()` false after `set_process(false)`; a tween you `pause()`d not
  `is_running()`). Await a few frames and assert the beat's progress has not moved (a hold's
  time left, a tween's `get_total_elapsed_time()`); resume and assert it ends. Prove a reveal:
  an early press makes it whole and picks nothing; a press within the settle after it became
  whole by itself picks nothing; a press after the settle picks. A retry that opens whole picks
  on the first press.
- Test the spring from 0 at rest toward 1: one 0.25 s frame lands within 1e-6 of where fifteen
  1/60 s frames do; six 0.5 s frames at stiffness 420, damping 12, end within 0.001 of 1; a NaN
  velocity returns (1, 0).

## Checklist

- [ ] Which principles apply here, and is each one present?
- [ ] Anticipation before, follow-through after?
- [ ] Every impact answered, the response sized to its weight, the biggest kept for the rarest
  event?
- [ ] Every moving, flashing or glowing thing names what it answers: an event (or the player's
  input), a state the player must notice now, or a choice written down for this game (its
  fiction or reference); nothing on the HUD moves at rest? ([slop.md](slop.md))
- [ ] Every intensity behind a scale, and every cue readable with every scale at 0?
- [ ] Presentation only: state, saves and other players untouched?
- [ ] Pause holds every beat; where the rules move on at once, a result holds for its payoff;
  nothing covers the next read?
- [ ] The beats captured, opened and described?
