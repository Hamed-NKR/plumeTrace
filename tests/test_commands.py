"""The check steps, with the model and most of the checks replaced by stand-ins."""

import ast
import copy
import json
import os
import re
import shutil
import subprocess
import sys
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from plumetrace import aermod, background, bpip, checks, config, inventory, met, post, report, schema

GROUPS = [
    "worked_cases",
    "production_cases",
    "hand_calculations",
    "meteorology",
    "fleet_run",
    "screened_engine",
    "engine_in_window",
    "ozone_limiting",
    "calpuff_reader",
    "calpuff_tables",
    "pages",
]


# Every direct run of the case, the one of the fleet first.
RUNS = [tag for tags in checks.DIRECT_RUNS.values() for tag in tags]


@pytest.fixture
def work(tmp_path, monkeypatch):
    """Result and model folders under a temporary folder."""
    monkeypatch.setattr(config, "WORK", tmp_path / "_work")
    monkeypatch.setattr(config, "MODELS", tmp_path / "models")
    monkeypatch.setattr(checks, "REPORT", [])
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    monkeypatch.setattr(aermod, "finished", has_output)
    monkeypatch.setattr(background, "hourly", ozone_hours)
    monkeypatch.setattr(aermod, "load_unit", lambda tag: {"dates": None, "flags": None})
    monkeypatch.setattr(post, "Clock", lambda dates, flags: "clock")
    return tmp_path


def ozone_hours(parameter, year):
    """Synthetic ozone that differs by month and hour: 100 times the month plus the hour, and a little by year."""
    hours = pd.date_range(f"{year}-01-01 00:00", f"{year}-12-31 23:00", freq="h")
    return pd.Series(100.0 * hours.month + hours.hour + (year % 10) / 100, index=hours)


def has_output(folder):
    """Stands in for the reader of a run, which would check the listing."""
    return (folder / "aermod.out").exists()


def finish_runs(tags=RUNS):
    """Leave the output of finished direct runs behind."""
    for tag in tags:
        folder = config.WORK / "aermod" / tag
        folder.mkdir(parents=True)
        for name in ("aermod.inp", "aermod.out"):
            (folder / name).write_text("earlier run")


def contents(folder):
    """Every file below a folder with its bytes."""
    return {path.relative_to(folder).as_posix(): path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@pytest.fixture
def groups(work, monkeypatch):
    """Each group of checks records one row, which passes unless ``results`` says otherwise."""
    finish_runs()
    background.ozone_by_month_and_hour()
    state = {"results": {}, "stale": [], "builds": 0}

    def stand_in(name):
        def group(*args):
            checks.record("group", name, state["results"].get(name, True), "a value, and a comma")
            return [{"check": name, "steps": "1 + 1", "result": "2", "expectation": "2"}]

        return group

    def build():
        state["builds"] += 1

    for name in GROUPS:
        monkeypatch.setattr(checks, name, stand_in(name))
    monkeypatch.setattr(report, "stale", lambda: state["stale"])
    monkeypatch.setattr(report, "build", build)
    return state


def test_check_report_saves_every_group_and_rebuilds_the_pages(groups):
    checks.build_report()
    saved = config.read_csv(config.RESULTS / checks.CHECK_REPORT)
    assert [row["check"] for row in saved] == [*GROUPS, checks.REBUILT["check"]]
    assert {row["result"] for row in saved} == {"pass"}
    assert [row["check"] for row in config.read_csv(config.RESULTS / checks.HAND_CHECKS)] == ["hand_calculations"]
    assert groups["builds"] == 1


def test_check_report_saves_a_failure_and_exits_with_1(groups, capsys):
    groups["results"] = {"meteorology": False, "pages": None}
    with pytest.raises(SystemExit) as stop:
        checks.build_report()
    assert stop.value.code == 1
    results = {row["check"]: row["result"] for row in config.read_csv(config.RESULTS / checks.CHECK_REPORT)}
    assert (results["meteorology"], results["pages"]) == ("FAIL", "reported")
    assert "11 of 12 checks pass, 1 reported only" in capsys.readouterr().out


def test_check_report_fails_when_the_pages_stay_stale(groups):
    groups["stale"] = ["README.md"]
    with pytest.raises(SystemExit) as stop:
        checks.build_report()
    assert stop.value.code == 1
    last = config.read_csv(config.RESULTS / checks.CHECK_REPORT)[-1]
    assert (last["result"], last["detail"]) == ("FAIL", "not current after a rebuild: README.md")
    assert groups["builds"] == 2  # built again so that the pages show the failure
    assert checks.REBUILT["result"] == "pass"  # the template row is not changed


def test_validate_runs_the_same_checks_and_writes_nothing(groups, work, capsys):
    checks.build_report()
    capsys.readouterr()
    before = contents(work)
    checks.validate()
    printed = capsys.readouterr().out
    assert [name for name in GROUPS if f"[group] {name}:" in printed] == GROUPS
    assert "13 of 13 checks pass, 0 reported only" in printed
    assert contents(work) == before
    assert groups["builds"] == 1  # from check-report alone


def test_validate_exits_with_1_when_a_check_fails(groups):
    groups["results"] = {"ozone_limiting": False}
    with pytest.raises(SystemExit):
        checks.build_report()  # the saved results hold the same failure
    with pytest.raises(SystemExit) as stop:
        checks.validate()
    assert stop.value.code == 1
    assert [row["check"] for row in checks.REPORT if row["result"] == "FAIL"] == ["ozone_limiting"]


@pytest.mark.parametrize("name", ["hand_checks.csv", "check_report.csv"])
@pytest.mark.parametrize("change", ["altered", "missing"])
def test_validate_finds_saved_results_that_differ(groups, work, capsys, name, change):
    checks.build_report()
    path = work / name
    if change == "altered":
        path.write_text(path.read_text().replace("hand_calculations", "another check"))
    else:
        path.unlink()
    with pytest.raises(SystemExit) as stop:
        checks.validate()
    assert stop.value.code == 1
    assert f"run the check-report step for: {name}\n" in capsys.readouterr().out


@pytest.mark.parametrize("change", ["altered", "missing"])
@pytest.mark.parametrize(("step", "total"), [(checks.validate, 13), (checks.build_report, 13)])
def test_stale_ozone_table_fails_both_steps(groups, work, capsys, step, total, change):
    checks.build_report()
    path = work / "ozone_month_hour_ppb.csv"
    if change == "altered":
        path.write_text(path.read_text().replace("1223.0", "1223.1"))
        stale = path.read_bytes()
    else:
        path.unlink()
    with pytest.raises(SystemExit) as stop:
        step()
    assert stop.value.code == 1
    printed = capsys.readouterr().out
    assert "equals the station data: run the results step for: ozone_month_hour_ppb.csv\n" in printed
    assert f"{total - 1} of {total} checks pass" in printed
    assert path.read_bytes() == stale if change == "altered" else not path.exists()


def test_both_ozone_functions_return_the_same_array(work):
    table = background.ozone_table()
    assert contents(work) == {}
    assert np.array_equal(background.ozone_by_month_and_hour(), table)
    assert table.shape == (12, 24)
    saved = config.read_csv(work / "ozone_month_hour_ppb.csv")
    assert [float(saved[11][f"h{hour:02d}"]) for hour in (0, 23)] == [1200.0, 1223.0]


def test_ozone_of_an_hour_is_that_of_the_hour_it_ends(work):
    # Model hours end at 1 to 24, and the table holds the hours by their start.
    clock = SimpleNamespace(month=np.array([1, 12]), hour=np.array([1, 24]))
    assert checks._hourly_ozone(clock).round(1).tolist() == [100.0, 1223.0]


def test_saved_results_need_the_same_heading(groups, work, capsys):
    checks.build_report()
    path = work / "check_report.csv"
    first, *rest = path.read_text().splitlines()
    path.write_text("\n".join([f"result,{first}", *(f"FAIL,{row}" for row in rest)]) + "\n")
    with pytest.raises(SystemExit):
        checks.validate()
    assert "run the check-report step for: check_report.csv\n" in capsys.readouterr().out


def test_check_report_names_the_saved_results_it_replaces(groups, work, capsys):
    checks.build_report()
    path = work / "check_report.csv"
    path.write_text(path.read_text().replace("a value, and a comma", "another value", 1))
    capsys.readouterr()
    checks.build_report()
    assert "check-report: replacing check_report.csv, not the same as this run\n" in capsys.readouterr().out
    checks.build_report()
    assert "check-report: saved check results current\n" in capsys.readouterr().out


def test_missing_page_is_stale(monkeypatch):
    monkeypatch.setitem(config.load("report"), "pages", {"docs/no_such_page.md": ["rates"]})
    assert report.stale() == ["docs/no_such_page.md"]


def test_other_missing_result_file_is_an_error(work, monkeypatch):
    # Both files are missing. The first would be written again by the checks and must not hide the second.
    page = work / "page.md"
    page.write_text("<!-- table:hand_checks -->\n<!-- /table -->\n\n<!-- table:annual -->\n<!-- /table -->\n")
    monkeypatch.setitem(config.load("report"), "pages", {str(page): ["hand_checks", "annual"]})
    with pytest.raises(FileNotFoundError):
        report.stale()


@pytest.mark.parametrize("table", ["hand_checks", "check_summary", "direct_checks"])
def test_table_of_the_checks_whose_file_is_missing(work, monkeypatch, capsys, table):
    # A traceback here would stop check-report, which writes the file, and the tables step of a new case.
    page = work / "page.md"
    monkeypatch.setitem(config.load("report"), "pages", {str(page): [table]})
    monkeypatch.setattr(config, "RESULTS", work / "results")
    for rows, stale in [("", []), ("old\n", [str(page)])]:  # an empty table waits for the file
        text = f"<!-- table:{table} -->\n{rows}<!-- /table -->\n"
        page.write_text(text)
        assert report.stale() == stale
        report.build()
        assert page.read_text() == text
        assert "1 table block(s) current, those of the checks wait for check-report\n" in capsys.readouterr().out


@pytest.mark.parametrize("step", [checks.validate, checks.build_report])
def test_missing_direct_run_stops_before_any_check(groups, work, step):
    (config.WORK / "aermod" / "check_olm" / "aermod.out").unlink()
    before = contents(work)
    with pytest.raises(SystemExit, match=r"check_olm\. Run the check-runs step first"):
        step()
    assert contents(work) == before
    assert checks.REPORT == []


@pytest.fixture
def model(work, monkeypatch):
    """A model that only leaves its files behind. Returns the names of the runs it made."""
    made = []

    def run(folder, prepare, repeat):
        if has_output(folder) and not repeat:
            return "finished run kept"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir(parents=True)
        prepare(folder)
        made.append(folder.name)
        (folder / "aermod.out").write_text("new run")
        return "finished"

    def write_input(path, title, sources, rates, *args, **options):
        kept = {name: options[name] for name in ["pollutant", "averaging", "tables", "hour_factors", "olm"]}
        path.write_text(repr({"rates": rates} | kept))

    monkeypatch.setattr(aermod, "prepared_run", run)
    monkeypatch.setattr(aermod, "write_input", write_input)
    monkeypatch.setattr(aermod, "stage_met", lambda folder: None)
    monkeypatch.setattr(bpip, "run", lambda tag: {})
    # Two hours, 1 January hour ending 1 and 31 December hour ending 24.
    fields = {"year": [2021, 2021], "month": [1, 12], "day": [1, 31], "hour": [1, 24]}
    clock = SimpleNamespace(**{name: np.array(values) for name, values in fields.items()})
    monkeypatch.setattr(post, "Clock", lambda dates, flags: clock)
    return made


def direct_inputs():
    """What each direct run was given."""
    return {tag: ast.literal_eval((checks._run_folder(tag) / "aermod.inp").read_text()) for tag in RUNS}


def test_check_runs_makes_the_missing_runs_and_keeps_the_others(model):
    finish_runs(["check_e_bound", "check_olm"])
    checks.build_runs()
    assert model == ["check_t_bound", "check_olm_floor"]
    assert (config.WORK / "aermod" / "check_olm" / "aermod.out").read_text() == "earlier run"
    assert (config.MODELS / "aermod" / "check_t_bound" / "aermod.inp").exists()


def test_check_runs_with_rerun_repeats_every_run(model):
    finish_runs()
    checks.build_runs(rerun=True)
    assert model == RUNS


def test_the_direct_runs_get_the_rates_and_hours_of_the_case(model):
    checks.build_runs()
    inputs = direct_inputs()
    site, rates = config.site(), post.rates()
    boiler = site["boiler"]["id"]
    engines = [aermod.source_id(n, 100) for n in range(1, len(site["generator"]["unit"]) + 1)]
    full, small = rates["gen"][100]["NOx"], rates["boiler"]["NOx"]
    assert inputs["check_e_bound"]["rates"] == dict.fromkeys(engines, full) | {boiler: small}
    assert inputs["check_e_bound"]["hour_factors"] is None
    # The test window of the case is hour ending 10 to 17, for the engine and not for the boiler.
    window = [0.0] * 9 + [1.0] * 8 + [0.0] * 7
    for tag in RUNS[1:]:
        assert inputs[tag]["rates"] == {engines[0]: full, boiler: small}
        assert inputs[tag]["hour_factors"] == {engines[0]: window}


def test_the_direct_runs_follow_the_hours_of_their_scenarios(model, monkeypatch):
    """The fleet in the test window has its factors on every engine, and one engine of it runs in the other three."""
    fleet = config.scenarios()["T-bound"] | {"engines": "all"}
    monkeypatch.setitem(config.site()["scenarios"], "run", [fleet])
    monkeypatch.setitem(config.load("checks")["direct_runs"], "fleet_scenario", "T-bound")
    checks.build_runs()
    inputs = direct_inputs()
    window = [0.0] * 9 + [1.0] * 8 + [0.0] * 7
    engines = ["G1L100", "G2L100", "G3L100", "G4L100"]
    assert inputs["check_e_bound"]["hour_factors"] == dict.fromkeys(engines, window)
    assert inputs["check_t_bound"]["hour_factors"] == {"G1L100": window}


def test_direct_runs_without_a_scenario_are_not_made(model, monkeypatch):
    for key in checks.DIRECT_RUNS:
        monkeypatch.delitem(config.load("checks")["direct_runs"], key)
    checks.build_runs()
    assert model == checks._direct_tags() == []
    checks.fleet_run({}, None)
    checks.engine_in_window({}, None)
    checks.ozone_limiting({}, None)
    assert [(row["check"], row["result"], row["detail"]) for row in checks.REPORT] == [
        (runs, "reported", f"not run: direct_runs.{key} in config/checks.toml names no scenario")
        for runs, key in (("every engine", "fleet_scenario"), ("one engine in the test window", "unit_scenario"))
    ]


def test_the_direct_runs_of_a_case_without_a_boiler_have_the_engines_alone(no_boiler, model):
    checks.build_runs()
    inputs, full = direct_inputs(), post.rates()["gen"][100]["NOx"]
    assert inputs["check_e_bound"]["rates"] == dict.fromkeys(["G1L100", "G2L100", "G3L100", "G4L100"], full)
    for tag in RUNS[1:]:
        assert inputs[tag]["rates"] == {"G1L100": full}
    assert inputs["check_olm"]["olm"]["ratios"] == {"G1L100": 0.083}  # the ratio of the engines, in place of 0.1


def test_the_direct_runs_ask_for_the_tables_that_are_compared(model):
    checks.build_runs()
    inputs = direct_inputs()
    asked = {tag: (given["pollutant"], given["averaging"]) for tag, given in inputs.items()}
    assert asked == {"check_e_bound": ("OTHER", "1 24 PERIOD")} | dict.fromkeys(RUNS[1:], ("NO2", "1"))
    tables = {tag: [" ".join(line.split()) for line in given["tables"]] for tag, given in inputs.items()}
    assert tables["check_e_bound"] == [
        "RECTABLE 1 FIRST",
        "RECTABLE 24 FIRST",
        "PLOTFILE 1 ALL FIRST plot_1h.plt",
        "PLOTFILE 24 ALL FIRST plot_24h.plt",
        "PLOTFILE PERIOD ALL plot_period.plt",
    ]
    for tag in RUNS[1:]:
        assert tables[tag] == [
            "RECTABLE 1 FIRST",
            "RECTABLE 1 8TH",
            "PLOTFILE 1 ALL 8TH plot_8th.plt",
            "PLOTFILE 1 ALL FIRST plot_1st.plt",
        ]


def test_the_ozone_runs_get_the_ozone_of_each_hour_and_the_highest_ratio(model):
    checks.build_runs()
    inputs = direct_inputs()
    assert [tag for tag in RUNS if inputs[tag]["olm"]] == ["check_olm", "check_olm_floor"]
    given = inputs["check_olm_floor"]["olm"]
    assert "no_ozone_floor" not in given
    assert inputs["check_olm"]["olm"] == given | {"no_ozone_floor": True}
    # 100.03 and 1223.03 ppb, at 1.880 ug/m3 of NO2 per ppb and 48/46 for the molar masses AERMOD uses.
    assert given["rows"] == ["2021 1 1 1 196.2328\n", "2021 12 31 24 2399.2658\n"]
    assert list(given["ratios"].values()) == [0.1, 0.1]
    assert (checks._run_folder("check_olm") / "ozone.dat").read_text() == "".join(given["rows"])


@pytest.mark.parametrize(("offset", "result"), [(0.5, "pass"), (2.0, "FAIL")])
def test_direct_comparison_uses_the_tolerance(monkeypatch, offset, result):
    monkeypatch.setattr(checks, "REPORT", [])
    native = np.array([100.0, 200.0])
    checks._compare("a table", native, native * (1 + offset * config.load("checks")["direct_runs"]["rel_tol"]))
    assert [row["result"] for row in checks.REPORT] == [result]


def write_plot(tag, name, values):
    """An AERMOD plot file with one value per receptor."""
    rows = [f" {k}.0 0.0 {value:.6f}" for k, value in enumerate(values)]
    (config.WORK / "aermod" / tag / name).write_text("\n".join(["* heading", *rows]) + "\n")


def yearly_mean_of_rank(series, rank):
    """The mean over three years of 365 days of the ranked daily maximum of each year, worked out per receptor."""
    daily = series.reshape(-1, 24, series.shape[1]).max(axis=1)
    return np.mean([np.sort(year, axis=0)[-rank] for year in np.split(daily, 3)], axis=0)


def write_direct_output(hours, chi, valid):
    """Plot files of the four direct runs, from the unit responses by plain arithmetic."""
    q = post.rates()
    engines = [q["gen"][100]["NOx"] * chi[aermod.source_id(n, 100)] for n in range(1, 5)]
    boiler = q["boiler"]["NOx"] * chi[config.site()["boiler"]["id"]]
    fleet = boiler + sum(engines)
    write_plot("check_e_bound", "plot_1h.plt", fleet.max(axis=0))
    write_plot(
        "check_e_bound",
        "plot_24h.plt",
        (fleet.reshape(-1, 24, 2).sum(axis=1) / np.maximum(valid.reshape(-1, 24).sum(axis=1), 18)[:, None]).max(axis=0),
    )
    write_plot("check_e_bound", "plot_period.plt", fleet[valid].mean(axis=0))
    window = (hours.hour + 1 >= 10) & (hours.hour + 1 <= 17)
    nox = boiler + engines[0] * np.asarray(window)[:, None]
    write_plot("check_t_bound", "plot_8th.plt", yearly_mean_of_rank(nox, 8))
    # Ozone in ppb by month and hour, the second highest of the three years, at 1.880 ug/m3 of NO2 per ppb.
    ozone = 1.880 * (100.0 * hours.month + hours.hour + 0.03).to_numpy()[:, None]
    no2 = 0.1 * nox + np.minimum(ozone, 0.8 * nox)
    write_plot("check_olm", "plot_8th.plt", yearly_mean_of_rank(no2, 8))
    write_plot("check_olm", "plot_1st.plt", yearly_mean_of_rank(no2, 1))
    write_plot("check_olm_floor", "plot_8th.plt", 1.25 * yearly_mean_of_rank(no2, 8))


@pytest.fixture
def case(tmp_path, monkeypatch):
    """The tracked output in a temporary repository, with a synthetic unit run and direct runs at two receptors."""
    for name in ["results", "models", "met", "docs", "figures", "inventory"]:
        shutil.copytree(config.ROOT / name, tmp_path / name)
    shutil.copyfile(config.ROOT / "README.md", tmp_path / "README.md")
    for name in ["RESULTS", "MODELS", "MET", "FIGURES", "INVENTORY"]:
        monkeypatch.setattr(config, name, tmp_path / name.lower())
    for name in ["WORK", "RAW", "TOOLS"]:
        monkeypatch.setattr(config, name, tmp_path / f"_{name.lower()}")
    monkeypatch.setattr(config, "CASE", tmp_path)
    monkeypatch.setattr(checks, "REPORT", [])
    monkeypatch.setattr(background, "hourly", ozone_hours)

    years = config.site()["meteorology"]["years"]
    hours = pd.date_range(f"{min(years)}-01-01 00:00", f"{max(years)}-12-31 23:00", freq="h")
    fields = {"year": hours.year, "month": hours.month, "day": hours.day, "hour": hours.hour + 1}
    surface = pd.DataFrame(fields | {"temperature": 280.0})
    # AERMOD gives zero in calm and missing hours. The second day has 7 of them, so its average is a sum over 18 hours.
    number = np.arange(len(hours))
    surface["calm"] = (number % 13 == 5) | ((number >= 24) & (number < 29))
    surface["missing"] = (number % 101 == 7) & ~surface["calm"]
    valid = ~(surface["calm"] | surface["missing"]).to_numpy()
    monkeypatch.setattr(met, "read_sfc", lambda path: surface)
    monkeypatch.setattr(met, "finished_dir", met.work_dir)
    met.work_dir(met.base_tag()).mkdir(parents=True)

    # The synthetic folders hold arrays and plot files, and no listing of AERMOD.
    monkeypatch.setattr(aermod, "_check_unit", aermod._check_arrays)
    monkeypatch.setattr(aermod, "finished", has_output)
    unit = config.WORK / "aermod" / "unit"
    unit.mkdir(parents=True)
    dates = (hours.year % 100) * 1000000 + hours.month * 10000 + hours.day * 100 + hours.hour + 1
    (unit / "aermod.inp").write_text(f"   SURFFILE  {met.base_tag()}.sfc\n   PROFFILE  {met.base_tag()}.pfl\n")
    np.save(unit / "dates.npy", dates.to_numpy())
    np.save(unit / "hour_flags.npy", surface[["calm", "missing"]].to_numpy().T)
    config.write_csv(unit / "receptors.csv", [{"index": k, "kind": "grid", "x_m": k, "y_m": 0} for k in range(2)])
    draw = np.random.default_rng(1)
    chi = {source["id"]: 10.0 * draw.random((len(hours), 2)) * valid[:, None] for source in aermod.unit_sources()}
    assert valid[24:48].sum() == 17
    for values in chi.values():
        values[24:48] *= 10.0  # the highest day
    for source, values in chi.items():
        np.save(unit / f"chi_{source}.npy", values.astype(np.float32))
    finish_runs()
    write_direct_output(hours, chi, valid)
    return tmp_path


def direct_results():
    """Results of the direct comparisons by check, in the order they are made."""
    checks.REPORT.clear()
    unit = aermod.load_unit("unit")
    clock = post.Clock(unit["dates"], flags=unit["flags"])
    checks.fleet_run(unit, clock)
    checks.engine_in_window(unit, clock)
    checks.ozone_limiting(unit, clock)
    return [row["result"] for row in checks.REPORT]


def test_each_direct_comparison_reads_its_own_table(case):
    assert direct_results() == ["pass"] * 6 + ["reported"]
    assert "AERMOD higher by up to 20.0% at a single receptor" in checks.REPORT[-1]["detail"]
    plots = [
        ("check_e_bound", "plot_1h.plt"),
        ("check_e_bound", "plot_24h.plt"),
        ("check_e_bound", "plot_period.plt"),
        ("check_t_bound", "plot_8th.plt"),
        ("check_olm", "plot_8th.plt"),
        ("check_olm", "plot_1st.plt"),
    ]
    for position, (tag, name) in enumerate(plots):
        path = config.WORK / "aermod" / tag / name
        right = path.read_text()
        first, second = checks._plot_values(path)
        write_plot(tag, name, [first, 1.001 * second])  # one receptor off by 0.1%
        assert [k for k, result in enumerate(direct_results()) if result == "FAIL"] == [position]
        path.write_text(right)


def test_validate_with_the_real_checks_touches_no_file(case, monkeypatch):
    """Every group runs. A file written again with the same content shows by its time, and a new folder by its name."""

    def state():
        return {path: (path.stat().st_mtime_ns, path.is_file() and path.read_bytes()) for path in case.rglob("*")}

    def refuse(*args, **options):
        raise AssertionError("a program was started")

    monkeypatch.setattr(subprocess, "run", refuse)
    monkeypatch.setattr(subprocess, "Popen", refuse)
    for path in case.rglob("*"):
        os.utime(path, (1_000_000_000, 1_000_000_000))
    before = state()
    with pytest.raises(SystemExit) as stop:  # the synthetic model output does not agree with the saved results
        checks.validate()
    assert stop.value.code == 1
    saved = config.read_csv(config.RESULTS / checks.CHECK_REPORT)
    assert [row["check"] for row in checks.REPORT[:-2]] == [row["check"] for row in saved[:-1]]
    failed = [row["check"] for row in checks.REPORT if row["result"] == "FAIL"]
    assert failed == [
        "screening temperature range equals the record",
        "the saved check results equal this run",
        "the saved ozone table equals the station data",
    ]
    assert state() == before


# A plant with other engines, loads, schedule and curves than the configured one.
OTHER_PLANT = {
    "site": [
        (r'(?s)\n\[\[generator\.unit\]\]\nid = "GEN3".*?(?=\n\[boiler\])', ""),
        (r"test_window_hours = .*", "test_window_hours = [2, 3, 4]"),
        (r"scheduled_weekday = 2", "scheduled_weekday = 4"),
        (r"scheduled_hours = .*", "scheduled_hours = { GEN1 = 2, GEN2 = 3 }"),
        (r"scheduled_months = .*", "scheduled_months = [1, 7]"),
        (r'station_category_for_arm2 = "urban"', 'station_category_for_arm2 = "rural"'),
        (r"fuel_sulphur_mg_per_kg = 15\.0", "fuel_sulphur_mg_per_kg = 500.0"),
    ],
    "aermod": [
        (r"refined_percent = \[100, 50\]", "refined_percent = [75, 25]"),
        (r"governing_percent = \{.*\}", 'governing_percent = { NOx = 75, "PM2.5" = 75 }'),
        (r"emergency_percent = \{.*\}", 'emergency_percent = { NOx = [75], "PM2.5" = [75] }'),
        (r"G\{number\}L\{load:03d\}", "E{load}_{number}"),
    ],
    "sensitivity": [(r"load_percent = 75", "load_percent = 25")],
    "no2": [
        (r"(?m)^ratio_bounds = \[0\.2, 0\.9\]", "ratio_bounds = [0.2, 0.75]"),
        (r"floor_search_ug_m3 = \[0\.0, 3000\.0, 1\.0\]", "floor_search_ug_m3 = [0.0, 3000.0, 5.0]"),
    ],
}


@pytest.fixture
def other_plant(tmp_path):
    folder = tmp_path / "config"
    shutil.copytree(config.CONFIG_DIR, folder)
    for name, changes in OTHER_PLANT.items():
        path = folder / f"{name}.toml"
        text = path.read_text(encoding="utf-8")
        for old, new in changes:
            text, count = re.subn(old, new, text)
            assert count == 1, old
        path.write_text(text, encoding="utf-8")
    return folder


def worked_rows():
    """The rows of the worked cases without those on the curves in use, which name the configured bounds."""
    checks.worked_cases()
    checks.production_cases()
    return [row for row in checks.REPORT if "ratio within" not in row["check"] and "as NOx rises" not in row["check"]]


def test_worked_cases_give_the_same_answers_for_another_plant(work, other_plant):
    assert schema.folder_problems(other_plant) == []
    code = f"""
import json, sys
from pathlib import Path
from plumetrace import config
config.CONFIG_DIR = Path({str(other_plant)!r})
from plumetrace import checks, post
checks.worked_cases()
checks.production_cases()
print(json.dumps([checks.REPORT, post.arm2_category(), len(config.site()["generator"]["unit"])]))
"""
    done = subprocess.run([sys.executable, "-c", code], cwd=config.ROOT, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    rows, category, engines = json.loads(done.stdout.splitlines()[-1])
    assert (category, engines) == ("rural", 2)  # the other plant was read, and is back after the worked cases
    here = worked_rows()
    assert [row for row in rows if row in here] == here
    assert {row["result"] for row in rows} == {"pass", "reported"}


def test_worked_cases_read_no_setting_of_the_case(work, monkeypatch):
    """Every file but the one of the checks is taken away. What the worked cases need, they bring themselves."""
    here = worked_rows()
    checks.REPORT.clear()
    monkeypatch.setattr(checks, "_curve_bounds", lambda: None)  # this one is meant to read the curves in use
    monkeypatch.setattr(config, "load", {"checks": config.load("checks")}.__getitem__)
    assert worked_rows() == here


@pytest.mark.parametrize("engines", [1, 2, 3])
def test_screening_row_names_the_other_engines(work, monkeypatch, engines):
    shutil.copy(config.ROOT / "results" / "screening_by_load.csv", config.RESULTS)
    site = copy.deepcopy(config.site())
    site["generator"]["unit"] = site["generator"]["unit"][:engines]
    site["screening"]["unit"] = "GEN1"
    monkeypatch.setattr(config, "site", lambda: site)
    aermod_file = copy.deepcopy(config.load("aermod"))
    aermod_file["loads"]["governing_percent"]["NOx"] = 50
    files = {"aermod": aermod_file}
    load = config.load
    monkeypatch.setattr(config, "load", lambda name: files.get(name) or load(name))
    chi = {aermod.source_id(n, 50): np.full((2, 2), 0.1) for n in range(1, engines + 1)}
    checks.screened_engine({"chi": chi})
    assert checks.REPORT[0]["check"] == "the screened engine (GEN1) at half load, highest 1-hour NOx"
    assert ", screening 463 ug/m3" in checks.REPORT[0]["detail"]  # the screening at half load, not the highest one
    named = [row["detail"].split(" ug/m3 for ")[1].split(", screening")[0] for row in checks.REPORT[1:]]
    assert named == {1: [], 2: ["GEN2"], 3: ["GEN2 and GEN3"]}[engines]


CONVERT = post.no2_arm2


def scaled_conversion(nox, category):
    return 1.01 * CONVERT(nox, category)


def test_worked_cases_match_the_saved_report(work):
    saved = [
        row for row in config.read_csv(config.ROOT / "results" / "check_report.csv") if row["group"] == "worked cases"
    ]
    checks.worked_cases()
    checks.production_cases()
    assert saved == checks.REPORT


@pytest.mark.parametrize("fails", [False, True])
def test_the_case_is_back_after_the_worked_cases(work, monkeypatch, fails):
    def settings():
        return [
            (module.__name__, name, value)
            for module in (aermod, background, config, inventory, post)
            for name, value in vars(module).items()
            if not name.startswith("__")
        ]

    before = settings()
    if fails:
        monkeypatch.setattr(checks, "_SyntheticClock", lambda: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            checks.production_cases()
    else:
        checks.production_cases()
    after = settings()
    assert [entry[:2] for entry in after] == [entry[:2] for entry in before]
    assert all(new[2] is old[2] for new, old in zip(after, before))


@pytest.mark.parametrize(
    ("module", "name", "value", "failing"),
    [
        (post, "p98_rank", lambda days: 7, "98th percentile rank"),
        (post, "p98_rank", lambda days: 9, "three-year statistic"),
        (post, "no2_arm2", scaled_conversion, "each engine converted"),
        (post, "scheduled_test_hours", lambda clock, unit: clock.hour == 10, "monthly schedule"),
        (post, "arm2_floor_from", lambda category: 3000.0, "held at its floor"),
        (background, "percentile_rank", lambda days: 8, "98th percentile rank"),
    ],
)
def test_worked_case_fails_when_a_function_of_the_package_is_wrong(work, monkeypatch, module, name, value, failing):
    """The worked cases call the functions that the results use."""
    monkeypatch.setattr(module, name, value)
    checks.worked_cases()
    checks.production_cases()
    assert any(failing in row["check"] and row["result"] == "FAIL" for row in checks.REPORT)


@pytest.mark.parametrize("load", [100, 50])
def test_generator_rates_are_factor_times_power(load):
    """The worked cases bring rates of their own, so the function that makes the rates of the case is tested here."""
    rows = inventory.register()
    power = float(rows["GEN", "brake_power", str(load)]["value"])
    rates = inventory.generator_case(load)["rates_g_per_s"]
    for pollutant in ("NOx", "PM"):
        factor = float(rows["GEN", pollutant, str(load)]["value"])
        assert rates[pollutant] == pytest.approx(factor * power / 3600)
    fixed = config.load("checks")["worked_cases"]["rates_g_per_s"][str(load)]
    assert {name: rates[name] for name in fixed} == pytest.approx(fixed, rel=1e-4)


def test_curves_of_the_worked_cases_are_those_of_no2_toml():
    fixed = config.load("checks")["worked_cases"]["arm2"]["coefficients"]
    in_use = config.load("no2")["arm2"]["coefficients"]
    assert fixed == {category: in_use[category] for category in fixed}


@pytest.mark.parametrize("count", [0, 2])
def test_screening_table_without_one_row_for_the_load(work, count):
    rows = config.read_csv(config.ROOT / "results" / "screening_by_load.csv")
    load = config.load("aermod")["loads"]["governing_percent"]["NOx"]
    others = [row for row in rows if int(row["load_percent"]) != load]
    wanted = [row for row in rows if int(row["load_percent"]) == load]
    config.write_csv(config.RESULTS / "screening_by_load.csv", others + wanted * count)
    engines = len(config.site()["generator"]["unit"])
    unit = {"chi": {aermod.source_id(n, load): np.ones((1, 1)) for n in range(1, engines + 1)}}
    with pytest.raises(config.DataError, match=rf"^screening_by_load\.csv: rows for {load}% load: {count}, and"):
        checks.screened_engine(unit)
    assert checks.REPORT == []


@pytest.mark.parametrize("column", ["load_percent", "max_1h_nox_ug_m3"])
def test_screening_table_with_a_value_that_is_no_number(work, column):
    rows = config.read_csv(config.ROOT / "results" / "screening_by_load.csv")
    config.write_csv(config.RESULTS / "screening_by_load.csv", [row | {column: ""} for row in rows])
    load = config.load("aermod")["loads"]["governing_percent"]["NOx"]
    engines = len(config.site()["generator"]["unit"])
    unit = {"chi": {aermod.source_id(n, load): np.ones((1, 1)) for n in range(1, engines + 1)}}
    with pytest.raises(
        config.DataError, match=r"^screening_by_load\.csv: load_percent and max_1h_nox_ug_m3 have to be numbers"
    ):
        checks.screened_engine(unit)


@pytest.mark.parametrize("value", ["nan", "inf"])
def test_screening_value_that_is_not_finite(work, value):
    rows = config.read_csv(config.ROOT / "results" / "screening_by_load.csv")
    config.write_csv(config.RESULTS / "screening_by_load.csv", [row | {"max_1h_nox_ug_m3": value} for row in rows])
    load = config.load("aermod")["loads"]["governing_percent"]["NOx"]
    engines = len(config.site()["generator"]["unit"])
    unit = {"chi": {aermod.source_id(n, load): np.ones((1, 1)) for n in range(1, engines + 1)}}
    with pytest.raises(
        config.DataError, match=rf"^screening_by_load\.csv: max_1h_nox_ug_m3 for {load}% load is {value}"
    ):
        checks.screened_engine(unit)
    assert checks.REPORT == []
