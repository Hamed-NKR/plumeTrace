"""A light CALPUFF run beside AERMOD.

CALPUFF is run here on the same single-station meteorology as AERMOD (its
AERMET input mode), with the same sources, emission rates and receptors. The
run cannot show the main reason the BC guideline recommends CALPUFF at a
coastal site, a three-dimensional wind field. It shows three narrower things: that the case
can be carried into the model with every input reconciled, how a puff model
treats the calm hours that AERMOD skips, and how far the two building
downwash treatments differ for a squat building.

The release used is CALPUFF 5.8.4, an earlier EPA-approved release. Its
control file is built at run time from the demonstration file that ships with
the program, which is not part of this repository. The main settings of the
run are written to ``models/calpuff/settings.csv``.

AERMET marks hours it cannot process as missing, and CALPUFF stops on them.
Each missing hour is therefore given the meteorology of the last valid hour
before it. Those hours are flagged, and every comparison with AERMOD leaves
them out.

Reads the case from ``config/site.toml``, the run layout, control-file options
and comparison thresholds from ``config/calpuff.toml``, the AERMET files of the
meteorology step, the unit responses of the AERMOD sensitivity base run and
the BPIPPRM output. Writes each run under ``_work/calpuff/<tag>``, with a
completion record that lets a run with the same inputs, program and code be
used again (see ``runs``), the settings table to
``models/calpuff/settings.csv`` and the comparison tables
``results/calpuff_*.csv``.
"""

from __future__ import annotations

import datetime as dt
import logging
import re
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np

from . import aermod, bpip, config, inventory, landcover, met, post, runs, sensitivity, units
from .schema import ConfigError

LOG = logging.getLogger(__name__)
CODE = runs.code_version(__file__, units.__file__, config.__file__)      # the code that turns the program's output into the stored files

SETTINGS = config.load("calpuff")
# Column of the share of receptor-hours within the comparison factor, named after the factor.
PAIRS_FIELD = f"pairs_within_factor_{SETTINGS['comparison']['pair_factor']:g}_pct"
GRID_CELLS = SETTINGS["grid"]["cells"]            # cells each way of the square grid
GRID_KM = SETTINGS["grid"]["cell_km"]             # km, cell size
SPECIES = SETTINGS["species"]["name"]             # species name in the control file and the output files

# Elevations: the same datum as the AERMOD runs, so that both models see the same geometry.
DATUM_M = config.load("aermod")["elevations"]["datum_elevation_m"]     # m, base of every source and receptor

MBDW = {"isc": 1, "prime": 2}          # CALPUFF's building downwash switch
LABEL = {"isc": "ISC-type", "prime": "PRIME"}

_WORDS = ("no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve")


def _word(n: int) -> str:
    """A small count written as a word, as in the table labels."""
    return _WORDS[n]


def _one_to(n: int) -> str:
    """The counts from one to ``n`` as words: "one or two" for 2, "one, two or three" for 3."""
    words = [_word(k) for k in range(1, n + 1)]
    return words[0] if n == 1 else ", ".join(words[:-1]) + " or " + words[-1]


# Quantities of results/calpuff_hours.csv that the checks look up by name.
HOURS_TOTAL = f"hours in the {_word(len(config.site()['meteorology']['years']))} years"
HOURS_CALM = "calm hours, skipped by AERMOD and modelled by CALPUFF"
HOURS_COMPARED_ISC = f"hours compared, {LABEL['isc']} downwash"


def work_dir(tag: str):
    """The work folder of one CALPUFF run, ``_work/calpuff/<tag>``."""
    return config.WORK / "calpuff" / tag


# ------------------------------------------------------------------ meteorology

def _fields(surface: str, profile: str) -> tuple[list[str], list[str], bool]:
    """The fields of one hour in both AERMET files, and whether the profile was given the temperature of the surface file.

    Field 9 of a profile record is the temperature in degC (99.9 when it is
    missing), and field 19 of a surface record the temperature in K (999 when
    it is missing).
    """
    st, pt = surface.split(), profile.split()
    lacks = float(pt[8]) >= 90.0 and float(st[18]) < 900.0            # AERMET substituted it in the surface file only
    if lacks:
        pt[8] = f"{float(st[18]) - units.K_AT_0C:.2f}"
    return st, pt, lacks


def prepare_met(work, hours: slice) -> dict:
    """Write SURFACE.DAT and PROFILE.DAT for CALPUFF from the AERMET files.

    Missing hours take the data fields of the last valid hour and keep their
    own date and time. In a few hours AERMET substitutes the temperature in
    the surface file and leaves it missing in the profile file. CALPUFF reads
    the profile, so the substituted value is written there as well. ``hours``
    is a run of consecutive hours of the AERMET files (0-based). Returns the
    missing and calm flags of the hours written and the count of temperatures
    filled.
    """
    unit = aermod.load_unit("unit")
    source = aermod.met_used("unit", met.TAG)
    missing = unit["flags"][1][hours]                  # flags[0] marks calm hours, flags[1] missing hours, as AERMOD lists them
    calm = unit["flags"][0][hours]
    sfc = (source / f"{met.TAG}.sfc").read_text(encoding="ascii", errors="replace").splitlines()
    header, all_sfc = sfc[0], sfc[1:]
    all_pfl = (source / f"{met.TAG}.pfl").read_text(encoding="ascii", errors="replace").splitlines()
    sfc, pfl = all_sfc[hours], all_pfl[hours]
    if len(sfc) != len(pfl) or len(sfc) != len(missing):
        raise ValueError("surface, profile and flag records do not line up")

    # The donor of a missing hour is the last valid hour before it.
    donor = None
    substituted = 0
    first, _, _ = hours.indices(len(all_sfc))         # a slice without a start begins at the first hour
    before = range(first - 1, -1, -1) if missing[:1].any() else ()      # looked at only when the period starts with a missing hour
    for k in before:
        if not unit["flags"][1][k]:
            donor = _fields(all_sfc[k], all_pfl[k])[:2]
            break

    out_sfc, out_pfl = [header], []
    for i, (s, p) in enumerate(zip(sfc, pfl)):
        if not missing[i]:
            st, pt, lacks = _fields(s, p)
            donor = (st, pt)
            substituted += lacks
        elif donor is None:
            raise runs.RunError("no valid hour at or before the start of the period")
        else:
            st, pt = s.split()[:5] + donor[0][5:], p.split()[:4] + donor[1][4:]     # own date and hour, the donor's data
        out_sfc.append(" ".join(st))
        out_pfl.append(" ".join(pt))
    (work / "SURFACE.DAT").write_text("\n".join(out_sfc) + "\n", encoding="ascii", newline="\r\n")
    (work / "PROFILE.DAT").write_text("\n".join(out_pfl) + "\n", encoding="ascii", newline="\r\n")
    return {"missing": missing, "calm": calm, "temperature_filled": substituted}


# ----------------------------------------------------------------- control file

# What each setting of an option does, for its note in the settings table. The meanings are those the control file gives.
NOTES = {
    "MGAUSS": {0: "uniform vertical distribution in the near field", 1: "Gaussian vertical distribution in the near field"},
    "MCTADJ": {0: "no terrain adjustment", 1: "ISC-type terrain adjustment (flat here)", 2: "terrain adjustment of CALPUFF's own (flat here)",
               3: "partial plume path adjustment (flat here)"},
    "MCTSG": {0: "no sub-grid terrain", 1: "sub-grid terrain"},
    "MSLUG": {0: "puffs, not slugs", 1: "slugs in the near field"},
    "MTRANS": {0: "final plume rise only", 1: "transitional plume rise"},
    "MTIP": {0: "no stack-tip downwash", 1: "stack-tip downwash"},
    "MSHEAR": {0: "no wind shear above stack top", 1: "wind shear above stack top"},
    "MSPLIT": {0: "no puff splitting at short range", 1: "puff splitting"},
    "MDISP": {1: "dispersion from measured turbulence, by stability class where none was measured", 2: "dispersion from micrometeorological variables",
              3: "dispersion by stability class, Pasquill-Gifford curves of the ISC model and McElroy-Pooler curves in urban areas",
              4: "dispersion by stability class, Pasquill-Gifford curves of the MESOPUFF II model and McElroy-Pooler curves in urban areas",
              5: "dispersion of the CTDM model in stable and neutral hours with measured turbulence, by stability class in the others"},
    "MCTURB": {1: "CALPUFF's own turbulence profiles", 2: "AERMOD's turbulence profiles"},
    "MPARTL": {0: "no partial plume penetration", 1: "partial plume penetration"},
    "MPDF": {0: "no probability density function in convective hours", 1: "probability density function in convective hours"},
}
MICROMETEOROLOGY = 2                   # setting of MDISP, the only one here that uses the turbulence profiles of MCTURB
PACIFIC_OFFSET_H = -8                  # h from UTC in Pacific Standard Time
XMINZI_DEFAULT_M = 50.0                # m, lowest mixing height that the program takes by default


def _note(name: str, setting: int) -> str:
    """The note on an option as it is set. An option in ``NOTES`` has to have a note for its setting."""
    try:
        return NOTES[name][setting]
    except KeyError:
        raise ConfigError(f"control.{name} = {setting} in config/calpuff.toml has no note in calpuff.py on what it does") from None


def _set(text: str, name: str, value) -> str:
    """Replace the value of one scalar assignment of the control file."""
    pattern = re.compile(r"!\s*" + re.escape(name) + r"\s*=[^!]*!")
    if not pattern.search(text):
        raise KeyError(f"{name} is not in the control file template")
    return pattern.sub(f"! {name} = {value} !", text, count=1)


def _get(text: str, name: str) -> str:
    """The value of one assignment of the control file, as written there."""
    found = re.search(r"!\s*" + re.escape(name) + r"\s*=([^!]*)!", text)
    if not found:
        raise KeyError(f"{name} is not in the control file template")
    return " ".join(found.group(1).split())


def _one_species(text: str) -> str:
    """Replace the template's seven species by the one modelled here.

    The first species keeps its place in the species list (group 3a), in the
    table of flags (3b, four values) and in the output table (group 5, seven
    values). Every other per-species line, including the deposition tables, is
    dropped.
    """
    names = ("SO2", "SO4", "NO", "NO2", "HNO3", "NO3", "PM10")       # the species of the demonstration file
    out = []
    for line in text.split("\n"):
        m = re.match(r"^!\s*CSPEC\s*=\s*([A-Z0-9]+)\s*!", line)
        if m:
            if m.group(1) == names[0]:
                out.append(f"! CSPEC = {SPECIES} !         !END!")
            continue
        m = re.match(r"^!\s*([A-Z0-9]+)\s*=(.*)!\s*$", line)
        if m and m.group(1) in names:
            count = m.group(2).count(",") + 1
            if m.group(1) == names[0] and count == 4:
                # Group 3b: modelled, emitted, not deposited, in no output group.
                out.append(f"!          {SPECIES}  =         1,               1,           0,                 0   !")
            elif m.group(1) == names[0] and count == 7:
                # Group 5: concentrations saved on disk and not printed, and no fluxes.
                out.append(f"!          {SPECIES} =     0,           1,           0,           0,           0,           0,           0   !")
            continue
        out.append(line)
    return "\n".join(out)


def _values(values: list[float]) -> str:
    """Thirty-six values over six lines. A line that continues must end with a comma."""
    rows = [", ".join(f"{v:.2f}" for v in values[k:k + 6]) for k in range(0, len(values), 6)]
    return (",\n" + " " * 16).join(rows)


def control_file(template: str, sources: list[dict], rates: dict, downwash: dict, receptor_rows: list[dict],
                 start: tuple[int, int, int], n_hours: int, mbdw: int,
                 cells: int = GRID_CELLS, cell_km: float = GRID_KM) -> tuple[str, list[dict]]:
    """The CALPUFF control file for this case, and the list of its settings.

    ``start`` is the first day (year, month, day), ``n_hours`` the length of
    the run, ``mbdw`` the downwash switch (``MBDW``), ``rates`` the NOx rate of
    each source in g/s and ``downwash`` the parsed BPIPPRM table. The settings
    list holds a row for every option set with a note, for the table in
    ``models/calpuff/settings.csv``.
    """
    site = config.site()
    m = site["meteorology"]
    c = SETTINGS["control"]
    centre = site["receptors"]["centre_m"]
    half = cells * cell_km / 2.0                     # km, half the width of the grid
    utm_zone = int((site["site"]["longitude"] + 180.0) // 6.0) + 1
    offset = site["site"]["utc_offset_h"]
    zone = "Pacific Standard Time" if offset == PACIFIC_OFFSET_H else "local standard time"
    whole = c["IBCOMP"] == c["JBCOMP"] == 1          # the computational grid starts at the first cell both ways

    def option(*names: str) -> list[tuple[str, int, str]]:
        """Options as configured, each with the note on that setting."""
        return [(name, c[name], _note(name, c[name])) for name in names]

    computed = c["MDISP"] == MICROMETEOROLOGY        # CALPUFF then computes the turbulence that the profile file lacks
    profiles = option("MCTURB") if computed else [("MCTURB", c["MCTURB"], "not used with this choice of MDISP")]

    settings = [
        # run control
        ("METRUN", c["METRUN"], "run the period given below"), ("IBYR", start[0], "first year"), ("IBMO", start[1], "first month"),
        ("IBDY", start[2], "first day"), ("IBHR", c["IBHR"], "first hour, the hour ending 01:00"),
        ("XBTZ", f"{-offset:.1f}", f"{zone}, the time base of the AERMET files"),   # hours behind UTC, positive west
        ("IRLG", n_hours, "hours in the run"), ("NSPEC", c["NSPEC"], "one species, NOx as a passive tracer"), ("NSE", c["NSE"], "one species emitted"),
        ("METFM", c["METFM"], "AERMET surface and profile files, single station"),
        ("MPRFFM", c["MPRFFM"], "profile file in AERMET format"),
        # technical options, BC guideline Table 7.1
        *option("MGAUSS", "MCTADJ", "MCTSG", "MSLUG", "MTRANS", "MTIP"), ("MBDW", mbdw, "building downwash: 1 ISC-type, 2 PRIME"),
        *option("MSHEAR", "MSPLIT"),
        ("MCHEM", c["MCHEM"], "no chemical transformation"), ("MWET", c["MWET"], "no wet removal"), ("MDRY", c["MDRY"], "no dry deposition"),
        *option("MDISP"), *profiles, *option("MPARTL", "MPDF"),
        ("MSGTIBL", c["MSGTIBL"], "no sub-grid shoreline module"), ("MREG", c["MREG"], "no long-range regulatory check"),
        # grid: carries the puffs and scales the sampling step. The meteorology is one station
        ("PMAP", c["PMAP"], "local coordinates in km, carried as a UTM frame"), ("IUTMZN", utm_zone, "zone of the site"),
        ("NX", cells, "cells east-west"), ("NY", cells, "cells north-south"),
        ("DGRIDKM", cell_km, "cell size in km, also the unit of the puff sampling step"),
        ("XORIGKM", f"{centre[0] / units.M_PER_KM - half:.3f}", "south-west corner, km east"),
        ("YORIGKM", f"{centre[1] / units.M_PER_KM - half:.3f}", "south-west corner, km north"),
        ("IBCOMP", c["IBCOMP"], "computational grid, whole domain" if whole else "computational grid, first cell east-west"),
        ("JBCOMP", c["JBCOMP"], "" if whole else "computational grid, first cell north-south"), ("IECOMP", cells, ""), ("JECOMP", cells, ""),
        ("LSAMP", c["LSAMP"], "discrete receptors only"), ("IBSAMP", c["IBSAMP"], ""), ("JBSAMP", c["JBSAMP"], ""), ("IESAMP", cells, ""), ("JESAMP", cells, ""),
        # output
        ("ICON", c["ICON"], "hourly concentrations saved"), ("IDRY", c["IDRY"], ""), ("IWET", c["IWET"], ""), ("IVIS", c["IVIS"], ""),
        ("LCOMPRS", c["LCOMPRS"], "no compression, so the file can be read record by record"),
        ("IQAPLOT", c["IQAPLOT"], ""), ("IMBAL", c["IMBAL"], "hourly mass balance written"), ("ICPRT", c["ICPRT"], ""),
        # chemistry inputs not used
        ("MOZ", c["MOZ"], "no ozone file"),
        # single-station site values. CALPUFF takes longitude in degrees west as positive.
        ("Z0IN", f"{landcover.AIRPORT_DEVELOPED_Z0:g}", "roughness of the measurement site, replaced hour by hour from the surface file"),
        ("ELEVIN", f"{m['surface_elevation_m']:.1f}", "station elevation"),
        ("XLATIN", f"{m['surface_latitude']:.3f}", "station latitude"), ("XLONIN", f"{-m['surface_longitude']:.3f}", "station longitude, degrees west (CALPUFF counts west as positive)"),
        ("ANEMHT", f"{m['anemometer_height_m']:.1f}", "anemometer height"),
        ("ISIGMAV", c["ISIGMAV"], "lateral turbulence in the profile file is sigma-theta, as AERMET writes it (missing here"
                                      + (", so computed)" if computed else ")")),
        ("XMINZI", c["XMINZI"], "lowest mixing height" + (", the program default" if c["XMINZI"] == XMINZI_DEFAULT_M else "")),
        # sources and receptors
        ("NPT1", len(sources), "point sources"), ("NREC", len(receptor_rows), "discrete receptors"),
    ]
    unused = set(c) - {name for name, _, _ in settings}
    if unused:
        raise KeyError(f"options in calpuff.toml that the control file does not set: {', '.join(sorted(unused))}")

    # Scalar options of the template, after the species and the two meteorological file names.
    text = template.replace("\r\n", "\n")
    text = _one_species(text)
    for name, file in (("PRFDAT", "PROFILE.DAT"), ("SFCDAT", "SURFACE.DAT")):      # named, not left to the defaults
        pattern = re.compile(r"[*]\s*" + name + r"\s*=\s*[*]")
        if not pattern.search(text):
            raise KeyError(f"{name} is not in the control file template")
        text = pattern.sub(f"! {name} = {file} !", text, count=1)
    for name, value, _ in settings:
        text = _set(text, name, value)

    lines = text.split("\n")

    def index(fragment: str, start_at: int = 0) -> int:
        return next(i for i in range(start_at, len(lines)) if fragment in lines[i])

    # Point sources (13b): replace the template's one source. The X line holds, in km and m:
    # x, y, stack height, base elevation, diameter, exit velocity, exit temperature (K),
    # the downwash flag (1. = building downwash applies) and the emission rate in g/s.
    i = index("Subgroup (13b)")
    first = index("! SRCNAM", i)
    last = index("!END!", first)
    block = []
    for n, s in enumerate(sources, start=1):
        block += [f"   {n} ! SRCNAM = {s['id']} !",
                  f"   {n} ! X = {s['xy'][0] / units.M_PER_KM:.4f}, {s['xy'][1] / units.M_PER_KM:.4f}, {s['height']:.2f}, {DATUM_M:.1f}, "
                  f"{s['diameter']:.3f}, {s['velocity']:.3f}, {s['temperature']:.2f}, 1., {rates[s['id']]:.6E} !",
                  f"   {n} ! ZPLTFM  =       .0 !",                  # no platform
                  f"   {n} ! FMFAC  =      1.0 !   !END!"]          # momentum flux factor, the program default
    lines[first:last + 1] = block

    # Building dimensions (13c), 36 wind directions per keyword. PRIME also needs the length and the offsets.
    i = index("Subgroup (13c)")
    anchor = index("------     ---", i)
    block = []
    for n, s in enumerate(sources, start=1):
        table = downwash[s["stack"]]
        block.append(f"   {n} ! SRCNAM = {s['id']} !")
        block.append(f"   {n} ! HEIGHT = {_values(table['BUILDHGT'])} !")
        block.append(f"   {n} ! WIDTH = {_values(table['BUILDWID'])} !")
        if mbdw == MBDW["prime"]:
            block.append(f"   {n} ! LENGTH = {_values(table['BUILDLEN'])} !")
            block.append(f"   {n} ! XBADJ = {_values(table['XBADJ'])} !")
            block.append(f"   {n} ! YBADJ = {_values(table['YBADJ'])} !")
        block.append("!END!")
    lines[anchor + 1:anchor + 1] = block

    # Discrete receptors (17b): x and y in km, ground elevation and height above ground in m.
    flagpole = site["receptors"]["flagpole_m"]
    i = index("Subgroup (17b)")
    anchor = index("--------       ----------", i)
    block = [f"   {n} ! X = {float(r['x']) / units.M_PER_KM:.5f}, {float(r['y']) / units.M_PER_KM:.5f}, {DATUM_M:.1f}, {flagpole:.1f} !   !END!"
             for n, r in enumerate(receptor_rows, start=1)]
    lines[anchor + 1:anchor + 1] = block

    # Settings table: every option set above with a note, then the template values that were kept on purpose.
    kept = [("XSAMLEN", "longest puff sampling step, in grid cells"), ("MXNEW", "most puffs released per source and hour"),
            ("MXSAM", "most sampling steps per hour"), ("WSCALM", "wind speed below which an hour is treated as calm (m/s)"),
            ("SVMIN", "lowest lateral turbulence velocity by stability class, six values over land and six over water (m/s). "
                      "The guideline's 0.2 is for sites where calms and stagnation are significant, which they are not at this station"),
            ("SWMIN", "lowest vertical turbulence velocity by stability class, over land and over water (m/s)")]
    table = [{"parameter": a, "value": b, "note": c} for a, b, c in settings if c]
    table += [{"parameter": name, "value": _get(text, name), "note": "not changed from the demonstration file: " + note} for name, note in kept]
    return "\n".join(lines), table


# --------------------------------------------------------------------------- run

def _moment(year: int, day_of_year: int, hour: int, second: int) -> dt.datetime:
    """A time of the concentration file as a date and time. Raises ValueError when the fields are not a real time."""
    if not (1 <= day_of_year <= 366 and 0 <= hour <= 23 and 0 <= second < 3600):
        raise ValueError(f"not a time: year {year}, day {day_of_year}, hour {hour}, second {second}")
    moment = dt.datetime(year, 1, 1) + dt.timedelta(days=day_of_year - 1, hours=hour, seconds=second)
    if moment.year != year:
        raise ValueError(f"day {day_of_year} is not in year {year}")
    return moment


HEADER_AFTER_COMMENTS = 5          # run parameters, title, species list, receptor coordinates, source names


def read_con(path, n_receptors: int) -> tuple[list[dt.datetime], np.ndarray]:
    """Hourly concentrations (ug/m3) at the discrete receptors, and the end of each hour, from the CALPUFF concentration file.

    The file is unformatted and sequential. Its header, for a run with discrete
    receptors and point sources given in the control file (the only kind
    ``control_file`` writes), holds the file declaration, the number of comment
    records, the comments of 132 characters each, and five further records: the
    run parameters, the title, the species list, the receptor coordinates and
    the source names (subroutine WROUT1 of the program). Each hour then holds
    three records: the start and end of the hour (year, day of the year, hour
    and second, twice), the name of the source, and the species name and layer
    (15 characters) with one value per receptor in g/m3 (subroutine OUTPUT).

    The first hour is taken from the position the header gives, and every hour
    is read in order. The reader stops with an error when a record has the
    wrong length, a time is not a real time, an hour is not one hour long, or
    the species is not the one modelled. A stopped run can leave the last hour
    incomplete at the end of the file, and only that is passed over.
    """
    data = path.read_bytes()

    # Every record is framed by its length in bytes, a 4-byte little-endian integer before and after it.
    records, position = [], 0
    while position + 4 <= len(data):
        length = struct.unpack_from("<i", data, position)[0]
        if length < 0:
            raise ValueError(f"{path}: negative record length at byte {position}")
        if position + 8 + length > len(data):
            break                                             # a record cut short by a stopped run
        if struct.unpack_from("<i", data, position + 4 + length)[0] != length:
            raise ValueError(f"{path}: record lengths do not agree at byte {position}")
        records.append((position + 4, length))
        position += length + 8
    if len(records) < 2:
        return [], np.zeros((0, n_receptors))

    # Header: the second record holds the number of comment records that follow it.
    if records[1][1] != 4:
        raise ValueError(f"{path}: the second record does not hold the number of comment records")
    n_comments = struct.unpack_from("<i", data, records[1][0])[0]
    if n_comments < 0 or any(length != 132 for _, length in records[2:2 + n_comments]):
        raise ValueError(f"{path}: the comment records of the header are not as declared")

    # Hours: a time record and a source record of 32 bytes each, then the values.
    first = 2 + n_comments + HEADER_AFTER_COMMENTS
    wanted = 15 + 4 * n_receptors                             # species and layer, then 4-byte reals
    ends, rows = [], []
    for k in range(first, len(records), 3):
        if k + 2 >= len(records):
            break                                             # the last hour of a stopped run, not written in full
        if records[k][1] != 32 or records[k + 1][1] != 32:
            raise ValueError(f"{path}: hour {len(ends) + 1} does not begin with a time record and a source record")
        v = struct.unpack_from("<8i", data, records[k][0])
        try:
            start, end = _moment(*v[:4]), _moment(*v[4:])
        except ValueError as error:
            raise ValueError(f"{path}: hour {len(ends) + 1}: {error}") from None
        if end - start != dt.timedelta(hours=1):
            raise ValueError(f"{path}: hour {len(ends) + 1} runs from {start} to {end}, not one hour")
        offset, length = records[k + 2]
        if length != wanted:
            raise ValueError(f"{path}: hour {len(ends) + 1} holds {(length - 15) // 4} receptor values, not {n_receptors}")
        name = data[offset:offset + 12].decode("ascii", errors="replace").strip()      # twelve characters, then the layer
        if name != SPECIES:
            raise ValueError(f"{path}: species {name!r} where {SPECIES!r} was expected")
        ends.append(end)
        rows.append(np.frombuffer(data, dtype="<f4", count=n_receptors, offset=offset + 15))
    return ends, np.array(rows).reshape(-1, n_receptors) * units.UG_PER_G


_START = threading.Lock()              # runs started in the same instant can collide on the program's scratch file


COMPLETED = "completed"
STOPPED = "stopped by a numerical error (a negative square root in a wind profile routine, reached from the plume rise step)"


def _how_it_ended(work, hours_written: int, n_hours: int, may_stop: bool) -> str:
    """How a CALPUFF run ended, in the words of ``status.txt``.

    A run is complete when every hour is there and the program reported its
    end. The one other end that is accepted is the known numerical error of
    the PRIME routine (``may_stop``), named by the program itself. Anything
    else, such as a run that was interrupted, raises an error.
    """
    if hours_written == n_hours:
        runs.check_success(work, "calpuff")
        return COMPLETED
    log_text = (work / "run.log").read_text(encoding="ascii", errors="replace")
    if may_stop and hours_written and all(mark in log_text for mark in config.load("runs")["failure"]["calpuff_stop"]["marks"]):
        return STOPPED
    raise runs.RunError(f"CALPUFF wrote {hours_written} of {n_hours} hours in {work} and named no known error. "
                        f"Its last words are {' '.join(log_text.split()[-12:])}")


def _check_run(work, start: tuple[int, int, int], n_hours: int, n_receptors: int, may_stop: bool) -> runs.Facts:
    """Stop unless the stored concentrations have every hour and receptor, and the hours agree with how the run ended."""
    conc = np.load(work / "conc.npy", mmap_mode="r")
    if conc.shape != (n_hours, n_receptors):
        raise runs.RunError(f"{work / 'conc.npy'} has the shape {conc.shape}, not {(n_hours, n_receptors)}")
    reached = np.isfinite(conc).all(axis=1)
    written = int(reached.sum())
    ended = _how_it_ended(work, written, n_hours, may_stop)
    lines = (work / "status.txt").read_text(encoding="ascii").splitlines()
    if not reached[:written].all() or lines[:2] != [f"{written} of {n_hours} hours", ended]:
        raise runs.RunError(f"{work / 'status.txt'} does not describe the {written} hours in conc.npy")
    balance = _balance_rows(work)
    # Each row gives the year, the day of the year and the hour at which its hour ends, with 0 for midnight.
    ends = [_moment(int(year), int(day), int(hour), 0) for year, day, hour, *_ in balance]
    due = [dt.datetime(*start) + dt.timedelta(hours=k + 1) for k in range(written)]
    if ends != due or not np.isfinite([float(v) for row in balance for v in row[4:]]).all():
        raise runs.RunError(f"{work / 'MASSBAL.DAT'} does not hold each of the {written} hours in conc.npy once, in order and as numbers")
    return {"outcome": COMPLETED if ended == COMPLETED else "stopped", "hours": n_hours, "hours_written": written, "receptors": n_receptors}


def run(tag: str, mbdw: int, hours: slice, start: tuple[int, int, int], downwash: dict,
        cells: int = GRID_CELLS, cell_km: float = GRID_KM) -> np.ndarray:
    """One CALPUFF run of the full-load engines and the boiler, with their NOx rates.

    Returns hourly concentrations in ug/m3 for the hours of the run, one
    column per near receptor. If the program stops at its known numerical
    error, the hours it did not reach are returned as NaN and the reason is
    kept in ``status.txt`` and in the completion record. Any other early end
    raises an error. A finished run that matches is used again. Delete its
    folder under ``_work/calpuff`` to repeat it.
    """
    work = work_dir(tag)
    sources = sensitivity.sources()
    rows = sensitivity.near_receptors()
    template = (config.TOOLS / "calpuff" / "CALPUFF" / "DEMO" / "CPUF.INP").read_text(encoding="latin-1")
    exe = config.TOOLS / "calpuff" / "CALPUFF" / "calpuff.exe"
    may_stop = mbdw == MBDW["prime"]
    with runs.open_run(work, programs=[exe], code=CODE, verify=lambda folder: _check_run(folder, start, n_hours, len(rows), may_stop)) as r:
        # Inputs: meteorology, control file.
        flags = prepare_met(r.folder, hours)
        n_hours = len(flags["missing"])
        r.settings = {"temperature_filled": flags["temperature_filled"]}        # kept in status.txt, and in no input file
        text, settings = control_file(template, sources, emission_rates(sources), downwash, rows, start, len(flags["missing"]), mbdw, cells, cell_km)
        (r.folder / "CALPUFF.INP").write_text(text, encoding="latin-1", newline="\r\n")
        if not r.reuse():
            # The run. Starts are staggered under a lock, and the runs themselves overlap.
            with _START:
                r.launch([exe, "CALPUFF.INP"], config.load("runs")["limits_s"]["calpuff"])
                time.sleep(SETTINGS["runs"]["start_delay_s"])
            r.wait(may_crash=may_stop)
            ended = _store_hours(r.folder, start, n_hours, len(rows), flags["temperature_filled"], may_stop)
            if r.crashed and ended == COMPLETED:
                raise runs.RunError(f"CALPUFF wrote every hour in {r.folder} and crashed with exit code {r.exit_code}")
            config.write_csv(r.folder / "settings.csv", settings)
    return np.load(work / "conc.npy")


def _store_hours(work, start: tuple[int, int, int], n_hours: int, n_receptors: int, temperatures_filled: int, may_stop: bool) -> str:
    """Turn CALPUFF's concentration file into an array, one row per hour. Writes and returns how the run ended."""
    con = work / "CPUF.CON"
    if not con.exists():
        raise RuntimeError(f"CALPUFF wrote no concentration file in {work}. See CPUF.LST and run.log")
    ends, done = read_con(con, n_receptors)

    # Every hour CALPUFF wrote must end when the matching hour of the meteorological file ends.
    first = dt.datetime(*start)
    for k, end in enumerate(ends):
        if end != first + dt.timedelta(hours=k + 1):
            raise RuntimeError(f"{work}: hour {k + 1} of the output ends at {end}, not at {first + dt.timedelta(hours=k + 1)}")
    conc = np.full((n_hours, n_receptors), np.nan, dtype=np.float32)
    if len(done):
        conc[:len(done)] = done

    status = _how_it_ended(work, len(done), n_hours, may_stop)
    span = f"hours ending {ends[0]:%Y-%m-%d %H:%M} to {ends[-1]:%Y-%m-%d %H:%M}, checked against the meteorological file" if ends else "no hour written"
    (work / "status.txt").write_text(f"{len(done)} of {n_hours} hours\n{status}\n{temperatures_filled} temperatures filled\n{span}\n", encoding="ascii")
    np.save(work / "conc.npy", conc)
    con.unlink()
    return status


def emission_rates(sources: list[dict]) -> dict:
    """NOx in g/s for each source: each engine at the load of its source, the boiler at full firing."""
    boiler_id = config.site()["boiler"]["id"]
    return {s["id"]: (inventory.boiler_case() if s["id"] == boiler_id else inventory.generator_case(s["load"]))["rates_g_per_s"]["NOx"]
            for s in sources}


def _balance_rows(work) -> list[list[str]]:
    """The species lines of CALPUFF's hourly mass balance file, one an hour, as fields."""
    lines = (work / "MASSBAL.DAT").read_text(encoding="ascii", errors="replace").splitlines()
    return [parts for parts in map(str.split, lines) if len(parts) == 12 and parts[3] == SPECIES]


def mass_balance(work) -> dict:
    """Totals of CALPUFF's hourly mass balance file, in grams.

    Of the twelve fields of a species line, field 5 is the mass emitted in the
    hour, field 6 the mass advected out of the grid and field 10 the mass in
    the grid at the end of the hour.
    """
    emitted = advected = last = 0.0
    rows = _balance_rows(work)
    for parts in rows:
        emitted += float(parts[4])
        advected += float(parts[5])
        last = float(parts[9])
    return {"hours": len(rows), "emitted_g": emitted, "advected_out_g": advected, "left_in_domain_g": last}


# -------------------------------------------------------------------- comparison

def _pairs(reference: np.ndarray, series: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The receptor-hours where either model exceeds the pairing threshold, and the ratio of ``series`` to ``reference`` there.

    A threshold that no value exceeds leaves nothing to compare, and a
    reference of zero throughout gives no ratio. Both are errors.
    """
    threshold = SETTINGS["comparison"]["pair_threshold_ug_m3"]
    above = (reference > threshold) | (series > threshold)
    if not above.any():
        raise ConfigError(f"neither model exceeds comparison.pair_threshold_ug_m3 = {threshold:g} in config/calpuff.toml, so no pair is left")
    if not reference.any():
        raise runs.RunError("the reference is zero at every receptor and hour compared, and no ratio to it can be formed")
    return above, series[above] / np.maximum(reference[above], 1e-6)     # the floor only guards against a zero reference


def _within_factor_pct(ratio: np.ndarray) -> float:
    """Share of ratios within the pairing factor of 1, both ways, in %."""
    factor = SETTINGS["comparison"]["pair_factor"]
    return float(np.mean((ratio >= 1.0 / factor) & (ratio <= factor)) * units.PERCENT)


def _row(period: str, model: str, downwash: str, series: np.ndarray, reference: np.ndarray, use: np.ndarray, clock: post.Clock,
         three_year_form: bool, calm: np.ndarray | None = None) -> dict:
    """One row of the comparison: a model's values in the hours ``use``, beside the reference model's.

    ``three_year_form`` forms the statistic as the three-year mean of the
    annual 98th percentile daily maximum. Otherwise it is the daily maximum of
    rank ``comparison.period_rank`` over the hours used, which have to lie on
    at least that many days. Hours outside ``use`` count as zero. Ratios are
    left empty for the reference itself.
    """
    rank = SETTINGS["comparison"]["period_rank"]
    days = int(use.reshape(-1, 24).any(axis=1).sum())
    if not three_year_form and days < rank:
        raise runs.RunError(f"the {period} lie on {days} days, and comparison.period_rank in config/calpuff.toml asks for rank {rank} "
                            "of the daily maxima. List more months in runs.prime_months or lower the rank")
    kept = np.where(use[:, None], np.nan_to_num(series), 0.0).astype(np.float32)
    ref = np.where(use[:, None], reference, 0.0).astype(np.float32)

    def form(x: np.ndarray) -> float:
        if three_year_form:
            return float(post.design_value_98(x, clock)[0].max())
        return float(post.nth_highest(post.daily_max(x), rank).max())

    a, c = ref[use], kept[use]
    row = {"period": period, "model": model, "downwash": downwash, "hours": int(use.sum()),
           "highest_1h": round(float(kept.max()), 1), "statistic": round(form(kept), 1), "mean": round(float(c.mean(dtype=np.float64)), 2)}
    if series is reference:
        row |= {"ratio_highest": "", "ratio_statistic": "", "ratio_mean": "", PAIRS_FIELD: "", "correlation_of_pairs": ""}
    else:
        above, ratio = _pairs(a, c)
        base = form(ref)
        if not base:
            raise runs.RunError(f"the statistic of the reference model is zero for {period}, and no ratio to it can be formed")
        row |= {"ratio_highest": round(row["highest_1h"] / float(ref.max()), 2), "ratio_statistic": round(row["statistic"] / base, 2),
                "ratio_mean": round(row["mean"] / float(a.mean(dtype=np.float64)), 2),
                PAIRS_FIELD: round(_within_factor_pct(ratio), 1),
                "correlation_of_pairs": round(float(np.corrcoef(a[above], c[above])[0, 1]), 3)}
    row["highest_in_calm_hours"] = round(float(np.nanmax(series[calm])), 1) if calm is not None and calm.any() else ""
    return row


def _carry_row(downwash: str, hours: str, series: np.ndarray, reference: np.ndarray, use: np.ndarray) -> dict:
    """One row of the carry-over table: CALPUFF against AERMOD in the hours ``use``, which ``hours`` describes."""
    if not reference[use].any():
        raise runs.RunError(f"no hour with a value above zero is left for {downwash} downwash, {hours}. List more months in runs.prime_months "
                            "or lower comparison.carryover_hours in config/calpuff.toml")
    a, c = reference[use], np.nan_to_num(series[use])
    return {"downwash": downwash, "hours": hours, "hours_compared": int(use.sum()),
            "ratio_highest": round(float(c.max() / a.max()), 3), "ratio_mean": round(float(c.mean(dtype=np.float64) / a.mean(dtype=np.float64)), 3),
            PAIRS_FIELD: round(_within_factor_pct(_pairs(a, c)[1]), 1)}


def build() -> list[dict]:
    """Run CALPUFF and compare it with AERMOD for the same sources, receptors and hours.

    ISC-type downwash: the modelled years, one run per year. PRIME downwash:
    the months of one year listed in ``calpuff.toml``, one run per month,
    because this release can stop with a numerical error in its PRIME plume
    rise routine and a month is then the most that is lost. Returns the rows
    of ``results/calpuff_comparison.csv``.
    """
    comparison, plan = SETTINGS["comparison"], SETTINGS["runs"]
    sensitivity.base_run()                                    # follows the case, and is kept when nothing has changed
    unit = aermod.load_unit("sens_base")
    clock = post.Clock(unit["dates"], flags=unit["flags"])
    rows = sensitivity.near_receptors()
    sources = sensitivity.sources()
    rates = emission_rates(sources)
    downwash = bpip.run("base")
    first = clock.years[0]
    prime_year = clock.years[plan["prime_year_index"]]

    # The runs: one per year with ISC-type downwash, one per listed month with PRIME.
    jobs = []
    for year in clock.years:
        index = np.nonzero(clock.year == year)[0]
        jobs.append((f"isc_{year}", MBDW["isc"], slice(int(index[0]), int(index[-1]) + 1), (year, 1, 1), downwash))
    for month in plan["prime_months"]:
        index = np.nonzero((clock.year == prime_year) & (clock.month == month))[0]
        jobs.append((f"prime_{prime_year}_{month:02d}", MBDW["prime"], slice(int(index[0]), int(index[-1]) + 1), (prime_year, month, 1), downwash))
    with ThreadPoolExecutor(max_workers=plan["workers"]) as pool:
        results = list(pool.map(lambda job: run(*job), jobs))
    isc = np.vstack(results[:len(clock.years)])
    prime = np.full_like(isc, np.nan)
    status_rows = []
    for job, result in zip(jobs[len(clock.years):], results[len(clock.years):]):
        prime[job[2]] = result
        lines = (work_dir(job[0]) / "status.txt").read_text(encoding="ascii").splitlines()
        status_rows.append({"run": f"{prime_year}-{job[3][1]:02d}", "hours_completed": lines[0], "how_it_ended": lines[1]})

    # AERMOD from the unit responses of the same sources at the same rates, and the comparison rows.
    model = sum(np.float32(rates[s["id"]]) * np.asarray(unit["chi"][s["id"]]) for s in sources)
    valid, calm, missing = clock.valid, clock.calm, clock.missing
    reached = ~np.isnan(prime[:, 0])                         # hours the PRIME runs completed
    both = valid & reached
    span = f"{clock.years[0]} to {clock.years[-1]}"
    part = f"hours of {prime_year} that the PRIME runs completed"
    out = [
        _row(span, "AERMOD", "PRIME", model, model, valid, clock, True),
        _row(span, "CALPUFF", LABEL["isc"], isc, model, valid, clock, True, calm),
        _row(part, "AERMOD", "PRIME", model, model, both, clock, False),
        _row(part, "CALPUFF", LABEL["prime"], prime, model, both, clock, False, calm & reached),
        _row(part, "CALPUFF", LABEL["isc"], isc, model, both, clock, False, calm & reached),
    ]

    # Carry-over. A filled missing hour is left out, but the puffs released in it are still in the air in the
    # hours after it, and each run starts with clean air. Leaving out the hours after every missing hour and
    # the first hours of every run shows how much the comparison depends on them.
    carry_h = comparison["carryover_hours"]
    after = np.zeros_like(missing)
    for lag in range(1, carry_h + 1):
        after |= np.roll(missing, lag)
    after &= ~missing
    starts = {}
    for option in MBDW:                                       # each set of runs has its own starts: years, or months
        starts[option] = np.zeros(clock.n, dtype=bool)
        for job in jobs:
            if job[0].startswith(option + "_"):
                starts[option][job[2].start:job[2].start + carry_h] = True
    without = f"without the {_word(carry_h)} hours after each missing hour and the first {_word(carry_h)} hours of each run"
    carry = []
    for option, series, use in [("isc", isc, valid), ("prime", prime, both)]:
        for name, hours_used in [("all compared hours", use), (without, use & ~after & ~starts[option])]:
            carry.append(_carry_row(LABEL[option], name, series, model, hours_used))

    # Numerical sensitivity: one month of the first year again with finer cells, which shortens the puff sampling step.
    num = SETTINGS["numerics"]
    low, high = num["ratio_band"]
    month = np.nonzero((clock.year == first) & (clock.month == num["month"]))[0]
    period = slice(int(month[0]), int(month[-1]) + 1)
    fine = run(f"isc_fine_{first}_{num['month']:02d}", MBDW["isc"], period, (first, num["month"], 1), downwash,
               cells=num["refinement"] * GRID_CELLS, cell_km=GRID_KM / num["refinement"])
    use = valid[period]
    a, c = isc[period][use], fine[use]
    ratio = _pairs(a, c)[1]

    # The first tables are written here, after the last model run and the checks on what is left to compare.
    config.write_csv(config.RESULTS / "calpuff_carryover.csv", carry)
    config.write_csv(config.RESULTS / "calpuff_numerics.csv", [
        {"quantity": f"hours compared ({first}-{num['month']:02d}, {LABEL['isc']} downwash)", "value": int(use.sum())},
        {"quantity": "highest 1-hour value, fine cells over base cells", "value": round(float(c.max() / a.max()), 3)},
        {"quantity": "mean over all receptors and hours, fine cells over base cells", "value": round(float(c.mean(dtype=np.float64) / a.mean(dtype=np.float64)), 3)},
        {"quantity": f"receptor-hours within {(high - 1.0) * units.PERCENT:.0f}% of each other, where either exceeds "
                     f"{comparison['pair_threshold_ug_m3']:g} ug/m3 (%)",
         "value": round(float(np.mean((ratio >= low) & (ratio <= high)) * units.PERCENT), 1)}])

    # The highest hours by CALPUFF value, ISC-type downwash, missing hours set aside.
    hourly_max = np.where(missing, 0.0, isc.max(axis=1))
    n_top = int(round(comparison["top_hours_fraction"] * clock.n))
    top = np.argsort(hourly_max)[-n_top:]
    config.write_csv(config.RESULTS / "calpuff_comparison.csv", out)
    config.write_csv(config.RESULTS / "calpuff_prime_runs.csv", status_rows)

    # Mass balance of the ISC-type runs: the mass CALPUFF emitted against the rates times its hours.
    balance_rows = []
    for year in clock.years:
        b = mass_balance(work_dir(f"isc_{year}"))
        expected = sum(rates.values()) * units.SECONDS_PER_HOUR * b["hours"]
        balance_rows.append({"downwash": LABEL["isc"], "year": year, "hours": b["hours"],
                             "emitted_t": round(b["emitted_g"] / units.G_PER_TONNE, 3), "expected_t": round(expected / units.G_PER_TONNE, 3),
                             "advected_out_t": round(b["advected_out_g"] / units.G_PER_TONNE, 3),
                             "left_in_domain_at_end_kg": round(b["left_in_domain_g"] / units.G_PER_KG, 2)})
    config.write_csv(config.RESULTS / "calpuff_mass_balance.csv", balance_rows)

    # The settings table, documented for the first ISC-type run (a full first year).
    keep = config.MODELS / "calpuff"
    keep.mkdir(parents=True, exist_ok=True)
    template = (config.TOOLS / "calpuff" / "CALPUFF" / "DEMO" / "CPUF.INP").read_text(encoding="latin-1")
    first_year_hours = int((clock.year == first).sum())
    settings = control_file(template, sources, rates, downwash, rows, (first, 1, 1), first_year_hours, MBDW["isc"])[1]
    config.write_csv(keep / "settings.csv", settings)

    # Hour accounting.
    filled = sum(int((work_dir(f"isc_{year}") / "status.txt").read_text(encoding="ascii").splitlines()[2].split()[0]) for year in clock.years)
    config.write_csv(config.RESULTS / "calpuff_hours.csv", [
        {"quantity": HOURS_TOTAL, "value": int(clock.n)},
        {"quantity": "hours AERMET marks missing, given the meteorology of the last valid hour and left out of every comparison",
         "value": int(missing.sum())},
        {"quantity": "hours whose temperature AERMET substituted in the surface file only, written into the profile file as well "
                     "(a further such hour is one that AERMET marks missing)", "value": filled},
        {"quantity": HOURS_CALM, "value": int(calm.sum())},
        {"quantity": HOURS_COMPARED_ISC, "value": int(valid.sum())},
        {"quantity": f"hours of {prime_year} completed by the PRIME runs", "value": int(reached.sum())},
        {"quantity": "hours compared, PRIME downwash", "value": int(both.sum())},
        {"quantity": f"compared hours that come {_one_to(carry_h)} hours after a missing hour", "value": int((valid & after).sum())},
        {"quantity": f"calm hours among the highest {comparison['top_hours_fraction'] * units.PERCENT:g}% of hours ({n_top}) "
                     f"by CALPUFF value, {LABEL['isc']} downwash", "value": int(calm[top].sum())}])

    # Alignment of the two clocks: the concentration fields of the two models must correlate best with no shift.
    lags = []
    max_lag = comparison["alignment_lag_h"]
    for lag in range(-max_lag, max_lag + 1):
        shifted = np.roll(isc, -lag, axis=0)                 # CALPUFF at hour t + lag beside AERMOD at hour t
        ok = valid & np.roll(valid, -lag)
        lags.append({"calpuff_hour_minus_aermod_hour": lag,
                     "correlation_of_fields": round(float(np.corrcoef(model[ok].ravel(), shifted[ok].ravel())[0, 1]), 3)})
    config.write_csv(config.RESULTS / "calpuff_alignment.csv", lags)

    # Quantiles of the highest receptor value of each compared hour, for the figure.
    levels = np.concatenate([np.arange(*level) for level in SETTINGS["quantiles"]["levels"]])
    sets = {"aermod_three_years": model[valid].max(axis=1), "calpuff_isc_three_years": isc[valid].max(axis=1),
            "aermod_prime_hours": model[both].max(axis=1), "calpuff_prime": prime[both].max(axis=1)}
    config.write_csv(config.RESULTS / "calpuff_quantiles.csv",
                     [{"percentile": round(float(q), 2), **{k: round(float(np.percentile(v, q)), 3) for k, v in sets.items()}} for q in levels])
    for row in out:
        LOG.info(f"calpuff: {row['period'][:28]:<28} {row['model']:<8} {row['downwash']:<9} highest hour {row['highest_1h']:>8}  statistic {row['statistic']:>8}  "
                 f"mean {row['mean']:>6}  within a factor of {SETTINGS['comparison']['pair_factor']:g} {row[PAIRS_FIELD]}  calm {row['highest_in_calm_hours']}")
    return out
