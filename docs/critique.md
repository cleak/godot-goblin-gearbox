# Critique

For judging the game, not the code: is it good, is it clear, is any of it dull. Critics that
never edit, evidence for every finding, and rounds that check the round before.

## The bar

A starting bar. The owner edits it.

- Final quality in what ships. No placeholders.
- Characters and places with personality: a shape has a reason, a world suggests a story.
- Substantive and its own. Never a generic time-waster.
- Nothing generic: no stock words, palette, title screen or effect stack another game could
  ship unchanged: [slop.md](slop.md).
- Feel on everything the player sees and hears, each cue answering an event (or the player's
  input), a state the player must notice now, or a choice written down for this game (its
  fiction or reference): [feel.md](feel.md).
- Proven: tests, and pictures someone opened. Never handed back broken.

Dull is a defect like any other: it gets a finding, evidence and a fix.
The fix is a decision, a rule or something only this game has. Decoration added to answer dull
(particles, glow, copy) is itself a finding.

## Rules for a critic

- Read-only. A critic runs the game and reads the project. Its report is its final message,
  not a file. It writes only the sequences and scripts that back it, under `artifacts/`.
- Every finding has: where (a screenshot, a seed and the keys pressed, a file and line), why
  it matters to this game, a number, and a concrete fix that names the file.
- No generic advice. No finding the critic did not verify.
- Severity: critical, high, medium, low. Ranked.
- Say what is strong and must be kept. The fixers need to know what not to break.
- A finding only the designer can settle is a question with two to four options, never a
  silent decision.
- Every new slop-ok mark is read and its reason checked:
  `uv run python tools/check_slop.py --marks`.

## Three critics

| Critic | Does | Reports |
|---|---|---|
| Visual: an exacting art director | Captures every level or area, at its brightest and darkest, in each mode, the HUD, the title; several seeds. Measures the pictures against the reference: medians of small blocks, luma, chroma; the slop pass: what each moving or glowing thing answers (an event or the player's input, a state the player must notice now, or a choice written down for this game: its fiction or reference), every use of the accent, the questions of the slop review in [slop.md](slop.md) | A verdict against the reference and against the last round; about a dozen issues, each with the picture, the reason and a fix with numbers |
| Play: a veteran player of the genre | Plays through the runtime loop. Tries to break it. Hunts for bugs, confusion and dull moments | Bugs with an exact repro (seed, keys, evidence); what could not be read; how it feels; what is dull, unfair or always the right choice, each with a proposal |
| Code: correctness only | Reads the seams: async, re-entrancy, restart, pause, saves. May run the tests, starts no windowed game | Findings from critical to low with file and line, a failure scenario and a fix. No style |

Run them side by side. Run more than one of a kind when the game is large.

## Is it dull?

Questions for the play critic. Each answer names the moment it saw.

- The first five minutes: what did I do, and what did I want to do next?
- Where did I wait with nothing to decide?
- Is one choice always right? Then the others are decoration.
- Does input that ignores the screen win: one key mashed, one direction held? Try it from each
  likely start (each place a cursor rests, each spawn or checkpoint), not only the first. With
  discrete picks, measure the rate by a headless `--script` over the game's own rules, on seeds
  drawn at random as play draws them and kept with the script so it reruns: 10,000 tries give it
  to within about a point, 19 times in 20. Its fix has a test that holds each start under a
  ceiling written down for this game.
- When was I last surprised? Ten minutes without is a finding.
- Did anything hurt me that I could not have seen coming?
- Could this moment sit unchanged in another game? What here is this game's own?
- Cover the name: could this title screen, HUD, palette or font open another game?
- What would I tell a friend about afterwards? Nothing is a finding.

## Design panels

For reviewing a design before it is built, split the lenses of Jesse Schell's *The Art of Game
Design: A Book of Lenses* across panels so that every lens has an owner:

| Panel | Owns the chapters on |
|---|---|
| Player experience | Experience, venue, the game, elements, theme, the player, the player's mind, motivation |
| Systems and balance | Mechanics, balance, puzzles |
| Feel, interface, aesthetics | Interface, interest curves, presence, aesthetics |
| World, story, atmosphere | Story, indirect control, worlds, characters, spaces |
| Other players | Other players, communities |
| Technology and production | The idea, iteration, team, documents, playtesting, technology, client, pitch, profit, transformation, responsibility, purpose |

A panel applies every lens it owns and lists the ones that gave no finding, with the reason.

## Rounds

Run a round after a batch of design decisions, after each playable milestone, and after a
playtest by people.

1. Write the brief: the game in a paragraph, the decisions since the last round, the rules
   above.
2. Start new critics side by side, each with the brief and its own role: none from the last
   round.
3. The lead merges the reports: one list, duplicates joined, ranked, committed. The next
   round reads it, and `artifacts/` is not kept. Accepted findings become tasks; questions
   go to the designer.
4. The lead gives a critic of the next round the last round's findings only after its new
   findings are in, in a second message; the critic then ends with a table of them: fixed,
   partial or regressed, each with evidence. A fix that went too far shows up here. A dull
   finding fixed only in presentation (tweens, particles, shaders, colours, copy) is partial.

## Scored rounds

When a round must give a grade that can be compared with the last one:

- Each critic picks a level for each item of a written rubric, from levels with an example
  for each. A script adds the levels up into the score. No model writes the final number.
- Critics grade blind: none sees another's report before its own is written.
- A verifier, also read-only, tries to refute the worst findings (critical and high) before
  they count. A finding it refutes is dropped, with the reason.
- Pin what is graded: the commit, and the commit it is compared with. A critic reads another
  commit with `git show <sha>:<path>`, never by switching the checkout others work in.
- Where agents build the game, a step an agent does from written instructions is a mechanism
  like a script: it is no finding that it is prose. A finding names how an agent that follows
  the instructions gets a wrong result.

## A brief

```text
You are a read-only critic: <role>. Do not edit the project. Write only sequences and
scripts, under <folder>. The game: <one paragraph>. The reference it aims at: <pictures or
games>. Decided since last round: <list>.
Rank at most fifteen new findings. Each has: severity, where, why it matters to this
game, a number, a concrete fix naming the file. Then what must be kept.
A finding only the designer can settle is a question with options.
When your findings are in, you will be given last round's: then give the status of each
(fixed, partial, regressed) with evidence.
Capture with: <the runtime loop lines>. Your session: <name>.
Stop only processes you started. Final message: the whole report.
```

## Findings as data

A report a person reads is prose. A finding somebody has to reach again, repair and check
off is also a row: one JSON file per critic that fits
`tools/verification/schemas/findings.schema.json`.

| Field | Holds |
|---|---|
| `reviewer`, `role`, `candidate` | Who looked, as which critic, at which commit and source digest |
| `inspected[]` | Each picture opened: its path, its SHA-256, and what was seen in it. A hash alone proves no look |
| `keep[]` | What is strong and must not break |
| `findings[].id`, `severity`, `title`, `why` | As above; `number` when one was measured |
| `findings[].requirement` | The released rule it is about; empty for a finding about feel |
| `findings[].reproduce` | `kind` (`sequence`, `schedule`, `trace`, `test`, `file`), `path`, `seed`, `checkpoint`, and the `steps` in words |
| `findings[].fix` | The concrete fix, naming the file |
| `findings[].status` | `open`, `fixed`, `partial`, `regressed`, `refuted`, or `question` |
| `findings[].repair` | Once fixed: the `commit`, the `test` that now fails without the fix, and what was `replayed` |

A critic stays read-only: it writes the file under `artifacts/`, and the lead commits the
merged list. The repair is the implementer's, and the same reproduction closes it:
[verification-roles.md](verification-roles.md#from-a-finding-to-its-repair).

## With the kit

- One `GODOT_AGENT_SESSION` per critic: its own mailbox and screenshot folder.
- One Godot at a time per critic; it quits its game when it is done.
- A sequence makes a finding repeatable: the steps that reach the moment, an assert, a
  screenshot. A tick schedule or a recorded trace does it for a moment that depends on the
  exact step. Commands and steps: [devtools.md](devtools.md).
- Two captures of one scene can be compared by number: [assets.md](assets.md).
