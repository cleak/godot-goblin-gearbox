# UI

A screen is a set of Controls the player reads or drives: the title, a menu, settings, pause,
results, a shop, the HUD. A menu is a screen that takes focus; the HUD is not one. What a screen
says and how it looks: [slop.md](slop.md). How it moves: [feel.md](feel.md).

A new screen: read this whole page. An edit to one: match the screen around it, change nothing
else, then run the check the edit can break: a longer label,
[Text that clips](#check-it-in-use); a moved or resized control,
[Against the old screen](#check-it-in-use).

## Start from the task

- Write one line: who opens the screen, at what moment, and what they came to read or do
  (`between waves, to pick one of three upgrades before the next wave`). That line decides
  what is largest and what comes first.
- A word in the request such as `polished` or `clean` becomes one decision that line can test
  (`each upgrade's cost readable without moving focus`). None found: ask the owner.
- Lay it out with the game's real content, never `Item 1`.
- Start from the nearest screen the game already has: its `Theme`, its button scene, its verbs
  and its key hints. A second font or a second kind of button needs a reason
  ([slop.md](slop.md#the-rule)).
- No screen yet: one `Theme` for the whole game, made first. An edit to one control of a
  game with no `Theme` sets an override on that control and reports it.
- A screen whose layout nobody has decided: write two arrangements that differ in grouping,
  order or the path keys take, each with what it makes easy. The first idea is the likeliest
  one, not the best. The owner picks; with no answer, build the one that serves the screen's
  line and report both.

## Lay it out

| The content | Its layout |
|---|---|
| What the player came for | The most space and the strongest contrast. On the HUD that is the play area: the HUD keeps to the edges |
| Things the player compares (a shop, upgrades, a loadout) | One row each, each stat in its own column, the same column in every row |
| Things in order (a log, turns, steps) | A list, in that order |
| A long list the player works through | The focused item's detail beside the list, so the place in it is kept |

The selection (the equipped item, the open tab) has a mark of its own, not the accent, and
keeps it when focus moves off.

## Keys and a pad

Which inputs and window sizes the game supports is a Fixed decision in `AGENTS.md`. None
written: ask the owner, and their answer goes there. A pad for a menu means a pad for the way
to it: bind the game's own actions too.

Godot moves focus with `ui_up`, `ui_down`, `ui_left` and `ui_right`: by default the arrow keys,
a pad's D-pad and its left stick. A focused button takes `ui_accept`: Enter or Space. Escape is
`ui_cancel`, which does nothing until the game handles it. `ui_accept` and `ui_cancel` have no
pad button by default. A game played with a pad binds them to pad buttons and keeps the keys:

```sh
pwsh ./tools/godot.ps1 --headless --script res://tools/add_input_action.gd --user-args ui_accept --joy-button a
pwsh ./tools/godot.ps1 --headless --script res://tools/add_input_action.gd --user-args ui_cancel --joy-button b
```

| Rule | In Godot | Bad | Good |
|---|---|---|---|
| A menu opens with focus on the control a mashed key may take safely; one that opens by itself during play takes picks only after [its settle](#a-menu-that-opens-during-play) | `grab_focus.call_deferred()` on that control | pause opens; Down does nothing | pause opens on `Resume` |
| Every control is reached and left by the `ui_*` actions alone | Set `focus_mode` to all on each control the player uses: a plain `Control` starts at none. A slider keeps the two directions along its own axis, so it lies across the list: an `HSlider` in a column, a `VSlider` in a row | the `Sound` slider reached only by the mouse | Down from `Music` lands on `Sound`; Left and Right move it |
| Focus moves to the control drawn in that direction | Godot takes the nearest control on that side. Set `focus_neighbor_*` where it guesses wrong | Right from `Buy` drops to the row below | Right from `Buy` lands on `Equip` beside it |
| A one-row or one-column list wraps at both ends | Godot does not wrap. A column: the first item's `focus_neighbor_top` is the last item, and the last item's `focus_neighbor_bottom` the first. A row: the same with `focus_neighbor_left` and `focus_neighbor_right` | Down on `Back` stays there | Down on `Back` goes to `Music` |
| `ui_cancel` backs out | The menu handles it in `_unhandled_input`: a submenu goes back one, pause resumes, any other menu ignores it | Esc works in Settings, not in Credits | Esc backs out of every submenu |
| A control that captures input says how to leave it | Rebinding treats `ui_cancel` as cancel. A `LineEdit` being edited keeps the arrows and the first Escape: its hint names the key that leaves it | Esc becomes the new key | `Press a key. Esc: cancel` |
| Focus shows on what a press would pick | The `focus` StyleBox of each control type in the game's `Theme`. A slider has none: set its `grabber_highlight` and `grabber_area_highlight`, which hover shares. While the menu takes no pick, the mark hides; where the player keeps a place in it (a hand during the other side's turn), it turns non-accent | `StyleBoxEmpty` for focus | a ring in the accent |

A key bound to both a play action and a `ui_*` action (often an arrow, Space or Escape) fires
both. Make it act only as the `ui_*` action while a menu is open: code that polls play
actions checks that no menu is open, since `set_input_as_handled()` stops event handlers but not
`Input.is_action_just_pressed()`. A key on both `pause` and `ui_cancel` acts once a press:
handle both as events and mark each handled (`get_viewport().set_input_as_handled()`); a polled
`pause` reopens the menu `ui_cancel` just closed.

## A menu that opens during play

A results screen, a tally or a reward pick can open by itself while play keys are still held.
A menu the player opens with a key, such as pause, takes picks at once. One that opens by
itself:

- takes a pick only after a short settle ([feel.md](feel.md#starting-numbers)), counted from the
  moment it is whole;
- while it is still revealing its content (a tally counting up), becomes whole on the first
  press and picks nothing;
- keeps its pace and its settle in game time, the same at every motion scale: they decide what
  a press does;
- starts focus on the choice a mashed key may take safely: continue or retry, never quit or
  spend.

Where that choice is what a mashed key wants (a retry after a death) and the menu opens whole,
the first press takes it.

Its test, in gdUnit4 or a tick schedule ([devtools.md](devtools.md#steps-snapshots-traces)) on
a clock that runs while the menu is open: an early press makes it whole and picks nothing; a
press within the settle after it became whole by itself picks nothing; a press after the settle
picks. A retry that opens whole picks on the first press.

## States

Build and capture each state that can happen. Name the rest in the report, with why they
cannot.

| State | Shows | Bad | Good |
|---|---|---|---|
| No data yet | A mark for none, never a zero that reads as a result | `Best 0:00` before the first run | `Best --` |
| Empty | What fills it, and the control that does it when this screen has one | an empty box | `No upgrades yet. Clear a wave to earn one` |
| Longest and fullest | The whole text and every item: nothing clips, overlaps or wraps inside a word | `Lanternkeeper Supr` | the name whole, or wrapped at a space |
| Unavailable | The reason beside it, in words ([slop.md](slop.md#ui-hud-and-menus)) | a grey `Buy` | `Buy` beside `Need 2 more coins` |
| Working | Progress only for work that spans frames ([slop.md](slop.md#motion-and-sound)) | `Saving` on a save that returns within the frame | `Loading level 3` while a threaded load runs |
| Failed | What failed, in the player's words, and an action that recovers. The action works | `Error 3` | `Save failed. Save again` |
| Done | Success only once the work reports it | `Saved` before the write returned | `Saved` after it returned `OK` |
| Pad lost, where a pad is supported | Play pauses and says which pad; the keys still drive the menu | play runs on without the player | `Pad 1 disconnected` over the pause menu |

## Check it in use

For a menu, with the runtime loop ([devtools.md](devtools.md#sequences)). List each sequence
under its requirement's `scenarios` ([verification.md](verification.md#the-registry)), so
`verify.py run --full` plays it. A sequence that quits the game is not listed (below):

| Check | How |
|---|---|
| Reach it as the player does | One sequence: the reset `call`, then only `tap`, `wait` and `assert` steps to the menu. Wait out a settle with a `wait` whose `until` reads a property the menu sets once a press will pick. A `call` that opens it proves no path |
| Drive it by keys | `tap` steps of `ui_down`, `ui_accept`, `ui_cancel`; after each, an `assert` on `focused_id` and on what the tap changed. The menu sets `focused_id` from `get_viewport().gui_focus_changed`, an explicit id per control: `gui_get_focus_owner()` is a method, and an `assert` reads only properties |
| Each state | A command of the game's own sets it up ([devtools.md](devtools.md#your-own-commands)), then a `screenshot`. Failed: tap the recovery, then assert the state it restores |
| A button that quits | Its test swaps the quit for a `Callable` the test owns. In the runtime loop it is the last tap and stands in for `devtools.py quit`: the pid `wait` printed is gone. The runtime gate fails a game that ends by itself, so do not list that sequence under `scenarios` |
| Text that clips | A gdUnit4 test with the longest text, one frame later. A `Label` that clips (`clip_text`, a `text_overrun_behavior`) on one line: `text_fits()` below. One that wraps: `get_visible_line_count() == get_line_count()`. One that does not clip grows: its rect lies inside its panel's |
| Contrast of text on a flat colour | A gdUnit4 test of the two named colours: WCAG 2.2's contrast ratio, at least 4.5:1. Text on art is not measured: report it |
| A key, a rebind, a pad | A gdUnit4 test sends the event: `Input.parse_input_event()` with an `InputEventKey` or an `InputEventJoypadButton`. A sequence sends actions only, which a `LineEdit` ignores. A real pad in hand: report it as not checked |
| Each window size | One launch per size the Fixed decisions name: `pwsh ./tools/godot.ps1 --resolution <W>x<H>`. `screenshot` prints the size it got |
| Against the old screen and its neighbours | A capture before the edit, one after, at one window size: `tools/visual_diff/compare.py` ([assets.md](assets.md#with-the-kit)). Where it has them, the screens before and after it on the player's path, side by side. Leave an approved baseline under `<tests>/baselines/` as it is; name a changed one in the report |

Open each capture and say where focus is, what is cut off and whether the selection still shows.

A one-line `Label` fits when its text, as drawn and in the font and size it draws with, fits
inside its `normal` StyleBox. A translated label: test each locale's text for it, set as its
`text` with `auto_translate_mode` disabled; the longest by count is not always the widest.

```gdscript
## Returns true when a one-line Label's text fits inside it.
static func text_fits(label: Label) -> bool:
	var shown: String = label.text
	if label.uppercase:
		shown = TextServerManager.get_primary_interface().string_to_upper(shown, label.language)
	var settings: LabelSettings = label.label_settings
	var font: Font = label.get_theme_font("font")
	var font_size: int = label.get_theme_font_size("font_size")
	if settings:
		font_size = settings.font_size
		if settings.font:
			font = settings.font
	var room: float = label.size.x - label.get_theme_stylebox("normal").get_minimum_size().x
	return font.get_string_size(shown, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x <= room
```

## Checklist

- [ ] The screen's line written: who, when, what for. Is the largest thing on it that?
- [ ] Nothing covers what the player reads or acts on next ([feel.md](feel.md#limits))?
- [ ] Built from the nearest screen's theme, button scene, verbs and key hints?
- [ ] Each rule of [Keys and a pad](#keys-and-a-pad) holds; a menu that opens by itself during
  play takes picks only after its settle?
- [ ] While a menu is open, does a shared key act only as its `ui_*` action, proved with an
  `InputEventKey`?
- [ ] Each state that can happen built and captured; the rest named in the report?
- [ ] Reached by `tap` steps after the reset; `focused_id` asserted; each capture opened and
  described?
- [ ] What was not checked (text on art, a real pad, a size not launched) listed in the report?
