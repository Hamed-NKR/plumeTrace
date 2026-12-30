"""The configuration schema, which states what every key of ``config/`` may hold.

``SCHEMA`` describes each file key by key, with the type, the unit, the allowed
range and whether the key is required. ``validate()`` reads a configuration
folder and raises ``ConfigError`` with one sentence for each problem, which
names the file, the key and the reason. Nothing is filled in. A missing key is
an error, or for an optional key it stays missing.

A further case has ``case.toml`` in the place of ``site.toml``, with the same
keys and the list ``own_settings`` of the topics that it keeps in its own
folder. The files that it shares are checked together with its own.

The schema has a version of its own. ``site.toml`` states the version it was
written for in a top-level ``schema_version``, and any other version is
refused.

Limits are physical bounds or the values that a program or this package
accepts. They catch a slip such as a wrong unit or sign. They do not say that
a value is right for the case.
"""

from __future__ import annotations

import calendar
import datetime as dt
import itertools
import json
import math
import re
import string
import sys
import tomllib
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from fractions import Fraction
from pathlib import Path
from typing import Any

from . import config, units

SCHEMA_VERSION = 1

Problems = Iterator[tuple[str, str]]


class ConfigError(ValueError):
    """The configuration cannot be used. The message holds one line per problem."""


# ---------------------------------------------------------------- kinds of value


def _shown(value: Any) -> str:
    """A value as it reads in TOML, cut short when it is long."""
    text = {True: "true", False: "false"}[value] if isinstance(value, bool) else repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _one_of(choices: tuple[Any, ...]) -> str:
    return ("one of " if len(choices) > 1 else "") + ", ".join(map(repr, choices))


def _type_of(value: Any) -> str:
    names = {
        bool: "true or false",
        int: "a whole number",
        float: "a number",
        str: "a text",
        list: "a list",
        dict: "a table",
    }
    return names.get(type(value), "a date or time")


def _under(key: str, name: str) -> str:
    """The dotted path of a key inside a table, with quotes where TOML needs them."""
    name = name if re.fullmatch(r"[A-Za-z0-9_-]+", name) else json.dumps(name, ensure_ascii=False)
    return f"{key}.{name}" if key else name


@dataclass(frozen=True)
class Number:
    """A number with its unit ("-" when it has none) and its limits.

    ``low`` and ``high`` are allowed values, ``above`` and ``below`` are not.
    ``decimals`` is set for a value that a model input holds rounded, so that
    the model and the package work with the same number.
    A whole number is accepted where a decimal one is expected, but not the
    other way round.
    """

    unit: str
    low: float | None = None
    high: float | None = None
    above: float | None = None
    below: float | None = None
    whole: bool = False
    decimals: int | None = None
    choices: tuple[int, ...] = ()
    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        if isinstance(value, bool) or not isinstance(value, int if self.whole else (int, float)):
            yield key, f"must be {'a whole number' if self.whole else 'a number'}, not {_type_of(value)}"
        elif not -sys.float_info.max <= value <= sys.float_info.max:
            yield key, "must be a finite number"
        elif self.choices and value not in self.choices:
            yield key, f"must be {_one_of(self.choices)}, not {value}"
        elif limit := self._limit_broken(value):
            yield key, f"must be {limit}{self._after_number()}, not {value}"
        elif self.decimals is not None and round(value, self.decimals) != value:
            most = "1 decimal" if self.decimals == 1 else f"{self.decimals} decimals"
            yield key, f"must have at most {most}, as the model input does, not {value}"

    def _after_number(self) -> str:
        """The unit as it follows a number. A unit in words goes into brackets."""
        if self.unit == "-":
            return ""
        return f" ({self.unit})" if " " in self.unit else f" {self.unit}"

    def _limit_broken(self, value: float) -> str:
        if self.low is not None and value < self.low:
            return f"at least {self.low}"
        if self.high is not None and value > self.high:
            return f"at most {self.high}"
        if self.above is not None and value <= self.above:
            return f"above {self.above}"
        if self.below is not None and value >= self.below:
            return f"below {self.below}"
        return ""


@dataclass(frozen=True)
class Text:
    """A text that is not empty.

    ``choices`` lists the allowed texts. ``pattern`` is matched against the
    whole text and ``form`` says in words what it asks for. ``fields`` names
    the ``{field}`` parts that the code fills in, each with an example of what
    it puts there. Any other field is refused, so with an empty ``fields`` the
    text cannot have one. A format such as ``{field:03d}``
    has to suit the example, and with ``all_fields`` each field has to be
    there. ``becomes`` is the kind of text that the filled one has to be.
    """

    choices: tuple[str, ...] = ()
    pattern: str = ""
    form: str = ""
    fields: dict[str, float | str] | None = None
    all_fields: bool = False
    becomes: Text | None = None
    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        if not isinstance(value, str):
            yield key, f"must be a text, not {_type_of(value)}"
        elif not value.strip():
            yield key, "must not be empty"
        elif self.choices and value not in self.choices:
            yield key, f"must be {_one_of(self.choices)}, not {_shown(value)}"
        elif self.pattern and not re.fullmatch(self.pattern, value):
            yield key, f"must be {self.form}, not {_shown(value)}"
        elif self.fields is not None:
            yield from self._field_problems(key, value, self.fields)

    def _field_problems(self, key: str, value: str, fields: dict[str, float | str]) -> Problems:
        listed = " and ".join(f"{{{name}}}" for name in fields)
        try:
            parts = [(name, form) for _, name, form, _ in string.Formatter().parse(value) if name is not None]
        except ValueError:
            yield key, f"has braces that do not pair up in {_shown(value)}"
            return
        used = {name for name, _ in parts}
        unknown = sorted(used - fields.keys())
        for name in (name.encode("unicode_escape").decode() for name in unknown):
            yield (
                key,
                f"uses the field {{{name}}}, and only {listed} can be filled in"
                if fields
                else f"uses the field {{{name}}}, and nothing is filled in here",
            )
        if self.all_fields and fields.keys() - used:
            yield key, f"must contain {listed}, which {_shown(value)} does not"
        if unknown:
            return
        if any("{" in (form or "") for _, form in parts):
            yield key, f"has a field inside the format of another one in {_shown(value)}"
            return
        if any(isinstance(fields[name], str) and "." in (form or "") for name, form in parts):
            yield key, f"has a format that cuts its text short in {_shown(value)}"
            return
        if any(re.search(r"\d{3}", form or "") for _, form in parts):
            yield key, f"has a format wider than 99 characters in {_shown(value)}"
            return
        try:
            filled = value.format(**fields)
        except ValueError, TypeError, LookupError, AttributeError:
            yield key, f"has a format that does not suit its field in {_shown(value)}"
            return
        if self.becomes:
            for _, reason in self.becomes.problems(key, filled):
                yield key, f"gives {_shown(filled)}, which {reason.partition(', not ')[0]}"


@dataclass(frozen=True)
class Flag:
    """True or false."""

    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        if not isinstance(value, bool):
            yield key, f"must be true or false, not {_type_of(value)}"


@dataclass(frozen=True)
class Row:
    """A list whose items are all of one kind.

    ``count`` is the smallest and the largest number of items, with None for no
    upper limit. ``first`` and ``last`` are the kinds of the item at that end,
    in place of ``item`` for the first and on top of it for the last.
    ``needs`` lists items that the code looks for. ``rising`` asks for each
    number to be larger than the one before, and ``unbroken`` for whole numbers
    that go up by one. ``distinct`` refuses a repeated
    item, compared by its ``id`` or ``name`` when the items are tables.
    """

    item: Kind
    count: tuple[int, int | None] = (1, None)
    first: Kind | None = None
    last: Kind | None = None
    needs: tuple[str, ...] = ()
    rising: bool = False
    unbroken: bool = False
    distinct: bool = False
    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        if not isinstance(value, list):
            yield key, f"must be a list, not {_type_of(value)}"
            return
        fewest, most = self.count
        if len(value) < fewest or (most is not None and len(value) > most):
            wanted = f"{fewest}" if fewest == most else f"{fewest} or more" if most is None else f"{fewest} to {most}"
            yield key, f"must have {wanted} {'item' if wanted == '1' else 'items'}, not {len(value)}"
        found = [
            problem
            for i, item in enumerate(value, start=1)
            for problem in (self.first if self.first and i == 1 else self.item).problems(f"{key} (item {i})", item)
        ]
        if self.last and value and not found:
            found = list(self.last.problems(f"{key} (last item)", value[-1]))
        yield from found
        if found:
            return
        for wanted in self.needs:
            if wanted not in value:
                yield key, f"must contain {_shown(wanted)}, not only {_shown(value)}"
        if self.rising and any(b <= a for a, b in itertools.pairwise(value)):
            yield key, f"must rise from each number to the next, not {_shown(value)}"
        if self.unbroken and any(b != a + 1 for a, b in itertools.pairwise(value)):
            yield key, f"must go up by one from each item to the next, not {_shown(value)}"
        if self.distinct:
            names = [item.get("id", item.get("name")) if isinstance(item, dict) else item for item in value]
            for i, name in enumerate(names):
                if names.index(name) != i and names[:i].count(name) == 1:
                    yield key, f"must not repeat {_shown(name)}"


# More than any axis here needs, and few enough to work out in a moment.
MOST_STEPS = 100_000


@dataclass(frozen=True)
class Axis:
    """Start, stop and step of an evenly spaced axis, with the stop left out."""

    item: Number
    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        found = list(Row(self.item, count=(3, 3)).problems(key, value))
        yield from found
        if found:
            return
        start, stop, step = value
        if stop <= start:
            yield key, f"must have a stop above its start, not {_shown(value)}"
        elif not 0 < step < stop - start:
            yield key, f"must have a step above 0 and smaller than its range, not {_shown(value)}"
        elif (stop - start) / step > MOST_STEPS:
            yield key, f"must have at most {MOST_STEPS} steps, not {_shown(value)}"


@dataclass(frozen=True)
class Table:
    """A table with known keys. A key that is not listed is refused."""

    keys: dict[str, Kind]
    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        if not isinstance(value, dict):
            yield key, f"must be a table, not {_type_of(value)}"
            return
        for name, kind in self.keys.items():
            if name in value:
                yield from kind.problems(_under(key, name), value[name])
            elif kind.required:
                yield _under(key, name), "is required and is missing"
        for name in sorted(value.keys() - self.keys.keys()):
            yield _under(key, name), "is not a key of the schema"


@dataclass(frozen=True)
class Named:
    """A table whose keys are names chosen by the case, all holding one kind of value."""

    item: Kind
    name: Text = field(default_factory=Text)
    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        if not isinstance(value, dict):
            yield key, f"must be a table, not {_type_of(value)}"
            return
        if not value:
            yield key, "must not be empty"
        for name, item in value.items():
            for _, reason in self.name.problems(key, name):
                yield _under(key, name), f"has a name that {reason}"
            yield from self.item.problems(_under(key, name), item)


@dataclass(frozen=True)
class Either:
    """A text, or a table in its place."""

    text: Text
    table: Table
    required: bool = True

    def problems(self, key: str, value: Any) -> Problems:
        yield from (self.table if isinstance(value, dict) else self.text).problems(key, value)


type Kind = Number | Text | Flag | Row | Axis | Table | Named | Either


# ---------------------------------------------------------------- repeated kinds

# Lengths and positions. AERMOD is meant for distances up to 50 km.
POSITION = Number("m", low=-50_000, high=50_000, decimals=2)
POINT = Row(POSITION, count=(2, 2))
# The outline closes by itself, so its first corner is not written again at the end.
OUTLINE = Row(POINT, count=(3, None), distinct=True)
DISTANCE = Number("m", above=0, high=50_000)
HEIGHT = Number("m", above=0, high=500, decimals=2)
DIAMETER = Number("m", above=0, high=30, decimals=3)
ELEVATION = Number("m", low=-430, high=8_850, decimals=1)
LATITUDE = Number("degrees north", low=-90, high=90)
LONGITUDE = Number("degrees east", low=-180, high=180)
STATION_LATITUDE = replace(LATITUDE, decimals=3)
STATION_LONGITUDE = replace(LONGITUDE, decimals=3)
HALF_DEGREES = Row(Number("degrees", above=0, high=5), count=(2, 2))

# Times.
# The labels write the number of years as a word, up to twelve.
YEARS = Row(Number("year", low=1940, high=2100, whole=True), count=(1, 12), rising=True)
MONTHS = Row(Number("month", low=1, high=12, whole=True), rising=True)
HOUR = Number("hour of the day, hour-ending", low=1, high=24, whole=True)
# The texts give a window by its first and last hour.
WINDOW = Row(HOUR, unbroken=True)
HOURS_IN_YEAR = Number("h", low=0, high=8_784)
# One day is far longer than any program or download here takes.
SECONDS = Number("s", above=0, high=86_400)

# Shares, loads and comparisons.
PERCENT = Number("%", low=0, high=100)
LOAD = Number("%", above=0, high=100, whole=True)
RATIO = Number("-", low=0, high=1)
IN_STACK_RATIO = Number("-", low=0, high=1, decimals=3)
TOLERANCE = Number("-", above=0, below=1)
CONCENTRATION = Number("ug/m3", above=0)
CONCENTRATION_FROM_0 = Number("ug/m3", low=0, high=1_000_000)
# The maps have seven colours, one between each two levels.
LEVELS = Row(CONCENTRATION_FROM_0, count=(2, 8), rising=True)
SWITCH = Number("-", choices=(0, 1), whole=True)

# Texts.
WORDS = Text()
# The model programs read plain ASCII, one setting to a line.
LINE = Text(pattern=r"[ -~]+", form="one line of plain ASCII characters")
POLLUTANTS = Row(WORDS, distinct=True)
WEB = Text(pattern=r"(https?|ftp)://\S+", form="a web or ftp address")


def _web_with(**fields: float | str) -> Text:
    """An address with parts that the code fills in."""
    return replace(WEB, fields=fields, all_fields=True)


FILE_STEM = Text(pattern=r"[A-Za-z0-9_-]+", form="a file name without folder and ending")
# BPIPPRM names and AERMOD source groups hold eight characters.
# ALL is the group of every source.
SOURCE_ID = Text(
    pattern=r"(?!(?i:ALL)$)[A-Za-z0-9_]{1,8}", form="an id of 1 to 8 letters, digits or underscores, other than ALL"
)
WEEKDAY = Number("day of the week, Monday is 0", low=0, high=6, whole=True)
RATE = Number("g/s", above=0)


def _loads(load: Number) -> Table:
    """The loads of the scenarios, each of the given kind."""
    return Table(
        {
            "refined_percent": Row(load, distinct=True),
            "governing_percent": Table({"NOx": load, "PM2.5": load}),
            # The sensitivity cases take one load for NOx.
            "emergency_percent": Table({"NOx": Row(load, count=(1, 1)), "PM2.5": Row(load, distinct=True)}),
        }
    )


DAILY = Table(
    {
        "min_valid_hours": Number("h", low=1, high=24, whole=True),
        "p98_rank_step_days": Number("days", low=1, high=366, whole=True),
    }
)
EQUILIBRIUM_RATIO = Number("-", above=0, high=1)
RECEPTOR_ID = Text(pattern=r"[A-Za-z0-9_]+", form="an id of letters, digits or underscores")
IGRA_ID = Text(pattern=r"[A-Z]{2}[A-Z0-9]{9}", form="an IGRA station id of 11 characters")
WMO_ID = Text(pattern=r"[0-9]{8}", form="a WMO number written with eight digits")
SHA256 = Text(pattern=r"[0-9a-f]{64}", form="a SHA-256 value of 64 hexadecimal digits")
YES_NO = Text(choices=("Y", "N"))

# Station categories of the BC guidance. The US EPA curve has bounds of its own and is drawn for comparison only.
ARM2_CATEGORIES = ("all", "urban", "rural", "industrial", "coastal")
ARM2_CATEGORY = Text(choices=ARM2_CATEGORIES)
ARM2_COEFFICIENTS = Row(Number("1/(ug/m3)^n for the n-th coefficient"), count=(7, 7))


def _span(unit: str, low: float | None = None, high: float | None = None, above: float | None = None) -> Row:
    """The two ends of a range, the lower one first."""
    return Row(Number(unit, low=low, high=high, above=above), count=(2, 2), rising=True)


# The kinds of result of a scenario, each with the one that it belongs to or is worked out from.
SCENARIO_RESULTS = {
    "nox_1h": "nox_1h",
    "no2_1h": "no2_1h",
    "no2_annual": "no2_annual",
    "pm25": "pm25",
    "baseline_methods": "no2_1h",
    "design_hours": "no2_1h",
    "highest_hour": "nox_1h",
    "completeness": "no2_1h",
}
# The columns that a scenario can give receptor_fields.csv, with the result that each comes from.
SCENARIO_FIELDS = {
    "nox_max_1h": "nox_1h",
    "no2_dv_total_conversion": "no2_1h",
    "no2_dv_arm2": "no2_1h",
    "no2_dv_olm": "no2_1h",
    "annual_no2_total_conversion": "no2_annual",
    "pm25_rolling_24h": "pm25",
}
# The rows of results_summary.csv that can have a note.
SCENARIO_NOTES = {
    "nox_1h": "nox_1h",
    "no2_1h_tier_1": "no2_1h",
    "no2_1h_tier_2": "no2_1h",
    "no2_1h_tier_3": "no2_1h",
    "no2_annual_tier_1": "no2_annual",
    "no2_annual_tier_2": "no2_annual",
    "pm25": "pm25",
}
# The numbers that sensitivity.csv can report, with the result of the full run that each repeats.
SENSITIVITY_STATISTICS = {"no2_tier1": "no2_1h", "no2_tier2": "no2_1h", "nox_highest_hour": "nox_1h"}
SCENARIO_ID = Text(
    pattern=r"[A-Za-z0-9][A-Za-z0-9-]*( [A-Za-z0-9-]+)*",
    form="a name of letters, digits and hyphens, with single blanks inside",
)
# A label stands in one cell of a table of the pages.
CELL = Text(pattern=r"[^|\r\n]+", form="one line without the sign |")
LABEL = replace(CELL, fields={"engines": "four engines", "boiler": ", boiler on"})
NOTE = Text(
    fields={
        "engines": "four engines",
        "load": "full load",
        "test_hours": 12,
        "boiler": ", boiler on",
        "boiler_always": ", boiler on in every hour",
    },
    required=False,
)
ENGINES = Text(choices=("none", "one", "all"))
HOURS = Text(choices=("every", "window", "schedule"))
SCENARIO_LOAD = Text(choices=("governing", "emergency"), required=False)
SCENARIO = Table(
    {
        "id": SCENARIO_ID,
        "label": LABEL,
        "page_label": replace(LABEL, required=False),
        "engines": ENGINES,
        "hours": Either(
            HOURS,
            Table(
                {
                    "start_date": Text(pattern=r"[0-9]{4}-[0-9]{2}-[0-9]{2}", form="a date such as 2030-01-31"),
                    "start_hour": HOUR,
                    "length_h": Number("h", low=1, whole=True),
                }
            ),
        ),
        "load": SCENARIO_LOAD,
        "results": Row(Text(choices=tuple(SCENARIO_RESULTS)), distinct=True),
        "fields": Row(Text(choices=tuple(SCENARIO_FIELDS)), distinct=True, required=False),
        "notes": Table(dict.fromkeys(SCENARIO_NOTES, NOTE), required=False),
    }
)


# ---------------------------------------------------------------- the files

SITE = Table(
    {
        "schema_version": Number("-", low=1, high=1_000, whole=True),
        "project": Table({"name": FILE_STEM, "author": WORDS}),
        "site": Table(
            {
                "name": WORDS,
                "latitude": LATITUDE,
                "longitude": LONGITUDE,
                "base_elevation_m": ELEVATION,
                # The AERSCREEN answers are written for flat terrain.
                "terrain": Text(choices=("flat",)),
                # The meteorological files are padded for a site west of Greenwich.
                "utc_offset_h": Number("h", low=-12, below=0, whole=True),
            }
        ),
        "building": Row(Table({"id": SOURCE_ID, "height_m": HEIGHT, "corners_m": OUTLINE}), distinct=True),
        "boundary": Table({"corners_m": OUTLINE, "spacing_m": Number("m", low=1, high=50_000)}),
        "receptors": Table(
            {
                "centre_m": POINT,
                # The site plan draws the two innermost ones.
                "grids": Row(Row(replace(DISTANCE, decimals=2), count=(2, 2)), count=(2, None)),
                # The AERSCREEN and AERMOD inputs use receptors at ground level.
                "flagpole_m": Number("m", choices=(0,)),
                "discrete": Row(
                    Table({"id": RECEPTOR_ID, "label": WORDS, "xy_m": POINT}), count=(0, None), distinct=True
                ),
            }
        ),
        "generator": Table(
            {
                "model": WORDS,
                "rated_standby_kwe": Number("kW", above=0, high=20_000),
                "stack_height_m": HEIGHT,
                "stack_diameter_m": DIAMETER,
                "no2_in_stack_ratio": IN_STACK_RATIO,
                "fuel_density_kg_per_l": Number("kg/L", low=0.6, high=1.1),
                "fuel_sulphur_mg_per_kg": Number("mg/kg", low=0, high=50_000),
                "loads_percent": Row(LOAD, rising=True),
                "unit": Row(Table({"id": SOURCE_ID, "xy_m": POINT}), distinct=True),
            }
        ),
        "boiler": Table(
            {
                "id": SOURCE_ID,
                "description": WORDS,
                "heat_input_mw_hhv": Number("MW", above=0, high=3_000),
                "xy_m": POINT,
                "stack_height_m": HEIGHT,
                "stack_diameter_m": DIAMETER,
                "no2_in_stack_ratio": IN_STACK_RATIO,
                "stack_temperature_k": Number("K", low=273.15, high=2_000, decimals=2),
                "excess_o2_percent_dry": Number("%", low=0, below=20.9),
                "natural_gas_hhv_btu_per_scf": Number("Btu/scf", low=500, high=2_000),
            },
            required=False,
        ),
        "scenarios": Table(
            {
                "test_window_hours": WINDOW,
                "scheduled_weekday": WEEKDAY,
                "scheduled_hours": Named(HOUR, name=SOURCE_ID),
                "scheduled_months": MONTHS,
                "emergency_hours_per_year_assumed": HOURS_IN_YEAR,
                "boiler_hours_per_year": replace(HOURS_IN_YEAR, required=False),
                "row_order": Row(SCENARIO_ID, distinct=True),
                "run": Row(SCENARIO, distinct=True),
            }
        ),
        "objectives": Row(
            Table(
                {
                    "id": WORDS,
                    "pollutant": WORDS,
                    "period": Text(choices=("1-hour", "8-hour", "24-hour", "annual")),
                    "value_ug_m3": CONCENTRATION,
                    "value_ppb": Number("ppb", above=0, required=False),
                    "source": WORDS,
                    "form": WORDS,
                }
            ),
            distinct=True,
        ),
        "objectives_used": Table(
            {
                "no2_1h": WORDS,
                "no2_annual": WORDS,
                "pm25_24h_rolling": WORDS,
                "pm25_24h_p98": WORDS,
                "pm25_annual": WORDS,
            }
        ),
        "meteorology": Table(
            {
                "years": replace(YEARS, unbroken=True),
                "surface_station": WORDS,
                "surface_usaf_wban": Text(
                    pattern=r"[A-Z0-9]{6}-[0-9]{5}", form="a USAF and WBAN number such as 999999-99999"
                ),
                "surface_latitude": STATION_LATITUDE,
                "surface_longitude": STATION_LONGITUDE,
                "surface_elevation_m": ELEVATION,
                "anemometer_height_m": Number("m", above=0, high=200, decimals=1),
                "upper_air_station": WORDS,
                "upper_air_igra_id": IGRA_ID,
                "upper_air_id": WMO_ID,
                "upper_air_latitude": STATION_LATITUDE,
                "upper_air_longitude": STATION_LONGITUDE,
                "upper_air_elevation_m": ELEVATION,
                "upper_air_alternate": WORDS,
                "upper_air_alternate_igra_id": IGRA_ID,
                "upper_air_alternate_id": WMO_ID,
                "upper_air_alternate_latitude": STATION_LATITUDE,
                "upper_air_alternate_longitude": STATION_LONGITUDE,
                "upper_air_alternate_elevation_m": ELEVATION,
            }
        ),
        "baseline": Table(
            {
                "station": WORDS,
                "ems_id": Text(pattern=r"[E0-9][0-9]{6}", form="an EMS id of seven characters"),
                "latitude": LATITUDE,
                "longitude": LONGITUDE,
                "years": YEARS,
                "station_category_for_arm2": ARM2_CATEGORY,
            }
        ),
        "screening": Table(
            {
                "unit": SOURCE_ID,
                "building": SOURCE_ID,
                "min_temperature_k": Number("K", low=180, high=335, decimals=2),
                "max_temperature_k": Number("K", low=180, high=335, decimals=2),
                "min_wind_speed_m_per_s": Number("m/s", above=0, high=20, decimals=1),
            }
        ),
    }
)

AERMOD = Table(
    {
        "run": Table(
            {
                "title_two": LINE,
                # The options of the ozone-limiting run are added in the code.
                "modelopt": Text(
                    pattern=r"(?!.*\b(?i:OLM|PVMRM|GRSM|TTRM2?|ARM2|NOMINO3)\b)[ -~]+",
                    form="one line of model options without an NO2 method",
                ),
                # A passive tracer. AERMOD treats some of the named pollutants in ways of their own.
                "unit_pollutant": Text(choices=("OTHER",)),
                # The reader of the hourly output expects one value an hour.
                "unit_averaging": Text(choices=("1",)),
                "unit_rate_g_per_s": Number("g/s", low=0.001),
            }
        ),
        "loads": _loads(LOAD),
        "pollutants": Table({"rate_from": Table({"NOx": Text(choices=("NOx",)), "PM2.5": Text(choices=("PM",))})}),
        "sources": Table(
            {"id_format": Text(fields={"number": 9, "load": 100}, all_fields=True, becomes=SOURCE_ID)},
        ),
        "elevations": Table({"datum_elevation_m": ELEVATION, "hill_height_m": ELEVATION}),
        "receptors": Table({"edge_tolerance_m": Number("m", low=0, high=100)}),
    }
)

BASELINE = Table(
    {
        "parameters": Table(
            {
                "fetched": Row(Text(choices=("NO2", "PM25", "O3")), needs=("O3",), distinct=True),
                "statistics": Row(Text(choices=("NO2", "PM25")), needs=("NO2", "PM25"), distinct=True),
            }
        ),
        "archive": Table(
            {
                "utc_offset_h": Number("h", choices=(-8,), whole=True),
                "accepted_status": Row(WORDS, distinct=True),
                "lowest_value": Number("ppb or ug/m3", low=-10, high=0),
                "highest_value": Number("ppb or ug/m3", above=0),
            }
        ),
        "capture": Table({"min_quarter_pct": PERCENT}),
        "year": Table({"rule": Text(choices=("latest",))}),
        "ozone": Table(
            {
                "rank": Number("-", low=1, high=28, whole=True),
                "rank_min_years": Number("years", low=1, whole=True),
                "rank_fewer_years": Number("-", low=1, high=28, whole=True),
            }
        ),
    }
)

# Options of the control file as its own text lists them. T and F are texts there.
_CALPUFF_SWITCHES = (
    "MGAUSS", "MCTSG", "MSLUG", "MTRANS", "MTIP", "MSHEAR", "MSPLIT", "MPARTL", "MPDF", "IDRY",
    "IWET", "IVIS", "IQAPLOT", "ICPRT",
)  # fmt: skip
# Options with one setting that this package can use. It writes the period, one passive species and AERMET files
# into the control file, and it reads the uncompressed hourly file at discrete receptors and the mass balance.
_CALPUFF_FIXED = {
    "METRUN": 0, "NSPEC": 1, "NSE": 1, "METFM": 5, "MPRFFM": 2, "MCHEM": 0, "MWET": 0, "MDRY": 0, "MOZ": 0,
    "ICON": 1, "IMBAL": 1, "MSGTIBL": 0, "MREG": 0, "IBHR": 1, "ISIGMAV": 0,
}  # fmt: skip
CALPUFF_CONTROL = Table(
    {
        **dict.fromkeys(_CALPUFF_SWITCHES, SWITCH),
        **{name: Number("-", choices=(setting,), whole=True) for name, setting in _CALPUFF_FIXED.items()},
        "MCTADJ": Number("-", choices=(0, 1, 2, 3), whole=True),
        "MDISP": Number("-", choices=(1, 2, 3, 4, 5), whole=True),
        "MCTURB": Number("-", choices=(1, 2), whole=True),
        "PMAP": Text(choices=("UTM",)),
        "IBCOMP": Number("cell", low=1, whole=True),
        "JBCOMP": Number("cell", low=1, whole=True),
        "LSAMP": Text(choices=("F",)),
        "IBSAMP": Number("cell", low=1, whole=True),
        "JBSAMP": Number("cell", low=1, whole=True),
        "LCOMPRS": Text(choices=("F",)),
        "XMINZI": Number("m", above=0, high=5_000),
    }
)

CALPUFF = Table(
    {
        "grid": Table({"cells": Number("cells", low=2, whole=True), "cell_km": Number("km", above=0, high=50)}),
        "species": Table(
            {
                # The emission rates are those of NOx.
                "name": Text(choices=("NOX",)),
            }
        ),
        "runs": Table(
            {
                "prime_year_index": Number("-", low=0, whole=True),
                "prime_months": MONTHS,
                "workers": Number("runs", low=1, high=64, whole=True),
                "start_delay_s": Number("s", low=0, high=3_600),
            }
        ),
        "comparison": Table(
            {
                "period_rank": Number("-", low=1, high=366, whole=True),
                "pair_threshold_ug_m3": CONCENTRATION,
                "pair_factor": Number("-", low=1),
                "carryover_hours": Number("h", low=1, high=12, whole=True),
                "top_hours_fraction": Number("-", above=0, high=1),
                "alignment_lag_h": Number("h", low=1, high=24, whole=True),
            }
        ),
        "numerics": Table(
            {
                "month": Number("month", low=1, high=12, whole=True),
                "refinement": Number("-", low=2, whole=True),
                "ratio_band": _span("-", above=0, high=2),
            }
        ),
        # A stop slightly over 100 keeps the 100th percentile, because numpy.arange leaves the stop out.
        "quantiles": Table({"levels": Row(Axis(Number("%", low=0, high=100.01)))}),
        "control": CALPUFF_CONTROL,
    }
)

CHECKS = Table(
    {
        "hand_calculations": Table(
            {
                "bsfc_range_g_per_kwh": _span("g/kWh", above=0),
                "bsfc_typical_g_per_kwh": _span("g/kWh", above=0),
                "excess_air_range": _span("-", low=1),
                "boiler_velocity_range_m_per_s": replace(_span("m/s", above=0), required=False),
            }
        ),
        "meteorology": Table({"screening_temperature_tol_k": Number("K", above=0, high=10)}),
        "direct_runs": Table(
            {
                "fleet_scenario": replace(SCENARIO_ID, required=False),
                "unit_scenario": replace(SCENARIO_ID, required=False),
                "unit": replace(SOURCE_ID, required=False),
                "rel_tol": TOLERANCE,
            }
        ),
        "calpuff": Table({"mass_balance_rel_tol": TOLERANCE}),
        "pages": Table({"sensitivity_rel_tol": TOLERANCE, "sensitivity_abs_tol_ug_m3": CONCENTRATION}),
        # The inputs of the worked cases. The keys are those of the files that hold the same settings of the case.
        "worked_cases": Table(
            {
                "source_id_format": Text(fields={"number": 9, "load": 100}, all_fields=True, becomes=SOURCE_ID),
                "boiler_id": SOURCE_ID,
                "no2_category": Text(choices=("urban", "coastal")),
                "scenarios": Table(
                    {
                        "test_window_hours": WINDOW,
                        "scheduled_weekday": WEEKDAY,
                        "scheduled_hours": Table(dict.fromkeys(("W1", "W2", "W3", "W4"), HOUR)),
                        "scheduled_months": MONTHS,
                        "run": Row(
                            Table(
                                {
                                    "id": SCENARIO_ID,
                                    "engines": ENGINES,
                                    "hours": HOURS,
                                    "load": replace(SCENARIO_LOAD, required=True),
                                }
                            ),
                            count=(3, 3),
                            distinct=True,
                        ),
                    }
                ),
                # The loads with a rate below.
                "loads": _loads(Number("%", choices=(100, 50), whole=True)),
                "rates_g_per_s": Table(dict.fromkeys(("100", "50", "boiler"), Table({"NOx": RATE, "PM": RATE}))),
                "statistics": DAILY,
                "olm": Table({"equilibrium_ratio": EQUILIBRIUM_RATIO}),
                "arm2": Table(
                    {
                        "ratio_bounds": _span("-", low=0, high=1),
                        "floor_search_ug_m3": Axis(CONCENTRATION_FROM_0),
                        "coefficients": Table(dict.fromkeys(("urban", "coastal"), ARM2_COEFFICIENTS)),
                    }
                ),
                "unit_conversions": Table(
                    {
                        "temperature_degf": Number("degF", above=-459.67),
                        "flow_cfm": Number("ft3/min", above=0),
                        "power_bhp": Number("bhp", above=0),
                        "no2_ppb": Number("ppb", above=0),
                    }
                ),
            }
        ),
    }
)

DOWNLOADS = Table(
    {
        "http": Table({"user_agent": replace(LINE, fields={"name": "case"}), "timeout_s": SECONDS}),
        "programs": Table(
            {
                "scram": WEB,
                "archive": Row(
                    Table(
                        {
                            "name": WORDS,
                            "path": WORDS,
                            "sha256": SHA256,
                            # The folders in which the code looks for the programs.
                            "folder": Text(choices=("aermod", "aermet", "aerscreen", "bpip")),
                            # Without this key every member of the archive is unpacked.
                            "members": Row(WORDS, distinct=True, required=False),
                        }
                    ),
                    distinct=True,
                ),
            }
        ),
        "noaa": Table(
            {
                "isd_url": _web_with(year=2030, station="999999-99999"),
                "igra_url": _web_with(station="XXM00099999"),
            }
        ),
        "bc_air": Table({"archive_url": _web_with(year=2030, parameter="NO2")}),
    }
)

# With small letters only, two colours that look the same are written the same.
COLOUR = Text(pattern=r"#[0-9a-f]{6}", form="a # and six hexadecimal digits in small letters")
POINTS = Number("pt", above=0, high=100)
# Length of dash and gap.
DASHES = Row(Number("line widths", above=0, high=100), count=(2, 2))
OPACITY = Number("-", low=0, high=1)
ANGLE = Number("degrees", low=-180, high=180)
INSET = Number("-", low=0, high=0.5)
# A page of 20 inches at the highest resolution has 12000 dots on a side.
RESOLUTION = Number("dots per inch", low=50, high=600)
FIGURE_SIZE = Row(Number("in", low=1, high=20), count=(2, 2))
# The code fills in the unit of a concentration.
WITH_UNIT = Text(fields={"unit": "ug/m3"})
# A text in which the code fills in nothing.
PLAIN = Text(fields={})
# A picture grows until it holds every label, so a label stays near the map.
OFFSET_KM = Row(Number("km", low=-50, high=50), count=(2, 2))

_STYLE = Table(
    {
        "saved_dpi": RESOLUTION,
        "screen_dpi": RESOLUTION,
        "margin_in": Number("in", low=0, high=5),
        "fonts": Row(WORDS, distinct=True),
        "colours": Table(
            {
                **dict.fromkeys(("surface", "building", "ink", "soft_ink", "muted", "grid", "axis"), COLOUR),
                **dict.fromkeys(("blue", "orange", "aqua", "critical"), COLOUR),
                "sequence": Row(COLOUR, count=(7, 7), distinct=True),
            }
        ),
        "type_pt": Table(dict.fromkeys(("cell", "note", "label", "value", "body", "panel", "title"), POINTS)),
        "lines_pt": Table(dict.fromkeys(("axes", "grid", "data"), POINTS)),
        "dashes": Table(dict.fromkeys(("outline", "dots", "band"), DASHES)),
        "site_marks": Table(
            {
                **dict.fromkeys(("marker_pt", "small_marker_pt", "edge_width_pt", "property_width_pt"), POINTS),
                "label_gap_m": Number("m", low=-100, high=100),
            }
        ),
        "map_frame": Table(
            {
                **dict.fromkeys(("side_inset", "bar_inset", "bar_label_gap"), INSET),
                **dict.fromkeys(("arrow_tip_inset", "arrow_label_inset"), INSET),
                **dict.fromkeys(("bar_width_pt", "arrow_width_pt"), POINTS),
            }
        ),
        "maps": Table(
            {
                # Below 1 the contours would end inside the frame.
                "receptor_margin": Number("-", low=1, high=2),
                **dict.fromkeys(("contour_width_pt", "limit_width_pt", "pointer_width_pt"), POINTS),
                **dict.fromkeys(("highest_marker_pt", "highest_marker_width_pt", "highest_label_gap_pt"), POINTS),
                "box_opacity": OPACITY,
                "box_margin_pt": Number("pt", low=0, high=100),
                "colour_bar_length": Number("-", above=0, high=1),
                "colour_bar_gap": INSET,
            }
        ),
    }
)
_CONCENTRATION_MAP: dict[str, Kind] = {
    "scenario": replace(SCENARIO_ID, required=False),
    "file": FILE_STEM,
    "figure_size_in": FIGURE_SIZE,
    "levels_ug_m3": LEVELS,
    "scale_bar_m": DISTANCE,
    "mask_property": Flag(),
    "small_markers": Flag(),
}
FIGURES = Table(
    {
        "common": Table({"disclaimer": PLAIN}),
        "style": _STYLE,
        "site_plan": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "window_half_m": Row(DISTANCE, count=(2, 2)),
                "xlim_m": _span("m"),
                "ylim_m": _span("m"),
                "building_label_offset_m": DISTANCE,
                "scale_bar_m": DISTANCE,
            }
        ),
        "wind_rose": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "sectors": Number("sectors", low=4, high=36, whole=True),
                # A wind outside the first and last edge would drop out of the rose.
                "speed_bins_m_s": Row(
                    Number("m/s", low=0),
                    count=(3, None),
                    first=Number("m/s", choices=(0,)),
                    last=Number("m/s", low=50),
                    rising=True,
                ),
                "class_colours": Row(COLOUR, count=(2, None), distinct=True),
                "bar_width_share": Number("-", above=0, high=1),
                "radial_ticks_pct": Row(PERCENT, rising=True),
            }
        ),
        "completeness": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                # The last edge lies slightly over 100 so that a full month falls in the top class.
                "class_bounds_pct": Row(
                    Number("%", low=0, below=101), count=(3, None), last=Number("%", above=100), rising=True
                ),
                "class_colours": Row(COLOUR, count=(2, None), distinct=True),
                "tick_months": MONTHS,
            }
        ),
        "map_near": Table({**_CONCENTRATION_MAP, "half_width_m": DISTANCE}),
        "map_domain": Table(_CONCENTRATION_MAP),
        "screening_by_load": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "bar_width": Number("-", above=0, high=1),
                "whole_numbers_from": Number("-", low=0),
                # Below 1 the axis would cut the highest bar.
                "headroom": Number("-", low=1, high=10),
                "titles": Table({"emission_rate": PLAIN, "per_unit_rate": WITH_UNIT, "result": WITH_UNIT}),
            }
        ),
        "evidence_comparison": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "pollutant": WORDS,
                "population_label": PLAIN,
                "adds_remark": PLAIN,
                "x_label": Text(fields={"pollutant": "NOx"}),
                "xlim_g_per_bhp_h": _span("g/bhp-h", low=0),
            }
        ),
        "no2_budget": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "xlim_ug_m3": _span("ug/m3", above=0),
                "xticks_ug_m3": Row(CONCENTRATION, rising=True),
                # The labels of the lines stand three quarters of a row above the first one.
                "room_above_rows": Number("rows", low=1, high=20),
                "room_below_rows": Number("rows", low=0, high=20),
                # Below a half the title would say "most" of a smaller part.
                "most_share": Number("-", low=0.5, high=1),
            }
        ),
        "arm2_curves": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "x_label": WITH_UNIT,
                "ratio_title": PLAIN,
                "no2_title": WITH_UNIT,
                "nox_range_ug_m3": Axis(CONCENTRATION_FROM_0),
                "ratio_ylim": Number("-", above=0),
                "no2_ylim_ug_m3": CONCENTRATION,
                "line_label_at_ug_m3": Row(CONCENTRATION_FROM_0, count=(2, 2)),
                "line_label_angle_deg": ANGLE,
            }
        ),
        "location_map": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "centre_deg": Row(LONGITUDE, count=(2, 2), first=LATITUDE),
                "window_lat_deg": _span("degrees north", low=-90, high=90),
                "window_lon_deg": _span("degrees east", low=-180, high=180),
                "xlim_km": _span("km"),
                "ylim_km": _span("km"),
                "scale_bar_km": Number("km", above=0),
                "airport_label_offset_km": OFFSET_KM,
                "site_label_offset_km": OFFSET_KM,
                "baseline_label_offset_km": OFFSET_KM,
                "label_box_opacity": OPACITY,
                "min_legend_share": RATIO,
            }
        ),
        "calpuff_quantiles": Table(
            {
                "file": FILE_STEM,
                "figure_size_in": FIGURE_SIZE,
                "title": Text(fields={"factor": "two"}),
                "axis_ug_m3": _span("ug/m3", above=0),
                "ticks_ug_m3": Row(CONCENTRATION, rising=True),
                "line_label_angle_deg": ANGLE,
            }
        ),
    }
)

INVENTORY = Table(
    {
        "register": Table(
            {
                "generator_source": WORDS,
                "generator_pollutants": replace(POLLUTANTS, needs=("NOx", "CO", "PM")),
                "boiler_pollutants": replace(POLLUTANTS, needs=("NOx", "CO", "PM", "SO2"), required=False),
            }
        ),
        "annual": Table({"load_percent": LOAD}),
        "d2_cycle": Table(
            {
                "weights": Named(
                    Number("-", above=0, high=1),
                    name=Text(pattern=r"[1-9][0-9]?|100", form="a load of 1 to 100 percent"),
                ),
                "missing_mode_from": Text(choices=("lowest",)),
            }
        ),
        # The hand calculations find the row of the standard by these words.
        "evidence": Table(
            {
                "standard_name": Text(pattern=r".*engine standard.*", form="a text with the words engine standard"),
                "ap42_name": WORDS,
            }
        ),
        # An entry without the optional keys compares the data sheet value as it stands, under the pollutant's own name.
        "comparison": Row(
            Table(
                {
                    "pollutant": WORDS,
                    "sheet_adds": Row(WORDS, distinct=True, required=False),
                    "sheet_label": Text(required=False),
                    "standard": WORDS,
                    "standard_label": Text(required=False),
                    "ap42": Row(WORDS, distinct=True),
                }
            )
        ),
        "workbook": Table(
            {
                "file": Text(
                    fields={"name": "case"},
                    becomes=Text(pattern=r"[\w. -]+\.xlsx", form="a file name that ends in .xlsx"),
                ),
                "title": Text(fields={"name": "case"}),
                "rel_tol": TOLERANCE,
                "annual_abs_tol": Number("t/y", above=0),
            }
        ),
    }
)

LAND_USE = Text(choices=(
    "water", "deciduous forest", "coniferous forest", "swamp", "cultivated land", "grassland", "urban",
    "desert shrubland",
))  # fmt: skip
SEASONS = ("spring", "summer", "autumn", "winter")


def _seasonal(unit: str, high: float) -> Named:
    """A guideline table with one value a season for each land use."""
    return Named(Row(Number(unit, above=0, high=high), count=(4, 4)), name=LAND_USE)


LEGEND_NAME = Text(pattern=r"\w\S*( \S+)*", form="a name that starts with a letter or digit, with single blanks inside")

LANDCOVER = Table(
    {
        "service": Table(
            {
                "url": WEB,
                # The land cover map shows the first four digits in a row as the year.
                "coverage": Text(
                    pattern=r"((?![0-9]{4})[A-Za-z0-9_-])*(19|20)[0-9]{2}(?![0-9])[A-Za-z0-9_-]*",
                    form="a coverage name whose first four digits in a row are the year of its edition",
                ),
                "timeout_s": SECONDS,
            }
        ),
        "grid": Table(
            {
                "cell_m": Number("m", above=0),
                "origin_m": Row(Number("m"), count=(2, 2)),
            }
        ),
        "method": Table(
            {
                # AERMET takes up to twelve sectors, with their bounds in whole degrees.
                "sectors": Number("sectors", choices=(1, 2, 3, 4, 5, 6, 8, 9, 10, 12), whole=True),
                "moisture": Text(choices=("dry", "average", "wet")),
                "winter_uses_autumn": Flag(),
                "airport_rule": Flag(),
                "airport_developed_z0_m": Number("m", above=0, high=5),
            }
        ),
        "around_station": Table(
            {
                "window_deg": HALF_DEGREES,
                "roughness_radius_m": DISTANCE,
                "box_half_width_m": DISTANCE,
            }
        ),
        "around_site": Table({"window_deg": HALF_DEGREES, "radius_m": DISTANCE}),
        "class_to_type": Named(
            LAND_USE, name=Text(pattern=r"[1-9][0-9]{0,2}", form="the number of a land cover class")
        ),
        "land_use": Table({"colours": Named(COLOUR, name=LAND_USE), "labels": Named(LEGEND_NAME, name=LAND_USE)}),
        "tables": Table(
            {
                "seasons": Row(Text(choices=SEASONS), count=(4, 4), distinct=True),
                "roughness": _seasonal("m", high=5),
                "albedo": _seasonal("-", high=1),
                "bowen": Table(
                    {
                        "dry": _seasonal("-", high=20),
                        "average": _seasonal("-", high=20),
                        "wet": _seasonal("-", high=20),
                    }
                ),
            }
        ),
    }
)

METEOROLOGY = Table(
    {
        "run": Table({"tag": FILE_STEM}),
        "aermet": Table({"methods": Row(LINE, distinct=True)}),
        "completeness": Table(
            {
                "variables": Row(
                    Text(
                        choices=(
                            "wind_speed_pct",
                            "wind_direction_pct",
                            "temperature_pct",
                            "cloud_cover_pct",
                            "soundings_pct",
                        )
                    ),
                    distinct=True,
                ),
                "threshold_pct": PERCENT,
                "long_calm_run_h": Number("h", low=1, whole=True),
            }
        ),
    }
)

NO2 = Table(
    {
        "arm2": Table(
            {
                "ratio_bounds": _span("-", low=0, high=1),
                "us_epa_ratio_bounds": _span("-", low=0, high=1),
                "floor_search_ug_m3": Axis(CONCENTRATION_FROM_0),
                "coefficients": Table(dict.fromkeys((*ARM2_CATEGORIES, "us_epa"), ARM2_COEFFICIENTS)),
            }
        ),
        "olm": Table({"equilibrium_ratio": EQUILIBRIUM_RATIO, "combined_isr": Text(choices=("max",))}),
    }
)

# The tables that report.py can write into a page.
PAGE_TABLE = Text(choices=(
    "rates", "evidence", "annual", "hand_checks", "screening", "met_summary", "surface", "baseline", "results_no2",
    "results_pm", "headline", "conditions", "completeness", "baseline_methods", "sensitivity", "check_summary",
    "direct_checks", "calpuff_settings", "calpuff_alignment", "calpuff_hours", "calpuff_mass", "calpuff_carryover",
    "calpuff_numerics", "calpuff_prime_runs", "calpuff_comparison",
))  # fmt: skip

REPORT = Table(
    {
        "pages": Named(
            Row(PAGE_TABLE, distinct=True),
            name=Text(pattern=r"(?!/)(?!.*\.\.)[\w./-]+\.md", form="a Markdown page inside the repository"),
        ),
        "annual": Table({"pollutants": POLLUTANTS}),
        "surface": Table({"min_land_share": RATIO}),
        "sensitivity": Table({"min_change_pct_shown": PERCENT}),
    }
)

# With one decimal a roughness of 0.04 m would become 0.
DIGITS = Number("decimals", low=2, high=6, whole=True)
# One setting where aerscreen.py writes the answers for that one only. Another answer opens further prompts.
SCREENING = Table(
    {
        "source": Table(
            {
                # The tables and figures read the NOx columns.
                "pollutant": Text(choices=("NOx",)),
                "rural_urban": Text(choices=("R",)),
                "no2_option": Text(choices=("1",)),
            }
        ),
        "building": Table({"downwash": Text(choices=("Y",))}),
        "meteorology": Table(
            {
                "surface_option": Text(choices=("1",)),
                "surface_digits": Table({"albedo": DIGITS, "bowen": DIGITS, "roughness": DIGITS}),
                "adjust_ustar": YES_NO,
            }
        ),
        "fumigation": Table({"inversion_breakup": Text(choices=("N",)), "shoreline": Text(choices=("N",))}),
        "run": Table({"timeout_s": SECONDS}),
    }
)


def _case(fields: dict[str, float | str] | None = None, **settings: Kind) -> Table:
    """One sensitivity case. ``fields`` are the parts of its texts that the code fills in, with examples."""
    text = Text(fields=fields or {})
    return Table({"name": text, "description": text, **settings})


SENSITIVITY = Table(
    {
        "receptors": Table({"near_grids": Number("grids", low=1, whole=True)}),
        "columns": Row(
            Table(
                {
                    "scenario": SCENARIO_ID,
                    "statistic": Text(choices=tuple(SENSITIVITY_STATISTICS)),
                    "name": WORDS,
                    "heading": CELL,
                }
            )
        ),
        "cases": Table(
            {
                # The tables find the base case by its name.
                "base": Table({"name": Text(choices=("base",)), "description": Text(fields={})}),
                "stack_raised": _case({"height": 9.5, "base_height": 9.5}, height_increment_m=HEIGHT),
                "stack_gep": _case({"height": 9.5}, height_m=HEIGHT),
                "no_building": _case(),
                "test_load": _case({"load": 100, "base_load": "full load"}, load_percent=LOAD),
                "midday_window": _case({"window": "hours", "base_window": "hours"}, window_hours=WINDOW),
                "night_window": _case({"window": "hours"}, window_hours=WINDOW),
                "arm2_alternate": _case({"category": "all", "base_category": "all"}, category=ARM2_CATEGORY),
                "urban": _case({"population": 1000}, population=Number("people", above=0, whole=True)),
                "second_sounding": _case({"station": "name"}),
                "roughness_site": _case({"z0": 0.5}, z0_digits=DIGITS),
                "roughness_table": _case({"z0": 0.5}, land_use=LAND_USE),
            }
        ),
    }
)

STATISTICS = Table({"daily": DAILY})


def _success(listing: str) -> Table:
    """The file in which a program reports its success. The program or its input sets the name."""
    return Table({"listing": Text(choices=(listing,)), "message": LINE})


_MARKS = Row(LINE, distinct=True)
RUNS = Table(
    {
        "limits_s": Table({"aermod": SECONDS, "aermet": SECONDS, "bpip": SECONDS, "calpuff": SECONDS}),
        "success": Table(
            {
                "aermod": _success("{name}.out"),
                "aermet": _success("{name}.rpt"),
                "aerscreen": _success("aerscreen.log"),
                "calpuff": _success("CPUF.LST"),
            }
        ),
        "failure": Table({"marks": _MARKS, "calpuff_stop": Table({"marks": _MARKS})}),
        "placement": Table(
            {
                "attempts": Number("tries", low=1, high=1_000, whole=True),
                "wait_s": Number("s", low=0, high=60),
            }
        ),
    }
)

# One table per file. Every file has to be in the folder.
SCHEMA: dict[str, Table] = {
    "site": SITE,
    "aermod": AERMOD,
    "baseline": BASELINE,
    "calpuff": CALPUFF,
    "checks": CHECKS,
    "downloads": DOWNLOADS,
    "figures": FIGURES,
    "inventory": INVENTORY,
    "landcover": LANDCOVER,
    "meteorology": METEOROLOGY,
    "no2": NO2,
    "report": REPORT,
    "runs": RUNS,
    "screening": SCREENING,
    "sensitivity": SENSITIVITY,
    "statistics": STATISTICS,
}

# Names that have to exist elsewhere. Each row gives file and key of the name, then file and key of the names it can take.
# A key path runs through lists, "*" stands for every entry of a table, and a table at the end gives its keys.
REFERENCES = (
    ("site", "screening.unit", "site", "generator.unit.id"),
    ("site", "screening.building", "site", "building.id"),
    ("site", "scenarios.scheduled_hours", "site", "generator.unit.id"),
    ("site", "generator.unit.id", "site", "scenarios.scheduled_hours"),
    ("site", "scenarios.row_order", "site", "scenarios.run.id"),
    ("site", "scenarios.run.id", "site", "scenarios.row_order"),
    ("site", "objectives_used.*", "site", "objectives.id"),
    ("aermod", "loads.refined_percent", "site", "generator.loads_percent"),
    ("aermod", "loads.governing_percent.*", "aermod", "loads.refined_percent"),
    ("aermod", "loads.emergency_percent.*", "aermod", "loads.refined_percent"),
    ("baseline", "parameters.statistics", "baseline", "parameters.fetched"),
    ("checks", "direct_runs.unit", "site", "generator.unit.id"),
    ("checks", "direct_runs.fleet_scenario", "site", "scenarios.run.id"),
    ("checks", "direct_runs.unit_scenario", "site", "scenarios.run.id"),
    ("figures", "map_near.scenario", "site", "scenarios.run.id"),
    ("figures", "map_domain.scenario", "site", "scenarios.run.id"),
    ("figures", "evidence_comparison.pollutant", "inventory", "comparison.pollutant"),
    ("inventory", "annual.load_percent", "site", "generator.loads_percent"),
    ("inventory", "comparison.pollutant", "inventory", "register.generator_pollutants"),
    ("inventory", "comparison.sheet_adds", "inventory", "register.generator_pollutants"),
    ("landcover", "class_to_type.*", "landcover", "tables.roughness"),
    ("landcover", "class_to_type.*", "landcover", "tables.albedo"),
    ("landcover", "class_to_type.*", "landcover", "tables.bowen.dry"),
    ("landcover", "class_to_type.*", "landcover", "tables.bowen.average"),
    ("landcover", "class_to_type.*", "landcover", "tables.bowen.wet"),
    ("sensitivity", "columns.scenario", "site", "scenarios.run.id"),
    ("sensitivity", "cases.test_load.load_percent", "site", "generator.loads_percent"),
    ("sensitivity", "cases.roughness_table.land_use", "landcover", "tables.roughness"),
)


# ---------------------------------------------------------------- validation


# The site of a further case. The pages belong to the case, so it always has a report.toml of its own. The
# programs and the station records are in folders that all cases share, so downloads.toml is never an own file.
TOPICS = tuple(name for name in SCHEMA if name != "site")
OWN_TOPICS = tuple(name for name in TOPICS if name != "downloads")
CASE_SITE = Table(SITE.keys | {"own_settings": Row(Text(choices=OWN_TOPICS), needs=("report",), distinct=True)})


def file_problems(name: str, data: dict, tables: dict[str, Table] | None = None) -> list[str]:
    """The problems of one parsed file, ``name`` without its ending, one sentence each."""
    tables = SCHEMA if tables is None else tables
    if name not in tables:
        return [f"{name}.toml: the schema has no such file."]
    version = data.get("schema_version") if name == "site" else SCHEMA_VERSION
    if type(version) is int and 1 <= version <= 1_000 and version != SCHEMA_VERSION:
        return [f"site.toml: schema_version is {version}, and this code reads version {SCHEMA_VERSION}."]
    return [f"{name}.toml: {key} {reason}." for key, reason in tables[name].problems("", data)]


def _values_at(data: Any, path: list[str], key: str = "") -> list[tuple[str, Any]]:
    """Every value at a key path of ``REFERENCES``, each with its key."""
    if isinstance(data, list):
        return [found for item in data for found in _values_at(item, path, key)]
    if not path:
        return [(key, value) for value in data] if isinstance(data, dict) else [(key, data)]
    names = list(data) if path[0] == "*" else [path[0]] if path[0] in data else []
    return [found for name in names for found in _values_at(data[name], path[1:], _under(key, name))]


def reference_problems(files: dict[str, dict]) -> list[str]:
    """Names that point at nothing, among parsed files that match the schema one by one."""
    problems = []
    for file, path, other, names in REFERENCES:
        if file in files and other in files:
            known = [name for _, name in _values_at(files[other], names.split("."))]
            for key, value in dict.fromkeys(_values_at(files[file], path.split("."))):
                if value not in known:
                    problems.append(
                        f"{file}.toml: {key} names {_shown(value)}, which is not in {names} of {other}.toml."
                    )
    return problems


def has_boiler(site: dict) -> bool:
    """Whether the site has a boiler beside its generators."""
    return "boiler" in site


def _stacks(site: dict) -> list[tuple[str, dict]]:
    """Every stack of the site with its key."""
    generators = [(f"generator.unit (item {i})", unit) for i, unit in enumerate(site["generator"]["unit"], start=1)]
    return [*generators, ("boiler", site["boiler"])] if has_boiler(site) else generators


# What the results compare with each objective in use, as pollutant and averaging period.
OBJECTIVE_USES = {
    "no2_1h": ("NO2", "1-hour"),
    "no2_annual": ("NO2", "annual"),
    "pm25_24h_rolling": ("PM2.5", "24-hour"),
    "pm25_24h_p98": ("PM2.5", "24-hour"),
    "pm25_annual": ("PM2.5", "annual"),
}


def _objective_comparisons(site: dict) -> Problems:
    objectives = {objective["id"]: objective for objective in site["objectives"]}
    for use, wanted in OBJECTIVE_USES.items():
        objective = objectives.get(site["objectives_used"][use])
        if objective and (objective["pollutant"], objective["period"]) != wanted:
            found = f"{_shown(objective['id'])} for {_shown(objective['pollutant'])}, {objective['period']}"
            yield f"objectives_used.{use}", f"must name an objective for {wanted[0]!r}, {wanted[1]}, not {found}"
        elif objective and use == "no2_1h" and "value_ppb" not in objective:
            yield (
                f"objectives_used.{use}",
                f"must name an objective with a value_ppb, which {_shown(objective['id'])} lacks",
            )


def _outline_comparisons(site: dict) -> Problems:
    buildings = [(f"building (item {i})", building) for i, building in enumerate(site["building"], start=1)]
    for key, outline in [*buildings, ("boundary", site["boundary"])]:
        corners = outline["corners_m"]
        screened = outline.get("id") == site["screening"]["building"]
        sides = list(itertools.pairwise([*corners, corners[0]]))
        if math.isclose(sum(a[0] * b[1] - b[0] * a[1] for a, b in sides), 0, abs_tol=1e-6):
            yield f"{key}.corners_m", f"must enclose an area, not {_shown(corners)}"
        elif any(_meet(a, b) for a, b in itertools.combinations(_sides(corners), 2)):
            yield f"{key}.corners_m", f"must go around the outline in order, not {_shown(corners)}"
        elif screened and not (len(sides) == 4 and all((a[0] == b[0]) != (a[1] == b[1]) for a, b in sides)):
            yield (
                f"{key}.corners_m",
                f"must be a rectangle along the axes, as AERSCREEN takes it, not {_shown(corners)}",
            )


type _Corner = tuple[Fraction, Fraction]


def _sides(corners: list[list[float]]) -> list[tuple[_Corner, _Corner]]:
    """The sides of an outline in the decimals of the file, so that a point on a side is found without rounding."""
    exact = [(Fraction(str(x)), Fraction(str(y))) for x, y in corners]
    return list(itertools.pairwise([*exact, exact[0]]))


def _turn(a: _Corner, b: _Corner, c: _Corner) -> Fraction:
    """Above 0 when c lies to the left of the line from a to b, and 0 when it lies on the line."""
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _on(side: tuple[_Corner, _Corner], point: _Corner) -> bool:
    return _turn(*side, point) == 0 and all(min(ends) <= x <= max(ends) for *ends, x in zip(*side, point))


def _meet(one: tuple[_Corner, _Corner], other: tuple[_Corner, _Corner]) -> bool:
    """True when two sides of an outline cut or touch each other anywhere but in the corner they share."""
    if any(_on(one, end) and end not in one for end in other) or any(
        _on(other, end) and end not in other for end in one
    ):
        return True
    (a, b), (c, d) = one, other
    return _turn(a, b, c) * _turn(a, b, d) < 0 and _turn(c, d, a) * _turn(c, d, b) < 0


def _inside(point: list[float], corners: list[list[float]]) -> bool:
    """True when the point is on no side and a line towards the east cuts the outline an odd number of times."""
    x, y = Fraction(str(point[0])), Fraction(str(point[1]))
    sides = _sides(corners)
    if any(_on(side, (x, y)) for side in sides):
        return False
    cuts = [x < a[0] + (y - a[1]) / (b[1] - a[1]) * (b[0] - a[0]) for a, b in sides if (a[1] > y) != (b[1] > y)]
    return sum(cuts) % 2 == 1


def _distance_to_outline(point: list[float], corners: list[list[float]]) -> float:
    """Shortest distance in m from a point to the sides of an outline."""
    distances = []
    for a, b in itertools.pairwise([*corners, corners[0]]):
        along = sum((x - p) * (q - p) for x, p, q in zip(point, a, b)) / math.dist(a, b) ** 2
        foot = [p + min(max(along, 0.0), 1.0) * (q - p) for p, q in zip(a, b)]
        distances.append(math.dist(point, foot))
    return min(distances)


def _stack_comparisons(site: dict) -> Problems:
    """The distance to ambient air is taken from inside the property line."""
    corners = site["boundary"]["corners_m"]
    for key, stack in _stacks(site):
        if not _inside(stack["xy_m"], corners):
            yield f"{key}.xy_m", f"must lie inside boundary.corners_m, not at {_shown(stack['xy_m'])}"
        # Rounded first, so that the last digits of the calculation do not decide at the edge.
        elif (
            stack["id"] == site["screening"]["unit"] and round(_distance_to_outline(stack["xy_m"], corners), 6) <= 0.05
        ):
            reason = "must lie more than 0.05 m inside boundary.corners_m, since AERSCREEN reads the distance with one decimal"
            yield f"{key}.xy_m", f"{reason}, not at {_shown(stack['xy_m'])}"


def _id_comparisons(site: dict) -> Problems:
    """BPIPPRM is given the buildings and the stacks by their ids."""
    if has_boiler(site) and site["boiler"]["id"] in [unit["id"] for unit in site["generator"]["unit"]]:
        yield "boiler.id", f"must differ from every generator.unit.id, not {_shown(site['boiler']['id'])}"
    stacks = {stack["id"]: key for key, stack in _stacks(site)}
    for i, building in enumerate(site["building"], start=1):
        if building["id"] in stacks:
            reason = f"must differ from {stacks[building['id']]}.id, not {_shown(building['id'])}"
            yield f"building (item {i}).id", reason


def _schedule_comparisons(scenarios: dict) -> Problems:
    """The test bound takes one engine in each hour of the window, so it has to cover the schedule."""
    window, hours = scenarios["test_window_hours"], scenarios["scheduled_hours"]
    for unit, hour in hours.items():
        if hour not in window:
            yield f"scenarios.scheduled_hours.{unit}", f"must be one of the test_window_hours, not {hour}"
        elif list(hours.values()).count(hour) > 1:
            yield f"scenarios.scheduled_hours.{unit}", f"must be an hour of its own, and {hour} comes twice"


def column_prefix(scenario: str) -> str:
    """The start of the column names of one scenario, which is the first word of its id, such as "nightrun" for "Night-run in winter"."""
    return scenario.split()[0].replace("-", "").lower()


def field_column(scenario: str, name: str) -> str:
    """The column of ``receptor_fields.csv`` for a field of one scenario. The annual mean keeps its name as it is."""
    return name if SCENARIO_FIELDS[name] == "no2_annual" else f"{column_prefix(scenario)}_{name}"


def _period_problems(period: dict, years: list[int]) -> Problems:
    """A dated period has to lie in the hours that are modelled."""
    try:
        start = dt.date.fromisoformat(period["start_date"])
    except ValueError:
        yield "hours.start_date", f"must be a day of the calendar, not {_shown(period['start_date'])}"
        return
    left = (dt.date(years[-1], 12, 31) - start).days * 24 + 25 - period["start_hour"]
    if start.year not in years:
        yield "hours.start_date", f"must lie in meteorology.years, not on {_shown(period['start_date'])}"
    elif period["length_h"] > left:
        reason = f"must be at most {left} h, from its start to the end of meteorology.years, not {period['length_h']}"
        yield "hours.length_h", reason


def _running_problems(scenario: dict, site: dict) -> Problems:
    """The engines of one scenario with its hours and its load."""
    engines, hours = scenario["engines"], scenario["hours"]
    if engines == "none":
        if not has_boiler(site):
            yield "engines", "must not be 'none', since the site has no boiler"
        if hours != "every":
            yield "hours", f"must be 'every' when engines is 'none', since the boiler is always on, not {_shown(hours)}"
        if "load" in scenario:
            yield "load", "must be left out when engines is 'none'"
    elif "load" not in scenario:
        yield "load", "is required for a scenario with engines, and is missing"
    if engines == "one" and hours == "schedule":
        yield "hours", "must not be 'schedule' when engines is 'one', since the schedule says which engine runs"
    if isinstance(hours, dict):
        yield from _period_problems(hours, site["meteorology"]["years"])


def _result_problems(scenario: dict) -> Problems:
    """The results of one scenario, and the columns and notes that go with them."""
    results, notes = scenario["results"], scenario.get("notes", {})
    for key, names, needs in (
        ("results", results, SCENARIO_RESULTS),
        ("fields", scenario.get("fields", []), SCENARIO_FIELDS),
        ("notes", notes, SCENARIO_NOTES),
    ):
        for name in names:
            if needs[name] not in results:
                yield key, f"must not hold {_shown(name)} without {_shown(needs[name])} among the results"
    if "completeness" in results and scenario["hours"] not in ("every", "window"):
        # The rows give a month the weather of another year, and these hours would change with it.
        yield "results", "must not hold 'completeness' unless hours is 'every' or 'window'"
    if scenario["engines"] == "none":
        for name, note in notes.items():
            if "load" in [part for _, part, _, _ in string.Formatter().parse(note)]:
                yield f"notes.{name}", "uses the field {load}, and a scenario without engines has no load"


def _scenario_comparisons(site: dict) -> Problems:
    scenarios = site["scenarios"]["run"]
    first: dict[str, str] = {}
    for i, scenario in enumerate(scenarios, start=1):
        for key, reason in (*_running_problems(scenario, site), *_result_problems(scenario)):
            yield f"scenarios.run (item {i}).{key}", reason
        # Without a boiler {boiler} is empty, so that a label needs words of its own.
        for key in ("label", "page_label"):
            if not scenario.get(key, "-").format(engines="-", boiler="").strip():
                yield f"scenarios.run (item {i}).{key}", "must have words beside {boiler}"
        same = first.setdefault(column_prefix(scenario["id"]), scenario["id"])
        if same != scenario["id"]:
            reason = f"must not start with the word of {_shown(same)}, since it names the columns of the scenario"
            yield f"scenarios.run (item {i}).id", f"{reason}, not {_shown(scenario['id'])}"
    # The table of the first and the column of the second do not say which scenario they are for.
    for key, name in (("results", "completeness"), ("fields", "annual_no2_total_conversion")):
        holders = [i for i, scenario in enumerate(scenarios, start=1) if name in scenario.get(key, [])]
        if len(holders) > 1:
            yield (
                f"scenarios.run (item {holders[1]}).{key}",
                f"must not hold {_shown(name)}, which item {holders[0]} has",
            )


def _site_comparisons(site: dict) -> Problems:
    yield from _objective_comparisons(site)
    yield from _scenario_comparisons(site)
    outlines = list(_outline_comparisons(site))
    yield from outlines
    if not outlines:
        yield from _stack_comparisons(site)
    yield from _schedule_comparisons(site["scenarios"])
    years = site["meteorology"]["years"]
    if years[0] // 100 != years[-1] // 100:
        yield "meteorology.years", f"must lie in one century, since AERMOD writes two digits, not {_shown(years)}"
    low, high = site["screening"]["min_temperature_k"], site["screening"]["max_temperature_k"]
    if low >= high:
        yield "screening.min_temperature_k", f"must be below max_temperature_k, {high} K, not {low}"
    grids = site["receptors"]["grids"]
    if any(b[0] <= a[0] for a, b in itertools.pairwise(grids)):
        yield "receptors.grids", f"must go from the smallest half width to the largest, not {_shown(grids)}"
    # The receptor list names a grid by its spacing.
    if len({f"{spacing:g}" for _, spacing in grids}) < len(grids):
        yield "receptors.grids", f"must have a spacing of its own for each grid, not {_shown(grids)}"
    for i, (half, spacing) in enumerate(grids, start=1):
        if spacing > half:
            yield f"receptors.grids (item {i})", f"must have a spacing of at most its half width, not {spacing}"
        elif not math.isclose(half / spacing, round(half / spacing)):
            reason = f"must have a half width that is a whole number of spacings, not {half} with {spacing}"
            yield f"receptors.grids (item {i})", reason
    corners = site["boundary"]["corners_m"]
    shortest = min(math.dist(a, b) for a, b in itertools.pairwise([*corners, corners[0]]))
    if site["boundary"]["spacing_m"] >= 2 * shortest:
        yield (
            "boundary.spacing_m",
            f"must be less than twice the shortest side, {shortest:g} m, not {site['boundary']['spacing_m']}",
        )
    yield from _id_comparisons(site)


def _inventory_comparisons(inventory: dict) -> Problems:
    total = sum(inventory["d2_cycle"]["weights"].values())
    if not math.isclose(total, 1, abs_tol=1e-6):
        yield "d2_cycle.weights", f"must add up to 1, not {total}"
    for i, item in enumerate(inventory["comparison"], start=1):
        if item["pollutant"] == "NOx" and not {"sheet_label", "standard_label"} <= item.keys():
            yield f"comparison (item {i})", "must have a sheet_label and a standard_label, since it is the one for NOx"
        for name in item["ap42"]:
            if not name.startswith(f"{item['pollutant']}_ap42"):
                start = _shown(f"{item['pollutant']}_ap42")
                wanted = f"must name AP-42 factors of the pollutant of this item, which start with {start}"
                yield f"comparison (item {i}).ap42", f"{wanted}, not {_shown(name)}"

    if "NOx" not in [item["pollutant"] for item in inventory["comparison"]]:
        yield "comparison", "must have an item for NOx, which the hand calculations read"


def _no2_comparisons(no2: dict) -> Problems:
    arm2 = no2["arm2"]
    if no2["olm"]["equilibrium_ratio"] != 0.9:
        reason = "must be 0.9, AERMOD's default, which the direct ozone-limiting runs use"
        yield "olm.equilibrium_ratio", f"{reason}, not {no2['olm']['equilibrium_ratio']}"
    # The checks run every curve through the search, the one of the US EPA too.
    for reason in _search_problems(arm2, tuple(arm2["coefficients"])):
        yield "arm2.floor_search_ug_m3", reason


def _checks_comparisons(checks: dict) -> Problems:
    given = [
        (scenario["engines"], scenario["hours"], scenario["load"])
        for scenario in checks["worked_cases"]["scenarios"]["run"]
    ]
    for wanted in (("all", "schedule", "governing"), ("one", "window", "governing"), ("all", "every", "emergency")):
        if wanted not in given:
            engines, hours, load = map(repr, wanted)
            reason = f"must have a scenario with engines = {engines}, hours = {hours} and load = {load}, which a worked case runs"
            yield "worked_cases.scenarios.run", reason
    arm2 = checks["worked_cases"]["arm2"]
    for reason in _search_problems(arm2, tuple(arm2["coefficients"])):
        yield "worked_cases.arm2.floor_search_ug_m3", reason


def _search_problems(arm2: dict, categories: tuple[str, ...]) -> Iterator[str]:
    """The curves swing up again far beyond the data, so the search has to start above the bound and meet it."""
    start, stop, step = arm2["floor_search_ug_m3"]
    lowest = arm2["ratio_bounds"][0]
    for category in categories:
        steps = range(math.ceil((stop - start) / step))
        ratios = (_polynomial(arm2["coefficients"][category], start + i * step) for i in steps)
        if next(ratios) <= lowest or all(ratio > lowest for ratio in ratios):
            reason = f"must cover the first fall of the curve {category!r} to {lowest}, the lowest ratio"
            yield f"{reason}, not {_shown(arm2['floor_search_ug_m3'])}"


def _statistics_comparisons(statistics: dict) -> Problems:
    """The rule of AERMOD for a short day, and the rank of the 98th percentile in the national guidance."""
    hours, step = statistics["daily"]["min_valid_hours"], statistics["daily"]["p98_rank_step_days"]
    if hours != 18:
        yield "daily.min_valid_hours", f"must be 18, by which AERMOD divides a shorter day, not {hours}"
    if step != 50:
        reason = "must be 50, since the guidance goes down by one rank for every 50 valid days"
        yield "daily.p98_rank_step_days", f"{reason}, not {step}"


def _polynomial(coefficients: list[float], x: float) -> float:
    return sum(c * x**n for n, c in enumerate(coefficients))


def _calpuff_comparisons(calpuff: dict) -> Problems:
    cells = calpuff["grid"]["cells"]
    for name in ("IBCOMP", "JBCOMP", "IBSAMP", "JBSAMP"):
        if calpuff["control"][name] > cells:
            yield (
                f"control.{name}",
                f"must be at most {cells}, the number of grid.cells, not {calpuff['control'][name]}",
            )
    written: list[float] = []
    for i, (start, stop, step) in enumerate(calpuff["quantiles"]["levels"], start=1):
        # numpy.arange takes the step as the difference of its first two values.
        levels = [start + ((start + step) - start) * k for k in range(math.ceil((stop - start) / step))]
        if levels[-1] > 100:
            yield f"quantiles.levels (item {i})", f"must end at 100 % or below, and its last level is {levels[-1]}"
        written += [round(level, 2) for level in levels]
    if len(set(written)) < len(written):
        twice = min(level for level, count in Counter(written).items() if count > 1)
        yield "quantiles.levels", f"must give each level once at two decimals, and {twice} is repeated"
    low, high = calpuff["numerics"]["ratio_band"]
    if high >= 2 or not math.isclose(low + high, 2):
        yield (
            "numerics.ratio_band",
            f"must lie between 0 and 2 and reach as far below 1 as above it, not {_shown([low, high])}",
        )


def _landcover_comparisons(landcover: dict) -> Problems:
    if landcover["method"]["airport_rule"] and "urban" not in landcover["tables"]["roughness"]:
        yield "tables.roughness.urban", "is required while method.airport_rule is true, and is missing"
    for name, values in landcover["land_use"].items():
        first: dict[str, str] = {}
        for land_use in landcover["tables"]["roughness"]:
            key = _under(f"land_use.{name}", land_use)
            if land_use not in values:
                yield key, "is required for a type of tables.roughness, and is missing"
                continue
            other = first.setdefault(values[land_use], land_use)
            if other != land_use:
                yield key, f"must differ from that of {other}, not {_shown(values[land_use])}"


def _window_comparisons(landcover: dict, site: dict) -> Problems:
    """The square or circle that is averaged has to lie in the downloaded window."""
    station, around_site = landcover["around_station"], landcover["around_site"]
    radius = station["roughness_radius_m"]
    for name, area, latitude, reach in (
        ("around_station", station, site["meteorology"]["surface_latitude"], max(radius, station["box_half_width_m"])),
        ("around_site", around_site, site["site"]["latitude"], max(radius, around_site["radius_m"])),
    ):
        north, east = area["window_deg"]
        held = min(north * units.M_PER_DEG_LAT, east * units.M_PER_DEG_LON_EQ * math.cos(math.radians(latitude)))
        if held < reach:
            yield f"{name}.window_deg", f"must reach {reach:g} m from the centre, and it reaches {math.floor(held)} m"


def _map_comparisons(settings: dict, site: dict) -> Problems:
    """The site and both stations have to lie in the land cover window of the location map and within its limits."""
    marks = (("site", ""), ("meteorology", "surface_"), ("baseline", ""))
    centre_lat, centre_lon = settings["centre_deg"]
    km_east = units.M_PER_DEG_LON_EQ / units.M_PER_KM * math.cos(math.radians(centre_lat))  # km per degree
    for axis, window, limits, centre, km in (
        ("latitude", "window_lat_deg", "ylim_km", centre_lat, units.M_PER_DEG_LAT / units.M_PER_KM),
        ("longitude", "window_lon_deg", "xlim_km", centre_lon, km_east),
    ):
        for table, prefix in marks:
            value = site[table][f"{prefix}{axis}"]
            reason = f"must hold {table}.{prefix}{axis} of site.toml, which is"
            if not settings[window][0] <= value <= settings[window][1]:
                yield f"location_map.{window}", f"{reason} {value:g}"
            offset = (value - centre) * km
            if not settings[limits][0] <= offset <= settings[limits][1]:
                yield f"location_map.{limits}", f"{reason} {offset:.4g} km from centre_deg"


def _figure_comparisons(figures: dict) -> Problems:
    names: dict[str, str] = {}
    for figure, settings in figures.items():
        if "file" in settings:
            # Windows does not tell capitals from small letters in a file name.
            first = names.setdefault(settings["file"].lower(), figure)
            if first != figure:
                yield f"{figure}.file", f"must differ from {first}.file, not {_shown(settings['file'])}"
    frame = figures["style"]["map_frame"]
    if frame["arrow_tip_inset"] >= frame["arrow_label_inset"]:
        reason = f"must be below arrow_label_inset, {frame['arrow_label_inset']}, or the north arrow points down"
        yield "style.map_frame.arrow_tip_inset", f"{reason}, not {frame['arrow_tip_inset']}"
    marks = figures["style"]["site_marks"]
    smallest = min(marks["marker_pt"], marks["small_marker_pt"])
    if marks["edge_width_pt"] >= smallest:
        reason = f"must be below the smallest stack marker, {smallest} pt, or it covers the colour of the marker"
        yield "style.site_marks.edge_width_pt", f"{reason}, not {marks['edge_width_pt']}"
    for figure, edges in (("wind_rose", "speed_bins_m_s"), ("completeness", "class_bounds_pct")):
        classes, found = len(figures[figure][edges]) - 1, len(figures[figure]["class_colours"])
        if found != classes:
            yield f"{figure}.class_colours", f"must have {classes} items, one for each class of {edges}, not {found}"
    curves = figures["arm2_curves"]
    (nox, no2), (start, stop, _) = curves["line_label_at_ug_m3"], curves["nox_range_ug_m3"]
    if not (start <= nox <= stop and no2 <= curves["no2_ylim_ug_m3"]):
        reason = f"must lie on the axes, {start} to {stop} and 0 to {curves['no2_ylim_ug_m3']} ug/m3"
        yield "arm2_curves.line_label_at_ug_m3", f"{reason}, not at {_shown([nox, no2])}"


LOAD_WORDS = {100: "full", 50: "half"}


def load_text(*loads: int) -> str:
    """Generator loads (%) in words: "full load", "half load", "75% load", or "full or half load"."""
    return " or ".join(LOAD_WORDS.get(load, f"{load}%") for load in loads) + " load"


def clock_text(hours: list[int]) -> str:
    """A window of hour-ending values as clock times: [10, ..., 17] reads "09:00 to 17:00"."""
    return f"{min(hours) - 1:02d}:00 to {max(hours):02d}:00"


def case_fields(cases: dict, site: dict, roughness: dict, base_load: int) -> dict[str, dict[str, Any]]:
    """What is filled into the name and description of each sensitivity case.

    ``roughness`` is the table of ``landcover.toml`` and ``base_load`` the
    governing load of NOx in %. ``sensitivity.py`` adds the roughness length
    of the land around the site, which it reads from the land cover, and
    compares the names again with it before the first run.
    """
    height, window = site["generator"]["stack_height_m"], site["scenarios"]["test_window_hours"]
    fields: dict[str, dict[str, Any]] = {case: {} for case in cases}
    fields["stack_raised"] = {
        "height": height + cases["stack_raised"]["height_increment_m"],
        "base_height": height,
    }
    fields["stack_gep"] = {"height": cases["stack_gep"]["height_m"]}
    fields["test_load"] = {"load": cases["test_load"]["load_percent"], "base_load": load_text(base_load)}
    fields["midday_window"] = {
        "window": clock_text(cases["midday_window"]["window_hours"]),
        "base_window": clock_text(window),
    }
    fields["night_window"] = {"window": clock_text(cases["night_window"]["window_hours"])}
    fields["arm2_alternate"] = {
        "category": cases["arm2_alternate"]["category"],
        "base_category": site["baseline"]["station_category_for_arm2"],
    }
    fields["urban"] = {"population": cases["urban"]["population"]}
    fields["second_sounding"] = {"station": site["meteorology"]["upper_air_alternate"]}
    fields["roughness_table"] = {"z0": max(roughness[cases["roughness_table"]["land_use"]])}
    return fields


def repeated_names(names: dict[str, str]) -> Problems:
    """Sensitivity cases with the name of an earlier one, as the names read after a table was written and read again."""
    seen: dict[str, str] = {}
    for case, name in names.items():
        first = seen.setdefault(name.strip(), case)
        if first != case:
            yield f"cases.{case}.name", f"must differ from cases.{first}.name, and both give {_shown(name.strip())}"


def _case_text_comparisons(cases: dict, fields: dict[str, dict[str, Any]]) -> Problems:
    names = {}
    for case, settings in cases.items():
        for part in ("name", "description"):
            try:
                text = settings[part].format(**fields[case])
            except KeyError:  # the roughness length, which the run adds
                continue
            except ValueError, TypeError, OverflowError:
                given = ", ".join(f"{name} = {_shown(value)}" for name, value in fields[case].items())
                yield f"cases.{case}.{part}", f"has a format that does not suit {given}, in {_shown(settings[part])}"
                continue
            if part == "name":
                names[case] = text
    yield from repeated_names(names)


def _sensitivity_comparisons(sensitivity: dict, aermod: dict, site: dict) -> Problems:
    """The cases read the responses at the governing load of NOx and keep the runs apart by their names."""
    base = aermod["loads"]["governing_percent"]["NOx"]
    if sensitivity["cases"]["test_load"]["load_percent"] == base:
        reason = f"must differ from loads.governing_percent.NOx in aermod.toml, not {base}"
        yield "cases.test_load.load_percent", reason
    raised = site["generator"]["stack_height_m"] + sensitivity["cases"]["stack_raised"]["height_increment_m"]
    if round(raised) == round(sensitivity["cases"]["stack_gep"]["height_m"]):
        reason = (
            f"must round to another whole metre than the raised stack, {raised:g} m, since both name their run by it"
        )
        yield "cases.stack_gep.height_m", f"{reason}, not {sensitivity['cases']['stack_gep']['height_m']}"


def _aermod_comparisons(aermod: dict) -> Problems:
    rate = aermod["run"]["unit_rate_g_per_s"]
    if round(rate, 6) != rate:
        yield "run.unit_rate_g_per_s", f"must have at most the six decimals of the AERMOD input file, not {rate}"
    governing, emergency = (aermod["loads"][name]["NOx"] for name in ("governing_percent", "emergency_percent"))
    if emergency != [governing]:
        reason = f"must be [{governing}], the load of governing_percent.NOx, which the sensitivity runs carry"
        yield "loads.emergency_percent.NOx", f"{reason}, not {_shown(emergency)}"


def _source_id_comparisons(aermod: dict, site: dict) -> Problems:
    loads, form = site["generator"]["loads_percent"], aermod["sources"]["id_format"]
    numbers = range(1, len(site["generator"]["unit"]) + 1)
    names = [form.format(number=number, load=load) for number in numbers for load in loads]
    if has_boiler(site):
        names.append(site["boiler"]["id"])
    for name in dict.fromkeys(names):
        if names.count(name) > 1:
            yield "sources.id_format", f"must give each source an id of its own, and {_shown(name)} comes twice"
            return
        elif any(SOURCE_ID.problems("", name)):
            yield "sources.id_format", f"must give {SOURCE_ID.form}, not {_shown(name)}"
            return


def _boiler_comparisons(files: dict[str, dict]) -> Iterator[tuple[str, str, str]]:
    """The file, the key and the reason for each setting that only a boiler uses.

    A case without a boiler can share the inventory and the checks file with one that has a boiler, so these two may
    hold their key all the same.
    """
    boiler = has_boiler(files["site"])
    for file, table, name in (
        ("site", "scenarios", "boiler_hours_per_year"),
        ("inventory", "register", "boiler_pollutants"),
        ("checks", "hand_calculations", "boiler_velocity_range_m_per_s"),
    ):
        if file not in files:
            continue
        given = name in files[file][table]
        if boiler and not given:
            yield file, f"{table}.{name}", "is required for the boiler of site.toml, and is missing"
        elif given and not boiler and file == "site":
            yield file, f"{table}.{name}", "must be left out, since the site has no boiler"


# The tables of the pages that only some results of a scenario fill.
PAGE_RESULTS = {
    "completeness": ("completeness",),
    "baseline_methods": ("baseline_methods",),
    "conditions": ("design_hours", "highest_hour"),
    "results_pm": ("pm25",),
}


def _scenario_uses(files: dict[str, dict]) -> Iterator[tuple[str, str, str]]:
    """The file, the key and the reason where a file names a scenario that does not give what it is named for."""
    scenarios = {scenario["id"]: scenario for scenario in files["site"]["scenarios"]["run"]}
    direct = files["checks"]["direct_runs"] if "checks" in files else {}
    for key, engines, hours, wanted in (
        ("fleet_scenario", ("all",), ("every", "window"), "all engines in every hour or in the window"),
        ("unit_scenario", ("one", "all"), ("window",), "engines in the window"),
    ):
        named = scenarios.get(direct.get(key))
        if named and (named["engines"] not in engines or named["hours"] not in hours):
            yield "checks", f"direct_runs.{key}", f"must name a scenario with {wanted}, not {_shown(named['id'])}"
    if "unit_scenario" in direct and "unit" not in direct:
        yield "checks", "direct_runs.unit", "is required with unit_scenario, and is missing"
    maps = (("map_near", "no2_dv_total_conversion"), ("map_domain", "no2_dv_arm2")) if "figures" in files else ()
    for figure, name in maps:
        named = scenarios.get(files["figures"][figure].get("scenario"))
        if named and name not in named.get("fields", []):
            reason = f"must name a scenario with {name!r} among its fields, not {_shown(named['id'])}"
            yield "figures", f"{figure}.scenario", reason
    columns = files["sensitivity"]["columns"] if "sensitivity" in files else []
    given = [(column["scenario"], column["statistic"]) for column in columns]
    for i, (scenario, statistic) in enumerate(given, start=1):
        needed = SENSITIVITY_STATISTICS[statistic]
        if scenario in scenarios and needed not in scenarios[scenario]["results"]:
            yield "sensitivity", f"columns (item {i})", f"needs {needed!r} among the results of {_shown(scenario)}"
        if (scenario, statistic) in given[: i - 1]:
            yield "sensitivity", f"columns (item {i})", f"must not repeat {statistic!r} of {_shown(scenario)}"
    results = {name for scenario in scenarios.values() for name in scenario["results"]}
    for page, tables in files["report"]["pages"].items() if "report" in files else ():
        for name in tables:
            if name in PAGE_RESULTS and results.isdisjoint(PAGE_RESULTS[name]):
                wanted = _one_of(PAGE_RESULTS[name])
                yield "report", _under("pages", page), f"lists {name!r}, and no scenario of site.toml has {wanted}"


def _cross_comparisons(files: dict[str, dict]) -> Iterator[tuple[str, str, str]]:
    """The file, the key and the reason."""
    alone = {
        "site": _site_comparisons,
        "inventory": _inventory_comparisons,
        "no2": _no2_comparisons,
        "statistics": _statistics_comparisons,
        "checks": _checks_comparisons,
        "calpuff": _calpuff_comparisons,
        "aermod": _aermod_comparisons,
        "figures": _figure_comparisons,
        "landcover": _landcover_comparisons,
    }
    for file, compare in alone.items():
        if file in files:
            yield from ((file, key, reason) for key, reason in compare(files[file]))
    if "landcover" in files and "figures" in files:
        # Cells without a land use type show the background.
        surface = files["figures"]["style"]["colours"]["surface"]
        for land_use, colour in files["landcover"]["land_use"]["colours"].items():
            if colour == surface:
                reason = f"must differ from style.colours.surface in figures.toml, not {_shown(colour)}"
                yield "landcover", _under("land_use.colours", land_use), reason
    if "site" not in files:
        return
    yield from _boiler_comparisons(files)
    yield from _scenario_uses(files)
    if "report" in files and "inventory" in files:
        register = files["inventory"]["register"]
        # The fuel gives SO2 for every source.
        known = {"SO2", *register["generator_pollutants"]}
        if has_boiler(files["site"]):
            known.update(register.get("boiler_pollutants", []))
        for name in files["report"]["annual"]["pollutants"]:
            if name not in known:
                yield "report", "annual.pollutants", f"names {_shown(name)}, which the inventory does not have"
    if "landcover" in files:
        for key, reason in _window_comparisons(files["landcover"], files["site"]):
            yield "landcover", key, reason
    if "figures" in files:
        for key, reason in _map_comparisons(files["figures"]["location_map"], files["site"]):
            yield "figures", key, reason
    if "sensitivity" in files and "aermod" in files:
        for key, reason in _sensitivity_comparisons(files["sensitivity"], files["aermod"], files["site"]):
            yield "sensitivity", key, reason
    if "sensitivity" in files and "landcover" in files and "aermod" in files:
        base_load = files["aermod"]["loads"]["governing_percent"]["NOx"]
        cases, roughness = files["sensitivity"]["cases"], files["landcover"]["tables"]["roughness"]
        if cases["roughness_table"]["land_use"] in roughness:
            for key, reason in _case_text_comparisons(cases, case_fields(cases, files["site"], roughness, base_load)):
                yield "sensitivity", key, reason
    if "aermod" in files:
        for key, reason in _source_id_comparisons(files["aermod"], files["site"]):
            yield "aermod", key, reason
    if "calpuff" in files:
        fraction = files["calpuff"]["comparison"]["top_hours_fraction"]
        days = sum(366 if calendar.isleap(year) else 365 for year in files["site"]["meteorology"]["years"])
        if round(fraction * days * 24) < 1:
            reason = f"must pick at least one hour of the meteorology.years in site.toml, not {fraction:g} of them"
            yield "calpuff", "comparison.top_hours_fraction", reason
        index, years = files["calpuff"]["runs"]["prime_year_index"], len(files["site"]["meteorology"]["years"])
        if index >= years:
            reason = (
                f"counts from 0 and must be below {years}, the number of meteorology.years in site.toml, not {index}"
            )
            yield "calpuff", "runs.prime_year_index", reason
        else:
            year, months = files["site"]["meteorology"]["years"][index], files["calpuff"]["runs"]["prime_months"]
            rank, days = (
                files["calpuff"]["comparison"]["period_rank"],
                sum(calendar.monthrange(year, m)[1] for m in months),
            )
            if rank > days:
                reason = f"must be at most {days}, the number of days in runs.prime_months, not {rank}"
                yield "calpuff", "comparison.period_rank", reason
    if "figures" in files:
        (x, y), corners = files["site"]["receptors"]["centre_m"], files["site"]["boundary"]["corners_m"]
        needed = max(max(abs(a - x), abs(b - y)) for a, b in corners)
        if "scenario" in files["figures"]["map_near"] and files["figures"]["map_near"]["half_width_m"] < needed:
            reason = f"must reach every corner of the property line, {needed:g} m from the receptor centre in site.toml"
            yield "figures", "map_near.half_width_m", f"{reason}, not {files['figures']['map_near']['half_width_m']}"
    if "sensitivity" in files:
        near, grids = files["sensitivity"]["receptors"]["near_grids"], len(files["site"]["receptors"]["grids"])
        if near > grids:
            reason = f"must be at most {grids}, the number of receptors.grids in site.toml, not {near}"
            yield "sensitivity", "receptors.near_grids", reason


def comparison_problems(files: dict[str, dict]) -> list[str]:
    """Numbers whose range depends on another one, among parsed files that match the schema one by one."""
    return [f"{file}.toml: {key} {reason}." for file, key, reason in _cross_comparisons(files)]


def folder_problems(folder: Path | None = None) -> list[str]:
    """The problems of a configuration folder. An empty list means that it is valid."""
    folder = Path(folder) if folder else config.CONFIG_DIR
    names = dict.fromkeys([*SCHEMA, *sorted(path.stem for path in folder.glob("*.toml"))])
    problems, files = _read_files({name: folder / f"{name}.toml" for name in names}, SCHEMA)
    return problems + reference_problems(files) + comparison_problems(files)


def case_problems(case: Path) -> list[str]:
    """The problems of a further case, with the files that it shares. An empty list means that it is valid."""
    tables = SCHEMA | {"site": CASE_SITE}
    problems, files = _read_files({"site": case / config.CASE_FILE}, tables)
    stray: list[str] = []
    if not problems:  # the list of own topics can be used
        own = files["site"]["own_settings"]
        paths = {name: (case / "config" if name in own else config.CONFIG_DIR) / f"{name}.toml" for name in TOPICS}
        problems, others = _read_files(paths, tables)
        files |= others
        problems += reference_problems(files) + comparison_problems(files)
        stray = [path.name for path in sorted((case / "config").glob("*.toml")) if path.stem not in own]
    # The site of a further case has another file name. A value of the user stands in quotes and is left as it is.
    pattern = re.compile(r"(?<!\w)'[^']*'|site\.toml")
    problems = [pattern.sub(lambda m: m[0] if m[0][0] == "'" else config.CASE_FILE, problem) for problem in problems]
    return problems + [
        f"{name}: the file is in config/ of the case, and own_settings does not list it." for name in stray
    ]


def _read_files(paths: dict[str, Path], tables: dict[str, Table]) -> tuple[list[str], dict[str, dict]]:
    """The problems of single files, and the content of the files that have none."""
    problems: list[str] = []
    files: dict[str, dict] = {}
    for name, path in paths.items():
        if not path.exists():
            problems.append(f"{name}.toml: the file is required and is missing.")
            continue
        try:
            # Read as config.load() reads it.
            with path.open("rb") as handle:
                data = tomllib.load(handle)
        except OSError as error:
            problems.append(f"{name}.toml: the file cannot be opened, {error.strerror}.")
            continue
        except (ValueError, RecursionError) as error:
            problems.append(f"{name}.toml: the file cannot be read as TOML, {error}.")
            continue
        found = file_problems(name, data, tables)
        problems += found
        if not found:
            files[name] = data
    return problems, files


def validate(folder: Path | None = None) -> None:
    """Raise ``ConfigError`` when a configuration folder, or without one the selected case, does not match the schema."""
    of_a_case = folder is None and config.further()
    problems = case_problems(config.CASE) if of_a_case else folder_problems(folder)
    if problems:
        raise ConfigError("\n".join(problems))
