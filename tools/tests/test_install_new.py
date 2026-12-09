"""install.ps1 -New, run for real: a new Godot project with the kit in it, and the
question a run with neither -New nor -Target asks.

One copy of the kit serves every test here: the installer writes nothing into it. The last
test needs a Godot binary and is skipped without one.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from _gate_fixtures import (
    NEEDS_PWSH,
    PWSH,
    REPO,
    bare_path,
    clean_env,
    real_godot,
    run_powershell,
    run_tool,
    user_data_env,
)
from test_install_kit import (
    GITIGNORE,
    HOOKS,
    SEEDS,
    _copy_kit,
    _kit_files,
    _manifest,
    _read,
    _section_keys,
    _stamps,
    _tree,
    _write,
)

pytestmark = NEEDS_PWSH

LAYERS = "tools/ci/architecture_modules.json"
# What Godot 4.7 writes for a new Forward+ project, and nothing of a game.
NEW_PROJECT = """; Engine configuration file.
; It's best edited using the editor UI and not directly,
; since the parameters that go here are not all obvious.
;
; Format:
;   [section] ; section goes between []
;   param=value ; assign values to parameters

config_version=5

[application]

config/name="{title}"
config/features=PackedStringArray("{godot}", "Forward Plus")
config/icon="res://icon.svg"
"""
# The starter test of a project with no suite: it asks for the kit's autoload, and names no game.
STARTER = """extends GdUnitTestSuite
## Starter suite, so the test gates have one to run. Replace it with real tests.


func test_devtools_autoload_is_registered() -> void:
\tassert_bool(ProjectSettings.has_setting("autoload/DevTools")).is_true()
"""
USAGE = (
    "install: name the game's folder.",
    "  a new Godot project with the kit in it:  pwsh ./install.ps1 -New path/to/new-game",
    "  a Godot project you have:                pwsh ./install.ps1 -Target path/to/game",
)


@pytest.fixture(scope="module")
def kit(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return _copy_kit(tmp_path_factory.mktemp("new") / "kit's [copy]")


def _run(
    kit: Path, *args: str, env: dict[str, str] | None = None, interactive: bool = False
) -> subprocess.CompletedProcess[str]:
    """Run <kit>/install.ps1 from the folder beside the kit, with nothing to read: a run
    that waits for an answer runs into the time limit."""
    switches = ["-NoProfile"] if interactive else ["-NoProfile", "-NonInteractive"]
    return subprocess.run(
        [PWSH, *switches, "-File", str(kit / "install.ps1"), *args],
        cwd=kit.parent,
        env=env if env is not None else clean_env(),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
        check=False,
    )


def _made(kit: Path, folder: Path | str, *args: str, env: dict[str, str] | None = None) -> str:
    result = _run(kit, "-New", str(folder), *args, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stderr.strip() == ""
    return result.stdout


def _refused(kit: Path, *args: str) -> str:
    """Exit 1 with one `install:` line and nothing on stderr; returns that line."""
    result = _run(kit, *args)
    assert result.returncode == 1, result.stdout + result.stderr
    assert result.stderr.strip() == ""
    said = result.stdout.strip().splitlines()
    assert len(said) == 1 and said[0].startswith("install: "), result.stdout
    return said[0]


def _godot_minor(kit: Path) -> str:
    return ".".join(json.loads(_read(kit / "kit.json"))["godot"]["version"].split(".")[:2])


def _base_project(kit: Path, title: str) -> str:
    return NEW_PROJECT.format(title=title, godot=_godot_minor(kit))


def _files(root: Path) -> set[str]:
    """Every file under root, git's own folder left out."""
    return {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file() and path.relative_to(root).parts[0] != ".git"
    }


def _repository_above(folder: Path) -> Path | None:
    return next((above for above in folder.parents if (above / ".git").exists()), None)


def test_a_new_project_holds_the_kit_and_no_game(kit: Path, tmp_path: Path) -> None:
    new = tmp_path / "it's a [new] game"
    out = _made(kit, new)

    docs = {
        path.relative_to(kit).as_posix()
        for path in (kit / "docs").rglob("*")
        if path.is_file() and not path.relative_to(kit).as_posix().startswith("docs/images/")
    }
    gdunit = {
        path.relative_to(kit).as_posix()
        for path in (kit / "addons" / "gdUnit4").rglob("*")
        if path.is_file()
    }
    starter = {"test/unit/test_kit_smoke.gd", "test/unit/test_kit_smoke.gd.uid"}
    project = {"project.godot", "icon.svg", ".gitignore", "kit.json"}
    wanted = _kit_files(kit) | set(SEEDS) | docs | gdunit | starter | project
    assert _files(new) == wanted | {"tools/kit_manifest.json", LAYERS}

    # The project: a name, the engine it is for, an icon. No scene, no script, nothing to start.
    text = _read(new / "project.godot")
    assert text.startswith(_base_project(kit, "it's a [new] game")) and "\r" not in text
    assert "main_scene" not in text and "[input]" not in text and "[rendering]" not in text
    assert (new / "icon.svg").read_bytes() == (kit / "icon.svg").read_bytes()
    scripts = {
        name for name in _files(new) if name.endswith((".gd", ".tscn", ".tres", ".gdshader"))
    }
    mine = {name for name in scripts if not name.startswith(("addons/", "tools/"))}
    assert mine == {"test/unit/test_kit_smoke.gd"}
    # The one test is about the kit's autoload: it describes no game.
    assert _read(new / "test/unit/test_kit_smoke.gd") == STARTER

    # The kit, as -Target installs it, with the strict type check on from the start.
    for relative in (*_kit_files(kit), *docs, *(seed for seed in SEEDS if seed != HOOKS)):
        assert (new / relative).read_bytes() == (kit / relative).read_bytes(), relative
    assert _section_keys(text, "autoload") == ["DevTools"]
    assert _section_keys(text, "devtools") == ["allow_mutation"]
    assert _section_keys(text, "editor_plugins") == ["enabled"]
    assert len(_section_keys(text, "debug")) == 16
    assert set(re.findall(r"^gdscript/warnings/\w+=(\S+)$", text, re.M)) == {"2"}
    config = json.loads(_read(new / "kit.json"))
    assert config["gdscript"] == {"strict": True} and config["tests"] == {"root": "test"}
    assert _read(new / ".gitignore") == GITIGNORE
    manifest = _manifest(new)
    assert set(manifest["files"]) == _kit_files(kit)
    assert set(manifest["seeded"]) == set(SEEDS) | docs
    wrote = manifest["wrote"]
    assert list(wrote) == [
        "kit_json",
        "gdunit4",
        "starter_test",
        "project_godot",
        "gitignore",
        "architecture_modules",
    ]
    assert wrote["kit_json"] is True and wrote["gdunit4"] is True
    assert wrote["starter_test"] == "test/unit/test_kit_smoke.gd"
    assert wrote["architecture_modules"] == LAYERS
    assert wrote["gitignore"] == [".godot/", "/artifacts/", "/.tools/", ".venv/", "__pycache__/"]
    assert "unfinished" not in manifest

    # What it said: the plan, then what to do next, in this order.
    assert f"-> {new}   (a new project)" in out
    assert 'new project    "it\'s a [new] game": project.godot, icon.svg' in out
    assert "kit.json       new: tests.root=test, gdscript.strict=true" in out
    assert f"layering       {LAYERS}" in out
    assert "note:" not in out and "-StrictWarnings" not in out
    said = out[out.index("\nCreated. Next") :]
    steps = [
        f'  cd "{new}"',
        "  pwsh ./tools/setup.ps1",
        "  pwsh ./tools/check.ps1",
        "AGENTS.md",
        "(undecided)",
        "  git add .",
        "  git commit -m ",
    ]
    places = [said.find(step) for step in steps]
    assert -1 not in places and places == sorted(places), said
    assert said.rstrip().count("\n") == 7  # those lines and no other


def test_the_title_is_the_folders_name_unless_one_is_given(kit: Path, tmp_path: Path) -> None:
    _made(kit, tmp_path / "lamp-game")
    assert 'config/name="lamp-game"\n' in _read(tmp_path / "lamp-game" / "project.godot")
    # A relative folder is read from where the command was typed; its last part is the name.
    _made(kit, "./games/second one/")
    made = kit.parent / "games" / "second one"
    assert 'config/name="second one"\n' in _read(made / "project.godot")
    shutil.rmtree(kit.parent / "games")

    # A title is a string of project.godot: a quote and a backslash are escaped, and
    # letters outside ASCII are UTF-8, as Godot writes them.
    title = 'Zw\u00f6lf "L\u00e4mpchen" \\ Co'
    _made(kit, tmp_path / "titled", "-Title", title)
    text = _read(tmp_path / "titled" / "project.godot")
    assert 'config/name="Zw\u00f6lf \\"L\u00e4mpchen\\" \\\\ Co"\n' in text
    assert text.startswith(_base_project(kit, 'Zw\u00f6lf \\"L\u00e4mpchen\\" \\\\ Co'))
    # Spaces alone are no title.
    _made(kit, tmp_path / "blank", "-Title", "   ")
    assert 'config/name="blank"\n' in _read(tmp_path / "blank" / "project.godot")

    said = _refused(kit, "-New", str(tmp_path / "two lines"), "-Title", "one\ntwo")
    assert said.startswith("install: -Title holds a line break or a control character.")
    assert not (tmp_path / "two lines").exists()
    # A title is for a new project.
    said = _refused(kit, "-Target", str(tmp_path / "titled"), "-Title", "Other")
    assert said.startswith("install: -Title names a new project: it goes with -New.")
    assert _read(tmp_path / "titled" / "project.godot") == text


def test_a_folder_that_is_not_empty_or_is_a_file_is_refused(kit: Path, tmp_path: Path) -> None:
    held = tmp_path / "held"
    _write(held / "notes.txt", "mine\n")
    game = tmp_path / "game"
    _write(game / "project.godot", "config_version=5\n")
    file = _write(tmp_path / "a file", "mine\n")
    cases = (
        (held, f"install: '{held}' is not empty. -New makes a project in a folder that"),
        (game, f"install: '{game}' holds a Godot project. Put the kit into it with -Target"),
        (file, f"install: '{file}' is a file. -New makes a folder"),
        (file / "below", f"install: '{file}' is a file. -New makes a folder"),
    )
    before = _tree(tmp_path)
    for folder, message in cases:
        for args in ((), ("-DryRun",), ("-Title", "Mine", "-Force")):
            assert _refused(kit, "-New", str(folder), *args).startswith(message), folder
            assert _tree(tmp_path) == before


def test_the_kit_and_a_folder_inside_it_are_refused(kit: Path) -> None:
    before = _tree(kit)
    for folder in (kit, kit / "games" / "mine", kit / "docs"):
        for args in ((), ("-DryRun",)):
            said = _refused(kit, "-New", str(folder), *args)
            assert said.startswith("install: -New is the kit itself, or a folder inside it."), said
    assert _tree(kit) == before


def test_a_dry_run_prints_the_plan_and_writes_nothing(kit: Path, tmp_path: Path) -> None:
    new = tmp_path / "planned"
    out = _made(kit, new, "-DryRun", "-Title", "Planned")
    assert not new.exists()  # not the folder either
    for line in (
        f"-> {new}   (a new project; dry run: nothing is written)",
        'new project    "Planned": project.godot, icon.svg',
        f"kit files      {len(_kit_files(kit))} new, 0 updated, 0 unchanged",
        "kit.json       new: tests.root=test, gdscript.strict=true",
        "starter test   test/unit/test_kit_smoke.gd",
        f"layering       {LAYERS}",
        "[debug] 16 strict warning(s) set to error",
        ".gitignore     + .godot/ /artifacts/ /.tools/ .venv/ __pycache__/",
        "manifest       tools/kit_manifest.json",
        "Dry run: nothing was written.",
    ):
        assert line in out, line
    assert "Next" not in out and "git commit" not in out
    # An empty folder that is there stays empty.
    new.mkdir()
    assert "Dry run: nothing was written." in _made(kit, new, "-DryRun")
    assert list(new.iterdir()) == []
    assert "Created" in _made(kit, new)
    assert (new / "project.godot").is_file()


def test_new_with_target_is_refused(kit: Path, tmp_path: Path) -> None:
    game = tmp_path / "game"
    _write(game / "project.godot", "config_version=5\n")
    before = _tree(tmp_path)
    for args in ((), ("-DryRun",)):
        said = _refused(kit, "-New", str(tmp_path / "new"), "-Target", str(game), *args)
        assert said.startswith("install: -New makes a project and -Target names one you have")
    assert _tree(tmp_path) == before


def test_a_target_that_is_no_project_is_pointed_at_new(kit: Path, tmp_path: Path) -> None:
    # It used to say "use the kit itself as the template": a copy of the whole kit.
    empty = tmp_path / "no game yet"
    empty.mkdir()
    for folder in (empty, tmp_path / "nowhere"):
        said = _refused(kit, "-Target", str(folder))
        assert said == (
            f"install: no project.godot in '{folder}'. Point -Target at a Godot project; "
            "for a new game:  pwsh ./install.ps1 -New path/to/new-game"
        )
    assert list(empty.iterdir()) == [] and not (tmp_path / "nowhere").exists()


@pytest.mark.parametrize("interactive", [False, True], ids=["-NonInteractive", "input redirected"])
def test_with_no_folder_named_and_nobody_to_ask_it_prints_both_forms(
    kit: Path, interactive: bool
) -> None:
    before = _tree(kit.parent)
    for args in ((), ("-DryRun",), ("-Target", "")):
        result = _run(kit, *args, interactive=interactive)  # no answer comes: it must not wait
        assert result.returncode == 1, result.stdout + result.stderr
        assert result.stderr.strip() == ""
        assert tuple(result.stdout.rstrip().splitlines()) == USAGE
    assert _tree(kit.parent) == before


ASK = r"""
$ErrorActionPreference = "Stop"
$language = "System.Management.Automation.Language"
$tree = ("$language.Parser" -as [type])::ParseFile($env:KIT_INSTALLER, [ref]$null, [ref]$null)
$function = $tree.Find({
        param($node)
        $isFunction = $node -is ("$language.FunctionDefinitionAst" -as [type])
        $isFunction -and $node.Name -eq "Read-InstallChoice"
    }, $true)
. ([scriptblock]::Create($function.Extent.Text))
$fed = [System.Collections.Generic.Queue[string]]::new([string[]]($env:KIT_ANSWERS -split "\|"))
$heard = [System.Collections.Generic.List[string]]::new()
$choice = Read-InstallChoice {
    param($Question)
    $heard.Add($Question)
    if ($fed.Count -gt 0) { $fed.Dequeue() } else { "" }
}
[ordered]@{ choice = $choice; asked = $heard } | ConvertTo-Json -Compress
"""
WHICH = "Type 1 or 2"
NEW_FOLDER = "Folder for the new project (one that does not exist yet, or an empty one)"
OWN_FOLDER = "Folder of your Godot project (the one that holds project.godot)"
NEW_TITLE = "Title of the game (Enter: the folder's name)"


def _asked(kit: Path, *answers: str) -> tuple[dict | None, list[str], list[str]]:
    """Read-InstallChoice of <kit>/install.ps1, fed `answers` where the installer hands it
    Read-Host: what it returned, the questions it asked, and the lines it printed."""
    env = clean_env(KIT_INSTALLER=str(kit / "install.ps1"), KIT_ANSWERS="|".join(answers))
    result = run_powershell(ASK, env=env)
    assert result.returncode == 0, result.stdout + result.stderr
    *printed, last = result.stdout.rstrip().splitlines()
    said = json.loads(last)
    return said["choice"], said["asked"], printed


@pytest.mark.parametrize(
    ("answers", "choice", "questions"),
    [
        (
            ("1", "games/lamps", "Three Lamps"),
            {"New": "games/lamps", "Target": "", "Title": "Three Lamps"},
            [WHICH, NEW_FOLDER, NEW_TITLE],
        ),
        # Enter takes the default title; a path pasted with its quotes is the path.
        (
            (" NEW ", '"C:\\my games\\lamps"', ""),
            {"New": "C:\\my games\\lamps", "Target": "", "Title": ""},
            [WHICH, NEW_FOLDER, NEW_TITLE],
        ),
        (
            ("2", " ../my-game "),
            {"New": "", "Target": "../my-game", "Title": ""},
            [WHICH, OWN_FOLDER],
        ),
        # An answer that is neither is asked again, and so is a folder with no name.
        (
            ("", "both", "e", "", "'it's mine'"),
            {"New": "", "Target": "it's mine", "Title": ""},
            [WHICH, WHICH, WHICH, OWN_FOLDER, OWN_FOLDER],
        ),
        # Three answers that are none end it: nobody is asked for ever.
        (("x", "y", "z", "1", "late"), None, [WHICH, WHICH, WHICH]),
        (("1", "", "", ""), None, [WHICH, NEW_FOLDER, NEW_FOLDER, NEW_FOLDER]),
    ],
    ids=["new", "new, default title", "existing", "asked again", "no choice", "no folder"],
)
def test_the_choice_is_asked_for_and_read_back_as_the_switches(
    kit: Path, answers: tuple[str, ...], choice: dict | None, questions: list[str]
) -> None:
    answered, asked, printed = _asked(kit, *answers)
    assert answered == choice
    assert asked == questions
    assert printed == [
        "What is the kit for?",
        "  1  A new game: make a Godot project with the kit in it",
        "  2  A game you have: put the kit into its Godot project, or update it there",
    ]


def test_installing_again_with_target_finds_nothing_to_change(kit: Path, tmp_path: Path) -> None:
    new = tmp_path / "made once"
    _made(kit, new, "-Title", "Made Once")
    files, stamps = _tree(new), _stamps(new)
    for args in ((), ("-DryRun",), ("-StrictWarnings",)):
        result = _run(kit, "-Target", str(new), *args)
        assert result.returncode == 0, result.stdout + result.stderr
        wanted = "Dry run: nothing was written." if args == ("-DryRun",) else "Up to date"
        assert wanted in result.stdout
        assert f"0 new, 0 updated, {len(_kit_files(kit))} unchanged" in result.stdout
        assert "0 new, 0 updated" in result.stdout.split("starter files")[1]
        assert "project.godot  no change" in result.stdout
        assert "manifest       no change" in result.stdout
        assert "layering" not in result.stdout and "new project" not in result.stdout
        assert _tree(new) == files and _stamps(new) == stamps
    # And -New does not make it a second time.
    said = _refused(kit, "-New", str(new))
    assert said.startswith(f"install: '{new}' holds a Godot project.")
    assert _tree(new) == files


def test_a_new_project_is_a_git_repository_on_main_with_no_commit(
    kit: Path, tmp_path: Path
) -> None:
    git = shutil.which("git")
    if git is None:
        pytest.skip("needs git on PATH")
    if _repository_above(tmp_path) is not None:
        pytest.skip("the temp folder is inside a git repository")
    new = tmp_path / "under git"
    plan = _made(kit, new, "-DryRun")
    assert "git            git init, branch main; no commit" in plan
    out = _made(kit, new)
    assert "git            git init, branch main; no commit" in out
    assert _read(new / ".git" / "HEAD").strip() == "ref: refs/heads/main"

    def asked(*arguments: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [git, "-C", str(new), *arguments],
            env=clean_env(),
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

    assert asked("rev-parse", "--verify", "HEAD").returncode != 0  # no commit yet
    untracked = asked("status", "--porcelain", "--untracked-files=all").stdout.splitlines()
    assert "?? project.godot" in untracked and "?? tools/kit_manifest.json" in untracked
    # GitHub reads .github/ here: the project is its repository's root.
    assert "of a git repository" not in out


def test_git_init_acts_on_the_new_folder_whatever_repository_the_shell_names(
    kit: Path, tmp_path: Path
) -> None:
    """A shell with GIT_DIR set has every git command act on that repository, -C or not:
    the new project would get none, and the other one's HEAD would be moved."""
    git = shutil.which("git")
    if git is None:
        pytest.skip("needs git on PATH")
    if _repository_above(tmp_path) is not None:
        pytest.skip("the temp folder is inside a git repository")
    other = tmp_path / "another repository"
    other.mkdir()
    # The shell these tests run from may name a repository itself: not for the setup.
    plain = {name: value for name, value in clean_env().items() if not name.startswith("GIT_")}
    made = subprocess.run(
        [git, "-c", "init.defaultBranch=work", "init", "--quiet", str(other)],
        env=plain,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert made.returncode == 0, made.stderr
    head = _read(other / ".git" / "HEAD")
    new = tmp_path / "mine"
    named = plain | {"GIT_DIR": str(other / ".git"), "GIT_WORK_TREE": str(other)}
    out = _made(kit, new, env=named)
    assert "git            git init, branch main; no commit" in out
    assert _read(new / ".git" / "HEAD").strip() == "ref: refs/heads/main"
    assert _read(other / ".git" / "HEAD") == head, "the shell's own repository was touched"


def test_a_new_project_inside_a_repository_gets_none_of_its_own(kit: Path, tmp_path: Path) -> None:
    repository = tmp_path / "repository"
    (repository / ".git").mkdir(parents=True)
    new = repository / "games" / "one"
    for args in (("-DryRun",), ()):
        out = _made(kit, new, *args)
        assert (
            f"git            no git init: the folder is inside the repository '{repository}'" in out
        )
        # As -Target says it of a game in a folder of its repository.
        assert "note: the project is the folder 'games/one' of a git repository." in out
    assert (new / "project.godot").is_file() and not (new / ".git").exists()


def test_a_repository_cloned_before_it_held_anything_takes_a_new_project(
    kit: Path, tmp_path: Path
) -> None:
    """Make the repository on the host, clone it, then make the game in it: a common order.
    Its .git is all the folder holds, and the project goes beside it."""
    new = tmp_path / "cloned"
    (new / ".git").mkdir(parents=True)
    _write(new / ".git" / "HEAD", "ref: refs/heads/main\n")
    out = _made(kit, new)
    assert (new / "project.godot").is_file() and (new / "tools" / "kit_manifest.json").is_file()
    assert _read(new / ".git" / "HEAD") == "ref: refs/heads/main\n"
    assert "git            no git init: the folder is a repository already" in out
    assert "of a git repository" not in out  # the project is the repository's root
    # Anything else in it is somebody's work: still refused, and nothing is written.
    other = tmp_path / "with a readme"
    (other / ".git").mkdir(parents=True)
    _write(other / "README.md", "# Mine\n")
    refused = _refused(kit, "-New", str(other))
    assert "is not empty" in refused and not (other / "project.godot").exists()


def test_without_git_it_says_so_and_goes_on(kit: Path, tmp_path: Path) -> None:
    new = tmp_path / "no git here"
    programs = tmp_path / "no programs"
    programs.mkdir()
    out = _made(kit, new, env=clean_env(PATH=bare_path(programs)))
    assert (
        "git            git is not on PATH: no repository was made. Install git, then in the "
        "folder:  git init -b main"
    ) in out
    assert "Created" in out and not (new / ".git").exists()
    assert (new / "tools" / "kit_manifest.json").is_file()


def _layers_check(project: Path) -> subprocess.CompletedProcess[str]:
    """`python tools/check_architecture.py` in `project`, as its architecture gate runs it."""
    return subprocess.run(
        [sys.executable, str(project / "tools" / "check_architecture.py")],
        cwd=project,
        env=clean_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
        check=False,
    )


def test_a_new_project_starts_with_the_layering_check_on(kit: Path, tmp_path: Path) -> None:
    new = tmp_path / "layered"
    _made(kit, new)
    layers = json.loads(_read(new / LAYERS))
    optional = [{"glob": glob, "optional": True} for glob in ("scripts/game/**", "*.gd")]
    assert layers["modules"] == {
        "core": {
            "_note": "Rules and data: RefCounted and Resource scripts only.",
            "globs": [{"glob": "scripts/core/**", "optional": True}],
            "may_depend": [],
            "pure": True,
        },
        "game": {
            "_note": "Nodes and scenes' scripts, including any script beside project.godot.",
            "globs": optional,
            "may_depend": ["core"],
        },
        "tests": {"globs": [{"glob": "test/**", "optional": True}], "may_depend": ["*"]},
    }
    assert layers["ignore"] == ["addons/**", "tools/**"] and layers["cycles"] is True
    assert list(layers) == ["_readme", "modules", "ignore", "cycles"]
    # The file explains itself, in the words of the sample game's own (while the kit has one).
    readme = layers["_readme"]
    assert len(readme) == 17 and all(isinstance(line, str) for line in readme)
    assert readme[0] == (
        "Layering rules for tools/check_architecture.py. Delete this file to switch the check off."
    )
    assert '{"glob": "...", "optional": true}' in readme[3]
    assert readme[-1].startswith('placed before "game" if scripts/ui sits inside a folder')
    sample = REPO / "tools" / "tests" / "fixtures" / "sample_game" / LAYERS
    if sample.is_file():
        assert readme == json.loads(_read(sample))["_readme"]
    assert "\r" not in _read(new / LAYERS) and _read(new / LAYERS).endswith("}\n")

    # An empty project keeps the rules; a script in no module breaks them.
    empty = _layers_check(new)
    assert empty.returncode == 0, empty.stdout + empty.stderr
    assert empty.stdout.strip() == "architecture: ok"
    for inside in ("scripts/core/rules.gd", "scripts/game/view.gd", "main.gd"):
        _write(new / inside, "extends RefCounted\n")
    assert _layers_check(new).returncode == 0
    _write(new / "levels" / "one.gd", "extends RefCounted\n")
    outside = _layers_check(new)
    assert outside.returncode == 1, outside.stdout + outside.stderr
    assert (
        f"no module: levels/one.gd (add it to a module or to ignore in {LAYERS})" in outside.stdout
    )
    assert "architecture: FAIL (1)" in outside.stdout

    # Yours from the day it is written: no later run rewrites it or brings it back.
    _write(new / LAYERS, '{"modules": {}}\n')
    assert "layering" not in _run(kit, "-Target", str(new), "-Force").stdout
    assert _read(new / LAYERS) == '{"modules": {}}\n'
    (new / LAYERS).unlink()
    again = _run(kit, "-Target", str(new))
    assert again.returncode == 0 and "layering" not in again.stdout
    assert not (new / LAYERS).exists()
    assert _manifest(new)["wrote"]["architecture_modules"] == LAYERS


@pytest.mark.real_godot
def test_a_new_project_sets_up_and_passes_every_gate(tmp_path: Path) -> None:
    godot = real_godot()
    if godot is None:
        pytest.skip("no Godot binary: set GODOT_BIN, or run pwsh ./tools/setup.ps1 -InstallGodot")
    if shutil.which("uv") is None:
        pytest.skip("needs uv on PATH")
    kit = _copy_kit(tmp_path / "kit's [copy]", whole_gdunit=True)
    new = tmp_path / "a new game"
    _made(kit, new, "-Title", "A New Game")
    # Godot's user data (logs, caches) goes to the temp folder, not among the developer's own.
    env = clean_env(GODOT_BIN=godot, **user_data_env(tmp_path / "user data"))

    setup = run_tool(new, "setup.ps1", env=env, timeout=1800)
    assert setup.returncode == 0, setup.stdout + setup.stderr
    assert setup.stdout.rstrip().splitlines()[-1].startswith("setup: ready"), setup.stdout

    check = run_tool(new, "check.ps1", env=env, timeout=3600)
    said = check.stdout + check.stderr
    assert check.returncode == 0, said
    assert "check: PASSED" in check.stdout.rstrip().splitlines()[-1], said
    # Nothing was passed off as checked: each gate with nothing to check says why.
    skipped = dict(re.findall(r"^([\w-]+) \.\.\. skipped: (.+)$", check.stdout, re.M))
    assert skipped == {
        "shader-lint": "no .gdshader files",
        "scenes": (
            "no main scene: project.godot sets no application/run/main_scene, so no game starts"
        ),
        "ruff": "tools/ holds only the kit's Python files (tools/kit_manifest.json lists them)",
        "pytest": "tools/tests not present",
    }, said
    assert f"{len(skipped)} skipped" in check.stdout.rstrip().splitlines()[-1]
    assert re.search(r"^architecture \.\.\. pass", check.stdout, re.M), said
    assert re.search(r"^tests \.\.\. pass", check.stdout, re.M), said
    assert "FAIL" not in check.stdout

    # The first import wrote the icon's .import, and nothing else the first commit lacks a
    # reason for; the kit's files are as they were installed.
    again = _run(kit, "-Target", str(new))
    assert again.returncode == 0 and "Up to date" in again.stdout, again.stdout
    assert (new / "icon.svg.import").is_file()
