"""Baseline concentrations from the BC air data archive.

The archive's yearly files hold hourly data for every station in the province.
The station and its years are chosen in ``config/site.toml``, with the reasons
given in the modelling plan. The statistical rules are in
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

The archive stamps each value with the end of its hour in Pacific Standard
Time, all year. ``utc_hours`` gives the values by UTC interval, for joining
them with other records. ``hourly`` gives them in the local standard time of
the site, for schedules, days and years. The reader stops at a stamp that is
used twice, and at a value that is in another unit than expected, has no
accepted validation status, or lies outside the limits of
``config/baseline.toml``.

Reads ``_raw/bc_air/<parameter>_<year>.parquet``. Writes
``results/baseline_station.csv`` and ``results/baseline_no2_by_hour.csv``, and
``results/ozone_month_hour_ppb.csv`` through ``ozone_by_month_and_hour``.
"""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import config, units
from .config import DataError

_CFG = config.load("baseline")
STATISTICS = config.load("statistics")      # daily-value rules shared with post.py

HOUR = np.timedelta64(1, "h")
MIN_QUARTER_CAPTURE_PCT = float(_CFG["capture"]["min_quarter_pct"])   # BC guideline, section 8.1.4
FILE_UNIT = {"NO2": "ppb", "O3": "ppb", "PM25": "ug/m3"}                # unit of the values in the archive files
ARCHIVE = config.load("downloads")["bc_air"]["archive_url"]           # address of one parameter and year


class NoStation(DataError):
    """A yearly archive file without a row of the baseline station."""


def _yearly_file(parameter: str, year: int) -> Path:
    return config.RAW / "bc_air" / f"{parameter}_{year}.parquet"


def _station_rows(parameter: str, year: int):
    """The rows of the baseline station in one yearly file, with the columns the reader uses, as a pandas table."""
    ems_id = config.site()["baseline"]["ems_id"]
    try:
        table = pq.read_table(_yearly_file(parameter, year),
                              columns=["DATE_PST", "EMS_ID", "RAW_VALUE", "UNIT", "INSTRUMENT", "VALIDATION_STATUS"])
        frame = table.filter(pc.equal(table["EMS_ID"], ems_id)).to_pandas()
    except FileNotFoundError as error:
        raise DataError(f"{parameter} {year}: the archive file is not there. The fetch step downloads it") from error
    except (pa.ArrowException, OSError) as error:
        raise DataError(f"{parameter} {year}: the archive file cannot be read, {str(error).splitlines()[0]}") from error
    if frame.empty:
        raise NoStation(f"{parameter} {year}: the archive file has no rows of station {ems_id}")
    if frame["RAW_VALUE"].dtype.kind not in "iuf":
        raise DataError(f"{parameter} {year}: the column RAW_VALUE of the archive file does not hold numbers")
    return frame


def _stamps(frame, year: int, name: str):
    """The archive's own stamps, each the end of an hour of the year in its standard time.

    Raises DataError for a stamp that is missing, not a plain date and time,
    off the hour, outside the year or used twice. The first hour of a year is
    stamped 01:00 on 1 January and the last one 00:00 on 1 January of the next
    year. Two instruments that report side by side also use a stamp twice, so
    the message names them.
    """
    import pandas as pd
    try:
        stamps = pd.to_datetime(frame["DATE_PST"], format="ISO8601")    # midnight stamps carry no time part
    except ValueError as error:
        raise DataError(f"{name}: a stamp is not a plain date and time in the ISO form") from error
    if stamps.isna().any():
        raise DataError(f"{name}: rows without a stamp: {int(stamps.isna().sum())}")
    if stamps.dt.tz is not None:
        raise DataError(f"{name}: the stamps carry a zone, and the archive writes them without one")
    first, last = pd.Timestamp(year, 1, 1) + HOUR, pd.Timestamp(year + 1, 1, 1)
    for wrong, what in [(stamps != stamps.dt.floor("h"), "off the hour"), ((stamps < first) | (stamps > last), "outside the year")]:
        if wrong.any():
            raise DataError(f"{name}: rows with a stamp {what}: {int(wrong.sum())}, the first {frame.loc[wrong, 'DATE_PST'].iloc[0]}")
    doubled = stamps.duplicated(keep=False)
    if doubled.any():
        instruments = ", ".join(sorted(frame.loc[doubled, "INSTRUMENT"].fillna("no name").unique()))
        raise DataError(f"{name}: rows with a stamp used more than once: {int(doubled.sum())}, the first {stamps[doubled].min()}, "
                        f"from the instruments {instruments}")
    return stamps


def _measured(frame, parameter: str, name: str):
    """The rows that hold a value. Rows without one are missing hours, whatever their unit and status.

    Raises DataError for a value in another unit than ``FILE_UNIT``, with a
    status that ``config/baseline.toml`` does not accept, or outside the
    limits set there. An infinite value is outside them too.
    """
    policy, unit = _CFG["archive"], FILE_UNIT[parameter]
    rows = frame[frame["RAW_VALUE"].notna()]
    accepted, lowest, highest = policy["accepted_status"], policy["lowest_value"], policy["highest_value"]
    for wrong, what in [(rows["UNIT"] != unit, f"not in {unit}"),
                        (~rows["VALIDATION_STATUS"].isin(accepted), f"with a validation status other than {', '.join(accepted)}"),
                        (~rows["RAW_VALUE"].between(lowest, highest), f"outside {lowest:g} to {highest:g} {unit}")]:
        if wrong.any():
            raise DataError(f"{name}: values {what}: {int(wrong.sum())}, the first at {rows.loc[wrong, 'DATE_PST'].iloc[0]}")
    return rows


def utc_hours(parameter: str, year: int):
    """Hourly values of one archive year at the baseline station, by UTC interval, as a pandas series.

    Each index entry is the hour from its start up to but not including its
    end, so a time window given in UTC can be matched with
    ``series.index.overlaps``. The year is the archive's own, in its standard
    time. Every hour of it is there in time order, and a missing one is NaN.
    Values are in the archive's unit (ppb for NO2 and O3, ug/m3 for PM2.5).
    """
    import pandas as pd
    name = f"{parameter} {year}"
    frame = _station_rows(parameter, year)
    stamps = _stamps(frame, year, name)
    measured = _measured(frame, parameter, name)

    offset = pd.Timedelta(hours=_CFG["archive"]["utc_offset_h"])
    values = pd.Series(frame["RAW_VALUE"].to_numpy(), index=stamps)
    ends = pd.date_range(pd.Timestamp(year, 1, 1) + HOUR, pd.Timestamp(year + 1, 1, 1), freq="h")
    in_utc = (ends - offset).tz_localize("UTC")
    series = pd.Series(values.reindex(ends).to_numpy(), index=pd.IntervalIndex.from_arrays(in_utc - HOUR, in_utc, closed="left"))
    series.attrs["unit"] = FILE_UNIT[parameter]
    series.attrs["validation"] = sorted(measured["VALIDATION_STATUS"].unique().tolist())
    return series


def hourly(parameter: str, year: int):
    """The values of ``utc_hours`` by the start of the hour in the local standard time of the site.

    Schedules, days, months and years are counted on this clock, which has no
    daylight time, so every day has 24 hours and hour 24 stays in its own day.
    The series covers every hour of the year, and a missing hour is NaN. For a
    site in another zone than the archive's, the hours at one end of the year
    stand in the file of the neighbouring year. They are missing when that file
    is not there or has no row of the station, as before its first year. The unit and the validation statuses are those of the file of
    the year itself.
    """
    import pandas as pd
    offset = config.site()["site"]["utc_offset_h"]
    series = utc_hours(parameter, year)
    parts = [series]
    neighbour = year + int(np.sign(_CFG["archive"]["utc_offset_h"] - offset))    # a site further east starts its year first
    if neighbour != year and _yearly_file(parameter, neighbour).exists():
        with suppress(NoStation):               # the station began in this year, or ended in it
            parts.append(utc_hours(parameter, neighbour))
    values = np.concatenate([part.to_numpy() for part in parts])
    starts = np.concatenate([part.index.left.tz_localize(None) + pd.Timedelta(hours=offset) for part in parts])
    full = pd.date_range(f"{year}-01-01 00:00", f"{year}-12-31 23:00", freq="h")
    local = pd.Series(values, index=pd.DatetimeIndex(starts)).reindex(full)
    local.attrs.update(series.attrs)
    return local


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

    Raises DataError when a quarter's data capture is below the threshold in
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
        raise DataError(f"{parameter} {year}: data capture of {min(quarters):.1f}% in one quarter is below the "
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
    A month and hour that has no value in one of the years is refused, since
    the rank assumes them all. Nothing is written.
    """
    years = config.site()["baseline"]["years"]
    stack = []
    for year in years:
        series = hourly("O3", year)
        frame = series.to_frame("o3")
        frame["month"], frame["hour"] = frame.index.month, frame.index.hour
        stack.append(frame)
    import pandas as pd
    data = pd.concat(stack)
    rank = _ozone_rank(len(years))
    table = np.zeros((12, 24))                       # month 1-12 as rows 0-11, hour-starting 0-23 as columns
    for (month, hour), group in data.groupby(["month", "hour"]):
        empty = group["o3"].groupby(group.index.year).count() == 0
        if empty.any():
            raise DataError(f"no ozone value for hour {hour:02d} of month {month} in {empty.idxmax()}")
        values = np.sort(group["o3"].dropna().to_numpy())
        if len(values) < rank:
            raise DataError(f"ozone values for hour {hour:02d} of month {month}: {len(values)}, and the rank asked for is {rank}")
        table[month - 1, hour] = values[-rank]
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
