"""Scenarios and objective statistics from the unit responses.

Hourly concentration from any set of sources is the sum of each source's unit
response times its emission rate in that hour:

    C(r, t) = sum over sources of q_s(t) * K_s(r, t)

The schedule is applied hour by hour before any statistic is formed, the NO2
conversion is applied once to the summed NOx of the hour, and each statistic
is formed at every receptor before the highest receptor is taken.

Conventions, stated once (the rules are in ``config/statistics.toml``):
* Daily maximum: highest hour of each calendar day, local standard time.
* Annual 98th percentile of 365 or 366 daily values: the eighth highest.
* Calm and missing hours carry no concentration and are flagged, not treated
  as valid zeros. A 24-hour average is the sum over the window divided by the
  larger of the count of valid hours and 18. An annual mean divides by the
  count of valid hours of that year.

Reads the unit run of the ``aermod`` step, the emission rates of the
inventory, the baseline statistics and the case in ``config/site.toml``.
Writes ``results/results_summary.csv``, ``controlling_conditions.csv``,
``no2_baseline_methods.csv``, ``completeness_consequence.csv`` and
``receptor_fields.csv``.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import reduce

import numpy as np

from . import aermod, config, inventory, met, units
from .report import count_word, load_text, rank_words
from .schema import ConfigError

TIER_3_NOTE = "the highest in-stack ratio of the sources, ozone by month and hour from the baseline station, baseline added after"


def governing_load() -> dict[str, int]:
    """Load (%) of one engine on test, by modelled pollutant."""
    return config.load("aermod")["loads"]["governing_percent"]


def emergency_loads() -> dict[str, list[int]]:
    """Loads (%) of the emergency bound, by modelled pollutant."""
    return config.load("aermod")["loads"]["emergency_percent"]


def arm2_coefficients() -> dict[str, list[float]]:
    """Coefficients of the sixth-order ARM2 curves by name, for NOx in ug/m3."""
    # BC NO2 guidance (July 2022), Table A-2, with the US EPA default curve beside them for the ARM2 figure.
    return config.load("no2")["arm2"]["coefficients"]


def arm2_bounds() -> tuple[float, float]:
    """The lowest and the highest NO2/NOx ratio of the BC ARM2 curves."""
    low, high = config.load("no2")["arm2"]["ratio_bounds"]
    return low, high


def arm2_category() -> str:
    """Name of the ARM2 curve for the setting of the baseline station."""
    return config.site()["baseline"]["station_category_for_arm2"]


def _min_valid_hours() -> int:
    """The least number of hours that a 24-hour average divides by."""
    return config.load("statistics")["daily"]["min_valid_hours"]


def arm2_ratio(nox_ug_m3, category: str | None = None):
    """NO2/NOx ratio of the BC ARM2 curve for a total NOx concentration in ug/m3.

    The polynomial is held between 0.9 and 0.2, as the guidance sets. It is a
    fit to monitoring data and has no meaning far beyond them: the urban curve
    first reaches 0.2 at 571 ug/m3 and then swings to 1.1 at 1,200 and below
    zero at 1,500. From the concentration where it first reaches the lower
    bound the ratio is therefore held at that bound. ``arm2_floor_from`` gives
    that concentration. ``category`` names the curve, by default that of the
    baseline station.
    """
    category = arm2_category() if category is None else category
    floor_from, (low, high) = arm2_floor_from(category), arm2_bounds()
    nox = np.asarray(nox_ug_m3, dtype=np.float64)
    # Evaluate the curve only up to the floor, then set every value from there on to the bound.
    ratio = np.polynomial.polynomial.polyval(np.minimum(nox, floor_from), arm2_coefficients()[category])
    ratio = np.where(nox >= floor_from, low, ratio)
    return np.clip(ratio, low, high)


def arm2_floor_from(category: str | None = None) -> float:
    """The NOx concentration (ug/m3) at which the ARM2 polynomial first reaches its lower bound.

    Found on the grid of ``arm2.floor_search_ug_m3`` in ``config/no2.toml``. A grid that ends before the
    curve gets there is an error, since the ratio would then follow the polynomial far beyond its data.
    """
    category, low = arm2_category() if category is None else category, arm2_bounds()[0]
    grid = np.arange(*config.load("no2")["arm2"]["floor_search_ug_m3"])                # start, stop, step
    below = np.nonzero(np.polynomial.polynomial.polyval(grid, arm2_coefficients()[category]) <= low)[0]
    if not len(below):
        raise ConfigError(f"arm2.floor_search_ug_m3 in config/no2.toml ends before the curve {category!r} falls to {low:g}, the lowest ratio")
    return float(grid[below[0]])


def no2_arm2(nox_ug_m3, category: str | None = None):
    """NO2 in ug/m3 from total NOx in ug/m3 by the BC ARM2 curve, in the input's float type."""
    nox = np.asarray(nox_ug_m3)
    return (nox * arm2_ratio(nox, category)).astype(nox.dtype if nox.dtype.kind == "f" else np.float64)


def no2_olm(nox_ug_m3, in_stack_no2_ug_m3, ozone_ppb):
    """NO2 in ug/m3 by the ozone-limiting method.

    NO2 = in-stack NO2 + the lesser of the ozone and the NO left to convert,
    with the total held at the equilibrium ratio times NOx. The equation is in
    mole terms. NOx is carried as NO2, so one ppb of ozone converts NO worth
    one ppb of NO2, which is 1.880 ug/m3.

    ``ozone_ppb`` has one value per hour. The other two arguments are arrays of
    hours by receptors. For one in-stack ratio the second argument is the
    ratio times the first.
    """
    nox = np.asarray(nox_ug_m3, dtype=np.float32)
    in_stack = np.asarray(in_stack_no2_ug_m3, dtype=np.float32)
    ozone = (np.asarray(ozone_ppb, dtype=np.float32) * np.float32(units.NO2_UG_M3_PER_PPB))[:, None]
    equilibrium = np.float32(config.load("no2")["olm"]["equilibrium_ratio"])   # NO2 guidance, section 3.2.1.3.1: the default equilibrium ratio
    return in_stack + np.minimum(ozone, np.maximum(equilibrium * nox - in_stack, 0.0))


# -------------------------------------------------------------------- time base

class Clock:
    """Calendar fields and validity flags for the hours of a unit run."""

    def __init__(self, dates: np.ndarray, met_tag: str | None = None, flags: np.ndarray | None = None):
        # AERMOD dates are YYMMDDHH, hour ending 1 to 24, local standard time.
        yy = dates // 1000000
        self.year = aermod.century() + yy
        self.month = dates // 10000 % 100
        self.day = dates // 100 % 100
        self.hour = dates % 100                       # hour ending, 1 to 24
        self.n = len(dates)
        if self.n % 24:
            raise ValueError("the run does not hold whole days")
        self.years = sorted(set(int(y) for y in self.year))
        # Weekday of each day (Monday is 0), repeated over its 24 hours.
        self.weekday = np.array([dt.date(int(y), int(m), int(d)).weekday()
                                 for y, m, d in zip(self.year[::24], self.month[::24], self.day[::24])]).repeat(24)

        met_tag = met.base_tag() if met_tag is None else met_tag
        # The surface file must hold the same hours in the same order (its year has four digits).
        sfc = met.read_sfc(met.finished_dir(met_tag) / f"{met_tag}.sfc")
        if len(sfc) != self.n or not all(np.array_equal(sfc[name].to_numpy(), mine) for name, mine in
                                         [("year", self.year), ("month", self.month), ("day", self.day), ("hour", self.hour)]):
            raise ValueError("model hours and meteorological hours do not line up")
        self.sfc = sfc
        if flags is None:
            self.calm, self.missing = sfc["calm"].to_numpy(), sfc["missing"].to_numpy()
        else:                                # AERMOD's own list of calm and missing hours
            self.calm, self.missing = flags[0], flags[1]
            self.flag_differences = int((self.calm != sfc["calm"].to_numpy()).sum()
                                        + (self.missing != sfc["missing"].to_numpy()).sum())
        self.valid = ~self.calm & ~self.missing

    def window(self, hours: list[int]) -> np.ndarray:
        """Hours of the day in which a source may run (hour-ending values)."""
        return np.isin(self.hour, hours)

    def first_weekday_of_month(self, weekday: int, hour: int) -> np.ndarray:
        """One hour on the first given weekday (Monday is 0) of every month."""
        return (self.weekday == weekday) & (self.day <= 7) & (self.hour == hour)


def scheduled_test_hours(clock: Clock, unit_id: str) -> np.ndarray:
    """The scheduled test hours of one generator: its hour on the first test weekday of each listed month."""
    sc = config.site()["scenarios"]
    return (clock.first_weekday_of_month(sc["scheduled_weekday"], sc["scheduled_hours"][unit_id])
            & np.isin(clock.month, sc["scheduled_months"]))


def _all_test_hours(clock: Clock) -> np.ndarray:
    """The scheduled test hours of every generator."""
    return np.any([scheduled_test_hours(clock, unit["id"]) for unit in config.site()["generator"]["unit"]], axis=0)


# -------------------------------------------------------------------- statistics

def p98_rank(days: int) -> int:
    """Which highest daily value is the annual 98th percentile of ``days`` daily values (8 for 351 to 366)."""
    return max(1, -(-days // config.load("statistics")["daily"]["p98_rank_step_days"]))


def daily_max(series: np.ndarray) -> np.ndarray:
    """Highest hour of each calendar day: (hours, receptors) to (days, receptors)."""
    return series.reshape(-1, 24, series.shape[1]).max(axis=1)


def nth_highest(values: np.ndarray, n: int) -> np.ndarray:
    """The n-th highest value along the first axis, per receptor."""
    return np.partition(values, values.shape[0] - n, axis=0)[values.shape[0] - n]


def design_value_98(series: np.ndarray, clock: Clock) -> tuple[np.ndarray, dict]:
    """Mean over the years of the annual 98th percentile daily maximum, per receptor.

    Returns the mean (one value per receptor) and the annual values by year.
    """
    dmax = daily_max(series)
    day_year = clock.year[::24]
    per_year = {}
    for year in clock.years:
        days = dmax[day_year == year]
        per_year[year] = nth_highest(days, p98_rank(len(days)))
    return np.mean([per_year[y] for y in clock.years], axis=0), per_year


def annual_means(series: np.ndarray, clock: Clock) -> dict:
    """Annual mean per receptor and year over the valid hours of that year."""
    out = {}
    for year in clock.years:
        rows = (clock.year == year)
        out[year] = series[rows & clock.valid].sum(axis=0, dtype=np.float64) / max(int((rows & clock.valid).sum()), 1)
    return out


def rolling_24h_max(series: np.ndarray, clock: Clock) -> np.ndarray:
    """Highest rolling 24-hour average per receptor, across midnight and year ends.

    Windows start once 24 hours are available. Each window is the sum of its
    hours over the larger of its valid-hour count and 18.
    """
    # Running sums of concentration and of valid hours give every 24-hour window by difference.
    valid = clock.valid.astype(np.float64)
    csum = np.cumsum(np.vstack([np.zeros((1, series.shape[1])), series.astype(np.float64)]), axis=0)
    vsum = np.concatenate([[0.0], np.cumsum(valid)])
    sums = csum[24:] - csum[:-24]
    counts = np.maximum(vsum[24:] - vsum[:-24], _min_valid_hours())
    return (sums / counts[:, None]).max(axis=0)


def daily_means(series: np.ndarray, clock: Clock) -> np.ndarray:
    """Calendar-day 24-hour averages with the same rule for calm and missing hours."""
    sums = series.reshape(-1, 24, series.shape[1]).sum(axis=1, dtype=np.float64)
    counts = np.maximum(clock.valid.reshape(-1, 24).sum(axis=1), _min_valid_hours())
    return sums / counts[:, None]


# --------------------------------------------------------------------- scenarios

def rates() -> dict:
    """Emission rates in g/s used by the scenarios: generator rates by refined load, and the boiler's."""
    boiler = inventory.boiler_case()
    return {"gen": {load: inventory.generator_case(load)["rates_g_per_s"] for load in aermod.refined_loads()},
            "boiler": boiler["rates_g_per_s"]}


def _engine_numbers() -> range:
    """The numbers of the generators, from 1. The test bound is the highest of them, so there has to be one."""
    count = len(config.site()["generator"]["unit"])
    if not count:
        raise ConfigError("generator.unit in config/site.toml lists no generator, and the test bound needs one")
    return range(1, count + 1)


def scenario_series(name: str, pollutant: str, unit: dict, clock: Clock, engine: int | None = None,
                    with_boiler: bool = True) -> np.ndarray:
    """Hourly concentration of one scenario at every receptor, in ug/m3.

    T-bound  one engine at its governing load in every hour of the test window. With ``engine``
             1 to 4 it is that engine. Without it, each hour and receptor takes the engine that
             gives the most there, which is the bound when any engine may be the one on test.
    T-sched  each engine for its one scheduled hour on the first given weekday of each scheduled month
    E-bound  four engines at one load in every hour. NOx at full load. PM takes the higher of
             full load and half load in each hour and at each receptor, since the half-load
             PM rate is the higher one.
    BOILER   the boiler alone, in every hour

    ``pollutant`` is "NOx" or "PM2.5". The loads of each scenario are in
    ``config/aermod.toml``.
    """
    site = config.site()
    sc = site["scenarios"]
    q = rates()
    load = governing_load()[pollutant]               # load of an engine on test, from the screening
    key = config.load("aermod")["pollutants"]["rate_from"][pollutant]                # inventory pollutant that gives the rate
    boiler_id = site["boiler"]["id"]
    numbers = range(1, len(site["generator"]["unit"]) + 1)
    chi = unit["chi"]
    n_hours, n_rec = chi[boiler_id].shape
    total = np.zeros((n_hours, n_rec), dtype=np.float32)
    if with_boiler or name == "BOILER":
        total += np.float32(q["boiler"][key]) * chi[boiler_id]
    if name == "T-bound":
        # Highest unit response of the engines in each hour and at each receptor, inside the window.
        mask = clock.window(sc["test_window_hours"]).astype(np.float32)
        worst = None
        for number in ([engine] if engine else _engine_numbers()):
            part = chi[aermod.source_id(number, load)]
            worst = np.array(part) if worst is None else np.maximum(worst, part)
        total += np.float32(q["gen"][load][key]) * worst * mask[:, None]
    elif name == "T-sched":
        for number, unit_cfg in enumerate(site["generator"]["unit"], start=1):
            rows = np.nonzero(scheduled_test_hours(clock, unit_cfg["id"]))[0]
            total[rows] += np.float32(q["gen"][load][key]) * chi[aermod.source_id(number, load)][rows]
    elif name == "E-bound":
        # The whole fleet at each emergency load; with more than one load the higher sum is kept.
        fleet = {}
        for case in emergency_loads()[pollutant]:
            fleet[case] = np.zeros((n_hours, n_rec), dtype=np.float32)
            for number in numbers:
                fleet[case] += np.float32(q["gen"][case][key]) * chi[aermod.source_id(number, case)]
        total += np.maximum.reduce(list(fleet.values()))
    elif name != "BOILER":
        raise ValueError(name)
    return total


# ----------------------------------------------------------------------- results

def _event(clock: Clock, hour_index: int) -> dict:
    """Date, hour and meteorology of one model hour."""
    row = clock.sfc.iloc[hour_index]
    return {"date": f"{int(row['year'])}-{int(row['month']):02d}-{int(row['day']):02d}", "hour_ending": int(row["hour"]),
            "wind_speed_m_s": float(row["wind_speed"]), "wind_direction_deg": float(row["wind_direction"]),
            "monin_obukhov_m": float(row["monin_obukhov"]),
            "mixing_height_m": float(max(row["zic"], row["zim"])), "temperature_k": float(row["temperature"])}


def _where(receptor_rows: list[dict], index: int, centre: list[float]) -> dict:
    """Position, kind and distance from the receptor centre (m) of one receptor."""
    r = receptor_rows[index]
    x, y = float(r["x_m"]), float(r["y_m"])
    return {"receptor": int(index), "x_m": x, "y_m": y, "kind": r["kind"],
            "distance_from_centre_m": round(float(np.hypot(x - centre[0], y - centre[1])), 1)}


def _design_events(series: np.ndarray, clock: Clock, receptor: int) -> list[dict]:
    """The annual 98th percentile daily maximum of each year at one receptor, with its hour and meteorology."""
    column = series[:, receptor].reshape(-1, 24)
    day_year = clock.year[::24]
    events = []
    for year in clock.years:
        days = np.nonzero(day_year == year)[0]
        dmax = column[days].max(axis=1)
        day = days[np.argsort(dmax)[-p98_rank(len(days))]]
        hour = int(day * 24 + column[day].argmax())          # 0-based index of the day's highest hour
        events.append({"year": year, "value_ug_m3": round(float(column[day].max()), 2), **_event(clock, hour),
                       "hour_index": hour})
    return events


def test_bound_no2(unit: dict, clock: Clock, category: str, **kwargs) -> np.ndarray:
    """Hourly NO2 of the test bound by ARM2: each engine's hour is converted, then the highest is kept."""
    return reduce(np.maximum, (no2_arm2(scenario_series("T-bound", "NOx", unit, clock, engine=engine, **kwargs), category)
                               for engine in _engine_numbers()))


def _short_months() -> list[tuple[int, int]]:
    """Year and month of the saved meteorology whose recovery is below the rule of ``config/meteorology.toml``."""
    rule = config.load("meteorology")["completeness"]
    return [(int(r["year"]), int(r["month"])) for r in config.read_csv(config.RESULTS / "met_completeness_monthly.csv")
            if min(float(r[k]) for k in rule["variables"]) < rule["threshold_pct"]]


def completeness_consequence(series: np.ndarray, clock: Clock, short: list[tuple[int, int]], scheduled: np.ndarray) -> list[dict]:
    """What the months below the recovery rule could change in the 1-hour statistic of the test bound.

    Each such month is replaced in turn by the same month of another modelled
    year, and the statistic is formed again. The replacement uses another
    year's weather, so it measures how much the result could move, not what
    the missing hours held. ``short`` lists the months and ``scheduled`` marks
    the test hours of the monthly schedule.
    """
    day_year, day_month = clock.year[::24], clock.month[::24]

    # The statistic as modelled, at its highest receptor, and the annual values behind it.
    dv, per_year = design_value_98(series, clock)
    top = int(np.argmax(dv))
    rows = [{"quantity": "statistic as modelled, highest receptor", "value": round(float(dv[top]), 2), "unit": "ug/m3"}]
    for year in clock.years:
        rank = p98_rank(int((day_year == year).sum()))
        rows.append({"quantity": f"{rank_words(rank)} daily maximum of {year} at that receptor",
                     "value": round(float(per_year[year][top]), 2), "unit": "ug/m3"})

    # Scheduled test hours that fall in calm or missing hours carry no concentration.
    rows.append({"quantity": "scheduled test hours in the period", "value": int(scheduled.sum()), "unit": "h"})
    rows.append({"quantity": "scheduled test hours that are calm or missing, so not modelled",
                 "value": int((scheduled & ~clock.valid).sum()), "unit": "h"})

    # Each short month: its lost hours, its share of the year's highest days, and the
    # statistic with the month replaced by the same month of each other year.
    dmax = daily_max(series)
    for year, month in short:
        in_month = (clock.year == year) & (clock.month == month)
        rows.append({"quantity": f"hours of {year}-{month:02d} that are calm or missing",
                     "value": f"{int((in_month & ~clock.valid).sum())} of {int(in_month.sum())}", "unit": "h"})
        rows.append({"quantity": f"scheduled test hours of {year}-{month:02d} that are calm or missing",
                     "value": f"{int((scheduled & in_month & ~clock.valid).sum())} of {int((scheduled & in_month).sum())}", "unit": "h"})
        days = np.nonzero(day_year == year)[0]
        rank = p98_rank(len(days))
        highest = days[np.argsort(dmax[days, top])[-rank:]]
        rows.append({"quantity": f"days of {year}-{month:02d} among the {count_word(rank)} highest days of {year} at that receptor",
                     "value": int((day_month[highest] == month).sum()), "unit": "days"})
        target = np.nonzero(in_month)[0]
        for other in [y for y in clock.years if y != year]:
            donor = np.nonzero((clock.year == other) & (clock.month == month))[0]
            n = min(len(donor), len(target))             # February of a leap year has one day more
            trial = series.copy()
            trial[target[:n]] = series[donor[:n]]
            rows.append({"quantity": f"statistic with {year}-{month:02d} replaced by the same month of {other}, highest receptor",
                         "value": round(float(design_value_98(trial, clock)[0].max()), 2), "unit": "ug/m3"})
            del trial
    return rows


# ---------------------------------------------------------- result tables of the scenarios

@dataclass(frozen=True)
class _Standard:
    """The objective that a statistic is compared with, and the baseline that is added to it, both in ug/m3."""

    objective: str
    value: float
    baseline: float


@dataclass(frozen=True)
class _Basis:
    """What the scenarios have in common: the hours, the receptors, the baseline and the settings of the methods."""

    clock: Clock
    receptors: list[dict]
    centre: list[float]                 # m, the point that distances are measured from
    standards: dict[str, _Standard]     # by the names in objectives_used of config/site.toml
    no2_by_hour: np.ndarray             # ug/m3, baseline NO2 of the hour of the day, for each model hour in one column
    ozone: np.ndarray                   # ppb, for each model hour
    category: str                       # curve of ARM2
    isr: np.float32                     # in-stack ratio of the combined plumes
    boiler_isr: np.float32              # in-stack ratio of the boiler alone


@dataclass
class _Tables:
    """Rows of the summary, the controlling events and the baseline methods, and the receptor fields by name."""

    summary: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    methods: list[dict] = field(default_factory=list)
    fields: dict[str, np.ndarray] = field(default_factory=dict)

    def add(self, other: _Tables) -> None:
        """Put the rows and fields of another part behind those that are here."""
        self.summary += other.summary
        self.events += other.events
        self.methods += other.methods
        self.fields |= other.fields


def _standards(site: dict, base: dict) -> dict[str, _Standard]:
    """The objective and the baseline of each kind of statistic."""
    value = {o["id"]: o["value_ug_m3"] for o in site["objectives"]}
    baseline = {"no2_1h": base["NO2"]["three_year_p98_daily_max_1h"], "no2_annual": base["NO2"]["annual_mean"],
                "pm25_24h_rolling": base["PM25"]["p98_daily_mean"], "pm25_24h_p98": base["PM25"]["p98_daily_mean"],
                "pm25_annual": base["PM25"]["annual_mean"]}
    used = site["objectives_used"]
    return {use: _Standard(used[use], value[used[use]], baseline[use]) for use in baseline}


def _basis(site: dict, clock: Clock, receptors: list[dict], base: dict, ozone_table: np.ndarray) -> _Basis:
    """Bring the case, the baseline statistics and the ozone by month and hour of the day to the model hours.

    The guidance sets one in-stack ratio for combined plumes, the highest of
    the sources.
    """
    ratios = site["generator"]["no2_in_stack_ratio"], site["boiler"]["no2_in_stack_ratio"]
    combine = {"max": max}[config.load("no2")["olm"]["combined_isr"]]
    return _Basis(clock=clock, receptors=receptors, centre=site["receptors"]["centre_m"], standards=_standards(site, base),
                  no2_by_hour=np.asarray(base["NO2"]["hour_of_day_p98"], dtype=np.float32)[clock.hour - 1][:, None],
                  ozone=ozone_table[clock.month - 1, clock.hour - 1], category=site["baseline"]["station_category_for_arm2"],
                  isr=np.float32(combine(ratios)), boiler_isr=np.float32(site["boiler"]["no2_in_stack_ratio"]))


def _summary_row(basis: _Basis, scenario: str, pollutant: str, statistic: str, method: str, values: np.ndarray,
                 use: str | None = None, note: str = "") -> dict:
    """The summary row of one statistic at the receptor where it is highest.

    ``use`` names the objective in ``objectives_used``. Without it the row is a
    diagnostic, with no baseline and no comparison.
    """
    index = int(np.argmax(values))
    value = float(values[index])
    standard = basis.standards[use] if use else None
    total = value + standard.baseline if standard else value
    return {"scenario": scenario, "pollutant": pollutant, "statistic": statistic, "method": method,
            "increment_ug_m3": round(value, 2), **_where(basis.receptors, index, basis.centre),
            "baseline_ug_m3": standard.baseline if standard else "",
            "total_ug_m3": round(total, 2) if standard else "",
            "objective_ug_m3": standard.value if standard else "", "objective": standard.objective if standard else "",
            "increment_pct_of_objective": round(units.PERCENT * value / standard.value, 1) if standard else "",
            "total_pct_of_objective": round(units.PERCENT * total / standard.value, 1) if standard else "",
            "note": note}


def _method_row(basis: _Basis, scenario: str, tier: str, hourly: np.ndarray, increment: float) -> dict:
    """Totals of one scenario and tier by the two baseline methods of the NO2 guidance for the 1-hour statistic.

    The fixed method adds the baseline's own 98th percentile to the modelled
    one, ``increment``. The hour-of-day method adds, to every modelled hour, the
    98th percentile of the baseline for that hour of the day, and then forms the
    statistic.
    """
    standard = basis.standards["no2_1h"]
    fixed = increment + standard.baseline
    refined = float(design_value_98(hourly + basis.no2_by_hour, basis.clock)[0].max())
    return {"scenario": scenario, "no2_method": tier, "total_fixed_baseline_ug_m3": round(fixed, 2),
            "total_hour_of_day_baseline_ug_m3": round(refined, 2), "objective_ug_m3": standard.value,
            "fixed_pct_of_objective": round(units.PERCENT * fixed / standard.value, 1),
            "hour_of_day_pct_of_objective": round(units.PERCENT * refined / standard.value, 1)}


def _no2_one_hour(basis: _Basis, scenario: str, nox: np.ndarray, arm2: Callable[[], np.ndarray], isr: np.float32,
                  notes: tuple[str, str, str], both_baselines: bool = True) -> tuple[_Tables, list[np.ndarray]]:
    """The 1-hour NO2 statistic of one scenario by the three tiers, and its value at every receptor for each tier.

    ``arm2`` makes the hourly NO2 of Tier 2. A converted series is released
    after its statistic, unless the caller keeps it. With ``both_baselines``
    False the rows of the two baseline methods are left out.
    """
    statistic = f"{len(basis.clock.years)}-year mean of annual 98th percentile daily 1-hour maximum"
    tiers: list[tuple[str, str, Callable[[], np.ndarray]]] = [
        ("Tier 1", "Tier 1, total conversion", lambda: nox),
        ("Tier 2", f"Tier 2, BC ARM2 {basis.category} curve", arm2),
        ("Tier 3", f"Tier 3, ozone-limiting method, in-stack ratio {float(isr):.3f}", lambda: no2_olm(nox, isr * nox, basis.ozone))]
    part, fields = _Tables(), []
    for (tier, method, convert), note in zip(tiers, notes, strict=True):
        hourly = convert()
        values = design_value_98(hourly, basis.clock)[0]
        part.summary.append(_summary_row(basis, scenario, "NO2", statistic, method, values, "no2_1h", note))
        if both_baselines:
            part.methods.append(_method_row(basis, scenario, tier, hourly, float(values.max())))
        fields.append(values)
        del hourly
    return part, fields


def _highest_year(means: dict) -> int:
    """The year whose annual mean is highest at any receptor, the first one when two are equal."""
    return max(means, key=lambda year: means[year].max())


def _annual_row(basis: _Basis, scenario: str, pollutant: str, method: str, means: dict, use: str, note: str) -> dict:
    """The summary row of the annual mean in its highest year."""
    year = _highest_year(means)
    return _summary_row(basis, scenario, pollutant, f"annual mean, highest year ({year})", method, means[year], use, note)


def _hour_event(basis: _Basis, scenario: str, quantity: str, nox: np.ndarray, hour: int, receptor: int) -> dict:
    """One hour at one receptor as a row of the controlling conditions."""
    return {"scenario": scenario, "quantity": quantity, **_where(basis.receptors, receptor, basis.centre),
            "year": int(basis.clock.year[hour]), "value_ug_m3": round(float(nox[hour, receptor]), 2), **_event(basis.clock, hour)}


def _engine_on_test(responses: list[np.ndarray], hour: int, receptor: int) -> int:
    """Number (1-based) of the engine with the highest unit response in one hour at one receptor."""
    return 1 + int(np.argmax([chi[hour, receptor] for chi in responses]))


def _test_bound_events(basis: _Basis, nox: np.ndarray, responses: list[np.ndarray], receptor: int, top: int) -> list[dict]:
    """The hours behind the test-bound statistic at its highest receptor, and the highest hour at ``top``, where the 1-hour maximum lies."""
    events = []
    for e in _design_events(nox, basis.clock, receptor):
        engine = _engine_on_test(responses, e.pop("hour_index"), receptor)
        rank = p98_rank(int((basis.clock.year[::24] == e["year"]).sum()))
        events.append({"scenario": "T-bound", "quantity": f"NOx, {rank_words(rank)} daily maximum, engine {engine} on test, boiler on",
                       **_where(basis.receptors, receptor, basis.centre), **e})
    hour = int(nox[:, top].argmax())
    quantity = f"NOx, highest hour, engine {_engine_on_test(responses, hour, top)} on test, boiler on"
    return [*events, _hour_event(basis, "T-bound", quantity, nox, hour, top)]


def _test_bound(basis: _Basis, nox: np.ndarray, arm2: Callable[[], np.ndarray], responses: list[np.ndarray]) -> _Tables:
    """Maintenance testing as a bound: any engine, any window hour, any day.

    The engines are combined hour by hour before any statistic is formed.
    Taking each engine's statistic first and then the highest would miss test
    days shared among different engines. ``responses`` holds the unit response
    of each engine at its load on test.
    """
    highest = nox.max(axis=0)
    part = _Tables(summary=[_summary_row(
        basis, "T-bound", "NOx", "highest 1-hour value (diagnostic)", "as NO2, total conversion", highest,
        note=f"one engine at {load_text(governing_load()['NOx'])} in any window hour, boiler on; "
             "each hour takes the engine that gives the most at the receptor")])
    notes = ("any engine may be the one on test", "each engine's hour converted on its total NOx, the highest kept, baseline added after", TIER_3_NOTE)
    no2, (tier_1, tier_2, tier_3) = _no2_one_hour(basis, "T-bound", nox, arm2, basis.isr, notes)
    part.add(no2)
    part.fields = {"tbound_nox_max_1h": highest, "tbound_no2_dv_total_conversion": tier_1, "tbound_no2_dv_arm2": tier_2,
                   "tbound_no2_dv_olm": tier_3}
    part.events = _test_bound_events(basis, nox, responses, int(np.argmax(tier_1)), int(np.argmax(highest)))
    return part


def _schedule(basis: _Basis, nox: np.ndarray, test_hours: int) -> _Tables:
    """Maintenance testing on the stated monthly schedule, with ``test_hours`` hours for each engine in a year."""
    part = _Tables(summary=[_summary_row(
        basis, "T-sched", "NOx", "highest 1-hour value (diagnostic)", "as NO2, total conversion", nox.max(axis=0),
        note=f"monthly schedule, {test_hours} hours per engine and year, boiler on")])
    converted = no2_arm2(nox, basis.category)
    no2, (tier_1, tier_2, _) = _no2_one_hour(basis, "T-sched", nox, lambda: converted, basis.isr, ("", "", TIER_3_NOTE))
    part.add(no2)
    total, by_curve = annual_means(nox, basis.clock), annual_means(converted, basis.clock)
    part.summary += [
        _annual_row(basis, "T-sched", "NO2", "Tier 1, total conversion", total, "no2_annual", "monthly schedule, boiler on in every hour"),
        _annual_row(basis, "T-sched", "NO2", f"Tier 2, BC ARM2 {basis.category} curve", by_curve, "no2_annual",
                    "conversion applied to each hour before averaging")]
    part.fields = {"tsched_no2_dv_total_conversion": tier_1, "tsched_no2_dv_arm2": tier_2,
                   "annual_no2_total_conversion": total[_highest_year(total)]}
    return part


def _emergency(basis: _Basis, nox: np.ndarray, engines: str) -> _Tables:
    """Emergency operation as a continuous bound. ``engines`` is the size of the fleet in words."""
    highest = nox.max(axis=0)
    row = _summary_row(basis, "E-bound", "NOx", "highest 1-hour value", "as NO2, total conversion", highest,
                       note=f"{engines} at {load_text(*emergency_loads()['NOx'])} in every hour, a continuous-operation bound")
    top = row["receptor"]
    event = _hour_event(basis, "E-bound", f"NOx, highest hour, {engines} and the boiler", nox, int(nox[:, top].argmax()), top)
    part = _Tables(summary=[row], events=[event])
    notes = ("bound only: an emergency does not run in every hour", "bound only", "bound only")
    no2, (tier_1, _, _) = _no2_one_hour(basis, "E-bound", nox, lambda: no2_arm2(nox, basis.category), basis.isr, notes, both_baselines=False)
    part.add(no2)
    part.fields = {"ebound_nox_max_1h": highest, "ebound_no2_dv_total_conversion": tier_1}
    return part


def _boiler_alone(basis: _Basis, nox: np.ndarray) -> _Tables:
    """The boiler alone, for scale, with its own in-stack ratio in Tier 3."""
    notes = ("for scale", "for scale", "for scale")
    return _no2_one_hour(basis, "Boiler alone", nox, lambda: no2_arm2(nox, basis.category), basis.boiler_isr, notes)[0]


def _particulate(basis: _Basis, scenario: str, pm: np.ndarray, note: str) -> _Tables:
    """PM2.5 of one scenario: rolling and calendar-day 24-hour averages and the annual mean."""
    clock, method = basis.clock, "primary combustion PM"
    rolling, daily, day_year = rolling_24h_max(pm, clock), daily_means(pm, clock), clock.year[::24]
    p98 = np.max([nth_highest(daily[day_year == y], p98_rank(int((day_year == y).sum()))) for y in clock.years], axis=0)
    return _Tables(
        summary=[_summary_row(basis, scenario, "PM2.5", "highest rolling 24-hour average", method, rolling, "pm25_24h_rolling", note),
                 _summary_row(basis, scenario, "PM2.5", "annual 98th percentile of the daily average, highest year", method, p98, "pm25_24h_p98", note),
                 _annual_row(basis, scenario, "PM2.5", method, annual_means(pm, clock), "pm25_annual", note)],
        fields={f"{scenario.lower().replace('-', '')}_pm25_rolling_24h": rolling})


def _nox_tables(basis: _Basis, unit: dict, site: dict, short: list[tuple[int, int]]) -> tuple[_Tables, list[dict]]:
    """The NOx and NO2 results of every scenario, and the rows on the months below the recovery rule.

    Each hourly array is deleted as soon as its statistics are formed, to keep
    the memory in use to a few arrays of hours by receptors.
    """
    clock = basis.clock
    nox = scenario_series("T-bound", "NOx", unit, clock)
    responses = [unit["chi"][aermod.source_id(number, governing_load()["NOx"])] for number in _engine_numbers()]
    tables = _test_bound(basis, nox, lambda: test_bound_no2(unit, clock, basis.category), responses)
    consequence = completeness_consequence(nox, clock, short, _all_test_hours(clock))
    del nox
    nox = scenario_series("T-sched", "NOx", unit, clock)
    tables.add(_schedule(basis, nox, len(site["scenarios"]["scheduled_months"])))      # one test hour in each listed month
    del nox
    nox = scenario_series("E-bound", "NOx", unit, clock)
    tables.add(_emergency(basis, nox, _fleet_words(site)))
    del nox
    tables.add(_boiler_alone(basis, scenario_series("BOILER", "NOx", unit, clock)))
    return tables, consequence


def _fleet_words(site: dict) -> str:
    """The number of generators in words, such as "four engines"."""
    return f"{count_word(len(site['generator']['unit']))} engines"


def _pm_tables(basis: _Basis, unit: dict, site: dict) -> _Tables:
    """The PM2.5 results of the monthly schedule and of the emergency bound."""
    tables = _Tables()
    for scenario, note in [
            ("T-sched", f"monthly schedule at {load_text(governing_load()['PM2.5'])}, the load with the highest PM rate, boiler on"),
            ("E-bound", f"{_fleet_words(site)} in every hour at {load_text(*emergency_loads()['PM2.5'])}, whichever gives more, "
                        "a continuous-operation bound")]:
        tables.add(_particulate(basis, scenario, scenario_series(scenario, "PM2.5", unit, basis.clock), note))
    return tables


def _field_rows(receptors: list[dict], fields: dict[str, np.ndarray]) -> list[dict]:
    """The rows of ``receptor_fields.csv``: each receptor with its value of every field."""
    return [{"x_m": float(r["x_m"]), "y_m": float(r["y_m"]), "kind": r["kind"],
             **{name: round(float(values[i]), 3) for name, values in fields.items()}} for i, r in enumerate(receptors)]


def _write_tables(tables: _Tables, consequence: list[dict], receptors: list[dict]) -> None:
    """Write the five result tables. The baseline-method table runs from the smallest case to the bound."""
    order = ["Boiler alone", "T-sched", "T-bound"]
    methods = sorted(tables.methods, key=lambda m: (order.index(m["scenario"]), m["no2_method"]))
    for name, rows in [("completeness_consequence.csv", consequence), ("results_summary.csv", tables.summary),
                       ("controlling_conditions.csv", tables.events), ("no2_baseline_methods.csv", methods),
                       ("receptor_fields.csv", _field_rows(receptors, tables.fields))]:
        config.write_csv(config.RESULTS / name, rows)


def _print_summary(summary: list[dict]) -> None:
    """Print one line for each summary row."""
    for row in summary:
        print(f"result: {row['scenario']:<12} {row['pollutant']:<6} {row['statistic'][:46]:<46} {row['method'][:28]:<28} "
              f"{row['increment_ug_m3']:>9} ug/m3 at {row['distance_from_centre_m']} m ({row['kind']})")


def build() -> dict:
    """Form every scenario statistic, and write the result tables and the receptor fields.

    Returns the summary rows and the controlling events.
    """
    from . import background
    site = config.site()
    unit = aermod.load_unit("unit")
    clock = Clock(unit["dates"], flags=unit["flags"])
    base = background.build()
    basis = _basis(site, clock, unit["receptors"], base, background.ozone_by_month_and_hour())
    tables, consequence = _nox_tables(basis, unit, site, _short_months())
    tables.add(_pm_tables(basis, unit, site))
    _write_tables(tables, consequence, unit["receptors"])
    _print_summary(tables.summary)
    return {"summary": tables.summary, "events": tables.events}
