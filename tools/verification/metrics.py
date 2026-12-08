"""Measured risk: cyclomatic complexity now; coverage and CRAP when a route qualifies.

What is measured, and what is not (docs/verification-tools.md keeps the full table):

- Complexity: `gdradon cc`, which ships with the pinned gdtoolkit. It turns GDScript
  into Python and counts with radon, and says "Cannot process file" for syntax it does
  not know (typed dictionaries, for one). Such a file is listed as unmeasured, never as
  simple: a gate with an unmeasured file in scope is "unsupported", not "pass".
- Line and branch coverage: no route is qualified for the pinned Godot and gdUnit4, and
  nothing here measures it. The gate is "unsupported" whatever the profile says; the
  profile's "coverage" only words the reason the gate reports.
- CRAP: `crap` is the formula. It needs a per-function coverage fraction, so with no
  coverage it is "unsupported" too: never 0, never worked out from a number that was
  not measured.

gdlint passing says nothing about any of these.
"""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from verification import runner

MEASURE_SECONDS = 300
PROGRAM = "gdradon"
# "    F 7:0 _init - A (3)", "    M 12:4 Inner.method - A (1)". The line is of the Python
# the tool made, not of the script: not reported.
FUNCTION_ROW = re.compile(r"^\s+[FM]\s+\d+:\d+\s+(\S+)\s+-\s+[A-F]\s+\((\d+)\)\s*$")
UNREADABLE = re.compile(r"^Cannot process file '(.+?)' due to exception: (.*)$")


@dataclass
class Complexity:
    """Cyclomatic complexity by file and function, and the files that gave none."""

    measured: dict[str, dict[str, int]] = field(default_factory=dict)
    unmeasured: dict[str, str] = field(default_factory=dict)

    def over(self, limit: int) -> list[str]:
        """ "<file>::<function> (<n>)" for every function above `limit`, worst first."""
        rows = [
            (value, f"{path}::{name} ({value})")
            for path, functions in self.measured.items()
            for name, value in functions.items()
            if value > limit
        ]
        return [text for _, text in sorted(rows, key=lambda row: (-row[0], row[1]))]


def program() -> str:
    """gdradon as this Python environment has it; "" when it does not."""
    beside = Path(sys.executable).parent / (PROGRAM + (".exe" if sys.platform == "win32" else ""))
    return str(beside) if beside.is_file() else runner.find_program(PROGRAM)


def parse(output: str, files: list[str]) -> Complexity:
    """What `gdradon cc` printed for `files`. A file it printed nothing for has no
    function, or was not read: it counts as unmeasured unless it has no `func` at all,
    which the caller decides."""
    found = Complexity()
    current = ""
    for line in output.replace("\\", "/").splitlines():
        unreadable = UNREADABLE.match(line)
        row = FUNCTION_ROW.match(line)
        if unreadable:
            found.unmeasured[unreadable.group(1)] = unreadable.group(2)
        elif row and current:
            found.measured.setdefault(current, {})[row.group(1)] = int(row.group(2))
        elif line.strip() in files:
            current = line.strip()
            found.measured.setdefault(current, {})
    return found


def complexity(root: Path, files: list[str]) -> Complexity:
    """Measure the project-relative scripts `files`. Raises runner.ToolFailure when the
    tool is missing, times out or fails as a whole."""
    tool = program()
    if not tool:
        raise runner.ToolFailure(f"{PROGRAM} is not installed in this environment (uv sync)")
    if not files:
        return Complexity()
    done = runner.run_process([tool, "cc", *files], MEASURE_SECONDS, root)
    if done.code != 0:
        raise runner.ToolFailure(f"{PROGRAM} cc ended with {done.code}: {done.output[-300:]}")
    found = parse(done.output, files)
    for name in files:
        text = (root / name).read_text("utf-8", errors="replace")
        declares = re.search(r"^\s*(?:static\s+)?func\s", text, re.MULTILINE) is not None
        if name not in found.unmeasured and declares and not found.measured.get(name):
            found.unmeasured[name] = "the tool reported no function for it"
    return found


def crap(complexity_: int, coverage: float) -> float:
    """CRAP = c^2 * (1 - t)^3 + c for a function of cyclomatic complexity c and coverage
    fraction t (0 to 1). At full coverage it is c itself: a function more complex than
    the cap cannot meet the cap by being tested harder."""
    if not 0.0 <= coverage <= 1.0:
        raise ValueError(f"coverage is a fraction from 0 to 1, got {coverage}")
    return complexity_**2 * (1.0 - coverage) ** 3 + complexity_
