"""Scenarios and objective statistics from the unit responses.

Hourly concentration from any set of sources is the sum of each source's unit
response times its emission rate in that hour:

    C(r, t) = sum over sources of q_s(t) * K_s(r, t)

The schedule is applied hour by hour before any statistic is formed, the NO2
conversion is applied once to the summed NOx of the hour, and each statistic
is formed at every receptor before the highest receptor is taken. Which
scenarios there are, what runs in each and what is calculated for it stand in
``[[scenarios.run]]`` of ``config/site.toml``.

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
from functools import partial, reduce

import numpy as np

from . import aermod, config, inventory, met, units
from .report import boiler_on, count_word, engines_text, load_text, rank_words
from .schema import ConfigError, field_column


def governing_load() -> dict[str, int]:
    """Load (%) of one engine on test, by modelled pollutant."""
    return config.load("aermod")["loads"]["governing_percent"]


def emergency_loads() -> dict[str, list[int]]:
    """Loads (%) of the fleet in an emergency, by modelled pollutant."""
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

    def period(self, start_date: str, start_hour: int, length_h: int) -> slice:
        """The model hours of a dated period, from a date such as "2022-01-10" and its first hour-ending value."""
        day = dt.date.fromisoformat(start_date)
        (first,) = np.nonzero((self.year == day.year) & (self.month == day.month) & (self.day == day.day) & (self.hour == start_hour))[0]
        return slice(int(first), int(first) + length_h)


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
    """Emission rates in g/s used by the scenarios: generator rates by refined load, and those of the boiler if the case has one."""
    found = {"gen": {load: inventory.generator_case(load)["rates_g_per_s"] for load in aermod.refined_loads()}}
    if inventory.has_boiler():
        found["boiler"] = inventory.boiler_case()["rates_g_per_s"]
    return found


def _engine_numbers() -> range:
    """The numbers of the generators, from 1. A scenario with engines needs at least one."""
    count = len(config.site()["generator"]["unit"])
    if not count:
        raise ConfigError("generator.unit in config/site.toml lists no generator, and a scenario with engines needs one")
    return range(1, count + 1)


def scenario_loads(scenario: dict, pollutant: str) -> list[int]:
    """Loads (%) of the engines of one scenario, by the key of ``[loads]`` in ``config/aermod.toml`` that it names."""
    return emergency_loads()[pollutant] if scenario["load"] == "emergency" else [governing_load()[pollutant]]


def _running_hours(scenario: dict, clock: Clock, number: int, window: list[int] | None) -> slice | np.ndarray:
    """The model hours in which the engine of one number runs or may be the one that runs, as an index of the hours.

    ``window`` takes the place of the test window of the case.
    """
    hours, case = scenario["hours"], config.site()
    if hours == "every":
        return slice(None)
    if hours == "window":
        return np.nonzero(clock.window(window or case["scenarios"]["test_window_hours"]))[0]
    if hours == "schedule":
        return np.nonzero(scheduled_test_hours(clock, case["generator"]["unit"][number - 1]["id"]))[0]
    return clock.period(**hours)


def _engine_series(scenario: dict, responses: dict[int, np.ndarray], hours: dict[int, slice | np.ndarray], rate: np.float32) -> np.ndarray:
    """Hourly concentration of the engines of one scenario at one load, in ug/m3.

    ``responses`` holds the unit response of each engine and ``hours`` its
    hours, both by its number. Engines that all run are added. With any one
    engine, each hour and receptor takes the engine that gives the most there,
    which is the bound when any of them may be the one that runs.
    """
    combine = np.maximum if scenario["engines"] == "one" else np.add
    series = np.zeros(next(iter(responses.values())).shape, dtype=np.float32)
    for number, chi in responses.items():
        rows = hours[number]
        series[rows] = combine(series[rows], rate * chi[rows])
    return series


def scenario_series(name: str, pollutant: str, unit: dict, clock: Clock, engine: int | None = None, with_boiler: bool = True,
                    load: int | None = None, window: list[int] | None = None) -> np.ndarray:
    """Hourly concentration of one scenario of ``config/site.toml`` at every receptor, in ug/m3.

    The boiler runs in every hour of each scenario, unless ``with_boiler`` is
    False or the case has none, and it is all there is when no engine runs.
    With several loads, each hour and receptor takes the load that gives the
    most. ``pollutant`` is "NOx" or "PM2.5". With ``engine`` only the engine of
    that number runs. ``load`` (%) takes the place of the governing load and
    ``window`` that of the test window.
    """
    scenario, chi = config.scenarios()[name], unit["chi"]
    key = config.load("aermod")["pollutants"]["rate_from"][pollutant]                # inventory pollutant that gives the rate
    total = np.zeros(next(iter(chi.values())).shape, dtype=np.float32)      # hours by receptors, the same for every source
    alone = scenario["engines"] == "none"
    if alone or (with_boiler and inventory.has_boiler()):
        total += np.float32(inventory.boiler_case()["rates_g_per_s"][key]) * chi[config.site()["boiler"]["id"]]
    if alone:
        return total
    numbers = [engine] if engine else _engine_numbers()
    hours = {number: _running_hours(scenario, clock, number, window) for number in numbers}
    fleet = []
    for percent in [load] if load and scenario["load"] == "governing" else scenario_loads(scenario, pollutant):
        responses = {number: chi[aermod.source_id(number, percent)] for number in numbers}
        fleet.append(_engine_series(scenario, responses, hours, np.float32(inventory.generator_case(percent)["rates_g_per_s"][key])))
    total += reduce(np.maximum, fleet)
    return total


def arm2_series(name: str, unit: dict, clock: Clock, category: str, **changes) -> np.ndarray:
    """Hourly NO2 of one scenario by ARM2, in ug/m3. The options are those of ``scenario_series`` other than ``engine``.

    With any one engine, the hour of each engine is converted and the highest
    is kept, since the curve falls in places and the highest NOx may give less.
    """
    engines = _engine_numbers() if config.scenarios()[name]["engines"] == "one" else [None]
    return reduce(np.maximum, (no2_arm2(scenario_series(name, "NOx", unit, clock, engine=engine, **changes), category) for engine in engines))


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


def _short_months() -> list[tuple[int, int]]:
    """Year and month of the saved meteorology whose recovery is below the rule of ``config/meteorology.toml``."""
    rule = config.load("meteorology")["completeness"]
    return [(int(r["year"]), int(r["month"])) for r in config.read_csv(config.RESULTS / "met_completeness_monthly.csv")
            if min(float(r[k]) for k in rule["variables"]) < rule["threshold_pct"]]


def completeness_consequence(series: np.ndarray, clock: Clock, short: list[tuple[int, int]], scheduled: np.ndarray) -> list[dict]:
    """What the months below the recovery rule could change in the 1-hour statistic of a scenario.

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


@dataclass
class _Tables:
    """Rows of the summary, the controlling events and the baseline methods, the receptor fields by name, and the rows on the short months."""

    summary: list[dict] = field(default_factory=list)
    events: list[dict] = field(default_factory=list)
    methods: list[dict] = field(default_factory=list)
    fields: dict[str, np.ndarray] = field(default_factory=dict)
    completeness: list[dict] = field(default_factory=list)

    def add(self, other: _Tables) -> None:
        """Put the rows and fields of another part behind those that are here."""
        self.summary += other.summary
        self.events += other.events
        self.methods += other.methods
        self.completeness += other.completeness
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
    combine = {"max": max}[config.load("no2")["olm"]["combined_isr"]]
    return _Basis(clock=clock, receptors=receptors, centre=site["receptors"]["centre_m"], standards=_standards(site, base),
                  no2_by_hour=np.asarray(base["NO2"]["hour_of_day_p98"], dtype=np.float32)[clock.hour - 1][:, None],
                  ozone=ozone_table[clock.month - 1, clock.hour - 1], category=site["baseline"]["station_category_for_arm2"],
                  isr=np.float32(combine(inventory.in_stack_ratios())))


def _fleet_words() -> str:
    """The number of generators in words, such as "four engines"."""
    return engines_text(len(config.site()["generator"]["unit"]))


def _note(scenario: dict, row: str, pollutant: str = "NOx") -> str:
    """The note of one scenario for one kind of row, with its fields filled in. It is empty when the scenario gives none."""
    words = {"engines": _fleet_words(), "boiler": boiler_on(), "test_hours": len(config.site()["scenarios"]["scheduled_months"]),
             "boiler_always": f"{boiler_on()} in every hour" if inventory.has_boiler() else ""}
    if scenario["engines"] != "none":
        words["load"] = load_text(*scenario_loads(scenario, pollutant))
    return scenario.get("notes", {}).get(row, "").format(**words)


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


def _highest_hour_row(basis: _Basis, scenario: dict, highest: np.ndarray) -> dict:
    """The summary row of the highest hour of NOx. It is a diagnostic, except for hours without a limit, where it is the bound itself."""
    statistic = "highest 1-hour value" + ("" if scenario["hours"] == "every" else " (diagnostic)")
    return _summary_row(basis, scenario["id"], "NOx", statistic, "as NO2, total conversion", highest, note=_note(scenario, "nox_1h"))


def _no2_one_hour(basis: _Basis, scenario: dict, nox: np.ndarray, arm2: Callable[[], np.ndarray]) -> _Tables:
    """The 1-hour NO2 statistic of one scenario by the three tiers, with its value at every receptor for each tier.

    ``arm2`` makes the hourly NO2 of Tier 2. A converted series is released
    after its statistic. The boiler alone keeps its own in-stack ratio in
    Tier 3, and every other scenario has that of the combined plumes.
    """
    isr = np.float32(config.site()["boiler"]["no2_in_stack_ratio"]) if scenario["engines"] == "none" else basis.isr
    statistic = f"{len(basis.clock.years)}-year mean of annual 98th percentile daily 1-hour maximum"
    tiers: list[tuple[str, str, str, Callable[[], np.ndarray]]] = [
        ("Tier 1", "Tier 1, total conversion", "no2_dv_total_conversion", lambda: nox),
        ("Tier 2", f"Tier 2, BC ARM2 {basis.category} curve", "no2_dv_arm2", arm2),
        ("Tier 3", f"Tier 3, ozone-limiting method, in-stack ratio {float(isr):.3f}", "no2_dv_olm",
         lambda: no2_olm(nox, isr * nox, basis.ozone))]
    part = _Tables()
    for number, (tier, method, column, convert) in enumerate(tiers, start=1):
        hourly = convert()
        values = design_value_98(hourly, basis.clock)[0]
        part.summary.append(_summary_row(basis, scenario["id"], "NO2", statistic, method, values, "no2_1h", _note(scenario, f"no2_1h_tier_{number}")))
        if "baseline_methods" in scenario["results"]:
            part.methods.append(_method_row(basis, scenario["id"], tier, hourly, float(values.max())))
        part.fields[column] = values
        del hourly
    return part


def _highest_year(means: dict) -> int:
    """The year whose annual mean is highest at any receptor, the first one when two are equal."""
    return max(means, key=lambda year: means[year].max())


def _annual_row(basis: _Basis, scenario: str, pollutant: str, method: str, means: dict, use: str, note: str) -> dict:
    """The summary row of the annual mean in its highest year."""
    year = _highest_year(means)
    return _summary_row(basis, scenario, pollutant, f"annual mean, highest year ({year})", method, means[year], use, note)


def _no2_annual(basis: _Basis, scenario: dict, nox: np.ndarray, arm2: Callable[[], np.ndarray]) -> _Tables:
    """The annual mean of NO2 of one scenario by total conversion and by ARM2, with the first one at every receptor."""
    total, by_curve = annual_means(nox, basis.clock), annual_means(arm2(), basis.clock)
    rows = [_annual_row(basis, scenario["id"], "NO2", method, means, "no2_annual", _note(scenario, f"no2_annual_tier_{number}"))
            for number, (method, means) in enumerate([("Tier 1, total conversion", total), (f"Tier 2, BC ARM2 {basis.category} curve", by_curve)], start=1)]
    return _Tables(summary=rows, fields={"annual_no2_total_conversion": total[_highest_year(total)]})


def _hour_event(basis: _Basis, scenario: str, quantity: str, nox: np.ndarray, hour: int, receptor: int) -> dict:
    """One hour at one receptor as a row of the controlling conditions."""
    return {"scenario": scenario, "quantity": quantity, **_where(basis.receptors, receptor, basis.centre),
            "year": int(basis.clock.year[hour]), "value_ug_m3": round(float(nox[hour, receptor]), 2), **_event(basis.clock, hour)}


def _engine_on_test(responses: list[np.ndarray], hour: int, receptor: int) -> int:
    """Number (1-based) of the engine with the highest unit response in one hour at one receptor."""
    return 1 + int(np.argmax([chi[hour, receptor] for chi in responses]))


def _runs_in(rows: slice | np.ndarray, hour: int, n_hours: int) -> bool:
    """Whether an hour is among those of an index of the model hours."""
    return hour in (range(*rows.indices(n_hours)) if isinstance(rows, slice) else rows)


def _running(scenario: dict, clock: Clock, responses: list[np.ndarray], hour: int, receptor: int) -> str:
    """What runs in one hour of a scenario, in words. Of any one engine it is the one that gives the most at the receptor."""
    numbers = [] if scenario["engines"] == "none" else [
        number for number in _engine_numbers() if _runs_in(_running_hours(scenario, clock, number, None), hour, clock.n)]
    if not numbers:
        return "the boiler" if inventory.has_boiler() else "no engine"
    if scenario["engines"] == "one":
        return f"engine {_engine_on_test(responses, hour, receptor)} on test{boiler_on()}"
    engines = f"engine {numbers[0]}" if len(numbers) == 1 < len(_engine_numbers()) else engines_text(len(numbers))
    return f"{engines} and the boiler" if inventory.has_boiler() else engines


def _controlling_hours(basis: _Basis, scenario: dict, nox: np.ndarray, responses: list[np.ndarray]) -> list[dict]:
    """The hours behind the results of one scenario, as rows of the controlling conditions.

    They are the hour of each year behind the 1-hour statistic by total
    conversion, at its highest receptor, and the highest hour of NOx, at the
    receptor where it lies. ``responses`` holds the unit response of each
    engine at its load.
    """
    events = []
    if "design_hours" in scenario["results"]:
        receptor = int(np.argmax(design_value_98(nox, basis.clock)[0]))
        for e in _design_events(nox, basis.clock, receptor):
            running = _running(scenario, basis.clock, responses, e.pop("hour_index"), receptor)
            rank = p98_rank(int((basis.clock.year[::24] == e["year"]).sum()))
            events.append({"scenario": scenario["id"], "quantity": f"NOx, {rank_words(rank)} daily maximum, {running}",
                           **_where(basis.receptors, receptor, basis.centre), **e})
    if "highest_hour" in scenario["results"]:
        top = int(np.argmax(nox.max(axis=0)))
        hour = int(nox[:, top].argmax())
        events.append(_hour_event(basis, scenario["id"], f"NOx, highest hour, {_running(scenario, basis.clock, responses, hour, top)}", nox, hour, top))
    return events


def _saved_fields(scenario: dict, fields: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Those of the given values at every receptor that the scenario saves, by their column."""
    return {field_column(scenario["id"], name): fields[name] for name in scenario.get("fields", []) if name in fields}


def _nox_results(basis: _Basis, scenario: dict, nox: np.ndarray, arm2: Callable[[], np.ndarray], responses: list[np.ndarray]) -> _Tables:
    """The NOx and NO2 results that one scenario lists, from its hourly NOx.

    Any one engine is chosen hour by hour before a statistic is formed.
    Taking the statistic of each engine first and then the highest would miss
    test days shared among different engines.
    """
    highest = nox.max(axis=0)
    part = _Tables(fields={"nox_max_1h": highest}, events=_controlling_hours(basis, scenario, nox, responses))
    if "nox_1h" in scenario["results"]:
        part.summary.append(_highest_hour_row(basis, scenario, highest))
    if "no2_1h" in scenario["results"]:
        part.add(_no2_one_hour(basis, scenario, nox, arm2))
    if "no2_annual" in scenario["results"]:
        part.add(_no2_annual(basis, scenario, nox, arm2))
    part.fields = _saved_fields(scenario, part.fields)
    return part


def _particulate(basis: _Basis, scenario: dict, pm: np.ndarray) -> _Tables:
    """PM2.5 of one scenario: rolling and calendar-day 24-hour averages and the annual mean."""
    clock, name, method, note = basis.clock, scenario["id"], "primary combustion PM", _note(scenario, "pm25", "PM2.5")
    rolling, daily, day_year = rolling_24h_max(pm, clock), daily_means(pm, clock), clock.year[::24]
    p98 = np.max([nth_highest(daily[day_year == y], p98_rank(int((day_year == y).sum()))) for y in clock.years], axis=0)
    return _Tables(
        summary=[_summary_row(basis, name, "PM2.5", "highest rolling 24-hour average", method, rolling, "pm25_24h_rolling", note),
                 _summary_row(basis, name, "PM2.5", "annual 98th percentile of the daily average, highest year", method, p98, "pm25_24h_p98", note),
                 _annual_row(basis, name, "PM2.5", method, annual_means(pm, clock), "pm25_annual", note)],
        fields=_saved_fields(scenario, {"pm25_rolling_24h": rolling}))


def _nox_table(basis: _Basis, scenario: dict, unit: dict, short: list[tuple[int, int]]) -> _Tables:
    """The NOx and NO2 results of one scenario from the unit responses, with the rows on the ``short`` months if it lists them."""
    clock, name = basis.clock, scenario["id"]
    nox = scenario_series(name, "NOx", unit, clock)
    arm2, responses = partial(no2_arm2, nox, basis.category), []
    if scenario["engines"] == "one":
        (load,) = scenario_loads(scenario, "NOx")
        arm2 = partial(arm2_series, name, unit, clock, basis.category)
        responses = [unit["chi"][aermod.source_id(number, load)] for number in _engine_numbers()]
    part = _nox_results(basis, scenario, nox, arm2, responses)
    if "completeness" in scenario["results"]:
        part.completeness = completeness_consequence(nox, clock, short, _all_test_hours(clock))
    return part


def _tables(basis: _Basis, unit: dict, short: list[tuple[int, int]]) -> _Tables:
    """The results of every scenario, the ones on NOx and NO2 before the ones on PM2.5.

    One scenario is worked out after the other, so that the memory in use
    stays at a few arrays of hours by receptors.
    """
    tables = _Tables()
    for scenario in config.scenarios().values():
        if set(scenario["results"]) != {"pm25"}:
            tables.add(_nox_table(basis, scenario, unit, short))
    for name, scenario in config.scenarios().items():
        if "pm25" in scenario["results"]:
            tables.add(_particulate(basis, scenario, scenario_series(name, "PM2.5", unit, basis.clock)))
    return tables


def _field_rows(receptors: list[dict], fields: dict[str, np.ndarray]) -> list[dict]:
    """The rows of ``receptor_fields.csv``: each receptor with its value of every field. Without a field there is no row."""
    return [] if not fields else [{"x_m": float(r["x_m"]), "y_m": float(r["y_m"]), "kind": r["kind"],
             **{name: round(float(values[i]), 3) for name, values in fields.items()}} for i, r in enumerate(receptors)]


def _write_tables(tables: _Tables, receptors: list[dict]) -> None:
    """Write the result tables. The baseline-method table has the scenarios in the order of ``row_order``.

    A table for which no scenario has a row is not written, and one of an
    earlier configuration is removed, so that no page can show it.
    """
    order = config.site()["scenarios"]["row_order"]
    methods = sorted(tables.methods, key=lambda m: (order.index(m["scenario"]), m["no2_method"]))
    for name, rows in [("completeness_consequence.csv", tables.completeness), ("results_summary.csv", tables.summary),
                       ("controlling_conditions.csv", tables.events), ("no2_baseline_methods.csv", methods),
                       ("receptor_fields.csv", _field_rows(receptors, tables.fields))]:
        if rows:
            config.write_csv(config.RESULTS / name, rows)
        else:
            (config.RESULTS / name).unlink(missing_ok=True)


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
    unit = aermod.load_unit("unit")
    clock = Clock(unit["dates"], flags=unit["flags"])
    base = background.build()
    basis = _basis(config.site(), clock, unit["receptors"], base, background.ozone_by_month_and_hour())
    tables = _tables(basis, unit, _short_months())
    _write_tables(tables, unit["receptors"])
    _print_summary(tables.summary)
    return {"summary": tables.summary, "events": tables.events}
