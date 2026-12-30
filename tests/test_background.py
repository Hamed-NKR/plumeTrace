"""The reader of the BC air data archive, on synthetic yearly files."""

import numpy as np
import pandas as pd
import pytest

from plumetrace import __main__ as cli
from plumetrace import background, config, schema

STATION = config.site()["baseline"]["ems_id"]
YEAR = 2021  # daylight time began on 14 March and ended on 7 November


def rows(year=YEAR):
    """A full year of rows for the station. Each value is the count of hours since the year began."""
    ends = pd.date_range(f"{year}-01-01 01:00", f"{year + 1}-01-01 00:00", freq="h")
    # The archive leaves out the time of a midnight stamp.
    stamps = [end.strftime("%Y-%m-%d" if end.hour == 0 else "%Y-%m-%d %H:%M:%S") for end in ends]
    values = np.arange(len(ends), dtype=float)
    fields = {"DATE_PST": stamps, "EMS_ID": STATION, "RAW_VALUE": values, "UNIT": "ppb"}
    fields |= {"INSTRUMENT": "MONITOR_A", "VALIDATION_STATUS": "Level 2"}
    return pd.DataFrame(fields)


@pytest.fixture
def archive(tmp_path, monkeypatch):
    """A function that saves a table as one yearly archive file, of ozone unless another parameter is named."""
    monkeypatch.setattr(config, "RAW", tmp_path)
    # The values of rows() count the hours of a year, so the upper limit lies above them here.
    settings = config.load("baseline")
    monkeypatch.setitem(settings, "archive", settings["archive"] | {"highest_value": 9000.0})
    (tmp_path / "bc_air").mkdir()

    def save(table, year=YEAR, parameter="O3"):
        """Write the table where the reader looks for it."""
        table.to_parquet(tmp_path / "bc_air" / f"{parameter}_{year}.parquet")

    return save


def value_ending(series, stamp):
    """The value of the hour that ends at an archive stamp, looked up by its start on the local clock."""
    return series[pd.Timestamp(stamp) - pd.Timedelta(hours=1)]


def utc(text):
    """An instant given in UTC."""
    return pd.Timestamp(text, tz="UTC")


def test_first_stamp_is_the_first_hour_of_the_year(archive):
    archive(rows())
    local = background.hourly("O3", YEAR)
    assert local.index[0] == pd.Timestamp("2021-01-01 00:00")
    assert local.iloc[0] == 0.0
    hour = background.utc_hours("O3", YEAR).index[0]
    assert (hour.left, hour.right) == (utc("2021-01-01 08:00"), utc("2021-01-01 09:00"))


def test_midnight_stamp_closes_the_day_before(archive):
    table = rows()
    table["RAW_VALUE"] = 0.0
    table.loc[table["DATE_PST"] == "2021-03-05", "RAW_VALUE"] = 24.0
    table.loc[table["DATE_PST"] == "2021-03-05 01:00:00", "RAW_VALUE"] = 1.0
    archive(table)
    daily = background.hourly("O3", YEAR).groupby(lambda start: start.date()).max()
    assert daily[pd.Timestamp("2021-03-04").date()] == 24.0
    assert daily[pd.Timestamp("2021-03-05").date()] == 1.0


def test_last_stamp_of_the_year_stays_in_the_year(archive):
    archive(rows())
    local = background.hourly("O3", YEAR)
    assert local.index[-1] == pd.Timestamp("2021-12-31 23:00")
    assert local.iloc[-1] == len(local) - 1 == 8759
    # In UTC the last eight hours lie in the next year.
    left = background.utc_hours("O3", YEAR).index.left
    assert left[-1] == utc("2022-01-01 07:00")
    assert (left.year == YEAR + 1).sum() == 8


@pytest.mark.parametrize("stamp", ["2021-01-01", "2022-01-01 01:00:00"])
def test_stamp_of_another_year_is_refused(archive, stamp):
    # A file stamped by the start of the hour would begin with the first of these.
    table = rows()
    table.loc[100, "DATE_PST"] = stamp
    archive(table)
    with pytest.raises(config.DataError, match="O3 2021: rows with a stamp outside the year: 1"):
        background.hourly("O3", YEAR)


@pytest.mark.parametrize("day", ["2021-03-14", "2021-11-07"])
def test_days_of_the_daylight_change_have_24_hours(archive, day):
    archive(rows())
    hours = background.hourly("O3", YEAR)[day]
    assert hours.index.hour.tolist() == list(range(24))
    assert (np.diff(hours.to_numpy()) == 1.0).all()
    starts = background.utc_hours("O3", YEAR).index.left
    first = starts.get_loc(utc(f"{day} 08:00"))
    assert first == hours.iloc[0]


def test_stamps_in_daylight_time_are_refused(archive):
    # On a clock with daylight time the stamp 01:00 comes twice in November.
    table = rows()
    ends = pd.date_range("2021-01-01 01:00", "2022-01-01 00:00", freq="h", tz="Etc/GMT+8")
    table["DATE_PST"] = ends.tz_convert("America/Vancouver").strftime("%Y-%m-%d %H:%M:%S")
    archive(table)
    with pytest.raises(config.DataError, match="rows with a stamp used more than once: 2, the first 2021-11-07 01:00"):
        background.hourly("O3", YEAR)


@pytest.mark.parametrize("way", ["no row", "no value"])
def test_missing_hour_moves_no_other(archive, way):
    table = rows()
    row = table.index[table["DATE_PST"] == "2021-06-01 12:00:00"][0]
    if way == "no row":
        table = table.drop(index=row)
    else:
        table.loc[row, ["RAW_VALUE", "VALIDATION_STATUS"]] = [np.nan, None]
    archive(table)
    for series in (background.hourly("O3", YEAR), background.utc_hours("O3", YEAR)):
        assert len(series) == 8760
        assert np.flatnonzero(series.isna()).tolist() == [row]
        assert (series.iloc[row - 1], series.iloc[row + 1]) == (row - 1, row + 1)


@pytest.mark.parametrize("second", [5.0, 999.0, np.nan])
def test_doubled_stamp_is_refused_whatever_its_value(archive, second):
    table = rows()
    extra = table.loc[[5]].assign(RAW_VALUE=second)
    archive(pd.concat([table, extra], ignore_index=True))
    with pytest.raises(config.DataError, match="rows with a stamp used more than once: 2, the first 2021-01-01 06:00"):
        background.utc_hours("O3", YEAR)


def test_two_instruments_side_by_side_are_named(archive):
    second = rows().tail(24).assign(INSTRUMENT="MONITOR_B", RAW_VALUE=np.nan)
    archive(pd.concat([rows(), second], ignore_index=True))
    with pytest.raises(
        config.DataError, match=r"used more than once: 48, .* from the instruments MONITOR_A, MONITOR_B"
    ):
        background.hourly("O3", YEAR)


def test_midnight_written_in_two_ways_is_doubled(archive):
    table = rows()
    extra = table[table["DATE_PST"] == "2021-03-05"].assign(DATE_PST="2021-03-05 00:00:00")
    archive(pd.concat([table, extra], ignore_index=True))
    with pytest.raises(config.DataError, match="used more than once"):
        background.hourly("O3", YEAR)


def test_rows_of_another_station_are_not_doubled_stamps(archive):
    other = rows().assign(EMS_ID="0000000", RAW_VALUE=-1.0)
    archive(pd.concat([other, rows()], ignore_index=True))
    assert background.hourly("O3", YEAR).min() == 0.0


def test_rows_out_of_order_give_the_same_series(archive):
    archive(rows())
    want = background.utc_hours("O3", YEAR)
    archive(rows().sample(frac=1.0, random_state=1))
    pd.testing.assert_series_equal(background.utc_hours("O3", YEAR), want)


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"DATE_PST": "2021-01-05 03:30:00"}, "off the hour"),
        ({"DATE_PST": None}, "O3 2021: rows without a stamp: 1"),
        ({"DATE_PST": ""}, "O3 2021: rows without a stamp: 1"),
        (
            {"VALIDATION_STATUS": "Level 0"},
            "values with a validation status other than Level 2: 1, the first at 2021-01-01 08",
        ),
        ({"VALIDATION_STATUS": None}, "values with a validation status"),
        ({"UNIT": "ug/m3"}, "values not in ppb: 1"),
        ({"RAW_VALUE": np.inf}, "values outside -1 to 9000 ppb: 1"),
        ({"RAW_VALUE": -np.inf}, "values outside -1 to 9000 ppb: 1"),
        ({"RAW_VALUE": -9999.0}, "values outside -1 to 9000 ppb: 1"),
        ({"RAW_VALUE": 9999.0}, "values outside -1 to 9000 ppb: 1"),
    ],
)
def test_bad_row_stops_the_reader(archive, change, message):
    table = rows()
    table.loc[7, list(change)] = list(change.values())
    archive(table)
    with pytest.raises(config.DataError, match=message):
        background.hourly("O3", YEAR)


@pytest.mark.parametrize(("parameter", "unit", "other"), [("NO2", "ppb", "ug/m3"), ("PM25", "ug/m3", "ppb")])
def test_unit_of_each_parameter(archive, parameter, unit, other):
    archive(rows().assign(UNIT=unit), parameter=parameter)
    assert background.utc_hours(parameter, YEAR).attrs["unit"] == unit
    for wrong in (other, None):
        archive(rows().assign(UNIT=wrong), parameter=parameter)
        with pytest.raises(config.DataError, match=f"values not in {unit}: 8760"):
            background.hourly(parameter, YEAR)


def test_limits_come_from_the_configuration(archive, monkeypatch):
    table = rows()
    table.loc[7, "RAW_VALUE"] = -0.05
    archive(table)
    settings = config.load("baseline")
    policy = settings["archive"]
    monkeypatch.setitem(settings, "archive", policy | {"lowest_value": 0.0})
    with pytest.raises(config.DataError, match="values outside 0 to 9000 ppb: 1"):
        background.hourly("O3", YEAR)
    monkeypatch.setitem(settings, "archive", policy | {"highest_value": 8757.0})
    with pytest.raises(config.DataError, match="values outside -1 to 8757 ppb: 2, the first at 2021-12-31 23:00"):
        background.hourly("O3", YEAR)


def test_reading_a_little_below_zero_is_kept(archive):
    table = rows()
    table.loc[7, "RAW_VALUE"] = -0.05
    archive(table)
    assert background.hourly("O3", YEAR).iloc[7] == -0.05


def test_accepted_status_comes_from_the_configuration(archive, monkeypatch):
    settings = config.load("baseline")
    monkeypatch.setitem(settings, "archive", settings["archive"] | {"accepted_status": ["Level 1"]})
    archive(rows().assign(VALIDATION_STATUS="Level 1"))
    assert background.hourly("O3", YEAR).attrs["validation"] == ["Level 1"]
    archive(rows())
    with pytest.raises(config.DataError, match="status other than Level 1"):
        background.hourly("O3", YEAR)


def test_statistics_name_the_status_of_the_values_only(archive):
    table = rows()
    table.loc[7, ["RAW_VALUE", "UNIT", "VALIDATION_STATUS"]] = [np.nan, None, "Level 0"]
    archive(table)
    found = background.yearly_statistics("O3", YEAR)
    assert found["validation"] == "Level 2"
    assert found["valid_days"] == 365


@pytest.mark.parametrize("stamp", ["01/05/2021 03:00", "24:00", "2021-01-01 08:00:00-08:00"])
def test_stamp_in_another_form_is_refused(archive, stamp):
    table = rows()
    table.loc[7, "DATE_PST"] = stamp
    archive(table)
    with pytest.raises(config.DataError, match="O3 2021: a stamp is not a plain date and time"):
        background.hourly("O3", YEAR)


def test_stamps_with_a_zone_are_refused(archive):
    table = rows()
    ends = pd.date_range("2021-01-01 01:00", "2022-01-01 00:00", freq="h")
    table["DATE_PST"] = ends.strftime("%Y-%m-%d %H:%M:%S-08:00")
    archive(table)
    with pytest.raises(config.DataError, match="O3 2021: the stamps carry a zone"):
        background.hourly("O3", YEAR)


def test_file_without_the_station_is_refused(archive):
    archive(rows().assign(EMS_ID="0000000"))
    with pytest.raises(config.DataError, match=f"has no rows of station {STATION}"):
        background.hourly("O3", YEAR)


def test_leap_year_has_its_extra_day(archive):
    archive(rows(2020), 2020)
    local = background.hourly("O3", 2020)
    assert len(local) == 8784
    assert value_ending(local, "2020-03-01 00:00") == value_ending(local, "2020-02-29 23:00") + 1


def test_window_in_utc_meets_the_hours_it_touches(archive):
    # 18:30 to 03:30 daylight time on 12 May 2021 is 17:30 to 02:30 standard time.
    archive(rows())
    series = background.utc_hours("O3", YEAR)
    window = pd.Interval(utc("2021-05-13 01:30"), utc("2021-05-13 10:30"), closed="left")
    found = series[series.index.overlaps(window)]
    assert len(found) == 10
    assert found.iloc[0] == value_ending(background.hourly("O3", YEAR), "2021-05-12 18:00")
    # An hour that ends where the window begins has no part in it, and each instant is in one hour.
    window = pd.Interval(utc("2021-05-13 02:00"), utc("2021-05-13 03:00"), closed="left")
    assert series.index.overlaps(window).sum() == 1
    assert series.index[series.index.contains(utc("2021-05-13 02:00"))].left.tolist() == [utc("2021-05-13 02:00")]


def test_site_in_the_next_zone_reads_its_own_clock(archive, monkeypatch):
    archive(rows())
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"site": site["site"] | {"utc_offset_h": -7}})
    local = background.hourly("O3", YEAR)
    # The archive's year begins at 01:00 there. The hour before is in the file of the year before.
    assert np.isnan(local.iloc[0])
    assert local.iloc[1] == 0.0
    assert local.index[-1] == pd.Timestamp("2021-12-31 23:00")


@pytest.mark.parametrize(("offset", "neighbour", "edge", "value"), [(-7, 2020, 0, 8783.0), (-9, 2022, -1, 0.0)])
def test_edge_of_the_year_comes_from_the_neighbouring_file(archive, monkeypatch, offset, neighbour, edge, value):
    archive(rows())
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"site": site["site"] | {"utc_offset_h": offset}})
    alone = background.hourly("O3", YEAR)
    archive(rows(neighbour).assign(VALIDATION_STATUS="Level 1"), neighbour)
    monkeypatch.setitem(config.load("baseline")["archive"], "accepted_status", ["Level 1", "Level 2"])
    local = background.hourly("O3", YEAR)
    # The last hour of 2020, a leap year, has the value 8783, and the first hour of 2022 the value 0.
    assert np.isnan(alone.iloc[edge])
    assert local.iloc[edge] == value
    assert local.drop(local.index[edge]).equals(alone.drop(alone.index[edge]))
    assert len(local) == 8760
    assert local.attrs["validation"] == ["Level 2"]


def test_site_on_the_clock_of_the_archive_reads_one_file(archive):
    archive(rows())
    archive(rows(2020).assign(UNIT="another unit"), 2020)
    archive(rows(2022).assign(UNIT="another unit"), 2022)
    assert background.hourly("O3", YEAR).notna().all()


def test_ozone_of_the_last_hour_of_a_month_stays_in_the_month(archive, monkeypatch):
    table = rows()
    table["RAW_VALUE"] = 0.0
    table.loc[table["DATE_PST"] == "2021-02-01", "RAW_VALUE"] = 50.0
    archive(table)
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"baseline": site["baseline"] | {"years": [YEAR]}})
    ozone = background.ozone_table()
    assert ozone[0, 23] == 50.0
    assert np.count_nonzero(ozone) == 1


def test_unusable_station_file_ends_the_step_without_a_traceback(archive, monkeypatch, capsys):
    monkeypatch.setitem(config.load("baseline")["parameters"], "statistics", ["NO2"])
    monkeypatch.setattr(config, "RESULTS", config.RAW)
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"baseline": site["baseline"] | {"years": [YEAR]}})
    table = rows()
    table.loc[5, "DATE_PST"] = table.loc[4, "DATE_PST"]
    archive(table, parameter="NO2")
    assert cli.main(["plumetrace", "baseline"]) == 1
    assert capsys.readouterr().err == (
        "error: baseline: NO2 2021: rows with a stamp used more than once: 2, the first 2021-01-01 05:00:00, "
        "from the instruments MONITOR_A\n"
    )


def test_ozone_table_needs_every_year_for_each_month_and_hour(archive, monkeypatch):
    years = [2021, 2022, 2023]
    for year in years:
        table = rows(year)
        table["RAW_VALUE"] += year - 2021
        table.loc[23, "RAW_VALUE"] = np.nan
        archive(table, year)
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"baseline": site["baseline"] | {"years": years}})
    # The highest values of this hour in January are 743, 744 and 745. A missing value takes no rank.
    assert background.ozone_table()[0, 23] == 744.0
    table = rows(2022)
    archive(table[~table["DATE_PST"].str.match(r"2022-06-\d\d 04:")], 2022)
    with pytest.raises(config.DataError, match="no ozone value for hour 03 of month 6 in 2022"):
        background.ozone_table()


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("utc_offset_h", -7),
        ("accepted_status", []),
        ("accepted_status", ["Level 2", "Level 2"]),
        ("lowest_value", 1.0),
        ("highest_value", 0.0),
    ],
)
def test_schema_refuses_a_wrong_archive_setting(key, value):
    settings = config.load("baseline")
    assert schema.file_problems("baseline", settings) == []
    wrong = settings | {"archive": settings["archive"] | {key: value}}
    (problem,) = schema.file_problems("baseline", wrong)
    assert f"archive.{key}" in problem


def test_missing_archive_file_is_named(archive):
    with pytest.raises(config.DataError, match="O3 2021: the archive file is not there"):
        background.utc_hours("O3", YEAR)


def test_archive_file_without_a_column_is_refused(archive):
    archive(rows().drop(columns="INSTRUMENT"))
    with pytest.raises(config.DataError, match=r"O3 2021: the archive file cannot be read, .*INSTRUMENT"):
        background.utc_hours("O3", YEAR)


def test_file_that_is_no_table_is_refused(archive, tmp_path):
    (tmp_path / "bc_air" / f"O3_{YEAR}.parquet").write_bytes(b"not a table")
    with pytest.raises(config.DataError, match="O3 2021: the archive file cannot be read"):
        background.utc_hours("O3", YEAR)


def test_values_written_as_text_are_refused(archive):
    archive(rows().astype({"RAW_VALUE": str}))
    with pytest.raises(config.DataError, match="RAW_VALUE of the archive file does not hold numbers"):
        background.utc_hours("O3", YEAR)


def test_ozone_table_needs_as_many_values_as_the_rank(archive, monkeypatch):
    table = rows()
    table.loc[table["DATE_PST"].str.match(r"2021-06-(?!15)\d\d 04:"), "RAW_VALUE"] = np.nan
    archive(table)
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"baseline": site["baseline"] | {"years": [YEAR]}})
    monkeypatch.setattr(background, "_ozone_rank", lambda years: 2)
    with pytest.raises(config.DataError, match=r"ozone values for hour 03 of month 6: 1, and the rank asked for is 2"):
        background.ozone_table()


def test_file_that_may_not_be_read_is_named(archive, monkeypatch):
    def locked(*args, **kwargs):
        raise PermissionError("access is denied")

    monkeypatch.setattr(background.pq, "read_table", locked)
    with pytest.raises(config.DataError, match="O3 2021: the archive file cannot be read, access is denied"):
        background.utc_hours("O3", YEAR)


def test_neighbouring_file_without_the_station_leaves_the_edge_missing(archive, monkeypatch):
    archive(rows())
    archive(rows(2020).assign(EMS_ID="another station"), 2020)
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"site": site["site"] | {"utc_offset_h": -7}})
    local = background.hourly("O3", YEAR)
    assert np.isnan(local.iloc[0])
    assert local.iloc[1:].notna().all()


def test_unusable_neighbouring_file_is_refused(archive, monkeypatch):
    archive(rows())
    archive(rows(2020).assign(UNIT="another unit"), 2020)
    site = config.site()
    monkeypatch.setattr(config, "site", lambda: site | {"site": site["site"] | {"utc_offset_h": -7}})
    with pytest.raises(config.DataError, match="O3 2020: values not in ppb"):
        background.hourly("O3", YEAR)
