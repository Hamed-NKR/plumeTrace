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
    monkeypatch.setattr(config, "CASE", tmp_path)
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


@pytest.mark.parametrize(("units", "engines"), [(4, "Four engines"), (1, "One engine")])
def test_page_labels_name_the_engines_and_the_boiler(monkeypatch, units, engines):
    monkeypatch.setitem(config.site()["generator"], "unit", config.site()["generator"]["unit"][:units])
    assert report.scenario_labels("page_label") == {
        "Boiler alone": "Boiler alone",
        "T-sched": "Tests on the monthly schedule, boiler on",
        "T-bound": "A test in any window hour on any day (bound), boiler on",
        "E-bound": f"{engines} in every hour (bound), boiler on",
    }


def test_figure_labels_come_in_the_order_of_the_rows(monkeypatch):
    monkeypatch.setitem(config.site()["scenarios"], "row_order", ["E-bound", "Boiler alone", "T-bound", "T-sched"])
    assert list(report.scenario_labels().items()) == [
        ("E-bound", "Four engines in every hour (bound)"),
        ("Boiler alone", "Boiler alone"),
        ("T-bound", "Test in any window hour (bound)"),
        ("T-sched", "Tests on the monthly schedule"),
    ]


def test_sensitivity_table_has_the_columns_of_the_settings(tmp_path, monkeypatch):
    columns = [{"scenario": "Fleet run", "statistic": "nox_highest_hour", "name": "fleet", "heading": "Fleet, hour"}]
    monkeypatch.setitem(config.load("sensitivity"), "columns", columns)
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    row = {"case": "base", "what_changes": "none", "fleet_nox_highest_hour_ug_m3": 12.3}
    config.write_csv(tmp_path / "sensitivity.csv", [row | {"fleet_nox_highest_hour_change_pct": 0.0}])
    head, _, line = report.sensitivity().splitlines()
    assert head == "| Case | What changes | Fleet, hour |"
    assert line == "| base | none | 12.3 |"


def result(scenario, method, increment):
    """One row of the 1-hour NO2 results, above a baseline of 50 ug/m3 and against an objective of 100 ug/m3."""
    total = increment + 50
    row = {"scenario": scenario, "method": method, "objective": config.site()["objectives_used"]["no2_1h"]}
    return row | {
        "increment_ug_m3": increment,
        "baseline_ug_m3": 50,
        "total_ug_m3": total,
        "total_pct_of_objective": total,
    }


def test_tables_of_a_case_without_a_boiler_do_not_name_one(tmp_path, monkeypatch, no_boiler):
    for name in ("emission_rates", "stack_parameters", "sensitivity"):
        rows = config.read_csv(config.ROOT / "results" / f"{name}.csv")
        kept = [row for row in rows if row.get("source") != "BOIL"]
        kept = [{key: value for key, value in row.items() if not key.startswith("boiler")} for row in kept]
        config.write_csv(tmp_path / f"{name}.csv", kept)
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    config.write_csv(
        tmp_path / "results_summary.csv", [result("T-sched", "Tier 1", 20), result("E-bound", "Tier 2", 40)]
    )
    tables = {name: getattr(report, name)() for name in ("rates", "headline", "sensitivity")}
    assert "boiler" not in "".join(tables.values()).lower()
    assert tables["rates"].count("| Load |") == 1
    rows = [[cell.strip() for cell in line.strip("|").split("|")] for line in tables["headline"].splitlines()[2:]]
    assert [(row[0], row[2], row[4], row[5]) for row in rows] == [
        ("Tests on the monthly schedule", "20.0", "70.0", "70%"),
        ("Four engines in every hour (bound)", "40.0", "90.0", "90%"),
    ]
    assert {line.count("|") for line in tables["sensitivity"].splitlines()} == {6}  # five columns
