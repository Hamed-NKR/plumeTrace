"""Settings are read when a function runs, so another configuration can follow within one process."""

import copy
import json
import struct
import subprocess
import sys
import zipfile
from contextlib import contextmanager
from types import SimpleNamespace

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import pytest
from PIL import Image, TiffImagePlugin

from plumetrace import (
    aermod,
    aerscreen,
    background,
    calpuff,
    checks,
    config,
    fetch,
    inventory,
    landcover,
    met,
    plots,
    post,
    report,
    runs,
    sensitivity,
    workbook,
)
from plumetrace.schema import ConfigError

# Import of the package in a fresh interpreter. A file counts for the module whose own lines ask for it, also through a function.
READERS = """
import importlib, json, sys

opened = []
sys.addaudithook(lambda event, args: opened.append(args[0]) if event == "open" and str(args[0]).endswith(".toml") else None)
from plumetrace import config
assert not opened, opened

asked, load = {}, config.load

def noted(name):
    frame = sys._getframe(1)
    while frame.f_code.co_name != "<module>":
        frame = frame.f_back
    asked.setdefault(frame.f_globals["__name__"], []).append(name)
    return load(name)

config.load = noted
config.site()
for module in sys.argv[1:]:
    importlib.import_module(f"plumetrace.{module}")
print(json.dumps(asked))
"""


@pytest.fixture
def change(monkeypatch):
    """Give one setting another value in a copy of its file, which then takes the place of the file."""
    files, load = {}, config.load
    monkeypatch.setattr(config, "load", lambda name: files.get(name) or load(name))

    def put(name, *keys, value):
        table = files.setdefault(name, copy.deepcopy(load(name)))
        for key in keys[:-1]:
            table = table[key]
        table[keys[-1]] = value

    return put


@pytest.fixture
def results(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    return tmp_path


def test_no_module_reads_a_configuration_file_on_import():
    modules = sorted(path.stem for path in (config.ROOT / "plumetrace").glob("*.py") if path.stem != "__init__")
    found = subprocess.run(
        [sys.executable, "-c", READERS, *modules], cwd=config.ROOT, capture_output=True, text=True, check=True
    )
    assert json.loads(found.stdout) == {"__main__": ["site"]}  # a file asked for while a module runs is noted


def test_aerscreen_follows_its_settings(change, results, monkeypatch):
    before = aerscreen.surface_values()
    change("screening", "meteorology", "surface_digits", "albedo", value=1)
    assert aerscreen.surface_values() == before | {"albedo": round(before["albedo"], 1)}
    assert before["albedo"] != round(before["albedo"], 1)

    numbers = dict.fromkeys(["max_1h", "distance_m", "flow_direction_deg", "boundary_1h", "wind_speed_m_s"], 5.0)
    numbers |= dict.fromkeys(["monin_obukhov_m", "mixing_height_m", "ambient_k"], 5.0)
    monkeypatch.setattr(aerscreen, "run_case", lambda *given: numbers)
    change("screening", "source", "pollutant", value="PM")
    assert "max_1h_pm_ug_m3" in aerscreen.build()[0]

    change("screening", "source", "no2_option", value="2")
    with pytest.raises(ValueError, match="no2_option = '2'"):
        aerscreen.answers("title", 1.0, {}, [0.0, 0.0], {})


def test_aerscreen_run_has_the_time_limit_of_the_settings(change, tmp_path, monkeypatch):
    class Stopped(Exception):
        pass

    limits = []

    class Run:
        folder = tmp_path

        def __enter__(self):
            return self

        def __exit__(self, *given):
            return False

        def reuse(self):
            return False

        def launch(self, command, limit, **given):
            limits.append(limit)
            raise Stopped

    monkeypatch.setattr(runs, "open_run", lambda *given, **options: Run())
    monkeypatch.setattr(aerscreen, "answers", lambda *given: "")
    monkeypatch.setattr(aerscreen.shutil, "copyfile", lambda source, target: None)
    change("screening", "run", "timeout_s", value=7)
    with pytest.raises(Stopped):
        aerscreen.run_case("tag", "title", 1.0, {}, [0.0, 0.0])
    assert limits == [7]


def test_fetch_follows_its_settings(change, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TOOLS", tmp_path)
    (tmp_path / "dl").mkdir()
    archive = tmp_path / "dl" / "new.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.writestr("model.exe", "program")
        bundle.writestr("notes.txt", "text")
    entry = {"name": "new.zip", "path": "a/new.zip", "sha256": runs.sha256(archive), "folder": "model"}
    asked = []
    monkeypatch.setattr(fetch, "download", lambda url, path: asked.append((url, path.name)))
    change(
        "downloads", "programs", value={"scram": "https://example.org", "archive": [entry | {"members": ["model.exe"]}]}
    )
    fetch.programs()
    assert [path.name for path in (tmp_path / "model").iterdir()] == ["model.exe"]
    change("downloads", "programs", "archive", value=[entry])  # without a list of members every one is unpacked
    fetch.programs()
    assert sorted(path.name for path in (tmp_path / "model").iterdir()) == ["model.exe", "notes.txt"]
    assert asked == [("https://example.org/a/new.zip", "new.zip")] * 2

    asked.clear()
    change("downloads", "noaa", value={"isd_url": "surface {station} {year}", "igra_url": "soundings {station}"})
    change("downloads", "bc_air", "archive_url", value="air {parameter} {year}")
    fetch.data()
    assert {url.split()[0] for url, _ in asked} == {"surface", "soundings", "air"}


def test_download_follows_its_settings(change, tmp_path, monkeypatch):
    seen = []

    def refuse(request, timeout):
        seen.append((request.get_header("User-agent"), timeout))
        raise OSError("refused")

    monkeypatch.setattr(fetch.urllib.request, "urlopen", refuse)
    change("downloads", "http", value={"user_agent": "{name} test", "timeout_s": 3})
    with pytest.raises(OSError, match="refused"):
        fetch.download("https://example.org/file", tmp_path / "file")
    assert seen == [(f"{config.site()['project']['name']} test", 3)]


def raster(path, code, cell, west, north, height=None):
    """A land cover window of 40 by 40 cells of one class, with the two position tags that are read from it."""
    tags = TiffImagePlugin.ImageFileDirectory_v2()
    for tag, values in [(33550, (cell, height or cell, 0.0)), (33922, (0.0, 0.0, 0.0, west, north, 0.0))]:
        tags.tagtype[tag] = 12  # double precision
        tags[tag] = values
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(np.full((40, 40), code, dtype=np.uint8)).save(path, tiffinfo=tags)


def test_landcover_window_follows_its_settings(change, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RAW", tmp_path)
    change("landcover", "service", value={"url": "https://example.org/wcs", "coverage": "other", "timeout_s": 3})
    asked = []

    def refuse(request, timeout):
        asked.append((request.full_url, timeout))
        raise OSError("refused")

    monkeypatch.setattr(landcover.urllib.request, "urlopen", refuse)
    change("landcover", "grid", value={"cell_m": 1000.0, "origin_m": [500.0, 250.0]})
    with pytest.raises(OSError, match="refused"):
        landcover.fetch(49.0, 49.1, -123.1, -123.0)
    ((url, timeout),) = asked
    assert url.startswith("https://example.org/wcs?")
    assert "identifier=other&" in url
    assert timeout == 3
    edges = [float(edge) for edge in url.split("BoundingBox=")[1].split(",")[:4]]
    assert [edge % 1000 for edge in edges] == [500.0, 250.0, 500.0, 250.0]  # whole cells from the new corner

    window = tmp_path / "landcover" / "window_other.tif"
    raster(window, 17, 1000.0, edges[0], edges[3])
    classes, west, north = landcover.fetch(49.0, 49.1, -123.1, -123.0)
    assert (classes.shape, west, north) == ((40, 40), edges[0], edges[3])
    raster(window, 17, 1000.0, edges[0] + 1.0, edges[3] - 1.0)  # the request gives whole metres
    assert landcover.fetch(49.0, 49.1, -123.1, -123.0)[1] == edges[0] + 1.0
    # A metre and a half or a cell too far east or south, or an end short of the box on the other two sides.
    for west, north in [
        (edges[0] + 1.5, edges[3]),
        (edges[0] + 1000.0, edges[3]),
        (edges[0], edges[3] - 1000.0),
        (edges[2] - 41_000.0, edges[3]),
        (edges[0], edges[1] + 41_000.0),
    ]:
        raster(window, 17, 1000.0, west, north)
        with pytest.raises(config.DataError, match="does not cover the area asked for"):
            landcover.fetch(49.0, 49.1, -123.1, -123.0)
    for height in (500.0, float("nan")):
        raster(window, 17, 1000.0, edges[0], edges[3], height=height)
        with pytest.raises(ValueError, match="not on the 1000 m national grid"):
            landcover.fetch(49.0, 49.1, -123.1, -123.0)
    raster(window, 17, 1000.0, edges[0], edges[3])
    change("landcover", "grid", "cell_m", value=30.0)
    with pytest.raises(ValueError, match="not on the 30 m national grid"):
        landcover.fetch(49.0, 49.1, -123.1, -123.0)


@pytest.fixture
def station(change, monkeypatch):
    """A window of 400 m by 400 m around the station, with one new type in its western half and another in its eastern half."""
    place = config.site()["meteorology"]
    lat, lon = place["surface_latitude"], place["surface_longitude"]
    east, north = landcover.to_grid(lat, lon)
    window = np.repeat([[99] * 4 + [98] * 4], 8, axis=0), east - 200.0, north + 200.0
    monkeypatch.setattr(landcover, "fetch", lambda *box: window)
    change("landcover", "grid", "cell_m", value=50.0)
    change("landcover", "class_to_type", value={"98": "moss", "99": "paved"})
    change("landcover", "method", "sectors", value=1)
    change("landcover", "method", "airport_rule", value=False)
    change("landcover", "method", "winter_uses_autumn", value=False)
    bowen = {"paved": [1.0, 2.0, 3.0], "moss": [4.0, 8.0, 12.0]}
    tables = {
        "seasons": ["winter", "summer", "autumn"],
        "roughness": {"paved": [0.2, 0.3, 0.4], "moss": [0.8, 1.2, 1.6]},
        "albedo": {"moss": [0.3, 0.4, 0.5], "paved": [0.1, 0.2, 0.3]},
        "bowen": dict.fromkeys(("average", "wet", "dry"), bowen),
    }
    change("landcover", "tables", value=tables)
    return lat, lon, window


def by_season(*values):
    return pytest.approx(dict(zip(("winter", "summer", "autumn"), values, strict=True)), rel=0.01)


def test_landcover_tables_follow_their_settings(change, station):
    *place, window = station
    assert landcover.type_array(window[0])[0].tolist() == [0] * 4 + [1] * 4  # in the order of the roughness table
    halves = {"paved": 0.5, "moss": 0.5}
    found = landcover.station_characteristics(*place)
    (sector,) = found["sectors"]
    assert (sector["cells"], sector["shares"], found["box_shares"]) == (64, halves, halves)
    assert sector["z0"] == by_season(0.4, 0.6, 0.8)
    assert found["albedo"] == by_season(0.2, 0.3, 0.4)
    assert {season: values["wet"] for season, values in found["bowen"].items()} == by_season(2.0, 4.0, 6.0)
    assert list(sector["z0"]) == list(found["albedo"]) == list(found["bowen"]) == ["winter", "summer", "autumn"]
    around = landcover.setting(*place)
    assert (around["shares"], around["z0_1km"]) == (halves, by_season(0.4, 0.6, 0.8))

    distance, *_ = landcover.cell_geometry(*window, *place)
    assert distance.min() == pytest.approx(25.0 * 2**0.5, rel=0.02)
    change("landcover", "method", "winter_uses_autumn", value=True)
    assert landcover.setting(*place)["z0_1km"] == by_season(0.8, 0.6, 0.8)


def test_landcover_airport_rule_follows_its_settings(change, station):
    # Urban cells take the roughness of the rule at the station and keep the table value around the site.
    *place, _ = station
    tables = config.load("landcover")["tables"]
    change("landcover", "class_to_type", "99", value="urban")
    for name in ("roughness", "albedo"):
        change("landcover", "tables", name, "urban", value=tables[name]["paved"])
    change("landcover", "tables", "bowen", value={})
    change("landcover", "method", "airport_rule", value=True)
    change("landcover", "method", "airport_developed_z0_m", value=0.075)
    assert landcover.station_characteristics(*place)["sectors"][0]["z0"]["summer"] == pytest.approx(0.3, rel=0.01)
    assert landcover.setting(*place)["z0_1km"]["summer"] == pytest.approx(0.6, rel=0.01)


def test_landcover_step_writes_the_types_and_seasons_of_its_settings(change, station, results, monkeypatch):
    monkeypatch.setattr(config, "MET", results)
    for name, value in zip(("latitude", "longitude"), station, strict=False):
        change("site", "site", name, value=value)  # the site stands in the same window
    change("landcover", "around_station", "roughness_radius_m", value=2000.0)
    landcover.build()
    rows = config.read_csv(results / "surface_characteristics.csv")
    assert [row["season"] for row in rows] == ["winter", "summer", "autumn"]
    (row,) = config.read_csv(results / "landcover_sectors_met_station.csv")
    assert list(row)[3:] == ["cells_within_2km", "dominant_type", "paved_share", "moss_share"]


def test_met_follows_its_settings(change, tmp_path, monkeypatch):
    change("meteorology", "run", "tag", value="other")
    change("meteorology", "aermet", "methods", value=["CCVR NO_SUB"])
    station = {"id": "00000", "lat": 48.0, "lon": -125.0, "elev": 10.0}
    text = met.control_file("t", station)
    assert [line.split(maxsplit=1)[1] for line in text.splitlines() if "METHOD" in line] == ["CCVR NO_SUB"]

    monkeypatch.setattr(config, "WORK", tmp_path / "work")
    monkeypatch.setattr(config, "MET", tmp_path / "met")
    ran = []

    def run(tag):
        ran.append(tag)
        met.work_dir(tag).mkdir(parents=True)
        for suffix in ("inp", "rpt"):
            (met.work_dir(tag) / f"{tag}.{suffix}").write_text(suffix)

    monkeypatch.setattr(met, "run", run)
    met.build()
    assert ran == ["other"]
    assert sorted(path.name for path in (tmp_path / "met" / "aermet").iterdir()) == ["other.inp", "other.rpt"]


def test_met_run_and_tables_default_to_the_tag_of_the_settings(change, monkeypatch):
    class Reached(Exception):
        pass

    def stop(folder, *given, **options):
        raise Reached(folder.name if hasattr(folder, "name") else folder)

    monkeypatch.setattr(runs, "open_run", stop)
    monkeypatch.setattr(met, "finished_dir", stop)
    change("meteorology", "run", "tag", value="other")
    for step in (met.run, met.qa):
        with pytest.raises(Reached, match=r"^other$"):
            step()


def test_met_completeness_follows_its_rule(change, results, monkeypatch):
    hours = 24 * 31
    frame = {name: np.ones(hours) for name in met.SFC_COLUMNS}
    frame |= {"year": np.full(hours, 2021), "month": np.ones(hours, dtype=int), "subs": np.full(hours, "none")}
    frame |= {"calm": np.arange(hours) < 3, "missing": np.zeros(hours, dtype=bool), "valid": np.arange(hours) >= 3}
    monkeypatch.setattr(met, "finished_dir", lambda tag: results)
    monkeypatch.setattr(met, "read_sfc", lambda path: pd.DataFrame(frame))
    (results / "t.msg").write_text("")
    change(
        "meteorology", "completeness", value={"variables": ["calm_hours"], "threshold_pct": 4.0, "long_calm_run_h": 3}
    )
    summary = met.qa("t")
    assert (summary["calm_runs_of_3h_or_more"], summary["months_below_4pct_any_variable"]) == (1, 1)
    assert summary["lowest_monthly_completeness_pct"] == 3


def test_report_follows_its_settings(change, results, monkeypatch):
    config.write_csv(
        results / "annual_emissions.csv",
        [
            {"source": "s", "activity": "a", "hours_per_unit_per_year": "1", "pollutant": name, "t_per_year": "2"}
            for name in ("NOx", "CO")
        ],
    )
    change("report", "annual", "pollutants", value=["CO"])
    table = report.annual()
    assert "CO" in table
    assert "NOx" not in table

    # The column of the pairs and the words of the headings follow the factor and the rank of the comparison.
    change("calpuff", "comparison", "pair_factor", value=5)
    change("calpuff", "comparison", "period_rank", value=3)
    row = {"downwash": "d", "hours": "h", "hours_compared": "10", "ratio_highest": "1", "ratio_mean": "1"}
    config.write_csv(results / "calpuff_carryover.csv", [row | {"pairs_within_factor_5_pct": "42"}])
    table = report.calpuff_carryover()
    assert "within a factor of five" in table
    assert "42%" in table
    kinds = [
        "highest_1h",
        "ratio_highest",
        "statistic",
        "ratio_statistic",
        "mean",
        "ratio_mean",
        "correlation_of_pairs",
    ]
    row = {"model": "m", "downwash": "d", "hours": "10"} | dict.fromkeys([*kinds, "highest_in_calm_hours"], "1")
    rows = [row | {"period": period, "pairs_within_factor_5_pct": "42"} for period in ("one", "two")]
    config.write_csv(results / "calpuff_comparison.csv", rows)
    table = report.calpuff_comparison()
    assert "within a factor of five" in table
    assert "Third-highest daily maximum" in table
    assert "42%" in table


def test_report_leaves_out_what_is_below_its_limits(change, results):
    shares = [{"place": place, "land_type": "water", "share": "0.3"} for place in ("a", "b")]
    config.write_csv(results / "landcover_shares.csv", shares)
    assert "water" in report.surface()
    change("report", "surface", "min_land_share", value=0.5)
    assert "water" not in report.surface()

    names = ("tbound_no2_tier1", "tbound_no2_tier2", "ebound_nox_highest_hour", "boiler_no2_tier1")
    values = {f"{name}_ug_m3": "10" for name in names} | {f"{name}_change_pct": "4" for name in names}
    rows = [{"case": name, "what_changes": "w"} | values for name in ("base", "c")]
    config.write_csv(results / "sensitivity.csv", rows)
    assert "(+4%)" in report.sensitivity()
    change("report", "sensitivity", "min_change_pct_shown", value=5)
    assert "(+4%)" not in report.sensitivity()


def test_report_follows_its_list_of_pages(change, capsys):
    change("report", "pages", value={"docs/no_such_page.md": ["rates"]})
    assert report.stale() == ["docs/no_such_page.md"]
    report.build()
    assert capsys.readouterr().out == "tables: PROBLEM: docs/no_such_page.md is missing\n"


def test_sensitivity_follows_its_settings(change, monkeypatch):
    change("sensitivity", "receptors", "near_grids", value=1)
    change("site", "receptors", "grids", value=[[100, 10], [200, 25]])
    rows = [{"kind": kind} for kind in ("boundary", "grid 10 m", "grid 25 m", "discrete, a school")]
    monkeypatch.setattr(aermod, "receptors", lambda: rows)
    assert [row["kind"] for row in sensitivity.near_receptors()] == ["boundary", "grid 10 m", "discrete, a school"]

    monkeypatch.setattr(aermod, "unit_sources", lambda height, loads: loads)
    change("aermod", "loads", "governing_percent", "NOx", value=50)
    assert sensitivity.sources() == (50,)
    ran = {}
    monkeypatch.setattr(sensitivity, "model_run", lambda tag, **given: ran.update({tag: given}))
    change("sensitivity", "cases", "test_load", "load_percent", value=25)
    sensitivity.base_run()
    assert ran == {"sens_base": {"sources": (50, 25)}}

    change("sensitivity", "cases", "no_building", "name", value="open ground")
    change("landcover", "tables", "roughness", "urban", value=[3.0, 2.0, 2.0, 2.0])
    change("sensitivity", "cases", "roughness_table", "description", value="{z0}")
    texts = sensitivity.case_texts(0.3)
    assert (texts["no_building"][0], texts["roughness_table"][1]) == ("open ground", "3.0")


def test_sensitivity_step_gives_its_settings_to_the_runs(change, results, monkeypatch):
    change("sensitivity", "cases", "urban", "population", value=1234)
    change("sensitivity", "cases", "roughness_table", "land_use", value="swamp")
    change("landcover", "tables", "roughness", "swamp", value=[0.2, 0.6, 0.2, 0.05])
    change("sensitivity", "cases", "midday_window", "window_hours", value=[12])
    monkeypatch.setattr(landcover, "setting", lambda *place: {"z0_1km": {"summer": 0.31}})
    monkeypatch.setattr(sensitivity, "sources", lambda *given, **options: [])
    ran, surfaces, read = {}, {}, []
    monkeypatch.setattr(sensitivity, "model_run", lambda tag, **given: ran.update({tag: given}))
    monkeypatch.setattr(met, "run", lambda tag, **given: surfaces.update({tag: given}))
    names = ("tbound_no2_tier1", "tbound_no2_tier2", "ebound_nox_highest_hour", "boiler_no2_tier1")
    monkeypatch.setattr(
        sensitivity, "metrics", lambda tag, **given: read.append((tag, given)) or dict.fromkeys(names, 2.0)
    )
    rows = sensitivity.build()
    assert ran["sens_urban"]["urban_population"] == 1234
    assert surfaces[f"{met.base_tag()}_z1"] == {"roughness": 0.6}
    assert ("sens_base", {"hours": [12]}) in read
    assert len(rows) == len(read) == len(config.load("sensitivity")["cases"])


def test_sensitivity_numbers_default_to_the_base_run(change, monkeypatch):
    class Reached(Exception):
        pass

    def stop(load):
        asked.append(load)
        raise Reached

    asked, tags = [], []
    change("aermod", "loads", "governing_percent", "NOx", value=50)
    change("meteorology", "run", "tag", value="other")
    names = [source["id"] for source in aermod.unit_sources()]
    unit = {"dates": None, "flags": None, "chi": dict.fromkeys(names, np.ones((1, 1), dtype=np.float32))}
    hours = SimpleNamespace(window=lambda window: np.ones(1, dtype=bool))
    monkeypatch.setattr(aermod, "load_unit", lambda tag: unit)
    monkeypatch.setattr(post, "Clock", lambda dates, met_tag, flags: tags.append(met_tag) or hours)
    monkeypatch.setattr(inventory, "generator_case", stop)
    with pytest.raises(Reached):
        sensitivity.metrics("sens_base")
    assert (asked, tags) == ([50], ["other"])


def test_aermod_sources_follow_their_settings(change, monkeypatch):
    asked = []
    release = dict.fromkeys(("height_m", "temperature_k", "velocity_m_per_s", "diameter_m"), 1.0)
    monkeypatch.setattr(inventory, "generator_case", lambda load: asked.append(load) or release)
    monkeypatch.setattr(inventory, "boiler_case", lambda: release)
    change("site", "generator", "unit", value=[{"id": "one", "xy_m": [0.0, 0.0]}])
    change("aermod", "loads", "refined_percent", value=[75, 25])
    change("aermod", "sources", "id_format", value="U{number}P{load}")
    assert [source["id"] for source in aermod.unit_sources()[:-1]] == ["U1P75", "U1P25"]
    assert asked == [75, 25]


def test_aermod_sources_of_a_case_without_a_boiler_are_the_engines(no_boiler):
    assert [source["unit"] for source in aermod.unit_sources(loads=(100,))] == ["GEN1", "GEN2", "GEN3", "GEN4"]


def test_aermod_receptors_follow_the_edge_tolerance(change):
    # A grid of 10 m reaches 10 m past a square of 100 m, so its outer ring holds 48 points, four of them on the diagonals.
    change("site", "boundary", value={"corners_m": [[0, 0], [100, 0], [100, 100], [0, 100]], "spacing_m": 50})
    change("site", "receptors", value={"centre_m": [50, 50], "grids": [[60, 10]], "discrete": []})
    assert len(aermod.receptors()) == 8 + 48
    change("aermod", "receptors", "edge_tolerance_m", value=10.5)
    assert len(aermod.receptors()) == 8 + 4


def test_aermod_input_follows_its_settings(change, tmp_path):
    source = {"id": "S", "xy": [0.0, 0.0], "height": 1.0, "temperature": 300.0, "velocity": 1.0, "diameter": 1.0}
    settings = {"title_two": "second title", "modelopt": "CONC FLAT", "unit_pollutant": "CO", "unit_averaging": "8"}
    change("aermod", "run", value=settings)
    change("aermod", "elevations", value={"datum_elevation_m": 2.0, "hill_height_m": 7.0})
    change("meteorology", "run", "tag", value="other")
    given = {"path": tmp_path / "aermod.inp", "title": "t", "sources": [source], "rates": {"S": 1.0}, "downwash": None}
    given |= {"groups": {"ALL": ["S"]}, "receptor_rows": [{"x": 5.0, "y": 6.0}]}
    aermod.write_input(**given)
    lines = (tmp_path / "aermod.inp").read_text(encoding="ascii").splitlines()
    fields = {words[0]: words[1:] for words in map(str.split, lines) if words}
    assert fields["TITLETWO"] == ["second", "title"]
    assert (fields["MODELOPT"], fields["POLLUTID"], fields["AVERTIME"]) == (["CONC", "FLAT"], ["CO"], ["8"])
    assert (fields["LOCATION"][-1], fields["DISCCART"]) == ("2.0", ["5.00", "6.00", "2.0", "7.0"])
    assert (fields["SURFFILE"], fields["PROFFILE"]) == (["other.sfc"], ["other.pfl"])

    aermod.write_input(**given, pollutant="NO2", averaging="1", met_tag="named")  # a given value comes first
    text = (tmp_path / "aermod.inp").read_text(encoding="ascii")
    assert all(line in text for line in ("AVERTIME  1\n", "POLLUTID  NO2\n", "SURFFILE  named.sfc\n"))

    aermod.write_input(**given, pollutant="", averaging="", met_tag="")  # also an empty one
    text = (tmp_path / "aermod.inp").read_text(encoding="ascii")
    assert all(line in text for line in ("AVERTIME  \n", "POLLUTID  \n", "SURFFILE  .sfc\n"))


def test_unit_run_follows_its_rate_and_the_tag_of_the_meteorology(change, tmp_path, monkeypatch):
    seen = {}

    @contextmanager
    def opened(folder, **options):
        seen.update(options["settings"])
        yield SimpleNamespace(folder=tmp_path, reuse=lambda: True)

    def written(path, title, sources, rates, *_, met_tag, **options):
        seen.update(rates=rates, named=met_tag)

    change("aermod", "run", "unit_rate_g_per_s", value=3.0)
    change("meteorology", "run", "tag", value="other")
    with monkeypatch.context() as stand_in:
        stand_in.setattr(runs, "open_run", opened)
        stand_in.setattr(aermod, "stage_met", lambda folder, tag: seen.update(staged=tag))
        stand_in.setattr(aermod, "write_input", written)
        receptor = {"index": 0, "kind": "grid", "x": 0.0, "y": 0.0}
        for given, used in ({}, "other"), ({"met_tag": ""}, ""):
            aermod.unit_run("case", sources=[{"id": "S"}], receptor_rows=[receptor], building=False, **given)
            assert seen == {"unit_rate_g_per_s": 3.0, "rates": {"S": 3.0}, "named": used, "staged": used}

    monkeypatch.setattr(met, "finished_dir", lambda tag: tmp_path / tag)
    for folder in ("other", "work"):
        (tmp_path / folder).mkdir()
    for suffix in ("sfc", "pfl"):
        (tmp_path / "other" / f"other.{suffix}").write_text(suffix)
    aermod.stage_met(tmp_path / "work")
    assert sorted(path.name for path in (tmp_path / "work").iterdir()) == ["other.pfl", "other.sfc"]
    for suffix in ("sfc", "pfl"):
        (tmp_path / f".{suffix}").write_text(suffix)
    aermod.stage_met(tmp_path / "work", "")
    assert sorted(path.name for path in (tmp_path / "work").iterdir()) == [".pfl", ".sfc", "other.pfl", "other.sfc"]


def test_model_hours_follow_the_years_and_the_tag_of_the_settings(change, tmp_path, monkeypatch):
    change("site", "meteorology", "years", value=[1995])
    change("meteorology", "run", "tag", value="other")
    dates = np.arange(95010101, 95010125)
    (tmp_path / "errors.out").write_text("CO I440 CHKCLM: calm 1995010103\n", encoding="ascii")
    calm, missing = aermod.hour_flags(tmp_path / "errors.out", dates)
    assert (np.nonzero(calm)[0].tolist(), missing.any()) == ([2], False)

    surface = {"year": 1995, "month": 1, "day": 1, "hour": np.arange(1, 25), "calm": calm, "missing": missing}
    read = []
    monkeypatch.setattr(met, "finished_dir", lambda tag: tmp_path)
    monkeypatch.setattr(met, "read_sfc", lambda path: read.append(path.name) or pd.DataFrame(surface))
    assert post.Clock(dates).years == [1995]
    assert read == ["other.sfc"]
    assert post.Clock(dates, "").years == [1995]  # an empty tag is a given one
    assert read[1:] == [".sfc"]


def test_daily_values_follow_the_statistics_settings(change, clock):
    change("statistics", "daily", value={"min_valid_hours": 6, "p98_rank_step_days": 10})
    assert background.percentile_rank(30) == post.p98_rank(30) == 3
    # Twelve valid hours at 18 give 18 when the average divides by twelve hours, and 12 when it divides by 18.
    series = np.zeros((24, 1), dtype=np.float32)
    series[:12] = 18.0
    hours = clock(24, invalid=np.arange(12, 24))
    assert (post.daily_means(series, hours).item(), post.rolling_24h_max(series, hours).item()) == (18.0, 18.0)
    # Three valid hours at 18 are divided by the six of the setting.
    series[3:] = 0.0
    hours = clock(24, invalid=np.arange(3, 24))
    assert (post.daily_means(series, hours).item(), post.rolling_24h_max(series, hours).item()) == (9.0, 9.0)


def test_baseline_year_follows_its_limits(change, monkeypatch):
    # Half of the hours of every day are valid.
    hours = pd.date_range("2021-01-01", periods=8760, freq="h")
    series = pd.Series(np.where(hours.hour < 12, 4.0, np.nan), index=hours)
    series.attrs["validation"] = ["Level 2"]
    monkeypatch.setattr(background, "hourly", lambda parameter, year: series)
    change("baseline", "capture", "min_quarter_pct", value=40.0)
    assert background.yearly_statistics("PM25", 2021)["valid_days"] == 0
    change("statistics", "daily", "min_valid_hours", value=12)
    found = background.yearly_statistics("PM25", 2021)
    assert (found["valid_days"], found["p98_daily_mean"]) == (365, 4.0)
    change("baseline", "capture", "min_quarter_pct", value=60.0)
    with pytest.raises(config.DataError, match=r"50\.0% in one quarter is below the 60%"):
        background.yearly_statistics("PM25", 2021)


def test_archive_reader_follows_its_settings(change, monkeypatch):
    ends = pd.date_range("2021-01-01 01:00", periods=8760, freq="h").strftime("%Y-%m-%d %H:%M:%S")
    fields = {"DATE_PST": ends, "RAW_VALUE": 7.0, "UNIT": "ppb", "INSTRUMENT": "A", "VALIDATION_STATUS": "raw"}
    monkeypatch.setattr(background, "_station_rows", lambda parameter, year: pd.DataFrame(fields))
    policy = {"utc_offset_h": 0, "accepted_status": ["raw"], "lowest_value": 0.0, "highest_value": 10.0}
    change("baseline", "archive", value=policy)
    series = background.utc_hours("O3", 2021)
    assert series.attrs["validation"] == ["raw"]
    assert series.index[0].left == pd.Timestamp("2021-01-01", tz="UTC")
    change("baseline", "archive", "highest_value", value=5.0)
    with pytest.raises(config.DataError, match="values outside 0 to 5 ppb: 8760"):
        background.utc_hours("O3", 2021)


def test_baseline_tables_follow_their_rules(change, results, monkeypatch):
    change("baseline", "ozone", value={"rank": 4, "rank_min_years": 2, "rank_fewer_years": 3})
    assert [background._ozone_rank(years) for years in (1, 2)] == [3, 4]

    names = ("p98_daily_max_1h", "p98_daily_mean", "annual_mean", "capture_pct")
    values = dict.fromkeys(names, 1.0) | {"hour_of_day_p98": [1.0] * 24}
    monkeypatch.setattr(background, "yearly_statistics", lambda parameter, year: {"year": year} | values)
    change("baseline", "parameters", "statistics", value=["NO2", "CO"])
    assert list(background.build()) == ["NO2", "CO"]
    change("baseline", "year", "rule", value="median")
    with pytest.raises(ValueError, match=r"unknown year\.rule 'median'"):
        background.build()


def test_no2_curves_follow_their_settings(change):
    curves = {"straight": [0.8, -0.001], "level": [0.25]}
    change("no2", "arm2", value={"coefficients": curves, "ratio_bounds": [0.3, 0.7], "floor_search_ug_m3": [0, 900, 1]})
    change("site", "baseline", "station_category_for_arm2", value="straight")
    nox = np.array([0.0, 200.0, 800.0])
    assert post.arm2_floor_from() == pytest.approx(500.0, abs=1.0)
    assert post.arm2_ratio(nox) == pytest.approx([0.7, 0.6, 0.3])  # both bounds hold, and the curve between them
    assert post.no2_arm2(nox) == pytest.approx([0.0, 120.0, 240.0])
    assert post.arm2_ratio(nox, "level") == pytest.approx([0.3] * 3)
    change("no2", "arm2", "floor_search_ug_m3", value=[0, 100, 1])
    with pytest.raises(ConfigError, match=r"before the curve 'straight' falls to 0\.3"):
        post.arm2_ratio(nox)


def test_ozone_limit_follows_the_equilibrium_ratio(change):
    change("no2", "olm", "equilibrium_ratio", value=0.7)
    # Ozone is ample, so the result is the equilibrium ratio times NOx.
    no2 = post.no2_olm(np.array([[10.0]]), np.array([[1.0]]), np.array([100.0]))
    assert (no2.dtype, no2.item()) == (np.float32, pytest.approx(7.0))


def test_empty_name_of_a_curve_is_refused():
    with pytest.raises(KeyError):
        post.arm2_ratio(100.0, "")
    with pytest.raises(KeyError):
        post.arm2_floor_from("")


@pytest.fixture
def one_engine(change, monkeypatch):
    """One engine at loads of 75 and 25% and a boiler that gives nothing, for one hour at one receptor."""
    change("site", "generator", "unit", value=[{"id": "one"}])
    change("aermod", "loads", "refined_percent", value=[75, 25])
    change("aermod", "loads", "governing_percent", value={"NOx": 25, "PM2.5": 75})
    change("aermod", "loads", "emergency_percent", value={"NOx": [75], "PM2.5": [75, 25]})
    # The rate is one tenth of the load for NOx, and the load for CO.
    monkeypatch.setattr(inventory, "generator_case", lambda load: {"rates_g_per_s": {"NOx": load / 10, "CO": load}})
    monkeypatch.setattr(inventory, "boiler_case", lambda: {"rates_g_per_s": {"NOx": 0.0, "CO": 0.0}})
    ones = np.ones((1, 1), dtype=np.float32)
    names = [config.site()["boiler"]["id"], aermod.source_id(1, 75), aermod.source_id(1, 25)]
    hours = SimpleNamespace(window=lambda window: np.ones(1, dtype=bool))
    return {"dates": None, "flags": None, "chi": dict.fromkeys(names, ones)}, hours


def test_scenarios_follow_their_loads_and_rates(change, one_engine):
    def value(*scenario):
        return post.scenario_series(*scenario, *one_engine).item()

    assert list(post.rates()["gen"]) == [75, 25]
    assert (value("T-bound", "NOx"), value("E-bound", "NOx")) == (2.5, 7.5)
    change("aermod", "pollutants", "rate_from", value={"NOx": "CO", "PM2.5": "NOx"})
    assert (value("T-bound", "NOx"), value("E-bound", "PM2.5")) == (25.0, 7.5)


def test_notes_name_the_loads_of_the_settings(one_engine):
    scenarios = config.scenarios()
    schedule, bound = (post._note(scenarios[name], "pm25", "PM2.5") for name in ("T-sched", "E-bound"))
    assert schedule.startswith("monthly schedule at 75% load,")
    assert " in every hour at 75% or 25% load," in bound
    assert post._note(scenarios["T-bound"], "nox_1h").startswith("one engine at 25% load ")


def test_sensitivity_numbers_follow_the_loads_of_the_model(one_engine, monkeypatch):
    unit, hours = one_engine
    monkeypatch.setattr(aermod, "load_unit", lambda tag: unit)
    monkeypatch.setattr(post, "Clock", lambda dates, **given: hours)
    monkeypatch.setattr(post, "design_value_98", lambda series, clock: (series.max(axis=0), {}))
    assert sensitivity.base_load() == 25
    found = sensitivity.metrics("sens_base")
    assert (found["tbound_no2_tier1"], found["ebound_nox_highest_hour"]) == (2.5, 7.5)


def test_sensitivity_numbers_are_those_of_its_columns(change, one_engine, monkeypatch):
    """The changed load goes into the scenario at the governing load, and not into the one of an emergency."""
    unit, hours = one_engine
    monkeypatch.setattr(aermod, "load_unit", lambda tag: unit)
    monkeypatch.setattr(post, "Clock", lambda dates, **given: hours)
    given = [("E-bound", "nox_highest_hour"), ("T-bound", "nox_highest_hour")]
    change("sensitivity", "columns", value=[{"scenario": name, "statistic": statistic} for name, statistic in given])
    change("aermod", "loads", "emergency_percent", value={"NOx": [25], "PM2.5": [25]})
    names = ["ebound_nox_highest_hour", "tbound_nox_highest_hour"]
    assert list(sensitivity.metrics("sens_base").items()) == list(zip(names, [2.5, 2.5], strict=True))
    assert list(sensitivity.metrics("sens_base", load=75).values()) == [2.5, 7.5]


def test_change_from_a_base_value_of_zero_is_left_empty(change, results):
    assert [sensitivity._change(value, base) for value, base in ((3.0, 2.0), (1.0, 0.0), (0.0, 0.0))] == [50.0, "", ""]
    assert [sensitivity._signed(given) for given in (50.0, "")] == ["+50.0%", "no percentage, base value 0"]
    column = {"scenario": "Outage", "statistic": "no2_tier1", "name": "outage", "heading": "Outage"}
    change("sensitivity", "columns", value=[column])
    path = results / "sensitivity.csv"
    change("report", "sensitivity", "min_change_pct_shown", value=0)
    head = "case,what_changes,outage_no2_tier1_ug_m3,outage_no2_tier1_change_pct\n"
    path.write_text(head + "base,,0.0,\nurban,text,1.0,\nother,text,2.0,0.0\n")
    assert report.sensitivity().splitlines()[-2:] == ["| urban | text | 1.00 |", "| other | text | 2.00 (+0%) |"]
    path.write_text(head)
    with pytest.raises(config.DataError, match=r"does not start with the base case\. Run the sensitivity step again"):
        report.sensitivity_rows()
    path.write_text(head.replace("change_pct", "other") + "base,,0.0,\n")
    with pytest.raises(config.DataError, match="no columns for 'outage'"):
        report.sensitivity_rows()
    path.write_text(head + "base,,0.0,\n")
    change("sensitivity", "columns", value=[column | {"statistic": "nox_highest_hour"}])
    with pytest.raises(config.DataError, match=r"no columns for 'outage' .* Run the sensitivity step again"):
        report.sensitivity()


def test_generator_rates_follow_the_register_settings(change, monkeypatch):
    numbers = {"brake_power": ("1000", "bhp"), "fuel_rate": ("0", "gal/h"), "CO": ("3.6", "g/bhp-h")}
    numbers |= {"exhaust_flow": ("100", "acfm"), "exhaust_temperature": ("32", "degF")}
    rows = {("OTHER", name, "100"): {"value": value, "unit": unit} for name, (value, unit) in numbers.items()}
    monkeypatch.setattr(inventory, "register", lambda: rows)
    change("inventory", "register", "generator_source", value="OTHER")
    change("inventory", "register", "generator_pollutants", value=["CO"])
    assert inventory.generator_case(100)["rates_g_per_s"] == pytest.approx({"CO": 1.0, "SO2": 0.0})


def test_boiler_rates_follow_their_list_of_pollutants(change):
    change("inventory", "register", "boiler_pollutants", value=["VOC", "CO"])
    assert list(inventory.boiler_case()["rates_g_per_s"]) == ["VOC", "CO"]


def test_annual_totals_follow_their_load(change):
    change("inventory", "annual", "load_percent", value=50)
    engines, rate = len(config.site()["generator"]["unit"]), inventory.generator_case(50)["rates_g_per_s"]["CO"]
    rows = [row for row in inventory.annual_emissions() if row["pollutant"] == "CO" and row["source"] != "boiler"]
    assert len(rows) == 2
    for row in rows:
        assert "at 50% load" in row["activity"]
        tonnes = rate * row["hours_per_unit_per_year"] * 0.0036 * engines
        assert row["t_per_year"] == pytest.approx(tonnes, abs=5.1e-6)  # rounded to five decimals


def test_evidence_follows_its_settings(change):
    change("inventory", "comparison", value=[{"pollutant": "CO", "standard": "CO_tier2", "ap42": []}])
    change("inventory", "evidence", "standard_name", value="other standard")
    change("inventory", "d2_cycle", "weights", value={"50": 1.0})
    values = {row["quantity"]: row["g_per_bhp_h"] for row in inventory.evidence_comparison()}
    assert values["data sheet, D2 cycle-weighted CO"] == pytest.approx(values["data sheet, 50% load"])
    assert "other standard, CO" in values
    assert not [name for name in values if "HC" in name]

    change("inventory", "d2_cycle", "weights", value={"10": 1.0})
    change("inventory", "d2_cycle", "missing_mode_from", value="highest")
    with pytest.raises(ValueError, match="'highest'"):
        inventory.evidence_comparison()


def test_sensitivity_numbers_of_a_case_without_a_boiler(one_engine, monkeypatch, no_boiler):
    unit, hours = one_engine
    del unit["chi"]["BOIL"]
    monkeypatch.setattr(aermod, "load_unit", lambda tag: unit)
    monkeypatch.setattr(post, "Clock", lambda dates, **given: hours)
    monkeypatch.setattr(post, "design_value_98", lambda series, clock: (series.max(axis=0), {}))
    found = sensitivity.metrics("sens_base")
    assert list(found) == ["tbound_no2_tier1", "tbound_no2_tier2", "ebound_nox_highest_hour"]
    assert (found["tbound_no2_tier1"], found["ebound_nox_highest_hour"]) == (2.5, 7.5)


@pytest.fixture
def written(monkeypatch):
    """Builds the workbook and gives it back with its path and the values of its checked cells, in place of a file."""

    def build():
        saved = []
        monkeypatch.setattr(workbook.Workbook, "save", lambda book, path: saved.append((book, path)))
        expected = workbook.build_file()
        ((book, path),) = saved
        return book, path, expected

    return build


def test_workbook_takes_its_names_from_the_settings(change, written):
    change("site", "project", "name", value="other")
    change("site", "project", "author", value="A. Person")
    change("inventory", "workbook", "file", value="{name}_rates.xlsx")
    change("inventory", "workbook", "title", value="{name} rates")
    book, path, _ = written()
    assert path == config.INVENTORY / "other_rates.xlsx"
    assert book["Read me"]["A1"].value == "other rates"
    found = book.properties
    assert (found.creator, found.lastModifiedBy, found.title) == ("A. Person", "A. Person", "other rates")
    script = workbook._save_script()
    assert [text in script for text in ("other_rates.xlsx'", "'A. Person'", "'other rates'")] == [True] * 3


def test_workbook_rows_follow_the_inventory_settings(change, written):
    change("inventory", "register", "generator_pollutants", value=["CO"])
    change("inventory", "register", "boiler_pollutants", value=["CO"])
    change("inventory", "annual", "load_percent", value=50)
    change("checks", "hand_calculations", "bsfc_typical_g_per_kwh", value=[1, 2])
    book, _, expected = written()
    texts = {cell.value for row in book["Generator"] for cell in row}
    assert "cross-check: about 1 to 2 near full load" in texts
    assert {text for text in texts if str(text).endswith(" factor")} == {"CO factor"}
    column = "BCDEFGH"[config.site()["generator"]["loads_percent"].index(50)]
    assert book["Annual"]["D2"].value == f"=Generator!{column}14"
    assert {cell for sheet, cell in expected if sheet == "Boiler"} == {"B8", "B15", "B16"}


def test_workbook_check_follows_its_settings(change, monkeypatch):
    book = workbook.Workbook()
    book.active["A1"] = 2.0
    book.create_sheet("Annual")["A1"] = 2.0
    monkeypatch.setattr(workbook, "load_workbook", lambda path, data_only: book)
    expected = {("Sheet", "A1"): 2.1, ("Annual", "A1"): 2.1}
    assert len(workbook.verify(expected)[2]) == 2
    change("inventory", "workbook", "rel_tol", value=0.1)
    (problem,) = workbook.verify(expected)[2]
    assert "Annual" in problem
    change("inventory", "workbook", "annual_abs_tol", value=0.2)
    change("inventory", "workbook", "rel_tol", value=1e-9)
    (problem,) = workbook.verify(expected)[2]
    assert "Sheet!" in problem
    change("inventory", "workbook", "rel_tol", value=0.1)
    assert workbook.verify(expected)[2] == []
    change("site", "project", "author", value="A. Person")
    assert workbook.verify(expected)[2] == ["author or last author is not the owner"]


@pytest.fixture
def figures(monkeypatch):
    """The figures that a test draws, in place of files."""
    made = []
    monkeypatch.setattr(plots, "save", lambda fig, name: made.append(fig))
    yield made
    plt.close("all")


def hexes(colours):
    return [plt.matplotlib.colors.to_hex(colour) for colour in colours]


def test_figure_defaults_follow_the_settings(change):
    change("figures", "style", "fonts", value=["Other Sans"])
    change("figures", "style", "colours", "ink", value="#123456")
    change("figures", "style", "type_pt", "body", value=13)
    change("figures", "style", "lines_pt", "data", value=3.5)
    change("figures", "style", "saved_dpi", value=150)
    names = ["font.sans-serif", "text.color", "font.size", "lines.linewidth", "savefig.dpi"]
    with plt.rc_context():
        plots.style()
        assert [plt.rcParams[name] for name in names] == [["Other Sans"], "#123456", 13, 3.5, 150]


def test_figure_is_saved_with_the_margin_of_the_settings(change, tmp_path, monkeypatch):
    saved = {}
    monkeypatch.setattr(config, "FIGURES", tmp_path)
    fig = plt.figure()
    monkeypatch.setattr(fig, "savefig", lambda path, **options: saved.update(options))
    change("figures", "style", "margin_in", value=0.4)
    plots.save(fig, "one")
    assert saved["pad_inches"] == 0.4


def test_marks_of_the_site_follow_the_settings(change):
    change("figures", "style", "colours", "orange", value="#123456")
    change("figures", "style", "colours", "building", value="#abcdef")
    change("figures", "style", "site_marks", "marker_pt", value=9)
    change("figures", "style", "type_pt", "label", value=11)
    change("figures", "style", "dashes", "outline", value=[7, 3])
    fig, ax = plt.subplots()
    plots._site_outline(ax)
    plt.close(fig)
    assert set(hexes(mark.get_color() for mark in ax.lines[:-1])) == {"#123456"}  # the last one is the boiler
    assert {mark.get_markersize() for mark in ax.lines} == {9}
    assert hexes([ax.patches[1].get_facecolor()]) == ["#abcdef"]
    assert {text.get_fontsize() for text in ax.texts} == {11}
    assert plots._dashes("outline") == (0, (7, 3))


def test_scale_bar_follows_the_settings(change):
    change("figures", "style", "map_frame", "side_inset", value=0.1)
    change("figures", "style", "map_frame", "bar_inset", value=0.2)
    fig, ax = plt.subplots()
    ax.set(xlim=(0, 100), ylim=(0, 10))
    plots._north_and_scale(ax, 20, "20 m")
    plt.close(fig)
    assert ax.lines[0].get_xydata().tolist() == [[10, 2], [30, 2]]


def test_concentration_map_follows_the_shared_settings(change, results, figures):
    sequence = ["#110000", "#220000", "#330000"]
    change("figures", "style", "colours", "sequence", value=sequence)
    change("figures", "style", "maps", "highest_marker_pt", value=5)
    change("figures", "map_near", "levels_ug_m3", value=[0, 2, 4, 10])
    x0, y0 = config.site()["receptors"]["centre_m"]
    places = [(x, y) for x in (-100, 0, 100) for y in (-100, 0, 100)]
    rows = [{"x_m": x0 + x, "y_m": y0 + y, "field": 5 if (x, y) == (100, 0) else 1} for x, y in places]
    config.write_csv(results / "receptor_fields.csv", rows)
    plots._field_map("field", "title", config.load("figures")["map_near"], 200.0)
    ax = figures[0].axes[0]
    assert hexes(ax.collections[0].get_cmap().colors) == sequence
    assert [mark.get_markersize() for mark in ax.lines if mark.get_marker() == "x"] == [5]


def test_titles_of_the_maps_follow_the_disclaimer(change, results, monkeypatch):
    titles = []
    monkeypatch.setattr(plots, "_field_map", lambda column, title, *given: titles.append(title))
    row = {"objective": config.site()["objectives_used"]["no2_1h"], "baseline_ug_m3": "10"}
    config.write_csv(results / "results_summary.csv", [row])
    change("figures", "common", "disclaimer", value="other words")
    plots.concentration_maps()
    assert [title.endswith(". other words") for title in titles] == [True, True]


def test_each_map_shows_the_scenario_that_it_names(change, results, monkeypatch):
    drawn = []
    monkeypatch.setattr(plots, "_field_map", lambda column, title, *given: drawn.append((column, title.split(":")[0])))
    row = {"objective": config.site()["objectives_used"]["no2_1h"], "baseline_ug_m3": "10"}
    config.write_csv(results / "results_summary.csv", [row])
    change("figures", "map_near", "scenario", value="E-bound")
    change("figures", "map_domain", "scenario", value="T-sched")
    plots.concentration_maps()
    assert drawn == [
        ("ebound_no2_dv_total_conversion", "Four engines in every hour (bound)"),
        ("tsched_no2_dv_arm2", "Tests on the monthly schedule"),
    ]


def test_figures_that_no_scenario_gives_are_not_drawn(change, results, monkeypatch):
    drawn = []
    monkeypatch.setattr(plots, "_field_map", lambda column, title, *given: drawn.append(column))
    monkeypatch.setattr(plots, "save", lambda fig, name: drawn.append(name))
    monkeypatch.setattr(config, "FIGURES", results)
    maps = {name: dict(config.load("figures")[name]) for name in ("map_near", "map_domain")}
    names = [
        maps["map_near"]["file"],
        maps["map_domain"]["file"],
        config.load("figures")["no2_budget"]["file"],
        "wind_rose",
    ]
    for name in names:
        (results / f"{name}.png").write_text("an older figure")
    del maps["map_near"]["scenario"]
    change("figures", "map_near", value=maps["map_near"])
    row = {"objective": config.site()["objectives_used"]["no2_1h"], "baseline_ug_m3": "10"}
    config.write_csv(results / "results_summary.csv", [row])
    plots.concentration_maps()
    assert drawn == ["tbound_no2_dv_arm2"]
    assert {path.stem for path in results.glob("*.png")} == set(names[1:])
    del maps["map_domain"]["scenario"]
    change("figures", "map_domain", value=maps["map_domain"])
    change(
        "site",
        "scenarios",
        "run",
        value=[scenario | {"results": ["pm25"]} for scenario in config.site()["scenarios"]["run"]],
    )
    config.write_csv(results / "results_summary.csv", [{"objective": "", "baseline_ug_m3": ""}])
    plots.concentration_maps()
    plots.no2_budget()
    assert drawn == ["tbound_no2_dv_arm2"]
    assert [path.stem for path in results.glob("*.png")] == ["wind_rose"]


def test_bars_follow_the_settings(change, results, figures):
    names = ("nox_g_per_s", "per_unit_rate_ug_m3_per_g_s", "max_1h_nox_ug_m3")
    rows = [{"load_percent": load} | dict.fromkeys(names, load / 10) for load in (50, 100)]
    config.write_csv(results / "screening_by_load.csv", rows)
    change("figures", "style", "colours", "blue", value="#123456")
    change("figures", "style", "type_pt", "label", value=11)
    plots.screening_by_load()
    axes = figures[0].axes
    assert set(hexes(bar.get_facecolor() for ax in axes for bar in ax.patches)) == {"#123456"}
    assert {text.get_fontsize() for ax in axes for text in ax.texts} == {11}


def test_curve_of_the_us_default_follows_its_coefficients(change, figures):
    change("no2", "arm2", "coefficients", "us_epa", value=[0.6])
    plots.arm2_curves()
    assert set(figures[0].axes[0].lines[1].get_ydata()) == {0.6}


def test_location_map_keeps_its_colours_in_another_order_of_the_types(change, figures, monkeypatch):
    settings = config.load("landcover")
    codes = {land_use: int(code) for code, land_use in settings["class_to_type"].items()}
    first, second = list(codes)[:2]
    corner = landcover.to_grid(*config.load("figures")["location_map"]["centre_deg"])
    cells = np.array([[codes[first]] * 4, [codes[second]] * 4])
    monkeypatch.setattr(landcover, "fetch", lambda *window: (cells, *corner))
    change("landcover", "tables", "roughness", value=dict(reversed(settings["tables"]["roughness"].items())))
    plots.location_map()
    figures[0].canvas.draw()
    drawn = figures[0].axes[0].collections[0].get_facecolor().reshape(-1, 4)
    colours = settings["land_use"]["colours"]
    assert hexes(drawn) == hexes([colours[first]] * 4 + [colours[second]] * 4)


def test_calpuff_species_follows_its_setting(change, tmp_path):
    change("calpuff", "species", "name", value="CO")
    assert calpuff._one_species("! CSPEC = SO2 !") == "! CSPEC = CO !         !END!"
    line = "1 2 3 {} {} 1000 0 0 0 500 0 0\n"
    (tmp_path / "MASSBAL.DAT").write_text(line.format("CO", 9000) + line.format("NOX", 1))
    assert calpuff.mass_balance(tmp_path)["emitted_g"] == 9000

    def framed(body):
        return struct.pack("<i", len(body)) + body + struct.pack("<i", len(body))

    head = [b"title", struct.pack("<i", 0), *([b"header"] * calpuff.HEADER_AFTER_COMMENTS)]
    hour = [struct.pack("<8i", 2031, 1, 0, 0, 2031, 1, 1, 0), b" " * 32]
    path = tmp_path / "CPUF.CON"
    for name in ("CO", "NOX"):
        path.write_bytes(b"".join(map(framed, [*head, *hour, name.encode().ljust(15) + struct.pack("<f", 2e-6)])))
        if name == "CO":
            assert calpuff.read_con(path, 1)[1].tolist() == [[pytest.approx(2.0)]]
        else:
            with pytest.raises(ValueError, match="species 'NOX' where 'CO' was expected"):
                calpuff.read_con(path, 1)


def test_calpuff_grid_defaults_to_its_settings(change):
    change("site", "receptors", "centre_m", value=[1000.0, 2000.0])
    change("calpuff", "grid", value={"cells": 8, "cell_km": 1.5})
    options = {name: value for name, value, _ in calpuff._grid_settings(None, None)}
    assert (options["NX"], options["JECOMP"], options["DGRIDKM"]) == (8, 8, 1.5)
    assert (options["XORIGKM"], options["YORIGKM"]) == ("-5.000", "-4.000")
    finer = {name: value for name, value, _ in calpuff._grid_settings(16, 0.75)}
    assert (finer["NX"], finer["DGRIDKM"], finer["XORIGKM"]) == (16, 0.75, "-5.000")


def test_calpuff_options_follow_their_settings(change):
    change("calpuff", "control", "MSLUG", value=1)
    change("calpuff", "control", "MDISP", value=3)
    change("calpuff", "control", "METRUN", value=1)
    change("calpuff", "control", "ICON", value=0)
    options = {name: (value, note) for name, value, note in calpuff._technical_settings(1)}
    assert options["MSLUG"] == (1, "slugs in the near field")
    assert options["MCTURB"][1] == "not used with this choice of MDISP"
    assert calpuff._run_settings((2031, 1, 1), 24)[0][1] == 1
    assert calpuff._output_settings()[0][1] == 0

    change("landcover", "method", "airport_developed_z0_m", value=0.25)
    change("calpuff", "control", "XMINZI", value=20.0)
    station = {name: (value, note) for name, value, note in calpuff._station_settings()}
    assert station["Z0IN"][0] == "0.25"
    assert station["XMINZI"] == (20.0, "lowest mixing height")


def test_calpuff_elevations_follow_the_datum_of_aermod(change):
    change("aermod", "elevations", "datum_elevation_m", value=7.5)
    (receptor,) = calpuff._receptor_lines([{"x": "0", "y": "0"}])
    assert receptor.split(", ")[2] == "7.5"
    engine = {"id": "G1", "xy": (0.0, 0.0), "height": 6.5, "diameter": 0.4, "velocity": 30.0, "temperature": 700.0}
    assert calpuff._source_lines([engine], {"G1": 1.0})[1].split(", ")[3] == "7.5"


def test_calpuff_reads_the_meteorology_of_the_tag_in_the_settings(change, tmp_path, monkeypatch):
    change("meteorology", "run", "tag", value="other")
    asked = []
    monkeypatch.setattr(aermod, "met_used", lambda tag, met_tag: asked.append(met_tag) or tmp_path)
    monkeypatch.setattr(aermod, "load_unit", lambda tag: {"flags": np.zeros((2, 1), dtype=bool)})
    (tmp_path / "other.sfc").write_text("header\n31 1 1 1 1" + " 1.0" * 13 + " 280.0\n")
    (tmp_path / "other.pfl").write_text("31 1 1 1" + " 1.0" * 5 + "\n")
    work = tmp_path / "work"
    work.mkdir()
    calpuff.prepare_met(work, slice(0, 1))
    assert asked == ["other"]
    assert (work / "PROFILE.DAT").read_text().startswith("31 1 1 1 ")


def test_calpuff_comparison_follows_its_settings(change):
    reference = np.float32([[50.0, 20.0, 9.0]])
    use = np.array([True])
    change("calpuff", "comparison", "pair_factor", value=5)
    row = calpuff._carry_row("PRIME", "all hours", 4 * reference, reference, use)
    assert row["pairs_within_factor_5_pct"] == 100.0
    change("calpuff", "comparison", "pair_threshold_ug_m3", value=90.0)
    assert calpuff._pairs(reference, 4 * reference)[0].tolist() == [[True, False, False]]

    change("calpuff", "comparison", "carryover_hours", value=3)
    assert np.nonzero(calpuff._after_missing(np.arange(6) == 1))[0].tolist() == [2, 3, 4]
    job = calpuff.Job("a", "isc", slice(0, 6), (2031, 1, 1))
    assert calpuff._first_hours([job], "isc", 6).sum() == 3

    change("calpuff", "numerics", "ratio_band", value=[0.5, 1.5])
    rows = calpuff._numerics_rows(job, 100 * reference, 140 * reference)
    assert rows[-1]["quantity"].startswith("receptor-hours within 50% of each other, where either exceeds 90 ug/m3")
    assert rows[-1]["value"] == 100.0


def test_calpuff_runs_follow_the_months_of_the_settings(change):
    clock = SimpleNamespace(years=[2031, 2032], year=np.repeat([2031, 2032], 4), month=np.tile([1, 1, 2, 2], 2))
    change("calpuff", "runs", "prime_year_index", value=1)
    change("calpuff", "runs", "prime_months", value=[2])
    assert [job.tag for job in calpuff._jobs(clock)] == ["isc_2031", "isc_2032", "prime_2032_02"]
    assert calpuff.Compared(clock, None, None, None).prime_year == 2032
    change("calpuff", "numerics", "month", value=2)
    assert calpuff._fine_job(clock) == ("isc_fine_2031_02", "isc", slice(2, 4), (2031, 2, 1))


def test_calpuff_hours_are_named_after_the_years_of_the_case(change, results, monkeypatch):
    monkeypatch.setattr(checks, "REPORT", [])
    change("site", "meteorology", "years", value=[2031, 2032])
    counts = {"hours in the two years": 9, calpuff.HOURS_CALM: 1, calpuff.HOURS_COMPARED_ISC: 8}
    summary = {"rows_in_file": 9, "calm_hours": 1, "valid_model_hours": 8}
    for name, table in [("calpuff_hours", counts), ("met_summary", summary)]:
        config.write_csv(results / f"{name}.csv", [{"quantity": key, "value": value} for key, value in table.items()])
    config.write_csv(results / "calpuff_mass_balance.csv", [{"year": 2031, "emitted_t": 1.0, "expected_t": 1.1}])
    config.write_csv(
        results / "calpuff_alignment.csv",
        [{"calpuff_hour_minus_aermod_hour": lag, "correlation_of_fields": 1 - abs(lag) / 10} for lag in (-1, 0, 1)],
    )
    config.write_csv(results / "calpuff_prime_runs.csv", [{"run": "2031-01", "how_it_ended": "completed"}])
    checks.calpuff_tables()
    assert [row["result"] for row in checks.REPORT] == ["FAIL", "pass", "pass", "reported"]
    change("checks", "calpuff", "mass_balance_rel_tol", value=0.2)
    checks.calpuff_tables()
    assert checks.REPORT[4]["result"] == "pass"


def test_worked_cases_read_their_own_settings_only(change):
    change("checks", "worked_cases", "source_id_format", value="X{number}_{load}")
    change("checks", "worked_cases", "loads", "refined_percent", value=[80, 40])
    change("checks", "worked_cases", "statistics", "p98_rank_step_days", value=100)
    change("checks", "worked_cases", "rates_g_per_s", value={key: {"NOx": 3.0} for key in ["80", "40", "boiler"]})
    with checks._worked_plant():
        plant = checks._SyntheticPlant()
        assert (plant.engine(1), plant.half, plant.half_rates) == ("X1_80", 40, {"NOx": 3.0})
        assert checks.post.p98_rank(365) == checks.background.percentile_rank(365) == 4
        with pytest.raises(KeyError, match="report"):
            config.load("report")
    assert config.load("report")
    assert checks.post.p98_rank(365) == 8


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt])
def test_configuration_is_back_after_a_worked_case_that_stops(error):
    def in_use():
        return config.load, inventory.generator_case, inventory.boiler_case

    before = in_use()
    inside = []

    @checks._worked_plant()
    def stopped():
        inside.extend(in_use())
        raise error

    with pytest.raises(error):
        stopped()
    assert not any(now is then for now, then in zip(inside, before, strict=True))
    assert all(now is then for now, then in zip(in_use(), before, strict=True))


def test_checks_of_the_curves_follow_the_curves_in_use(change, monkeypatch):
    monkeypatch.setattr(checks, "REPORT", [])
    urban = config.load("no2")["arm2"]["coefficients"]["urban"]
    change("no2", "arm2", "coefficients", value={"urban": urban})
    change("no2", "arm2", "ratio_bounds", value=[0.3, 0.8])
    checks._curve_bounds()
    first, second = checks.REPORT
    assert (first["check"], first["detail"]) == ("ARM2 urban: ratio within 0.3 to 0.8", "0.300 to 0.800")
    assert second["result"] == "reported"


def test_limits_of_the_checks_follow_their_settings(change, monkeypatch):
    monkeypatch.setattr(checks, "REPORT", [])
    boiler = {"velocity_m_per_s": 10.0, "flow_m3_per_s": 1.0, "temperature_k": 400.0}
    native = np.array([100.0, 200.0])
    checks._boiler_velocity(boiler)
    checks._compare("a table", native, 1.01 * native)
    change("checks", "hand_calculations", "boiler_velocity_range_m_per_s", value=[1.0, 2.0])
    change("checks", "direct_runs", "rel_tol", value=0.02)
    checks._boiler_velocity(boiler)
    checks._compare("a table", native, 1.01 * native)
    assert [row["result"] for row in checks.REPORT] == ["pass", "FAIL", "FAIL", "pass"]


def test_engine_of_the_direct_runs_follows_its_setting(change):
    change("checks", "direct_runs", "unit", value="GEN2")
    change("aermod", "loads", "governing_percent", "NOx", value=50)
    change("aermod", "sources", "id_format", value="E{number}_{load}")
    assert checks._window_engine("T-bound") == (2, "E2_50")


def test_checks_read_the_meteorology_of_the_tag_in_the_settings(change, monkeypatch):
    class Reached(Exception):
        pass

    def stop(tag):
        raise Reached(tag)

    change("meteorology", "run", "tag", value="other")
    monkeypatch.setattr(met, "finished_dir", stop)
    with pytest.raises(Reached, match=r"^other$"):
        checks.meteorology()
