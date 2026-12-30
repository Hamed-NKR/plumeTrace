"""The results step on a small synthetic plant: two years of 59 days, three receptors and the sources of the case."""

from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from plumetrace import aermod, background, config, met, post

HOURS = pd.DatetimeIndex(
    [hour for year in (2021, 2022) for hour in pd.date_range(f"{year}-01-01 00:00", f"{year}-02-28 23:00", freq="h")]
)
# With 59 days in a year the annual 98th percentile is the second-highest daily maximum.
RANK = 2
RECEPTORS = [
    {"x_m": "30.0", "y_m": "-40.0", "kind": "boundary"},
    {"x_m": "105.0", "y_m": "28.0", "kind": "boundary"},
    {"x_m": "207.0", "y_m": "205.0", "kind": "discrete"},
]
NO2_BASELINE = {
    "three_year_p98_daily_max_1h": 60.0,
    "annual_mean": 18.0,
    "hour_of_day_p98": [40.0 + hour for hour in range(24)],
}
PM_BASELINE = {"p98_daily_mean": 11.0, "annual_mean": 4.0}
OZONE = 10.0 + np.arange(12 * 24, dtype=float).reshape(12, 24) / 12.0  # ppb, by month and hour of the day
SUMMARY_COLUMNS = [
    "scenario",
    "pollutant",
    "statistic",
    "method",
    "increment_ug_m3",
    "receptor",
    "x_m",
    "y_m",
    "kind",
    "distance_from_centre_m",
    "baseline_ug_m3",
    "total_ug_m3",
    "objective_ug_m3",
    "objective",
    "increment_pct_of_objective",
    "total_pct_of_objective",
    "note",
]
EVENT_COLUMNS = [
    "scenario",
    "quantity",
    "receptor",
    "x_m",
    "y_m",
    "kind",
    "distance_from_centre_m",
    "year",
    "value_ug_m3",
    "date",
    "hour_ending",
    "wind_speed_m_s",
    "wind_direction_deg",
    "monin_obukhov_m",
    "mixing_height_m",
    "temperature_k",
]
FIELD_COLUMNS = [
    "x_m",
    "y_m",
    "kind",
    "tbound_nox_max_1h",
    "tbound_no2_dv_total_conversion",
    "tbound_no2_dv_arm2",
    "tbound_no2_dv_olm",
    "tsched_no2_dv_total_conversion",
    "tsched_no2_dv_arm2",
    "annual_no2_total_conversion",
    "ebound_nox_max_1h",
    "ebound_no2_dv_total_conversion",
    "tsched_pm25_rolling_24h",
    "ebound_pm25_rolling_24h",
]


def surface_file():
    """The meteorology of the synthetic hours, with calm hours and a missing one, one of them a scheduled test hour."""
    number = np.arange(len(HOURS))
    calm = number % 13 == 5
    calm[(HOURS.year == 2021) & (HOURS.month == 1) & (HOURS.day == 6) & (HOURS.hour == 9)] = True
    fields = {"year": HOURS.year, "month": HOURS.month, "day": HOURS.day, "hour": HOURS.hour + 1}
    fields |= {"wind_speed": 1.0 + number % 7, "wind_direction": 1.0 * (number % 360), "monin_obukhov": -50.0}
    fields |= {"zic": 400.0 + number % 11, "zim": 300.0 + number % 200, "temperature": 270.0 + number % 24}
    return pd.DataFrame(fields | {"calm": calm, "missing": (number % 101 == 7) & ~calm})


@pytest.fixture
def plant(tmp_path, monkeypatch):
    """The synthetic run in place of the saved one, with the result tables in a temporary folder."""
    surface = surface_file()
    valid = ~(surface["calm"] | surface["missing"]).to_numpy()
    draw = np.random.default_rng(3)
    scale = np.array([1.0, 0.6, 0.3])
    chi = {}
    for source in aermod.unit_sources():
        chi[source["id"]] = (60.0 * draw.random((len(HOURS), 3)) ** 4 * scale * valid[:, None]).astype(np.float32)
    chi[config.site()["boiler"]["id"]] /= 10.0
    dates = (HOURS.year % 100) * 1000000 + HOURS.month * 10000 + HOURS.day * 100 + HOURS.hour + 1
    flags = surface[["calm", "missing"]].to_numpy().T
    unit = {"dates": dates.to_numpy(), "flags": flags, "receptors": RECEPTORS, "chi": chi}
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    monkeypatch.setattr(met, "read_sfc", lambda path: surface)
    monkeypatch.setattr(met, "finished_dir", lambda tag: tmp_path)
    monkeypatch.setattr(aermod, "load_unit", lambda tag: unit)
    monkeypatch.setattr(background, "build", lambda: {"NO2": NO2_BASELINE, "PM25": PM_BASELINE})
    monkeypatch.setattr(background, "ozone_by_month_and_hour", lambda: OZONE)
    variables = config.load("meteorology")["completeness"]["variables"]
    months = [(2021, 1, 100.0), (2021, 2, 40.0), (2022, 1, 100.0), (2022, 2, 100.0)]
    recovery = [{"year": y, "month": m, **dict.fromkeys(variables, share)} for y, m, share in months]
    config.write_csv(tmp_path / "met_completeness_monthly.csv", recovery)
    return unit


class ByHand:
    """The same quantities worked out here in double precision, from the definitions of the scenarios and statistics.

    The emission rates and the ARM2 curve are those of the package, which have tests of their own.
    """

    def __init__(self, unit):
        self.chi = {name: values.astype(np.float64) for name, values in unit["chi"].items()}
        self.valid = ~(unit["flags"][0] | unit["flags"][1])
        self.rates = post.rates()
        self.site = config.site()
        self.numbers = range(1, len(self.site["generator"]["unit"]) + 1)
        self.years = np.array(HOURS.year)

    def boiler(self, pollutant):
        return self.rates["boiler"][pollutant] * self.chi[self.site["boiler"]["id"]]

    def engine(self, number, load, pollutant):
        return self.rates["gen"][load][pollutant] * self.chi[aermod.source_id(number, load)]

    def test_bound(self, number):
        window = np.isin(HOURS.hour + 1, self.site["scenarios"]["test_window_hours"])[:, None]
        return self.boiler("NOx") + self.engine(number, 100, "NOx") * window

    def schedule(self, load, pollutant):
        total = self.boiler(pollutant).copy()
        first_wednesdays = [(2021, 1, 6), (2021, 2, 3), (2022, 1, 5), (2022, 2, 2)]
        for number, unit in enumerate(self.site["generator"]["unit"], start=1):
            for year, month, day in first_wednesdays:
                ending = self.site["scenarios"]["scheduled_hours"][unit["id"]]
                row = HOURS.get_loc(pd.Timestamp(year, month, day, ending - 1))
                total[row] += self.engine(number, load, pollutant)[row]
        return total

    def emergency(self, loads, pollutant):
        fleets = [sum(self.engine(number, load, pollutant) for number in self.numbers) for load in loads]
        return self.boiler(pollutant) + np.max(fleets, axis=0)

    def design(self, series):
        """The mean over both years of the second-highest daily maximum, by receptor."""
        daily = series.reshape(-1, 24, 3).max(axis=1)
        years = self.years[::24]
        return np.mean([np.sort(daily[years == year], axis=0)[-RANK] for year in (2021, 2022)], axis=0)

    def ozone_limited(self, nox, ratio):
        ozone = 1.880 * np.array([OZONE[hour.month - 1, hour.hour] for hour in HOURS])[:, None]
        return ratio * nox + np.minimum(ozone, np.maximum(0.9 * nox - ratio * nox, 0.0))

    def annual(self, series):
        means = {
            y: series[(self.years == y) & self.valid].sum(axis=0) / (self.valid & (self.years == y)).sum()
            for y in (2021, 2022)
        }
        year = max(means, key=lambda y: means[y].max())
        return year, means[year]

    def rolling(self, series):
        windows = range(len(series) - 23)
        return np.max([series[k : k + 24].sum(axis=0) / max(self.valid[k : k + 24].sum(), 18) for k in windows], axis=0)

    def daily_98(self, series):
        days = series.reshape(-1, 24, 3).sum(axis=1) / np.maximum(self.valid.reshape(-1, 24).sum(axis=1), 18)[:, None]
        years = self.years[::24]
        return np.max([np.sort(days[years == year], axis=0)[-RANK] for year in (2021, 2022)], axis=0)


def expected_fields(hand):
    """The value at every receptor behind each summary row, in the order of the rows."""
    bounds = [hand.test_bound(number) for number in hand.numbers]
    bound, bound_no2 = np.max(bounds, axis=0), np.max([post.no2_arm2(nox) for nox in bounds], axis=0)
    schedule, emergency, boiler = hand.schedule(100, "NOx"), hand.emergency([100], "NOx"), hand.boiler("NOx")
    fields = [bound.max(axis=0), *map(hand.design, [bound, bound_no2, hand.ozone_limited(bound, 0.1)])]
    fields.append(schedule.max(axis=0))
    fields += map(hand.design, [schedule, post.no2_arm2(schedule), hand.ozone_limited(schedule, 0.1)])
    fields += [hand.annual(schedule)[1], hand.annual(post.no2_arm2(schedule))[1], emergency.max(axis=0)]
    fields += map(hand.design, [emergency, post.no2_arm2(emergency), hand.ozone_limited(emergency, 0.1)])
    fields += map(hand.design, [boiler, post.no2_arm2(boiler), hand.ozone_limited(boiler, 0.1)])
    for pm in (hand.schedule(50, "PM"), hand.emergency([100, 50], "PM")):
        fields += [hand.rolling(pm), hand.daily_98(pm), hand.annual(pm)[1]]
    return fields


def test_every_summary_row_holds_the_value_worked_out_by_hand(plant):
    summary = post.build()["summary"]
    fields = expected_fields(ByHand(plant))
    assert len(summary) == len(fields) == 23
    for row, field in zip(summary, fields):
        top = int(np.argmax(field))
        name = (row["scenario"], row["statistic"], row["method"])
        assert row["increment_ug_m3"] == pytest.approx(field[top], abs=0.006, rel=1e-4), name
        assert row["receptor"] == top, name
        assert (row["x_m"], row["y_m"], row["kind"]) == (
            float(RECEPTORS[top]["x_m"]),
            float(RECEPTORS[top]["y_m"]),
            RECEPTORS[top]["kind"],
        )


def test_summary_rows_come_in_order_with_their_objective_and_note(plant):
    summary = post.build()["summary"]
    hand = ByHand(plant)
    schedule = hand.schedule(100, "NOx")
    years = [hand.annual(schedule)[0], hand.annual(post.no2_arm2(schedule))[0]]
    pm_years = [hand.annual(pm)[0] for pm in (hand.schedule(50, "PM"), hand.emergency([100, 50], "PM"))]
    hourly = "2-year mean of annual 98th percentile daily 1-hour maximum"
    total, arm2 = "Tier 1, total conversion", "Tier 2, BC ARM2 urban curve"
    limited = "Tier 3, ozone-limiting method, in-stack ratio 0.100"
    limited_note = "the highest in-stack ratio of the sources, ozone by month and hour from the baseline station, baseline added after"
    highest, conversion = "highest 1-hour value (diagnostic)", "as NO2, total conversion"
    rolling, daily = "highest rolling 24-hour average", "annual 98th percentile of the daily average, highest year"
    primary = "primary combustion PM"
    pm_schedule = "monthly schedule at half load, the load with the highest PM rate, boiler on"
    pm_bound = "four engines in every hour at full or half load, whichever gives more, a continuous-operation bound"
    want = [
        (
            "T-bound",
            "NOx",
            highest,
            conversion,
            "",
            "one engine at full load in any window hour, boiler on; each hour takes the engine that gives the most at the receptor",
        ),
        ("T-bound", "NO2", hourly, total, "NO2_1H_MV", "any engine may be the one on test"),
        (
            "T-bound",
            "NO2",
            hourly,
            arm2,
            "NO2_1H_MV",
            "each engine's hour converted on its total NOx, the highest kept, baseline added after",
        ),
        ("T-bound", "NO2", hourly, limited, "NO2_1H_MV", limited_note),
        ("T-sched", "NOx", highest, conversion, "", "monthly schedule, 12 hours per engine and year, boiler on"),
        ("T-sched", "NO2", hourly, total, "NO2_1H_MV", ""),
        ("T-sched", "NO2", hourly, arm2, "NO2_1H_MV", ""),
        ("T-sched", "NO2", hourly, limited, "NO2_1H_MV", limited_note),
        (
            "T-sched",
            "NO2",
            f"annual mean, highest year ({years[0]})",
            total,
            "NO2_AN_MV",
            "monthly schedule, boiler on in every hour",
        ),
        (
            "T-sched",
            "NO2",
            f"annual mean, highest year ({years[1]})",
            arm2,
            "NO2_AN_MV",
            "conversion applied to each hour before averaging",
        ),
        (
            "E-bound",
            "NOx",
            "highest 1-hour value",
            conversion,
            "",
            "four engines at full load in every hour, a continuous-operation bound",
        ),
        ("E-bound", "NO2", hourly, total, "NO2_1H_MV", "bound only: an emergency does not run in every hour"),
        ("E-bound", "NO2", hourly, arm2, "NO2_1H_MV", "bound only"),
        ("E-bound", "NO2", hourly, limited, "NO2_1H_MV", "bound only"),
        ("Boiler alone", "NO2", hourly, total, "NO2_1H_MV", "for scale"),
        ("Boiler alone", "NO2", hourly, arm2, "NO2_1H_MV", "for scale"),
        ("Boiler alone", "NO2", hourly, limited, "NO2_1H_MV", "for scale"),
        ("T-sched", "PM2.5", rolling, primary, "PM25_24H_MV", pm_schedule),
        ("T-sched", "PM2.5", daily, primary, "PM25_24H_BC", pm_schedule),
        ("T-sched", "PM2.5", f"annual mean, highest year ({pm_years[0]})", primary, "PM25_AN_MV", pm_schedule),
        ("E-bound", "PM2.5", rolling, primary, "PM25_24H_MV", pm_bound),
        ("E-bound", "PM2.5", daily, primary, "PM25_24H_BC", pm_bound),
        ("E-bound", "PM2.5", f"annual mean, highest year ({pm_years[1]})", primary, "PM25_AN_MV", pm_bound),
    ]
    keys = ["scenario", "pollutant", "statistic", "method", "objective", "note"]
    assert [tuple(row[key] for key in keys) for row in summary] == want


def test_summary_adds_the_baseline_and_compares_with_the_objective(plant):
    baselines = {"NO2_1H_MV": 60.0, "NO2_AN_MV": 18.0, "PM25_24H_MV": 11.0, "PM25_24H_BC": 11.0, "PM25_AN_MV": 4.0}
    objectives = {"NO2_1H_MV": 79.0, "NO2_AN_MV": 22.6, "PM25_24H_MV": 25.0, "PM25_24H_BC": 25.0, "PM25_AN_MV": 8.0}
    seen = set()
    for row in post.build()["summary"]:
        compared = [row[key] for key in SUMMARY_COLUMNS[10:16]]
        if row["pollutant"] == "NOx":
            assert compared == [""] * 6
            continue
        baseline, objective = baselines[row["objective"]], objectives[row["objective"]]
        seen.add(row["objective"])
        assert (row["baseline_ug_m3"], row["objective_ug_m3"]) == (baseline, objective)
        assert row["total_ug_m3"] == pytest.approx(row["increment_ug_m3"] + baseline, abs=0.011)
        assert row["increment_pct_of_objective"] == pytest.approx(100 * row["increment_ug_m3"] / objective, abs=0.12)
        assert row["total_pct_of_objective"] == pytest.approx(100 * row["total_ug_m3"] / objective, abs=0.12)
    assert seen == set(baselines)


def highest_hour(series):
    """The first receptor with the highest value, and its first highest hour, as (hour, receptor)."""
    receptor = int(np.argmax(series.max(axis=0)))
    return int(np.argmax(series[:, receptor])), receptor


def test_events_name_the_hour_the_engine_and_the_weather(plant):
    events = post.build()["events"]
    hand, surface = ByHand(plant), surface_file()
    bounds = np.array([hand.test_bound(number) for number in hand.numbers])
    bound, emergency = bounds.max(axis=0), hand.emergency([100], "NOx")
    receptor = int(np.argmax(hand.design(bound)))
    hours = []
    for year in (2021, 2022):  # the hour behind the second-highest daily maximum of the year
        rows = np.nonzero(hand.years == year)[0]
        daily = bound[rows, receptor].reshape(-1, 24)
        day = int(np.argsort(daily.max(axis=1))[-RANK])
        hours.append(int(rows[24 * day + daily[day].argmax()]))
    peak, highest = highest_hour(bound), highest_hour(emergency)
    engine = [1 + int(np.argmax(bounds[:, hour, place])) for hour, place in [*((h, receptor) for h in hours), peak]]
    want = [
        (
            "T-bound",
            f"NOx, second-highest daily maximum, engine {engine[0]} on test, boiler on",
            hours[0],
            receptor,
            bound,
        ),
        (
            "T-bound",
            f"NOx, second-highest daily maximum, engine {engine[1]} on test, boiler on",
            hours[1],
            receptor,
            bound,
        ),
        ("T-bound", f"NOx, highest hour, engine {engine[2]} on test, boiler on", *peak, bound),
        ("E-bound", "NOx, highest hour, four engines and the boiler", *highest, emergency),
    ]
    assert len(set(engine)) > 1  # a fixed engine number would not pass
    assert len(events) == len(want)
    for event, (scenario, quantity, hour, place, series) in zip(events, want):
        weather, stamp = surface.iloc[hour], HOURS[hour]
        assert list(event) == EVENT_COLUMNS
        assert (event["scenario"], event["quantity"], event["receptor"]) == (scenario, quantity, place)
        assert event["value_ug_m3"] == pytest.approx(series[hour, place], abs=0.006, rel=1e-4)
        assert (event["year"], event["date"], event["hour_ending"]) == (stamp.year, f"{stamp:%Y-%m-%d}", stamp.hour + 1)
        assert event["wind_speed_m_s"] == weather["wind_speed"]
        assert event["wind_direction_deg"] == weather["wind_direction"]
        assert event["mixing_height_m"] == max(weather["zic"], weather["zim"])
        assert event["temperature_k"] == weather["temperature"]


def test_both_baseline_methods_from_the_smallest_case_to_the_bound(plant):
    post.build()
    hand = ByHand(plant)
    by_hour = 40.0 + np.array(HOURS.hour, dtype=float)[:, None]
    bounds = [hand.test_bound(number) for number in hand.numbers]
    want = []
    for scenario, nox, no2 in [
        ("Boiler alone", hand.boiler("NOx"), post.no2_arm2(hand.boiler("NOx"))),
        ("T-sched", hand.schedule(100, "NOx"), post.no2_arm2(hand.schedule(100, "NOx"))),
        ("T-bound", np.max(bounds, axis=0), np.max([post.no2_arm2(nox) for nox in bounds], axis=0)),
    ]:
        for tier, hourly in [("Tier 1", nox), ("Tier 2", no2), ("Tier 3", hand.ozone_limited(nox, 0.1))]:
            want.append((scenario, tier, hand.design(hourly).max() + 60.0, hand.design(hourly + by_hour).max()))
    rows = config.read_csv(config.RESULTS / "no2_baseline_methods.csv")
    assert [(row["scenario"], row["no2_method"]) for row in rows] == [row[:2] for row in want]
    for row, (_, _, fixed, refined) in zip(rows, want):
        assert float(row["total_fixed_baseline_ug_m3"]) == pytest.approx(fixed, abs=0.006, rel=1e-4)
        assert float(row["total_hour_of_day_baseline_ug_m3"]) == pytest.approx(refined, abs=0.006, rel=1e-4)
        assert float(row["fixed_pct_of_objective"]) == pytest.approx(100 * fixed / 79.0, abs=0.06, rel=1e-4)
        assert float(row["hour_of_day_pct_of_objective"]) == pytest.approx(100 * refined / 79.0, abs=0.06, rel=1e-4)
        assert row["objective_ug_m3"] == "79.0"


def test_receptor_fields_hold_the_value_at_every_receptor(plant):
    post.build()
    fields = expected_fields(ByHand(plant))
    rows = config.read_csv(config.RESULTS / "receptor_fields.csv")
    assert list(rows[0]) == FIELD_COLUMNS
    assert [[row["x_m"], row["y_m"], row["kind"]] for row in rows] == [list(place.values()) for place in RECEPTORS]
    behind = [0, 1, 2, 3, 5, 6, 8, 10, 11, 17, 20]  # the summary row that shows the highest value of each field
    for name, position in zip(FIELD_COLUMNS[3:], behind, strict=True):
        assert [float(row[name]) for row in rows] == pytest.approx(list(fields[position]), abs=0.0006, rel=1e-4), name


def test_build_writes_its_tables_and_returns_two_of_them(plant, capsys):
    before = {path.name for path in config.RESULTS.iterdir()}
    returned = post.build()
    written = {path.name for path in config.RESULTS.iterdir()} - before
    assert written == {
        "results_summary.csv",
        "controlling_conditions.csv",
        "no2_baseline_methods.csv",
        "completeness_consequence.csv",
        "receptor_fields.csv",
    }
    assert list(returned) == ["summary", "events"]
    for name, rows, columns in [
        ("results_summary.csv", returned["summary"], SUMMARY_COLUMNS),
        ("controlling_conditions.csv", returned["events"], EVENT_COLUMNS),
    ]:
        saved = config.read_csv(config.RESULTS / name)
        assert list(saved[0]) == columns
        assert saved == [{key: str(value) for key, value in row.items()} for row in rows]
    printed = capsys.readouterr().out.splitlines()
    first = returned["summary"][0]
    assert len(printed) == len(returned["summary"])
    assert printed[0] == (
        "result: T-bound      NOx    highest 1-hour value (diagnostic)              as NO2, total conversion    "
        f" {first['increment_ug_m3']:>9} ug/m3 at {first['distance_from_centre_m']} m ({first['kind']})"
    )


def test_consequence_of_a_short_month(plant):
    post.build()
    hand = ByHand(plant)
    bound = np.max([hand.test_bound(number) for number in hand.numbers], axis=0)
    design = hand.design(bound)
    top = int(np.argmax(design))
    daily = bound[:, top].reshape(-1, 24).max(axis=1)
    february = (hand.years == 2021) & (np.array(HOURS.month) == 2)
    replaced = bound.copy()
    replaced[february] = bound[(hand.years == 2022) & (np.array(HOURS.month) == 2)]
    # The four engines have one test hour each on the first Wednesday of the four months.
    rows = []
    for year, month, day in [(2021, 1, 6), (2021, 2, 3), (2022, 1, 5), (2022, 2, 2)]:
        rows += [HOURS.get_loc(pd.Timestamp(year, month, day, ending - 1)) for ending in (10, 11, 13, 14)]
    lost = [~hand.valid[row] for row in rows]
    assert lost[0]  # the fixture has made this hour calm
    highest = np.argsort(daily[:59])[-RANK:]
    want = [
        ("statistic as modelled, highest receptor", design[top], "ug/m3"),
        ("second-highest daily maximum of 2021 at that receptor", np.sort(daily[:59])[-RANK], "ug/m3"),
        ("second-highest daily maximum of 2022 at that receptor", np.sort(daily[59:])[-RANK], "ug/m3"),
        ("scheduled test hours in the period", 16, "h"),
        ("scheduled test hours that are calm or missing, so not modelled", sum(lost), "h"),
        ("hours of 2021-02 that are calm or missing", f"{(february & ~hand.valid).sum()} of 672", "h"),
        ("scheduled test hours of 2021-02 that are calm or missing", f"{sum(lost[4:8])} of 4", "h"),
        ("days of 2021-02 among the two highest days of 2021 at that receptor", (highest >= 31).sum(), "days"),
        (
            "statistic with 2021-02 replaced by the same month of 2022, highest receptor",
            hand.design(replaced).max(),
            "ug/m3",
        ),
    ]
    saved = config.read_csv(config.RESULTS / "completeness_consequence.csv")
    assert [(row["quantity"], row["unit"]) for row in saved] == [(quantity, unit) for quantity, _, unit in want]
    for row, (quantity, value, _) in zip(saved, want):
        if isinstance(value, str):
            assert row["value"] == value
        else:
            assert float(row["value"]) == pytest.approx(value, abs=0.006, rel=1e-4), quantity


def test_words_follow_the_number_of_generators(plant, monkeypatch):
    monkeypatch.setitem(config.site()["generator"], "unit", config.site()["generator"]["unit"][:3])
    returned = post.build()
    notes = [row["note"] for row in returned["summary"] if row["scenario"] == "E-bound"]
    assert sum(note.startswith("three engines") for note in notes) == 4
    assert returned["events"][-1]["quantity"] == "NOx, highest hour, three engines and the boiler"


def test_one_generator_is_named_in_the_singular(plant, monkeypatch):
    monkeypatch.setitem(config.site()["generator"], "unit", config.site()["generator"]["unit"][:1])
    returned = post.build()
    notes = [row["note"] for row in returned["summary"] if row["scenario"] == "E-bound"]
    assert notes[0] == "one engine at full load in every hour, a continuous-operation bound"
    assert sum(note.startswith("one engine in every hour at ") for note in notes) == 3
    assert returned["events"][-1]["quantity"] == "NOx, highest hour, one engine and the boiler"


class WithoutBoiler(ByHand):
    """The same sums for a case that has the engines alone."""

    def boiler(self, pollutant):
        return np.zeros((len(HOURS), 3))


def test_case_without_a_boiler_has_the_engines_alone(plant, no_boiler):
    del plant["chi"]["BOIL"]
    returned = post.build()
    summary, fields = returned["summary"], expected_fields(WithoutBoiler(plant))
    del fields[14:17]  # the three rows of the boiler alone
    assert [row["scenario"] for row in summary] == [
        *["T-bound"] * 4,
        *["T-sched"] * 6,
        *["E-bound"] * 4,
        *["T-sched"] * 3,
        *["E-bound"] * 3,
    ]
    for row, field in zip(summary, fields, strict=True):
        if not row["method"].startswith("Tier 3"):  # these rows take the in-stack ratio of the engines, tested below
            assert row["increment_ug_m3"] == pytest.approx(field.max(), abs=0.006, rel=1e-4), row
    hand = WithoutBoiler(plant)
    limited = hand.design(hand.ozone_limited(hand.emergency([100], "NOx"), 0.083)).max()
    (row,) = [row for row in summary if (row["scenario"], row["method"][:6]) == ("E-bound", "Tier 3")]
    assert row["method"].endswith("in-stack ratio 0.083")
    assert row["increment_ug_m3"] == pytest.approx(limited, abs=0.006, rel=1e-4)


def test_texts_of_a_case_without_a_boiler_do_not_name_one(plant, no_boiler):
    del plant["chi"]["BOIL"]
    returned = post.build()
    written = "".join(path.read_text(encoding="utf-8") for path in config.RESULTS.glob("*.csv"))
    assert "boiler" not in written.lower()
    notes = {row["note"] for row in returned["summary"] if row["scenario"] == "T-sched"}
    assert {"monthly schedule, 12 hours per engine and year", "monthly schedule"} <= notes
    assert returned["events"][-1]["quantity"] == "NOx, highest hour, four engines"
    assert returned["events"][-2]["quantity"].endswith(" on test")


def test_boiler_alone_needs_a_boiler(plant, monkeypatch):
    monkeypatch.delitem(config.site(), "boiler")
    with pytest.raises(KeyError, match="boiler"):
        post.scenario_series("Boiler alone", "NOx", plant, post.Clock(plant["dates"], flags=plant["flags"]))


def test_unknown_scenario_is_an_error(plant):
    with pytest.raises(KeyError, match="T-other"):
        post.scenario_series("T-other", "NOx", plant, post.Clock(plant["dates"], flags=plant["flags"]))


def test_tier_2_uses_the_curve_of_the_case_in_every_scenario(plant, monkeypatch):
    monkeypatch.setitem(config.site()["baseline"], "station_category_for_arm2", "coastal")
    rows = [row for row in post.build()["summary"] if row["method"] == "Tier 2, BC ARM2 coastal curve"]
    hand = ByHand(plant)
    schedule, emergency, boiler = hand.schedule(100, "NOx"), hand.emergency([100], "NOx"), hand.boiler("NOx")
    bound = np.max([post.no2_arm2(hand.test_bound(number), "coastal") for number in hand.numbers], axis=0)
    want = [
        hand.design(bound),
        hand.design(post.no2_arm2(schedule, "coastal")),
        hand.annual(post.no2_arm2(schedule, "coastal"))[1],
        hand.design(post.no2_arm2(emergency, "coastal")),
        hand.design(post.no2_arm2(boiler, "coastal")),
    ]
    assert [row["increment_ug_m3"] for row in rows] == pytest.approx(
        [field.max() for field in want], abs=0.006, rel=1e-4
    )


def test_tier_2_of_the_test_bound_takes_the_engine_by_engine_conversion(plant, monkeypatch):
    # The conversion itself is tested apart. A fixed series shows that the summary takes it with the urban curve.
    asked = []

    def converted(name, unit, clock, category):
        asked.append((name, category))
        return np.full((len(HOURS), 3), 7.0, dtype=np.float32)

    monkeypatch.setattr(post, "arm2_series", converted)
    summary = post.build()["summary"]
    assert (summary[2]["scenario"], summary[2]["method"]) == ("T-bound", "Tier 2, BC ARM2 urban curve")
    assert summary[2]["increment_ug_m3"] == 7.0
    assert asked == [("T-bound", "urban")]


def test_boiler_keeps_its_own_in_stack_ratio(plant, monkeypatch):
    # The combined plume takes the higher ratio, here that of the engines, and the boiler alone its own.
    monkeypatch.setitem(config.site()["generator"], "no2_in_stack_ratio", 0.2)
    summary = post.build()["summary"]
    limited = {row["scenario"]: row for row in summary if row["method"].startswith("Tier 3")}
    assert {name: row["method"][-5:] for name, row in limited.items()} == {
        "T-bound": "0.200",
        "T-sched": "0.200",
        "E-bound": "0.200",
        "Boiler alone": "0.100",
    }
    hand = ByHand(plant)
    emergency = hand.design(hand.ozone_limited(hand.emergency([100], "NOx"), 0.2)).max()
    assert limited["E-bound"]["increment_ug_m3"] == pytest.approx(emergency, abs=0.006, rel=1e-4)
    boiler = hand.design(hand.ozone_limited(hand.boiler("NOx"), 0.1)).max()
    assert limited["Boiler alone"]["increment_ug_m3"] == pytest.approx(boiler, abs=0.006, rel=1e-4)


# ---------------------------------------------------------------- the parts of the step on their own


class ShortClock:
    """Two days of 2021 and one of 2022. With so few days the annual 98th percentile is the highest daily maximum."""

    def __init__(self):
        self.year = np.repeat([2021, 2021, 2022], 24)
        self.years = [2021, 2022]
        self.month, self.day = np.repeat([1, 1, 1], 24), np.repeat([1, 2, 1], 24)
        self.hour = np.tile(np.arange(1, 25), 3)
        self.valid = np.ones(72, dtype=bool)
        self.n = 72
        self.window = lambda hours: np.isin(self.hour, hours)
        self.sfc = pd.DataFrame({"year": self.year, "month": self.month, "day": self.day, "hour": self.hour})
        for name in ("wind_speed", "wind_direction", "monin_obukhov", "zic", "zim", "temperature"):
            self.sfc[name] = np.arange(72, dtype=float)


@pytest.fixture
def basis():
    """Two receptors, 30 ug/m3 of baseline NO2 in every hour but 50 at the hour ending 12, and 10 ppb of ozone."""
    by_hour = np.full((72, 1), 30.0, dtype=np.float32)
    by_hour[11::24] = 50.0
    return post._Basis(
        clock=ShortClock(),
        receptors=RECEPTORS[:2],
        centre=[30.0, 28.0],
        standards={
            "no2_1h": post._Standard("HOUR", 80.0, 40.0),
            "no2_annual": post._Standard("YEAR", 20.0, 10.0),
            "pm25_24h_rolling": post._Standard("ROLLING", 25.0, 5.0),
            "pm25_24h_p98": post._Standard("DAILY", 20.0, 6.0),
            "pm25_annual": post._Standard("PM_YEAR", 8.0, 4.0),
        },
        no2_by_hour=by_hour,
        ozone=np.full(72, 10.0),
        category="urban",
        isr=np.float32(0.1),
    )


def hourly(**values):
    """Zero at two receptors for 72 hours, except the pairs given by hour index, as ``h12=(1, 2)``."""
    series = np.zeros((72, 2), dtype=np.float32)
    for name, pair in values.items():
        series[int(name[1:])] = pair
    return series


def scenario(*results, **given):
    """A scenario "S" of every engine in every hour at the governing load, with the given results."""
    settings = {"id": "S", "engines": "all", "hours": "every", "load": "governing", "results": list(results)}
    return settings | given


def keys(rows, *names):
    """The named fields of every row."""
    return [tuple(row[name] for name in names) for row in rows]


def test_all_test_hours_joins_the_hours_of_the_generators(plant):
    clock = post.Clock(plant["dates"], flags=plant["flags"])
    found = HOURS[post._all_test_hours(clock)]
    days = ["2021-01-06", "2021-02-03", "2022-01-05", "2022-02-02"]
    assert [f"{hour:%Y-%m-%d %H}" for hour in found] == [
        f"{day} {hour:02d}" for day in days for hour in (9, 10, 12, 13)
    ]


def test_distance_is_measured_from_the_centre_given():
    assert post._where(RECEPTORS, 1, [102.0, 24.0]) == {
        "receptor": 1,
        "x_m": 105.0,
        "y_m": 28.0,
        "kind": "boundary",
        "distance_from_centre_m": 5.0,
    }


@pytest.mark.parametrize("name", config.load("meteorology")["completeness"]["variables"])
def test_short_months_are_those_with_any_variable_below_the_rule(tmp_path, monkeypatch, name):
    rule = config.load("meteorology")["completeness"]
    limit = rule["threshold_pct"]
    rows = [
        {"year": 2021, "month": month} | dict.fromkeys(rule["variables"], 100.0) | {name: share}
        for month, share in [(1, limit), (2, limit - 0.1), (3, 100.0)]
    ]
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    config.write_csv(tmp_path / "met_completeness_monthly.csv", rows)
    assert post._short_months() == [(2021, 2)]


def test_consequence_takes_its_months_and_test_hours_as_arguments():
    scheduled = np.zeros(72, dtype=bool)
    scheduled[[3, 30]] = True
    clock = ShortClock()
    clock.valid[30] = False
    rows = post.completeness_consequence(hourly(h12=(8, 1), h60=(2, 1)), clock, [], scheduled)
    assert keys(rows, "value", "unit") == [(5.0, "ug/m3"), (8.0, "ug/m3"), (2.0, "ug/m3"), (2, "h"), (1, "h")]


def test_tables_are_joined_in_order():
    tables = post._Tables([{"a": 1}], [], [{"m": 1}], {"first": np.zeros(1)}, [{"c": 1}])
    tables.add(post._Tables([{"a": 2}], [{"e": 1}], [{"m": 2}], {"second": np.ones(1)}))
    assert (tables.summary, tables.events, tables.methods) == ([{"a": 1}, {"a": 2}], [{"e": 1}], [{"m": 1}, {"m": 2}])
    assert (list(tables.fields), tables.completeness) == (["first", "second"], [{"c": 1}])
    assert post._Tables().summary == []  # a new part starts empty


def test_each_statistic_gets_its_own_objective_and_baseline():
    uses = ["no2_1h", "no2_annual", "pm25_24h_rolling", "pm25_24h_p98", "pm25_annual"]
    site = {
        "objectives": [{"id": f"ID{k}", "value_ug_m3": 10.0 * k} for k in range(5)],
        "objectives_used": {use: f"ID{k}" for k, use in enumerate(uses)},
    }
    assert post._standards(site, {"NO2": NO2_BASELINE, "PM25": PM_BASELINE}) == {
        "no2_1h": post._Standard("ID0", 0.0, 60.0),
        "no2_annual": post._Standard("ID1", 10.0, 18.0),
        "pm25_24h_rolling": post._Standard("ID2", 20.0, 11.0),
        "pm25_24h_p98": post._Standard("ID3", 30.0, 11.0),
        "pm25_annual": post._Standard("ID4", 40.0, 4.0),
    }


def test_basis_gives_each_model_hour_its_baseline_and_ozone():
    clock = ShortClock()
    clock.month[48:] = 12
    made = post._basis(config.site(), clock, RECEPTORS, {"NO2": NO2_BASELINE, "PM25": PM_BASELINE}, OZONE)
    # The hour ending 1 is the first hour of the day.
    assert made.no2_by_hour.shape == (72, 1)
    assert made.no2_by_hour[[0, 23, 24], 0].tolist() == [40.0, 63.0, 40.0]
    assert made.ozone[[0, 23, 48, 71]].tolist() == [OZONE[0, 0], OZONE[0, 23], OZONE[11, 0], OZONE[11, 23]]
    assert (made.category, made.centre) == ("urban", [30.0, 28.0])
    assert made.isr == np.float32(0.1)


def test_summary_row_stands_at_the_highest_receptor(basis):
    row = post._summary_row(basis, "S", "NO2", "stat", "how", np.array([10.0, 20.004]), "no2_1h", "why")
    assert list(row) == SUMMARY_COLUMNS
    assert list(row.values()) == [
        *("S", "NO2", "stat", "how", 20.0, 1, 105.0, 28.0, "boundary", 75.0),
        *(40.0, 60.0, 80.0, "HOUR", 25.0, 75.0, "why"),
    ]


def test_summary_row_without_an_objective_compares_nothing(basis):
    row = post._summary_row(basis, "S", "NOx", "stat", "how", np.array([10.0, 2.0]))
    assert list(row) == SUMMARY_COLUMNS
    assert [row[name] for name in SUMMARY_COLUMNS[10:]] == [""] * 7


def test_baseline_by_the_hour_goes_in_before_the_statistic(basis):
    # At the hour ending 12 the sum is 20 + 50, more than 35 + 30 at the hour ending 6. In 2022 it is 0 + 50.
    series = hourly(h5=(35, 0), h11=(20, 0))
    row = post._method_row(basis, "S", "Tier 9", series, 17.5)
    assert list(row.values()) == ["S", "Tier 9", 57.5, 60.0, 80.0, 71.9, 75.0]


def test_one_hour_no2_by_three_tiers(basis):
    nox = hourly(h12=(100, 0), h60=(100, 0))
    notes = {"no2_1h_tier_1": "a", "no2_1h_tier_2": "b {load}"}
    part = post._no2_one_hour(basis, scenario("no2_1h", "baseline_methods", notes=notes), nox, lambda: 0.5 * nox)
    assert keys(part.summary, "scenario", "method", "increment_ug_m3", "objective", "note") == [
        ("S", "Tier 1, total conversion", 100.0, "HOUR", "a"),
        ("S", "Tier 2, BC ARM2 urban curve", 50.0, "HOUR", "b full load"),
        ("S", "Tier 3, ozone-limiting method, in-stack ratio 0.100", 28.8, "HOUR", ""),  # 10 and 10 ppb of ozone
    ]
    assert part.summary[0]["statistic"] == "2-year mean of annual 98th percentile daily 1-hour maximum"
    assert keys(part.methods, "no2_method", "total_fixed_baseline_ug_m3", "total_hour_of_day_baseline_ug_m3") == [
        ("Tier 1", 140.0, 130.0),
        ("Tier 2", 90.0, 80.0),
        ("Tier 3", 68.8, 58.8),
    ]
    assert list(part.fields) == ["no2_dv_total_conversion", "no2_dv_arm2", "no2_dv_olm"]
    assert [field[0] for field in part.fields.values()] == pytest.approx([100.0, 50.0, 28.8])
    without = post._no2_one_hour(basis, scenario("no2_1h"), nox, lambda: nox)
    assert (len(without.summary), without.methods) == (3, [])


def test_annual_mean_is_taken_from_the_highest_year(basis):
    means = {2021: np.array([1.0, 4.0]), 2022: np.array([5.0, 0.0])}
    assert post._highest_year(means) == 2022
    assert post._highest_year({2021: np.array([5.0]), 2022: np.array([5.0])}) == 2021
    row = post._annual_row(basis, "S", "NO2", "how", means, "no2_annual", "why")
    assert keys([row], "statistic", "increment_ug_m3", "receptor", "objective", "note") == [
        ("annual mean, highest year (2022)", 5.0, 0, "YEAR", "why")
    ]


def test_hour_event_gives_the_hour_and_its_weather(basis):
    event = post._hour_event(basis, "S", "what", hourly(h49=(0, 7.126)), 49, 1)
    assert list(event) == EVENT_COLUMNS
    assert list(event.values())[:2] == ["S", "what"]
    assert keys([event], "receptor", "year", "value_ug_m3", "date", "hour_ending", "wind_speed_m_s") == [
        (1, 2022, 7.13, "2022-01-01", 2, 49.0)
    ]


def test_engine_on_test_is_the_one_that_gives_the_most():
    responses = [hourly(h12=(1, 5)), hourly(h12=(3, 4)), hourly(h12=(2, 6))]
    assert post._engine_on_test(responses, 12, 0) == 2
    assert post._engine_on_test(responses, 12, 1) == 3
    assert post._engine_on_test(responses, 0, 0) == 1  # the first when all are equal


ONE_ENGINE = {"engines": "one", "hours": "window"}


def test_controlling_hours_are_one_a_year_and_the_highest_hour(basis):
    responses = [hourly(h12=(9, 0), h34=(0, 8)), hourly(h60=(4, 0))]
    nox = hourly(h12=(9, 0), h34=(0, 12), h60=(4, 0))
    events = post._controlling_hours(basis, scenario("design_hours", "highest_hour", **ONE_ENGINE), nox, responses)
    want = [
        ("NOx, highest daily maximum, engine 1 on test, boiler on", 0, 2021, 9.0, 13),
        ("NOx, highest daily maximum, engine 2 on test, boiler on", 0, 2022, 4.0, 13),
        ("NOx, highest hour, engine 1 on test, boiler on", 1, 2021, 12.0, 11),
    ]
    assert keys(events, "quantity", "receptor", "year", "value_ug_m3", "hour_ending") == want
    assert all(list(event) == EVENT_COLUMNS for event in events)
    for results, rows in ((["design_hours"], want[:2]), (["highest_hour"], want[2:]), (["nox_1h"], [])):
        events = post._controlling_hours(basis, scenario(*results, **ONE_ENGINE), nox, responses)
        assert keys(events, "quantity", "receptor", "year", "value_ug_m3", "hour_ending") == rows


@pytest.mark.parametrize(("engines", "words"), [("all", "four engines and the boiler"), ("none", "the boiler")])
def test_controlling_hour_says_what_runs(basis, engines, words):
    events = post._controlling_hours(basis, scenario("highest_hour", engines=engines), hourly(h12=(9, 0)), [])
    assert keys(events, "quantity") == [(f"NOx, highest hour, {words}",)]


def test_words_name_what_runs_in_that_hour(plant, monkeypatch):
    clock = post.Clock(plant["dates"], flags=plant["flags"])

    def words(time, **given):
        return post._running(scenario("highest_hour", **given), clock, [], HOURS.get_loc(pd.Timestamp(time)), 0)

    # GEN1 is tested in the hour ending 10 on the first Wednesday of the month, 6 January 2021.
    assert words("2021-01-06 09:00", hours="schedule") == "engine 1 and the boiler"
    assert words("2021-01-06 08:00", hours="schedule") == "the boiler"
    assert words("2021-01-06 08:00", hours="window", engines="one") == "the boiler"
    period = {"start_date": "2021-01-10", "start_hour": 10, "length_h": 3}
    found = [words(f"2021-01-10 {hour:02d}:00", hours=period) for hour in (8, 9, 11, 12)]
    assert found == ["the boiler", *["four engines and the boiler"] * 2, "the boiler"]
    monkeypatch.setitem(config.site()["generator"], "unit", config.site()["generator"]["unit"][:1])
    assert words("2021-01-10 09:00", hours=period) == "one engine and the boiler"
    monkeypatch.setattr(post.inventory, "has_boiler", lambda: False)
    assert [words(f"2021-01-10 {hour:02d}:00", hours=period) for hour in (8, 9)] == ["no engine", "one engine"]


def test_bound_of_any_engine_takes_the_converted_no2_that_it_is_given(basis):
    nox = hourly(h12=(100, 0), h60=(60, 0), h30=(0, 120))
    bound = config.scenarios()["T-bound"]
    part = post._nox_results(basis, bound, nox, lambda: hourly(h12=(0, 30)), [nox, 0 * nox])
    assert keys(part.summary, "scenario", "pollutant", "increment_ug_m3", "receptor")[:3] == [
        ("T-bound", "NOx", 120.0, 1),
        ("T-bound", "NO2", 80.0, 0),
        ("T-bound", "NO2", 15.0, 1),
    ]
    assert list(part.fields) == FIELD_COLUMNS[3:7]
    assert part.fields["tbound_no2_dv_arm2"].tolist() == [0.0, 15.0]
    # A tenth of the NOx and the 18.8 ug/m3 that 10 ppb of ozone can convert, averaged over the years.
    assert part.fields["tbound_no2_dv_olm"] == pytest.approx([26.8, 15.4])
    assert len(part.methods) == 3
    # The yearly events stand where the unconverted statistic is highest, the last one where the hour is.
    assert [event["receptor"] for event in part.events] == [0, 0, 1]


@pytest.mark.parametrize("name", ["T-bound", "E-bound"])
def test_equal_highest_hours_give_the_first_receptor(basis, name):
    # The second receptor reaches 120 one hour before the first one does.
    nox = hourly(h29=(0, 120), h30=(120, 0))
    part = post._nox_results(basis, config.scenarios()[name], nox, lambda: nox, [nox])
    assert keys(part.events[-1:], "receptor", "value_ug_m3", "hour_ending") == [(0, 120.0, 7)]


def by_curve(nox, category="urban"):
    return lambda: post.no2_arm2(nox, category)


def test_schedule_adds_the_annual_means(basis, monkeypatch):
    monkeypatch.setitem(config.site()["scenarios"], "scheduled_months", [1, 2, 3, 4, 5])
    nox, schedule = hourly(h12=(96, 0), h60=(96, 0)), config.scenarios()["T-sched"]
    part = post._nox_results(basis, schedule, nox, by_curve(nox), [])
    assert part.summary[0]["note"] == "monthly schedule, 5 hours per engine and year, boiler on"
    total, curve = part.summary[4:]
    # 96 in one hour is a mean of 2 over the 48 hours of 2021 and of 4 over the 24 hours of 2022.
    assert keys([total], "statistic", "increment_ug_m3", "objective") == [
        ("annual mean, highest year (2022)", 4.0, "YEAR")
    ]
    assert curve["increment_ug_m3"] == 3.14  # the urban curve gives 75.270 ug/m3 of NO2 at 96 of NOx
    assert list(part.fields) == FIELD_COLUMNS[7:10]
    assert part.fields["annual_no2_total_conversion"].tolist() == [4.0, 0.0]
    assert (len(part.methods), part.events) == (3, [])
    coastal = post._nox_results(replace(basis, category="coastal"), schedule, nox, by_curve(nox, "coastal"), [])
    assert coastal.summary[-1]["method"] == "Tier 2, BC ARM2 coastal curve"
    assert coastal.summary[-1]["increment_ug_m3"] == 3.12  # and the coastal curve 74.806


def test_emergency_has_one_event_and_no_second_baseline_method(basis):
    nox = hourly(h12=(100, 0), h30=(0, 140))
    part = post._nox_results(basis, config.scenarios()["E-bound"], nox, by_curve(nox), [])
    assert part.summary[0]["note"] == "four engines at full load in every hour, a continuous-operation bound"
    assert keys(part.events, "quantity", "receptor", "value_ug_m3", "hour_ending") == [
        ("NOx, highest hour, four engines and the boiler", 1, 140.0, 7)
    ]
    assert (len(part.summary), part.methods) == (4, [])
    assert {name: values.tolist() for name, values in part.fields.items()} == {
        "ebound_nox_max_1h": [100.0, 140.0],
        "ebound_no2_dv_total_conversion": [50.0, 70.0],
    }


def test_boiler_alone_uses_its_in_stack_ratio(basis, monkeypatch):
    monkeypatch.setitem(config.site()["boiler"], "no2_in_stack_ratio", 0.2)
    nox = hourly(h12=(100, 0), h60=(100, 0))
    part = post._nox_results(basis, config.scenarios()["Boiler alone"], nox, by_curve(nox), [])
    assert keys(part.summary, "scenario", "increment_ug_m3", "note")[2] == ("Boiler alone", 38.8, "for scale")
    assert (len(part.summary), len(part.methods), part.fields) == (3, 3, {})


@pytest.mark.parametrize(
    ("hours", "statistic"),
    [("every", "highest 1-hour value"), ("window", "highest 1-hour value (diagnostic)")],
)
def test_highest_hour_is_a_diagnostic_when_the_hours_are_limited(basis, hours, statistic):
    row = post._highest_hour_row(basis, scenario("nox_1h", hours=hours), np.array([1.0, 3.0]))
    assert (row["scenario"], row["statistic"], row["increment_ug_m3"], row["note"]) == ("S", statistic, 3.0, "")


@pytest.mark.parametrize("fields", [{}, {"fields": ["no2_dv_arm2", "pm25_rolling_24h"]}])
def test_scenario_saves_the_fields_that_it_lists(basis, fields):
    nox = hourly(h12=(100, 0), h60=(100, 0))
    part = post._nox_results(basis, scenario("nox_1h", "no2_1h", id="Night run", **fields), nox, lambda: 0.5 * nox, [])
    assert {name: values.tolist() for name, values in part.fields.items()} == (
        {"night_no2_dv_arm2": [50.0, 0.0]} if fields else {}
    )


# ---------------------------------------------------------------- the hours and engines of a scenario


def series_of(monkeypatch, plant, pollutant="NOx", options=None, **given):
    """The hourly series of one scenario that the case does not have."""
    monkeypatch.setitem(config.site()["scenarios"], "run", [scenario("nox_1h", **given)])
    clock = post.Clock(plant["dates"], flags=plant["flags"])
    return post.scenario_series("S", pollutant, plant, clock, **(options or {}))


def test_all_engines_in_the_window_are_added(plant, monkeypatch):
    hand = ByHand(plant)
    window = ((HOURS.hour >= 9) & (HOURS.hour < 17))[:, None]  # hours ending 10 to 17
    want = hand.boiler("NOx") + sum(hand.engine(number, 100, "NOx") for number in hand.numbers) * window
    assert series_of(monkeypatch, plant, hours="window") == pytest.approx(want, rel=1e-5)


PERIOD = {"start_date": "2021-02-27", "start_hour": 23, "length_h": 28}


def test_dated_period_runs_from_its_first_hour_for_its_length(plant, monkeypatch):
    hand = ByHand(plant)
    # From 27 February 22:00 for 28 hours, so to 02:00 on what is the next day of the record, 1 January 2022.
    want = hand.boiler("NOx")
    rows = slice(HOURS.get_loc(pd.Timestamp(2021, 2, 27, 22)), HOURS.get_loc(pd.Timestamp(2022, 1, 1, 2)))
    assert rows.stop - rows.start == 28
    want[rows] += sum(hand.engine(number, 100, "NOx")[rows] for number in hand.numbers)
    assert series_of(monkeypatch, plant, hours=PERIOD) == pytest.approx(want, rel=1e-5)


@pytest.mark.parametrize(
    ("date", "hour", "length", "first", "last"),
    [
        ("2027-12-31", 24, 2, "2027-12-31 23:00", "2028-01-01 00:00"),
        ("2028-02-28", 24, 26, "2028-02-28 23:00", "2028-03-01 00:00"),
        ("2028-02-29", 1, 24, "2028-02-29 00:00", "2028-02-29 23:00"),
    ],
)
def test_period_over_the_end_of_a_year_and_a_leap_day(date, hour, length, first, last):
    times = pd.date_range("2027-12-30 00:00", "2028-03-02 23:00", freq="h")
    clock = SimpleNamespace(
        **{name: getattr(times, name).to_numpy() for name in ("year", "month", "day")}, hour=times.hour.to_numpy() + 1
    )
    found = times[post.Clock.period(clock, date, hour, length)]
    assert (len(found), found[0], found[-1]) == (length, pd.Timestamp(first), pd.Timestamp(last))


def test_period_that_starts_outside_the_model_hours_is_an_error(plant):
    clock = post.Clock(plant["dates"], flags=plant["flags"])
    assert clock.period("2021-01-01", 1, 24) == slice(0, 24)
    with pytest.raises(ValueError, match="not enough values"):
        clock.period("2023-01-01", 1, 24)


def test_any_one_engine_in_every_hour_takes_the_highest(plant, monkeypatch):
    hand = ByHand(plant)
    want = hand.boiler("NOx") + np.max([hand.engine(number, 100, "NOx") for number in hand.numbers], axis=0)
    assert series_of(monkeypatch, plant, engines="one") == pytest.approx(want, rel=1e-5)


def test_any_one_engine_takes_the_higher_of_two_loads(plant, monkeypatch):
    hand = ByHand(plant)
    each = [hand.engine(number, load, "PM") for number in hand.numbers for load in (100, 50)]
    found = series_of(monkeypatch, plant, "PM2.5", engines="one", load="emergency")
    assert found == pytest.approx(hand.boiler("PM") + np.max(each, axis=0), rel=1e-5)


def test_one_engine_of_a_fleet_runs_alone_when_it_is_asked_for(plant, monkeypatch):
    hand = ByHand(plant)
    found = series_of(monkeypatch, plant, options={"engine": 3, "with_boiler": False})
    assert found == pytest.approx(hand.engine(3, 100, "NOx"), rel=1e-5)


def test_changed_load_and_window_go_into_the_scenarios_that_use_them(plant, monkeypatch):
    # The hours ending 1 to 3 in place of the test window, and half load in place of the governing one.
    hand, options = ByHand(plant), {"load": 50, "window": [1, 2, 3]}
    fleet = {load: sum(hand.engine(number, load, "NOx") for number in hand.numbers) for load in (100, 50)}
    night = (HOURS.hour < 3)[:, None]
    for given, want in (
        ({"hours": "window"}, fleet[50] * night),
        ({"hours": "window", "load": "emergency"}, fleet[100] * night),
        ({"hours": "every"}, fleet[50]),
    ):
        found = series_of(monkeypatch, plant, options=options, **given)
        assert found == pytest.approx(hand.boiler("NOx") + want, rel=1e-5), given


def test_arm2_converts_the_sum_of_engines_that_all_run(basis, plant, monkeypatch):
    monkeypatch.setitem(config.site()["scenarios"], "run", [scenario("no2_1h")])
    clock = post.Clock(plant["dates"], flags=plant["flags"])
    want = post.no2_arm2(ByHand(plant).emergency([100], "NOx"), "coastal")
    assert post.arm2_series("S", plant, clock, "coastal") == pytest.approx(want, rel=1e-4)


def test_particulate_averages_over_the_day_and_the_year(basis):
    # 24 in each hour from 13 to 36 fills one rolling window and half of each of two days.
    pm = np.zeros((72, 2), dtype=np.float32)
    pm[12:36, 1] = 24.0
    named = scenario("pm25", id="E-bound", fields=["pm25_rolling_24h"], notes={"pm25": "why, at {load}"})
    part = post._particulate(basis, named, pm)
    assert keys(part.summary, "statistic", "increment_ug_m3", "objective", "receptor", "note") == [
        ("highest rolling 24-hour average", 24.0, "ROLLING", 1, "why, at half load"),
        ("annual 98th percentile of the daily average, highest year", 12.0, "DAILY", 1, "why, at half load"),
        ("annual mean, highest year (2021)", 12.0, "PM_YEAR", 1, "why, at half load"),
    ]
    assert {name: values.tolist() for name, values in part.fields.items()} == {"ebound_pm25_rolling_24h": [0.0, 24.0]}


def test_fleet_in_words(monkeypatch):
    words = []
    for count in (1, 2, 13):
        monkeypatch.setitem(config.site()["generator"], "unit", [{}] * count)
        words.append(post._fleet_words())
    assert words == ["one engine", "two engines", "13 engines"]


def synthetic_basis(unit):
    """The basis of the synthetic run, made from its parts."""
    clock = post.Clock(unit["dates"], flags=unit["flags"])
    return post._basis(config.site(), clock, RECEPTORS, {"NO2": NO2_BASELINE, "PM25": PM_BASELINE}, OZONE)


def test_tables_hold_the_scenarios_in_order(plant):
    made = synthetic_basis(plant)
    present = set(config.RESULTS.iterdir())
    tables = post._tables(made, plant, [(2021, 2), (2022, 1)])
    order = ["T-bound"] * 4 + ["T-sched"] * 6 + ["E-bound"] * 4 + ["Boiler alone"] * 3
    assert [row["scenario"] for row in tables.summary] == order + ["T-sched"] * 3 + ["E-bound"] * 3
    assert [event["scenario"] for event in tables.events] == ["T-bound"] * 3 + ["E-bound"]
    assert list(tables.fields) == FIELD_COLUMNS[3:]
    assert sum(row["quantity"].startswith("statistic with") for row in tables.completeness) == 2
    assert set(config.RESULTS.iterdir()) == present  # the calculations write nothing


def test_case_with_one_scenario_writes_only_the_tables_that_it_fills(plant, monkeypatch):
    outage = scenario(
        "nox_1h", "pm25", id="Outage", hours={"start_date": "2021-01-10", "start_hour": 1, "length_h": 72}
    )
    monkeypatch.setitem(config.site()["scenarios"], "run", [outage])
    monkeypatch.setitem(config.site()["scenarios"], "row_order", ["Outage"])
    left = [config.RESULTS / name for name in ("completeness_consequence.csv", "receptor_fields.csv")]
    for path in left:
        path.write_text("a table of an earlier configuration")
    summary = post.build()["summary"]
    assert [row["statistic"][:25] for row in summary] == [
        "highest 1-hour value (dia",
        "highest rolling 24-hour a",
        "annual 98th percentile of",
        "annual mean, highest year",
    ]
    hand = ByHand(plant)
    fleet = sum(hand.engine(number, 100, "NOx") for number in hand.numbers)[9 * 24 : 12 * 24]
    outside = np.delete(hand.boiler("NOx"), slice(9 * 24, 12 * 24), axis=0).max()
    peak = max((fleet + hand.boiler("NOx")[9 * 24 : 12 * 24]).max(), outside)
    assert summary[0]["increment_ug_m3"] == pytest.approx(peak, abs=0.006, rel=1e-4)
    assert not any(path.exists() for path in left)
    assert not (config.RESULTS / "no2_baseline_methods.csv").exists()


def test_field_rows_round_to_three_decimals():
    rows = post._field_rows(RECEPTORS[:2], {"a": np.array([1.23456, 2.0]), "b": np.array([0.0, 7.0])})
    assert rows == [
        {"x_m": 30.0, "y_m": -40.0, "kind": "boundary", "a": 1.235, "b": 0.0},
        {"x_m": 105.0, "y_m": 28.0, "kind": "boundary", "a": 2.0, "b": 7.0},
    ]


def test_tables_are_written_with_the_methods_in_order(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "RESULTS", tmp_path)
    methods = [
        {"scenario": scenario, "no2_method": tier}
        for scenario in ("T-bound", "T-sched", "Boiler alone")
        for tier in ("Tier 2", "Tier 1")
    ]
    tables = post._Tables([{"s": 1}], [{"e": 2}], methods, {"f": np.array([3.0])}, [{"c": 4}])
    post._write_tables(tables, RECEPTORS[:1])
    texts = {path.stem: path.read_text(encoding="utf-8") for path in tmp_path.iterdir()}
    assert texts == {
        "results_summary": "s\n1\n",
        "controlling_conditions": "e\n2\n",
        "completeness_consequence": "c\n4\n",
        "receptor_fields": "x_m,y_m,kind,f\n30.0,-40.0,boundary,3.0\n",
        "no2_baseline_methods": "scenario,no2_method\nBoiler alone,Tier 1\nBoiler alone,Tier 2\n"
        "T-sched,Tier 1\nT-sched,Tier 2\nT-bound,Tier 1\nT-bound,Tier 2\n",
    }


def test_printed_line_cuts_long_texts(basis, capsys):
    post._print_summary([post._summary_row(basis, "S", "NO2", "s" * 60, "m" * 60, np.array([1.0, 2.5]), "no2_1h")])
    assert capsys.readouterr().out == (
        f"result: S            NO2    {'s' * 46} {'m' * 28}       2.5 ug/m3 at 75.0 m (boundary)\n"
    )
