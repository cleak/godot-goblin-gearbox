# Godot Goblin Gearbox

A kit for Godot 4.7 projects built with coding agents: one command that checks everything,
and a way for the agent to drive the running game and look at it.

GDScript. Windows and Linux. PowerShell 7, Python 3.12 through uv. MIT. Install it into a
new project, or into one you have.

Two showcases, built by an agent with the kit and played through by a DevTools sequence
that asserts state and takes a screenshot at each beat. All of each is code: no imported
assets, synthesised sound, no HUD. They live on branches of their own. The kit itself holds
no game and installs none: an agent imitates what it finds in a project.

![Lanternworks, the 3D showcase: the floating island at night, the gearbox awake under the aurora](docs/images/showcase.png)

**Lanternworks** (3D), on the `showcase-3d` branch: a goblin tinker lights four lanterns on
a floating island while the sun goes down, and the last one wakes the gearbox; the camera
pulls back and circles the island under the aurora. Physically based materials from
generated noise maps, bounce light, screen-space reflections, volumetric fog.

![Lamplight Quay, the 2D showcase: the lighthouse wakes over the harbour town](docs/images/showcase_2d.png)

**Lamplight Quay** (2D), on the `showcase-2d` branch (which has the 3D one too): on a night
of rain the goblin walks the harbour quay lighting four lamps, and the last one wakes the
lighthouse. 2D lights with real-time shadows on normal-mapped brick and slate, rain that
shows only where light falls on it, HDR glow.

To play them, switch to that branch; its README gives the command for each:

```sh
git switch showcase-2d
```

In a project with the kit, after [Start](#start):

```sh
pwsh ./tools/check.ps1
uv run python tools/devtools.py input sequence <tests>/sequences/<name>.json
uv run python tools/devtools.py screenshot --filename <feature>_<state>.png
```

The last two need the game running: they play a sequence of inputs with its asserts and take
a screenshot. The first prints one row per gate (`Gate`, `Result`, `Seconds`, `Detail`), then
its verdict as the last line: `check: PASSED: ...` or `check: FAILED (<gates>): ...`. A gate
with nothing to check is `skipped`, with the reason, and is not a pass: a project with no
shader skips `shader-lint`, one with no main scene skips `scenes`.

A failure names the file, the line and the reason:

```text
typecheck      FAIL         4.6  exit 1: Type-check FAILED: 1 file(s) violate the strict GDScript warnings.

  FAIL  res://<script>.gd
        Parse Error: Variable "twice" has no static type. (Warning treated as error.) (res://<script>.gd:62)
```

## What you get

| | |
|---|---|
| **One check** | `tools/check.ps1`: format and lint, the engine's strict type check, uid, scene and shader lint, load every resource, instantiate every scene, test lint, a layering check, a check for emoji, generic text and template colours, gdUnit4. Last line `check: PASSED` or `check: FAILED`; a non-zero exit on any failure. |
| **A verdict with its evidence** | `tools/verify.py run --full`: the check, and what stands behind it. Each released rule mapped to its tests, every test run, each new test red on the parent revision first, controlled mutants and seeded properties, a scenario played in a rendered game, and a list of the gate settings and instruction files the change touched. One report tied to the commit and to the SHA-256 of every input file. What it cannot measure it reports as unsupported ([docs/verification.md](docs/verification.md)). |
| **Eyes and hands** | The `DevTools` autoload and `tools/devtools.py`: screenshot, scene tree, node state, performance, input, sequences with asserts, inputs on named simulation steps, record and replay, your own commands. Plain files and a CLI: no server to run. |
| **Fast tests** | `tools/test_shards.py`: gdUnit4 in parallel processes, by default only the suites your diff can affect. A machine-wide slot pool lets several agents share one machine. |
| **Strict GDScript** | Untyped declarations, unsafe access, integer division, shadowing and unused code are errors, in the editor and from `tools/typecheck.ps1`. |
| **Agent instructions** | `AGENTS.md`, about 180 lines: your project on top, the kit's workflow, commands and verified traps below. The project sections start as blanks marked `(undecided)`: until you fill them, agents are told to ask you before they invent a design. `CLAUDE.md` imports it. A lint keeps it short and its paths real. |
| **A quality bar** | Starting rules for how the game moves and what may ship: the twelve principles of animation and juice ([docs/feel.md](docs/feel.md)), making and reviewing assets ([docs/assets.md](docs/assets.md)), read-only critics who hunt for what is broken, unclear or dull ([docs/critique.md](docs/critique.md)), what makes a game look and read generic, with a gate for what a script can tell and a review by a fresh agent for the rest ([docs/slop.md](docs/slop.md)), screens driven by the `ui_*` actions and captured in each state, with what no tool checks reported ([docs/ui.md](docs/ui.md)). |
| **An installer** | `install.ps1` makes a new, empty Godot project with the kit in it, or puts the kit into a project you have. The same command updates the kit later. It never overwrites a file of yours. |
| **Setup** | `tools/setup.ps1 -InstallGodot` fetches the pinned Godot and checks its SHA-512. gdUnit4 is vendored. `tools/doctor.ps1` names what is missing and the command that fixes it. |
| **CI** | `.github/workflows/ci.yml` runs the same check on Ubuntu and Windows. |

## Start

| Needs | Windows | Linux |
|---|---|---|
| PowerShell 7 | 7.0 or newer: `winget install Microsoft.PowerShell` | 7.2 or newer: [install](https://learn.microsoft.com/powershell/scripting/install/installing-powershell-on-linux) |
| [uv](https://docs.astral.sh/uv/) | `winget install astral-sh.uv` | [install](https://docs.astral.sh/uv/getting-started/installation/) |
| git | `winget install Git.Git` | `apt install git`, `dnf install git` |

Godot and Python come through the setup command. Every command of the kit starts with `pwsh`
or `uv`: type it the same in pwsh and in bash.

- macOS, not run: [docs/platforms.md](docs/platforms.md#prerequisites).
- Linux without a display (ssh, a container)? The check needs none. The game runs under
  Xvfb: [the packages](docs/platforms.md#prerequisites).
- Downloaded as a zip on Windows? Windows blocks the scripts until you run, in pwsh in that
  folder, `Get-ChildItem -Recurse -Filter *.ps1 | Unblock-File`. A git clone needs nothing.

Clone the kit. It is not your project: the installer puts it into one. From the kit's folder:

```sh
pwsh ./install.ps1
```

It asks which of the two below you want, then for the folder, and for a title when the
project is new. Where nobody can answer (input redirected, as in an agent's shell) it prints
the two forms and exits 1: name the mode there. `-DryRun` prints the plan and writes nothing.

**A new project.** Name a folder that is not there yet, or an empty one. A repository you
just made and cloned will do:

```sh
pwsh ./install.ps1 -New ../my-game -Title "<Title>"
```

It makes the folder and an empty Godot 4.7 project in it: a minimal `project.godot` and an
icon, no scene, no script, no input action. Without `-Title` the game has the folder's name.
The kit is installed into it with the strict type check on. `git init` runs on `main`, with
no commit, when git is found and the folder is not inside a repository. Then, in the project:

```sh
pwsh ./tools/setup.ps1 -InstallGodot
pwsh ./tools/check.ps1
```

Fill in the sections of `AGENTS.md` marked `(undecided)`
([guide](docs/customizing-agents-md.md)), then make the first commit.

**An existing project**, on Godot 4.7. Commit it first: without git there is no undo.

```sh
pwsh ./install.ps1 -Target ../my-game -DryRun
pwsh ./install.ps1 -Target ../my-game
```

Then, in your project:

```sh
pwsh ./tools/setup.ps1 -InstallGodot
pwsh ./tools/check.ps1
```

The first check reports what your code does not pass yet, each finding with its fix.
`pwsh ./tools/check.ps1 -Fix` formats your scripts. The strict type gate starts off;
`-StrictWarnings` turns it on.

**Both ways.** The installer copies `tools/` and `addons/agent_devtools/`, adds gdUnit4 when
the project has none, and edits `project.godot` as text: the `DevTools` autoload, the two
editor plugins, `devtools/allow_mutation=false`. Where the project has no such file it writes
starter files: `kit.json`, `AGENTS.md`, `CLAUDE.md`, `docs/`, lint and Python config, a CI
workflow. It never overwrites a file of yours: an `AGENTS.md` you have is kept, and the kit's
lands beside it as `AGENTS.kit.md`. A run that is killed leaves every file whole; run it
again and it finishes. Every rule, note and refusal of the installer:
[docs/tools.md](docs/tools.md#installps1).

## The loop

While working. `-Changed`: the gates, and tests for the suites the diff can affect. `-Fix`:
format in place, then check.

```sh
pwsh ./tools/check.ps1 -Changed
pwsh ./tools/check.ps1 -Fix
pwsh ./tools/lint_gdscript.ps1 -Path <file or folder>
pwsh ./tools/typecheck.ps1 -Path <file or folder>
uv run python tools/test_shards.py <tests>/unit/test_<name>.gd
```

`<tests>` is `tests.root` in `kit.json`: `test` unless you changed it.

The editor: `pwsh ./tools/godot.ps1 -e`.

Seeing and driving the game. Start it in the background under a name of your own, one per
running game. Windows, in pwsh:

```powershell
$env:GODOT_AGENT_SESSION = "agent-1"
Start-Process pwsh "-NoProfile -File tools/godot.ps1"
```

Linux, in bash (macOS: the same lines, not run). Without a display, put `xvfb-run -a` in
front of `pwsh`:

```bash
export GODOT_AGENT_SESSION=agent-1
mkdir -p artifacts
pwsh ./tools/godot.ps1 > artifacts/game.log 2>&1 < /dev/null &
```

Then, on every system:

```sh
uv run python tools/devtools.py wait
uv run python tools/devtools.py input sequence <tests>/sequences/<name>.json
uv run python tools/devtools.py screenshot --filename <feature>_<state>.png
uv run python tools/devtools.py performance
uv run python tools/devtools.py input clear
uv run python tools/devtools.py quit
```

`screenshot` prints the path of the file it wrote. A game that does not quit, and the launch
in pwsh on Linux: [docs/devtools.md](docs/devtools.md).

A sequence is JSON steps: press, release, tap, hold, wait, assert, screenshot, clear, call
([fields](docs/devtools.md#sequences)). Its shape, with your game's names in the angle
brackets:

```json
{
  "steps": [
    {"type": "call", "action": "<your reset command>"},
    {"type": "tap", "action": "<action>"},
    {"type": "assert", "node": "<node>", "property": "<property>", "equals": 1},
    {"type": "screenshot", "filename": "<feature>_<state>.png"}
  ]
}
```

A failed assert exits 1 with one line. From a three-step sequence:
`Failed: Sequence a5164a2d failed at step 1 of 3 (counted from 0): Assertion failed: <node>:<property> is 0, expected 5`.

Reference: [docs/tools.md](docs/tools.md), [docs/devtools.md](docs/devtools.md),
[docs/gotchas.md](docs/gotchas.md), [docs/platforms.md](docs/platforms.md).

## Make it yours

In your project, new or not:

- [ ] Fill in the sections of `AGENTS.md` marked `(undecided)`; read the ones marked
      `(default)`. Guide: [docs/customizing-agents-md.md](docs/customizing-agents-md.md).
- [ ] The game's name: a new project has the `-Title` you gave. To change it, or to add a
      one-line description: `pwsh ./tools/new_game.ps1 -Title "<Title>" -Blurb "One line about it."`
- [ ] Set `kit.json`, the one configuration file: folders that are not your code, where tests
      live, the Godot pin. No folder layout is assumed. [Keys](docs/tools.md#kitjson).
- [ ] The layer check reads `tools/ci/architecture_modules.json`. A new project has one, with
      the kit's default layers: make it match your folders, or delete it. A project you
      installed the kit into has none, and the check is off until you write one:
      [docs/architecture.md](docs/architecture.md).
- [ ] CI runs on two systems. Building for one? Delete the other from `matrix.os` in
      `.github/workflows/ci.yml`.
- [ ] The game's licence is yours to choose. The kit's notice stays in `tools/LICENSE` and
      `addons/agent_devtools/LICENSE`.
- [ ] Leave the pages in `docs/` as shipped, except `docs/provenance.md`, which is yours: an
      upgrade keeps them current only while you have not changed them.

## Update and remove

Pull your clone of the kit, then run its installer on your project again, `-DryRun` first:

```sh
pwsh ./install.ps1 -Target ../my-game -DryRun
pwsh ./install.ps1 -Target ../my-game
```

Kit files are updated; one you edited is a conflict, and nothing is written. Starter files
you left alone are updated, the ones you changed are kept. `AGENTS.md` and `kit.json` are
never touched. `tools/kit_manifest.json` is how the installer tells its files from yours:
commit it. A game that began as a copy of the kit's repository, as games did up to kit 0.2,
has the kit's files and no manifest: it takes
[one more step](docs/customizing-agents-md.md#kit-updates-and-agentskitmd) before its first
update.

There is no uninstaller. If the install is one commit, revert it. Otherwise the manifest
lists what to undo: [docs/tools.md](docs/tools.md#removing-the-kit).

## Compatibility

| | |
|---|---|
| Godot 4.7, standard build (4.7.2 pinned) | Yes. Everything is run on it |
| Godot 4.6 and older | No. The tools refuse a Godot that is not 4.7 |
| C#, the Mono build | No. The tools skip a Mono build and check no C# |
| Windows 11 x86_64, PowerShell 7.0 or newer | Yes. Everything is run on it, under PowerShell 7.6 |
| Linux x86_64, PowerShell 7.2 or newer | Yes. Everything is run on Ubuntu 24.04 under PowerShell 7.6, the game under Xvfb |
| Linux arm64, macOS | Written and unit-tested, never run: [docs/platforms.md](docs/platforms.md) |
| Windows 10 | Untested |
| gdUnit4 | 6.2.2, vendored unmodified, pinned by hash |
| gdtoolkit (gdlint, gdformat) | 4.5.0 |

## Works with

Any agent that reads `AGENTS.md` and can run a shell command: Codex, Cursor, Claude Code and
others. `.github/copilot-instructions.md` points GitHub Copilot at it.

Extras for Claude Code: `tools/mcp/server.py` offers the DevTools commands as MCP tools
(optional: copy `tools/mcp/.mcp.json.example` to `.mcp.json`); `.claude/settings.json`
pre-approves the kit's check and DevTools commands, so they run your project's scripts and
tests without a prompt.

## Safety

- `DevTools` runs in debug builds and does nothing in a release build.
- It takes commands from files in the game's user data folder. There is no authentication:
  anything that can write to that folder can drive a running debug game. Do not hand a debug
  build with the addon to people you do not trust.
- `set-state` and `run-method` are refused until `devtools/allow_mutation=true` is set in
  `project.godot`. It ships `false`. With it `true`, whoever can write that folder can call
  any method of any node.
- The Godot download is refused when its SHA-512 does not match `kit.json`. A Godot found
  another way (`GODOT_BIN`, `godot.search_roots`, `PATH`) is run as it is.
- Exporting: put `addons/gdUnit4/*, test/*, tools/*, kit.json` in the preset's exclude filter,
  or the build ships them. `addons/agent_devtools` stays: `project.godot` names its autoload.
- Found a hole? [SECURITY.md](SECURITY.md).

## Limits

- A green check does not show that the game looks right. Someone has to open the screenshot.
- The shader lint parses and type-checks. It does not compile for a GPU.
- The kit checks and drives a game. It does not author scenes in the editor.
- Never run: macOS, Linux arm64, a Linux desktop session (a window manager, a GPU). Wayland
  without X11 failed on two headless compositors: put `xvfb-run -a` in front.
- The kit's own tests are not installed into a project. In the kit's repository a full check
  with them took 17 minutes on GitHub's hosted Windows runner.

## License

MIT: [LICENSE](LICENSE). gdUnit4 is MIT, by Mike Schulze: [THIRD_PARTY.md](THIRD_PARTY.md).
Changes: [CONTRIBUTING.md](CONTRIBUTING.md).
