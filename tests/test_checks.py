"""The worked cases and the hand calculations: their rows, and the rows that a wrong function makes fail."""

from dataclasses import replace

import numpy as np
import pytest

from plumetrace import background, checks, config, inventory, post, schema, units

SAVED = config.ROOT / "results"


@pytest.fixture(autouse=True)
def rows(monkeypatch):
    """The rows recorded in one test."""
    monkeypatch.setattr(checks, "REPORT", [])
    return checks.REPORT


def failed(rows):
    return [row["check"] for row in rows if row["result"] == "FAIL"]


def saved_rows(group):
    return [row for row in config.read_csv(SAVED / "check_report.csv") if row["group"] == group]


def test_worked_cases_write_the_saved_rows_in_their_order(rows):
    checks.worked_cases()
    assert len(rows) == 18
    checks.production_cases()
    assert rows == saved_rows("worked cases")


def test_hand_calculations_write_and_return_the_saved_rows(rows):
    returned = checks.hand_calculations()
    assert rows == saved_rows("hand calculations")
    assert returned == config.read_csv(SAVED / "hand_checks.csv")


def test_printed_lines_are_the_recorded_rows(rows, capsys):
    checks.hand_calculations()
    printed = capsys.readouterr().out.splitlines()
    assert printed == [f"{row['result']}  [{row['group']}] {row['check']}: {row['detail']}" for row in rows]


# ------------------------------------------------- a wrong function fails its own rows

SCHEDULE = "scenario function, monthly schedule: the whole year equals the schedule written out by hand"
WINDOW = "scenario function, test bound: the highest engine in a window hour, nothing outside the window"
COMBINED = "scenario function, test bound: engines combined before the statistic"
CONVERTED = "scenario function, test bound with ARM2: each engine converted, the highest NO2 kept"
FLEET = "scenario function, emergency bound for PM: one load for the fleet, the one that gives more"
FLOOR = "ARM2 urban curve held at its floor past the fitted range"
RANKS = "98th percentile rank follows the count of valid days"

DAILY_MEANS, SERIES, DESIGN = post.daily_means, post.scenario_series, post.design_value_98
CONVERT = post.no2_arm2


def mean_over_24(series, clock):
    return series.reshape(-1, 24, series.shape[1]).mean(axis=1)


def highest_calendar_day(series, clock):
    return DAILY_MEANS(series, clock).max(axis=0)


def one_hour_late(name, *args, **options):
    return np.roll(SERIES(name, *args, **options), 1, axis=0)


def without_boiler(name, *args, **options):
    return SERIES(name, *args, **options, with_boiler=False)


def only(scenario, change):
    """The production function with one scenario of the worked cases changed."""
    return lambda name, *args, **options: (change if name == scenario else SERIES)(name, *args, **options)


def first_engine_by_default(name, pollutant, unit, clock, engine=1, **options):
    return SERIES(name, pollutant, unit, clock, engine=engine, **options)


def first_answer_of_a_clock(series, clock):
    """A design value that keeps its first answer for a clock."""
    if not hasattr(clock, "answer"):
        clock.answer = DESIGN(series, clock)
    return clock.answer


def scaled_conversion(nox, category):
    return 1.01 * CONVERT(nox, category)


def last_value_changed(want):
    """The series with another value in the last hour at the second receptor, and nowhere else."""
    changed = want.copy()
    changed[-1, -1] += 0.001
    return changed


def highest_nox_converted(name, unit, clock, category):
    return post.no2_arm2(SERIES(name, "NOx", unit, clock), category)


@pytest.mark.parametrize(
    ("module", "name", "wrong", "failing"),
    [
        (
            post,
            "no2_arm2",
            lambda nox, category: 0.5 * nox,
            ["ARM2 coastal curve at 100 and 200 ug/m3", "ARM2 applied to the summed NOx"],
        ),
        (post, "daily_means", mean_over_24, ["24-hour average with twelve calm hours"]),
        (post, "rolling_24h_max", highest_calendar_day, ["rolling 24 hours across midnight"]),
        (post, "p98_rank", lambda days: 7, [RANKS]),
        (post, "p98_rank", lambda days: 9, ["three-year statistic formed at each receptor", RANKS]),
        (
            post,
            "p98_rank",
            lambda days: 13,
            [
                "three-year statistic formed at each receptor",
                "engines combined hour by hour before the statistic",
                RANKS,
            ],
        ),
        (post, "design_value_98", first_answer_of_a_clock, ["engines combined hour by hour before the statistic"]),
        (background, "percentile_rank", lambda days: 8, [RANKS]),
        (
            post,
            "no2_olm",
            lambda nox, in_stack, ozone: 0.9 * nox,
            ["ozone-limiting method at high and low NOx"],
        ),
        (
            post,
            "nth_highest",
            lambda values, n: values.max(axis=0),
            ["engines combined hour by hour before the statistic", "annual 98th percentile is the eighth highest"],
        ),
        (units, "degf_to_k", lambda deg_f: deg_f / 1.8 + 273.15, ["unit conversions"]),
        (units, "CFM_TO_M3_PER_S", 0.000472, ["unit conversions"]),
        (units, "BHP_TO_KW", 0.7355, ["unit conversions"]),
        (units, "ppb_to_ug_m3", lambda ppb, mass: 2.0 * ppb, ["unit conversions"]),
    ],
)
def test_wrong_function_fails_its_statistic(rows, monkeypatch, module, name, wrong, failing):
    monkeypatch.setattr(module, name, wrong)
    checks.worked_cases()
    assert failed(rows) == failing


@pytest.mark.parametrize(
    ("module", "name", "wrong", "failing"),
    [
        (post, "scenario_series", only("schedule", one_hour_late), [SCHEDULE]),
        (post, "scenario_series", only("test bound", one_hour_late), [WINDOW, CONVERTED]),
        (post, "scenario_series", only("test bound", without_boiler), [WINDOW]),
        (post, "scenario_series", only("test bound", first_engine_by_default), [WINDOW, COMBINED]),
        (post, "scenario_series", only("emergency bound", one_hour_late), [FLEET]),
        (post, "p98_rank", lambda days: 13, [COMBINED]),
        (post, "nth_highest", lambda values, n: values.max(axis=0), [COMBINED]),
        (post, "arm2_series", highest_nox_converted, [CONVERTED]),
        (post, "no2_arm2", scaled_conversion, [CONVERTED]),
        (post, "arm2_floor_from", lambda category: 3000.0, [FLOOR]),
    ],
)
def test_wrong_function_fails_its_scenario(rows, monkeypatch, module, name, wrong, failing):
    monkeypatch.setattr(module, name, wrong)
    checks.production_cases()
    assert failed(rows) == failing


def with_values(function, **values):
    """An inventory function whose result has other values. ``rates`` are factors on the emission rates."""

    def changed(*args):
        case = function(*args)
        factors = values.get("rates", {})
        rates = {name: rate * factors.get(name, 1) for name, rate in case["rates_g_per_s"].items()}
        return case | {"rates_g_per_s": rates} | {name: v for name, v in values.items() if name != "rates"}

    return changed


def cycle_as_full_load():
    return [row | {"g_per_bhp_h": 6.1} if "cycle-weighted" in row["quantity"] else row for row in COMPARISON()]


COMPARISON = inventory.evidence_comparison


@pytest.mark.parametrize(
    ("module", "name", "wrong", "failing"),
    [
        (
            inventory,
            "generator_case",
            with_values(inventory.generator_case, rates={"NOx": 1.001}),
            ["generator NOx at full load"],
        ),
        (
            inventory,
            "generator_case",
            with_values(inventory.generator_case, rates={"SO2": 1.01}),
            ["SO2 by sulphur balance"],
        ),
        (units, "BHP_TO_KW", 0.9, ["specific fuel consumption at full load"]),
        (units, "CFM_TO_M3_PER_S", 0.001, ["exhaust flow implies a plausible air to fuel ratio"]),
        (units, "US_GAL_TO_L", 4.546, ["SO2 by sulphur balance"]),
        (
            inventory,
            "evidence_comparison",
            cycle_as_full_load,
            ["cycle-weighted NOx + total HC against the EPA Tier 2 engine standard for NMHC + NOx"],
        ),
        (inventory, "boiler_case", with_values(inventory.boiler_case, rates={"NOx": 1.001}), ["boiler NOx"]),
        (units, "LB_TO_G", 454.0, ["boiler NOx"]),
        (
            inventory,
            "boiler_case",
            with_values(inventory.boiler_case, velocity_m_per_s=80.0),
            ["boiler exit velocity is in a normal range"],
        ),
    ],
)
def test_wrong_inventory_fails_its_hand_calculation(rows, monkeypatch, module, name, wrong, failing):
    monkeypatch.setattr(module, name, wrong)
    returned = checks.hand_calculations()
    assert failed(rows) == failing
    assert len(rows) == 7
    assert len(returned) == 6


def test_fuel_without_sulphur_gives_no_so2(rows, monkeypatch):
    monkeypatch.setitem(config.site()["generator"], "fuel_sulphur_mg_per_kg", 0)
    assert schema.file_problems("site", config.site()) == []
    assert inventory.generator_case(100)["rates_g_per_s"]["SO2"] == 0
    returned = checks.hand_calculations()
    assert failed(rows) == []
    assert len(rows) == 7
    row = next(row for row in returned if row["check"] == "SO2 from fuel sulphur")
    assert (row["result"], row["expectation"]) == ("0.00000 g/s", "no SO2, since the fuel holds no sulphur")


def test_fuel_with_more_sulphur_than_the_data_sheet_assumes(rows, full):
    row = checks._sulphur_balance(replace(full, fuel_sulphur=5000.0, rates={"SO2": 1.050454}))
    assert row["expectation"] == "about 2 times above the data sheet's figure for older fuel"  # 1.05 against 0.5 g/s
    assert rows[0]["result"] == "pass"


def test_data_sheet_without_sulphur_gives_no_comparison(rows, full):
    row = checks._sulphur_balance(replace(full, so2=full.so2._replace(value=0.0)))
    assert row["expectation"] == "no comparison, since the data sheet's figure is zero"


# ------------------------------------------------- each function by itself


@pytest.mark.parametrize(
    ("function", "names"),
    [
        (checks._calm_hours, ["24-hour average with twelve calm hours"]),
        (checks._rolling_window, ["rolling 24 hours across midnight"]),
        (checks._three_year_statistic, ["three-year statistic formed at each receptor"]),
        (checks._engines_combined, ["engines combined hour by hour before the statistic"]),
        (checks._percentile_ranks, [RANKS]),
        (checks._ozone_limited, ["ozone-limiting method at high and low NOx"]),
        (checks._eighth_highest, ["annual 98th percentile is the eighth highest"]),
        (checks._unit_conversions, ["unit conversions"]),
        (checks._arm2_floor, [FLOOR]),
        (lambda: checks._monthly_schedule(checks._SyntheticPlant()), [SCHEDULE]),
        (lambda: checks._highest_engine(checks._SyntheticPlant()), [WINDOW]),
        (lambda: checks._bound_as_statistic(checks._SyntheticPlant()), [COMBINED]),
        (lambda: checks._bound_with_arm2(checks._SyntheticPlant()), [CONVERTED]),
        (lambda: checks._one_load_for_the_fleet(checks._SyntheticPlant()), [FLEET]),
    ],
)
def test_worked_case_alone_writes_its_saved_row(rows, function, names):
    with checks._worked_plant():
        function()
    assert rows == [row for row in saved_rows("worked cases") if row["check"] in names]
    assert len(rows) == len(names)


@pytest.mark.parametrize(("ok", "result"), [(True, "pass"), (False, "FAIL"), (None, "reported")])
def test_worked_row_is_recorded_in_its_group(rows, ok, result):
    checks._worked_row("a case", ok, "1 and 1")
    assert rows == [{"group": "worked cases", "check": "a case", "result": result, "detail": "1 and 1"}]


def test_hand_row_is_recorded_and_returns_the_saved_columns(rows):
    saved = checks._hand_row("a rate", False, "1 + 1 = 3", check="rate", steps="1 + 1", result="3", expectation="2")
    assert rows == [{"group": "hand calculations", "check": "a rate", "result": "FAIL", "detail": "1 + 1 = 3"}]
    assert list(saved.items()) == [("check", "rate"), ("steps", "1 + 1"), ("result", "3"), ("expectation", "2")]


def test_hours_are_whole_days_of_zeros():
    assert checks._hours(2).shape == (48, 1)
    assert checks._hours(2).dtype == np.float32  # as the production series
    assert checks._hours(3, receptors=2).shape == (72, 2)
    assert not checks._hours(3, receptors=2).any()


@pytest.fixture
def plant():
    with checks._worked_plant():
        yield checks._SyntheticPlant()


def test_synthetic_plant_answers_zero_and_counts_hours_from_the_new_year(plant):
    chi = plant.responses()["chi"]
    assert list(chi) == ["W1L100", "W1L50", "W2L100", "W2L50", "W3L100", "W3L50", "W4L100", "W4L50", "WB"]
    assert all(values.shape == (8760, 2) and not values.any() for values in chi.values())
    assert plant.engine(3) == "W3L100"
    assert plant.engine(3, 50) == "W3L50"
    assert [plant.hour(1, 1, 1), plant.hour(1, 2, 1), plant.hour(12, 31, 24)] == [0, 24, 8759]
    index = plant.hour(2, 10, 12)
    assert (plant.clock.month[index], plant.clock.day[index], plant.clock.hour[index]) == (2, 10, 12)


@pytest.mark.parametrize(
    ("change", "telling", "result"),
    [
        (lambda want: want, True, "pass"),
        (lambda want: want, False, "FAIL"),
        (lambda want: want + 0.001, True, "FAIL"),
        (last_value_changed, True, "FAIL"),
        (lambda want: want[:, :1], True, "FAIL"),
        (lambda want: want * 1.000001, True, "pass"),
    ],
)
def test_scenario_row_compares_every_hour(rows, plant, change, telling, result):
    unit = plant.responses()
    unit["chi"][plant.boiler][:] = 1.0
    want = plant.hours() + plant.boiler_rates["NOx"]
    detail = lambda got: f"{got.shape[0]} hours"  # noqa: E731
    checks._scenario_row(plant, "the boiler", ("schedule", "NOx"), unit, change(want), detail, telling=telling)
    assert rows == [{"group": "worked cases", "check": "the boiler", "result": result, "detail": "8760 hours"}]


@pytest.mark.parametrize(
    ("case", "rates", "pollutant"),
    [
        (checks._monthly_schedule, "full_rates", "NOx"),
        (checks._highest_engine, "full_rates", "NOx"),
        (checks._highest_engine, "boiler_rates", "NOx"),
        (checks._bound_as_statistic, "full_rates", "NOx"),
        (checks._bound_with_arm2, "full_rates", "NOx"),
        (checks._one_load_for_the_fleet, "full_rates", "PM"),
        (checks._one_load_for_the_fleet, "half_rates", "PM"),
    ],
)
def test_scenario_case_fails_with_another_rate(rows, plant, case, rates, pollutant):
    """The expected series follows the rate of the case, so a rate that the scenario does not use shows."""
    setattr(plant, rates, getattr(plant, rates) | {pollutant: 1.1 * getattr(plant, rates)[pollutant]})
    case(plant)
    assert [row["result"] for row in rows] == ["FAIL"]


@pytest.fixture
def full():
    """A generator with round numbers: 3600 bhp, 2 g/bhp-h of NOx and 100 gal/h of fuel at 1 kg/L."""
    reading = checks._Reading
    return checks._FullLoad(
        power=reading(3600.0, "3600"),
        nox=reading(2.0, "2.00"),
        fuel=reading(100.0, "100.0"),
        flow=reading(10000.0, "10000"),
        temperature=reading(32.0, "32"),
        so2=reading(0.5, "0.50"),
        fuel_density=1.0,
        fuel_sulphur=1000.0,
        rates={"NOx": 2.0, "SO2": 0.2100908},  # 378.5412 kg/h of fuel, 0.1% sulphur and 1.998004 kg of SO2 per kg
    )


def test_generator_nox_is_factor_times_power(rows, full):
    assert checks._generator_nox(full) == {
        "check": "NOx at full load",
        "steps": "2.00 g/bhp-h x 3600 bhp / 3600 s/h",
        "result": "2.0000 g/s",
        "expectation": "equals the inventory row",
    }
    assert rows[0]["result"] == "pass"
    assert rows[0]["detail"].endswith("= 2.0000 g/s = 7.20 kg/h")


def test_fuel_consumption_outside_the_range_fails(rows, full):
    row = checks._fuel_consumption(full)  # 378541 g/h over 2684.5 kW
    assert row["result"] == "141 g/kWh"
    assert rows[0]["result"] == "FAIL"


def test_exhaust_flow_gives_the_air_to_fuel_ratio(rows, full):
    row = checks._exhaust_flow(full)  # 4.7195 m3/s at 0 degC and 1.2894 kg/m3 are 21907 kg/h
    assert row["result"].startswith("air to fuel 56.9, ")
    assert row["steps"].startswith("10000 acfm at 32 F ")
    assert rows[0]["result"] == "FAIL"


def test_sulphur_balance_sends_all_sulphur_to_so2(rows, full):
    row = checks._sulphur_balance(full)
    assert row["result"] == "0.21009 g/s"
    assert row["expectation"].startswith("about 2 times below")  # 0.5 g/s on the data sheet
    assert rows[0]["result"] == "pass"


@pytest.mark.parametrize(("nox", "result"), [(4.76, "FAIL"), (4.78, "pass")])
def test_cycle_standard_needs_a_full_load_rate_above_the_limit(rows, full, nox, result):
    row = checks._cycle_standard(replace(full, nox=checks._Reading(nox, str(nox))))
    assert row["result"] == "4.47 g/bhp-h against a limit of 4.77"
    assert rows[0]["result"] == result


@pytest.mark.parametrize(("factor", "result"), [(1, "pass"), (1 + 1e-8, "FAIL")])
def test_boiler_nox_is_compared_with_the_inventory(rows, factor, result):
    """3 MW of gas at 1020 Btu/scf and 100 lb of NOx per million scf."""
    rate = factor * 3.0 * 3.412141633 / 1020 * 100 * 453.59237 / 3600
    row = checks._boiler_nox(inventory.register(), {"rates_g_per_s": {"NOx": rate}})
    assert row["result"] == "0.1264 g/s"
    assert rows[0]["result"] == result


def test_boiler_velocity_is_read_from_the_boiler(rows):
    checks._boiler_velocity({"velocity_m_per_s": 1000.0, "flow_m3_per_s": 2.0, "temperature_k": 400.0})
    assert rows[0]["detail"] == "1000.0 m/s from 2.000 m3/s wet at 400 K"
    assert rows[0]["result"] == "FAIL"


def test_case_without_a_boiler_has_the_hand_calculations_of_the_engine(rows, no_boiler):
    returned = checks.hand_calculations()
    assert rows == [row for row in saved_rows("hand calculations") if "boiler" not in row["check"].lower()]
    assert returned == [row for row in config.read_csv(SAVED / "hand_checks.csv") if "oiler" not in row["check"]]
    assert (len(rows), len(returned)) == (5, 5)
    assert checks._window_case(2) == "engine 2 in the test window"
    assert checks._in_stack_ratio() == 0.083


def test_register_value_keeps_the_text_of_the_register():
    reading = checks._register_value(inventory.register(), "GEN", "NOx", 100, "g/bhp-h")
    assert (reading.value, reading.text) == (6.2, "6.20")
    with pytest.raises(schema.ConfigError, match="converts it from 'g/kWh'"):
        checks._register_value(inventory.register(), "GEN", "NOx", 100, "g/kWh")


def test_full_load_reads_the_generator_of_the_case():
    full = checks._full_load(inventory.register())
    assert [full.power, full.nox, full.fuel] == [(3280.0, "3280"), (6.2, "6.20"), (157.9, "157.9")]
    assert [full.flow, full.temperature] == [(16700.0, "16700"), (885.0, "885")]
    assert [full.so2.text, full.fuel_density, full.fuel_sulphur] == [
        inventory.register()["GEN", "SO2_sheet", "100"]["value"],
        0.85,
        15.0,
    ]
    assert full.fuel_kg_per_h == pytest.approx(157.9 * 3.785411784 * 0.85)
    assert full.rates == inventory.generator_case(100)["rates_g_per_s"]
