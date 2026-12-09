"""Seeded property checks: what the run's property tests did, and whether that is enough.

A property test is a gdUnit4 test that calls tools/verification/property_check.gd: many
generated action lists, one rule that must hold for each. Every call appends one row to
a file in the folder $VERIFY_PROPERTY_LOG_DIR names:

    {"schema_version": 1, "id": "board-walk", "generator_version": 1, "seed": 20261129,
     "cases": 200, "max_actions": 40, "actions_run": 4087, "outcome": "passed",
     "failing_case": -1, "failing_actions": 0, "minimized": [], "failure": "",
     "engine": "4.7.2-stable (official)"}

A failed row holds the case that broke the rule and the shortest action list found that
still breaks it: with the id, the seed and the generator version that is everything
needed to see it again.

The registry lists the properties a project promises ("properties": id, test,
requirements). `assess` holds a run to them:

- every promised property left a row, its outcome "passed", and its test ran and passed;
- its `cases` and `max_actions` are inside the profile's bounds (too few cases prove
  little, and a bound nobody set is a test that may never end);
- a change classified "behavior" or "bugfix" that touches the rules (the profile's
  properties.rules_scope) promises at least one property.

With no property promised and no rule changed the gate has no subject: not_applicable.
The seeds are one schedule, not independent trials: 200 cases of one generator are one
experiment.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from verification import requirements, runner, schema

sys.path.insert(0, str(runner.TOOLS / "ci"))
import suite_inventory  # noqa: E402

LOG_VARIABLE = "VERIFY_PROPERTY_LOG_DIR"
SEED_VARIABLE = "VERIFY_PROPERTY_SEED"
LOG_GLOB = "properties_*.jsonl"
# A row's own "outcome" when every case held the rule; a test's outcome is suite_inventory's.
PASSED = "passed"


@dataclass
class Assessment:
    status: str = runner.NOT_APPLICABLE
    detail: str = ""
    problems: list[str] = field(default_factory=list)
    seed: int | None = None


def read_log(folder: Path) -> tuple[list[dict], list[str]]:
    """Every row the run's property checks wrote, and what is wrong with the rows that
    cannot be used: a line that is not JSON, a row that does not fit its schema."""
    rows: list[dict] = []
    broken: list[str] = []
    for path in sorted(folder.glob(LOG_GLOB)) if folder.is_dir() else []:
        for number, line in enumerate(path.read_text("utf-8", errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError:
                broken.append(f"{path.name}:{number}: not JSON")
                continue
            found = schema.problems(row, "property_run")
            if found:
                broken.append(f"{path.name}:{number}: {found[0]}")
            else:
                rows.append(row)
    return rows, broken


def assess(
    *,
    registry: Mapping,
    policy: Mapping,
    rows: list[dict],
    broken_rows: list[str],
    rules_changed: list[str],
    outcomes: Mapping[str, str] | None,
    every_test: bool,
) -> Assessment:
    """Hold a run to the rules at the top of this file. `policy` is the profile's
    "properties", `rules_changed` the changed files inside its rules_scope, `outcomes`
    how each test of the run ended ("<suite>::<function>" -> outcome; None: no test
    ran), `every_test` whether the run had to run them all."""
    found = Assessment()
    promised = registry.get("properties", [])
    behavioral = registry["change"]["classification"] in requirements.BEHAVIORAL
    if not promised:
        if behavioral and rules_changed:
            found.status = runner.FAIL
            found.problems.append(
                f"the change touches the rules ({rules_changed[0]}) and the registry "
                "promises no property: add a seeded property test and list it under 'properties'"
            )
        else:
            found.detail = "no property promised and no rule changed"
        return found
    found.problems += broken_rows
    for promise in promised:
        _hold(promise, policy, rows, outcomes, every_test, found.problems)
    seeds = sorted({row["seed"] for row in rows})
    found.seed = seeds[0] if len(seeds) == 1 else None
    found.status = runner.FAIL if found.problems else runner.PASS
    ran = sum(cases_run(row) for row in rows)
    found.detail = f"{len(promised)} property(ies), {len(rows)} run(s), {ran} case(s)"
    return found


def cases_run(row: Mapping) -> int:
    """The cases one run of a property went through. `cases` is the bound it was given: a
    run that held the rule went through them all, and one that broke it stopped at
    `failing_case`, which counts from 0."""
    if row["outcome"] != PASSED and 0 <= row["failing_case"] < row["cases"]:
        return row["failing_case"] + 1
    return row["cases"]


def _hold(
    promise: Mapping,
    policy: Mapping,
    rows: list[dict],
    outcomes: Mapping[str, str] | None,
    every_test: bool,
    problems: list[str],
) -> None:
    name = promise["id"]
    test = requirements.normal(promise["test"])
    outcome = (outcomes or {}).get(test, suite_inventory.MISSING)
    if outcome == suite_inventory.NOT_SELECTED and not every_test:
        return  # a quick run left its test out: nothing to hold it to
    if outcome != suite_inventory.PASSED:
        problems.append(f"{name}: its test {test} is '{outcome}' in this run")
    mine = [row for row in rows if row["id"] == name]
    if not mine:
        problems.append(f"{name}: its test left no row: does it call property_check.gd?")
    for row in mine:
        if row["outcome"] != PASSED:
            problems.append(
                f"{name}: broke at case {row['failing_case']} (seed {row['seed']}, generator "
                f"{row['generator_version']}): {row['failure']}"
            )
        if not policy["min_cases"] <= row["cases"] <= policy["max_cases"]:
            problems.append(
                f"{name}: {row['cases']} cases is outside the profile's "
                f"{policy['min_cases']} to {policy['max_cases']}"
            )
        if row["max_actions"] > policy["max_actions"]:
            problems.append(
                f"{name}: lists of up to {row['max_actions']} actions are over the "
                f"profile's {policy['max_actions']}"
            )
