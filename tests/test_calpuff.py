"""The CALPUFF inputs and the comparison, on synthetic hours."""

import numpy as np
import pytest

from plumetrace import aermod, calpuff, config, met, runs, schema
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
    (tmp_path / f"{met.TAG}.sfc").write_text("\n".join(["header", *surface]) + "\n")
    (tmp_path / f"{met.TAG}.pfl").write_text("\n".join(profile) + "\n")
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
    profile = aermet.parent / f"{met.TAG}.pfl"
    profile.write_text(profile.read_text().replace(" 2.00\n", " 99.90\n"))
    counted = calpuff.prepare_met(aermet, hours)["temperature_filled"]
    assert written(aermet)[-1] == (4, 8.85)
    assert counted == (1 if hours.start == 1 else 0)


@pytest.mark.parametrize(("line", "start", "first"), [(3, 3, (4, 2.0)), (2, 4, (5, 4.0))])
def test_unreadable_field_that_is_not_needed_does_no_harm(aermet, line, start, first):
    # The missing fourth hour takes the data of the third, and a period from the valid fifth hour needs neither.
    profile = aermet.parent / f"{met.TAG}.pfl"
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
    places = ["Subgroup (13b)", "! SRCNAM = A !", "!END!", "Subgroup (13c)", "------     ---", "Subgroup (17b)"]
    return "\n".join(
        ["* PRFDAT = *", "* SFCDAT = *", *(f"! {n} = 7 !" for n in names), *places, "--------       ----------"]
    )


def notes():
    """The note of each parameter in the settings table."""
    table = calpuff.control_file(template(), [], {}, {}, [], (2031, 1, 1), 24, calpuff.MBDW["isc"])[1]
    return {row["parameter"]: row["note"] for row in table}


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
    monkeypatch.setitem(calpuff.SETTINGS["control"], name, setting)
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
    monkeypatch.setitem(calpuff.SETTINGS["control"], "MSLUG", 2)
    with pytest.raises(ConfigError, match=r"control\.MSLUG = 2 .* has no note"):
        notes()


# -------------------------------------------------------------------- comparison


@pytest.mark.parametrize("days", [3, 2])
def test_statistic_needs_as_many_days_as_its_rank(monkeypatch, clock, days):
    # The program stopped in the first hours of a day, which still counts as a day.
    monkeypatch.setitem(calpuff.SETTINGS["comparison"], "period_rank", 3)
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
    monkeypatch.setitem(calpuff.SETTINGS["comparison"], "period_rank", 2)
    hours = clock(2 * 24)
    reference = np.repeat(np.float32([[50.0, 0.0], [0.0, 40.0]]), 24, axis=0)
    use = np.ones(hours.n, dtype=bool)
    row = calpuff._row("hours of a month", "AERMOD", "PRIME", reference, reference, use, hours, False)
    assert row["statistic"] == 0
    with pytest.raises(runs.RunError, match="reference model is zero for hours of a month"):
        calpuff._row("hours of a month", "CALPUFF", "PRIME", reference + 1, reference, use, hours, False)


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
    monkeypatch.setitem(calpuff.SETTINGS["comparison"], "pair_threshold_ug_m3", 50)
    with pytest.raises(ConfigError, match=r"neither model exceeds comparison\.pair_threshold_ug_m3 = 50 "):
        calpuff._pairs(values, values)
    with pytest.raises(runs.RunError, match="the reference is zero at every receptor and hour"):
        calpuff._pairs(0 * values, 2 * values)
    above, ratio = calpuff._pairs(values, 2 * values)
    assert (above.tolist(), ratio.tolist()) == ([[True, False]], [2.0])
