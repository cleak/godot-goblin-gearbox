"""What a test run found, chose and ran, as one JSON object: the inventory.

"126 test cases, 0 failures" says nothing about the tests that never ran. The inventory
sets three lists side by side, each a count of suites and of test functions:

- discovered: every suite under the paths asked for and every `test_` function it runs,
  its own and the ones it inherits, read from the text (tools/ci/suites.py);
- selected: the suites the run chose, each with the reason;
- executed: the functions gdUnit4 reported a result for (its results.xml).

A parameterized function is one function, whatever the number of its cases: its outcome
is the worst of them. An outcome is "passed", "skipped", "failed" or "error"; a function
of a selected suite with no result is "missing".

tools/test_shards.py --inventory writes one, and its `inventory_of_reports` builds one for
tools/verify.py from the report folder tools/test.ps1 leaves (tools/check.ps1 -Report): both
through `build`. `problems` is the rule a final verdict holds an inventory to, and
`shape_problem` says whether a file read back is one at all.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import kit_config  # noqa: E402
import suites as suite_rules  # noqa: E402

SCHEMA_VERSION = 1
PASSED = "passed"
SKIPPED = "skipped"
FAILED = "failed"
ERROR = "error"
MISSING = "missing"
NOT_SELECTED = "not selected"
# Worst last: a parameterized function takes the worst outcome of its cases.
SEVERITY = (PASSED, SKIPPED, FAILED, ERROR)
# The outcomes of a function whose body ran.
RAN = (PASSED, FAILED, ERROR)


def worst(first: str, second: str) -> str:
    return max(first, second, key=SEVERITY.index)


def functions_of(index: suite_rules.SuiteIndex, suite: str) -> list[str]:
    """Every `test_` function the suite `suite` (a res:// path) runs: its own, then the
    ones of the suites it extends, each once."""
    script = suite.removeprefix("res://")
    names: list[str] = []
    for holder in index.chain(script)[0]:
        names += [name for name in index.own_tests(holder) if name not in names]
    return names


def _count(suites: Iterable[Mapping], outcomes: tuple[str, ...] | None = None) -> dict[str, int]:
    """How many suites, and how many of their functions (those with one of `outcomes`)."""
    rows = list(suites)
    cases = sum(
        sum(1 for outcome in row["cases"].values() if outcomes is None or outcome in outcomes)
        for row in rows
    )
    return {"suites": len(rows), "cases": cases}


def build(
    config: kit_config.KitConfig,
    discovered: Iterable[str],
    selected: Mapping[str, str],
    outcomes: Mapping[str, Mapping[str, str]],
    only: Mapping[str, Iterable[str]] | None = None,
) -> dict:
    """The inventory of one run. `discovered` are the suites found (res:// paths),
    `selected` the ones the run chose with the reason for each, `outcomes` what gdUnit4
    reported: suite -> function -> outcome. A suite or function that is not in
    `outcomes` did not run. `only` names, for a suite the run took a few functions of
    (test_shards.py --case), those functions: the others are "not selected"."""
    index = suite_rules.SuiteIndex(config)
    rows = []
    for suite in sorted(discovered):
        reported = outcomes.get(suite, {})
        cases = {name: reported.get(name, MISSING) for name in functions_of(index, suite)}
        # A function gdUnit4 ran and the text does not show (a base this cannot follow).
        cases.update({name: reported[name] for name in reported if name not in cases})
        left_out = set(cases) if suite not in selected else set()
        if only is not None and suite in only:
            left_out = set(cases) - set(only[suite])
        cases.update(dict.fromkeys(left_out, NOT_SELECTED))
        rows.append(
            {
                "path": suite,
                "selected": suite in selected,
                "reason": selected.get(suite, NOT_SELECTED),
                "reported": suite in outcomes,
                "cases": cases,
            }
        )
    chosen = [row for row in rows if row["selected"]]

    def having(outcome: str) -> int:
        return sum(list(row["cases"].values()).count(outcome) for row in chosen)

    return {
        "schema_version": SCHEMA_VERSION,
        "counts": {
            "discovered": _count(rows),
            "selected": _count(chosen, (*SEVERITY, MISSING)),
            "executed": _count([row for row in chosen if row["reported"]], RAN),
            "passed": having(PASSED),
            "failed": having(FAILED) + having(ERROR),
            "skipped": having(SKIPPED),
            "missing": having(MISSING),
        },
        "suites": rows,
    }


def _is_count(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


# What a row of "suites" holds: field -> the type of its value, and JSON's word for it.
ROW_FIELDS = {
    "path": (str, "a string"),
    "selected": (bool, "true or false"),
    "reason": (str, "a string"),
    "reported": (bool, "true or false"),
    "cases": (dict, "an object"),
}


def shape_problem(inventory: object) -> str:
    """What keeps a document read from a file from being used as an inventory; "" when
    `problems`, `case_outcomes` and a reader of the counts can take it as it is. `build`
    writes this shape: a file can hold anything (another version, half a write)."""
    if not isinstance(inventory, Mapping):
        return "it is no JSON object"
    counts = inventory.get("counts")
    if not isinstance(counts, Mapping):
        return '"counts" must be an object'
    for name in ("discovered", "selected", "executed"):
        held = counts.get(name)
        if not isinstance(held, Mapping) or not all(
            _is_count(held.get(key)) for key in ("suites", "cases")
        ):
            return f'"counts.{name}" must hold "suites" and "cases", each a count'
    for name in (PASSED, FAILED, SKIPPED, MISSING):
        if not _is_count(counts.get(name)):
            return f'"counts.{name}" must be a count'
    rows = inventory.get("suites")
    if not isinstance(rows, list):
        return '"suites" must be a list'
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            return f'"suites[{index}]" must be an object'
        for key, (kind, word) in ROW_FIELDS.items():
            if not isinstance(row.get(key), kind):
                return f'"suites[{index}].{key}" must be {word}'
        if not all(isinstance(outcome, str) for outcome in row["cases"].values()):
            return f'"suites[{index}].cases" must name an outcome for every function'
    return ""


def case_outcomes(inventory: Mapping) -> dict[str, str]:
    """ "<suite path without res://>::<function>" -> its outcome, for every test function
    of the inventory: how a registry names a test (tools/verification/requirements.py)."""
    return {
        f"{row['path'].removeprefix('res://')}::{name}": outcome
        for row in inventory["suites"]
        for name, outcome in row["cases"].items()
    }


def problems(inventory: Mapping, *, every_suite: bool) -> list[str]:
    """Why this inventory cannot back a verdict; empty when it can. No test ran, a
    selected function has no result or was skipped, a function failed. With
    `every_suite` (a final run) a suite the run left out is a problem too."""
    counts = inventory["counts"]
    found: list[str] = []
    if counts["executed"]["cases"] == 0:
        found.append("no test case ran")
    for row in inventory["suites"]:
        if not row["selected"]:
            if every_suite:
                found.append(f"{row['path']}: not run ({row['reason']})")
            continue
        if not row["cases"]:
            found.append(f"{row['path']}: a suite with no test function")
        elif not row["reported"]:
            found.append(f"{row['path']}: never reported (it did not load, or ran no test)")
            continue
        for name, outcome in row["cases"].items():
            if outcome == NOT_SELECTED and not every_suite:
                continue
            if outcome != PASSED:
                found.append(f"{row['path']}::{name}: {outcome}")
    return found
