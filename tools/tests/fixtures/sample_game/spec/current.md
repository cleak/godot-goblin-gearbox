# Lamps: phase P01

The rules of the sample game, as released. Each has an id. `spec/requirements.json` maps
every id to the tests that check it; `uv run python tools/verify.py plan --task
spec/current.md` shows what is still unmapped.

- P01-R01: A move takes the player one cell in the direction asked and counts as one move.
- P01-R02: The edge of the board blocks a move: the player stays, and the move is not
  counted.
- P01-R03: Interacting toggles the lamp under the player and no other lamp; away from a
  lamp it does nothing.
- P01-R04: The board is all lit when every lamp is lit, and not before.
- P01-R05: While the game is paused no move reaches the board.

A game of your own replaces this file with its released task, and the registry with its
own: [docs/verification.md](../docs/verification.md).
