"""The CALPUFF inputs, the control file and the comparison, on synthetic hours."""

import csv
from pathlib import Path

import numpy as np
import pytest

from plumetrace import aermod, bpip, calpuff, config, met, post, runs, schema, sensitivity
from plumetrace.schema import ConfigError

HOURS = 6


@pytest.fixture
def aermet(tmp_path, monkeypatch):
    """Six hours of AERMET files, of which the first and the fourth are missing. The temperature of an hour is its number."""
    missing = np.array([True, False, False, True, False, False])

    def field(k, valid):
        return valid if not missing[k] else 999.0

    surface = [" ".join([f"31 1 1 1 {k + 1}", *["1.0"] * 13, f"{field(k, 280.0 + k):.1f}"]) for k in range(HOURS)]
    profile = [" ".join([f"31 1 1 {k + 1}", *["1.0"] * 4, f"{field(k, float(k)):.2f}"]) for k in range(HOURS)]
    (tmp_path / f"{met.base_tag()}.sfc").write_text("\n".join(["header", *surface]) + "\n")
    (tmp_path / f"{met.base_tag()}.pfl").write_text("\n".join(profile) + "\n")
    monkeypatch.setattr(aermod, "met_used", lambda tag, met_tag: tmp_path)
    monkeypatch.setattr(aermod, "load_unit", lambda tag: {"flags": (np.zeros(HOURS, dtype=bool), missing)})
    work = tmp_path / "work"
    work.mkdir()
    return work


def written(work):
    """Hour and temperature of each record that CALPUFF is given, from the profile file."""
    return [(int(p[3]), float(p[8])) for p in map(str.split, (work / "PROFILE.DAT").read_text().splitlines())]


@pytest.mark.parametrize("hours", [slice(1, 5), slice(-5, -1)])
def test_missing_hour_takes_the_last_valid_one(aermet, hours):
    calpuff.prepare_met(aermet, hours)
    assert written(aermet) == [(2, 1.0), (3, 2.0), (4, 2.0), (5, 4.0)]


@pytest.mark.parametrize("hours", [slice(3, None), slice(-3, None)])
def test_first_hour_of_a_period_takes_the_last_valid_one_before_it(aermet, hours):
    calpuff.prepare_met(aermet, hours)
    assert written(aermet) == [(4, 2.0), (5, 4.0), (6, 5.0)]


@pytest.mark.parametrize("hours", [slice(None, 3), slice(0, 3)])
def test_period_from_the_first_hour_has_nothing_before_it(aermet, hours):
    with pytest.raises(runs.RunError, match="no valid hour at or before the start"):
        calpuff.prepare_met(aermet, hours)


def test_period_without_a_start_begins_at_the_first_hour(aermet, monkeypatch):
    flags = (np.zeros(HOURS, dtype=bool), np.array([False, False, False, True, False, False]))
    monkeypatch.setattr(aermod, "load_unit", lambda tag: {"flags": flags})
    calpuff.prepare_met(aermet, slice(None, 4))
    assert written(aermet) == [(1, 999.0), (2, 1.0), (3, 2.0), (4, 2.0)]


@pytest.mark.parametrize("hours", [slice(1, 4), slice(3, 4)])
def test_missing_hour_takes_the_temperature_that_aermet_substituted(aermet, hours):
    # The profile lacks the temperature of the third hour, which is 282.0 K in the surface file. The fourth is missing.
    profile = aermet.parent / f"{met.base_tag()}.pfl"
    profile.write_text(profile.read_text().replace(" 2.00\n", " 99.90\n"))
    counted = calpuff.prepare_met(aermet, hours)["temperature_filled"]
    assert written(aermet)[-1] == (4, 8.85)
    assert counted == (1 if hours.start == 1 else 0)


@pytest.mark.parametrize(("line", "start", "first"), [(3, 3, (4, 2.0)), (2, 4, (5, 4.0))])
def test_unreadable_field_that_is_not_needed_does_no_harm(aermet, line, start, first):
    # The missing fourth hour takes the data of the third, and a period from the valid fifth hour needs neither.
    profile = aermet.parent / f"{met.base_tag()}.pfl"
    lines = profile.read_text().splitlines()
    lines[line] = " ".join([*lines[line].split()[:-1], "*****"])
    profile.write_text("\n".join(lines) + "\n")
    calpuff.prepare_met(aermet, slice(start, None))
    assert written(aermet)[0] == first


# ------------------------------------------------------------------------- notes


def template():
    """A control file with every option that ``control_file`` sets, and the places it fills."""
    names = list(schema.CALPUFF_CONTROL.keys)
    names += ["IBYR", "IBMO", "IBDY", "XBTZ", "IRLG", "MBDW", "IUTMZN", "NX", "NY", "DGRIDKM", "XORIGKM", "YORIGKM"]
    names += ["IECOMP", "JECOMP", "IESAMP", "JESAMP", "Z0IN", "ELEVIN", "XLATIN", "XLONIN", "ANEMHT", "NPT1", "NREC"]
    names += ["XSAMLEN", "MXNEW", "MXSAM", "WSCALM", "SVMIN", "SWMIN"]
    species = [
        "! CSPEC = SO2 !",
        "! CSPEC = NO2 !",
        "! SO2 = 1, 1, 1, 0 !",
        "! NO2 = 1, 1, 1, 0 !",
        "! SO2 = 0, 1, 0, 1, 0, 1, 0 !",
    ]
    places = ["Subgroup (13b)", "! SRCNAM = A !", "!END!", "Subgroup (13c)", "------     ---", "Subgroup (17b)"]
    return "\n".join(
        [
            *species,
            "* PRFDAT = *",
            "* SFCDAT = *",
            *(f"! {n} = 7 !" for n in names),
            *places,
            "--------       ----------",
            "end",
        ]
    )


def notes():
    """The note of each parameter in the settings table."""
    table = calpuff.control_file(template(), [], {}, {}, [], (2031, 1, 1), 24, calpuff.MBDW["isc"])[1]
    return {row["parameter"]: row["note"] for row in table}


def test_grid_is_the_configured_one_unless_it_is_given(monkeypatch):
    monkeypatch.setattr(calpuff, "grid_cells", lambda: 8)
    monkeypatch.setattr(calpuff, "grid_km", lambda: 1.5)

    def grid(**given):
        table = calpuff.control_file(template(), [], {}, {}, [], (2031, 1, 1), 24, calpuff.MBDW["isc"], **given)[1]
        values = {row["parameter"]: row["value"] for row in table}
        return values["NX"], values["NY"], values["DGRIDKM"]

    assert grid() == (8, 8, 1.5)
    assert grid(cells=16) == (16, 16, 1.5)
    assert grid(cell_km=0.75) == (8, 8, 0.75)


def test_notes_of_the_case_are_those_of_the_saved_table():
    saved = {row["parameter"]: row["note"] for row in config.read_csv(config.MODELS / "calpuff" / "settings.csv")}
    assert notes() == saved


@pytest.mark.parametrize(
    ("name", "setting", "note"),
    [
        ("MGAUSS", 0, "uniform vertical distribution in the near field"),
        ("MCTADJ", 0, "no terrain adjustment"),
        ("MCTSG", 1, "sub-grid terrain"),
        ("MSLUG", 1, "slugs in the near field"),
        ("MTRANS", 0, "final plume rise only"),
        ("MTIP", 0, "no stack-tip downwash"),
        ("MSHEAR", 1, "wind shear above stack top"),
        ("MSPLIT", 1, "puff splitting"),
        ("MDISP", 1, "dispersion from measured turbulence, by stability class where none was measured"),
        ("MCTURB", 2, "AERMOD's turbulence profiles"),
        ("MPARTL", 0, "no partial plume penetration"),
        ("MPDF", 0, "no probability density function in convective hours"),
        ("IBCOMP", 3, "computational grid, first cell east-west"),
        ("XMINZI", 20.0, "lowest mixing height"),
    ],
)
def test_note_follows_the_setting(monkeypatch, name, setting, note):
    before = notes()
    monkeypatch.setitem(config.load("calpuff")["control"], name, setting)
    after = notes()
    assert after[name] == note != before[name]
    others = {
        "IBCOMP": {"JBCOMP": "computational grid, first cell north-south"},
        "MDISP": {
            "MCTURB": "not used with this choice of MDISP",
            "ISIGMAV": "lateral turbulence in the profile file is sigma-theta, as AERMET writes it (missing here)",
        },
    }.get(name, {})
    assert after == before | {name: note} | others


def test_note_on_the_time_zone_follows_the_offset(monkeypatch):
    assert notes()["XBTZ"] == "Pacific Standard Time, the time base of the AERMET files"
    monkeypatch.setitem(config.site()["site"], "utc_offset_h", -7)
    assert notes()["XBTZ"] == "local standard time, the time base of the AERMET files"


def test_every_setting_that_the_schema_allows_has_a_note():
    for name, meanings in calpuff.NOTES.items():
        assert set(schema.CALPUFF_CONTROL.keys[name].choices) == set(meanings), name


def test_setting_without_a_note_is_an_error(monkeypatch):
    monkeypatch.setitem(config.load("calpuff")["control"], "MSLUG", 2)
    with pytest.raises(ConfigError, match=r"control\.MSLUG = 2 .* has no note"):
        notes()


# ----------------------------------------------------------------- control file

ENGINE = {
    "id": "G1",
    "stack": "S1",
    "xy": (1500.0, -250.0),
    "height": 6.5,
    "diameter": 0.4,
    "velocity": 30.0,
    "temperature": 700.0,
}
BOILER = {
    "id": "B1",
    "stack": "S2",
    "xy": (10.0, 20.0),
    "height": 9.0,
    "diameter": 0.5,
    "velocity": 5.25,
    "temperature": 420.5,
}
RATES = {"G1": 2.0, "B1": 0.5}
KEYWORDS = ("BUILDHGT", "BUILDWID", "BUILDLEN", "XBADJ", "YBADJ")
DOWNWASH = {
    stack: {name: [first + k] * 36 for k, name in enumerate(KEYWORDS)} for stack, first in (("S1", 1.0), ("S2", 11.0))
}
NEAR = [{"x": "100.0", "y": "-50.0"}, {"x": "0.5", "y": "2000"}]


def dimensions(value):
    """The thirty-six equal values of one building dimension, six to a line."""
    return (",\n" + " " * 16).join([", ".join([f"{value:.2f}"] * 6)] * 6)


def written_file(downwash):
    return calpuff.control_file(
        template(), [ENGINE, BOILER], RATES, DOWNWASH, NEAR, (2031, 2, 1), 672, calpuff.MBDW[downwash], 40, 0.25
    )


@pytest.mark.parametrize("downwash", ["isc", "prime"])
def test_sources_buildings_and_receptors_of_the_control_file(monkeypatch, downwash):
    monkeypatch.setitem(config.load("aermod")["elevations"], "datum_elevation_m", 3.0)
    monkeypatch.setitem(config.site()["receptors"], "flagpole_m", 1.5)
    text = written_file(downwash)[0]

    def building(n, name, first):
        rows = [f"   {n} ! SRCNAM = {name} !"]
        keywords = ["HEIGHT", "WIDTH"] + (["LENGTH", "XBADJ", "YBADJ"] if downwash == "prime" else [])
        return [*rows, *(f"   {n} ! {word} = {dimensions(first + k)} !" for k, word in enumerate(keywords)), "!END!"]

    want = [
        "Subgroup (13b)",
        "   1 ! SRCNAM = G1 !",
        "   1 ! X = 1.5000, -0.2500, 6.50, 3.0, 0.400, 30.000, 700.00, 1., 2.000000E+00 !",
        "   1 ! ZPLTFM  =       .0 !",
        "   1 ! FMFAC  =      1.0 !   !END!",
        "   2 ! SRCNAM = B1 !",
        "   2 ! X = 0.0100, 0.0200, 9.00, 3.0, 0.500, 5.250, 420.50, 1., 5.000000E-01 !",
        "   2 ! ZPLTFM  =       .0 !",
        "   2 ! FMFAC  =      1.0 !   !END!",
        "Subgroup (13c)",
        "------     ---",
        *building(1, "G1", 1.0),
        *building(2, "B1", 11.0),
        "Subgroup (17b)",
        "--------       ----------",
        "   1 ! X = 0.10000, -0.05000, 3.0, 1.5 !   !END!",
        "   2 ! X = 0.00050, 2.00000, 3.0, 1.5 !   !END!",
        "end",
    ]
    assert text[text.index("Subgroup (13b)") :] == "\n".join(want)


def test_options_of_the_control_file(monkeypatch):
    monkeypatch.setitem(config.site()["receptors"], "centre_m", [100.0, -200.0])
    monkeypatch.setitem(config.site()["site"], "longitude", -123.0)
    station = {
        "surface_elevation_m": 2.34,
        "surface_latitude": 49.18349,
        "surface_longitude": -123.16651,
        "anemometer_height_m": 10,
    }
    monkeypatch.setitem(config.site(), "meteorology", config.site()["meteorology"] | station)
    monkeypatch.setitem(config.load("landcover")["method"], "airport_developed_z0_m", 0.05)
    text, table = written_file("prime")
    head = text[: text.index("Subgroup (13b)")].splitlines()
    assert head[:5] == [
        "! CSPEC = NOX !         !END!",
        "!          NOX  =         1,               1,           0,                 0   !",
        "!          NOX =     0,           1,           0,           0,           0,           0,           0   !",
        "! PRFDAT = PROFILE.DAT !",
        "! SFCDAT = SURFACE.DAT !",
    ]
    options = dict(line.strip("! ").split(" = ") for line in head[5:])
    assert options == {
        **{name: str(value) for name, value in config.load("calpuff")["control"].items()},
        **dict(zip(["IBYR", "IBMO", "IBDY", "IRLG", "XBTZ"], ["2031", "2", "1", "672", "8.0"], strict=True)),
        **dict(zip(["IUTMZN", "XORIGKM", "YORIGKM", "DGRIDKM"], ["10", "-4.900", "-5.200", "0.25"], strict=True)),
        **dict.fromkeys(["MBDW", "NPT1", "NREC"], "2"),
        **dict.fromkeys(["NX", "NY", "IECOMP", "JECOMP", "IESAMP", "JESAMP"], "40"),
        **dict(zip(["ELEVIN", "XLATIN", "XLONIN", "ANEMHT"], ["2.3", "49.183", "123.167", "10.0"], strict=True)),
        "Z0IN": "0.05",
        **dict.fromkeys(["XSAMLEN", "MXNEW", "MXSAM", "WSCALM", "SVMIN", "SWMIN"], "7"),
    }
    # The table lists the options with a note as they were set, in the order of the saved table.
    saved = config.read_csv(config.MODELS / "calpuff" / "settings.csv")
    assert [row["parameter"] for row in table] == [row["parameter"] for row in saved]
    assert {row["parameter"]: str(row["value"]) for row in table}.items() <= options.items()


def test_option_that_nothing_sets_is_an_error(monkeypatch):
    monkeypatch.setitem(config.load("calpuff")["control"], "MEXTRA", 1)
    with pytest.raises(KeyError, match=r"calpuff\.toml that the control file does not set: MEXTRA"):
        written_file("isc")


@pytest.mark.parametrize("line", ["* PRFDAT = *", "* SFCDAT = *", "! NREC = 7 !", "! SVMIN = 7 !"])
def test_template_without_an_option_is_an_error(line):
    with pytest.raises(KeyError, match=f"{line.split()[1]} is not in the control file template"):
        calpuff.control_file(template().replace(line, ""), [], {}, {}, [], (2031, 1, 1), 24, calpuff.MBDW["isc"])


# -------------------------------------------------------------------- comparison


@pytest.mark.parametrize("days", [3, 2])
def test_statistic_needs_as_many_days_as_its_rank(monkeypatch, clock, days):
    # The program stopped in the first hours of a day, which still counts as a day.
    monkeypatch.setitem(config.load("calpuff")["comparison"], "period_rank", 3)
    hours = clock(5 * 24)
    use = np.arange(hours.n) < (days - 1) * 24 + 2
    reference = np.repeat(np.float32([[50.0], [40.0], [30.0], [20.0], [10.0]]), 24, axis=0)
    series = np.where(use[:, None], 2.0 * reference, np.nan)
    if days == 3:
        row = calpuff._row("hours of a month", "CALPUFF", "PRIME", series, reference, use, hours, False)
        assert (row["statistic"], row["ratio_statistic"], row["hours"]) == (60.0, 2.0, 50)
    else:
        with pytest.raises(runs.RunError, match=r"the hours of a month lie on 2 days, and .*period_rank .* rank 3"):
            calpuff._row("hours of a month", "CALPUFF", "PRIME", series, reference, use, hours, False)


def test_reference_of_zero_gives_no_ratio(monkeypatch, clock):
    # Two days have a value, each at another receptor, so the second highest day is zero at both.
    monkeypatch.setitem(config.load("calpuff")["comparison"], "period_rank", 2)
    hours = clock(2 * 24)
    reference = np.repeat(np.float32([[50.0, 0.0], [0.0, 40.0]]), 24, axis=0)
    use = np.ones(hours.n, dtype=bool)
    row = calpuff._row("hours of a month", "AERMOD", "PRIME", reference, reference, use, hours, False)
    assert row["statistic"] == 0
    with pytest.raises(runs.RunError, match="reference model is zero for hours of a month"):
        calpuff._row("hours of a month", "CALPUFF", "PRIME", reference + 1, reference, use, hours, False)


@pytest.mark.parametrize(
    ("reference", "series", "reason"),
    [
        ([60.0, 5.0], [70.0, 5.0], "there are fewer than two pairs of values"),
        ([60.0, 60.0], [70.0, 90.0], "one of the two models has the same value at all 48 pairs"),
        ([60.0, 80.0], [70.0, 70.0], "one of the two models has the same value at all 48 pairs"),
        ([60.0, 80.0], [70.0, np.inf], "some of the values are not finite"),
    ],
    ids=["single pair", "constant reference", "constant series", "infinite value"],
)
def test_pairs_without_a_correlation_are_named(monkeypatch, clock, reference, series, reason):
    monkeypatch.setitem(config.load("calpuff")["comparison"], "period_rank", 1)
    monkeypatch.setitem(config.load("calpuff")["comparison"], "pair_threshold_ug_m3", 10.0)
    hours = clock(2 * 24)
    reference, series = (np.repeat(np.float32(days), 24)[:, None] for days in (reference, series))
    if "fewer" in reason:
        reference[1:24], series[1:24] = 5.0, 5.0
    use = np.ones(hours.n, dtype=bool)
    with pytest.raises(runs.RunError) as error:
        calpuff._row("hours of a month", "CALPUFF", "PRIME", series, reference, use, hours, False)
    assert str(error.value) == (
        "the correlation of AERMOD and CALPUFF with PRIME downwash (hours of a month, pairs above 10 ug/m3 in either model) "
        f"cannot be formed, because {reason}"
    )


def test_carry_over_needs_an_hour_with_a_value():
    reference = np.float32([[50.0, 20.0], [40.0, 10.0], [30.0, 0.0]])
    series = np.where([[True], [True], [False]], 2.0 * reference, np.nan)
    use = np.array([False, True, False])
    row = calpuff._carry_row("PRIME", "all compared hours", series, reference, use)
    assert (row["hours_compared"], row["ratio_highest"], row["ratio_mean"]) == (1, 2.0, 2.0)
    reference[2] = 0.0
    for nothing in (use & False, np.array([False, False, True])):
        with pytest.raises(runs.RunError, match="no hour with a value above zero is left for PRIME downwash"):
            calpuff._carry_row("PRIME", "without the first hours of each run", series, reference, nothing)


def test_pairs_need_a_value_above_the_threshold_and_a_reference(monkeypatch):
    values = np.float32([[50.0, 20.0]])
    monkeypatch.setitem(config.load("calpuff")["comparison"], "pair_threshold_ug_m3", 50)
    with pytest.raises(ConfigError, match=r"neither model exceeds comparison\.pair_threshold_ug_m3 = 50 "):
        calpuff._pairs(values, values)
    with pytest.raises(runs.RunError, match="the reference is zero at every receptor and hour"):
        calpuff._pairs(0 * values, 2 * values)
    above, ratio = calpuff._pairs(values, 2 * values)
    assert (above.tolist(), ratio.tolist()) == ([[True, False]], [2.0])


# ------------------------------------------------------------------ the whole step

YEARS = (2031, 2032, 2033)
CALM, MISSING = [5, 90], 30  # hours of the three short years, counted from 0
PRIME_HOURS = 78  # hours that the PRIME runs complete, the second month stopping early


class ShortYears:
    """Three years of four days, two in January and two in February, with two calm hours and a missing one."""

    def __init__(self, dates, flags):
        self.calm, self.missing = flags
        self.valid = ~self.calm & ~self.missing
        self.n = len(dates)
        self.year = np.repeat(YEARS, 4 * 24)
        self.month = np.tile(np.repeat([1, 2], 2 * 24), 3)
        self.years = list(YEARS)


@pytest.fixture
def step(tmp_path, monkeypatch):
    """The comparison step on synthetic hours. Returns the list of the runs made and the tables written, in order.

    An hour of AERMOD is one of 4, 8 to 96 ug/m3 times the number of its day
    in the year, and half of that at the second receptor. CALPUFF gives twice
    as much with ISC-type downwash and the same with PRIME.
    """
    flags = tuple(np.isin(np.arange(3 * 96), hours) for hours in (CALM, MISSING))
    aermod_hours = np.float32([[4 * (1 + 7 * (h % 24) % 24) * (h // 24 % 4 + 1)] for h in range(3 * 96)]) * np.float32(
        [[1.0, 0.5]]
    )
    aermod_hours[flags[0] | flags[1]] = 0.0
    isc = 2 * aermod_hours
    isc[CALM], isc[MISSING] = [[750.0], [900.0]], 5000.0  # the second calm hour lies after the end of the PRIME runs
    order = []

    def run(tag, mbdw, hours, start, downwash, **grid):
        order.append((tag, mbdw, hours.start, hours.stop, start, *grid.values()))
        assert downwash is DOWNWASH
        work = calpuff.work_dir(tag)
        work.mkdir(parents=True)
        n = hours.stop - hours.start
        written = min(n, PRIME_HOURS - hours.start) if mbdw == calpuff.MBDW["prime"] else n
        (work / "status.txt").write_text(f"{written} of {n} hours\nended in {tag}\n2 temperatures filled\n")
        line = "1 2 3 NOX 9000 1000 0 0 0 500 0 0\n"
        (work / "MASSBAL.DAT").write_text("a header\n" + n * line)
        if mbdw == calpuff.MBDW["prime"]:
            return np.where(np.arange(hours.start, hours.stop)[:, None] < PRIME_HOURS, aermod_hours[hours], np.nan)
        return isc[hours] * (np.float32([1.05, 1.5]) if grid else 1)

    def write_csv(path, rows, write=config.write_csv):
        order.append(path.name)
        write(path, rows)

    for name in ("WORK", "RESULTS", "MODELS", "TOOLS"):
        monkeypatch.setattr(config, name, tmp_path / name.lower())
    demo = config.TOOLS / "calpuff" / "CALPUFF" / "DEMO" / "CPUF.INP"
    demo.parent.mkdir(parents=True)
    demo.write_text(template())
    settings = {"period_rank": 2, "pair_threshold_ug_m3": 10.0, "pair_factor": 2.0, "carryover_hours": 2}
    monkeypatch.setitem(
        config.load("calpuff"), "comparison", settings | {"top_hours_fraction": 0.014, "alignment_lag_h": 1}
    )
    monkeypatch.setitem(
        config.load("calpuff"), "runs", config.load("calpuff")["runs"] | {"prime_year_index": 0, "prime_months": [1, 2]}
    )
    monkeypatch.setitem(config.load("calpuff"), "numerics", {"month": 2, "refinement": 2, "ratio_band": [0.9, 1.1]})
    monkeypatch.setitem(config.load("calpuff"), "quantiles", {"levels": [[50.0, 100.5, 50.0]]})
    unit = {"dates": np.arange(3 * 96), "flags": flags, "chi": {"G1": aermod_hours / 4, "B1": aermod_hours}}
    monkeypatch.setattr(sensitivity, "base_run", lambda: None)
    monkeypatch.setattr(sensitivity, "near_receptors", lambda: NEAR)
    monkeypatch.setattr(sensitivity, "sources", lambda: [ENGINE, BOILER])
    monkeypatch.setattr(aermod, "load_unit", lambda tag: {"sens_base": unit}[tag])
    monkeypatch.setattr(post, "Clock", ShortYears)
    monkeypatch.setattr(bpip, "run", lambda tag: {"base": DOWNWASH}[tag])
    monkeypatch.setattr(calpuff, "emission_rates", lambda sources: RATES)
    monkeypatch.setattr(calpuff, "run", run)
    monkeypatch.setattr(config, "write_csv", write_csv)
    return order


def table(name):
    with open(config.RESULTS / f"calpuff_{name}.csv", newline="") as file:
        return [tuple(row) for row in csv.reader(file)][1:]


TABLES = [
    "carryover",
    "numerics",
    "comparison",
    "prime_runs",
    "mass_balance",
    "settings",
    "hours",
    "alignment",
    "quantiles",
]


def test_tables_are_written_after_the_last_run_and_in_order(step):
    calpuff.build()
    assert sorted(step[:5]) == [
        ("isc_2031", 1, 0, 96, (2031, 1, 1)),
        ("isc_2032", 1, 96, 192, (2032, 1, 1)),
        ("isc_2033", 1, 192, 288, (2033, 1, 1)),
        ("prime_2031_01", 2, 0, 48, (2031, 1, 1)),
        ("prime_2031_02", 2, 48, 96, (2031, 2, 1)),
    ]
    assert step[5] == ("isc_fine_2031_02", 1, 48, 96, (2031, 2, 1), 2 * calpuff.grid_cells(), calpuff.grid_km() / 2)
    assert step[6:] == [f"calpuff_{name}.csv" if name != "settings" else "settings.csv" for name in TABLES]


@pytest.mark.parametrize(
    "setting",
    [
        ("comparison", "period_rank", 5),
        ("comparison", "carryover_hours", 48),
        ("comparison", "pair_threshold_ug_m3", 9999),
    ],
)
def test_no_table_is_written_when_the_comparison_fails(step, monkeypatch, setting):
    part, name, value = setting
    monkeypatch.setitem(config.load("calpuff")[part], name, value)
    if name == "carryover_hours":
        monkeypatch.setattr(calpuff, "_word", str)
    with pytest.raises((runs.RunError, ConfigError)):
        calpuff.build()
    assert not config.RESULTS.exists()


def test_no_table_is_written_when_the_alignment_fails(step, monkeypatch):
    def rows(data):
        raise runs.RunError("no correlation")

    monkeypatch.setattr(calpuff, "_alignment_rows", rows)
    with pytest.raises(runs.RunError, match="no correlation"):
        calpuff.build()
    assert not config.RESULTS.exists()


def test_no_table_is_written_when_the_fine_run_fails(step, monkeypatch):
    def run(tag, *args, made=calpuff.run, **grid):
        if grid:
            raise runs.RunError("stopped")
        return made(tag, *args)

    monkeypatch.setattr(calpuff, "run", run)
    with pytest.raises(runs.RunError, match="stopped"):
        calpuff.build()
    assert not config.RESULTS.exists()


def test_tables_of_the_step(step):
    rows = calpuff.build()
    assert [tuple(map(str, row.values())) for row in rows] == table("comparison")
    assert (rows[1]["hours"], rows[1]["mean"], rows[1]["ratio_mean"], rows[0]["ratio_mean"]) == (285, 187.83, 2.0, "")
    for path in config.RESULTS.iterdir():  # the columns are those of the saved tables
        saved = Path(__file__).parents[1] / "results" / path.name
        assert path.read_text().splitlines()[0] == saved.read_text().splitlines()[0]
    three, part = "2031 to 2033", "hours of 2031 that the PRIME runs completed"
    ones, twos, nothing = ("1.0", "1.0", "1.0", "100.0", "1.0"), ("2.0", "2.0", "2.0", "100.0", "1.0"), ("",) * 6
    assert table("comparison") == [
        (three, "AERMOD", "PRIME", "285", "384.0", "384.0", "93.92", *nothing),
        (three, "CALPUFF", "ISC-type", "285", "768.0", "768.0", "187.83", *twos, "900.0"),
        (part, "AERMOD", "PRIME", "76", "352.0", "288.0", "79.03", *nothing),
        (part, "CALPUFF", "PRIME", "76", "352.0", "288.0", "79.03", *ones, "0.0"),
        (part, "CALPUFF", "ISC-type", "76", "704.0", "576.0", "158.05", *twos, "750.0"),
    ]
    without = "without the two hours after each missing hour and the first two hours of each run"
    assert table("carryover") == [
        ("ISC-type", "all compared hours", "285", "2.0", "2.0", "100.0"),
        ("ISC-type", without, "277", "2.0", "2.0", "100.0"),
        ("PRIME", "all compared hours", "76", "1.0", "1.0", "100.0"),
        ("PRIME", without, "70", "1.0", "1.0", "100.0"),
    ]
    assert table("numerics") == [
        ("hours compared (2031-02, ISC-type downwash)", "47"),
        ("highest 1-hour value, fine cells over base cells", "1.05"),
        ("mean over all receptors and hours, fine cells over base cells", "1.2"),
        ("receptor-hours within 10% of each other, where either exceeds 10 ug/m3 (%)", "50.0"),
    ]
    assert table("prime_runs") == [
        ("2031-01", "48 of 48 hours", "ended in prime_2031_01"),
        ("2031-02", "30 of 48 hours", "ended in prime_2031_02"),
    ]
    assert table("mass_balance") == [("ISC-type", str(y), "96", "0.864", "0.864", "0.096", "0.5") for y in YEARS]
    # Hours in all, missing, with a temperature filled, calm, compared, of PRIME, compared there, after the missing one, calm on top.
    assert [value for _, value in table("hours")] == ["288", "1", "6", "2", "285", "78", "76", "2", "1"]
    labels = [label for label, _ in table("hours")]
    assert (labels[0], labels[3], labels[4]) == (calpuff.hours_total(), calpuff.HOURS_CALM, calpuff.HOURS_COMPARED_ISC)
    assert labels[1].startswith("hours AERMET marks missing, ")
    assert labels[2].startswith("hours whose temperature AERMET substituted ")
    assert labels[5:] == [
        "hours of 2031 completed by the PRIME runs",
        "hours compared, PRIME downwash",
        "compared hours that come one or two hours after a missing hour",
        "calm hours among the highest 1.4% of hours (4) by CALPUFF value, ISC-type downwash",
    ]
    assert [lag for lag, _ in table("alignment")] == ["-1", "0", "1"]
    before, level, after = (float(value) for _, value in table("alignment"))
    assert level == 1.0 > max(before, after)
    assert table("quantiles") == [
        ("50.0", "96.0", "192.0", "84.0", "84.0"),
        ("100.0", "384.0", "768.0", "352.0", "352.0"),
    ]


def test_settings_table_is_that_of_the_first_year(step):
    calpuff.build()
    settings = calpuff.control_file(
        template(), [ENGINE, BOILER], RATES, DOWNWASH, NEAR, (2031, 1, 1), 96, calpuff.MBDW["isc"]
    )[1]
    saved = config.read_csv(config.MODELS / "calpuff" / "settings.csv")
    assert saved == [{key: str(value) for key, value in row.items()} for row in settings]


# ----------------------------------------------------- calculations of the step


def short_years(calm=(), missing=()):
    hours = np.arange(3 * 96)
    return ShortYears(hours, (np.isin(hours, calm), np.isin(hours, missing)))


def test_one_run_per_year_and_one_per_listed_month(monkeypatch):
    monkeypatch.setitem(config.load("calpuff"), "runs", {"prime_year_index": 1, "prime_months": [2]})
    assert calpuff._jobs(short_years()) == [
        ("isc_2031", "isc", slice(0, 96), (2031, 1, 1)),
        ("isc_2032", "isc", slice(96, 192), (2032, 1, 1)),
        ("isc_2033", "isc", slice(192, 288), (2033, 1, 1)),
        ("prime_2032_02", "prime", slice(144, 192), (2032, 2, 1)),
    ]


def test_label_names_the_year_of_the_prime_runs(monkeypatch):
    monkeypatch.setitem(config.load("calpuff"), "runs", {"prime_year_index": 1, "prime_months": [2]})
    hours = np.ones((3 * 96, 1), dtype=np.float32)
    data = calpuff.Compared(short_years(), hours, hours, hours)
    assert calpuff._comparison_rows(data)[2]["period"] == "hours of 2032 that the PRIME runs completed"


def test_response_of_each_source_is_taken_at_its_own_rate():
    chi = {"B1": np.float32([[10.0, 0.0]]), "G1": np.float32([[1.0, 4.0]]), "unused": np.float32([[9.0, 9.0]])}
    hours = calpuff._aermod_hours(chi, {"G1": 2.0, "B1": 0.5})
    assert (hours.tolist(), hours.dtype) == ([[7.0, 8.0]], np.float32)


def test_rate_of_an_engine_is_that_of_its_load_and_the_boiler_has_its_own(monkeypatch):
    monkeypatch.setitem(config.site()["generator"], "unit", [{"id": "E1"}, {"id": "E2"}])
    monkeypatch.setattr(calpuff.inventory, "generator_case", lambda load: {"rates_g_per_s": {"NOx": load / 10}})
    monkeypatch.setattr(calpuff.inventory, "boiler_case", lambda: {"rates_g_per_s": {"NOx": 0.5}})
    sources = [{"id": "A", "unit": "E1", "load": 100}, {"id": "B", "unit": "E2", "load": 50}]
    assert calpuff.emission_rates(sources) == {"A": 10.0, "B": 5.0}
    sources.append({"id": "C", "unit": "BOIL", "load": 100})
    assert calpuff.emission_rates(sources) == {"A": 10.0, "B": 5.0, "C": 0.5}


def test_runs_are_joined_on_the_hours_of_the_clock():
    jobs = [
        calpuff.Job("isc_a", "isc", slice(0, 2), (2031, 1, 1)),
        calpuff.Job("isc_b", "isc", slice(2, 4), (2032, 1, 1)),
        calpuff.Job("prime_b", "prime", slice(3, 4), (2032, 2, 1)),
    ]
    isc, prime = calpuff._joined(jobs, [np.float32([[1], [2]]), np.float32([[3], [4]]), np.float32([[5]])])
    assert isc[:, 0].tolist() == [1, 2, 3, 4]
    np.testing.assert_array_equal(prime[:, 0], [np.nan, np.nan, np.nan, 5])


def test_hours_that_a_filled_hour_or_a_start_can_reach(monkeypatch):
    monkeypatch.setitem(config.load("calpuff")["comparison"], "carryover_hours", 2)
    missing = np.isin(np.arange(9), [2, 3, 6])
    assert np.nonzero(calpuff._after_missing(missing))[0].tolist() == [4, 5, 7, 8]
    jobs = [
        calpuff.Job("isc_a", "isc", slice(0, 5), (2031, 1, 1)),
        calpuff.Job("isc_b", "isc", slice(5, 9), (2032, 1, 1)),
        calpuff.Job("prime_b", "prime", slice(3, 9), (2032, 2, 1)),
    ]
    assert np.nonzero(calpuff._first_hours(jobs, "isc", 9))[0].tolist() == [0, 1, 5, 6]
    assert np.nonzero(calpuff._first_hours(jobs, "prime", 9))[0].tolist() == [3, 4]


@pytest.mark.parametrize(
    ("hours", "want"),
    [(0, [1, 2, 3]), (1, [9, 1, 2]), (-1, [2, 3, 9]), (3, [9, 9, 9]), (-3, [9, 9, 9]), (4, [9, 9, 9]), (-4, [9, 9, 9])],
)
def test_shift_brings_no_hour_from_the_other_end(hours, want):
    values = np.array([[1, 10], [2, 20], [3, 30]])
    moved = calpuff._shifted(values, hours, 9)
    assert moved[:, 0].tolist() == want
    assert values.tolist() == [[1, 10], [2, 20], [3, 30]]


def test_missing_hour_at_the_end_does_not_reach_the_start(monkeypatch):
    monkeypatch.setitem(config.load("calpuff")["comparison"], "carryover_hours", 2)
    assert not calpuff._after_missing(np.arange(6) == 5).any()
    assert np.nonzero(calpuff._after_missing(np.arange(6) == 0))[0].tolist() == [1, 2]


@pytest.mark.parametrize("end", [0, -1])
def test_alignment_leaves_out_the_hours_beyond_both_ends(monkeypatch, end):
    # One hour at an end of the record is high enough to lower any correlation in which it stands beside the other end.
    monkeypatch.setitem(config.load("calpuff")["comparison"], "alignment_lag_h", 1)
    aermod_hours = np.repeat(np.arange(3.0 * 96)[:, None] % 7, 2, axis=1)
    aermod_hours[end] = 1e6
    near = {0: -1, -1: 1}[end]  # the shift that sets this hour beside the other end when the record is wrapped
    late = np.full_like(aermod_hours, np.nan)
    if near == -1:
        late[:-1] = aermod_hours[1:]
    else:
        late[1:] = aermod_hours[:-1]
    late[np.isnan(late)] = 0.0
    rows = calpuff._alignment_rows(calpuff.Compared(short_years(), aermod_hours, late, late))
    assert {row["calpuff_hour_minus_aermod_hour"]: row["correlation_of_fields"] for row in rows}[near] == 1.0


def test_alignment_finds_the_shift_between_the_clocks(monkeypatch):
    monkeypatch.setitem(config.load("calpuff")["comparison"], "alignment_lag_h", 2)
    aermod_hours = np.random.default_rng(1).random((3 * 96, 2))
    late = np.roll(aermod_hours, 1, axis=0)
    rows = calpuff._alignment_rows(calpuff.Compared(short_years(), aermod_hours, late, late))
    best = max(rows, key=lambda row: row["correlation_of_fields"])
    assert best == {"calpuff_hour_minus_aermod_hour": 1, "correlation_of_fields": 1.0}


@pytest.mark.parametrize("value", [1e200, 1e-200])
def test_correlation_outside_the_range_of_the_numbers_is_an_error(value):
    pair = np.array([0.0, value])
    with pytest.raises(
        runs.RunError, match="the correlation of two models cannot be formed, because its sums leave the range"
    ):
        calpuff._correlation(pair, pair, "two models")


def test_alignment_of_a_constant_field_is_an_error():
    field, constant = np.random.default_rng(1).random((3 * 96, 2)), np.full((3 * 96, 2), 0.1)
    with pytest.raises(runs.RunError, match=r"at a shift of -\d h cannot be formed"):
        calpuff._alignment_rows(calpuff.Compared(short_years(), field, constant, constant))


def test_missing_hour_is_not_among_the_highest(monkeypatch):
    monkeypatch.setitem(config.load("calpuff")["comparison"], "top_hours_fraction", 2 / (3 * 96))
    isc = np.ones((3 * 96, 1))
    isc[[10, 20, 30]] = [[50.0], [90.0], [40.0]]
    data = calpuff.Compared(short_years(calm=[30], missing=[20]), isc, isc, isc)
    assert calpuff._calm_on_top(data) == (2, 1)
