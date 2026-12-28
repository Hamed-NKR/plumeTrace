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
from functools import reduce

import numpy as np

from . import aermod, config, inventory, met, units
from .report import count_word, load_text, rank_words
from .schema import ConfigError

NO2 = config.load("no2")
_SITE = config.site()

# BC NO2 guidance (July 2022), Table A-2: sixth-order ARM2 curves, NOx in ug/m3,
# with the US EPA default curve beside them for the ARM2 figure.
ARM2_COEFFICIENTS = dict(NO2["arm2"]["coefficients"])
ARM2_MIN, ARM2_MAX = NO2["arm2"]["ratio_bounds"]
ARM2_CATEGORY = _SITE["baseline"]["station_category_for_arm2"]    # curve of the baseline station's setting
FLOOR_SEARCH_UG_M3 = NO2["arm2"]["floor_search_ug_m3"]             # start, stop, step

OLM_EQUILIBRIUM = NO2["olm"]["equilibrium_ratio"]       # NO2 guidance, section 3.2.1.3.1: the default equilibrium ratio
MIN_VALID_HOURS = config.load("statistics")["daily"]["min_valid_hours"]
P98_RANK_STEP_DAYS = config.load("statistics")["daily"]["p98_rank_step_days"]

# Loads and inventory pollutants by modelled pollutant (config/aermod.toml).
GOVERNING_LOAD = aermod.SETTINGS["loads"]["governing_percent"]
EMERGENCY_LOADS = aermod.SETTINGS["loads"]["emergency_percent"]
RATE_FROM = aermod.SETTINGS["pollutants"]["rate_from"]


def arm2_ratio(nox_ug_m3, category: str = ARM2_CATEGORY):
    """NO2/NOx ratio of the BC ARM2 curve for a total NOx concentration in ug/m3.

    The polynomial is held between 0.9 and 0.2, as the guidance sets. It is a
    fit to monitoring data and has no meaning far beyond them: the urban curve
    first reaches 0.2 at 571 ug/m3 and then swings to 1.1 at 1,200 and below
    zero at 1,500. From the concentration where it first reaches the lower
    bound the ratio is therefore held at that bound. ``arm2_floor_from`` gives
    that concentration.
    """
    coefficients = ARM2_COEFFICIENTS[category]
    floor_from = arm2_floor_from(category)
    nox = np.asarray(nox_ug_m3, dtype=np.float64)
    # Evaluate the curve only up to the floor, then set every value from there on to the bound.
    ratio = np.polynomial.polynomial.polyval(np.minimum(nox, floor_from), coefficients)
    ratio = np.where(nox >= floor_from, ARM2_MIN, ratio)
    return np.clip(ratio, ARM2_MIN, ARM2_MAX)


def arm2_floor_from(category: str = ARM2_CATEGORY) -> float:
    """The NOx concentration (ug/m3) at which the ARM2 polynomial first reaches its lower bound.

    Found on the grid of ``arm2.floor_search_ug_m3`` in ``config/no2.toml``. A grid that ends before the
    curve gets there is an error, since the ratio would then follow the polynomial far beyond its data.
    """
    grid = np.arange(*FLOOR_SEARCH_UG_M3)
    below = np.nonzero(np.polynomial.polynomial.polyval(grid, ARM2_COEFFICIENTS[category]) <= ARM2_MIN)[0]
    if not len(below):
        raise ConfigError(f"arm2.floor_search_ug_m3 in config/no2.toml ends before the curve {category!r} falls to {ARM2_MIN:g}, the lowest ratio")
    return float(grid[below[0]])


def no2_arm2(nox_ug_m3, category: str = ARM2_CATEGORY):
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
    return in_stack + np.minimum(ozone, np.maximum(np.float32(OLM_EQUILIBRIUM) * nox - in_stack, 0.0))


# -------------------------------------------------------------------- time base

class Clock:
    """Calendar fields and validity flags for the hours of a unit run."""

    def __init__(self, dates: np.ndarray, met_tag: str = aermod.MET_TAG, flags: np.ndarray | None = None):
        # AERMOD dates are YYMMDDHH, hour ending 1 to 24, local standard time.
        yy = dates // 1000000
        self.year = aermod.CENTURY + yy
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


# -------------------------------------------------------------------- statistics

def p98_rank(days: int) -> int:
    """Which highest daily value is the annual 98th percentile of ``days`` daily values (8 for 351 to 366)."""
    return max(1, -(-days // P98_RANK_STEP_DAYS))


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
    counts = np.maximum(vsum[24:] - vsum[:-24], MIN_VALID_HOURS)
    return (sums / counts[:, None]).max(axis=0)


def daily_means(series: np.ndarray, clock: Clock) -> np.ndarray:
    """Calendar-day 24-hour averages with the same rule for calm and missing hours."""
    sums = series.reshape(-1, 24, series.shape[1]).sum(axis=1, dtype=np.float64)
    counts = np.maximum(clock.valid.reshape(-1, 24).sum(axis=1), MIN_VALID_HOURS)
    return sums / counts[:, None]


# --------------------------------------------------------------------- scenarios

def rates() -> dict:
    """Emission rates in g/s used by the scenarios: generator rates by refined load, and the boiler's."""
    boiler = inventory.boiler_case()
    return {"gen": {load: inventory.generator_case(load)["rates_g_per_s"] for load in aermod.REFINED_LOADS},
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
    load = GOVERNING_LOAD[pollutant]                 # load of an engine on test, from the screening
    key = RATE_FROM[pollutant]                       # inventory pollutant that gives the rate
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
        for case in EMERGENCY_LOADS[pollutant]:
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


def _where(receptor_rows: list[dict], index: int) -> dict:
    """Position, kind and distance from the receptor centre (m) of one receptor."""
    r = receptor_rows[index]
    centre = config.site()["receptors"]["centre_m"]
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


def completeness_consequence(series: np.ndarray, clock: Clock) -> list[dict]:
    """What the months below the recovery rule could change in the 1-hour statistic of the test bound.

    Each such month is replaced in turn by the same month of another modelled
    year, and the statistic is formed again. The replacement uses another
    year's weather, so it measures how much the result could move, not what
    the missing hours held.
    """
    site = config.site()
    rule = config.load("meteorology")["completeness"]
    short = [(int(r["year"]), int(r["month"])) for r in config.read_csv(config.RESULTS / "met_completeness_monthly.csv")
             if min(float(r[k]) for k in rule["variables"]) < rule["threshold_pct"]]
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
    scheduled = np.zeros(clock.n, dtype=bool)
    for unit_cfg in site["generator"]["unit"]:
        scheduled |= scheduled_test_hours(clock, unit_cfg["id"])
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


def build() -> dict:
    """Form every scenario statistic, and write the result tables and the receptor fields.

    Returns the summary rows and the controlling events. Large hourly arrays
    are deleted as soon as their statistics are formed, to keep the memory in
    use to a few arrays of hours by receptors.
    """
    from . import background
    site = config.site()
    category = site["baseline"]["station_category_for_arm2"]
    unit = aermod.load_unit("unit")
    clock = Clock(unit["dates"], flags=unit["flags"])
    rows = unit["receptors"]
    base = background.build()
    objectives = {o["id"]: o for o in site["objectives"]}
    used = site["objectives_used"]
    fields = {"x_m": [float(r["x_m"]) for r in rows], "y_m": [float(r["y_m"]) for r in rows], "kind": [r["kind"] for r in rows]}
    summary, events = [], []

    # Wording of the rows, taken from the case so that it follows the configuration.
    n_engines = len(site["generator"]["unit"])
    engines = f"{count_word(n_engines)} engines"
    nox_load, pm_load = GOVERNING_LOAD["NOx"], GOVERNING_LOAD["PM2.5"]
    stat_1h = f"{len(clock.years)}-year mean of annual 98th percentile daily 1-hour maximum"
    tier2 = f"Tier 2, BC ARM2 {category} curve"

    def add(scenario, pollutant, statistic, method, field, objective_id, baseline, note=""):
        """One summary row at the receptor where ``field`` is highest; returns that receptor's index."""
        index = int(np.argmax(field))
        value = float(field[index])
        obj = objectives[objective_id]["value_ug_m3"] if objective_id else None
        summary.append({
            "scenario": scenario, "pollutant": pollutant, "statistic": statistic, "method": method,
            "increment_ug_m3": round(value, 2), **_where(rows, index),
            "baseline_ug_m3": baseline if baseline is not None else "",
            "total_ug_m3": round(value + baseline, 2) if baseline is not None else "",
            "objective_ug_m3": obj if obj else "", "objective": objective_id or "",
            "increment_pct_of_objective": round(units.PERCENT * value / obj, 1) if obj else "",
            "total_pct_of_objective": round(units.PERCENT * (value + baseline) / obj, 1) if obj and baseline is not None else "",
            "note": note})
        return index

    no2_base_1h = base["NO2"]["three_year_p98_daily_max_1h"]
    no2_base_annual = base["NO2"]["annual_mean"]

    # The two baseline methods of the NO2 guidance for the 1-hour statistic. The fixed method adds the
    # baseline's own 98th percentile to the modelled one. The hour-of-day method adds, to every modelled
    # hour, the 98th percentile of the baseline for that hour of the day, and then forms the statistic.
    by_hour = np.asarray(base["NO2"]["hour_of_day_p98"], dtype=np.float32)[clock.hour - 1][:, None]

    # Tier 3, the ozone-limiting method. One in-stack ratio for combined plumes, the highest of the sources,
    # as the guidance sets. Ozone by month and hour of the day from the baseline station.
    ozone = background.ozone_by_month_and_hour()[clock.month - 1, clock.hour - 1]
    isr_boiler = np.float32(site["boiler"]["no2_in_stack_ratio"])
    combine = {"max": max}[NO2["olm"]["combined_isr"]]
    isr = np.float32(combine(site["generator"]["no2_in_stack_ratio"], site["boiler"]["no2_in_stack_ratio"]))
    tier3 = f"Tier 3, ozone-limiting method, in-stack ratio {float(isr):.3f}"
    tier3_note = "the highest in-stack ratio of the sources, ozone by month and hour from the baseline station, baseline added after"
    methods = []
    no2_1h_id = used["no2_1h"]
    no2_1h_objective = objectives[no2_1h_id]["value_ug_m3"]

    def both(scenario: str, tier: str, hourly: np.ndarray) -> None:
        """Totals of one scenario and tier by the fixed and the hour-of-day baseline methods."""
        fixed = float(design_value_98(hourly, clock)[0].max()) + no2_base_1h
        refined = float(design_value_98(hourly + by_hour, clock)[0].max())
        methods.append({"scenario": scenario, "no2_method": tier, "total_fixed_baseline_ug_m3": round(fixed, 2),
                        "total_hour_of_day_baseline_ug_m3": round(refined, 2), "objective_ug_m3": no2_1h_objective,
                        "fixed_pct_of_objective": round(units.PERCENT * fixed / no2_1h_objective, 1),
                        "hour_of_day_pct_of_objective": round(units.PERCENT * refined / no2_1h_objective, 1)})

    # NOx and NO2, one hour: maintenance testing as a bound (any engine, any window hour, any day).
    # The engines are combined hour by hour before any statistic is formed. Taking each engine's
    # statistic first and then the highest would miss test days shared among different engines.
    def engine_at(hour: int, receptor: int) -> int:
        """Number (1-based) of the engine with the highest unit response in one hour at one receptor."""
        return 1 + int(np.argmax([unit["chi"][aermod.source_id(n, nox_load)][hour, receptor]
                                  for n in range(1, n_engines + 1)]))

    series = scenario_series("T-bound", "NOx", unit, clock)
    t_max = series.max(axis=0)
    t_dv1, _ = design_value_98(series, clock)
    converted = test_bound_no2(unit, clock, category)
    t_dv2, _ = design_value_98(converted, clock)
    both("T-bound", "Tier 1", series)
    both("T-bound", "Tier 2", converted)
    del converted
    limited = no2_olm(series, isr * series, ozone)
    t_dv3, _ = design_value_98(limited, clock)
    both("T-bound", "Tier 3", limited)
    del limited
    fields["tbound_nox_max_1h"] = t_max
    fields["tbound_no2_dv_total_conversion"] = t_dv1
    fields["tbound_no2_dv_arm2"] = t_dv2
    add("T-bound", "NOx", "highest 1-hour value (diagnostic)", "as NO2, total conversion", t_max, None, None,
        f"one engine at {load_text(nox_load)} in any window hour, boiler on; each hour takes the engine that gives the most at the receptor")
    idx = add("T-bound", "NO2", stat_1h, "Tier 1, total conversion", t_dv1, no2_1h_id, no2_base_1h, "any engine may be the one on test")
    add("T-bound", "NO2", stat_1h, tier2, t_dv2, no2_1h_id, no2_base_1h,
        "each engine's hour converted on its total NOx, the highest kept, baseline added after")
    add("T-bound", "NO2", stat_1h, tier3, t_dv3, no2_1h_id, no2_base_1h, tier3_note)
    fields["tbound_no2_dv_olm"] = t_dv3

    # The hours behind the test-bound statistic at its highest receptor, and the single highest hour.
    for e in _design_events(series, clock, idx):
        h = e.pop("hour_index")
        rank = p98_rank(int((clock.year[::24] == e["year"]).sum()))
        events.append({"scenario": "T-bound",
                       "quantity": f"NOx, {rank_words(rank)} daily maximum, engine {engine_at(h, idx)} on test, boiler on",
                       **_where(rows, idx), **e})
    top = int(np.argmax(t_max))
    h = int(series[:, top].argmax())
    events.append({"scenario": "T-bound", "quantity": f"NOx, highest hour, engine {engine_at(h, top)} on test, boiler on", **_where(rows, top),
                   "year": int(clock.year[h]), "value_ug_m3": round(float(series[h, top]), 2), **_event(clock, h)})
    config.write_csv(config.RESULTS / "completeness_consequence.csv", completeness_consequence(series, clock))
    del series

    # The same engines on the stated monthly schedule.
    test_hours = len(site["scenarios"]["scheduled_months"])     # one test hour per engine in each listed month
    series = scenario_series("T-sched", "NOx", unit, clock)
    dv1, _ = design_value_98(series, clock)
    no2 = no2_arm2(series, category)
    dv2, _ = design_value_98(no2, clock)
    fields["tsched_no2_dv_total_conversion"] = dv1
    fields["tsched_no2_dv_arm2"] = dv2
    add("T-sched", "NOx", "highest 1-hour value (diagnostic)", "as NO2, total conversion", series.max(axis=0), None, None,
        f"monthly schedule, {test_hours} hours per engine and year, boiler on")
    add("T-sched", "NO2", stat_1h, "Tier 1, total conversion", dv1, no2_1h_id, no2_base_1h)
    add("T-sched", "NO2", stat_1h, tier2, dv2, no2_1h_id, no2_base_1h)
    both("T-sched", "Tier 1", series)
    both("T-sched", "Tier 2", no2)
    limited = no2_olm(series, isr * series, ozone)
    add("T-sched", "NO2", stat_1h, tier3, design_value_98(limited, clock)[0], no2_1h_id, no2_base_1h, tier3_note)
    both("T-sched", "Tier 3", limited)
    del limited

    # Annual NO2 of the schedule: the year with the highest receptor value.
    means1, means2 = annual_means(series, clock), annual_means(no2, clock)
    worst1 = max(clock.years, key=lambda y: means1[y].max())
    worst2 = max(clock.years, key=lambda y: means2[y].max())
    fields["annual_no2_total_conversion"] = means1[worst1]
    add("T-sched", "NO2", f"annual mean, highest year ({worst1})", "Tier 1, total conversion", means1[worst1],
        used["no2_annual"], no2_base_annual, "monthly schedule, boiler on in every hour")
    add("T-sched", "NO2", f"annual mean, highest year ({worst2})", tier2, means2[worst2],
        used["no2_annual"], no2_base_annual, "conversion applied to each hour before averaging")
    del series, no2

    # Emergency operation as a continuous bound.
    series = scenario_series("E-bound", "NOx", unit, clock)
    mx = series.max(axis=0)
    dv1, _ = design_value_98(series, clock)
    dv2, _ = design_value_98(no2_arm2(series, category), clock)
    fields["ebound_nox_max_1h"] = mx
    fields["ebound_no2_dv_total_conversion"] = dv1
    idx = add("E-bound", "NOx", "highest 1-hour value", "as NO2, total conversion", mx, None, None,
              f"{engines} at {load_text(*EMERGENCY_LOADS['NOx'])} in every hour, a continuous-operation bound")
    add("E-bound", "NO2", stat_1h, "Tier 1, total conversion", dv1, no2_1h_id, no2_base_1h,
        "bound only: an emergency does not run in every hour")
    add("E-bound", "NO2", stat_1h, tier2, dv2, no2_1h_id, no2_base_1h, "bound only")
    add("E-bound", "NO2", stat_1h, tier3, design_value_98(no2_olm(series, isr * series, ozone), clock)[0],
        no2_1h_id, no2_base_1h, "bound only")
    h = int(series[:, idx].argmax())
    events.append({"scenario": "E-bound", "quantity": f"NOx, highest hour, {engines} and the boiler", **_where(rows, idx), "year": int(clock.year[h]),
                   "value_ug_m3": round(float(series[h, idx]), 2), **_event(clock, h)})
    del series

    # The boiler alone, for scale, with its own in-stack ratio in Tier 3.
    series = scenario_series("BOILER", "NOx", unit, clock)
    dv1, _ = design_value_98(series, clock)
    add("Boiler alone", "NO2", stat_1h, "Tier 1, total conversion", dv1, no2_1h_id, no2_base_1h, "for scale")
    both("Boiler alone", "Tier 1", series)
    converted = no2_arm2(series, category)
    add("Boiler alone", "NO2", stat_1h, tier2, design_value_98(converted, clock)[0], no2_1h_id, no2_base_1h, "for scale")
    both("Boiler alone", "Tier 2", converted)
    del converted
    limited = no2_olm(series, isr_boiler * series, ozone)
    add("Boiler alone", "NO2", stat_1h, f"Tier 3, ozone-limiting method, in-stack ratio {float(isr_boiler):.3f}",
        design_value_98(limited, clock)[0], no2_1h_id, no2_base_1h, "for scale")
    both("Boiler alone", "Tier 3", limited)
    del limited
    del series

    # PM2.5: rolling and calendar-day 24-hour averages and the annual mean, for the schedule and the emergency bound.
    pm_base_24 = base["PM25"]["p98_daily_mean"]
    pm_base_annual = base["PM25"]["annual_mean"]
    for name, note in [("T-sched", f"monthly schedule at {load_text(pm_load)}, the load with the highest PM rate, boiler on"),
                       ("E-bound", f"{engines} in every hour at {load_text(*EMERGENCY_LOADS['PM2.5'])}, whichever gives more, "
                                   "a continuous-operation bound")]:
        series = scenario_series(name, "PM2.5", unit, clock)
        rolling = rolling_24h_max(series, clock)
        fields[f"{name.lower().replace('-', '')}_pm25_rolling_24h"] = rolling
        add(name, "PM2.5", "highest rolling 24-hour average", "primary combustion PM", rolling, used["pm25_24h_rolling"], pm_base_24, note)
        dmean = daily_means(series, clock)
        day_year = clock.year[::24]
        p98 = np.max([nth_highest(dmean[day_year == y], p98_rank(int((day_year == y).sum()))) for y in clock.years], axis=0)
        add(name, "PM2.5", "annual 98th percentile of the daily average, highest year", "primary combustion PM", p98,
            used["pm25_24h_p98"], pm_base_24, note)
        means = annual_means(series, clock)
        worst = max(clock.years, key=lambda y: means[y].max())
        add(name, "PM2.5", f"annual mean, highest year ({worst})", "primary combustion PM", means[worst],
            used["pm25_annual"], pm_base_annual, note)
        del series

    # Result tables. The baseline-method table runs from the smallest case to the bound.
    config.write_csv(config.RESULTS / "results_summary.csv", summary)
    config.write_csv(config.RESULTS / "controlling_conditions.csv", events)
    order = ["Boiler alone", "T-sched", "T-bound"]
    config.write_csv(config.RESULTS / "no2_baseline_methods.csv", sorted(methods, key=lambda m: (order.index(m["scenario"]), m["no2_method"])))
    names = [k for k in fields if k not in ("x_m", "y_m", "kind")]
    field_rows = [{"x_m": fields["x_m"][i], "y_m": fields["y_m"][i], "kind": fields["kind"][i],
                   **{k: round(float(fields[k][i]), 3) for k in names}} for i in range(len(rows))]
    config.write_csv(config.RESULTS / "receptor_fields.csv", field_rows)
    for row in summary:
        print(f"result: {row['scenario']:<12} {row['pollutant']:<6} {row['statistic'][:46]:<46} {row['method'][:28]:<28} "
              f"{row['increment_ug_m3']:>9} ug/m3 at {row['distance_from_centre_m']} m ({row['kind']})")
    return {"summary": summary, "events": events}
