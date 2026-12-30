"""Further cases in ``cases/<name>/``, next to the case at the root."""

import re
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import openpyxl
import pandas as pd
import pytest

from plumetrace import __main__ as cli
from plumetrace import (
    aermod,
    aerscreen,
    background,
    bpip,
    checks,
    config,
    inventory,
    landcover,
    met,
    reference,
    report,
    runs,
    schema,
    workbook,
)

OWN = 'own_settings = ["report", "inventory"]\n'
PATHS = ["CASE", "INVENTORY", "RESULTS", "FIGURES", "MET", "MODELS", "WORK"]


@pytest.fixture
def harbour(tmp_path, monkeypatch):
    """A case ``harbour`` with the site of the root case under another name, and two topics of its own."""
    for name in PATHS:  # put back afterwards, whatever a test selects
        monkeypatch.setattr(config, name, getattr(config, name))
    monkeypatch.setattr(config, "CASES", tmp_path / "cases")
    folder = tmp_path / "cases" / "harbour"
    (folder / "config").mkdir(parents=True)
    (folder / "inventory").mkdir()
    site = (config.CONFIG_DIR / "site.toml").read_text(encoding="utf-8")
    text = re.sub(r'(?m)^name = "plumeTrace"', 'name = "harbour"', site, count=1)
    (folder / "case.toml").write_text(OWN + text, encoding="utf-8")
    for topic in ("report", "inventory"):
        (folder / "config" / f"{topic}.toml").write_bytes((config.CONFIG_DIR / f"{topic}.toml").read_bytes())
    register = config.INVENTORY / "evidence_register.csv"
    (folder / "inventory" / register.name).write_bytes(register.read_bytes())
    return folder


def change(path, old, new):
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def test_a_selected_case_has_its_own_folders_and_shares_programs_and_downloads(harbour):
    shared = config.TOOLS, config.RAW
    config.select("harbour")
    assert [getattr(config, name) for name in PATHS] == [
        harbour,
        *(harbour / part for part in ("inventory", "results", "figures", "met", "models", "_work")),
    ]
    assert shared == (config.TOOLS, config.RAW)
    config.select()
    assert config.CASE == config.ROOT
    assert config.RESULTS == config.ROOT / "results"


def test_each_topic_is_read_from_the_folder_that_holds_it(harbour):
    root = config.load("inventory"), config.load("aermod"), config.site()
    change(harbour / "config" / "inventory.toml", "load_percent = 100", "load_percent = 50")
    config.select("harbour")
    assert config.site()["project"]["name"] == "harbour"
    assert config.load("inventory")["annual"]["load_percent"] == 50
    assert config.load("aermod") is root[1]
    config.select()
    assert (config.load("inventory"), config.load("aermod"), config.site()) == root


@pytest.mark.parametrize(
    ("name", "reason"),
    [("port", "there is no case port")]
    + [
        (name, f"{name} cannot be the name of a case")
        for name in ("../cases/harbour", "harbour/config", ".", "Harbour", "_work")
    ],
)
def test_a_name_without_a_case_is_refused_and_the_selection_stays(harbour, name, reason):
    with pytest.raises(config.DataError, match=re.escape(reason)):
        config.select(name)
    assert config.CASE == config.ROOT


def test_a_folder_without_a_case_file_is_no_case(harbour):
    (harbour / "case.toml").unlink()
    with pytest.raises(config.DataError, match=r"no folder of that name with a case\.toml"):
        config.select("harbour")


def test_a_complete_case_has_no_problems(harbour):
    assert schema.case_problems(harbour) == []
    config.select("harbour")
    schema.validate()


@pytest.mark.parametrize(
    ("file", "old", "new", "problem"),
    [
        ("case.toml", OWN, "", "case.toml: own_settings is required and is missing."),
        (
            "case.toml",
            OWN,
            'own_settings = ["inventory"]\n',
            "case.toml: own_settings must contain 'report', not only ['inventory'].",
        ),
        (
            "case.toml",
            OWN,
            'own_settings = ["report", "downloads"]\n',
            "case.toml: own_settings (item 2) must be one of",
        ),
        ("case.toml", "schema_version = 1 ", "schema_version = 2 ", "case.toml: schema_version is 2, and"),
        ("case.toml", 'unit = "GEN2"', 'unit = "GEN9"', "case.toml: screening.unit names 'GEN9', which is not in"),
        ("config/inventory.toml", "load_percent = 100", "load_percent = 60", "inventory.toml: annual.load_percent"),
        # A shared file is held against the site of the case.
        (
            "case.toml",
            "latitude = 49.19\n",
            "latitude = 49.29\n",
            "figures.toml: location_map.window_lat_deg must hold site.latitude of case.toml, which is 49.29.",
        ),
        (
            "case.toml",
            "surface_longitude = -123.184",
            "surface_longitude = -122.9",
            "figures.toml: location_map.window_lon_deg must hold meteorology.surface_longitude of case.toml, which is -122.9.",
        ),
        # On the land cover window of the map, and beyond the limits that are drawn.
        (
            "case.toml",
            "latitude = 49.19\n",
            "latitude = 49.244\n",
            "figures.toml: location_map.ylim_km must hold site.latitude of case.toml, which is 7.668 km from centre_deg.",
        ),
        ("case.toml", 'id = "GEN1"', 'id = "UNIT"', "checks.toml: direct_runs.unit names 'GEN1', which is not in"),
    ],
)
def test_each_problem_names_the_file_of_the_case(harbour, file, old, new, problem):
    change(harbour / file, old, new)
    found = schema.case_problems(harbour)
    assert any(line.startswith(problem) for line in found), found
    assert not any("site.toml" in line for line in found)


@pytest.mark.parametrize("value", ["site.toml", "config/site.toml"])
def test_a_problem_shows_the_value_as_it_is_written(harbour, value):
    change(harbour / "case.toml", OWN, f'own_settings = ["report", "{value}"]\n')
    (problem,) = schema.case_problems(harbour)
    assert problem.startswith("case.toml: own_settings (item 2)")
    assert problem.endswith(f"not '{value}'.")


def test_a_command_refuses_a_case_with_a_problem_before_any_step(harbour, monkeypatch, capsys):
    started = []
    monkeypatch.setattr(cli, "run", lambda *given: started.append(given))
    change(harbour / "case.toml", 'unit = "GEN2"', 'unit = "GEN9"')
    assert cli.main(["plumetrace", "inventory", "--case=harbour"]) == 2
    assert "case.toml: screening.unit names 'GEN9'" in "".join(capsys.readouterr())
    assert started == []


def test_own_files_and_their_list_have_to_agree(harbour):
    for name in ("no2.toml", "site.toml"):
        (harbour / "config" / name).write_text("", encoding="utf-8")
    (harbour / "config" / "report.toml").unlink()
    assert schema.case_problems(harbour) == [
        "report.toml: the file is required and is missing.",
        "no2.toml: the file is in config/ of the case, and own_settings does not list it.",
        "site.toml: the file is in config/ of the case, and own_settings does not list it.",
    ]


def test_a_step_runs_in_the_folder_of_the_case(harbour, capsys):
    change(harbour / "case.toml", "fuel_sulphur_mg_per_kg = 15.0", "fuel_sulphur_mg_per_kg = 30.0")
    before = {path: path.stat().st_mtime_ns for path in (config.ROOT / "results").iterdir()}
    assert cli.main(["plumetrace", "inventory", "--case=harbour"]) == 0
    assert {path.name for path in (harbour / "results").iterdir()} == {
        "annual_emissions.csv",
        "emission_rates.csv",
        "evidence_comparison.csv",
        "stack_parameters.csv",
    }
    assert {path: path.stat().st_mtime_ns for path in (config.ROOT / "results").iterdir()} == before

    def sulphur(folder):
        rows = config.read_csv(folder / "results" / "emission_rates.csv")
        (row,) = [r for r in rows if (r["case"], r["pollutant"]) == ("100% load", "SO2")]
        return float(row["g_per_s"])

    assert sulphur(harbour) == pytest.approx(2 * sulphur(config.ROOT), abs=2e-6)  # twice the sulphur, twice the SO2


def test_check_reports_of_two_cases_are_apart(harbour, monkeypatch, tmp_path):
    def group(*_):
        name = config.site()["project"]["name"]
        checks.record("group", f"a check of {name}", True, "a value")
        return [{"check": name}]

    monkeypatch.setattr(config, "RESULTS", tmp_path)
    monkeypatch.setattr(checks, "REPORT", [])
    monkeypatch.setattr(checks, "DIRECT_RUNS", {})
    monkeypatch.setattr(checks, "hand_calculations", group)
    for name in (
        *("worked_cases", "production_cases", "meteorology", "fleet_run", "screened_engine", "engine_in_window"),
        *("ozone_limiting", "calpuff_reader", "calpuff_tables", "pages", "saved_ozone_table"),
    ):
        monkeypatch.setattr(checks, name, lambda *_: None)
    monkeypatch.setattr(checks.aermod, "load_unit", lambda tag: {"dates": None, "flags": None})
    monkeypatch.setattr(checks.post, "Clock", lambda dates, flags: None)
    monkeypatch.setattr(report, "build", lambda: None)
    monkeypatch.setattr(report, "stale", list)
    for case, folder, name in (("", tmp_path, "plumeTrace"), ("harbour", harbour / "results", "harbour")):
        if case:
            config.select(case)
        checks.build_report()
        saved = [row["check"] for row in config.read_csv(folder / checks.CHECK_REPORT)]
        assert saved == [f"a check of {name}", checks.REBUILT["check"]]
        assert config.read_csv(folder / checks.HAND_CHECKS) == [{"check": name}]


def test_land_cover_of_two_cases_is_apart(harbour, monkeypatch, tmp_path):
    asked = []

    def refuse(request, timeout):
        raise OSError("refused")

    monkeypatch.setattr(config, "RAW", tmp_path / "_raw")
    monkeypatch.setattr(landcover.urllib.request, "urlopen", refuse)
    monkeypatch.setattr(landcover.Image, "open", lambda path: asked.append(path.parent) or 1 / 0)
    for case, folder in (("", "landcover"), ("harbour", "landcover/harbour")):
        config.select(case)
        with pytest.raises(OSError, match="refused"):  # nothing is there yet
            landcover.fetch(49.0, 49.1, -123.1, -123.0)
        coverage = config.load("landcover")["service"]["coverage"]
        (tmp_path / "_raw" / folder / f"window_{coverage}.tif").write_bytes(b"")
        with pytest.raises(ZeroDivisionError):
            landcover.fetch(49.0, 49.1, -123.1, -123.0)
    assert asked == [tmp_path / "_raw" / "landcover", tmp_path / "_raw" / "landcover" / "harbour"]


def test_cases_follow_each_other_in_one_process(harbour):
    change(harbour / "case.toml", "emergency_hours_per_year_assumed = 24 ", "emergency_hours_per_year_assumed = 48 ")
    change(harbour / "config" / "inventory.toml", "load_percent = 100", "load_percent = 50")
    found = {}
    for case in ("", "harbour", ""):
        config.select(case)
        (row,) = [
            r for r in inventory.annual_emissions() if r["activity"].startswith("emergency") and r["pollutant"] == "NOx"
        ]
        # Four engines at the NOx rate of the annual load, for the emergency hours of the year.
        rate = inventory.generator_case({"": 100, "harbour": 50}[case])["rates_g_per_s"]["NOx"]
        hours = {"": 24, "harbour": 48}[case]
        assert row["t_per_year"] == pytest.approx(4 * rate * hours * 3600 / 1e6, abs=1e-5)
        assert found.setdefault(case, row) == row
    assert found["harbour"]["t_per_year"] < found[""]["t_per_year"]


def test_a_command_without_a_case_returns_to_the_root(harbour, monkeypatch):
    seen = []
    monkeypatch.setattr(cli, "run", lambda step, args: seen.append(config.CASE))
    for option in (["--case=harbour"], []):
        assert cli.main(["plumetrace", "tables", *option]) == 0
    assert seen == [harbour, config.ROOT]


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (["--case=port"], "there is no case port"),
        (["--case="], "--case takes the name of one case"),
        (["--case=harbour", "--case=harbour"], "--case takes the name of one case"),
        (["--case"], "tables does not take --case"),
    ],
)
def test_a_wrong_case_option_ends_before_a_step(harbour, monkeypatch, capsys, options, message):
    monkeypatch.setattr(cli, "run", lambda *args: pytest.fail("a step was started"))
    assert cli.main(["plumetrace", "tables", *options]) == 2
    assert message in capsys.readouterr().err


def test_pages_and_reference_values_are_those_of_the_case(harbour, monkeypatch):
    pages = '[pages]\n"report.md" = ["annual"]\n'
    text = (harbour / "config" / "report.toml").read_text(encoding="utf-8")
    start = text.index("[pages]")
    end = text.find("\n[", start + 1)
    (harbour / "config" / "report.toml").write_text(
        text[:start] + pages + (text[end:] if end > 0 else ""), encoding="utf-8"
    )
    config.select("harbour")
    assert schema.case_problems(harbour) == []
    assert report.stale() == ["report.md"]
    page = harbour / "report.md"
    page.write_text("Before.\n<!-- table:annual -->\nold\n<!-- /table -->\nAfter.\n", encoding="utf-8")
    monkeypatch.setitem(report.BLOCKS, "annual", lambda: "new")
    report.build()
    assert page.read_text(encoding="utf-8") == "Before.\n<!-- table:annual -->\nnew\n<!-- /table -->\nAfter.\n"
    assert report.stale() == []
    assert reference._locations(None, None) == (harbour, harbour / "reference")


# The scenarios of that case: both engines in the test window, and an outage of 72 hours from 10 January 2022.
QUAY_SCENARIOS = """
row_order = ["Outage", "Fleet test"]

[[scenarios.run]]
id = "Fleet test"
label = "Both engines in the test window"
engines = "all"
hours = "window"
load = "governing"
results = ["nox_1h", "no2_1h", "baseline_methods", "design_hours", "highest_hour", "completeness"]
fields = ["no2_dv_total_conversion", "no2_dv_arm2"]
notes = { nox_1h = "{engines} at {load}{boiler}" }

[[scenarios.run]]
id = "Outage"
label = "Outage of 72 hours"
page_label = "{engines} for 72 hours{boiler}"
engines = "all"
hours = { start_date = "2022-01-10", start_hour = 10, length_h = 72 }
load = "emergency"
results = ["nox_1h", "no2_1h", "no2_annual", "pm25", "highest_hour"]
fields = ["nox_max_1h", "pm25_rolling_24h"]
notes = { pm25 = "at {load}" }

"""
# Two generators, two buildings and no boiler, with few receptors.
QUAY = [
    (r'(?s)\[\[generator\.unit\]\]\nid = "GEN3".*?(?=# -+ scenarios)', ""),
    (r"(?m)^boiler_hours_per_year = .*\n", ""),
    (r"(?m)^scheduled_hours = .*", "scheduled_hours = { GEN1 = 10, GEN2 = 11 }"),
    (r"(?ms)^row_order = .*?(?=^# -)", QUAY_SCENARIOS),
    (r"(?m)^grids = .*", "grids = [[200.0, 200.0], [500.0, 500.0]]"),
    (r"spacing_m = 20\.0", "spacing_m = 45.0"),
    (
        r"(?m)^\[boundary\]",
        """[[building]]
id = "SHED"
height_m = 4.0
corners_m = [[70.0, 0.0], [90.0, 0.0], [90.0, 30.0], [80.0, 30.0], [80.0, 10.0], [70.0, 10.0]]

[boundary]""",
    ),
]
# The other topics that name a scenario, with what is changed in the files of the root case.
QUAY_TOPICS = {
    "checks": [
        (r'(?m)^fleet_scenario = "E-bound"', 'fleet_scenario = "Fleet test"'),
        (r'(?m)^unit_scenario = "T-bound"', 'unit_scenario = "Fleet test"'),
    ],
    "figures": [(r'(?m)^scenario = "T-bound"', 'scenario = "Fleet test"')] * 2,
    "sensitivity": [
        (
            r"(?ms)^\[\[columns\]\].*?(?=^\[cases)",
            """[[columns]]
scenario = "Outage"
statistic = "nox_highest_hour"
name = "outage"
heading = "Outage, highest hour"

[[columns]]
scenario = "Fleet test"
statistic = "no2_tier2"
name = "fleet test"
heading = "Fleet test, ARM2"

""",
        )
    ],
}
RESPONSE = 10.0  # ug/m3 per g/s at the first receptor in every hour, falling by 1% of it from one to the next


def surface_file(years):
    """An AERMET surface file with the same wind in every hour and the screening temperatures of the root case."""
    lines = ["header"]
    for hour in pd.date_range(f"{min(years)}-01-01 00:00", f"{max(years)}-12-31 23:00", freq="h"):
        day = f"{hour.year} {hour.month} {hour.day} {hour.day_of_year} {hour.hour + 1}"
        temperature = 259.15 if hour.day_of_year == 1 else 305.15
        lines.append(
            f"{day} 10 0.3 0.5 0.01 500 400 -50 0.1 1 0.2 3 {15 * hour.hour} 10 {temperature} 2 0 0 50 1013 5 ADJ NoSubs"
        )
    return "\n".join(lines) + "\n"


def response(count):
    return RESPONSE * (1.0 - 0.01 * np.arange(count))


class Programs:
    """Stands in for the model programs. Each leaves the files that the package reads from it."""

    def __init__(self):
        self.surface = surface_file(config.site()["meteorology"]["years"])

    @contextmanager
    def open_run(self, folder, **_):
        folder.mkdir(parents=True, exist_ok=True)

        def launch(command, *args, **options):
            getattr(self, Path(command[0]).stem.lower())(folder)
            (folder / "run.log").write_text("ended")

        yield SimpleNamespace(folder=folder, reuse=lambda *_: False, launch=launch, wait=lambda: 0, exit_code=0)

    def aermet(self, folder):
        (folder / f"{folder.name}.sfc").write_text(self.surface)
        for kind in ("pfl", "msg", "rpt"):
            (folder / f"{folder.name}.{kind}").write_text("profile\n")

    def bpipprm(self, folder):
        rows = [
            f"SO {keyword} {stack['id']} " + "10.0 " * 6
            for stack in bpip.stacks()
            for keyword in bpip.KEYWORDS
            for _ in range(6)
        ]
        (folder / "bpip.out").write_text("\n".join(rows))
        (folder / "bpip.sum").write_text("summary")

    def aerscreen(self, folder):
        for name in ("AERSCREEN.OUT", "aerscreen.inp"):
            (folder / name).write_text("screening")

    def aermod(self, folder):
        """The tables of a direct run. Every day has the same hours, and ample ozone turns 90% of the NOx into NO2."""
        words = [line.split() for line in (folder / "aermod.inp").read_text().splitlines()]
        day = np.zeros(24)
        for source, rate in ((line[1], float(line[2])) for line in words if line[:1] == ["SRCPARAM"]):
            factors = [float(value) for line in words if line[:2] == ["EMISFACT", source] for value in line[3:]]
            day += rate * np.array(factors or [1.0] * 24)
        share = 0.9 if folder.name.startswith("check_olm") else 1.0
        for line in (line for line in words if line and line[0] == "PLOTFILE"):
            total = day.max() if line[1] == "1" else day.mean()  # an hour, or 24 hours or the period
            values = share * total * response(self.receptors(words))
            (folder / line[-1]).write_text("".join(f" 0.0 0.0 {value:.8f}\n" for value in values))
        for name in ("aermod.out", "summary.txt"):
            (folder / name).write_text("ended")

    @staticmethod
    def receptors(words):
        return sum(line[:1] == ["DISCCART"] for line in words)

    @staticmethod
    def store_responses(folder, sources, n_receptors, rate):
        dates = aermod._met_dates(aermod._met_files(folder)[0])
        np.save(folder / "dates.npy", dates)
        np.save(folder / "hour_flags.npy", np.zeros((2, len(dates)), dtype=bool))
        for source in sources:
            chi = np.tile(response(n_receptors).astype(np.float32), (len(dates), 1))
            np.save(folder / f"chi_{source['id']}.npy", chi)


def land(lat_min, lat_max, lon_min, lon_max, name="window"):
    """A land cover window with water in its western half and built-up land in the other."""
    corners = [landcover.to_grid(lat, lon) for lat in (lat_min, lat_max) for lon in (lon_min, lon_max)]
    west, north = min(east for east, _ in corners), max(north for _, north in corners)
    columns = int((max(east for east, _ in corners) - west) / landcover._cell())
    rows = int((north - min(north for _, north in corners)) / landcover._cell())
    codes = {land_type: code for code, land_type in landcover.class_to_type().items()}
    classes = np.full((rows, columns), codes["urban"])
    classes[:, : columns // 2] = codes["water"]
    return classes, west, north


def station_hours(parameter, year):
    """The same value in every hour, in ppb for NO2 and ozone and in ug/m3 for PM2.5."""
    hours = pd.date_range(f"{year}-01-01 00:00", f"{year}-12-31 23:00", freq="h")
    series = pd.Series({"NO2": 10.0, "PM25": 5.0, "O3": 1000.0}[parameter], index=hours)
    series.attrs["validation"] = ["valid"]
    return series


@pytest.fixture
def programs(tmp_path, monkeypatch):
    """Stand-ins for the model programs, the downloads and the readers of the programs' own reports."""
    stand_in = Programs()
    monkeypatch.setattr(config, "TOOLS", tmp_path / "tools")
    for name in ("aerscreen/AERSCREEN.exe", "aerscreen/MAKEMET.exe", "aermod/aermod.exe", "bpip/Bpipprm.exe"):
        (config.TOOLS / name).parent.mkdir(parents=True, exist_ok=True)
        (config.TOOLS / name).write_bytes(b"")
    monkeypatch.setattr(runs, "open_run", stand_in.open_run)
    monkeypatch.setattr(runs, "require", lambda *given: None)
    monkeypatch.setattr(met, "prepare_surface", lambda path: 0)
    monkeypatch.setattr(met, "prepare_upper_air", lambda path, station: 0)
    monkeypatch.setattr(aermod, "_check_listing", lambda folder: None)
    monkeypatch.setattr(aermod, "_store_responses", stand_in.store_responses)
    found = ["scaled_24h", "scaled_annual", "distance_m", "boundary_1h", "heat_flux_w_m2", "ustar_m_s"]
    found += ["flow_direction_deg", "mixing_height_m", "monin_obukhov_m", "wind_speed_m_s", "ambient_k"]
    monkeypatch.setattr(aerscreen, "parse", lambda text: dict.fromkeys(found, 5.0) | {"max_1h": 100.0})
    monkeypatch.setattr(landcover, "fetch", land)
    monkeypatch.setattr(background, "hourly", station_hours)


def with_changes(text, changes):
    """The text after each change, a pattern that has to be there and what takes its place."""
    for old, new in changes:
        text, count = re.subn(old, new.replace("\\", r"\\"), text, count=1)
        assert count == 1, old
    return text


@pytest.fixture
def quay(harbour):
    """The case with two generators, two buildings, no boiler and its own scenarios, and one page with every table of its steps."""
    path = harbour / "case.toml"
    own = [(re.escape(OWN), f"own_settings = {['report', 'inventory', *QUAY_TOPICS]}\n".replace("'", '"'))]
    path.write_text(with_changes(path.read_text(encoding="utf-8"), own + QUAY), encoding="utf-8")
    for topic, changes in QUAY_TOPICS.items():
        text = (config.CONFIG_DIR / f"{topic}.toml").read_text(encoding="utf-8")
        (harbour / "config" / f"{topic}.toml").write_text(with_changes(text, changes), encoding="utf-8")
    register = harbour / "inventory" / "evidence_register.csv"
    lines = register.read_text(encoding="utf-8").splitlines(keepends=True)
    register.write_text("".join(line for line in lines if not line.startswith("BOIL,")), encoding="utf-8")
    documents = config.INVENTORY / "documents.csv"
    (harbour / "inventory" / documents.name).write_bytes(documents.read_bytes())
    blocks = [name for name in report.BLOCKS if not name.startswith("calpuff")]
    (harbour / "report.md").write_text(
        "".join(f"<!-- table:{name} -->\n<!-- /table -->\n\n" for name in blocks), encoding="utf-8"
    )
    settings = harbour / "config" / "report.toml"
    text = settings.read_text(encoding="utf-8")
    listed = ", ".join(f'"{name}"' for name in blocks)
    text = re.sub(r"(?s)\[pages\]\n.*?(?=\n\[)", f'[pages]\n"report.md" = [{listed}]\n', text)
    settings.write_text(text, encoding="utf-8")
    return harbour


def root_state():
    """Every file of the root case that a step writes, with its time, and the numbers worked out from its inputs."""
    folders = [config.ROOT / name for name in ("results", "figures", "models", "met", "docs", "inventory")]
    files = [path for folder in folders for path in folder.rglob("*")] + [config.ROOT / "README.md"]
    tables = {name: report.BLOCKS[name]() for name in ("rates", "annual", "headline", "sensitivity", "screening")}
    return (
        {path: path.stat().st_mtime_ns for path in files},
        (inventory.annual_emissions(), aermod.unit_sources(), aermod.receptors(), tables),
    )


def test_a_case_with_its_own_scenarios_and_no_boiler_goes_through_every_step(quay, programs, capsys):
    root = root_state()
    assert schema.case_problems(quay) == []
    # The step "tables" comes before the checks have written their files, whose tables it leaves empty.
    assert cli.main(["plumetrace", "all", "--case=harbour"]) == 0, capsys.readouterr()
    assert report.stale() == []
    workbook.build_file()

    # The full-load NOx rate of the sheet is 6.20 g/bhp-h at 3280 bhp, and the response of the first receptor is the highest.
    both = 2 * 6.20 * 3280 / 3600 * RESPONSE
    summary = config.read_csv(quay / "results" / "results_summary.csv")
    found = {
        (row["scenario"], row["pollutant"], row["statistic"][:13], row["method"][:6]): float(row["increment_ug_m3"])
        for row in summary
    }
    assert found["Fleet test", "NOx", "highest 1-hou", "as NO2"] == pytest.approx(both, abs=0.006)
    assert found["Fleet test", "NO2", "3-year mean o", "Tier 1"] == pytest.approx(both, abs=0.006)
    assert found["Outage", "NOx", "highest 1-hou", "as NO2"] == pytest.approx(both, abs=0.006)
    # The outage lies on four days, and the statistic is the eighth highest day.
    assert [found["Outage", "NO2", "3-year mean o", tier] for tier in ("Tier 1", "Tier 2", "Tier 3")] == [0, 0, 0]
    # 72 of the 8760 hours of 2022.
    assert found["Outage", "NO2", "annual mean, ", "Tier 1"] == pytest.approx(both * 72 / 8760, abs=0.006)
    # 0.08 g/bhp-h of PM at 3280 bhp is less than 0.18 g/bhp-h at 1640 bhp, and the outage holds 24 hours in a row.
    particles = 2 * max(0.08 * 3280, 0.18 * 1640) / 3600 * RESPONSE
    assert found["Outage", "PM2.5", "highest rolli", "primar"] == pytest.approx(particles, abs=0.006)
    assert {row["scenario"] for row in summary} == {"Fleet test", "Outage"}
    assert {row["note"] for row in summary} == {"", "two engines at full load", "at full or half load"}

    events = config.read_csv(quay / "results" / "controlling_conditions.csv")
    assert [(event["scenario"], event["quantity"].split(", ", 1)[1], event["year"]) for event in events] == [
        *(("Fleet test", "eighth-highest daily maximum, two engines", year) for year in ("2021", "2022", "2023")),
        ("Fleet test", "highest hour, two engines", "2021"),
        ("Outage", "highest hour, two engines", "2022"),
    ]
    assert (events[-1]["date"], events[-1]["hour_ending"]) == ("2022-01-10", "10")
    fields = config.read_csv(quay / "results" / "receptor_fields.csv")[0]
    names = ["fleet_no2_dv_total_conversion", "fleet_no2_dv_arm2", "outage_nox_max_1h", "outage_pm25_rolling_24h"]
    assert list(fields)[3:] == names
    (base, *_) = config.read_csv(quay / "results" / "sensitivity.csv")
    assert list(base)[2::2] == ["outage_nox_highest_hour_ug_m3", "fleet_no2_tier2_ug_m3"]
    page = (quay / "report.md").read_text(encoding="utf-8")
    assert "| Two engines for 72 hours |" in page
    assert "| Case | What changes | Outage, highest hour | Fleet test, ARM2 |" in page

    layout = (quay / "models" / "bpip" / "bpip.inp").read_text().splitlines()
    assert layout[0] == "'harbour: two buildings, two stacks'"
    assert (layout[4], "'BLDG' 1 3.00" in layout, "'SHED' 1 3.00" in layout) == ("2", True, True)
    saved = config.read_csv(quay / "results" / checks.CHECK_REPORT)
    assert {row["result"] for row in saved} == {"pass", "reported"}
    assert (quay / "figures" / "site_plan.png").exists()
    assert (quay / "inventory" / "harbour_inventory.xlsx").exists()

    # The worked cases of the checks have a plant of their own, which has a boiler. Nothing else names one.
    config.select()
    assert root_state() == root
    named = []
    for path in quay.rglob("*"):
        if path.suffix in {".csv", ".inp", ".md", ".txt"}:
            lines = path.read_text(encoding="utf-8").lower().splitlines()
            named += [(path.name, line) for line in lines if "boiler" in line and not line.startswith("worked cases,")]
    assert named == []
    sheets = openpyxl.load_workbook(quay / "inventory" / "harbour_inventory.xlsx").worksheets
    cells = [str(cell) for sheet in sheets for row in sheet.iter_rows(values_only=True) for cell in row]
    assert not [cell for cell in cells if "boiler" in cell.lower()]
