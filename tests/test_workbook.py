"""The workbook step up to the point where Excel is needed."""

import math
import re
import zipfile
from collections import defaultdict

import pytest
from openpyxl import load_workbook

from plumetrace import config, inventory, workbook
from plumetrace.schema import ConfigError


@pytest.fixture
def built(tmp_path, monkeypatch):
    """The workbook as the step writes it for Excel, in a folder of its own, and the values its checked cells must hold."""

    def build():
        monkeypatch.setattr(workbook, "path", lambda: tmp_path / "new" / "book.xlsx")
        expected = workbook.build_file()
        return load_workbook(workbook.path()), expected

    return build


def look(cell):
    """What a cell holds and how it is shown, or None for an empty one. Excel leaves out empty texts."""
    if cell.value in (None, ""):
        return None
    font, fill, place = cell.font, cell.fill, cell.alignment
    colour = font.color.rgb[-6:] if font.color and isinstance(font.color.rgb, str) else None
    style = (cell.number_format, font.name, font.sz, bool(font.b), colour, fill.fill_type, str(fill.fgColor.rgb)[-6:])
    return (cell.value, *style, bool(place.wrap_text), place.vertical)


def widths(sheet):
    """The width of each column, which Excel stores once for a run of equal ones."""
    return {
        number: dimension.width
        for dimension in sheet.column_dimensions.values()
        for number in range(dimension.min, dimension.max + 1)
    }


def test_workbook_of_the_case_is_the_saved_one(built):
    saved, (book, _) = load_workbook(config.INVENTORY / workbook.path().name), built()
    assert book.sheetnames == saved.sheetnames
    for sheet in book:
        assert widths(sheet) == widths(saved[sheet.title])
        cells = {cell.coordinate: look(cell) for row in sheet for cell in row if look(cell)}
        assert cells == {cell.coordinate: look(cell) for row in saved[sheet.title] for cell in row if look(cell)}
    mine = book.properties
    assert (mine.creator, mine.lastModifiedBy, mine.title) == (workbook.author(), workbook.author(), workbook.title())
    assert not any((mine.subject, mine.description, mine.keywords, mine.category, mine.contentStatus, mine.version))


def worked_out(book, sheet, cell):
    """The number of a cell, from its formula and the cells it names."""
    value = book[sheet][cell].value
    if not isinstance(value, str):
        return value
    text = value.removeprefix("=").replace("^", "**").replace("PI()", repr(math.pi))
    names = r"(?:(\w+)!)?\$?\b([A-Z]+)\$?(\d+)\b"
    formula = re.sub(names, lambda m: repr(worked_out(book, m[1] or sheet, m[2] + m[3])), text)
    return eval(formula, {"__builtins__": {}})


@pytest.mark.parametrize("other", [False, True], ids=["as configured", "other loads and pollutants"])
def test_formula_of_each_checked_cell_gives_the_value_of_the_inventory(built, monkeypatch, other):
    if other:
        monkeypatch.setitem(config.site()["generator"], "loads_percent", [75, 100])
        monkeypatch.setattr(inventory, "generator_pollutants", lambda: ["CO", "NOx"])
        monkeypatch.setattr(inventory, "boiler_pollutants", lambda: ["CO"])
    book, expected = built()
    loads, engine, boiler = (
        config.site()["generator"]["loads_percent"],
        inventory.generator_pollutants(),
        inventory.boiler_pollutants(),
    )
    annual = (len(engine) + 1) * len(inventory.generator_activities()) + len(boiler)
    assert len(expected) == len(loads) * (len(engine) + 4) + len(boiler) + 2 + annual
    for (sheet, cell), value in expected.items():
        near = {"abs": 5.1e-6} if sheet == "Annual" else {"rel": 1e-9}  # the annual totals are rounded to five decimals
        assert worked_out(book, sheet, cell) == pytest.approx(value, **near), (sheet, cell)


def test_places_follow_the_loads_and_the_pollutants(built, monkeypatch):
    monkeypatch.setitem(config.site()["generator"], "loads_percent", [75, 100])
    monkeypatch.setattr(inventory, "generator_pollutants", lambda: ["CO", "NOx"])
    monkeypatch.setattr(inventory, "boiler_pollutants", lambda: ["CO"])
    book, expected = built()
    # CO, NOx and SO2 in g/s stand in rows 15 to 17 and in kg/h in rows 19 to 21, before the exhaust.
    assert {cell for sheet, cell in expected if sheet == "Generator"} == {
        f"{c}{r}" for c in "BC" for r in (15, 16, 17, 23, 24, 25)
    }
    assert {cell for sheet, cell in expected if sheet == "Boiler"} == {"B8", "B15", "B16"}
    generator, annual = book["Generator"], book["Annual"]
    labels = ["CO rate", "NOx rate", "SO2 rate"]
    assert [generator[f"A{r}"].value for r in (15, 16, 17, 19, 20, 21)] == labels * 2
    assert [generator[f"C{r}"].value for r in (19, 20, 21)] == ["=C15*3.6", "=C16*3.6", "=C17*3.6"]
    assert generator["C16"].value == "=C8*C3/3600"
    # The annual totals take the column of the annual load, one row per activity, and the boiler comes last.
    activities = len(inventory.generator_activities())
    cells = [f"=Generator!C{r}" for r in (15, 16, 17) for _ in range(activities)] + ["=Boiler!B8"]
    assert [row[3].value for row in annual.iter_rows(min_row=2)] == cells
    assert {cell for sheet, cell in expected if sheet == "Annual"} == {f"G{r}" for r in range(2, 2 + len(cells))}


def test_workbook_of_one_generator_without_a_boiler(built, monkeypatch, no_boiler):
    monkeypatch.setitem(config.site()["generator"], "unit", config.site()["generator"]["unit"][:1])
    book, expected = built()
    assert book.sheetnames == ["Read me", "Constants", "Generator", "Annual", "Evidence", "Documents"]
    lines = [row[0].value for row in book["Read me"]]
    assert lines[1] == "Hypothetical site: one standby diesel generator set."
    assert lines[4] == "Sheets: Constants, Generator (by load), Annual, Evidence, Documents."
    written = [str(cell.value) for name in book.sheetnames[:4] for row in book[name] for cell in row]
    assert not [text for text in written if "boiler" in text.lower()]
    assert {row[0].value for row in book["Annual"].iter_rows(min_row=2)} == {"generator"}
    activities = len(inventory.generator_activities())
    assert [sheet for sheet, _ in expected].count("Annual") == (len(inventory.generator_pollutants()) + 1) * activities
    for (sheet, cell), value in expected.items():
        near = {"abs": 5.1e-6} if sheet == "Annual" else {"rel": 1e-9}
        assert worked_out(book, sheet, cell) == pytest.approx(value, **near), (sheet, cell)


def test_sulphur_balance_has_its_own_row_beside_a_factor_for_so2(monkeypatch):
    monkeypatch.setattr(inventory, "generator_pollutants", lambda: ["NOx", "SO2"])
    sheet, rows = workbook.Workbook().active, workbook._GeneratorRows(["NOx", "SO2"])
    workbook._generator_formulas(sheet, defaultdict(str), ["B"], rows)
    assert [sheet.cell(r, 2).value for r in rows.kg_per_h] == ["=B15*3.6", "=B16*3.6", "=B17*3.6"]
    assert rows.rate_of == {"NOx": 15, "SO2": 17}


@pytest.mark.parametrize("mark", ["'", "\u2018", "\u2019", "\u201a", "\u201b"])
def test_apostrophe_stays_inside_the_quoted_text(monkeypatch, mark):
    # PowerShell reads any of these marks as the end of a quoted text, and a doubled one as part of it.
    monkeypatch.setattr(workbook, "author", lambda: f"A{mark}B $(C) `D")
    monkeypatch.setattr(workbook, "title", lambda: f"{mark}Plan{mark} of __AUTHOR__")
    script = workbook._save_script()
    assert f"SetProp 'Author' 'A{mark}{mark}B $(C) `D'\n" in script
    assert f"SetProp 'Title' '{mark}{mark}Plan{mark}{mark} of __AUTHOR__'\n" in script
    assert f"Workbooks.Open('{str(workbook.path()).replace(mark, mark * 2)}')" in script


def test_script_of_the_case_has_no_name_left_to_fill_in():
    assert not re.search(r"__[A-Z]+__", workbook._save_script())


@pytest.mark.parametrize(
    ("written", "problems"),
    [
        ("A&amp;B O'C", []),
        ("A&amp;B O&apos;C", []),
        ("A&#38;B O&#39;C", []),
        ("A&amp;B OC", ["author or last author is not the owner"]),
        ("Someone", ["author or last author is not the owner"]),
    ],
)
def test_author_is_read_as_xml_writes_it(tmp_path, monkeypatch, written, problems):
    path = tmp_path / "book.xlsx"
    book = workbook.Workbook()
    book.active["A1"] = 2.0
    book.save(tmp_path / "plain.xlsx")
    core = (
        '<x xmlns:dc="urn:one" xmlns:cp="urn:two"><dc:title>&lt;dc:creator&gt;A&amp;B O\'C&lt;/dc:creator&gt;</dc:title>'
        f'<dc:creator xml:space="preserve">{written}</dc:creator><cp:lastModifiedBy>{written}</cp:lastModifiedBy></x>'
    )
    parts = {"docProps/core.xml": core, "docProps/app.xml": "<x/>"}
    with zipfile.ZipFile(tmp_path / "plain.xlsx") as source, zipfile.ZipFile(path, "w") as target:
        for name in source.namelist():
            target.writestr(name, parts.get(name) or source.read(name))
    monkeypatch.setattr(workbook, "path", lambda: path)
    monkeypatch.setattr(workbook, "author", lambda: "A&B O'C")
    monkeypatch.setattr(workbook, "load_workbook", lambda path, data_only: book)
    assert workbook.verify({("Sheet", "A1"): 2.0}) == (1, 0.0, problems)


@pytest.mark.parametrize(
    ("source", "parameter"), [(inventory.generator_source(), "fuel_rate"), (config.site()["boiler"]["id"], "Fd")]
)
def test_register_row_that_the_workbook_cannot_use_is_named(tmp_path, monkeypatch, source, parameter):
    # The inventory functions read the same rows, so they get the full register here.
    rows = inventory.register()
    generator = {load: inventory.generator_case(load) for load in config.site()["generator"]["loads_percent"]}
    boiler = inventory.boiler_case()
    monkeypatch.setattr(inventory, "generator_case", generator.get)
    monkeypatch.setattr(inventory, "boiler_case", lambda: boiler)
    monkeypatch.setattr(workbook, "path", lambda: tmp_path / "book.xlsx")
    key = (source, parameter, "100")
    for changed in ({k: row for k, row in rows.items() if k != key}, rows | {key: rows[key] | {"unit": "L"}}):
        monkeypatch.setattr(inventory, "register", lambda changed=changed: changed)
        with pytest.raises(ConfigError, match=f"source '{source}', parameter '{parameter}' and load 100"):
            workbook.build_file()
    assert not workbook.path().exists()
