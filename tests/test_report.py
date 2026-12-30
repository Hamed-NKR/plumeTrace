"""The table blocks of the pages against the list in ``config/report.toml``."""

from pathlib import Path

import pytest

from plumetrace import config, report, schema

FIRST = "<!-- table:first -->\nold\n<!-- /table -->\n"
SECOND = "<!-- table:second -->\nold\n<!-- /table -->\n"
PAGE = f"start\n\n{FIRST}\nbetween\n\n{SECOND}\nend\n"
NEW = PAGE.replace("old", "new")


@pytest.fixture
def page(tmp_path, monkeypatch):
    """A page with two tables, both of which read "new" once they are written."""
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setitem(config.load("report"), "pages", {"page.md": ["first", "second"]})
    monkeypatch.setattr(report, "BLOCKS", dict.fromkeys(("first", "second", "third"), lambda: "new"))
    path = tmp_path / "page.md"
    path.write_text(PAGE, encoding="utf-8", newline="\n")
    return path


def test_every_page_holds_its_tables():
    for page, tables in config.load("report")["pages"].items():
        assert report._wrong_blocks((config.ROOT / page).read_text(encoding="utf-8"), tables) == "", page


def test_schema_lists_the_tables_that_the_code_writes():
    assert sorted(schema.PAGE_TABLE.choices) == sorted(report.BLOCKS)


def test_tables_are_filled_and_the_text_around_them_is_kept(page, capsys):
    assert report.stale() == ["page.md"]
    report.build()
    assert page.read_bytes() == NEW.encode()
    assert report.stale() == []
    report.build()
    assert capsys.readouterr().out == (
        "tables: page.md: 2 table block(s) updated\ntables: page.md: 2 table block(s) current\n"
    )


@pytest.mark.parametrize(
    ("old", "new", "problem"),
    [
        ("<!-- table:first -->\n", "", "no complete block for first"),
        (FIRST, "", "no complete block for first"),
        ("<!-- table:second -->", "<!--table:second-->", "no complete block for second"),
        # Without its closing marker the first block would run on to the end of the second.
        (FIRST, "<!-- table:first -->\nnew\n", "no complete block for first"),
        (SECOND, "<!-- table:second -->\nnew\n", "no complete block for second"),
        ("end\n", FIRST, "one block too many for first"),
        ("end\n", FIRST.replace("first", "third"), "one block too many for third"),
        # A marker inside a block would be overwritten with the text around it.
        (
            FIRST,
            FIRST.replace("old\n", "old\n<!-- table:third -->\n"),
            "no complete block for first and one block too many for third",
        ),
        ("between", "<!-- table:third -->", "a table marker without its partner"),
        ("end\n", "<!-- /table -->\n", "a table marker without its partner"),
        (FIRST, FIRST.replace("old\n", "old\n<!--\ttable:third\n-->\n"), "no complete block for first"),
        ("table:first", "table:other", "no complete block for first and one block too many for other"),
    ],
)
def test_page_without_its_tables_is_stale_and_left_as_it_is(page, capsys, old, new, problem):
    text = NEW.replace(old.replace("old", "new"), new.replace("old", "new"))
    assert text != NEW
    page.write_text(text, encoding="utf-8", newline="\n")
    assert report.stale() == ["page.md"]
    report.build()
    assert page.read_bytes() == text.encode()
    assert capsys.readouterr().out == (
        f"tables: PROBLEM: page.md has {problem}, by the list in config/report.toml, and is left as it is\n"
    )


def test_other_comments_on_a_page_are_no_markers(page):
    comments = "<!-- table of contents -->\n<!-- table: units are kg/h -->\n<!-- table -->"
    page.write_text(PAGE.replace("between", comments), encoding="utf-8")
    report.build()
    assert report.stale() == []


def test_interrupt_leaves_the_page_as_it_was(page, monkeypatch):
    whole = Path.write_bytes

    def stop_half_way(path, content):
        whole(path, content[: len(content) // 2])
        raise KeyboardInterrupt

    monkeypatch.setattr(Path, "write_bytes", stop_half_way)
    with pytest.raises(KeyboardInterrupt):
        report.build()
    assert page.read_bytes() == PAGE.encode()


def test_missing_page_is_named(page, capsys):
    page.unlink()
    report.build()
    assert capsys.readouterr().out == "tables: PROBLEM: page.md is missing\n"
    assert report.stale() == ["page.md"]
