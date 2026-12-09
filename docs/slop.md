# Slop

Slop is what was made because it was the likeliest thing to make, not because this game
needed it: a stock palette, a menu that bobs, an emoji for an icon, a tagline that could sell
any game. Motion and assets in full: [feel.md](feel.md) (Limits) and [assets.md](assets.md).

## The rule

Everything that moves, flashes, glows, takes a colour or says something answers one of three:
- an event (or the player's input): the door opened, the move blocked;
- a state the player must notice now: low health, time running out, whose turn it is;
- a choice written down for this game (its fiction or reference), or the owner's words. A
  choice the agent made and did not write down does not count.

Name the answer; with none, cut it: `It looked too plain without it` is none. Dull is fixed
by a decision, a rule or what only this game has, not decoration ([critique.md](critique.md)).
In an `(undecided)` project ask the owner for names, look and copy; with no answer, take the
smallest reading and report it.

## Motion and sound

| Smell | Fix | Bad | Good |
|---|---|---|---|
| A cue with no event; UI that loops at rest or all game | Tie it to the event or state that starts it, or cut it. A state true all game (the clock runs) is none: take the stretch the player must notice | `save icon always spins`, `timer pulses all round` | `spins while saving`, `timer pulses in the last 15 s` |
| Every event gets every cue; one stock sound at one weight | Rank each cue by its event's weight; between events of like weight the more frequent is quieter, and the most frequent cue of the lightest weight is the quietest (UI is lighter than game events: [feel.md](feel.md#starting-numbers)). Keep every level in one table of cue to level (a `const` or one resource), loudest first | `shake and one click on every step`, `pickup as loud as game over` | `tick on move, shake and chord on win` |
| A fake wait: a splash timer or a loading bar that covers no work | Show progress only for work that runs | `3 s splash timer` | `title on the first frame` |

## UI, HUD and menus

| Smell | Fix | Bad | Good |
|---|---|---|---|
| A fake status badge; a developer readout | Show only a state the game has. A seed stays only when the owner made seeded runs a feature | `ONLINE` in a single-player game, `FPS 60` | `Keys 2 / 3` |
| An eyebrow | The heading as a plain word | `// STATUS`, `01 - SETTINGS`, `SYS://` | `Settings` |
| Cards: a rounded, bordered, shadowed StyleBoxFlat on every panel, panels nested, a grid of equal tiles | One frame where a group needs one; the main choice largest | `Panel` in `PanelContainer` in `Panel` | one framed group |
| A setting that does nothing; a title screen that could open any game | Ship only settings that change the game; show this game's place, pieces or rule | `Difficulty` with no effect, `logo over a gradient` | `the kitchen, one order up` |
| A tooltip that repeats its label; a disabled button that holds an instruction | The tooltip adds what the label lacks; the reason it is disabled sits beside it | `Save: Saves the game` | `Save: overwrites slot 2` |

## Look

| Smell | Fix | Bad | Good |
|---|---|---|---|
| A template palette: Tailwind indigo and violet, Flat UI, flatuicolors.com, Material, Bootstrap, synthwave | Colours from this game's reference, each a named constant with its role. A template colour nudged a few steps is still one: the critic checks it | `Color("6366f1")` | `const HULL_RUST := Color(...)` |
| No roles; the engine's default theme and font | One accent, for what the player can act on now or must notice. A menu's focus mark hides, or drops to a non-accent colour where the player keeps a place in it (a hand during the other side's turn), while the menu takes no pick at all (a reveal before its settle: [feel.md](feel.md#limits)). A theme and font chosen for this game | `accent on every border`, `focus ring while the menu takes no pick` | `accent on the card you can play`, `ring shown once a press will pick` |
| Gradient or aurora backgrounds, blur-behind (glass) panels, `TIME`-driven shimmer on static UI, particles on a HUD or menu layer | A flat colour or the game's own art behind still UI; particles answer an event | `GradientTexture2D` behind a menu | `the level, dimmed` |
| The post stack: bloom, vignette, aberration, grain, CRT | Each with a reason and a player scale; two at most without the owner's yes | `glow, vignette, grain` everywhere | `glow on live wires, scaled` |
| The stock indie look: cosy pastel on cream with a serif, neon synthwave, CRT with a pixel font | A reason that names the fiction, or a look taken from this game's reference | `CRT because retro` | `CRT: the game is a ship's console` |

Swapping one stock look for the next likeliest (oatmeal and terracotta, muted earth, editorial
serif, pixel font) is the same smell.

## Text the player reads

| Smell | Fix | Bad | Good |
|---|---|---|---|
| Marketing and lore phrases; formulas (`not just X, it's Y`, slogan fragments in a row); praise inflation | Name what the player does here, once; mark only the exceptional, in the game's voice | `Adventure awaits!`, `Amazing!` after every move | `Deliver all three parcels`, `Delivered in 9 moves` |
| Leaks: file paths, kit and tool names; identifiers as labels; filler and default text | The player's task, not how the game was built; the bound key; the final words | `Saved to user://save.cfg`, `move_left`, `Label`, `[Insert name]` | `Saved`, `Left (A)`, `Parcels left` |
| Emoji as icons: fonts often lack the glyph and show a box | A texture in the game's style, or a word | U+2728 on the win label | `a drawn spark` |
| Greetings for labels, stock fantasy names, BBCode effects on whole paragraphs | Headings are nouns, buttons verbs; names from the owner or the fiction | `Welcome, adventurer!`, `Eldoria` | `Options`, `[wave]` on one word |
| One quantity in two notations; a glyph that draws smaller than the numbers beside it (a one-glyph fraction such as U+00BD) | One notation for each quantity on every screen, at the size of its neighbours | `1:30` on the HUD, `90 s` in the summary | `1:30` in both |

## What an agent writes

- Docs: state what it does and what proves it, not `a robust, comprehensive tool`.
- A comment says why the code is so, not who asked: never `# as the owner asked`.
- A test name gives one behaviour, the situation and the outcome: not `test_works`.
- A commit message follows the project's format, with no emoji and no adjective of quality;
  the body says why. Read it before the commit: a pushed one is fixed only by a force-push.
- A report claims only what a command, a test count or an opened picture shows, and lists
  what was cut as unmotivated and what did not run.

## The gate

`uv run python tools/check_slop.py`, also the `slop` row of `pwsh ./tools/check.ps1`. It fails
only what a script can tell for certain, mostly in the game's data; the rest is the review's
(below). A finding is exit 1 and `<n> finding(s). Each rule and its fix: docs/slop.md`; a clean
run prints `slop: ok (N files, K marks)`.

| Rule | Fails on (samples; the full lists are in the script) | Read in |
|---|---|---|
| emoji | A pictograph, with or without U+FE0F: U+1F680, U+2728, U+2764 heart, U+2699 gear, U+26A0 warning, U+23F3 hourglass, U+2705, U+274C. Card suits, chess pieces, U+2713 and U+2714 check marks, music notes, rating stars, die faces, mahjong tiles, flag letters, arrows pass, also with U+FE0F after them | Every string and comment in a `.gd`, tests too; scene text, translations, `config/name` and `config/description` |
| filler | A whole stock name (`Label`, `Button2`, `New Label`, `My Game`, `New Game Project`); anywhere, `lorem ipsum`, `TODO`, `TBD`, a bracketed blank of two words or more (`[Insert name]`). `Untitled` passes | Scene text, translations, the window title |
| leak | `res://` and `user://` paths, `.tscn` and `.gd` names, words such as `GDScript`, `DevTools`, `sample game`. `Godot`, `seed`, `tick` pass | Scene text, translations, the window title |
| palette | A colour within one step per channel of a template palette (`tools/ci/slop_look.py`). Number colours on a 0.05 grid pass | `.gd`, `.tscn`, `.tres` outside the tests folder, themes included; not Gradient stops or 3D material colours |
| mark | A `slop-ok` mark whose reason is under three words | `.gd` |

- Scene text: the `text`, `tooltip_text`, `title` and item text in `.tscn` and `.tres`.
  Translations: `.po`, and a `.csv` imported as one. Not read: `addons/`, `tools/`.
- Marks: `# slop-ok: <reason>` in `.gd`, the reason naming the event, state or owner's decision.
  A mark after code covers its own line; a mark alone on its line covers the next line too.
  `uv run python tools/check_slop.py --marks` lists every mark used, so a reviewer sees them grow.
- Scenes, resources, translations and `project.godot` take no mark: only the owner's
  `slop_allowlist.txt` under `tools/ci/`, one `path | rule | reason` line each (AGENTS.md,
  Safety). Ask the owner; an entry with no finding left fails.
- A pass proves little. Text that code shows, Markdown, motion, effects, a nudged template colour
  and whether anything is motivated are not read. Moving text out of a scene to dodge the gate
  is a finding, and so is a mark that is untrue.

## The review

The gate cannot tell a motivated cue from a habit; a reader can. Before Done on a change a
player sees or reads, and on any change that adds text, a colour, a cue, a comment or a page:

1. Start a fresh, read-only reviewer: a subagent, not the author, whose reasons would anchor
   it. Give it this page; the whole change: `git diff <base>` (the commit the task started
   from: committed, staged and unstaged edits) and each new file that
   `git status --short --untracked-files=all` lists as `??` (without the flag a new folder is
   one line); the captures the runtime loop saved after the last edit; and the gate's output.
2. It reads every line the diff adds:
   - each string that can reach the screen, one built in code too (Text the player reads);
   - each colour, tween, particle, shader, light, sound and effect (The rule, Motion, Look);
   - comments, test names, docs and the report (What an agent writes).
3. It searches the whole project for what grows unseen: `set_loops(`, `TRANS_ELASTIC`,
   `TRANS_BOUNCE`, `add_trauma(`, `GradientTexture2D`, `glow_enabled`, `hint_screen_texture`,
   `shadow_size`, `corner_radius_`, `TIME` in a Control's shader, particles under a CanvasLayer
   of Controls, and each new mark (`--marks`).
4. It answers, each with a capture or a file and line:
   - For each thing that moves, flashes or glows: which event, state the player must notice
     now, or choice written down for this game answers it?
   - List the events by weight, with how often each fires, and their cues by intensity: does
     the order follow weight, with frequency breaking ties?
   - Cover the name: could this title screen, HUD, palette or font open another game?
   - Where or when does the accent show while the player can neither act nor needs to notice?
   - Read every visible string as the player: what would they lose without it? Is each
     quantity written one way, at the size of its neighbours?
   - A dull finding marked fixed: did the fix change a rule or level data, or only presentation?
   - Is each mark's reason true?
5. Each finding gives where, the smell, the answer missing and the fix. It is settled by the fix
   (captured again when it moves or resizes anything: no test sees what it covers) or by
   naming the answer; `It looks better` names none. The report lists each finding and what
   became of it. Rounds and the larger critics: [critique.md](critique.md).

## Checklist

- [ ] Every moving, flashing or glowing thing names its answer: an event (or the player's
  input), a state the player must notice now, or a choice written down for this game (its
  fiction or reference)?
- [ ] Cues ranked by weight, the more frequent the quieter among events of like weight, and the
  quietest for the most frequent cue of the lightest weight; nothing in a menu moving at rest,
  and no HUD loop running all game?
- [ ] One accent, colours named for roles, each full-screen effect with a reason and a scale?
- [ ] Every visible string final, literal and in the game's words?
- [ ] The slop gate passes, and the review ran on the diff with each finding settled?
- [ ] The report shows evidence and lists what was cut?
