"""tools/check_slop.py: each rule fires on a planted case and passes its near miss; what
needs judgement passes the gate and is left to the review in docs/slop.md."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
sys.path.insert(0, str(TOOLS / "ci"))
import check_slop as chk  # noqa: E402
import kit_config  # noqa: E402

ALLOWLIST = "tools/ci/slop_allowlist.txt"
CLEAN = "extends Node2D\n\n\nfunc _ready() -> void:\n\tpass\n"
ROCKET = "\U0001f680"
EMOJI_FIX = "Draw the icon as a texture in the game's style, or use a word"


def _project(root: Path, files: dict[str, str], kit: dict | None = None) -> Path:
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    if kit is not None:
        (root / "kit.json").write_text(json.dumps(kit), encoding="utf-8")
    return root


def _label(line: str, base: str = "Node2D") -> str:
    return f"extends {base}\n\n\nfunc _ready() -> void:\n\t{line}\n"


def _scene(text: str) -> str:
    return f'[gd_scene format=3]\n[node name="A" type="Label"]\ntext = "{text}"\n'


def _run(root: Path, capsys, *argv: str) -> tuple[int, list[str]]:
    code = chk.main(list(argv), root=root)
    return code, capsys.readouterr().out.splitlines()


def _rules(text: str, whole: bool = True) -> list[str]:
    return [rule for rule, _ in chk.shown_text(text, whole)]


# -- the text rules ---------------------------------------------------------------------


def test_emoji_flags_pictographs_and_passes_symbols_a_game_draws_with_text() -> None:
    assert _rules(f"{ROCKET} Play") == ["emoji"]
    assert _rules("Lit \u2728") == ["emoji"]
    assert _rules("\u2764\ufe0f") == ["emoji"]
    # Heart, gear, hourglass, crossed swords, warning, check box emoji, cross mark, keycap:
    # pictographs with or without the U+FE0F selector.
    for symbol in ("\u2764", "\u2699", "\u23f3", "\u2694", "\u26a0", "\u2705", "\u274c", "1\u20e3"):
        assert _rules(f"Go {symbol}") == ["emoji"], f"U+{ord(symbol[0]):04X}"
    # Coloured circles and squares, boxed letters and ideographs, black and white squares:
    # status icons in place of a word.
    status = ("\U0001f7e2", "\U0001f7e5", "\U0001f195", "\U0001f170", "\U0001f21a", "\u2b1b")
    for symbol in status:
        assert _rules(f"{symbol} Online") == ["emoji"], f"U+{ord(symbol):04X}"
    passing = (
        "\u2660",  # card suits
        "\u2665",
        "\u2713",  # check marks and their crosses
        "\u2714",
        "\u2715",
        "\u2717",
        "\u265e",  # chess
        "\U0001f004",  # mahjong
        "\U0001f1eb\U0001f1f7",  # flag letters
        "\u2192",  # arrows
        "\u27a1",
        "\u266a",  # music notes
        "\u2605",  # rating stars
        "\u2606",
        "\u2680",  # die faces
        "\u2610",  # ballot boxes
        "\u2640",  # sex signs in a creature's name
        "\u2776",  # circled digits
        "\u26f6",  # Pixelorama: canvas size and cursor glyphs, not emoji
        "\u271b",
        "\u2318",  # key symbols
        "\u23ce",
    )
    for symbol in passing:
        assert _rules(f"Suit {symbol}") == [], f"U+{ord(symbol[0]):04X}"
    # An emoji picker types a suit or a check mark with U+FE0F after it.
    for symbol in (
        "\u2665\ufe0f",
        "\u2714\ufe0f",
        "\u2192\ufe0f",
        "\U0001f004\ufe0f",
        "\U0001f1eb\ufe0f",
    ):
        assert _rules(f"Suit {symbol}") == [], f"U+{ord(symbol[0]):04X}"
    rule, message = chk.shown_text(f"{ROCKET} Go", whole=False)[0]
    assert (rule, message.split(".")[0]) == ("emoji", "U+1F680 in player text")
    assert message.isascii()


def test_filler_flags_stock_names_and_blanks_but_not_key_hints() -> None:
    for text in ("Label", "Button2", "New Label", "  placeholder ", "My Game", "Game Title"):
        assert _rules(text) == ["filler"], text
    # Pixelorama: "untitled" is the name a new image gets, in the scene and in 60 .po files.
    assert _rules("untitled") == []
    assert _rules("Label", whole=False) == []
    for text in ("Lorem ipsum dolor", "TODO: real name", "Hello [Insert player name]"):
        assert _rules(text) == ["filler"], text
    assert _rules("[Enter] Confirm") == []
    assert _rules("Press [Insert] to place") == []
    assert _rules("todo list") == []
    assert _rules("Labels sold here") == []


def test_leak_flags_build_words_in_shown_text_only() -> None:
    assert _rules("Loading res://levels/one.tscn") == ["leak"]
    assert _rules("Saved to user://slot1") == ["leak"]
    assert _rules("Built with GDScript") == ["leak"]
    assert _rules("A sample game") == ["leak"]
    assert _rules("Seed: 4471") == []
    assert _rules("Made with Godot") == []
    assert _rules("Autoload on start") == []
    assert _rules("res://levels/one.tscn", whole=False) == []
    # Catalan and Spanish count "...tres": a file name needs a name before its suffix.
    assert _rules("Uno, dos...tres") == []
    assert _rules("Open menu.tscn") == ["leak"]


def test_bbcode_and_placeholders_are_stripped_before_the_rules() -> None:
    assert chk.normalise("[font_size=20]{player_name}[/font_size] has %d") == " has "
    assert _rules("[font_size=20]Hi {player_name}, %d left[/font_size]") == []
    assert _rules("[b]Label[/b]") == ["filler"]


def test_an_image_path_in_bbcode_is_not_player_text() -> None:
    # godot-demo-projects gui/rich_text_bbcode: the player sees the picture, not its path.
    assert _rules("A [img]res://unicorn_icon.png[/img] picture") == []
    assert _rules("[img width=32]res://icons/key.png[/img] Open res://x") == ["leak"]


# -- what each file gives the rules -----------------------------------------------------


def test_gdscript_strings_and_comments_are_read_with_their_escapes() -> None:
    text = _label('label.text = "\\U01F680 Go"  # lit\n\tvar raw := r"\\n"\n\t# alone')
    parts = chk.split_gd(text)
    assert parts.literals == [(5, f"{ROCKET} Go"), (6, "\\n")]
    assert parts.comments == [(5, "# lit"), (7, "# alone")]
    assert parts.alone == {7}
    multi = chk.split_gd('var help := """one\n\\U01F680 two"""  # slop-ok: on the win screen\n')
    assert multi.literals == [(1, "one"), (2, f"{ROCKET} two")]
    # Godot joins a UTF-16 surrogate pair into one character.
    assert chk._unescape("\\uD83D\\uDE80 Go") == f"{ROCKET} Go"
    assert chk._unescape("\\uD83D Go") == "\ufffd Go"
    # Past U+10FFFF there is no character: the escape stays as written.
    assert chk._unescape("\\U110000") == "\\U110000"


def test_resource_po_and_csv_texts() -> None:
    scene = (
        '[node name="A" type="Label"]\ntext = "Line \\"one\\"\nand two"\n'
        'item_0/text = "Sword"\npopup/item_3/text = "Bow"\nname = "Label"\n'
    )
    assert chk.resource_texts(scene) == [
        (2, 'Line "one"\nand two'),
        (4, "Sword"),
        (5, "Bow"),
    ]
    po = 'msgid ""\nmsgstr "Language: fr\\n"\n\nmsgid "Play"\nmsgstr ""\n"Jouer"\n'
    assert chk.po_texts(po) == [(4, "Play"), (5, "Jouer")]
    table = 'keys,en,fr\nPLAY,Play,Jouer\nQUIT,"Two\nlines",Quitter\n'
    assert chk.csv_texts(table) == [(2, "Play"), (2, "Jouer"), (3, "Two\nlines"), (3, "Quitter")]


def test_project_text() -> None:
    settings = (
        '[application]\n\nconfig/name="My Game"\nconfig/description="Adventure awaits"\n'
        '[other]\n\nconfig/name="Not the window"\n'
    )
    assert chk.project_texts(settings) == [(3, "My Game", True), (4, "Adventure awaits", False)]


# -- the command line -------------------------------------------------------------------


def test_a_clean_project_passes_with_the_ok_line(tmp_path: Path, capsys) -> None:
    root = _project(tmp_path, {"scripts/a.gd": _label('label.text = "Light the lamps"')})
    code, out = _run(root, capsys)
    assert code == 0
    assert out == ["slop: ok (1 files, 0 marks)"]


def test_each_rule_fails_the_run(tmp_path: Path, capsys) -> None:
    root = _project(
        tmp_path,
        {
            "scripts/a.gd": _label(f'label.text = "{ROCKET} Play"'),
            "scripts/e.gd": 'const FLOOR: Color = Color("2f3542")\n',
            "scripts/f.gd": _label("pass  # slop-ok: too short"),
            "ui/b.tscn": _scene("lorem ipsum"),
            "ui/c.tscn": _scene("Open res://x.tscn"),
        },
    )
    code, out = _run(root, capsys)
    assert code == 1
    assert [line.split(": ")[1] for line in out[:-1]] == [
        "emoji",
        "palette",
        "mark",
        "filler",
        "leak",
    ]
    assert out[0] == f"scripts/a.gd:5: emoji: U+1F680 in a string. {EMOJI_FIX}"
    assert out[-1] == "5 finding(s). Each rule and its fix: docs/slop.md"


def test_judgement_is_left_to_the_review(tmp_path: Path, capsys) -> None:
    # docs/slop.md, The review: text that code shows, hype, praise, comments, test names,
    # looping UI and Markdown are read by an agent, not by this gate.
    code_text = "\n".join(
        [
            "extends Button",
            "",
            "",
            "func _ready() -> void:",
            '\ttext = "Label"',
            '\t_status.text = "Saved to user://save.cfg"',
            '\t_title.text = "Adventure awaits!"',
            '\t_toast.text = "Great job!"',
            "\t# as you asked, the button pulses",
            "\tcreate_tween().set_loops()",
            "",
        ]
    )
    files = {
        "ui/play.gd": code_text,
        "ui/hud.tscn": _scene("Adventure awaits!"),
        "test/unit/test_play.gd": "func test_basic() -> void:\n\tpass\n",
        "README.md": f"A robust tool {ROCKET}\n",
    }
    assert _run(_project(tmp_path, files), capsys) == (0, ["slop: ok (3 files, 0 marks)"])


def test_near_misses_pass_the_run(tmp_path: Path, capsys) -> None:
    root = _project(
        tmp_path,
        {
            "scripts/a.gd": _label('suit.text = "\u2660 \u2713"  # \u2192 the next suit'),
            "ui/a.tscn": _scene("[Enter] Confirm"),
            "ui/b.tscn": _scene("Seed: 4471"),
            "ui/c.tscn": _scene("Made with Godot"),
            "ui/d.tscn": _scene("Untitled"),
        },
    )
    code, out = _run(root, capsys)
    assert (code, out) == (0, ["slop: ok (5 files, 0 marks)"])


def test_an_emoji_anywhere_in_a_script_fails(tmp_path: Path, capsys) -> None:
    body = _label(f'print("{ROCKET} ready")\n\tvar key := &"x"  # done \u2705')
    code, out = _run(_project(tmp_path, {"scripts/a.gd": body}), capsys)
    assert code == 1
    assert out[:-1] == [
        f"scripts/a.gd:5: emoji: U+1F680 in a string. {EMOJI_FIX}",
        f"scripts/a.gd:6: emoji: U+2705 in a comment. {EMOJI_FIX}",
    ]


def test_gradient_stops_and_3d_materials_are_not_a_palette(tmp_path: Path, capsys) -> None:
    # The corpus run: godot-demo-projects 3d/procedural_materials has a marble gradient
    # stop on #212529, and tps-demo a bullet emission on #007cff (bootstrap #007bff).
    stops = "colors = PackedColorArray(0.128, 0.145067, 0.16, 1, 1, 1, 1, 1)\n"
    material = (
        '[gd_resource type="StandardMaterial3D" format=3]\n\n'
        f'[sub_resource type="Gradient" id="g"]\n{stops}\n'
        "[resource]\nemission = Color(0, 0.486275, 1, 1)\n"
    )
    gradient = f'[gd_resource type="Gradient" format=3]\n\n[resource]\n{stops}'
    scene = (
        '[gd_scene format=3]\n\n[sub_resource type="ORMMaterial3D" id="m"]\n'
        "albedo_color = Color(0.128, 0.145067, 0.16, 1)\n\n"
        '[sub_resource type="StyleBoxFlat" id="s"]\nbg_color = Color(0.128, 0.145067, 0.16, 1)\n'
    )
    files = {"marble.tres": material, "ramp.tres": gradient, "hud.tscn": scene}
    code, out = _run(_project(tmp_path, files), capsys)
    assert code == 1
    assert [line.split(": ")[0:2] for line in out[:-1]] == [["hud.tscn:7", "palette"]]


def test_a_translation_csv_is_read_only_with_its_import(tmp_path: Path, capsys) -> None:
    files = {"text/strings.csv": "keys,en\nPLAY,Lorem ipsum\n", "scripts/a.gd": CLEAN}
    root = _project(tmp_path, files)
    assert _run(root, capsys) == (0, ["slop: ok (1 files, 0 marks)"])
    _project(root, {"text/strings.csv.import": '[remap]\n\nimporter="csv_translation"\n'})
    code, out = _run(root, capsys)
    assert code == 1 and out[0].startswith('text/strings.csv:2: filler: "Lorem ipsum"')


def test_project_godot_is_player_text(tmp_path: Path, capsys) -> None:
    settings = f'[application]\n\nconfig/name="Lamp {ROCKET}"\n'
    root = _project(tmp_path, {"project.godot": settings, "scripts/a.gd": CLEAN})
    code, out = _run(root, capsys)
    assert code == 1 and out[0].startswith("project.godot:3: emoji: U+1F680")
    assert _run(root, capsys, "scripts") == (0, ["slop: ok (1 files, 0 marks)"])
    code, out = _run(root, capsys, "project.godot")
    assert code == 1 and out[0].startswith("project.godot:3: emoji")


def test_the_window_title_is_shown_and_the_description_read_for_emoji(
    tmp_path: Path, capsys
) -> None:
    for name in ("My Game", "New Game Project", "Saved to user://x"):
        settings = (
            f'[application]\n\nconfig/name="{name}"\nconfig/description="Built with GDScript"\n'
        )
        root = _project(tmp_path, {"project.godot": settings, "scripts/a.gd": CLEAN})
        code, out = _run(root, capsys)
        assert code == 1 and out[0].startswith("project.godot:3: "), name
        assert len(out) == 2, out
    settings = f'[application]\n\nconfig/name="Lantern Keeper"\nconfig/description="Lit {ROCKET}"\n'
    _project(tmp_path, {"project.godot": settings})
    code, out = _run(tmp_path, capsys)
    assert code == 1 and out[:-1] == [
        f"project.godot:4: emoji: U+1F680 in player text. {EMOJI_FIX}"
    ]


def test_kit_code_addons_and_the_tests_folder(tmp_path: Path, capsys) -> None:
    bad = _label(f'label.text = "{ROCKET}"')
    files = {
        "addons/thing/a.gd": bad,
        "tools/b.gd": bad,
        "test/unit/test_c.gd": f'const C := Color("2f3542")\n# lit {ROCKET}\n',
        "test/unit/fixture.tscn": _scene("Label"),
        "scripts/d.gd": CLEAN,
    }
    kit = {"source": {"exclude": ["addons"], "include": ["addons/thing"]}}
    root = _project(tmp_path, files, kit)
    code, out = _run(root, capsys)
    assert code == 1
    assert out[:-1] == [f"test/unit/test_c.gd:2: emoji: U+1F680 in a comment. {EMOJI_FIX}"]
    code, out = _run(root, capsys, "addons/thing", "tools")
    assert code == 1 and out == []


def test_marks(tmp_path: Path, capsys) -> None:
    lines = [
        "extends Node2D",
        "",
        "",
        "func _ready() -> void:",
        f'\ta.text = "{ROCKET}"  # slop-ok: debug overlay only',
        "\t# slop-ok: the level editor shows this",
        f'\tb.text = "{ROCKET}"',
        "\tpass",
        f'\td.text = "{ROCKET}"  # slop-ok: two words',
        '\tc.modulate = Color("6366f1")  # slop-ok: the boss palette line',
        "",
    ]
    root = _project(tmp_path, {"scripts/a.gd": "\n".join(lines)})
    code, out = _run(root, capsys)
    assert code == 1
    assert out[:-1] == [
        f"scripts/a.gd:9: emoji: U+1F680 in a string. {EMOJI_FIX}",
        "scripts/a.gd:9: mark: slop-ok needs a reason of three words or more that names the "
        "event, state or owner decision",
    ]
    lines[8] = f'\td.text = "{ROCKET}"  # slop-ok: shown in the credits'
    (root / "scripts" / "a.gd").write_text("\n".join(lines), encoding="utf-8")
    code, out = _run(root, capsys, "--marks")
    assert code == 0
    assert out == [
        "scripts/a.gd:5: mark: debug overlay only",
        "scripts/a.gd:6: mark: the level editor shows this",
        "scripts/a.gd:9: mark: shown in the credits",
        "scripts/a.gd:10: mark: the boss palette line",
        "slop: ok (1 files, 4 marks)",
    ]


def test_a_trailing_mark_covers_only_its_own_line(tmp_path: Path, capsys) -> None:
    lines = [
        'const FLOOR := Color("2f3542")  # slop-ok: the owner picked this floor',
        'const WALL := Color("6366f1")',
        "# slop-ok: the owner picked the roof",
        'const ROOF := Color("0f172a")',
        "",
    ]
    root = _project(tmp_path, {"scripts/c.gd": "\n".join(lines)})
    code, out = _run(root, capsys, "--marks")
    assert code == 1
    assert [line.split(": ")[0:2] for line in out[:-1]] == [
        ["scripts/c.gd:2", "palette"],
        ["scripts/c.gd:1", "mark"],
        ["scripts/c.gd:3", "mark"],
    ]


def test_file_content_never_makes_a_usage_error(tmp_path: Path, capsys, monkeypatch) -> None:
    body = _label('const GLYPH := "\\U110000"\n\tlabel.text = "\\uD83D\\uDE80 Launch"')
    root = _project(tmp_path, {"scripts/esc.gd": body, "scripts/ok.gd": CLEAN})
    code, out = _run(root, capsys)
    assert code == 1 and out[:-1] == [f"scripts/esc.gd:6: emoji: U+1F680 in a string. {EMOJI_FIX}"]
    real = chk.scan_code

    def broken(path: Path, config: kit_config.KitConfig) -> chk.FileScan | None:
        if path.name == "esc.gd":
            raise ValueError("bad byte")
        return real(path, config)

    monkeypatch.setattr(chk, "scan_code", broken)
    code, out = _run(root, capsys)
    assert code == 1
    assert out == ["scripts/esc.gd: cannot scan: bad byte", "slop: FAIL (1 files)"]


def test_a_large_scene_and_script_scan_in_linear_time(tmp_path: Path, capsys) -> None:
    # The review timed 4.7 s for a 3000-line built-in script and 37 s for a 4.7 MB scene:
    # each line counted from the start of the file. About 1 MB here; the bound is generous.
    nodes = "".join(
        f'[node name="N{i}" type="Label" parent="."]\nmodulate = Color(0.2, 0.4, 0.6, 1)\n'
        f'text = "Lamp {i}"\n\n'
        for i in range(7000)
    )
    source = "\n".join(f"\tvar lamp_{i}: int = {i}  # the lamp count" for i in range(6000))
    scene = (
        '[gd_scene format=3]\n\n[sub_resource type="GDScript" id="s"]\n'
        f'script/source = "extends Node\n\nfunc _ready() -> void:\n{source}\n"\n\n'
        '[node name="Root" type="Node2D"]\n\n' + nodes
    )
    script = "".join(f'const LINE_{i} := "Lamp {i}"  # the lamp name\n' for i in range(12000))
    root = _project(tmp_path, {"big.tscn": scene, "big.gd": script})
    assert len(scene) + len(script) > 1_000_000
    started = time.perf_counter()
    code, out = _run(root, capsys)
    elapsed = time.perf_counter() - started
    assert (code, out) == (0, ["slop: ok (2 files, 0 marks)"])
    assert elapsed < 5.0, f"{elapsed:.1f} s"


def test_the_allowlist_is_per_rule_and_must_not_go_stale(tmp_path: Path, capsys) -> None:
    files = {
        "ui/menu.tscn": _scene("Label"),
        "ui/hud.tscn": _scene("Saved to user://slot1"),
        ALLOWLIST: "# why\nui/menu.tscn | filler | the editor preview shows it\n"
        "ui/ | leak | the debug build shows its save folder\n",
    }
    root = _project(tmp_path, files)
    assert _run(root, capsys) == (0, ["slop: ok (2 files, 0 marks)"])
    _project(root, {"ui/menu.tscn": _scene("Leech")})
    code, out = _run(root, capsys)
    assert code == 1
    assert out == [
        f"{ALLOWLIST}: stale entry (no filler finding left), remove it: ui/menu.tscn | filler",
        "slop: FAIL (2 files)",
    ]
    assert _run(root, capsys, "ui") == (0, ["slop: ok (2 files, 0 marks)"])
    # The leak entry does not exempt another rule in the same folder.
    _project(root, {"ui/hud.tscn": _scene("New Label")})
    code, out = _run(root, capsys, "ui")
    assert code == 1 and out[0].startswith('ui/hud.tscn:3: filler: "New Label"')


@pytest.mark.parametrize(
    ("line", "error"),
    [
        ("scripts/a.gd | filler", "entry needs `path | rule | reason`"),
        ("scripts/a.gd | filler |  ", "entry needs `path | rule | reason`"),
        ("scripts/a.gd | sparkle | why not", "unknown rule 'sparkle'"),
        ("scripts/a.gd | mark | no reason needed", "the mark rule cannot be listed"),
    ],
)
def test_a_bad_allowlist_line_is_exit_2(tmp_path: Path, capsys, line: str, error: str) -> None:
    root = _project(tmp_path, {"scripts/a.gd": CLEAN, ALLOWLIST: line + "\n"})
    assert chk.main([], root=root) == 2
    err = capsys.readouterr().err
    assert err.count("\n") == 1 and error in err


def test_no_file_bad_path_slashes_and_root(tmp_path: Path, capsys) -> None:
    empty = _project(tmp_path / "empty", {"readme.txt": "", "README.md": "A page.\n"})
    assert chk.main([], root=empty) == 1
    assert capsys.readouterr().err == "slop: no file to scan\n"
    root = _project(tmp_path / "game", {"scripts/game/a.gd": _label(f'a.text = "{ROCKET}"')})
    assert chk.main(["nowhere"], root=root) == 2
    assert "does not exist" in capsys.readouterr().err
    for spelled in ("scripts/game", "scripts\\game", "scripts\\game\\a.gd", str(root / "scripts")):
        code, out = _run(root, capsys, spelled)
        assert code == 1 and out[0].startswith("scripts/game/a.gd:5: emoji"), spelled
    code, out = _run(tmp_path, capsys, "--root", str(root))
    assert code == 1 and out[0].startswith("scripts/game/a.gd:5: emoji")
    assert chk.main(["--root", str(tmp_path / "missing")], root=root) == 2
    assert "--root is not a folder" in capsys.readouterr().err


def test_an_allowlist_path_with_a_leading_dot_slash_hides_and_goes_stale(
    tmp_path: Path, capsys
) -> None:
    files = {
        "ui/menu.tscn": _scene("Label"),
        ALLOWLIST: ".\\ui/menu.tscn | filler | the editor preview shows it\n",
    }
    root = _project(tmp_path, files)
    assert _run(root, capsys) == (0, ["slop: ok (1 files, 0 marks)"])
    _project(root, {"ui/menu.tscn": _scene("Leech")})
    code, out = _run(root, capsys)
    assert code == 1
    assert out[0] == (
        f"{ALLOWLIST}: stale entry (no filler finding left), remove it: ui/menu.tscn | filler"
    )


def test_an_allowlist_that_cannot_be_read_is_exit_2(tmp_path: Path, capsys, monkeypatch) -> None:
    root = _project(tmp_path, {"scripts/a.gd": CLEAN, ALLOWLIST: "scripts/ | filler | why\n"})

    def locked(path: Path) -> list[tuple[str, str, str]]:
        raise PermissionError(f"{path.name}: in use by another process")

    monkeypatch.setattr(chk, "load_allowlist", locked)
    assert chk.main([], root=root) == 2
    err = capsys.readouterr().err
    assert err == "slop_allowlist.txt: in use by another process\n"


def test_a_mark_on_the_line_of_a_multi_line_string_covers_it(tmp_path: Path, capsys) -> None:
    body = f'const HELP := """Light the lamps\nthen {ROCKET}"""  # slop-ok: the win screen icon\n'
    root = _project(tmp_path, {"scripts/help.gd": body})
    assert _run(root, capsys) == (0, ["slop: ok (1 files, 1 marks)"])
    _project(root, {"scripts/help.gd": body.replace("  # slop-ok: the win screen icon", "")})
    code, out = _run(root, capsys)
    assert code == 1 and out[0].startswith("scripts/help.gd:2: emoji")


def test_the_allowlist_matches_a_path_in_any_letter_case(tmp_path: Path, capsys) -> None:
    """On every file system: one rule hides a finding and keeps its entry from going stale."""
    files = {
        "scenes/menu.tscn": _scene("Label"),
        ALLOWLIST: "Scenes/ | filler | the editor preview shows it\n",
    }
    assert _run(_project(tmp_path, files), capsys) == (0, ["slop: ok (1 files, 0 marks)"])


def test_a_file_that_cannot_be_read_is_named(tmp_path: Path, capsys, monkeypatch) -> None:
    root = _project(tmp_path, {"scripts/locked.gd": CLEAN})
    real = chk._read

    def locked(path: Path) -> str:
        if path.name == "locked.gd":
            raise PermissionError("in use by another process")
        return real(path)

    monkeypatch.setattr(chk, "_read", locked)
    code, out = _run(root, capsys)
    assert code == 1
    assert out == [
        "scripts/locked.gd: cannot scan: in use by another process",
        "slop: FAIL (0 files)",
    ]
