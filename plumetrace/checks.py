"""Checks: the steps ``validate``, ``check-runs`` and ``check-report``.

The checks fall into seven groups, each showing a different thing.

1. Worked cases with known answers for the statistics that AERMOD does not
   produce itself: the schedule applied before a statistic, the NO2 curve,
   rolling windows, calm and missing hours, the three-year statistic. They
   have a small plant of their own, so their answers hold for any case. The
   ARM2 curves in use are checked against their bounds beside them.
2. Hand calculations on the inventory, written out step by step.
3. Consistency of the processed meteorology with the model's own record.
4. Direct AERMOD runs with real emission rates and hourly schedules, whose
   own tables must equal what the code builds from the unit responses.
5. The screening against the refined model, for the engine that was screened.
6. The optional CALPUFF comparison, from its saved tables: emitted mass and
   the hours compared.
7. The pages: every table in the README and the method notes equals the
   result files, and the sensitivity base case equals the full run.

A row whose result is "reported" states a value and cannot pass or fail. It is
counted apart.

``validate`` runs the checks on the existing output and compares the saved
check results and ozone table with this run. It starts no model and writes
nothing in the repository. The other two steps rebuild. ``check-runs`` makes the
direct runs of the fourth group, a few minutes each. It keeps a finished run of
the same case, and ``check-runs --rerun`` repeats them all. ``check-report``
runs the same checks, saves their results and rebuilds the tables of the pages.

Reads the tolerances, the plausibility ranges and the inputs of the worked
cases from ``config/checks.toml``, the case from ``config/site.toml`` and the
evidence register, the result files and the saved model output. ``check-runs``
writes ``_work/aermod/check_*`` and the input files in
``models/aermod/check_*``. ``check-report`` writes
``results/hand_checks.csv``, ``results/check_report.csv`` and the pages.
"""

from __future__ import annotations

import csv
import datetime as dt
import struct
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import NamedTuple

import numpy as np

from . import aermod, background, bpip, calpuff, config, inventory, met, post, report, units

REPORT: list[dict] = []
HAND_CHECKS, CHECK_REPORT = report.CHECK_FILES      # under results/ of the case
# The row that check-report adds once it has rebuilt the pages.
REBUILT = {"group": "pages and tables", "check": "tables in the README and the method notes equal the result files", "result": "pass",
           "detail": "rebuilt from the result files and compared"}


def record(group: str, name: str, ok: bool | None, detail: str) -> None:
    """Add one row. ``ok`` is None for a value that is reported and cannot pass or fail."""
    result = "reported" if ok is None else "pass" if ok else "FAIL"
    REPORT.append({"group": group, "check": name, "result": result, "detail": detail})
    print(f"{result}  [{group}] {name}: {detail}")


def close(a: float, b: float, rel: float = 1e-6, absolute: float = 0.0) -> bool:
    """True when two values agree within a relative tolerance, or within ``absolute`` where that is larger."""
    return abs(a - b) <= max(rel * max(abs(a), abs(b)), absolute)


# ------------------------------------------------------------- 1. worked cases

@contextmanager
def _worked_plant() -> Iterator[None]:
    """The inputs of ``[worked_cases]`` in the place of the configured case, until the decorated function returns.

    The production modules read their settings through ``config.load``. It
    gives them the fixed inputs here and the configuration again afterwards, so
    a worked case calls the same functions as the result steps, and its answer
    does not depend on the site, the engines, the schedule or the statistics in
    use. Asking for a setting that is not among the inputs is an error. The
    checks run one after another, since the settings are those of the process.
    """
    settings = config.load("checks")
    fixed = settings["worked_cases"]
    scenarios, rates = fixed["scenarios"], fixed["rates_g_per_s"]
    files = {
        "checks": settings,
        "site": {"generator": {"unit": [{"id": name} for name in scenarios["scheduled_hours"]]}, "boiler": {"id": fixed["boiler_id"]},
                 "scenarios": scenarios, "baseline": {"station_category_for_arm2": fixed["no2_category"]}},
        "aermod": {"sources": {"id_format": fixed["source_id_format"]}, "loads": fixed["loads"],
                   "pollutants": {"rate_from": {"NOx": "NOx", "PM2.5": "PM"}}},
        "statistics": {"daily": fixed["statistics"]},
        "no2": {"arm2": fixed["arm2"], "olm": fixed["olm"]},
    }
    replaced = [
        (config, "load", files.__getitem__),
        (inventory, "generator_case", lambda load: {"rates_g_per_s": rates[str(load)]}),
        (inventory, "boiler_case", lambda: {"rates_g_per_s": rates["boiler"]}),
    ]
    # A name in this list that its module no longer has is an error, not a new attribute.
    kept = [(module, name, getattr(module, name)) for module, name, _ in replaced]
    try:
        for module, name, value in replaced:
            setattr(module, name, value)
        yield
    finally:
        for module, name, value in kept:
            setattr(module, name, value)


class _FakeClock:
    """A clock for synthetic hours: every hour valid unless flagged."""

    def __init__(self, n_hours: int, years=None, invalid=None):
        self.n = n_hours
        self.valid = np.ones(n_hours, dtype=bool)
        if invalid is not None:
            self.valid[np.asarray(invalid)] = False
        self.year = np.repeat(np.asarray(years), 24) if years is not None else np.full(n_hours, 2001)
        self.years = sorted(set(int(y) for y in self.year))


def _worked_row(name: str, ok: bool | None, detail: str) -> None:
    """Add one row to the worked cases."""
    record("worked cases", name, ok, detail)


def worked_cases() -> None:
    """Group 1: the conversions and statistics on small synthetic series whose answers are known."""
    _conversion_cases()
    _curve_bounds()
    _statistic_cases()


@_worked_plant()
def _conversion_cases() -> None:
    """The order of schedule and mean, and the ARM2 curve at two concentrations."""
    # The schedule is applied before the mean: responses [2, 10], emissions [1, 0] give 1, not 3.
    response, emission = np.array([2.0, 10.0]), np.array([1.0, 0.0])
    _worked_row("schedule before the statistic", close(float((response * emission).mean()), 1.0),
                f"mean of rate times response = {(response * emission).mean():.3f}; product of the two means = "
                f"{response.mean() * emission.mean():.3f}")

    # BC ARM2, coastal curve of Table A-2: 100 ug/m3 NOx gives 76.013292, and 200 gives 83.089536.
    a, b = float(post.no2_arm2(np.array([100.0]), "coastal")[0]), float(post.no2_arm2(np.array([200.0]), "coastal")[0])
    _worked_row("ARM2 coastal curve at 100 and 200 ug/m3", close(a, 76.013292, 1e-6) and close(b, 83.089536, 1e-6),
                f"{a:.6f} and {b:.6f}")
    # Conversion once on the summed NOx: two plumes of 100 are not twice one plume of 100.
    _worked_row("ARM2 applied to the summed NOx", not close(2 * a, b, 1e-3), f"once on 200: {b:.2f}; twice on 100: {2 * a:.2f}")


def _curve_bounds() -> None:
    """The ARM2 curves of ``config/no2.toml`` that the results use, over the whole range of NOx."""
    # Every curve stays within the guidance's bounds over the whole NOx range, sampled every 0.5 ug/m3.
    nox = np.arange(0.0, 3000.0, 0.5)
    low, high = post.arm2_bounds()
    for category in post.arm2_coefficients():
        ratio = post.arm2_ratio(nox, category)
        no2 = nox * ratio
        ok = ratio.min() >= low - 1e-12 and ratio.max() <= high + 1e-12
        _worked_row(f"ARM2 {category}: ratio within {low:g} to {high:g}", ok, f"{ratio.min():.3f} to {ratio.max():.3f}")
    urban = nox * post.arm2_ratio(nox, "urban")
    drop = float(np.min(np.diff(urban)))
    _worked_row("ARM2 urban: NO2 behaviour as NOx rises", None,
                f"largest fall of NO2 between neighbouring NOx values: {drop:.3f} ug/m3 "
                "(a fall is a property of the published curve where the ratio drops quickly)")


@_worked_plant()
def _statistic_cases() -> None:
    """The statistics, the ozone-limiting method and the unit conversions.

    The inputs, the years (2001 to 2003) and the expected values are fixtures
    of the checks, not settings of the case.
    """
    _calm_hours()
    _rolling_window()
    _three_year_statistic()
    _engines_combined()
    _percentile_ranks()
    _ozone_limited()
    _eighth_highest()
    _unit_conversions()


def _hours(days: int, receptors: int = 1) -> np.ndarray:
    """An hourly series of whole days in which every value is zero."""
    return np.zeros((days * 24, receptors), dtype=np.float32)


def _calm_hours() -> None:
    """Twelve valid hours at 18 and twelve calm hours give a 24-hour average of 216 / 18 = 12."""
    series = _hours(1)
    series[:12, 0] = 18.0
    value = float(post.daily_means(series, _FakeClock(24, years=[2001], invalid=np.arange(12, 24)))[0, 0])
    _worked_row("24-hour average with twelve calm hours", close(value, 12.0), f"{value:.3f} (9 if divided by 24, 18 if by 12)")


def _rolling_window() -> None:
    """100 in hours 13 to 36 of 48 gives calendar days of 50 and 50, and a rolling 24-hour average of 100."""
    series = _hours(2)
    series[12:36, 0] = 100.0
    clock = _FakeClock(48, years=[2001, 2001])
    days = post.daily_means(series, clock)[:, 0]
    rolling = float(post.rolling_24h_max(series, clock)[0])
    _worked_row("rolling 24 hours across midnight", close(rolling, 100.0) and close(float(days[0]), 50.0) and close(float(days[1]), 50.0),
                f"calendar days {days[0]:.0f} and {days[1]:.0f}, highest rolling window {rolling:.0f}")


def _three_year_statistic() -> None:
    """Annual values of [100, 0, 100] at one receptor and [0, 100, 0] at the other give 66.67, not 100."""
    years = [2001] * 365 + [2002] * 365 + [2003] * 365
    series = _hours(len(years), receptors=2)
    day_year = np.array(years)
    for receptor, pattern in enumerate([[100.0, 0.0, 100.0], [0.0, 100.0, 0.0]]):
        for year, level in zip([2001, 2002, 2003], pattern):
            first_days = np.nonzero(day_year == year)[0][:8]          # eight days at the level, so the eighth highest equals it
            series[first_days * 24 + 10, receptor] = level
    values, _ = post.design_value_98(series, _FakeClock(len(series), years=years))
    highest = values.max()
    _worked_row("three-year statistic formed at each receptor", close(float(highest), 200.0 / 3.0, 1e-5),
                f"highest receptor {highest:.4f}; averaging the yearly maxima over receptors would give 100")


def _engines_combined() -> None:
    """Twelve test days a year shared by three engines, four days each.

    No single engine has eight high days, so each engine's own statistic is 0.
    The fleet has twelve, so the bound is 100.
    """
    clock = _FakeClock(365 * 24, years=[2001] * 365)
    engines = np.stack([_hours(365)] * 3)
    for k in range(12):
        engines[k % 3, (k * 30 + 5) * 24 + 10, 0] = 100.0
    separate = max(float(post.design_value_98(e, clock)[0].max()) for e in engines)
    together = float(post.design_value_98(engines.max(axis=0), clock)[0].max())
    _worked_row("engines combined hour by hour before the statistic", close(together, 100.0) and close(separate, 0.0, absolute=1e-9),
                f"combined first: {together:.0f}; highest of the single-engine statistics: {separate:.0f}")


def _percentile_ranks() -> None:
    """The rank of the 98th percentile by the count of valid days, for the baseline record and for the modelled hours."""
    days, want = (366, 351, 350, 301, 300, 251), [8, 8, 7, 7, 6, 6]
    ranks, modelled = [background.percentile_rank(n) for n in days], [post.p98_rank(n) for n in days]
    _worked_row("98th percentile rank follows the count of valid days", ranks == want and modelled == want,
                f"366, 351, 350, 301, 300 and 251 valid days give ranks {ranks}" + (f", and {modelled} for the modelled hours" if modelled != ranks else ""))


def _ozone_limited() -> None:
    """The ozone-limiting method with an in-stack ratio of 0.1 and 30 ppb of ozone (56.4 ug/m3 as NO2).

    NOx of 1000 gives 100 in stack plus 56.4 from ozone. With NOx of 50 the
    ozone is ample, so the equilibrium ratio holds NO2 at 45.
    """
    nox = np.array([[1000.0], [50.0]], dtype=np.float32)
    limited = post.no2_olm(nox, 0.1 * nox, np.array([30.0, 30.0]))
    _worked_row("ozone-limiting method at high and low NOx", close(float(limited[0, 0]), 156.4, 1e-5) and close(float(limited[1, 0]), 45.0, 1e-5),
                f"{limited[0, 0]:.1f} and {limited[1, 0]:.1f}")


def _eighth_highest() -> None:
    """The eighth highest of 365 daily values."""
    values = np.arange(365, dtype=np.float64).reshape(-1, 1)
    _worked_row("annual 98th percentile is the eighth highest", close(float(post.nth_highest(values, 8)[0]), 357.0), "357 of 0 to 364")


def _unit_conversions() -> None:
    """The unit conversions of ``units.py`` against the same conversions written out here.

    The factors (0.3048 m per ft, 0.745699872 kW per bhp, 46.0055 g/mol,
    24.465 L/mol) repeat ``units.py`` on purpose.
    """
    given = config.load("checks")["worked_cases"]["unit_conversions"]
    deg_f, acfm, bhp, ppb = given["temperature_degf"], given["flow_cfm"], given["power_bhp"], given["no2_ppb"]
    kelvin, flow = units.degf_to_k(deg_f), units.CFM_TO_M3_PER_S * acfm
    power, no2 = units.BHP_TO_KW * bhp, units.ppb_to_ug_m3(ppb, units.M_NO2)
    _worked_row("unit conversions", close(kelvin, (deg_f - 32.0) / 1.8 + 273.15, 1e-6) and close(flow, acfm * 0.3048 ** 3 / 60.0, 1e-6)
                and close(power, bhp * 0.745699872, 1e-6) and close(no2, ppb * 46.0055 / 24.465, 1e-6),
                f"{deg_f:g} F = {kelvin:.2f} K, {acfm:g} acfm = {flow:.4f} m3/s, {bhp:g} bhp = {power:.1f} kW, {ppb:g} ppb NO2 = {no2:.2f} ug/m3")


class _SyntheticClock(post.Clock):
    """One synthetic year with every hour valid. The window and schedule methods are the production ones."""

    def __init__(self, year: int = 2021):
        days = [dt.date(year, 1, 1) + dt.timedelta(days=k) for k in range(365)]
        self.year = np.repeat([d.year for d in days], 24)
        self.month = np.repeat([d.month for d in days], 24)
        self.day = np.repeat([d.day for d in days], 24)
        self.weekday = np.repeat([d.weekday() for d in days], 24)
        self.hour = np.tile(np.arange(1, 25), 365)            # hour ending, 1 to 24
        self.n = 365 * 24
        self.years = [year]
        self.calm = np.zeros(self.n, dtype=bool)
        self.missing = np.zeros(self.n, dtype=bool)
        self.valid = np.ones(self.n, dtype=bool)


class _SyntheticPlant:
    """The plant of the worked cases in the synthetic year 2021, with its rates in g/s and two receptors."""

    def __init__(self):
        self.clock = _SyntheticClock()
        self.boiler = config.site()["boiler"]["id"]
        self.engines = range(1, len(config.site()["generator"]["unit"]) + 1)
        self.full, self.half = max(aermod.refined_loads()), min(aermod.refined_loads())       # the two load cases of the unit run
        self.full_rates = inventory.generator_case(self.full)["rates_g_per_s"]
        self.half_rates = inventory.generator_case(self.half)["rates_g_per_s"]
        self.boiler_rates = inventory.boiler_case()["rates_g_per_s"]

    def engine(self, number: int, load: int | None = None) -> str:
        """The source id of an engine, at full load unless another load is given."""
        return aermod.source_id(number, self.full if load is None else load)

    def responses(self) -> dict:
        """A unit run in which every source answers zero in every hour."""
        names = [self.engine(k, load) for k in self.engines for load in (self.full, self.half)] + [self.boiler]
        return {"chi": {name: self.hours(np.float32) for name in names}}

    def hours(self, kind: type = np.float64) -> np.ndarray:
        """Zero for every hour of the year at both receptors."""
        return np.zeros((self.clock.n, 2), dtype=kind)

    @staticmethod
    def hour(month: int, day: int, hour_ending: int) -> int:
        """0-based index of an hour of the synthetic year."""
        return (dt.date(2021, month, day) - dt.date(2021, 1, 1)).days * 24 + hour_ending - 1


@_worked_plant()
def production_cases() -> None:
    """Synthetic unit responses run through the production scenario functions.

    Each case writes its expected series or value out from the definition of
    the scenario. Where it is a series, the whole array that the function
    returns is compared with it, for every hour and two receptors. A wrong mask, a shifted hour, a sum
    in place of a maximum or a load chosen engine by engine all change it.
    The synthetic year is 2021. The plant is that of ``[worked_cases]`` in
    ``config/checks.toml``.
    """
    plant = _SyntheticPlant()
    _monthly_schedule(plant)
    _highest_engine(plant)
    _bound_as_statistic(plant)
    _bound_with_arm2(plant)
    _one_load_for_the_fleet(plant)
    _arm2_floor()


def _worked_scenario(engines: str, hours: str) -> str:
    """The id of the scenario of the worked cases with these engines and hours."""
    return next(name for name, scenario in config.scenarios().items() if (scenario["engines"], scenario["hours"]) == (engines, hours))


def _scenario_row(plant: _SyntheticPlant, name: str, scenario: tuple[str, str], unit: dict, want: np.ndarray,
                  detail: Callable[[np.ndarray], str], telling: bool = True) -> None:
    """Run one scenario, given with its pollutant, and compare every hour with the series written out by hand.

    ``detail`` words the row from the series that the function returned.
    ``telling`` is False when the inputs would not show the fault that the
    case is made for, and the row fails then as well.
    """
    got = post.scenario_series(*scenario, unit, plant.clock)
    same = got.shape == want.shape and bool(np.allclose(got, want, rtol=1e-5, atol=1e-7))
    _worked_row(name, same and telling, detail(got))


def _monthly_schedule(plant: _SyntheticPlant) -> None:
    """The monthly schedule. Engine k answers k at the first receptor and 10 k at the second, in every hour."""
    # The first Wednesdays of 2021 are listed here by hand, not computed.
    first_wednesdays = [(1, 6), (2, 3), (3, 3), (4, 7), (5, 5), (6, 2), (7, 7), (8, 4), (9, 1), (10, 6), (11, 3), (12, 1)]
    site, rate = config.site(), plant.full_rates["NOx"]
    unit, want = plant.responses(), plant.hours()
    for k, cfg in enumerate(site["generator"]["unit"], start=1):
        unit["chi"][plant.engine(k)][:] = [k, 10 * k]
        for month, day in first_wednesdays:
            want[plant.hour(month, day, site["scenarios"]["scheduled_hours"][cfg["id"]])] = [rate * k, rate * 10 * k]
    _scenario_row(plant, "scenario function, monthly schedule: the whole year equals the schedule written out by hand", (_worked_scenario("all", "schedule"), "NOx"), unit, want,
                  lambda got: f"{int((want[:, 0] > 0).sum())} test hours on twelve first Wednesdays, every other hour zero, at two receptors")


def _highest_engine(plant: _SyntheticPlant) -> None:
    """The test bound: the boiler plus the highest single engine in a window hour, the boiler alone in every other hour.

    In one window hour three engines answer at once, differently at the two
    receptors, and in a night hour an engine answers strongly. The boiler
    answers 0.5 everywhere.
    """
    rate, boiler = plant.full_rates["NOx"], plant.boiler_rates["NOx"] * 0.5
    noon, night = plant.hour(2, 10, 12), plant.hour(2, 11, 3)
    unit, want = plant.responses(), plant.hours()
    unit["chi"][plant.boiler][:] = 0.5
    for engine, answers in enumerate([[1.0, 0.2], [0.6, 0.9], [0.3, 0.1]], start=1):
        unit["chi"][plant.engine(engine)][noon] = answers
    unit["chi"][plant.engine(1)][night] = [5.0, 5.0]
    want[:] = boiler
    want[noon] = [boiler + rate * 1.0, boiler + rate * 0.9]
    _scenario_row(plant, "scenario function, test bound: the highest engine in a window hour, nothing outside the window", (_worked_scenario("one", "window"), "NOx"), unit, want,
                  lambda got: f"window hour {got[noon, 0]:.4f} and {got[noon, 1]:.4f} (a sum of the engines would give {boiler + rate * 1.9:.4f}); "
                              f"night hour {got[night, 0]:.4f}, the boiler alone")


def _bound_as_statistic(plant: _SyntheticPlant) -> None:
    """The test bound as a statistic: twelve high days shared by three engines, four days each.

    With the engines combined first the eighth-highest day is high. For any
    single engine it is zero. The combined call names no engine, as the
    results do.
    """
    unit = plant.responses()
    for k in range(12):
        unit["chi"][plant.engine(k % 3 + 1)][(10 + 25 * k) * 24 + 11] = 1.0

    def statistic(**engine: int) -> float:
        series = post.scenario_series(_worked_scenario("one", "window"), "NOx", unit, plant.clock, **engine)
        return float(post.design_value_98(series, plant.clock)[0].max())

    together, separate = statistic(), max(statistic(engine=k) for k in plant.engines)
    _worked_row("scenario function, test bound: engines combined before the statistic", close(together, plant.full_rates["NOx"], 1e-6) and separate == 0.0,
                f"engines combined {together:.4f}, the full-load rate; highest single engine {separate:.1f}")


def _bound_with_arm2(plant: _SyntheticPlant) -> None:
    """The test bound with ARM2 where the curve falls.

    Two engines in one hour give NOx of n1 < n2 with NO2(n1) > NO2(n2). The
    bound must keep NO2(n1), which converting the highest NOx would miss. Both
    answers are worked out by hand from the urban polynomial of Table A-2.
    """
    category = config.site()["baseline"]["station_category_for_arm2"]
    n1, want = 569.5, 114.116490                              # ug/m3 of NOx and of NO2, ratio 0.200380
    n2, missed = 570.0, 114.089754                            # ratio 0.200157
    noon, unit = plant.hour(2, 10, 12), plant.responses()
    unit["chi"][plant.engine(1)][noon] = n1 / plant.full_rates["NOx"]
    unit["chi"][plant.engine(2)][noon] = n2 / plant.full_rates["NOx"]
    got = float(post.arm2_series(_worked_scenario("one", "window"), unit, plant.clock, category)[noon, 0])
    _worked_row("scenario function, test bound with ARM2: each engine converted, the highest NO2 kept", close(got, want, 1e-5),
                f"NOx of {n1:.1f} and {n2:.1f} give NO2 of {want:.3f} and {missed:.3f}; the function returns {got:.3f}")


def _one_load_for_the_fleet(plant: _SyntheticPlant) -> None:
    """The emergency bound for PM: one load for the whole fleet, the one that gives more in the hour.

    At the first receptor engine 1 does better at half load and engine 2 at
    full load, so a load chosen engine by engine would give more than either
    fleet load. At the second receptor full load governs.
    """
    full, half = plant.full_rates["PM"], plant.half_rates["PM"]
    h, unit, want = plant.hour(3, 1, 3), plant.responses(), plant.hours()
    for load, answers in ((plant.full, [[1.0, 2.0], [5.0, 2.0], [0.0, 2.0], [0.0, 2.0]]),
                          (plant.half, [[5.0, 1.0], [1.0, 1.0], [0.0, 1.0], [0.0, 1.0]])):
        for engine, answer in enumerate(answers, start=1):
            unit["chi"][plant.engine(engine, load)][h] = answer
    want[h] = [max(full * 6.0, half * 6.0), max(full * 8.0, half * 4.0)]
    by_engine = max(full * 1.0, half * 5.0) + max(full * 5.0, half * 1.0)
    _scenario_row(plant, "scenario function, emergency bound for PM: one load for the fleet, the one that gives more", (_worked_scenario("all", "every"), "PM2.5"), unit, want,
                  lambda got: f"half load governs at one receptor ({got[h, 0]:.4f}), full load at the other ({got[h, 1]:.4f}); "
                              f"a load chosen engine by engine would give {by_engine:.4f}", telling=by_engine > want[h, 0] * 1.2)


def _arm2_floor() -> None:
    """Where the ARM2 polynomial stops being used. The answer, 571 ug/m3, is that of the urban curve."""
    start = post.arm2_floor_from("urban")
    floor = post.arm2_bounds()[0]
    raw = float(np.polynomial.polynomial.polyval(1200.0, post.arm2_coefficients()["urban"]))
    held = float(post.arm2_ratio(np.array([1200.0]), "urban")[0])
    _worked_row("ARM2 urban curve held at its floor past the fitted range", close(start, 571.0, absolute=1.0) and held == floor and raw > 1.0,
                f"the polynomial first reaches {floor:g} at {start:.0f} ug/m3 and would give {raw:.2f} at 1,200; the ratio used there is {held:.1f}")


# ----------------------------------------------------------- 2. hand calculations

class _Reading(NamedTuple):
    """A value of the evidence register, as a number and as written in the register."""

    value: float
    text: str


def _register_value(reg: dict, source: str, parameter: str, load: int, unit: str) -> _Reading:
    """The value of one register row, in the unit that the calculation takes."""
    return _Reading(inventory.register_value(reg, source, parameter, load, unit), inventory.register_row(reg, source, parameter, load)["value"])


@dataclass(frozen=True)
class _FullLoad:
    """One generator at full load: the readings of its data sheet, its fuel and the rates (g/s) of the inventory."""

    power: _Reading             # bhp
    nox: _Reading               # g/bhp-h
    fuel: _Reading              # gal/h
    flow: _Reading              # acfm
    temperature: _Reading       # degF
    so2: _Reading               # g/bhp-h, the data sheet's own figure
    fuel_density: float         # kg/L
    fuel_sulphur: float         # mg/kg
    rates: dict[str, float]

    @property
    def fuel_kg_per_h(self) -> float:
        return self.fuel.value * 3.785411784 * self.fuel_density               # L per US gallon, written out


def _full_load(reg: dict) -> _FullLoad:
    """The generator of the case at the highest of its loads."""
    gen = config.site()["generator"]
    source, load = config.load("inventory")["register"]["generator_source"], max(gen["loads_percent"])
    rates = inventory.generator_case(load)["rates_g_per_s"]
    return _FullLoad(
        power=_register_value(reg, source, "brake_power", load, "bhp"),
        nox=_register_value(reg, source, "NOx", load, inventory.PER_BRAKE_POWER),
        fuel=_register_value(reg, source, "fuel_rate", load, "gal/h"),
        flow=_register_value(reg, source, "exhaust_flow", load, "acfm"),
        temperature=_register_value(reg, source, "exhaust_temperature", load, "degF"),
        so2=_register_value(reg, source, "SO2_sheet", load, inventory.PER_BRAKE_POWER),
        fuel_density=gen["fuel_density_kg_per_l"],
        fuel_sulphur=gen["fuel_sulphur_mg_per_kg"],
        rates=rates,
    )


def _hand_row(name: str, ok: bool, detail: str, **saved: str) -> dict:
    """Add one row to the hand calculations and return the row of ``results/hand_checks.csv``, whose columns are ``saved``."""
    record("hand calculations", name, ok, detail)
    return saved


def hand_calculations() -> list[dict]:
    """Group 2: the main inventory rates by plain arithmetic, and the data sheet against physical plausibility.

    Where a result is compared with the inventory, the conversion factors are
    written out as numbers (3600 s/h, 3.785411784 L/gal, 3.412141633 MMBtu/h
    per MW, 453.59237 g/lb) rather than taken from units.py, so that a wrong
    constant there shows here. The plausibility checks use units.py. The case
    values in the text are read from site.toml and the register. Returns the
    rows of ``results/hand_checks.csv``.
    """
    reg = inventory.register()
    full = _full_load(reg)
    rows = [_generator_nox(full), _fuel_consumption(full), _exhaust_flow(full), _sulphur_balance(full), _cycle_standard(full)]
    if inventory.has_boiler():
        boiler = inventory.boiler_case()
        rows.append(_boiler_nox(reg, boiler))
        _boiler_velocity(boiler)
    return rows


def _generator_nox(full: _FullLoad) -> dict:
    """NOx at full load from the data sheet, by plain arithmetic."""
    nox = full.nox.value * full.power.value / 3600
    steps = f"{full.nox.text} g/bhp-h x {full.power.text} bhp / 3600 s/h"
    return _hand_row("generator NOx at full load", close(nox, full.rates["NOx"], 1e-9), f"{steps} = {nox:.4f} g/s = {nox * units.KG_PER_H_PER_G_PER_S:.2f} kg/h",
                     check="NOx at full load", steps=steps, result=f"{nox:.4f} g/s", expectation="equals the inventory row")


def _fuel_consumption(full: _FullLoad) -> dict:
    """The brake-specific fuel consumption, a cross-check of the fuel rate that the sulphur balance uses."""
    limits = config.load("checks")["hand_calculations"]
    bsfc = full.fuel_kg_per_h * units.G_PER_KG / (full.power.value * units.BHP_TO_KW)
    lo, hi = limits["bsfc_range_g_per_kwh"]
    typical = limits["bsfc_typical_g_per_kwh"]
    mass = f"{full.fuel.text} gal/h x {3.785411784:.4f} L/gal x {full.fuel_density:g} kg/L"
    return _hand_row("specific fuel consumption at full load", lo <= bsfc <= hi,
                     f"{mass} = {full.fuel_kg_per_h:.1f} kg/h; x 1000 g/kg / ({full.power.text} bhp x {units.BHP_TO_KW:.4f}) "
                     f"= {bsfc:.0f} g/kWh (a large diesel engine runs near {typical[0]:g} to {typical[1]:g})",
                     check="specific fuel consumption", steps=f"{mass} x 1000 g/kg / ({full.power.text} bhp x {units.BHP_TO_KW:.4f} kW/bhp)",
                     result=f"{bsfc:.0f} g/kWh", expectation=f"{lo:g} to {hi:g} g/kWh for a large diesel engine")


def _exhaust_flow(full: _FullLoad) -> dict:
    """The exhaust flow against the fuel, as the implied air to fuel ratio.

    The exhaust density follows from the ideal gas law at 1 atm and the
    exhaust temperature, with the molar mass of air.
    """
    flow = full.flow.value * units.CFM_TO_M3_PER_S
    density = units.P_STD_PA * (units.M_AIR / units.G_PER_KG) / (units.R_GAS * units.degf_to_k(full.temperature.value))    # kg/m3
    exhaust_kg_h = flow * density * units.SECONDS_PER_HOUR
    air_fuel = (exhaust_kg_h - full.fuel_kg_per_h) / full.fuel_kg_per_h
    excess = air_fuel / units.DIESEL_STOICH_AFR
    lo, hi = config.load("checks")["hand_calculations"]["excess_air_range"]
    return _hand_row("exhaust flow implies a plausible air to fuel ratio", lo <= excess <= hi,
                     f"{flow:.3f} m3/s x {density:.4f} kg/m3 x 3600 s/h = {exhaust_kg_h:.0f} kg/h of exhaust; air to fuel = {air_fuel:.1f}, "
                     f"excess-air ratio {excess:.2f} (turbocharged diesel at full load: about {lo:g} to {hi:g})",
                     check="exhaust flow against fuel",
                     steps=f"{full.flow.text} acfm at {full.temperature.text} F to kg/h by the ideal gas law, minus fuel, over fuel",
                     result=f"air to fuel {air_fuel:.1f}, excess-air ratio {excess:.2f}", expectation=f"{lo:g} to {hi:g} at full load")


def _sulphur_balance(full: _FullLoad) -> dict:
    """All fuel sulphur leaves as SO2 (mg/kg to kg/kg, kg to g, per hour to per second).

    The molar masses are those of ``units.py``. The data sheet's own SO2
    figure assumes fuel of 0.03 to 0.05% sulphur (register row SO2_sheet).
    """
    sulphur, molar = full.fuel_sulphur, f"{units.M_SO2}/{units.M_S}"
    so2 = full.fuel_kg_per_h * sulphur * 1e-6 * (units.M_SO2 / units.M_S) * 1000 / 3600
    sheet = full.so2.value * full.power.value / units.SECONDS_PER_HOUR
    record("hand calculations", "SO2 by sulphur balance", close(so2, full.rates["SO2"], 1e-3),
           f"{full.fuel_kg_per_h:.1f} kg/h x {sulphur:g} mg/kg x 1e-6 kg/mg x {molar} = {so2 * units.KG_PER_H_PER_G_PER_S:.5f} kg/h = {so2:.5f} g/s; "
           f"the data sheet's own figure, for fuel at 300 to 500 mg/kg, is {sheet:.3f} g/s")
    if so2 == 0:
        expectation = "no SO2, since the fuel holds no sulphur"
    elif so2 <= sheet:
        expectation = f"about {sheet / so2:.0f} times below the data sheet's figure for older fuel"
    elif sheet == 0:
        expectation = "no comparison, since the data sheet's figure is zero"
    else:
        expectation = f"about {so2 / sheet:.0f} times above the data sheet's figure for older fuel"
    return {"check": "SO2 from fuel sulphur", "steps": f"fuel kg/h x {sulphur:g}e-6 x {molar} x 1000 g/kg / 3600 s/h", "result": f"{so2:.5f} g/s",
            "expectation": expectation}


def _cycle_standard(full: _FullLoad) -> dict:
    """The certification standard is a cycle average.

    The average estimated from the data sheet lies below the limit, while the
    full-load rate alone is above the number. The rows are found by the words
    of their labels in the inventory's comparison table.
    """
    settings = config.load("inventory")
    evidence = settings["evidence"]
    item = next(c for c in settings["comparison"] if c["pollutant"] == "NOx")
    comparison = {(r["pollutant"], r["quantity"]): r["g_per_bhp_h"] for r in inventory.evidence_comparison()}
    weighted = next(v for (p, q), v in comparison.items() if p == "NOx" and "cycle-weighted" in q)
    limit = next(v for (p, q), v in comparison.items() if p == "NOx" and "engine standard" in q)
    return _hand_row(f"cycle-weighted {item['sheet_label']} against the {evidence['standard_name']} for {item['standard_label']}",
                     weighted <= limit < full.nox.value,
                     f"data sheet weighted over the D2 cycle {weighted:.2f} g/bhp-h, limit {limit:.2f}, full-load NOx alone {full.nox.text}",
                     check="certification standard is a cycle average",
                     steps="D2 weights " + ", ".join(f"{w:.2f}" for w in inventory.d2_cycle_weights().values()) + " on rate times power",
                     result=f"{weighted:.2f} g/bhp-h against a limit of {limit:.2f}", expectation="below the limit, while the full-load rate is above the number")


def _boiler_nox(reg: dict, boiler: dict) -> dict:
    """Boiler NOx by plain arithmetic: heat input to fuel volume, AP-42 factor per million scf, lb/h to g/s."""
    cfg = config.site()["boiler"]
    heat, hhv = cfg["heat_input_mw_hhv"], cfg["natural_gas_hhv_btu_per_scf"]
    factor = _register_value(reg, cfg["id"], "NOx", inventory.SINGLE_POINT, inventory.AP42_PER_GAS)
    fuel = heat * 3.412141633 * 1e6 / hhv                        # scf/h
    nox = factor.value * fuel / 1e6 * 453.59237 / 3600
    return _hand_row("boiler NOx", close(nox, boiler["rates_g_per_s"]["NOx"], 1e-9),
                     f"{heat} MW x {3.412141633:.4f} = {heat * 3.412141633:.3f} MMBtu/h; x 1e6 Btu/MMBtu / {hhv:g} Btu/scf = {fuel:.0f} scf/h; "
                     f"x {factor.text} lb/1e6 scf = {factor.value * fuel / 1e6:.3f} lb/h = {nox:.4f} g/s",
                     check="boiler NOx",
                     steps=f"{heat} MW x {3.412141633:.4f} MMBtu/h per MW x 1e6 Btu/MMBtu / {hhv:g} Btu/scf x {factor.text} lb/1e6 scf x {453.59237:.2f} g/lb / 3600 s/h",
                     result=f"{nox:.4f} g/s", expectation="equals the inventory row")


def _boiler_velocity(boiler: dict) -> None:
    """The boiler's exit velocity, which has no row in ``results/hand_checks.csv``."""
    lo, hi = config.load("checks")["hand_calculations"]["boiler_velocity_range_m_per_s"]
    velocity = boiler["velocity_m_per_s"]
    record("hand calculations", "boiler exit velocity is in a normal range", lo <= velocity <= hi,
           f"{velocity:.1f} m/s from {boiler['flow_m3_per_s']:.3f} m3/s wet at {boiler['temperature_k']:.0f} K")


# ----------------------------------------------------------------- 3. meteorology

def meteorology() -> None:
    """Group 3: the processed surface file against the model period, AERMOD's own flags and the screening inputs."""
    g = "meteorology"
    import calendar
    site, tag = config.site(), met.base_tag()
    years = site["meteorology"]["years"]
    frame = met.read_sfc(met.finished_dir(tag) / f"{tag}.sfc")
    expected = sum(366 if calendar.isleap(y) else 365 for y in years) * 24
    record(g, "hours in the surface file", len(frame) == expected, f"{len(frame)} of {expected} expected for {years}")
    last = frame.iloc[-1]
    record(g, "period ends on the last hour of the last year", (int(last["year"]), int(last["month"]), int(last["day"]), int(last["hour"])) == (max(years), 12, 31, 24),
           f"{int(last['year'])}-{int(last['month'])}-{int(last['day'])} hour {int(last['hour'])}")
    unit = aermod.load_unit("unit")
    clock = post.Clock(unit["dates"], flags=unit["flags"])
    record(g, "calm and missing hours equal AERMOD's own list", clock.flag_differences == 0,
           f"{int(unit['flags'][0].sum())} calm and {int(unit['flags'][1].sum())} missing, {clock.flag_differences} hours differ")

    # The screening temperatures in site.toml must be the extremes of the record. 999 K marks a missing temperature.
    valid_t = frame.loc[frame["temperature"] < 900, "temperature"]
    tmin, tmax = float(valid_t.min()), float(valid_t.max())
    scr = site["screening"]
    tol = config.load("checks")["meteorology"]["screening_temperature_tol_k"]
    record(g, "screening temperature range equals the record", abs(tmin - scr["min_temperature_k"]) < tol and abs(tmax - scr["max_temperature_k"]) < tol,
           f"record {tmin:.1f} to {tmax:.1f} K, screening {scr['min_temperature_k']} to {scr['max_temperature_k']} K")

    # Months that fail the data-recovery test of the meteorology step, for any variable.
    rules = config.load("meteorology")["completeness"]
    threshold = rules["threshold_pct"]
    monthly = config.read_csv(config.RESULTS / "met_completeness_monthly.csv")
    short = sorted({(m["year"], m["month"]) for m in monthly for v in rules["variables"] if float(m[v]) < threshold})
    record(g, f"months below the {threshold:g}% recovery rule", None,
           f"{len(short)} month(s) below {threshold:g}%: {', '.join(f'{y}-{int(m):02d}' for y, m in short) or 'none'}")


# -------------------------------------------------------------- 4. direct AERMOD

# The direct runs, by folder name under _work/aermod, for each key of [direct_runs] in config/checks.toml that names their scenario.
DIRECT_RUNS = {"fleet_scenario": ["check_e_bound"], "unit_scenario": ["check_t_bound", "check_olm", "check_olm_floor"]}
# Output of the runs whose statistic is AERMOD's own three-year mean of ranked daily maxima.
RANKED_TABLES = ["   RECTABLE  1 FIRST", "   RECTABLE  1 8TH", "   PLOTFILE  1 ALL 8TH plot_8th.plt", "   PLOTFILE  1 ALL FIRST plot_1st.plt"]
EIGHTH_HIGHEST = "three-year mean of the annual eighth-highest daily maximum"


def _plot_values(path) -> np.ndarray:
    """Concentration column of an AERMOD plot file, in receptor order."""
    values = [float(line.split()[2]) for line in path.read_text(encoding="ascii", errors="replace").splitlines()
              if line.strip() and not line.startswith("*")]
    return np.array(values)


def _direct_scenario(key: str) -> str | None:
    """The id of the scenario that ``config/checks.toml`` names for some of the direct runs, or None for a case without them."""
    return config.load("checks")["direct_runs"].get(key)


def _direct_tags() -> list[str]:
    """The direct runs of the case."""
    return [tag for key, tags in DIRECT_RUNS.items() if _direct_scenario(key) for tag in tags]


def _run_folder(tag: str) -> Path:
    """The work folder of one direct run."""
    return config.WORK / "aermod" / tag


def _finished(tag: str) -> bool:
    """True when the output of a direct run is there. Output that is not whole stops the step."""
    return aermod.finished(_run_folder(tag))


def _direct_run(tag: str, pollutant: str, averaging: str, rates: dict, factors: dict | None, tables: list[str], rerun: bool,
                olm: dict | None = None) -> None:
    """One AERMOD run with real rates under ``_work/aermod/<tag>``, or its finished run when nothing has changed and ``rerun`` is False.

    ``rates`` gives the g/s of every source in the run, ``factors`` the hourly
    emission factors (24 values) of the sources that have them, and ``tables``
    the output keywords. The input file is kept in ``models/aermod/<tag>``.
    """
    work = _run_folder(tag)
    sources = [s for s in aermod.unit_sources() if s["id"] in rates]
    downwash = bpip.run("base")

    def prepare(folder: Path) -> None:
        aermod.stage_met(folder)
        if olm:
            (folder / olm["file"]).write_text("".join(olm["rows"]), encoding="ascii", newline="\n")
        aermod.write_input(folder / "aermod.inp", f"{config.site()['project']['name']} direct check run ({tag})", sources, rates, downwash,
                           {"ALL": [s["id"] for s in sources]}, pollutant=pollutant, averaging=averaging,
                           hour_factors=factors, tables=tables, olm=olm)

    print(f"check-runs: {tag}: {aermod.prepared_run(work, prepare, repeat=rerun)}")
    keep = config.MODELS / "aermod" / tag
    keep.mkdir(parents=True, exist_ok=True)
    config.keep_copy(work / "aermod.inp", keep / "aermod.inp")


def _boiler_rate(rates: dict) -> dict[str, float]:
    """NOx rate (g/s) of the boiler by its source id, from ``post.rates``. It is empty for a case without a boiler."""
    return {config.site()["boiler"]["id"]: rates["boiler"]["NOx"]} if inventory.has_boiler() else {}


def _engine_rates(scenario: str, engine: int | None = None) -> tuple[dict[str, float], dict[str, list[float]] | None]:
    """NOx rates (g/s) of the engines of one scenario and the boiler, and the hourly factors of the engines (HROFDY, hour ending 1 to 24).

    With ``engine`` it is the engine of that number alone. A scenario that runs in every hour has no factors.
    """
    q, settings = post.rates(), config.scenarios()[scenario]
    numbers = [engine] if engine else range(1, len(config.site()["generator"]["unit"]) + 1)
    rates = {aermod.source_id(n, load): q["gen"][load]["NOx"] for load in post.scenario_loads(settings, "NOx") for n in numbers}
    window = config.site()["scenarios"]["test_window_hours"]
    factors = {source: [1.0 if h in window else 0.0 for h in range(1, 25)] for source in rates}
    return rates | _boiler_rate(q), factors if settings["hours"] == "window" else None


def _window_engine(scenario: str) -> tuple[int, str]:
    """The engine of the runs in the test window: its 1-based number and its source id at the load of the scenario."""
    ids = [u["id"] for u in config.site()["generator"]["unit"]]
    number = ids.index(config.load("checks")["direct_runs"]["unit"]) + 1
    (load,) = post.scenario_loads(config.scenarios()[scenario], "NOx")
    return number, aermod.source_id(number, load)


def _in_stack_ratio() -> float:
    """The highest in-stack NO2 ratio of the sources, given to every source as the results do for combined plumes."""
    return max(inventory.in_stack_ratios())


def _hourly_ozone(clock) -> np.ndarray:
    """Ozone (ppb) of every model hour, from the table by month and hour of the day."""
    return background.ozone_table()[clock.month - 1, clock.hour - 1]


def _ozone_input(clock, sources) -> dict:
    """The ozone file and the in-stack ratios of the ozone-limiting runs.

    AERMOD turns ozone in ug/m3 into its NO2 equivalent with the ratio of the
    molar masses, 46/48. The file is written so that this gives the guidance's
    1.880 ug/m3 of NO2 per ppb.
    """
    as_ug = _hourly_ozone(clock) * units.NO2_UG_M3_PER_PPB * units.M_O3 / units.M_NO2_AERMOD     # ozone as NO2, the way AERMOD converts it
    rows = [f"{int(y)} {int(m)} {int(d)} {int(h)} {v:.4f}\n" for y, m, d, h, v in zip(clock.year, clock.month, clock.day, clock.hour, as_ug)]
    return {"file": "ozone.dat", "rows": rows, "ratios": {s: _in_stack_ratio() for s in sources}}


def build_runs(rerun: bool = False) -> None:
    """The ``check-runs`` step: the direct AERMOD runs that are missing or out of date, or all of them with ``rerun``.

    The first is the scenario with every engine and real NOx rates, as a
    passive pollutant. The other three have one engine in the test window with
    the boiler, as NO2: total conversion, then AERMOD's ozone-limiting method
    without and with its ozone floor.
    """
    fleet, one = _direct_scenario("fleet_scenario"), _direct_scenario("unit_scenario")
    if fleet:
        _direct_run("check_e_bound", "OTHER", "1 24 PERIOD", *_engine_rates(fleet),
                    ["   RECTABLE  1 FIRST", "   RECTABLE  24 FIRST", "   PLOTFILE  1 ALL FIRST plot_1h.plt",
                     "   PLOTFILE  24 ALL FIRST plot_24h.plt", "   PLOTFILE  PERIOD ALL plot_period.plt"], rerun)
    if not one:
        return
    rates, factors = _engine_rates(one, _window_engine(one)[0])
    _direct_run("check_t_bound", "NO2", "1", rates, factors, RANKED_TABLES, rerun)
    unit = aermod.load_unit("unit")
    ozone = _ozone_input(post.Clock(unit["dates"], flags=unit["flags"]), rates)
    _direct_run("check_olm", "NO2", "1", rates, factors, RANKED_TABLES, rerun, olm=ozone | {"no_ozone_floor": True})
    _direct_run("check_olm_floor", "NO2", "1", rates, factors, RANKED_TABLES, rerun, olm=ozone)


def _compare(name: str, native: np.ndarray, rebuilt: np.ndarray) -> None:
    """One row of group 4: AERMOD's own table against the same statistic from the unit responses, at every receptor."""
    worst = float(np.max(np.abs(rebuilt - native) / np.maximum(native, 1e-6)))
    record("direct AERMOD runs", name, worst < config.load("checks")["direct_runs"]["rel_tol"],
           f"largest relative difference over {len(native):,} receptors {worst:.1e}; highest receptor {native.max():.2f} native, {rebuilt.max():.2f} from unit responses")


def _left_out(key: str, runs: str) -> None:
    """The row of group 4 for the direct runs of a case that names no scenario for them."""
    record("direct AERMOD runs", runs, None, f"not run: direct_runs.{key} in config/checks.toml names no scenario")


def fleet_run(unit: dict, clock) -> None:
    """Group 4, the scenario with every engine: highest hour, highest calendar-day 24 hours and period mean."""
    work, name = _run_folder("check_e_bound"), _direct_scenario("fleet_scenario")
    if name is None:
        _left_out("fleet_scenario", "every engine")
        return
    series = post.scenario_series(name, "NOx", unit, clock)
    _compare(f"{name}, highest 1-hour value", _plot_values(work / "plot_1h.plt"), series.max(axis=0))
    _compare(f"{name}, highest calendar-day 24-hour average", _plot_values(work / "plot_24h.plt"), post.daily_means(series, clock).max(axis=0))
    _compare(f"{name}, period mean over valid hours", _plot_values(work / "plot_period.plt"),
             series[clock.valid].sum(axis=0, dtype=np.float64) / clock.valid.sum())


def screened_engine(unit: dict) -> None:
    """Group 5, the refined model against the screening: one engine alone, highest hour of the whole record.

    The screening was run for one engine of the row (``screening.unit``), so
    the comparison is made for that engine and the others are reported. Raises
    DataError when the screening table does not have one row for the load.
    """
    g = "screening against the refined model"
    site = config.site()
    load = config.load("aermod")["loads"]["governing_percent"]["NOx"]
    rate = post.rates()["gen"][load]["NOx"]
    ids = [u["id"] for u in site["generator"]["unit"]]
    screened_id = site["screening"]["unit"]
    k_screened = ids.index(screened_id)
    each = [float(rate * unit["chi"][aermod.source_id(n, load)].max()) for n in range(1, len(ids) + 1)]
    table = config.RESULTS / "screening_by_load.csv"
    try:
        rows = [float(r["max_1h_nox_ug_m3"]) for r in config.read_csv(table) if int(r["load_percent"]) == load]
    except (KeyError, ValueError) as error:
        raise config.DataError(f"{table.name}: load_percent and max_1h_nox_ug_m3 have to be numbers in every row used ({error})") from error
    if len(rows) != 1:
        raise config.DataError(f"{table.name}: rows for {load}% load: {len(rows)}, and the comparison needs one")
    screened = rows[0]
    if not np.isfinite(screened):
        raise config.DataError(f"{table.name}: max_1h_nox_ug_m3 for {load}% load is {screened}, and the comparison needs a finite value")
    others = [i for k, i in enumerate(ids) if k != k_screened]
    record(g, f"the screened engine ({screened_id}) at {report.load_text(load)}, highest 1-hour NOx", each[k_screened] <= screened,
           f"refined {each[k_screened]:,.0f} ug/m3, screening {screened:,.0f} ug/m3")
    if not others:
        return
    record(g, f"the other engines against the screening of {screened_id}", None,
           "refined " + ", ".join(f"{v:,.0f}" for k, v in enumerate(each) if k != k_screened)
           + f" ug/m3 for {', '.join(others[:-1])}{' and ' if others[:-1] else ''}{others[-1]}, screening {screened:,.0f}. "
           + ("The screening of one engine does not bound an engine at the end of the row." if max(each) > screened else "All below the screening value."))


def _window_case(number: int) -> str:
    """The case of the runs in the test window in words, for the engine of that number."""
    return f"engine {number} in the test window{' with the boiler' if inventory.has_boiler() else ''}"


def engine_in_window(unit: dict, clock) -> None:
    """Group 4, one engine in the test window plus the boiler, as NO2 with total conversion."""
    name = _direct_scenario("unit_scenario")
    if name is None:
        _left_out("unit_scenario", "one engine in the test window")
        return
    number, _ = _window_engine(name)
    series = post.scenario_series(name, "NOx", unit, clock, engine=number)
    _compare(f"{_window_case(number)}, total conversion, {EIGHTH_HIGHEST}",
             _plot_values(_run_folder("check_t_bound") / "plot_8th.plt"), post.design_value_98(series, clock)[0])


def ozone_limiting(unit: dict, clock) -> None:
    """Group 4, AERMOD's own ozone-limiting method against the same method applied to the unit responses.

    AERMOD raises the ozone of stable hours to a floor (the lower of 40 ppb and
    the highest ozone of the previous 24 hours, scaled by stability). The
    guidance's equation has no such floor. The first run turns the floor off,
    so that both calculations use the same ozone and must agree. The second
    run leaves it on, and what it changes is reported. The case is one engine
    in the test window with the boiler, not the cases with every engine. The
    row of ``engine_in_window`` says when a case has no such scenario.
    """
    name = _direct_scenario("unit_scenario")
    if name is None:
        return
    number, engine = _window_engine(name)
    rates, _ = _engine_rates(name, number)
    mask = clock.window(config.site()["scenarios"]["test_window_hours"]).astype(np.float32)[:, None]
    nox = np.float32(rates.pop(engine)) * np.asarray(unit["chi"][engine]) * mask
    for source, rate in rates.items():                 # the boiler, in every hour
        nox = nox + np.float32(rate) * np.asarray(unit["chi"][source])
    no2 = post.no2_olm(nox, np.float32(_in_stack_ratio()) * nox, _hourly_ozone(clock))
    eighth = post.design_value_98(no2, clock)[0]
    # For NO2, AERMOD's ranked 1-hour tables are means over the years of each year's ranked daily maxima.
    dmax = post.daily_max(no2)
    day_year = clock.year[::24]
    first = np.mean([dmax[day_year == y].max(axis=0) for y in clock.years], axis=0)

    work = _run_folder("check_olm")
    case = f"ozone-limiting method without AERMOD's ozone floor, {_window_case(number)}"
    _compare(f"{case}, {EIGHTH_HIGHEST}", _plot_values(work / "plot_8th.plt"), eighth)
    _compare(f"{case}, three-year mean of the annual highest daily maximum", _plot_values(work / "plot_1st.plt"), first)

    floor = _plot_values(_run_folder("check_olm_floor") / "plot_8th.plt")
    worst = float(np.max((floor - eighth) / np.maximum(floor, 1e-6)))
    record("direct AERMOD runs", "AERMOD's ozone floor in stable hours, same case with the floor on", None,
           f"AERMOD higher by up to {100 * worst:.1f}% at a single receptor; highest receptor {floor.max():.2f} with the floor, {eighth.max():.2f} without")


# --------------------------------------------- 6. CALPUFF and 7. pages and tables

def calpuff_reader() -> None:
    """The reader of CALPUFF's concentration file, on small synthetic files written here."""
    g = "CALPUFF comparison"
    modelled = f"{calpuff.species():<12}{1:>3}".encode("ascii")      # species name in twelve characters, then layer 1

    def framed(payload: bytes) -> bytes:
        """One unformatted record: the payload between two copies of its length."""
        return struct.pack("<i", len(payload)) + payload + struct.pack("<i", len(payload))

    def fields(moment: dt.datetime) -> tuple:
        return moment.year, moment.timetuple().tm_yday, moment.hour, 0

    def hour(start: dt.datetime, end: dt.datetime, values: list[float], species: bytes = modelled) -> bytes:
        """One hour as the program writes it: a time record, a source record and the species record with its values."""
        return (framed(struct.pack("<8i", *fields(start), *fields(end))) + framed(b"x" * 32)
                + framed(species + np.asarray(values, dtype="<f4").tobytes()))

    def day_999(values: list[float]) -> bytes:
        return (framed(struct.pack("<8i", 2021, 999, 0, 0, 2021, 1, 3, 0)) + framed(b"x" * 32)
                + framed(modelled + np.asarray(values, dtype="<f4").tobytes()))

    # The synthetic files: values in g/m3, two receptors, year 2021.
    t0, one = dt.datetime(2021, 1, 1), dt.timedelta(hours=1)
    # A header as the program writes it: declaration, number of comments, one comment, five further records.
    header = (framed(b"h" * 96) + framed(struct.pack("<i", 1)) + framed(b"c" * 132)
              + b"".join(framed(b"p" * 40) for _ in range(calpuff.HEADER_AFTER_COMMENTS)))
    first, second = hour(t0, t0 + one, [1e-6, 2e-6]), hour(t0 + one, t0 + 2 * one, [3e-6, 4e-6])
    good = header + first + second
    third = hour(t0 + 2 * one, t0 + 3 * one, [5e-6, 6e-6])
    bad = {
        "a first hour on a day of the year that does not exist": header + day_999([1e-6, 2e-6]) + second,
        "a first hour with one receptor value where two are expected": header + hour(t0, t0 + one, [1e-6]) + second,
        "a later hour on a day of the year that does not exist": good + day_999([5e-6, 6e-6]),
        "an hour that is two hours long": good + hour(t0 + 2 * one, t0 + 4 * one, [5e-6, 6e-6]),
        "a later hour with one receptor value": good + hour(t0 + 2 * one, t0 + 3 * one, [5e-6]),
        "another species": good + hour(t0 + 2 * one, t0 + 3 * one, [5e-6, 6e-6], b"SO2           1"),
        "record lengths that do not agree": good[:-4] + struct.pack("<i", 7),
        "a negative record length between two hours": good + struct.pack("<i", -5) + third,
        "a header whose comment records are not as declared": framed(b"h" * 96) + framed(struct.pack("<i", 1)) + framed(b"c" * 100) + first,
    }
    cut_short = good + framed(struct.pack("<8i", *fields(t0 + 2 * one), *fields(t0 + 3 * one))) + struct.pack("<i", 32) + b"abc"

    # Each file is written to a temporary folder, read, and removed.
    folder = Path(tempfile.mkdtemp())
    path = folder / "synthetic.con"
    try:
        path.write_bytes(good)
        ends, values = calpuff.read_con(path, 2)
        read_ok = ends == [t0 + one, t0 + 2 * one] and np.allclose(values, [[1.0, 2.0], [3.0, 4.0]])
        path.write_bytes(cut_short)
        tail_ok = len(calpuff.read_con(path, 2)[0]) == 2
        refused = []
        for name, blob in bad.items():
            path.write_bytes(blob)
            try:
                calpuff.read_con(path, 2)
            except ValueError:
                refused.append(name)
    finally:
        path.unlink(missing_ok=True)
        folder.rmdir()
    record(g, "the reader of CALPUFF's output reads a good file and the hours before an incomplete last hour", read_ok and tail_ok,
           "two hours read with their end times and values, and the same two from a file whose third hour is cut short")
    record(g, "the reader of CALPUFF's output refuses malformed files", len(refused) == len(bad),
           f"refused {len(refused)} of {len(bad)}: " + ", ".join(bad))


def calpuff_tables() -> None:
    """Consistency of the optional CALPUFF comparison, from its saved tables."""
    g = "CALPUFF comparison"
    path = config.RESULTS / "calpuff_mass_balance.csv"
    if not path.exists():
        record(g, "CALPUFF comparison", None, "not run: the calpuff step is optional and has not been run")
        return
    rows = config.read_csv(path)
    worst = max(abs(float(r["emitted_t"]) / float(r["expected_t"]) - 1.0) for r in rows)
    record(g, "mass emitted by CALPUFF equals the emission rates times the hours", worst < config.load("checks")["calpuff"]["mass_balance_rel_tol"],
           "; ".join(f"{r['year']}: {r['emitted_t']} t against {r['expected_t']} t" for r in rows))

    # The hour accounting of the comparison against the meteorology step's summary.
    hours = {r["quantity"]: int(r["value"]) for r in config.read_csv(config.RESULTS / "calpuff_hours.csv")}
    summary = {r["quantity"]: r["value"] for r in config.read_csv(config.RESULTS / "met_summary.csv")}
    same = (hours[calpuff.hours_total()] == int(summary["rows_in_file"])
            and hours[calpuff.HOURS_CALM] == int(summary["calm_hours"])
            and hours[calpuff.HOURS_COMPARED_ISC] == int(summary["valid_model_hours"]))
    record(g, "hours compared equal the hours AERMOD models", same,
           f"{hours[calpuff.HOURS_COMPARED_ISC]:,} hours compared, {int(summary['valid_model_hours']):,} hours modelled by AERMOD")

    # The correlation of the two fields must peak at zero shift and fall off on both sides.
    lags = {int(r["calpuff_hour_minus_aermod_hour"]): float(r["correlation_of_fields"]) for r in config.read_csv(config.RESULTS / "calpuff_alignment.csv")}
    record(g, "the two models' hours are lined up: their concentrations correlate best with no shift", lags[0] == max(lags.values()) and lags[0] > max(lags[-1], lags[1]),
           ", ".join(f"shift {k:+d} h: {v:.3f}" if k else f"no shift: {v:.3f}" for k, v in sorted(lags.items())))
    prime = [r for r in config.read_csv(config.RESULTS / "calpuff_prime_runs.csv")]
    stopped = [r["run"] for r in prime if not r["how_it_ended"].startswith("completed")]
    record(g, "PRIME runs that stopped before the end of their month", None,
           f"{len(stopped)} of {len(prime)}: " + (", ".join(stopped) or "none"))


def pages(found_stale: list[str]) -> None:
    """Group 7: the tables of the pages, the table step itself, and the sensitivity base case against the full run."""
    g = "pages and tables"
    record(g, "tables in the pages equal the result files as found, before any rebuild", not found_stale,
           "current" if not found_stale else "run the tables step for: " + ", ".join(found_stale))
    # The table step must leave the text between two table blocks alone, also when both are still empty.
    page = "<!-- table:screening -->\n<!-- /table -->\n\nkept text\n\n<!-- table:screening -->\n<!-- /table -->\n"
    rendered = report.render(page)
    record(g, "the table step keeps the text between two table blocks", "kept text" in rendered and rendered.count("<!-- /table -->") == 2,
           "two empty blocks filled, the sentence between them kept")

    # The sensitivity base case, on the near receptors, against the 1-hour statistics of the full run.
    # Rows of the summary are found by the words of their scenario, method and statistic labels.
    path = config.RESULTS / "sensitivity.csv"
    name = "sensitivity base case on the near receptors equals the full run"
    if path.exists():
        tol = config.load("checks")["pages"]
        base = report.sensitivity_rows()[0]
        full = {(r["scenario"], r["pollutant"], r["method"].split(",")[0]): float(r["increment_ug_m3"])
                for r in config.read_csv(config.RESULTS / "results_summary.csv")
                if "daily 1-hour maximum" in r["statistic"] or r["statistic"].startswith("highest 1-hour value")}
        rows = {"no2_tier1": ("NO2", "Tier 1"), "no2_tier2": ("NO2", "Tier 2"), "nox_highest_hour": ("NOx", "as NO2")}
        pairs = [(column["name"], float(base[f"{report.sensitivity_column(column)}_ug_m3"]), full[column["scenario"], *rows[column["statistic"]]])
                 for column in config.load("sensitivity")["columns"]]
        ok = all(close(a, b, tol["sensitivity_rel_tol"], tol["sensitivity_abs_tol_ug_m3"]) for _, a, b in pairs)
        record(g, name, ok, "; ".join(f"{label} {a:.2f} and {b:.2f}" for label, a, b in pairs))
    else:
        record(g, name, None, "not run: the sensitivity step has not been run")


def rebuild_pages() -> None:
    """Write ``results/check_report.csv`` and rebuild the pages from the result files, which must then be current.

    If they are not, the row is set to FAIL and the pages are rebuilt once
    more so that they show it.
    """
    row = dict(REBUILT)
    REPORT.append(row)
    config.write_csv(config.RESULTS / CHECK_REPORT, REPORT)
    report.build()
    stale = report.stale()
    if stale:
        row["result"], row["detail"] = "FAIL", "not current after a rebuild: " + ", ".join(stale)
        config.write_csv(config.RESULTS / CHECK_REPORT, REPORT)
        report.build()
    print(f"{row['result']}  [{row['group']}] {row['check']}: {row['detail']}")


# ------------------------------------------------------------------------ driver

def evaluate() -> list[dict]:
    """Run every check on the existing output, in the order of the report. Returns the rows of the hand calculations.

    It writes nothing in the repository and starts no model. A direct run
    without output stops it before the first check.
    """
    missing = [tag for tag in _direct_tags() if not _finished(tag)]
    if missing:
        sys.exit(f"error: no output of the direct runs {', '.join(missing)}. Run the check-runs step first.")
    REPORT.clear()
    found_stale = report.stale()            # the pages as found, before anything is rebuilt
    worked_cases()
    production_cases()
    hand_rows = hand_calculations()
    meteorology()
    unit = aermod.load_unit("unit")
    clock = post.Clock(unit["dates"], flags=unit["flags"])
    fleet_run(unit, clock)
    screened_engine(unit)
    engine_in_window(unit, clock)
    ozone_limiting(unit, clock)
    calpuff_reader()
    calpuff_tables()
    pages(found_stale)
    return hand_rows


def finish() -> None:
    """Print the count of checks, and exit with status 1 if any failed."""
    failed = [r for r in REPORT if r["result"] == "FAIL"]
    reported = [r for r in REPORT if r["result"] == "reported"]
    tested = len(REPORT) - len(reported)
    print(f"\n{tested - len(failed)} of {tested} checks pass, {len(reported)} reported only")
    if failed:
        sys.exit(1)


def _same_rows(path: Path, rows: list[dict]) -> bool:
    """True when a saved CSV file holds these rows under the same heading."""
    if not path.exists():
        return False
    with path.open(newline="", encoding="utf-8") as handle:
        return list(csv.reader(handle)) == [list(rows[0]), *([str(v) for v in row.values()] for row in rows)]


def _stale_results(hand_rows: list[dict]) -> list[str]:
    """The saved files of the checks that differ from this run.

    The last row of the saved report describes the rebuild that wrote it, which
    must have passed.
    """
    saved = {HAND_CHECKS: hand_rows, CHECK_REPORT: [*REPORT, REBUILT]}
    return [name for name, rows in saved.items() if not _same_rows(config.RESULTS / name, rows)]


def saved_ozone_table() -> None:
    """The ozone table saved by the results step against the station data."""
    path = config.RESULTS / "ozone_month_hour_ppb.csv"
    same = _same_rows(path, background.ozone_rows(background.ozone_table()))
    record("saved ozone table", "the saved ozone table equals the station data", same,
           "current" if same else f"run the results step for: {path.name}")


def validate() -> None:
    """The ``validate`` step: every check on the existing output, then the saved check results and ozone table against this run."""
    differ = _stale_results(evaluate())
    record("saved check results", "the saved check results equal this run", not differ,
           "current" if not differ else "run the check-report step for: " + ", ".join(differ))
    saved_ozone_table()
    finish()


def build_report() -> None:
    """The ``check-report`` step: every check, the result files of the checks, and the tables of the pages.

    The row on the ozone table comes after the rebuild, so it is printed and
    counted but not saved.
    """
    hand_rows = evaluate()
    replaced = _stale_results(hand_rows)
    print("check-report: " + (f"replacing {' and '.join(replaced)}, not the same as this run" if replaced else "saved check results current"))
    config.write_csv(config.RESULTS / HAND_CHECKS, hand_rows)
    rebuild_pages()
    saved_ozone_table()
    finish()
