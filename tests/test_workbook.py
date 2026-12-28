"""The workbook step up to the point where Excel is needed."""

import re
import zipfile

import pytest

from plumetrace import config, inventory, workbook
from plumetrace.schema import ConfigError


@pytest.mark.parametrize("mark", ["'", "\u2018", "\u2019", "\u201a", "\u201b"])
def test_apostrophe_stays_inside_the_quoted_text(monkeypatch, mark):
    # PowerShell reads any of these marks as the end of a quoted text, and a doubled one as part of it.
    monkeypatch.setattr(workbook, "AUTHOR", f"A{mark}B $(C) `D")
    monkeypatch.setattr(workbook, "TITLE", f"{mark}Plan{mark} of __AUTHOR__")
    script = workbook._save_script()
    assert f"SetProp 'Author' 'A{mark}{mark}B $(C) `D'\n" in script
    assert f"SetProp 'Title' '{mark}{mark}Plan{mark}{mark} of __AUTHOR__'\n" in script
    assert f"Workbooks.Open('{str(workbook.PATH).replace(mark, mark * 2)}')" in script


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
    monkeypatch.setattr(workbook, "PATH", path)
    monkeypatch.setattr(workbook, "AUTHOR", "A&B O'C")
    monkeypatch.setattr(workbook, "load_workbook", lambda path, data_only: book)
    assert workbook.verify({("Sheet", "A1"): 2.0}) == (1, 0.0, problems)


@pytest.mark.parametrize(
    ("source", "parameter"), [(inventory.GEN_SOURCE, "fuel_rate"), (config.site()["boiler"]["id"], "Fd")]
)
def test_register_row_that_the_workbook_cannot_use_is_named(tmp_path, monkeypatch, source, parameter):
    # The inventory functions read the same rows, so they get the full register here.
    rows = inventory.register()
    generator = {load: inventory.generator_case(load) for load in config.site()["generator"]["loads_percent"]}
    boiler = inventory.boiler_case()
    monkeypatch.setattr(inventory, "generator_case", generator.get)
    monkeypatch.setattr(inventory, "boiler_case", lambda: boiler)
    monkeypatch.setattr(workbook, "PATH", tmp_path / "book.xlsx")
    key = (source, parameter, "100")
    for changed in ({k: row for k, row in rows.items() if k != key}, rows | {key: rows[key] | {"unit": "L"}}):
        monkeypatch.setattr(inventory, "register", lambda changed=changed: changed)
        with pytest.raises(ConfigError, match=f"source '{source}', parameter '{parameter}' and load 100"):
            workbook.build_file()
    assert not workbook.PATH.exists()
