"""Baseline concentrations from the BC air data archive.

The archive's yearly files hold validated hourly data for every station in
the province. The station and its years are chosen in ``config/site.toml``,
with the reasons given in the modelling plan; the statistical rules are in
``config/baseline.toml``. Baseline values follow the BC guideline (section
8.1.4) and its NO2 guidance (section 3.3.2):

* 1-hour NO2: the annual 98th percentile of the daily 1-hour maximum;
* 24-hour PM2.5: the annual 98th percentile of the daily average;
* annual: the mean of the hourly values of the year.

A day counts when enough of its hours are valid (``daily.min_valid_hours`` in ``config/statistics.toml``).
The rank that stands for the 98th percentile follows the count of valid days.
A year whose data capture is below the threshold in any quarter is refused, as
the guideline recommends. The baseline year is the most recent one, as the
guideline says, except for 1-hour NO2, where the mean of all the years matches
the form of the objective.

Reads ``_raw/bc_air/<parameter>_<year>.parquet``. Writes
``results/baseline_station.csv`` and ``results/baseline_no2_by_hour.csv``, and
``results/ozone_month_hour_ppb.csv`` through ``ozone_by_month_and_hour``.
"""

from __future__ import annotations

import numpy as np
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import config, units

_CFG = config.load("baseline")
STATISTICS = config.load("statistics")      # daily-value rules shared with post.py

MIN_QUARTER_CAPTURE_PCT = float(_CFG["capture"]["min_quarter_pct"])   # BC guideline, section 8.1.4
ARCHIVE = config.load("downloads")["bc_air"]["archive_url"]           # address of one parameter and year


def hourly(parameter: str, year: int):
    """Hourly values of one parameter and year at the baseline station, as a pandas series.

    The archive stamps each value with the end of its hour in Pacific Standard
    Time. The index returned is the start of the hour, so that hour 24 stays in
    its own day. The series covers every hour of the year; missing hours are NaN.
    Values are in the archive's unit (ppb for NO2 and O3, ug/m3 for PM2.5).
    """
    import pandas as pd
    ems_id = config.site()["baseline"]["ems_id"]
    table = pq.read_table(config.RAW / "bc_air" / f"{parameter}_{year}.parquet",
                          columns=["DATE_PST", "EMS_ID", "RAW_VALUE", "UNIT", "VALIDATION_STATUS"])
    table = table.filter(pc.equal(table["EMS_ID"], ems_id))
    frame = table.to_pandas()
    stamp = pd.to_datetime(frame["DATE_PST"], format="mixed") - pd.Timedelta(hours=1)   # midnight stamps carry no time part

    # One value per hour of the calendar year, in time order; a repeated stamp keeps its first value.
    series = pd.Series(frame["RAW_VALUE"].to_numpy(), index=stamp).sort_index()
    series = series[series.index.year == year]
    full = pd.date_range(f"{year}-01-01 00:00", f"{year}-12-31 23:00", freq="h")
    series = series[~series.index.duplicated()].reindex(full)
    series.attrs["unit"] = frame["UNIT"].iloc[0] if len(frame) else ""
    series.attrs["validation"] = sorted(frame["VALIDATION_STATUS"].dropna().unique().tolist())
    return series


def percentile_rank(valid_days: int) -> int:
    """Which highest daily value is the annual 98th percentile, by the count of valid days.

    The national guidance for the achievement statistics sets the rank in
    steps of fifty days: the eighth highest for 351 to 366 valid days, the
    seventh for 301 to 350, and so on down to the highest for 50 or fewer.
    """
    step = STATISTICS["daily"]["p98_rank_step_days"]
    return max(1, -(-valid_days // step))           # ceiling division, at least the highest value


def _p98(values: np.ndarray) -> float:
    """The annual 98th percentile of daily values, NaN days left out; NaN when no day is valid."""
    values = values[~np.isnan(values)]
    return float(np.sort(values)[-percentile_rank(len(values))]) if len(values) else float("nan")


def yearly_statistics(parameter: str, year: int) -> dict:
    """Baseline statistics of one year in ug/m3, with data capture in percent.

    Raises ValueError when a quarter's data capture is below the threshold in
    ``config/baseline.toml``.
    """
    series = hourly(parameter, year)
    # The archive gives NO2 in ppb; the BC NO2 guidance fixes the factor to ug/m3.
    factor = units.NO2_UG_M3_PER_PPB if parameter == "NO2" else 1.0
    values = series.to_numpy() * factor

    # Days as rows of 24 hours (hour-starting, 00 to 23). A day without enough
    # valid hours gives NaN for its maximum and its mean; the mean of a valid
    # day divides by its own count of valid hours.
    days = values.reshape(-1, 24)
    enough = (~np.isnan(days)).sum(axis=1) >= STATISTICS["daily"]["min_valid_hours"]
    daily_max = np.where(enough, np.nanmax(np.where(np.isnan(days), -np.inf, days), axis=1), np.nan)
    daily_mean = np.where(enough, np.nansum(days, axis=1) / np.maximum((~np.isnan(days)).sum(axis=1), 1), np.nan)

    # Data capture by calendar quarter, and the 98th percentile of each hour of the day across the year.
    quarters = [units.PERCENT * np.mean(~np.isnan(series[series.index.quarter == q].to_numpy())) for q in (1, 2, 3, 4)]
    hour_of_day = [_p98(days[:, h]) for h in range(24)]
    if min(quarters) < MIN_QUARTER_CAPTURE_PCT:
        raise ValueError(f"{parameter} {year}: data capture of {min(quarters):.1f}% in one quarter is below the "
                         f"{MIN_QUARTER_CAPTURE_PCT:.0f}% the guideline recommends for a baseline year")
    return {
        "parameter": parameter, "year": year, "unit": "ug/m3",
        "validation": "; ".join(series.attrs["validation"]),
        "capture_pct": round(units.PERCENT * float(np.mean(~np.isnan(values))), 1),
        "lowest_quarter_capture_pct": round(min(quarters), 1),
        "valid_days": int(enough.sum()),
        "p98_rank": percentile_rank(int(enough.sum())),
        "p98_daily_max_1h": round(_p98(daily_max), 2),
        "p98_daily_mean": round(_p98(daily_mean), 2),
        "annual_mean": round(float(np.nanmean(values)), 2),
        "max_1h": round(float(np.nanmax(values)), 2),
        "hour_of_day_p98": [round(v, 2) for v in hour_of_day],
    }


def _ozone_rank(n_years: int) -> int:
    """Rank of the month-and-hour ozone value: the second highest over enough years, else the highest."""
    oz = _CFG["ozone"]
    return oz["rank"] if n_years >= oz["rank_min_years"] else oz["rank_fewer_years"]


def ozone_table() -> np.ndarray:
    """Ozone in ppb for each month and hour of the day, for the ozone-limiting method.

    The NO2 guidance (Appendix C) lets an applicant build the ozone data set
    from a representative station: one value for each hour of the day in each
    month, the second highest of that month and hour over three or more years
    of data, or the highest when fewer years are used. The array returned has
    twelve rows and twenty-four columns, the column being the hour's start.
    Nothing is written.
    """
    years = config.site()["baseline"]["years"]
    stack = []
    for year in years:
        series = hourly("O3", year)
        frame = series.to_frame("o3")
        frame["month"], frame["hour"] = frame.index.month, frame.index.hour
        stack.append(frame)
    import pandas as pd
    data = pd.concat(stack).dropna()
    rank = _ozone_rank(len(years))
    table = np.zeros((12, 24))                         # month 1-12 as rows 0-11, hour-starting 0-23 as columns
    for (month, hour), group in data.groupby(["month", "hour"]):
        table[month - 1, hour] = np.sort(group["o3"].to_numpy())[-rank]
    return table


def ozone_rows(table: np.ndarray) -> list[dict]:
    """The rows of ``results/ozone_month_hour_ppb.csv``: one month each, in ppb with one decimal."""
    return [{"month": m + 1, **{f"h{h:02d}": round(float(table[m, h]), 1) for h in range(24)}} for m in range(12)]


def ozone_by_month_and_hour() -> np.ndarray:
    """The array of ``ozone_table``, also written to ``results/ozone_month_hour_ppb.csv``."""
    table = ozone_table()
    config.write_csv(config.RESULTS / "ozone_month_hour_ppb.csv", ozone_rows(table))
    return table


def _baseline_year(per_year: list[dict]) -> dict:
    """The statistics of the baseline year, chosen by ``year.rule`` in config/baseline.toml."""
    rule = _CFG["year"]["rule"]
    if rule == "latest":
        return max(per_year, key=lambda s: s["year"])
    raise ValueError(f"baseline: unknown year.rule {rule!r}")


def build() -> dict:
    """Write the baseline table and return the values used with the model results.

    The dictionary returned is keyed by parameter ("NO2", "PM25"). It holds the
    baseline year's statistics, the mean over the years of the 1-hour NO2
    statistic, and the hour-of-day 98th percentiles averaged over the years,
    all in ug/m3.
    """
    base = config.site()["baseline"]
    rows, out = [], {}
    for parameter in _CFG["parameters"]["statistics"]:
        per_year = [yearly_statistics(parameter, y) for y in base["years"]]
        for stats in per_year:
            rows.append({k: v for k, v in stats.items() if k != "hour_of_day_p98"})
        chosen = _baseline_year(per_year)
        out[parameter] = {
            "p98_daily_max_1h": chosen["p98_daily_max_1h"],
            "p98_daily_mean": chosen["p98_daily_mean"],
            "annual_mean": chosen["annual_mean"],
            "three_year_p98_daily_max_1h": round(float(np.mean([s["p98_daily_max_1h"] for s in per_year])), 2),
            "hour_of_day_p98": [round(float(np.mean([s["hour_of_day_p98"][h] for s in per_year])), 2) for h in range(24)],
        }
        print(f"baseline: {parameter} at {base['station']}: " + ", ".join(
            f"{s['year']}: p98 daily max {s['p98_daily_max_1h']}, p98 daily mean {s['p98_daily_mean']}, "
            f"mean {s['annual_mean']} (capture {s['capture_pct']}%)" for s in per_year))
    config.write_csv(config.RESULTS / "baseline_station.csv", rows)

    # The NO2 baseline by hour of the day: one column per year and the mean that the results use.
    by_hour = {s["year"]: s["hour_of_day_p98"] for s in [yearly_statistics("NO2", y) for y in base["years"]]}
    config.write_csv(config.RESULTS / "baseline_no2_by_hour.csv",
                     [{"hour_starting": h, **{f"p98_{y}_ug_m3": by_hour[y][h] for y in by_hour}, "mean_used_ug_m3": out["NO2"]["hour_of_day_p98"][h]}
                      for h in range(24)])
    return out
