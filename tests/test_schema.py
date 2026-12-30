"""The configuration schema, on small synthetic files and on ``config/`` itself."""

import re
import tomllib

import pytest

from plumetrace import aerscreen, config, schema
from plumetrace.schema import Axis, Flag, Named, Number, Row, Table, Text

PLANT = Table(
    {
        "height_m": Number("m", above=0, high=50),
        "units": Number("-", low=1, whole=True),
        "mode": Text(choices=("batch", "steady")),
        "title": Text(fields={"name": "mill", "year": 2030}, required=False),
        "tag": Text(fields={"number": 9}, all_fields=True, becomes=Text(pattern=r"[A-Z0-9]{1,3}", form="a tag")),
        "axis": Axis(Number("m", low=0)),
        "opening": Row(
            Number("hour of the day", low=1, high=24),
            first=Number("hour of the day", high=12),
            last=Number("hour of the day", low=16),
            needs=(12,),
            required=False,
        ),
        "covered": Flag(),
        "hours": Row(Number("h", low=1, high=24, whole=True), rising=True),
        "stack": Row(Table({"id": Text(pattern=r"[A-Z]+", form="an id in capitals")}), distinct=True),
        "share": Named(Number("-", low=0, high=1)),
    }
)
VALID = """
height_m = 12
units = 2
mode = "batch"
covered = true
tag = "G{number}"
axis = [0, 10, 1]
hours = [1, 5, 9]
share = { "PM2.5" = 0.5 }
[[stack]]
id = "A"
[[stack]]
id = "B"
"""


@pytest.fixture
def plant(monkeypatch, tmp_path):
    """Validate one synthetic ``plant.toml``, with ``old`` replaced by ``new`` in the valid text."""
    monkeypatch.setattr(schema, "SCHEMA", {"plant": PLANT})
    monkeypatch.setattr(schema, "REFERENCES", ())

    def run(old="", new=""):
        assert old in VALID
        (tmp_path / "plant.toml").write_text(VALID.replace(old, new, 1), encoding="utf-8")
        return schema.folder_problems(tmp_path)

    return run


def test_valid_file_passes(plant, tmp_path):
    assert plant() == []
    schema.validate(tmp_path)


@pytest.mark.parametrize(
    ("old", "new", "sentence"),
    [
        ("units = 2", "", "plant.toml: units is required and is missing."),
        ("units = 2", "units = 2.0", "plant.toml: units must be a whole number, not a number."),
        ("units = 2", "units = true", "plant.toml: units must be a whole number, not true or false."),
        ("height_m = 12", 'height_m = "12"', "plant.toml: height_m must be a number, not a text."),
        ("height_m = 12", "height_m = 0", "plant.toml: height_m must be above 0 m, not 0."),
        ("height_m = 12", "height_m = 1200", "plant.toml: height_m must be at most 50 m, not 1200."),
        ("height_m = 12", "height_m = nan", "plant.toml: height_m must be a finite number."),
        ("units = 2", "units = 0", "plant.toml: units must be at least 1, not 0."),
        ('"batch"', '"other"', "plant.toml: mode must be one of 'batch', 'steady', not 'other'."),
        ('"batch"', '" "', "plant.toml: mode must not be empty."),
        ("covered = true", "covered = 1", "plant.toml: covered must be true or false, not a whole number."),
        ("units = 2", "units = 2\ncolour = 3", "plant.toml: colour is not a key of the schema."),
        ("[1, 5, 9]", "[1, 25]", "plant.toml: hours (item 2) must be at most 24 h, not 25."),
        ("[1, 5, 9]", "[5, 1]", "plant.toml: hours must rise from each number to the next, not [5, 1]."),
        ("[1, 5, 9]", "[]", "plant.toml: hours must have 1 or more items, not 0."),
        ("[1, 5, 9]", "9", "plant.toml: hours must be a list, not a whole number."),
        ('id = "B"', 'id = "b"', "plant.toml: stack (item 2).id must be an id in capitals, not 'b'."),
        ('id = "B"', "", "plant.toml: stack (item 2).id is required and is missing."),
        ('id = "B"', 'id = "A"', "plant.toml: stack must not repeat 'A'."),
        ("0.5 }", "1.5 }", 'plant.toml: share."PM2.5" must be at most 1, not 1.5.'),
        ('{ "PM2.5" = 0.5 }', "{}", "plant.toml: share must not be empty."),
        (
            "units = 2",
            'units = 2\ntitle = "{town}"',
            "plant.toml: title uses the field {town}, and only {name} and {year} can be filled in.",
        ),
        (
            "units = 2",
            'units = 2\ntitle = "{year:zz}"',
            "plant.toml: title has a format that does not suit its field in '{year:zz}'.",
        ),
        (
            "units = 2",
            'units = 2\ntitle = "{name:d}"',
            "plant.toml: title has a format that does not suit its field in '{name:d}'.",
        ),
        ('"G{number}"', '"G"', "plant.toml: tag must contain {number}, which 'G' does not."),
        ('"G{number}"', '"Gate{number}"', "plant.toml: tag gives 'Gate9', which must be a tag."),
        ("[0, 10, 1]", "[10, 0, 1]", "plant.toml: axis must have a stop above its start, not [10, 0, 1]."),
        (
            "[0, 10, 1]",
            "[0, 10, 0]",
            "plant.toml: axis must have a step above 0 and smaller than its range, not [0, 10, 0].",
        ),
        ("[0, 10, 1]", "[0, 10]", "plant.toml: axis must have 3 items, not 2."),
        (
            "units = 2",
            "units = 2\nopening = [13, 12, 16]",
            "plant.toml: opening (item 1) must be at most 12 (hour of the day), not 13.",
        ),
        (
            "units = 2",
            "units = 2\nopening = [8, 12]",
            "plant.toml: opening (last item) must be at least 16 (hour of the day), not 12.",
        ),
        ("units = 2", "units = 2\nopening = [8, 16]", "plant.toml: opening must contain 12, not only [8, 16]."),
    ],
)
def test_problem_is_named_in_one_sentence(plant, old, new, sentence):
    assert plant(old, new) == [sentence]


def test_every_problem_is_reported_at_once(plant, tmp_path):
    assert len(plant("units = 2\nmode", "units = 0\nmood")) == 3
    with pytest.raises(schema.ConfigError, match=r"units must be at least 1(.|\n)*mode is required"):
        schema.validate(tmp_path)


def test_file_that_is_missing_unknown_or_broken(plant, tmp_path):
    plant()
    (tmp_path / "plants.toml").write_text("", encoding="utf-8")
    assert schema.folder_problems(tmp_path) == ["plants.toml: the schema has no such file."]
    (tmp_path / "plants.toml").unlink()
    (tmp_path / "plant.toml").write_text("height_m = ", encoding="utf-8")
    assert schema.folder_problems(tmp_path)[0].startswith("plant.toml: the file cannot be read as TOML, ")
    (tmp_path / "plant.toml").unlink()
    assert schema.folder_problems(tmp_path) == ["plant.toml: the file is required and is missing."]


# ---------------------------------------------------------------- the real schema


def with_value(data, key, value):
    """``data`` with one value replaced, by the names on the way to it."""
    *path, last = key.split("/")
    for name in path:
        data = data[int(name) if isinstance(data, list) else name]
    data[last] = value


def named(key):
    """The key as a sentence names it, with the items of a list counted from 1."""
    return re.sub(r"/(\d)(?=/)", lambda place: f" (item {int(place[1]) + 1})", key).replace("/", ".")


@pytest.fixture
def files():
    """The configuration of the repository, parsed anew for each test."""
    return {path.stem: tomllib.loads(path.read_text(encoding="utf-8")) for path in config.CONFIG_DIR.glob("*.toml")}


def test_repository_configuration_is_valid():
    schema.validate()


def test_schema_version(files):
    site = files["site"]
    assert schema.file_problems("site", site | {"schema_version": schema.SCHEMA_VERSION}) == []
    newer = schema.SCHEMA_VERSION + 1
    assert schema.file_problems("site", site | {"schema_version": newer}) == [
        f"site.toml: schema_version is {newer}, and this code reads version {schema.SCHEMA_VERSION}."
    ]
    assert schema.file_problems("site", site | {"schema_version": "1"}) == [
        "site.toml: schema_version must be a whole number, not a text."
    ]


def test_file_without_a_version_is_refused(files):
    del files["site"]["schema_version"]
    assert schema.file_problems("site", files["site"]) == ["site.toml: schema_version is required and is missing."]


@pytest.mark.parametrize(
    ("file", "key", "value", "problem"),
    [
        # Values that would change a result without an error.
        ("no2", "arm2/floor_search_ug_m3", [3000.0, 0.0, 1.0], "must have a stop above its start"),
        ("site", "baseline/station_category_for_arm2", "us_epa", "must be one of 'all', "),
        ("sensitivity", "cases/arm2_alternate/category", "us_epa", "must be one of 'all', "),
        ("figures", "wind_rose/speed_bins_m_s", [0, 2, 4, 6, 8, 10], "(last item) must be at least 50 m/s"),
        # Values that would stop a run, some of them only after the models have run.
        ("aermod", "loads/governing_percent", {"NOx": 100}, '."PM2.5" is required'),
        ("aermod", "loads/emergency_percent", {"NOx": [50, 100], "PM2.5": [100]}, ".NOx must have 1 item"),
        ("aermod", "sources/id_format", "Unit {number} load {load}", "gives 'Unit 9 load 100', which must be an id"),
        ("aermod", "sources/id_format", "G{number:s}L{load}", "has a format that does not suit"),
        ("baseline", "parameters/fetched", ["NO2", "PM25"], "must contain 'O3'"),
        ("baseline", "parameters/fetched", ["O3", "no2"], "(item 2) must be one of 'NO2', 'PM25', 'O3', not 'no2'"),
        ("calpuff", "comparison/carryover_hours", 13, "must be at most 12 h"),
        ("calpuff", "control/LCOMPRS", "T", "must be 'F'"),
        ("calpuff", "control/NSPEC", 2, "must be 1, not 2"),
        ("figures", "map_near/levels_ug_m3", [0, 1, 2, 3, 4, 5, 6, 7, 8], "must have 2 to 8 items"),
        ("figures", "location_map/centre_deg", [-120.0, 50.0], "(item 1) must be at least -90 (degrees north)"),
        ("sensitivity", "cases/stack_gep/name", "{base_height} m", "uses the field {base_height}"),
        ("sensitivity", "cases/stack_raised/name", "{height:d} m", "has a format that does not suit"),
        ("site", "building/0/corners_m", [[0, 0], [9, 0], [9, 9], [0.0, 0.0]], "must not repeat [0.0, 0.0]"),
        (
            "site",
            "building/0/corners_m",
            [[0, 0], [9, 0], [9, 9.004]],
            "(item 3) (item 2) must have at most 2 decimals",
        ),
        ("site", "building/0/height_m", 10.005, "must have at most 2 decimals, as the model input does, not 10.005"),
        ("site", "generator/no2_in_stack_ratio", 0.0834, "must have at most 3 decimals"),
        ("site", "generator/stack_diameter_m", 0.5604, "must have at most 3 decimals"),
        ("site", "boiler/stack_temperature_k", 423.154, "must have at most 2 decimals"),
        ("site", "site/base_elevation_m", 3.04, "must have at most 1 decimal,"),
        ("site", "receptors/grids", [[200, 20.004], [500, 50]], "(item 1) (item 2) must have at most 2 decimals"),
        ("site", "meteorology/surface_latitude", 49.1954, "must have at most 3 decimals"),
        ("site", "meteorology/anemometer_height_m", 10.04, "must have at most 1 decimal,"),
        ("site", "screening/min_wind_speed_m_per_s", 0.04, "must have at most 1 decimal,"),
        ("figures", "site_plan/building_label_offset_m", -1, "must be above 0 m, not -1"),
        ("site", "boiler/id", "BOILER_01", "must be an id of 1 to 8 letters"),
        ("site", "site/terrain", "elevated", "must be 'flat', not 'elevated'"),
        ("site", "site/utc_offset_h", -3.5, "must be a whole number, not a number"),
        ("site", "receptors/flagpole_m", 1.5, "must be 0, not 1.5"),
        ("site", "generator/stack_height_m", 10**309, "must be a finite number"),
        ("screening", "source/no2_option", "2", "must be '1', not '2'"),
        ("screening", "building/downwash", "N", "must be 'Y', not 'N'"),
        ("sensitivity", "cases/no_building/name", "{case}", "uses the field {case}"),
        ("sensitivity", "cases/test_load/name", "{load:{base_load[0]}}", "has a field inside the format of another"),
        ("checks", "worked_cases/loads/refined_percent", [100, 75], "must be one of 100, 50, not 75"),
        ("sensitivity", "cases/base/name", "first case", "must be 'base', not 'first case'"),
        ("sensitivity", "cases/night_window/window_hours", [1, 2, 23], "must go up by one from each item to the next"),
        ("sensitivity", "cases/roughness_site/z0_digits", 1, "must be at least 2 decimals, not 1"),
        ("site", "meteorology/years", [2030, 2032], "must go up by one from each item to the next, not [2030, 2032]"),
        ("site", "meteorology/years", list(range(2030, 2043)), "must have 1 to 12 items, not 13"),
        ("site", "site/utc_offset_h", 0, "must be below 0 h, not 0"),
        ("site", "receptors/grids", [[200, 20]], "must have 2 or more items, not 1"),
        ("site", "boiler/id", "ALL", "digits or underscores, other than ALL, not 'ALL'"),
        ("aermod", "run/modelopt", "DFAULT CONC OLM", "must be one line of model options without an NO2 method"),
        ("aermod", "run/title_two", "first\nsecond", "must be one line of plain ASCII characters"),
        ("aermod", "run/unit_rate_g_per_s", 1e-7, "must be at least 0.001 g/s, not 1e-07"),
        ("aermod", "pollutants/rate_from/NOx", "CO", "must be 'NOx', not 'CO'"),
        ("baseline", "parameters/statistics", ["NO2", "PM25", "O3"], "(item 3) must be one of 'NO2', 'PM25', not 'O3'"),
        ("calpuff", "comparison/alignment_lag_h", 0, "must be at least 1 h, not 0"),
        ("calpuff", "control/IBHR", 5, "must be 1, not 5"),
        ("calpuff", "control/PMAP", "LCC", "must be 'UTM', not 'LCC'"),
        ("figures", "wind_rose/speed_bins_m_s", [2, 4, 6, 8, 100], "(item 1) must be 0, not 2"),
        ("figures", "style/colours/ink", "black", "must be a # and six hexadecimal digits in small letters"),
        ("figures", "style/colours/sequence", ["#000000"], "must have 7 items, not 1"),
        ("figures", "style/type_pt/label", 0, "must be above 0 pt, not 0"),
        ("figures", "style/saved_dpi", 6000, "must be at most 600 (dots per inch), not 6000"),
        ("figures", "style/dashes/band", [4, 0], "(item 2) must be above 0"),
        ("figures", "style/maps/receptor_margin", 0.9, "must be at least 1, not 0.9"),
        ("figures", "site_plan/figure_size_in", [640, 5], "(item 1) must be at most 20 in, not 640"),
        ("figures", "style/site_marks/label_gap_m", 50_000, "must be at most 100 m, not 50000"),
        ("figures", "wind_rose/class_colours", ["#000000", "#000000"], "must not repeat '#000000'"),
        ("figures", "screening_by_load/titles/emission_rate", "NOx ({unit})", "uses the field {unit}, and nothing is"),
        ("figures", "no2_budget/most_share", 0.2, "must be at least 0.5, not 0.2"),
        ("figures", "no2_budget/room_above_rows", 0.5, "must be at least 1 rows, not 0.5"),
        ("figures", "completeness/tick_months", [1, 13], "(item 2) must be at most 12"),
        ("figures", "arm2_curves/x_label", "NOx ({units})", "uses the field {units}, and only {unit} can be filled in"),
        ("figures", "calpuff_quantiles/title", "a factor of {factor:d}", "has a format that does not suit"),
        ("figures", "evidence_comparison/x_label", "{pollutant:.2}", "has a format that cuts its text short"),
        ("inventory", "register/boiler_pollutants", ["NOx", "CO", "PM"], "must contain 'SO2'"),
        ("inventory", "workbook/file", "evidence_register.csv", "must be a file name that ends in .xlsx"),
        ("no2", "arm2/floor_search_ug_m3", [0, 3000, 1e-310], "must have at most 100000 steps"),
        ("aermod", "run/modelopt", "DFAULT CONC olm", "must be one line of model options without an NO2 method"),
        ("aermod", "run/unit_pollutant", "NO\u2093", "must be 'OTHER', not "),
        ("calpuff", "species/name", "SO2", "must be 'NOX', not 'SO2'"),
        ("calpuff", "control/ISIGMAV", 1, "must be 0, not 1"),
        ("downloads", "http/user_agent", "{name}\nfetch", "must be one line of plain ASCII characters"),
        ("landcover", "method/sectors", 7, "must be one of 1, 2, 3, 4, 5, 6, 8, 9, 10, 12, not 7"),
        (
            "landcover",
            "service/coverage",
            "landcover-latest",
            "whose first four digits in a row are the year of its edition",
        ),
        ("landcover", "service/coverage", "EPSG3979-landcover-2020", "are the year of its edition"),
        ("landcover", "service/coverage", "landcover-0000", "are the year of its edition"),
        ("landcover", "land_use/colours/water", "blue", "must be a # and six hexadecimal digits in small letters"),
        ("landcover", "land_use/labels/water", "water ", "must be a name that starts with a letter or digit"),
        ("landcover", "land_use/labels/water", "\u200bwater", "must be a name that starts with a letter or digit"),
        ("landcover", "land_use/labels/lake", "lake", "has a name that must be one of"),
        ("landcover", "class_to_type/017", "water", "has a name that must be the number of a land cover class"),
        ("runs", "success/aermet/listing", "report.rpt", "must be '{name}.rpt', not 'report.rpt'"),
        ("runs", "success/calpuff/listing", "{name}.LST", "must be 'CPUF.LST', not '{name}.LST'"),
        ("runs", "success/aermod/message", "Finishes\nSuccessfully", "must be one line of plain ASCII characters"),
        ("site", "boiler/id", "all", "digits or underscores, other than ALL, not 'all'"),
        ("site", "boundary/spacing_m", 1e-308, "must be at least 1 m, not 1e-308"),
        ("sensitivity", "cases/urban/name", "{population:9999999999}", "has a format wider than 99 characters"),
        ("screening", "source/pollutant", "CO", "must be 'NOx', not 'CO'"),
    ],
)
def test_setting_that_the_code_cannot_use(files, file, key, value, problem):
    with_value(files[file], key, value)
    (found,) = schema.file_problems(file, files[file])
    assert found.startswith(f"{file}.toml: {named(key)}")
    assert problem in found


def test_every_file_is_required(tmp_path, files):
    for name in files.keys() - {"runs"}:
        (tmp_path / f"{name}.toml").write_bytes((config.CONFIG_DIR / f"{name}.toml").read_bytes())
    assert schema.folder_problems(tmp_path) == ["runs.toml: the file is required and is missing."]
    (tmp_path / "runs.toml").write_text("[limits_s]\naermod = 0\n", encoding="utf-8")
    found = schema.folder_problems(tmp_path)
    assert "runs.toml: limits_s.aermod must be above 0 s, not 0." in found
    assert "runs.toml: limits_s.calpuff is required and is missing." in found


def test_folder_that_does_not_exist(tmp_path):
    assert schema.folder_problems(tmp_path / "none") == [
        f"{name}.toml: the file is required and is missing." for name in schema.SCHEMA
    ]


def test_name_that_points_at_nothing(files):
    assert schema.reference_problems(files) == []
    with_value(files["site"], "screening/unit", "GEN9")
    files["inventory"]["comparison"][1]["pollutant"] = "XX"
    assert schema.reference_problems(files) == [
        "site.toml: screening.unit names 'GEN9', which is not in generator.unit.id of site.toml.",
        "inventory.toml: comparison.pollutant names 'XX', "
        "which is not in register.generator_pollutants of inventory.toml.",
    ]


@pytest.mark.parametrize(
    ("page", "tables", "problem"),
    [
        ("README.md", ["rates", "rate"], " (item 2) must be one of 'rates', 'evidence', "),
        ("README.md", ["rates", "rates"], " must not repeat 'rates'."),
        ("README.md", [], " must have 1 or more items, not 0."),
        ("../README.md", ["rates"], " has a name that must be a Markdown page inside the repository, not "),
    ],
)
def test_pages_and_their_tables(files, page, tables, problem):
    files["report"]["pages"][page] = tables
    (found,) = schema.file_problems("report", files["report"])
    assert found.startswith(f'report.toml: pages."{page}"{problem}')


def test_name_in_a_table_of_names_is_reported_with_its_key(files):
    with_value(files["site"], "objectives_used/no2_annual", "NO2_AN")
    assert schema.reference_problems(files) == [
        "site.toml: objectives_used.no2_annual names 'NO2_AN', which is not in objectives.id of site.toml."
    ]


@pytest.fixture
def small():
    """The settings that are compared with each other, for a small invented case."""
    return {
        "site": {
            "meteorology": {
                "years": [2030, 2031],
                "surface_latitude": 60.0,
                "surface_longitude": 10.0,
                "upper_air_alternate": "Hill",
            },
            "screening": {"min_temperature_k": 250, "max_temperature_k": 300, "unit": "H", "building": "HALL"},
            "baseline": {"station_category_for_arm2": "urban", "latitude": 30.0, "longitude": 5.0},
            "receptors": {"grids": [[100, 10], [500, 50]], "centre_m": [10, 10]},
            "boundary": {"corners_m": [[0, 0], [40, 0], [40, 30]], "spacing_m": 10},
            "building": [{"id": "HALL", "corners_m": [[0, 0], [9, 0], [9, 5], [0, 5]]}],
            "boiler": {"id": "B", "xy_m": [20, 5]},
            "generator": {
                "unit": [{"id": name, "xy_m": [x, 5]} for name, x in (("G", 20), ("H", 25), ("J", 30), ("K", 35))],
                "loads_percent": [50, 100],
                "stack_height_m": 9.0,
            },
            "site": {"latitude": 0.0, "longitude": 0.0},
            "scenarios": {
                "test_window_hours": [9, 10, 11, 12],
                "scheduled_weekday": 2,
                "scheduled_months": list(range(1, 13)),
                "scheduled_hours": {"G": 9, "H": 10, "J": 11, "K": 12},
                "boiler_hours_per_year": 8000,
                "run": [
                    {
                        "id": "Test run",
                        "label": "tests",
                        "engines": "one",
                        "hours": "window",
                        "load": "governing",
                        "results": ["nox_1h", "no2_1h", "baseline_methods"],
                        "fields": ["no2_dv_total_conversion", "no2_dv_arm2"],
                        "notes": {"nox_1h": "at {load}"},
                    },
                    {
                        "id": "Fleet",
                        "label": "{engines}",
                        "engines": "all",
                        "hours": "every",
                        "load": "emergency",
                        "results": ["nox_1h", "no2_annual", "completeness", "no2_1h"],
                        "fields": ["annual_no2_total_conversion"],
                    },
                    {"id": "Boiler", "label": "b", "engines": "none", "hours": "every", "results": ["no2_1h"]},
                ],
            },
            "objectives": [
                {"id": "HOUR", "pollutant": "NO2", "period": "1-hour", "value_ppb": 40},
                {"id": "BARE", "pollutant": "NO2", "period": "1-hour"},
                {"id": "YEAR", "pollutant": "NO2", "period": "annual"},
                {"id": "DAY", "pollutant": "PM2.5", "period": "24-hour"},
                {"id": "FINE", "pollutant": "PM2.5", "period": "annual"},
            ],
            "objectives_used": {
                "no2_1h": "HOUR",
                "no2_annual": "YEAR",
                "pm25_24h_rolling": "DAY",
                "pm25_24h_p98": "DAY",
                "pm25_annual": "FINE",
            },
        },
        "aermod": {
            "run": {"unit_rate_g_per_s": 1.0},
            "loads": {
                "governing_percent": {"NOx": 100},
                "emergency_percent": {"NOx": [100]},
            },
            "sources": {"id_format": "S{number}L{load}"},
        },
        "statistics": {"daily": {"min_valid_hours": 18, "p98_rank_step_days": 50}},
        "calpuff": {
            "runs": {"prime_year_index": 1, "prime_months": [2]},
            "grid": {"cells": 20},
            "control": {"IBCOMP": 1, "JBCOMP": 1, "IBSAMP": 1, "JBSAMP": 20},
            "comparison": {"top_hours_fraction": 0.001, "period_rank": 8},
            "quantiles": {"levels": [[0, 90, 1], [90, 100.001, 0.5]]},
            "numerics": {"ratio_band": [0.9, 1.1]},
        },
        "figures": {
            "common": {"disclaimer": "invented"},
            "style": {
                "colours": {"surface": "#fcfcfb"},
                "map_frame": {"arrow_tip_inset": 0.1, "arrow_label_inset": 0.2},
                "site_marks": {"marker_pt": 6, "small_marker_pt": 3, "edge_width_pt": 1},
            },
            "wind_rose": {"file": "rose", "speed_bins_m_s": [0, 5, 100], "class_colours": ["#000000", "#ffffff"]},
            "completeness": {"class_bounds_pct": [0, 90, 101], "class_colours": ["#000000", "#ffffff"]},
            "arm2_curves": {
                "nox_range_ug_m3": [0, 100, 1],
                "no2_ylim_ug_m3": 50,
                "line_label_at_ug_m3": [20, 30],
            },
            "map_near": {"file": "near", "half_width_m": 50, "scenario": "Test run"},
            "map_domain": {"file": "domain", "half_width_m": 500, "scenario": "Test run"},
            "location_map": {
                "centre_deg": [0.0, 0.0],
                "window_lat_deg": [0.0, 60.0],
                "window_lon_deg": [-1.0, 11.0],
                "xlim_km": [-100, 1200],
                "ylim_km": [-100, 6700],
            },
        },
        # A degree of longitude is 111.32 km at the site and half of that at the station, at 60 degrees north.
        "landcover": {
            "method": {"airport_rule": True},
            "land_use": {
                "colours": {"urban": "#000000", "water": "#0000ff"},
                "labels": {"urban": "town", "water": "lake"},
            },
            "tables": {"roughness": {"urban": [1, 1, 1, 1]}},
            "around_station": {"window_deg": [0.1, 0.1], "roughness_radius_m": 1000, "box_half_width_m": 5500},
            "around_site": {"window_deg": [0.03, 0.03], "radius_m": 3000},
        },
        "report": {"annual": {"pollutants": ["NOx", "SO2"]}, "pages": {"a.md": ["baseline_methods", "annual"]}},
        "sensitivity": {
            "columns": [
                {"scenario": "Test run", "statistic": "no2_tier1", "name": "a", "heading": "A"},
                {"scenario": "Fleet", "statistic": "nox_highest_hour", "name": "b", "heading": "B"},
            ],
            "receptors": {"near_grids": 2},
            "cases": {
                "base": {"name": "base", "description": "as it is"},
                "stack_raised": {"name": "{height} m", "description": "not {base_height} m", "height_increment_m": 3.0},
                "stack_gep": {"name": "{height} m", "description": "{height} m", "height_m": 15.0},
                "no_building": {"name": "open", "description": "no downwash"},
                "test_load": {"name": "{load}", "description": "not {base_load}", "load_percent": 50},
                "midday_window": {
                    "name": "midday",
                    "description": "not {base_window}",
                    "window_hours": [12, 13, 14, 15],
                },
                "night_window": {"name": "night", "description": "{window}", "window_hours": [1, 2, 3]},
                "arm2_alternate": {
                    "name": "ARM2 {category}",
                    "description": "not {base_category}",
                    "category": "coastal",
                },
                "urban": {"name": "city", "description": "{population:,} people", "population": 1000},
                "second_sounding": {"name": "sounding", "description": "{station}"},
                "roughness_site": {"name": "{z0:.2f} m", "description": "{z0} m", "z0_digits": 2},
                "roughness_table": {"name": "table", "description": "{z0} m", "land_use": "urban"},
            },
        },
        "inventory": {
            "d2_cycle": {"weights": {"100": 0.3, "50": 0.7}},
            "register": {"generator_pollutants": ["NOx"], "boiler_pollutants": ["CO"]},
            "comparison": [
                {"pollutant": "NOx", "ap42": ["NOx_ap42"], "sheet_label": "a", "standard_label": "b"},
                {"pollutant": "CO", "ap42": ["CO_ap42_controlled"]},
            ],
        },
        # Each curve falls by 0.1 in every 100 ug/m3, from 1 to the bound at 800.
        "no2": {
            "arm2": {
                "ratio_bounds": [0.2, 0.9],
                "floor_search_ug_m3": [0, 1000, 1],
                "coefficients": {category: [1, -0.001, 0, 0, 0, 0, 0] for category in schema.ARM2_CATEGORIES},
            },
            "olm": {"equilibrium_ratio": 0.9},
        },
        "checks": {
            "hand_calculations": {"boiler_velocity_range_m_per_s": [5, 25]},
            "direct_runs": {"fleet_scenario": "Fleet", "unit_scenario": "Test run", "unit": "G", "rel_tol": 0.001},
            "worked_cases": {
                "scenarios": {
                    "run": [
                        {"id": "a", "engines": "all", "hours": "schedule", "load": "governing"},
                        {"id": "b", "engines": "one", "hours": "window", "load": "governing"},
                        {"id": "c", "engines": "all", "hours": "every", "load": "emergency"},
                    ]
                },
                "arm2": {
                    "ratio_bounds": [0.2, 0.9],
                    "floor_search_ug_m3": [0, 1000, 1],
                    "coefficients": {"urban": [1, -0.001, 0, 0, 0, 0, 0]},
                },
            },
        },
    }


@pytest.mark.parametrize(
    ("file", "key", "value", "sentence"),
    [
        ("site", "screening/min_temperature_k", 310, "must be below max_temperature_k, 300 K, not 310."),
        (
            "site",
            "receptors/grids",
            [[500, 50], [100, 10]],
            "must go from the smallest half width to the largest, not [[500, 50], [100, 10]].",
        ),
        ("site", "boundary/spacing_m", 60, "must be less than twice the shortest side, 30 m, not 60."),
        (
            "site",
            "receptors/grids",
            [[100, 10], [500, 10]],
            "must have a spacing of its own for each grid, not [[100, 10], [500, 10]].",
        ),
        (
            "site",
            "boundary/corners_m",
            [[0, 0], [40, 30], [10, 50], [40, 5]],
            "must go around the outline in order, not [[0, 0], [40, 30], [10, 50], [40, 5]].",
        ),
        (
            "site",
            "building/0/corners_m",
            [[0, 0], [9, 0], [9, 5]],
            "must be a rectangle along the axes, as AERSCREEN takes it, not [[0, 0], [9, 0], [9, 5]].",
        ),
        ("site", "scenarios/scheduled_hours/G", 1, "must be one of the test_window_hours, not 1."),
        (
            "aermod",
            "loads/emergency_percent/NOx",
            [50],
            "must be [100], the load of governing_percent.NOx, which the sensitivity runs carry, not [50].",
        ),
        (
            "calpuff",
            "numerics/ratio_band",
            [0.5, 1.1],
            "must lie between 0 and 2 and reach as far below 1 as above it, not [0.5, 1.1].",
        ),
        (
            "calpuff",
            "numerics/ratio_band",
            [1e-9, 2.0],
            "must lie between 0 and 2 and reach as far below 1 as above it, not [1e-09, 2.0].",
        ),
        (
            "landcover",
            "around_station/window_deg",
            [0.1, 0.02],
            "must reach 5500 m from the centre, and it reaches 1113 m.",
        ),
        ("report", "annual/pollutants", ["NOX"], "names 'NOX', which the inventory does not have."),
        (
            "sensitivity",
            "cases/test_load/load_percent",
            100,
            "must differ from loads.governing_percent.NOx in aermod.toml, not 100.",
        ),
        (
            "sensitivity",
            "cases/stack_gep/height_m",
            12.4,
            "must round to another whole metre than the raised stack, 12 m, since both name their run by it, not 12.4.",
        ),
        (
            "inventory",
            "comparison",
            [{"pollutant": "CO", "ap42": []}],
            "must have an item for NOx, which the hand calculations read.",
        ),
        (
            "site",
            "boundary/corners_m",
            [[0, 0], [40, 0], [40, 30], [20, 0], [0, 30]],
            "must go around the outline in order, not [[0, 0], [40, 0], [40, 30], [20, 0], [0, 30]].",
        ),
        (
            "site",
            "boundary/corners_m",
            [[0, 0], [60, 0], [40, 0], [40, 30]],
            "must go around the outline in order, not [[0, 0], [60, 0], [40, 0], [40, 30]].",
        ),
        ("site", "boiler/xy_m", [20, 25], "must lie inside boundary.corners_m, not at [20, 25]."),
        (
            "site",
            "receptors/grids",
            [[100, 10], [500, 10.000000001]],
            "must have a spacing of its own for each grid, not [[100, 10], [500, 10.000000001]].",
        ),
        (
            "aermod",
            "run/unit_rate_g_per_s",
            0.0012345,
            "must have at most the six decimals of the AERMOD input file, not 0.0012345.",
        ),
        (
            "calpuff",
            "comparison/period_rank",
            29,
            "must be at most 28, the number of days in runs.prime_months, not 29.",
        ),
        (
            "calpuff",
            "quantiles/levels",
            [[99, 100, 0.002]],
            "must give each level once at two decimals, and 99.0 is repeated.",
        ),
        (
            "calpuff",
            "quantiles/levels",
            [[90, 92, 1], [91, 93, 1]],
            "must give each level once at two decimals, and 91 is repeated.",
        ),
        (
            "figures",
            "style/map_frame/arrow_tip_inset",
            0.2,
            "must be below arrow_label_inset, 0.2, or the north arrow points down, not 0.2.",
        ),
        (
            "figures",
            "wind_rose/class_colours",
            ["#000000"],
            "must have 2 items, one for each class of speed_bins_m_s, not 1.",
        ),
        (
            "figures",
            "completeness/class_colours",
            ["#000000", "#888888", "#ffffff"],
            "must have 2 items, one for each class of class_bounds_pct, not 3.",
        ),
        (
            "figures",
            "style/site_marks/edge_width_pt",
            3,
            "must be below the smallest stack marker, 3 pt, or it covers the colour of the marker, not 3.",
        ),
        (
            "figures",
            "arm2_curves/line_label_at_ug_m3",
            [20, 60],
            "must lie on the axes, 0 to 100 and 0 to 50 ug/m3, not at [20, 60].",
        ),
        (
            "figures",
            "location_map/window_lat_deg",
            [0.0, 59.0],
            "must hold meteorology.surface_latitude of site.toml, which is 60.",
        ),
        (
            "figures",
            "location_map/window_lon_deg",
            [1.0, 11.0],
            "must hold site.longitude of site.toml, which is 0.",
        ),
        # From the equator, 60 degrees of latitude are 6668 km, and 5 of longitude 556.6 km.
        (
            "figures",
            "location_map/ylim_km",
            [-100, 6600],
            "must hold meteorology.surface_latitude of site.toml, which is 6668 km from centre_deg.",
        ),
        (
            "figures",
            "location_map/xlim_km",
            [-100, 1000],
            "must hold meteorology.surface_longitude of site.toml, which is 1113 km from centre_deg.",
        ),
        (
            "figures",
            "location_map/xlim_km",
            [1, 1200],
            "must hold site.longitude of site.toml, which is 0 km from centre_deg.",
        ),
        (
            "figures",
            "map_near/half_width_m",
            25,
            "must reach every corner of the property line, 30 m from the receptor centre in site.toml, not 25.",
        ),
        (
            "landcover",
            "around_site/window_deg",
            [0.02, 0.03],
            "must reach 3000 m from the centre, and it reaches 2222 m.",
        ),
        (
            "landcover",
            "around_site/window_deg",
            [0.026994, 0.03],
            "must reach 3000 m from the centre, and it reaches 2999 m.",
        ),
        ("sensitivity", "cases/no_building/name", "base", "must differ from cases.base.name, and both give 'base'."),
        ("sensitivity", "cases/no_building/name", " base ", "must differ from cases.base.name, and both give 'base'."),
        ("sensitivity", "cases/test_load/name", "base", "must differ from cases.base.name, and both give 'base'."),
        ("statistics", "daily/min_valid_hours", 24, "must be 18, by which AERMOD divides a shorter day, not 24."),
        (
            "statistics",
            "daily/p98_rank_step_days",
            46,
            "must be 50, since the guidance goes down by one rank for every 50 valid days, not 46.",
        ),
        (
            "statistics",
            "daily/p98_rank_step_days",
            52,
            "must be 50, since the guidance goes down by one rank for every 50 valid days, not 52.",
        ),
        (
            "no2",
            "olm/equilibrium_ratio",
            0.8,
            "must be 0.9, AERMOD's default, which the direct ozone-limiting runs use, not 0.8.",
        ),
        ("site", "boiler/xy_m", [20, 0], "must lie inside boundary.corners_m, not at [20, 0]."),
        ("site", "boiler/xy_m", [40, 15], "must lie inside boundary.corners_m, not at [40, 15]."),
        ("site", "boiler/xy_m", [20, 15], "must lie inside boundary.corners_m, not at [20, 15]."),
        ("site", "boiler/xy_m", [40, 30], "must lie inside boundary.corners_m, not at [40, 30]."),
        ("site", "boiler/id", "G", "must differ from every generator.unit.id, not 'G'."),
        ("site", "building/0/id", "J", "must differ from generator.unit (item 3).id, not 'J'."),
        ("site", "building/0/id", "B", "must differ from boiler.id, not 'B'."),
        (
            "calpuff",
            "runs/prime_year_index",
            2,
            "counts from 0 and must be below 2, the number of meteorology.years in site.toml, not 2.",
        ),
        (
            "sensitivity",
            "receptors/near_grids",
            3,
            "must be at most 2, the number of receptors.grids in site.toml, not 3.",
        ),
        ("inventory", "d2_cycle/weights", {"100": 0.3, "50": 0.07}, "must add up to 1, not 0.37."),
        (
            "site",
            "meteorology/years",
            [2099, 2100],
            "must lie in one century, since AERMOD writes two digits, not [2099, 2100].",
        ),
        (
            "site",
            "building/0/corners_m",
            [[0, 0], [5, 5], [9, 9]],
            "must enclose an area, not [[0, 0], [5, 5], [9, 9]].",
        ),
        (
            "site",
            "objectives_used/no2_1h",
            "YEAR",
            "must name an objective for 'NO2', 1-hour, not 'YEAR' for 'NO2', annual.",
        ),
        ("site", "objectives_used/no2_1h", "BARE", "must name an objective with a value_ppb, which 'BARE' lacks."),
        (
            "aermod",
            "sources/id_format",
            "S{number}_LOAD{load}",
            "must give an id of 1 to 8 letters, digits or underscores, other than ALL, not 'S1_LOAD50'.",
        ),
        ("calpuff", "control/IBCOMP", 21, "must be at most 20, the number of grid.cells, not 21."),
        (
            "calpuff",
            "comparison/top_hours_fraction",
            1e-6,
            "must pick at least one hour of the meteorology.years in site.toml, not 1e-06 of them.",
        ),
    ],
)
def test_number_whose_range_depends_on_another_one(small, file, key, value, sentence):
    assert schema.comparison_problems(small) == []
    with_value(small[file], key, value)
    assert schema.comparison_problems(small) == [f"{file}.toml: {named(key)} {sentence}"]


def test_map_limits_are_in_km_at_the_latitude_of_the_map(small):
    """At 60 degrees north a degree of longitude is 55.66 km, half of that at the equator."""
    small["figures"]["location_map"] |= {
        "centre_deg": [60.0, 0.0],
        "window_lon_deg": [-1.0, 13.0],
        "xlim_km": [-100, 600],
        "ylim_km": [-6700, 100],
    }
    assert schema.comparison_problems(small) == []
    small["site"]["baseline"]["longitude"] = 12.0
    assert schema.comparison_problems(small) == [
        "figures.toml: location_map.xlim_km must hold baseline.longitude of site.toml, which is 667.9 km from centre_deg."
    ]


@pytest.mark.parametrize("search", [[0, 700, 1], [850, 1000, 1]])
def test_search_that_misses_the_fall_of_a_curve(small, search):
    with_value(small["no2"], "arm2/floor_search_ug_m3", search)
    found = schema.comparison_problems(small)
    assert len(found) == len(schema.ARM2_CATEGORIES)
    assert found[0] == (
        "no2.toml: arm2.floor_search_ug_m3 must cover the first fall of the curve 'all' to 0.2, "
        f"the lowest ratio, not {search}."
    )


def test_search_that_misses_the_fall_of_the_us_epa_curve(files):
    with_value(files["no2"], "arm2/floor_search_ug_m3", [0.0, 700.0, 1.0])
    (found,) = schema.comparison_problems(files)
    assert "must cover the first fall of the curve 'us_epa' to 0.2" in found


def test_search_of_the_worked_cases_is_compared_too(small):
    with_value(small["checks"], "worked_cases/arm2/floor_search_ug_m3", [0, 500, 1])
    assert schema.comparison_problems(small) == [
        "checks.toml: worked_cases.arm2.floor_search_ug_m3 must cover the first fall of the curve 'urban' to 0.2, "
        "the lowest ratio, not [0, 500, 1]."
    ]


def test_items_of_a_list_that_are_compared(small):
    # The last level is above 100 by less than a rounding would show.
    with_value(small["calpuff"], "quantiles/levels", [[99, 100.001, 0.5000002]])
    small["inventory"]["comparison"][0]["ap42"] = ["SO2"]
    del small["inventory"]["comparison"][0]["sheet_label"]
    assert schema.comparison_problems(small) == [
        "inventory.toml: comparison (item 1) must have a sheet_label and a standard_label, since it is the one for NOx.",
        "inventory.toml: comparison (item 1).ap42 must name AP-42 factors of the pollutant of this item, "
        "which start with 'NOx_ap42', not 'SO2'.",
        "calpuff.toml: quantiles.levels (item 1) must end at 100 % or below, and its last level is 100.0000004.",
    ]


def test_corner_on_another_side_in_decimals(small):
    outline = [[-45, -40.0], [105, -39.9], [105, -10], [-15, -39.98], [105, 95], [-45, 95]]
    small["site"]["boundary"]["corners_m"] = outline
    small["figures"]["map_near"]["half_width_m"] = 200
    for stack in (*small["site"]["generator"]["unit"], small["site"]["boiler"]):
        stack["xy_m"] = [-40, 50]
    found = schema.comparison_problems(small)
    assert len(found) == 1
    assert found[0].startswith("site.toml: boundary.corners_m must go around the outline in order")
    outline[3][1] = -39.97
    assert schema.comparison_problems(small) == []


@pytest.mark.parametrize(
    ("case", "name", "filled"),
    [
        ("stack_raised", "{base_height:.1f} m high", "9.0 m high"),
        ("stack_gep", "stack {height:.0f} m", "stack 15 m"),
        ("test_load", "test at {load}% load", "test at 50% load"),
        ("test_load", "not {base_load}", "not full load"),
        ("midday_window", "window {window}", "window 11:00 to 15:00"),
        ("midday_window", "not {base_window}", "not 08:00 to 12:00"),
        ("arm2_alternate", "{category} for {base_category}", "coastal for urban"),
        ("urban", "{population:,} people", "1,000 people"),
        ("second_sounding", "sounding of {station}", "sounding of Hill"),
        ("roughness_table", "roughness {z0:.1f} m", "roughness 1.0 m"),
    ],
)
def test_case_name_that_equals_a_name_with_its_field_filled_in(small, case, name, filled):
    with_value(small["sensitivity"], f"cases/{case}/name", name)
    with_value(small["sensitivity"], "cases/base/name", filled)
    assert schema.comparison_problems(small) == [
        f"sensitivity.toml: cases.{case}.name must differ from cases.base.name, and both give {filled!r}."
    ]


def test_every_field_of_a_case_is_filled_in_from_the_configuration_or_the_run(files):
    """The fields that the schema allows are those that the code fills in."""
    cases = files["sensitivity"]["cases"]
    fields = schema.case_fields(cases, files["site"], files["landcover"]["tables"]["roughness"], 100)
    added = {("roughness_site", "z0")}
    allowed = {
        (case, name)
        for case, table in schema.SCHEMA["sensitivity"].keys["cases"].keys.items()
        for name in table.keys["name"].fields or {}
    }
    assert {(case, name) for case, values in fields.items() for name in values} | added == allowed


def test_format_that_overflows(small):
    with_value(small["sensitivity"], "cases/urban/population", 2_000_000)
    with_value(small["sensitivity"], "cases/urban/name", "{population:c}")
    found = schema.comparison_problems(small)
    assert found == [
        "sensitivity.toml: cases.urban.name has a format that does not suit population = 2000000, in '{population:c}'."
    ]


def test_format_that_does_not_suit_a_whole_number(small):
    with_value(small["sensitivity"], "cases/stack_gep/height_m", 25)
    with_value(small["sensitivity"], "cases/stack_gep/name", "stack {height:.2} m")
    assert schema.comparison_problems(small) == [
        "sensitivity.toml: cases.stack_gep.name has a format that does not suit height = 25, in 'stack {height:.2} m'."
    ]


@pytest.mark.parametrize(("y", "refused"), [(0, True), (0.04, True), (0.05, True), (0.051, False), (1, False)])
def test_distance_of_the_screened_stack_to_the_property_line(small, y, refused):
    small["site"]["generator"]["unit"][1]["xy_m"] = [25, y]
    reason = (
        "must lie more than 0.05 m inside boundary.corners_m, since AERSCREEN reads the distance with one decimal"
        if y
        else "must lie inside boundary.corners_m"
    )
    wanted = [f"site.toml: generator.unit (item 2).xy_m {reason}, not at [25, {y}]."] if refused else []
    assert schema.comparison_problems(small) == wanted


def test_edge_of_the_distance_on_a_slanted_side(small):
    """At 0.05 m the last digits differ between two ways to work the distance out."""
    site = small["site"]
    site["boundary"]["corners_m"] = [[0, 0], [37.8, 50.4], [-12.6, 88.2], [-50.4, 37.8]]
    for stack in (*site["generator"]["unit"], site["boiler"]):
        stack["xy_m"] = [0, 40]
    site["generator"]["unit"][1]["xy_m"] = [3.74, 5.07]
    small["figures"]["map_near"]["half_width_m"] = 100
    (found,) = schema.comparison_problems(small)
    assert "(item 2).xy_m must lie more than 0.05 m inside" in found


def test_stack_that_is_not_screened_may_stand_near_the_property_line(small):
    small["site"]["boiler"]["xy_m"] = [20, 0.04]
    assert schema.comparison_problems(small) == []


def test_distance_to_the_property_line_is_the_one_aerscreen_gets(files):
    site = files["site"]
    for stack in (*site["generator"]["unit"], site["boiler"]):
        ours = schema._distance_to_outline(stack["xy_m"], site["boundary"]["corners_m"])
        assert ours == pytest.approx(aerscreen._distance_to_boundary(stack["xy_m"]))


def test_two_figures_with_one_file(small):
    with_value(small["figures"], "wind_rose/file", "Near")
    assert schema.comparison_problems(small) == [
        "figures.toml: map_near.file must differ from wind_rose.file, not 'near'."
    ]


def test_airport_rule_without_a_roughness_for_urban_land(small):
    with_value(small["landcover"], "tables/roughness", {"water": [1, 1, 1, 1]})
    assert schema.comparison_problems(small) == [
        "landcover.toml: tables.roughness.urban is required while method.airport_rule is true, and is missing."
    ]
    with_value(small["landcover"], "method/airport_rule", False)
    assert schema.comparison_problems(small) == []


def test_straight_corner_and_inward_corner_of_an_outline(small):
    with_value(small["site"], "boundary/corners_m", [[0, 0], [20, 0], [40, 0], [40, 40], [20, 30], [0, 40]])
    assert schema.comparison_problems(small) == []


def test_several_buildings_with_one_beside_the_screened_stack(small):
    """AERSCREEN takes a rectangle. The other buildings may have any outline that goes around an area."""
    buildings = small["site"]["building"]
    buildings.append({"id": "SHED", "corners_m": [[12, 0], [18, 0], [15, 4]]})
    assert schema.comparison_problems(small) == []
    small["site"]["screening"]["building"] = "SHED"
    assert schema.comparison_problems(small) == [
        "site.toml: building (item 2).corners_m must be a rectangle along the axes, as AERSCREEN takes it, "
        "not [[12, 0], [18, 0], [15, 4]]."
    ]
    buildings[1] |= {"id": "K", "corners_m": [[12, 0], [18, 0], [12, 0.5], [17, 2]]}
    assert schema.comparison_problems(small) == [
        "site.toml: building (item 2).corners_m must go around the outline in order, "
        "not [[12, 0], [18, 0], [12, 0.5], [17, 2]].",
        "site.toml: building (item 2).id must differ from generator.unit (item 4).id, not 'K'.",
    ]


def test_buildings_are_told_apart_by_their_ids(files):
    site = files["site"]
    site["building"].append(site["building"][0] | {"height_m": 4.0})
    name = site["building"][0]["id"]
    assert schema.file_problems("site", site) == [f"site.toml: building must not repeat {name!r}."]
    site["building"][1]["id"] = "OTHER"
    site["screening"]["building"] = "NONE"
    assert schema.reference_problems(files) == [
        "site.toml: screening.building names 'NONE', which is not in building.id of site.toml."
    ]
    site["building"].clear()
    assert schema.file_problems("site", site) == ["site.toml: building must have 1 or more items, not 0."]


def without_boiler_alone(files):
    """Takes away the scenarios of the boiler alone and the columns that report them."""
    scenarios, sensitivity = files["site"]["scenarios"], files["sensitivity"]
    scenarios["run"] = [scenario for scenario in scenarios["run"] if scenario["engines"] != "none"]
    kept = {scenario["id"] for scenario in scenarios["run"]}
    if "row_order" in scenarios:
        scenarios["row_order"] = [name for name in scenarios["row_order"] if name in kept]
    sensitivity["columns"] = [column for column in sensitivity["columns"] if column["scenario"] in kept]


def test_case_without_a_boiler_is_valid(files):
    """The inventory and the checks file may keep the keys of the boiler, and may leave them out."""
    del files["site"]["boiler"], files["site"]["scenarios"]["boiler_hours_per_year"]
    without_boiler_alone(files)
    keys = [("inventory", "register", "boiler_pollutants")]
    keys += [("checks", "hand_calculations", "boiler_velocity_range_m_per_s")]
    for _ in range(2):
        assert [problem for name, data in files.items() for problem in schema.file_problems(name, data)] == []
        assert schema.reference_problems(files) == []
        assert schema.comparison_problems(files) == []
        for file, table, key in keys:
            files[file][table].pop(key, None)


@pytest.mark.parametrize(
    ("file", "key"),
    [
        ("site", "scenarios.boiler_hours_per_year"),
        ("inventory", "register.boiler_pollutants"),
        ("checks", "hand_calculations.boiler_velocity_range_m_per_s"),
    ],
)
def test_boiler_needs_its_settings(files, file, key):
    table, name = key.split(".")
    del files[file][table][name]
    assert schema.file_problems(file, files[file]) == []
    assert schema.comparison_problems(files) == [
        f"{file}.toml: {key} is required for the boiler of site.toml, and is missing."
    ]


def test_hours_of_a_boiler_need_a_boiler(small):
    del small["site"]["boiler"]
    without_boiler_alone(small)
    assert schema.comparison_problems(small) == [
        "site.toml: scenarios.boiler_hours_per_year must be left out, since the site has no boiler."
    ]


def test_pollutant_that_only_the_boiler_emits_is_unknown_without_it(small):
    small["report"]["annual"]["pollutants"] = ["NOx", "CO"]
    assert schema.comparison_problems(small) == []
    del small["site"]["boiler"], small["site"]["scenarios"]["boiler_hours_per_year"]
    without_boiler_alone(small)
    assert schema.comparison_problems(small) == [
        "report.toml: annual.pollutants names 'CO', which the inventory does not have."
    ]


def test_every_land_use_type_has_a_colour_and_a_name_of_its_own(small):
    with_value(small["landcover"], "tables/roughness/swamp", [1, 1, 1, 1])
    with_value(small["landcover"], "tables/roughness/cultivated land", [1, 1, 1, 1])
    small["landcover"]["land_use"] = {
        "colours": {"urban": "#000000", "swamp": "#000000", "cultivated land": "#fcfcfb"},
        "labels": {"urban": "town", "swamp": "town"},
    }
    assert schema.comparison_problems(small) == [
        "landcover.toml: land_use.colours.swamp must differ from that of urban, not '#000000'.",
        "landcover.toml: land_use.labels.swamp must differ from that of urban, not 'town'.",
        'landcover.toml: land_use.labels."cultivated land" is required for a type of tables.roughness, and is missing.',
        'landcover.toml: land_use.colours."cultivated land" must differ from style.colours.surface in figures.toml, '
        "not '#fcfcfb'.",
    ]


def test_colour_of_a_type_without_a_roughness_may_repeat(small):
    with_value(small["landcover"], "land_use/colours/water", "#000000")
    assert schema.comparison_problems(small) == []


def test_line_break_in_a_compared_text_stays_in_one_line(small):
    small["site"]["objectives"][0]["pollutant"] = "NO\n2"
    assert schema.comparison_problems(small) == [
        r"site.toml: objectives_used.no2_1h must name an objective for 'NO2', 1-hour, not 'HOUR' for 'NO\n2', 1-hour."
    ]


def test_line_break_in_a_pollutant_stays_in_one_line(small):
    small["inventory"]["comparison"][1]["pollutant"] = "C\nO"
    assert schema.comparison_problems(small) == [
        "inventory.toml: comparison (item 2).ap42 must name AP-42 factors of the pollutant of this item, "
        r"which start with 'C\nO_ap42', not 'CO_ap42_controlled'."
    ]


# ---------------------------------------------------------------- scenarios

RUN = "site.toml: scenarios.run (item "
PERIOD = {"start_date": "2030-01-10", "start_hour": 10, "length_h": 72}


@pytest.mark.parametrize(
    ("item", "change", "problem"),
    [
        (0, {"engines": "two"}, ".engines must be one of 'none', 'one', 'all', not 'two'."),
        (0, {"hours": "night"}, ".hours must be one of 'every', 'window', 'schedule', not 'night'."),
        (0, {"load": "full"}, ".load must be one of 'governing', 'emergency', not 'full'."),
        (0, {"results": []}, ".results must have 1 or more items, not 0."),
        (0, {"results": ["nox_1h", "nox_1h"]}, ".results must not repeat 'nox_1h'."),
        (0, {"id": "Test_run"}, ".id must be a name of letters, digits and hyphens, with single blanks inside"),
        (0, {"label": "{load}"}, ".label uses the field {load}"),
        (0, {"label": "north | south"}, ".label must be one line without the sign |"),
        (0, {"page_label": "north\nsouth"}, ".page_label must be one line without the sign |"),
        (0, {"hours": PERIOD | {"start_hour": 0}}, ".hours.start_hour must be"),
        (0, {"hours": PERIOD | {"length_h": 0}}, ".hours.length_h must be"),
        (0, {"hours": PERIOD | {"start_date": "10 January"}}, ".hours.start_date must be a date such as 2030-01-31"),
        (0, {"hours": {"start_hour": 10, "length_h": 72}}, ".hours.start_date is required and is missing."),
        (0, {"hours": 5}, ".hours must be a text"),
    ],
)
def test_wrong_value_of_a_scenario_is_reported(files, item, change, problem):
    files["site"]["scenarios"]["run"][item] |= change
    (found,) = schema.file_problems("site", files["site"])
    assert found.startswith(f"{RUN}{item + 1}){problem}")


@pytest.mark.parametrize(
    ("item", "change", "problem"),
    [
        (
            2,
            {"hours": "window"},
            "hours must be 'every' when engines is 'none', since the boiler is always on, not 'window'",
        ),
        (2, {"load": "governing"}, "load must be left out when engines is 'none'"),
        (
            2,
            {"notes": {"no2_1h_tier_1": "at {load}"}},
            "notes.no2_1h_tier_1 uses the field {load}, and a scenario without engines has no load",
        ),
        (
            0,
            {"hours": "schedule"},
            "hours must not be 'schedule' when engines is 'one', since the schedule says which engine runs",
        ),
        (
            0,
            {
                "results": ["nox_1h", "no2_1h", "highest_hour", "pm25"],
                "fields": ["no2_dv_total_conversion", "no2_dv_arm2", "no2_dv_olm"],
            },
            None,
        ),
        (
            1,
            {"results": ["nox_1h", "no2_1h", "completeness"]},
            "fields must not hold 'annual_no2_total_conversion' without 'no2_annual' among the results",
        ),
        (0, {"label": "{boiler}"}, "label must have words beside {boiler}"),
        (0, {"page_label": " {boiler:>5} "}, "page_label must have words beside {boiler}"),
        (0, {"notes": {"pm25": "a"}}, "notes must not hold 'pm25' without 'pm25' among the results"),
        (
            0,
            {"results": ["nox_1h", "no2_1h", "completeness"], "hours": PERIOD},
            "results must not hold 'completeness' unless hours is 'every' or 'window'",
        ),
        (
            1,
            {"id": "test fleet"},
            "id must not start with the word of 'Test run', since it names the columns of the scenario, not 'test fleet'",
        ),
        (
            1,
            {"id": "Te-st"},
            "id must not start with the word of 'Test run', since it names the columns of the scenario, not 'Te-st'",
        ),
        (0, {"hours": PERIOD}, None),
        (
            0,
            {"hours": PERIOD | {"start_date": "2030-02-30"}},
            "hours.start_date must be a day of the calendar, not '2030-02-30'",
        ),
        (
            0,
            {"hours": PERIOD | {"start_date": "2032-01-01"}},
            "hours.start_date must lie in meteorology.years, not on '2032-01-01'",
        ),
        # From hour ending 23 on the last day there are two hours to midnight.
        (0, {"hours": {"start_date": "2031-12-31", "start_hour": 23, "length_h": 2}}, None),
        (
            0,
            {"hours": {"start_date": "2031-12-31", "start_hour": 23, "length_h": 3}},
            "hours.length_h must be at most 2 h, from its start to the end of meteorology.years, not 3",
        ),
    ],
)
def test_parts_of_a_scenario_have_to_fit(small, item, change, problem):
    small["checks"]["direct_runs"], small["report"]["pages"] = (
        {},
        {},
    )  # so that only the scenario itself is held against the rules
    small["site"]["scenarios"]["run"][1]["results"].remove("completeness")  # which only one of them can have
    small["site"]["scenarios"]["run"][item] |= change
    small["figures"]["map_near"]["scenario"] = small["figures"]["map_domain"]["scenario"] = "Test run"
    small["sensitivity"]["columns"][1]["scenario"] = small["site"]["scenarios"]["run"][1]["id"]
    found = [line for line in schema.comparison_problems(small) if line.startswith("site.toml")]
    assert found == ([f"{RUN}{item + 1}).{problem}."] if problem else [])


@pytest.mark.parametrize("results", [["no2_1h", "completeness"], ["no2_1h"]])
def test_scheduled_scenario_has_no_table_on_months_with_few_data(small, results):
    fleet = small["site"]["scenarios"]["run"][1]
    fleet |= {"hours": "schedule", "results": results, "fields": []}
    small["checks"]["direct_runs"], small["report"]["pages"] = {}, {}
    found = [line for line in schema.comparison_problems(small) if line.startswith(RUN)]
    reason = f"{RUN}2).results must not hold 'completeness' unless hours is 'every' or 'window'."
    assert found == ([reason] if "completeness" in results else [])


def test_table_and_column_that_only_one_scenario_can_have(small):
    first = small["site"]["scenarios"]["run"][0]
    first |= {"results": ["nox_1h", "no2_1h", "no2_annual", "pm25", "completeness"]}
    first |= {"fields": [*first["fields"], "annual_no2_total_conversion"]}
    found = [line for line in schema.comparison_problems(small) if line.startswith(RUN)]
    assert found == [
        f"{RUN}2).results must not hold 'completeness', which item 1 has.",
        f"{RUN}2).fields must not hold 'annual_no2_total_conversion', which item 1 has.",
    ]


def test_worked_scenario_without_a_load_is_reported(files):
    del files["checks"]["worked_cases"]["scenarios"]["run"][0]["load"]
    assert schema.file_problems("checks", files["checks"]) == [
        "checks.toml: worked_cases.scenarios.run (item 1).load is required and is missing."
    ]


def test_scenario_with_engines_needs_a_load(small):
    del small["site"]["scenarios"]["run"][0]["load"]
    assert schema.comparison_problems(small) == [
        f"{RUN}1).load is required for a scenario with engines, and is missing."
    ]


def test_scenario_of_the_boiler_needs_a_boiler(small):
    del small["site"]["boiler"], small["site"]["scenarios"]["boiler_hours_per_year"]
    assert schema.comparison_problems(small) == [f"{RUN}3).engines must not be 'none', since the site has no boiler."]


@pytest.mark.parametrize(
    ("file", "key", "value", "problem"),
    [
        ("checks", "direct_runs/fleet_scenario", "Test run", "direct_runs.fleet_scenario must name a scenario with all engines in every hour or in the window, not 'Test run'"),
        ("checks", "direct_runs/unit_scenario", "Fleet", "direct_runs.unit_scenario must name a scenario with engines in the window, not 'Fleet'"),
        ("figures", "map_near/scenario", "Fleet", "map_near.scenario must name a scenario with 'no2_dv_total_conversion' among its fields, not 'Fleet'"),
        ("figures", "map_domain/scenario", "Boiler", "map_domain.scenario must name a scenario with 'no2_dv_arm2' among its fields, not 'Boiler'"),
        ("sensitivity", "columns/1/scenario", "Boiler", "columns (item 2) needs 'nox_1h' among the results of 'Boiler'"),
        ("sensitivity", "columns", [{"scenario": "Test run", "statistic": "no2_tier1", "name": name, "heading": name} for name in "ab"], "columns (item 2) must not repeat 'no2_tier1' of 'Test run'"),
        ("report", "pages", {"a.md": ["annual", "results_pm"]}, 'pages."a.md" lists \'results_pm\', and no scenario of site.toml has \'pm25\''),
        ("report", "pages", {"a.md": ["conditions"]}, 'pages."a.md" lists \'conditions\', and no scenario of site.toml has one of \'design_hours\', \'highest_hour\''),
    ],
)  # fmt: skip
def test_named_scenario_has_what_it_is_named_for(small, file, key, value, problem):
    with_value(small[file], key, value)
    assert schema.comparison_problems(small) == [f"{file}.toml: {problem}."]


def test_direct_runs_may_name_no_scenario(files):
    direct = files["checks"]["direct_runs"]
    del direct["fleet_scenario"], direct["unit"]
    assert schema.file_problems("checks", files["checks"]) == []
    assert schema.comparison_problems(files) == [
        "checks.toml: direct_runs.unit is required with unit_scenario, and is missing."
    ]
    del direct["unit_scenario"]
    assert schema.file_problems("checks", files["checks"]) == []
    assert schema.reference_problems(files) == schema.comparison_problems(files) == []


def test_case_without_saved_fields_has_no_maps(files):
    for scenario in files["site"]["scenarios"]["run"]:
        scenario.pop("fields", None)
    assert [line.split(" must")[0] for line in schema.comparison_problems(files)] == [
        "figures.toml: map_near.scenario",
        "figures.toml: map_domain.scenario",
    ]
    del files["figures"]["map_near"]["scenario"], files["figures"]["map_domain"]["scenario"]
    files["figures"]["map_near"]["half_width_m"] = 1  # which a drawn map could not have
    assert schema.file_problems("site", files["site"]) == schema.file_problems("figures", files["figures"]) == []
    assert schema.reference_problems(files) == schema.comparison_problems(files) == []


def test_order_of_the_rows_has_every_scenario(files):
    scenarios = files["site"]["scenarios"]
    scenarios["row_order"] = ["T-bound", "T-sched", "E-bound", "Night"]
    assert schema.reference_problems(files) == [
        "site.toml: scenarios.row_order names 'Night', which is not in scenarios.run.id of site.toml.",
        "site.toml: scenarios.run.id names 'Boiler alone', which is not in scenarios.row_order of site.toml.",
    ]


def test_worked_cases_have_a_scenario_for_each_of_them(small):
    small["checks"]["worked_cases"]["scenarios"]["run"][1]["engines"] = "all"
    small["checks"]["worked_cases"]["scenarios"]["run"][2]["load"] = "governing"
    assert schema.comparison_problems(small) == [
        f"checks.toml: worked_cases.scenarios.run must have a scenario with {wanted}, which a worked case runs."
        for wanted in (
            "engines = 'one', hours = 'window' and load = 'governing'",
            "engines = 'all', hours = 'every' and load = 'emergency'",
        )
    ]


@pytest.mark.parametrize(
    ("name", "field", "column"),
    [
        ("T-bound", "no2_dv_arm2", "tbound_no2_dv_arm2"),
        ("Night run", "nox_max_1h", "night_nox_max_1h"),
        ("T-bound", "annual_no2_total_conversion", "annual_no2_total_conversion"),
    ],
)
def test_column_starts_with_the_first_word_of_the_scenario(name, field, column):
    assert schema.field_column(name, field) == column


def test_two_tests_in_one_hour(small):
    with_value(small["site"], "scenarios/scheduled_hours", {"G": 10, "H": 10, "J": 11, "K": 12})
    assert schema.comparison_problems(small) == [
        f"site.toml: scenarios.scheduled_hours.{unit} must be an hour of its own, and 10 comes twice." for unit in "GH"
    ]


def test_hours_of_a_leap_year_are_counted(small):
    with_value(small["site"], "meteorology/years", [2028])
    with_value(small["calpuff"], "runs/prime_year_index", 0)
    with_value(small["calpuff"], "comparison/top_hours_fraction", 0.000057)
    assert schema.comparison_problems(small) == []


@pytest.mark.parametrize("text", ["schema_version = " + "9" * 5000, "a = " + "[" * 5000])
def test_file_that_the_parser_gives_up_on(tmp_path, text):
    (tmp_path / "site.toml").write_text(text, encoding="utf-8")
    (found,) = [problem for problem in schema.folder_problems(tmp_path) if problem.startswith("site.toml")]
    assert found.startswith("site.toml: the file cannot be read as TOML, ")


@pytest.mark.parametrize("ending", [b"\r", b"\r\r\n"])
def test_file_is_read_as_the_steps_read_it(tmp_path, monkeypatch, ending):
    (tmp_path / "site.toml").write_bytes(b"schema_version = 1" + ending + b"[project]" + ending)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    with pytest.raises(tomllib.TOMLDecodeError):
        config.load("site")
    (found,) = [problem for problem in schema.folder_problems(tmp_path) if problem.startswith("site.toml")]
    assert found.startswith("site.toml: the file cannot be read as TOML, ")


def test_file_that_cannot_be_opened(plant, tmp_path):
    # A folder in place of the file fails to open on every system.
    (tmp_path / "plant.toml").mkdir()
    (found,) = schema.folder_problems(tmp_path)
    assert re.fullmatch(r"plant\.toml: the file cannot be opened, [\w ]+\.", found)


def test_source_id_that_two_sources_share(small):
    small["site"]["boiler"]["id"] = "S2L100"
    assert schema.comparison_problems(small) == [
        "aermod.toml: sources.id_format must give each source an id of its own, and 'S2L100' comes twice."
    ]


def test_grid_spacing_wider_than_its_half_width(small):
    with_value(small["site"], "receptors/grids", [[100, 10], [500, 600]])
    assert schema.comparison_problems(small) == [
        "site.toml: receptors.grids (item 2) must have a spacing of at most its half width, not 600."
    ]
    with_value(small["site"], "receptors/grids", [[180, 100], [500, 50]])
    assert schema.comparison_problems(small) == [
        "site.toml: receptors.grids (item 1) must have a half width that is a whole number of spacings, not 180 with 100."
    ]


def test_folder_reports_names_and_comparisons_too(tmp_path):
    for path in config.CONFIG_DIR.glob("*.toml"):
        (tmp_path / path.name).write_bytes(path.read_bytes())
    settings = (tmp_path / "calpuff.toml").read_text(encoding="utf-8")
    changed = re.sub(r"(?m)^prime_year_index = \d+", "prime_year_index = 90", settings)
    (tmp_path / "calpuff.toml").write_text(changed, encoding="utf-8")
    settings = (tmp_path / "checks.toml").read_text(encoding="utf-8")
    changed = re.sub(r'(?m)^unit = "\w+"', 'unit = "NONE"', settings)
    (tmp_path / "checks.toml").write_text(changed, encoding="utf-8")
    names, comparison = schema.folder_problems(tmp_path)
    assert names.startswith("checks.toml: direct_runs.unit names 'NONE', which is not in ")
    assert comparison.startswith("calpuff.toml: runs.prime_year_index counts from 0")


def leaves(kind, key):
    """Every value the schema describes, with its key."""
    if isinstance(kind, Table):
        for name, item in kind.keys.items():
            yield from leaves(item, f"{key}.{name}")
    elif isinstance(kind, (Row, Axis, Named)):
        for item in (kind.item, getattr(kind, "first", None), getattr(kind, "last", None)):
            if item:
                yield from leaves(item, key)
    else:
        yield key, kind


def test_every_number_has_a_unit():
    missing = [key for name, table in schema.SCHEMA.items() for key, kind in leaves(table, name)
               if isinstance(kind, Number) and not kind.unit.strip()]  # fmt: skip
    assert not missing


def test_key_that_only_one_use_needs(files):
    hourly = files["site"]["objectives_used"]["no2_1h"]
    del next(objective for objective in files["site"]["objectives"] if objective["id"] == hourly)["value_ppb"]
    assert schema.file_problems("site", files["site"]) == []
    assert schema.comparison_problems(files) == [
        f"site.toml: objectives_used.no2_1h must name an objective with a value_ppb, which {hourly!r} lacks."
    ]


def test_quotes_and_line_breaks_in_a_key_stay_in_one_line(plant):
    (found,) = plant("units = 2", 'units = 2\n"two\\nlines \\"here\\"" = 1')
    assert found == r'plant.toml: "two\nlines \"here\"" is not a key of the schema.'


def test_every_required_key_is_missed_when_it_is_taken_away(files):
    """Each key of each table in the configuration is taken away once, and a required one is reported by its name."""

    def tables(kind, value, path):
        if isinstance(kind, Table):
            for name, item in kind.keys.items():
                if name in value:
                    yield kind, value, name
                    yield from tables(item, value[name], [*path, name])
        elif isinstance(kind, (Row, Named)):
            for item in value if isinstance(kind, Row) else value.values():
                yield from tables(kind.item, item, path)

    tried = 0
    for file, table in schema.SCHEMA.items():
        if file not in files:
            continue
        for kind, value, name in list(tables(table, files[file], [file])):
            kept = dict(value)
            del value[name]
            found = schema.file_problems(file, files[file])
            value.clear()
            value.update(kept)
            assert len(found) == (1 if kind.keys[name].required else 0), (file, name, found)
            assert all(f"{name} is required and is missing." in sentence.replace('"', "") for sentence in found)
            tried += 1
    assert tried > 200
