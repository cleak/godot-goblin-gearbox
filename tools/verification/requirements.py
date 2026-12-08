"""The requirement registry: which released rule each test checks, and what a change may
do to that list.

The registry is the project's own file (the profile names it: spec/requirements.json):

    {"schema_version": 1, "phase": "P02", "task": "spec/current.md",
     "change": {"classification": "behavior", "reason": "P02 adds the exit"},
     "requirements": [
       {"id": "P02-R01", "text": "Stepping on the exit with every lamp lit ends the level",
        "status": "active", "source": "spec/current.md",
        "tests": ["test/unit/test_board.gd::test_the_exit_needs_every_lamp"],
        "scenarios": ["test/sequences/exit.json"], "evidence": "red_green"}],
     "supersessions": [{"old": "P01-R04", "new": "P02-R01", "reason": "...",
                        "source": "spec/current.md"}]}

A test is "<suite path>::<test function>". `assess` holds the registry to these rules:

- every id the released task file names is registered, once, and fits the profile's
  pattern;
- an active requirement has at least one test, each a test function that exists;
- in a run, each of those tests ran and passed (a final run: all of them);
- a requirement that was active in the parent revision is still there. It stays active,
  or it is "superseded" by an entry in `supersessions` that names an active requirement
  and the released text that replaces it. Dropping it, or dropping one of its tests, is
  deleting a check: that fails, unless the owner's authorization file retires the test;
- the change is what it says it is. "behavior" and "bugfix" add at least one test to a
  requirement, and where the parent revision had a registry, not only test functions
  that revision already held as they are. "refactor" and "format" leave every test
  function of the parent exactly as it was. "docs" changes no script, scene or resource.
  When what changed is not known, the last three are not checked and
  `Assessment.unchecked` says so: that is no pass.

A test is new when the parent's registry does not link it to that requirement. New
tests are what the red-green and mutation gates ask evidence for; `Assessment.new_links`
lists them.

A test may be written "res://test/unit/test_x.gd::test_name" or without the "res://":
both are one test, and a requirement lists it once. The acceptance scenario of an
exemption is played with the scenarios (`Assessment.scenarios`).
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from verification import runner

sys.path.insert(0, str(runner.TOOLS / "ci"))
import suite_inventory  # noqa: E402
import suites as suite_rules  # noqa: E402

TEST_SEPARATOR = "::"
ACTIVE = "active"
SUPERSEDED = "superseded"
# Classifications that claim no behaviour changed: nothing new to prove, nothing to edit.
PRESERVING = ("refactor", "format")
BEHAVIORAL = ("behavior", "bugfix")
PRODUCTION_SUFFIXES = (".gd", ".tscn", ".scn", ".tres", ".res", ".gdshader", ".gdshaderinc")
FUNCTION = r"^(?:static[ \t]+)?func[ \t]+{name}[ \t]*\("
# A line that starts a top-level statement. One that starts by closing a bracket goes on
# with what stands above it: the `) -> void:` of a signature written over several lines.
TOP_LEVEL = re.compile(r"^[^\s#)\]}]")


@dataclass(frozen=True)
class Link:
    """One requirement checked by one test, and the evidence the requirement asks for."""

    requirement: str
    test: str
    evidence: str

    @property
    def suite(self) -> str:
        return split_test(self.test)[0]

    @property
    def function(self) -> str:
        return split_test(self.test)[1]


@dataclass
class Assessment:
    problems: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    links: list[Link] = field(default_factory=list)
    new_links: list[Link] = field(default_factory=list)
    exemptions: list[str] = field(default_factory=list)
    scenarios: list[str] = field(default_factory=list)
    spec_sha256: str = ""
    counts: dict[str, int] = field(default_factory=dict)
    # Rules that could not be held to anything: what was needed to check them is not
    # known. No problem of the registry, and no pass either: each line is in `notes` too.
    unchecked: list[str] = field(default_factory=list)


def split_test(test: str) -> tuple[str, str]:
    """("test/unit/test_x.gd", "test_name") of "res://test/unit/test_x.gd::test_name"."""
    suite, _, function = test.partition(TEST_SEPARATOR)
    return suite.removeprefix("res://").replace("\\", "/"), function


def normal(test: str) -> str:
    return TEST_SEPARATOR.join(split_test(test))


def evidence_name(test: str) -> str:
    """The name the evidence of a test is filed under, below its requirement: the suite's
    path with "_" for "/", then the function. Two tests can share one
    ("test/unit/a/b_c.gd::test_x" and "test/unit/a_b/c.gd::test_x"): `assess` refuses a
    requirement that lists both where a record is kept for each."""
    suite, function = split_test(test)
    return f"{suite.removesuffix('.gd').replace('/', '_')}__{function}"


def load(path: Path) -> dict | None:
    """The registry at `path`, checked against its schema; None when there is no such
    file. Raises runner.UsageError when it cannot be read or does not fit."""
    if not path.is_file():
        return None
    return parse(path.read_bytes(), str(path))


def parse(raw: bytes, shown: str) -> dict:
    try:
        registry = json.loads(raw.decode("utf-8-sig"))
    except ValueError as error:
        raise runner.UsageError(f"{shown} is not valid JSON: {error}") from error
    runner.require_fit(registry, "requirements", f"{shown} does not fit its schema")
    return registry


@dataclass(frozen=True)
class _Line:
    """One line of a GDScript text, as the two comparisons below read it."""

    # The line, without the spaces at its end unless they are the text of a string.
    text: str
    # It begins inside a string literal: no statement, no comment, never blank.
    in_string: bool

    @property
    def top_level(self) -> bool:
        return not self.in_string and TOP_LEVEL.match(self.text) is not None

    @property
    def blank_or_comment(self) -> bool:
        return not self.in_string and (not self.text or self.text.lstrip().startswith("#"))


def _lines(text: str) -> list[_Line]:
    """The lines of a GDScript text, each with whether it begins inside a string literal:
    line ends evened out, and the spaces at a line's end dropped where the line ends
    outside a string. A string runs from its quote (`"`, `'`, or three of either) to the
    same quote again, over as many lines as it takes, a `\\` taking the character after
    it. So a line of a string that starts in column 0 is no statement, one that begins
    with `#` is no comment, and a quote in a comment opens nothing."""
    found: list[_Line] = []
    quote = ""  # The quote that ends the string a line stands in; "" outside a string.
    for line in text.replace("\r\n", "\n").split("\n"):
        in_string = bool(quote)
        index = 0
        while index < len(line):
            character = line[index]
            if quote:
                if character == "\\":
                    index += 2
                elif line.startswith(quote, index):
                    index += len(quote)
                    quote = ""
                else:
                    index += 1
            elif character == "#":
                break
            elif character in "\"'":
                quote = character * 3 if line.startswith(character * 3, index) else character
                index += len(quote)
            else:
                index += 1
        found.append(_Line(line if quote else line.rstrip(), in_string))
    return found


def function_source(text: str, name: str) -> str | None:
    """The source of the top-level function `name` in a GDScript text, for comparing two
    versions of it: from its `func` line to the line before the next top-level statement,
    without the blank lines and comments that trail it (they belong to what follows),
    line ends and trailing spaces evened out. A string literal is read as one (`_lines`):
    its lines end no function, and none of them is a comment. None when there is no such
    function."""
    lines = _lines(text)
    start = re.compile(FUNCTION.format(name=re.escape(name)))
    for index, line in enumerate(lines):
        if line.in_string or not start.match(line.text):
            continue
        end = index + 1
        while end < len(lines) and not lines[end].top_level:
            end += 1
        while end > index + 1 and lines[end - 1].blank_or_comment:
            end -= 1
        return "\n".join(held.text for held in lines[index:end])
    return None


def function_sha256(text: str, name: str) -> str:
    """The SHA-256 of `function_source`; "" when the function is not there."""
    source = function_source(text, name)
    return "" if source is None else runner.sha256_bytes(source.encode("utf-8"))


def shared_source(text: str) -> str:
    """What a suite's GDScript text holds besides its test functions, for comparing two
    versions of it: the base class, the constants, the hooks and the helpers that every
    test of the file may use. Blank lines and comment lines are left out, line ends and
    trailing spaces evened out: a test written beside the others, with the comment above
    it, changes nothing here, and a helper that one of them calls does. A string literal
    is read as one (`_lines`): every line of a constant's text is kept as it is, and a
    line of a test's string in column 0 does not end the test."""
    kept: list[str] = []
    in_test = False
    for line in _lines(text):
        if line.top_level:
            in_test = suite_rules.TEST_FUNC.match(line.text) is not None
        if in_test or line.blank_or_comment:
            continue
        kept.append(line.text)
    return "\n".join(kept)


def task_ids(text: str, pattern: str) -> list[str]:
    """Every requirement id a released task text names, in the order first seen. The
    profile's pattern is anchored (it checks a whole id); here it finds ids in prose."""
    inner = pattern.removeprefix("^").removesuffix("$")
    found = re.findall(rf"(?<![A-Za-z0-9_-])(?:{inner})(?![A-Za-z0-9_-])", text)
    return list(dict.fromkeys(found))


def _active(registry: Mapping | None) -> dict[str, dict]:
    rows = (registry or {}).get("requirements", [])
    return {row["id"]: row for row in rows if row["status"] == ACTIVE}


def _links(registry: Mapping | None) -> set[tuple[str, str]]:
    return {
        (row["id"], normal(test)) for row in _active(registry).values() for test in row["tests"]
    }


def _identity_problems(registry: dict, pattern: str, root: Path, found: Assessment) -> None:
    ids = [row["id"] for row in registry["requirements"]]
    for requirement in sorted({name for name in ids if ids.count(name) > 1}):
        found.problems.append(f"{requirement}: registered more than once")
    for requirement in ids:
        if not re.match(pattern, requirement):
            found.problems.append(
                f"{requirement}: not a requirement id (the profile wants {pattern})"
            )
    task = root / registry["task"]
    if not task.is_file():
        found.problems.append(f"the released task {registry['task']} does not exist")
        return
    raw = task.read_bytes()
    found.spec_sha256 = runner.sha256_bytes(raw)
    for requirement in task_ids(raw.decode("utf-8", errors="replace"), pattern):
        if requirement not in ids:
            found.problems.append(f"{requirement}: named in {registry['task']} and not registered")


def _test_problems(registry: dict, root: Path, found: Assessment) -> None:
    for requirement, row in _active(registry).items():
        if not row["tests"]:
            found.problems.append(f"{requirement}: an active requirement with no test")
        if row["evidence"] == "exemption":
            if "exemption" not in row:
                found.problems.append(f"{requirement}: evidence 'exemption' needs an 'exemption'")
            else:
                found.exemptions.append(requirement)
                acceptance = row["exemption"]["acceptance"]
                if not (root / acceptance).is_file():
                    found.problems.append(
                        f"{requirement}: the exemption's acceptance scenario {acceptance} "
                        "does not exist"
                    )
                elif acceptance not in found.scenarios:
                    # Played with the scenarios: named here alone, it would be counted as
                    # the rule's acceptance and run by nobody.
                    found.scenarios.append(acceptance)
        seen: set[str] = set()
        filed: dict[str, str] = {}
        for test in row["tests"]:
            link = Link(requirement, normal(test), row["evidence"])
            if link.test in seen:
                # Two spellings of one test ("res://" before it, "\" for "/") are one check.
                found.problems.append(f"{requirement}: the test {link.test} is listed twice")
                continue
            seen.add(link.test)
            first = filed.setdefault(evidence_name(link.test), link.test)
            if first != link.test and row["evidence"] == "red_green":
                found.problems.append(
                    f"{requirement}: the red records of {first} and {link.test} would be one "
                    f"file ({evidence_name(link.test)}.json), each written over the other: "
                    "rename one of the two test functions"
                )
            found.links.append(link)
            script = root / link.suite
            if not script.is_file():
                found.problems.append(f"{requirement}: {link.suite} does not exist")
            elif (
                function_source(script.read_text("utf-8", errors="replace"), link.function) is None
            ):
                found.problems.append(
                    f"{requirement}: {link.suite} has no test function {link.function}"
                )
        for scenario in row.get("scenarios", []):
            if not (root / scenario).is_file():
                found.problems.append(f"{requirement}: the scenario {scenario} does not exist")
            elif scenario not in found.scenarios:
                found.scenarios.append(scenario)


def _supersession_problems(registry: dict, root: Path, found: Assessment) -> None:
    active = _active(registry)
    entries = {entry["old"]: entry for entry in registry.get("supersessions", [])}
    for row in registry["requirements"]:
        if row["status"] != SUPERSEDED:
            continue
        entry = entries.get(row["id"])
        if entry is None:
            found.problems.append(
                f"{row['id']}: superseded, and no entry of 'supersessions' says by what"
            )
            continue
        if entry["new"] not in active:
            found.problems.append(
                f"{row['id']}: superseded by {entry['new']}, which is no active requirement"
            )
        if not (root / entry["source"]).is_file():
            found.problems.append(
                f"{row['id']}: its supersession cites {entry['source']}, which does not exist"
            )
    for old in entries:
        if old in active:
            found.problems.append(f"{old}: has a supersession entry and is still active")


def _regression_problems(
    registry: dict, parent: Mapping | None, retired: set[str], found: Assessment
) -> None:
    """What was checked in the parent revision is still checked, or was retired openly."""
    now = {row["id"]: row for row in registry["requirements"]}
    for requirement, before in _active(parent).items():
        if requirement not in now:
            found.problems.append(
                f"{requirement}: active in the parent revision and gone from the registry. "
                "A released rule is superseded by an entry, never deleted"
            )
            continue
        if now[requirement]["status"] != ACTIVE:
            continue  # superseded: _supersession_problems holds it to an entry
        kept = {normal(test) for test in now[requirement]["tests"]}
        for test in (normal(test) for test in before["tests"]):
            if test not in kept and test not in retired:
                found.problems.append(
                    f"{requirement}: the test {test} checked it in the parent revision and "
                    "no longer does. A check is retired by superseding its requirement, or "
                    "by the owner's authorization file"
                )


def _held_by_parent(link: Link, root: Path, parent_file: Callable[[str], bytes | None]) -> bool:
    """True when the parent revision holds the test function of `link` exactly as it is
    now: linked to a requirement by this change, and written before it."""
    before = parent_file(link.suite)
    if before is None:
        return False
    script = root / link.suite
    now = script.read_text("utf-8", errors="replace") if script.is_file() else ""
    old = function_sha256(before.decode("utf-8", errors="replace"), link.function)
    return old != "" and old == function_sha256(now, link.function)


def _classification_problems(
    registry: dict,
    root: Path,
    changed: list[str] | None,
    parent_file: Callable[[str], bytes | None],
    test_root: str,
    found: Assessment,
    registered_before: bool,
) -> None:
    """`registered_before`: the parent revision had a registry. Without one every test is
    new to the registry, whenever it was written, and only the links can be counted."""
    kind = registry["change"]["classification"]
    if kind in BEHAVIORAL and not found.new_links:
        found.problems.append(
            f"the change is classified '{kind}' and adds no test to any requirement: map "
            "the changed behaviour to a requirement and a test, or classify it as what it is"
        )
    elif (
        kind in BEHAVIORAL
        and registered_before
        and all(_held_by_parent(link, root, parent_file) for link in found.new_links)
    ):
        # A link is new, and the test is not: it passed before the behaviour changed, so
        # it says nothing about the change.
        found.problems.append(
            f"the change is classified '{kind}' and every test it adds to a requirement is "
            f"in the parent revision exactly as it is now ({found.new_links[0].test}): a "
            "changed behaviour needs a test written or changed for it"
        )
    if changed is None:
        if kind == "docs" or kind in PRESERVING:
            # Not a pass and not the registry's fault: what the rule compares is unknown.
            unknown = (
                f"the change is classified '{kind}' and what differs from the parent revision "
                "is not known (no parent revision, or git could not list it): the "
                "classification was not checked"
            )
            found.unchecked.append(unknown)
            found.notes.append(unknown)
        return
    if kind == "docs":
        scripts = [path for path in changed if path.lower().endswith(PRODUCTION_SUFFIXES)]
        if scripts:
            found.problems.append(
                f"the change is classified 'docs' and changes {scripts[0]}"
                + (f" and {len(scripts) - 1} more" if len(scripts) > 1 else "")
            )
    if kind not in PRESERVING:
        return
    if found.new_links:
        found.notes.append(
            f"the change is classified '{kind}' and adds {len(found.new_links)} test(s): "
            "they are held to the evidence their requirement names"
        )
    for path in changed:
        if not path.startswith(f"{test_root}/") or not path.endswith(".gd"):
            continue
        before = parent_file(path)
        if before is None:
            continue  # a new file holds no test of the parent revision
        old_text = before.decode("utf-8", errors="replace")
        current = root / path
        new_text = current.read_text("utf-8", errors="replace") if current.is_file() else ""
        for function in suite_rules.TEST_FUNC.findall(old_text):
            if function_sha256(old_text, function) != function_sha256(new_text, function):
                found.problems.append(
                    f"the change is classified '{kind}' and {path}::{function} is not as "
                    "it was in the parent revision: a behaviour-preserving change edits no "
                    "expected value"
                )


def _run_problems(inventory: Mapping, every_test: bool, found: Assessment) -> None:
    """Each linked test ran and passed in the run the inventory describes."""
    outcomes = suite_inventory.case_outcomes(inventory)
    for link in found.links:
        outcome = outcomes.get(link.test, suite_inventory.MISSING)
        if outcome == suite_inventory.PASSED:
            continue
        if outcome == suite_inventory.NOT_SELECTED and not every_test:
            found.notes.append(f"{link.requirement}: {link.test} was not selected in this run")
            continue
        found.problems.append(f"{link.requirement}: {link.test} is '{outcome}' in this run")


def assess(
    registry: dict,
    *,
    root: Path,
    pattern: str,
    test_root: str,
    parent: Mapping | None,
    parent_file: Callable[[str], bytes | None],
    changed: list[str] | None,
    inventory: Mapping | None,
    every_test: bool,
    retired: set[str] | None = None,
) -> Assessment:
    """Hold `registry` to the rules at the top of this file. `parent` is the registry
    of the parent revision (None: it had none), `parent_file` reads a file of that
    revision, `changed` lists what differs from it (None: git cannot say, and a rule that
    needs the list goes to `Assessment.unchecked`, not to its problems). `inventory`
    is what the run's tests did (tools/ci/suite_inventory.py; None: no test ran yet)
    and `every_test` whether the run had to run them all. `retired` are the tests the
    owner's authorization file lets a requirement drop."""
    found = Assessment()
    _identity_problems(registry, pattern, root, found)
    _test_problems(registry, root, found)
    _supersession_problems(registry, root, found)
    _regression_problems(registry, parent, retired or set(), found)
    before = _links(parent)
    found.new_links = [link for link in found.links if (link.requirement, link.test) not in before]
    _classification_problems(
        registry, root, changed, parent_file, test_root, found, parent is not None
    )
    if inventory is not None:
        _run_problems(inventory, every_test, found)
    rows: list[dict[str, Any]] = registry["requirements"]
    found.counts = {
        "requirements": len(rows),
        "active": sum(1 for row in rows if row["status"] == ACTIVE),
        "superseded": sum(1 for row in rows if row["status"] == SUPERSEDED),
        "tests": len(found.links),
        "new_tests": len(found.new_links),
        "exemptions": len(found.exemptions),
        "scenarios": len(found.scenarios),
    }
    return found
