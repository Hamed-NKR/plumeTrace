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
from functools import reduce
from typing import Any, NamedTuple

import numpy as np

from . import aermod, bpip, config, inventory, met, post, runs, sensitivity, units
from .schema import ConfigError

LOG = logging.getLogger(__name__)
CODE = runs.code_version(__file__, units.__file__, config.__file__)      # the code that turns the program's output into the stored files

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


def species() -> str:
    """Species name in the control file and the output files."""
    return config.load("calpuff")["species"]["name"]


def grid_cells() -> int:
    """Cells each way of the square grid."""
    return config.load("calpuff")["grid"]["cells"]


def grid_km() -> float:
    """Cell size in km."""
    return config.load("calpuff")["grid"]["cell_km"]


def _datum_m() -> float:
    """Base elevation (m) of every source and receptor, the datum of the AERMOD runs, so that both models see the same geometry."""
    return config.load("aermod")["elevations"]["datum_elevation_m"]


def _pairs_field() -> str:
    """Column of the share of receptor-hours within the comparison factor, named after the factor."""
    return f"pairs_within_factor_{config.load('calpuff')['comparison']['pair_factor']:g}_pct"


def hours_total() -> str:
    """The count of all hours in results/calpuff_hours.csv, which the checks look up by this name."""
    return f"hours in the {_word(len(config.site()['meteorology']['years']))} years"


# Other quantities of that table that the checks look up by name.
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
    tag = met.base_tag()
    unit = aermod.load_unit("unit")
    source = aermod.met_used("unit", tag)
    missing = unit["flags"][1][hours]                  # flags[0] marks calm hours, flags[1] missing hours, as AERMOD lists them
    calm = unit["flags"][0][hours]
    sfc = (source / f"{tag}.sfc").read_text(encoding="ascii", errors="replace").splitlines()
    header, all_sfc = sfc[0], sfc[1:]
    all_pfl = (source / f"{tag}.pfl").read_text(encoding="ascii", errors="replace").splitlines()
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
    modelled = species()
    out = []
    for line in text.split("\n"):
        m = re.match(r"^!\s*CSPEC\s*=\s*([A-Z0-9]+)\s*!", line)
        if m:
            if m.group(1) == names[0]:
                out.append(f"! CSPEC = {modelled} !         !END!")
            continue
        m = re.match(r"^!\s*([A-Z0-9]+)\s*=(.*)!\s*$", line)
        if m and m.group(1) in names:
            count = m.group(2).count(",") + 1
            if m.group(1) == names[0] and count == 4:
                # Group 3b: modelled, emitted, not deposited, in no output group.
                out.append(f"!          {modelled}  =         1,               1,           0,                 0   !")
            elif m.group(1) == names[0] and count == 7:
                # Group 5: concentrations saved on disk and not printed, and no fluxes.
                out.append(f"!          {modelled} =     0,           1,           0,           0,           0,           0,           0   !")
            continue
        out.append(line)
    return "\n".join(out)


def _values(values: list[float]) -> str:
    """Thirty-six values over six lines. A line that continues must end with a comma."""
    rows = [", ".join(f"{v:.2f}" for v in values[k:k + 6]) for k in range(0, len(values), 6)]
    return (",\n" + " " * 16).join(rows)


Setting = tuple[str, Any, str]          # name of an option in the control file, its value and its note


def _option(*names: str) -> list[Setting]:
    """Options as configured, each with the note on that setting."""
    c = config.load("calpuff")["control"]
    return [(name, c[name], _note(name, c[name])) for name in names]


def _turbulence_is_computed() -> bool:
    """Whether CALPUFF computes the turbulence that the profile file lacks."""
    return config.load("calpuff")["control"]["MDISP"] == MICROMETEOROLOGY


def _run_settings(start: tuple[int, int, int], n_hours: int) -> list[Setting]:
    """Run control: the period, the species and the meteorological files."""
    c = config.load("calpuff")["control"]
    offset = config.site()["site"]["utc_offset_h"]
    zone = "Pacific Standard Time" if offset == PACIFIC_OFFSET_H else "local standard time"
    return [
        ("METRUN", c["METRUN"], "run the period given below"), ("IBYR", start[0], "first year"), ("IBMO", start[1], "first month"),
        ("IBDY", start[2], "first day"), ("IBHR", c["IBHR"], "first hour, the hour ending 01:00"),
        ("XBTZ", f"{-offset:.1f}", f"{zone}, the time base of the AERMET files"),   # hours behind UTC, positive west
        ("IRLG", n_hours, "hours in the run"), ("NSPEC", c["NSPEC"], "one species, NOx as a passive tracer"), ("NSE", c["NSE"], "one species emitted"),
        ("METFM", c["METFM"], "AERMET surface and profile files, single station"),
        ("MPRFFM", c["MPRFFM"], "profile file in AERMET format"),
    ]


def _technical_settings(mbdw: int) -> list[Setting]:
    """The technical options, BC guideline Table 7.1."""
    c = config.load("calpuff")["control"]
    profiles = _option("MCTURB") if _turbulence_is_computed() else [("MCTURB", c["MCTURB"], "not used with this choice of MDISP")]
    return [
        *_option("MGAUSS", "MCTADJ", "MCTSG", "MSLUG", "MTRANS", "MTIP"), ("MBDW", mbdw, "building downwash: 1 ISC-type, 2 PRIME"),
        *_option("MSHEAR", "MSPLIT"),
        ("MCHEM", c["MCHEM"], "no chemical transformation"), ("MWET", c["MWET"], "no wet removal"), ("MDRY", c["MDRY"], "no dry deposition"),
        *_option("MDISP"), *profiles, *_option("MPARTL", "MPDF"),
        ("MSGTIBL", c["MSGTIBL"], "no sub-grid shoreline module"), ("MREG", c["MREG"], "no long-range regulatory check"),
    ]


def _grid_settings(cells: int | None, cell_km: float | None) -> list[Setting]:
    """The grid, which carries the puffs and scales the sampling step, by default the configured one. The meteorology is one station."""
    c, site = config.load("calpuff")["control"], config.site()
    cells, cell_km = grid_cells() if cells is None else cells, grid_km() if cell_km is None else cell_km
    centre = site["receptors"]["centre_m"]
    half = cells * cell_km / 2.0                     # km, half the width of the grid
    utm_zone = int((site["site"]["longitude"] + 180.0) // 6.0) + 1
    whole = c["IBCOMP"] == c["JBCOMP"] == 1          # the computational grid starts at the first cell both ways
    return [
        ("PMAP", c["PMAP"], "local coordinates in km, carried as a UTM frame"), ("IUTMZN", utm_zone, "zone of the site"),
        ("NX", cells, "cells east-west"), ("NY", cells, "cells north-south"),
        ("DGRIDKM", cell_km, "cell size in km, also the unit of the puff sampling step"),
        ("XORIGKM", f"{centre[0] / units.M_PER_KM - half:.3f}", "south-west corner, km east"),
        ("YORIGKM", f"{centre[1] / units.M_PER_KM - half:.3f}", "south-west corner, km north"),
        ("IBCOMP", c["IBCOMP"], "computational grid, whole domain" if whole else "computational grid, first cell east-west"),
        ("JBCOMP", c["JBCOMP"], "" if whole else "computational grid, first cell north-south"), ("IECOMP", cells, ""), ("JECOMP", cells, ""),
        ("LSAMP", c["LSAMP"], "discrete receptors only"), ("IBSAMP", c["IBSAMP"], ""), ("JBSAMP", c["JBSAMP"], ""), ("IESAMP", cells, ""), ("JESAMP", cells, ""),
    ]


def _output_settings() -> list[Setting]:
    """What the program writes, and the chemistry inputs that are not used."""
    c = config.load("calpuff")["control"]
    return [
        ("ICON", c["ICON"], "hourly concentrations saved"), ("IDRY", c["IDRY"], ""), ("IWET", c["IWET"], ""), ("IVIS", c["IVIS"], ""),
        ("LCOMPRS", c["LCOMPRS"], "no compression, so the file can be read record by record"),
        ("IQAPLOT", c["IQAPLOT"], ""), ("IMBAL", c["IMBAL"], "hourly mass balance written"), ("ICPRT", c["ICPRT"], ""),
        ("MOZ", c["MOZ"], "no ozone file"),
    ]


def _station_settings() -> list[Setting]:
    """Site values of the single station. CALPUFF takes longitude in degrees west as positive."""
    c, m = config.load("calpuff")["control"], config.site()["meteorology"]
    roughness = config.load("landcover")["method"]["airport_developed_z0_m"]      # m, urban cells under the airport rule
    return [
        ("Z0IN", f"{roughness:g}", "roughness of the measurement site, replaced hour by hour from the surface file"),
        ("ELEVIN", f"{m['surface_elevation_m']:.1f}", "station elevation"),
        ("XLATIN", f"{m['surface_latitude']:.3f}", "station latitude"), ("XLONIN", f"{-m['surface_longitude']:.3f}", "station longitude, degrees west (CALPUFF counts west as positive)"),
        ("ANEMHT", f"{m['anemometer_height_m']:.1f}", "anemometer height"),
        ("ISIGMAV", c["ISIGMAV"], "lateral turbulence in the profile file is sigma-theta, as AERMET writes it (missing here"
                                      + (", so computed)" if _turbulence_is_computed() else ")")),
        ("XMINZI", c["XMINZI"], "lowest mixing height" + (", the program default" if c["XMINZI"] == XMINZI_DEFAULT_M else "")),
    ]


def _with_settings(template: str, settings: list[Setting]) -> str:
    """The template with its one species, the two meteorological file names and every option set."""
    text = _one_species(template.replace("\r\n", "\n"))
    for name, file in (("PRFDAT", "PROFILE.DAT"), ("SFCDAT", "SURFACE.DAT")):      # named, not left to the defaults
        pattern = re.compile(r"[*]\s*" + name + r"\s*=\s*[*]")
        if not pattern.search(text):
            raise KeyError(f"{name} is not in the control file template")
        text = pattern.sub(f"! {name} = {file} !", text, count=1)
    for name, value, _ in settings:
        text = _set(text, name, value)
    return text


def _source_lines(sources: list[dict], rates: dict) -> list[str]:
    """The point sources (13b).

    The X line holds, in km and m: x, y, stack height, base elevation,
    diameter, exit velocity, exit temperature (K), the downwash flag (1. =
    building downwash applies) and the emission rate in g/s.
    """
    block, datum = [], _datum_m()
    for n, s in enumerate(sources, start=1):
        block += [f"   {n} ! SRCNAM = {s['id']} !",
                  f"   {n} ! X = {s['xy'][0] / units.M_PER_KM:.4f}, {s['xy'][1] / units.M_PER_KM:.4f}, {s['height']:.2f}, {datum:.1f}, "
                  f"{s['diameter']:.3f}, {s['velocity']:.3f}, {s['temperature']:.2f}, 1., {rates[s['id']]:.6E} !",
                  f"   {n} ! ZPLTFM  =       .0 !",                  # no platform
                  f"   {n} ! FMFAC  =      1.0 !   !END!"]          # momentum flux factor, the program default
    return block


def _building_lines(sources: list[dict], downwash: dict, mbdw: int) -> list[str]:
    """Building dimensions (13c), 36 wind directions per keyword. PRIME also needs the length and the offsets."""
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
    return block


def _receptor_lines(receptor_rows: list[dict]) -> list[str]:
    """Discrete receptors (17b): x and y in km, ground elevation and height above ground in m."""
    flagpole, datum = config.site()["receptors"]["flagpole_m"], _datum_m()
    return [f"   {n} ! X = {float(r['x']) / units.M_PER_KM:.5f}, {float(r['y']) / units.M_PER_KM:.5f}, {datum:.1f}, {flagpole:.1f} !   !END!"
            for n, r in enumerate(receptor_rows, start=1)]


def _filled_in(text: str, sources: list[str], buildings: list[str], receptors: list[str]) -> str:
    """The control file with the lines of the sources, the buildings and the receptors in their subgroups."""
    lines = text.split("\n")

    def index(fragment: str, start_at: int = 0) -> int:
        return next(i for i in range(start_at, len(lines)) if fragment in lines[i])

    first = index("! SRCNAM", index("Subgroup (13b)"))           # the one source of the template is replaced
    lines[first:index("!END!", first) + 1] = sources
    anchor = index("------     ---", index("Subgroup (13c)"))
    lines[anchor + 1:anchor + 1] = buildings
    anchor = index("--------       ----------", index("Subgroup (17b)"))
    lines[anchor + 1:anchor + 1] = receptors
    return "\n".join(lines)


def _settings_table(settings: list[Setting], text: str) -> list[dict]:
    """Every option set with a note, then the template values that were kept on purpose."""
    kept = [("XSAMLEN", "longest puff sampling step, in grid cells"), ("MXNEW", "most puffs released per source and hour"),
            ("MXSAM", "most sampling steps per hour"), ("WSCALM", "wind speed below which an hour is treated as calm (m/s)"),
            ("SVMIN", "lowest lateral turbulence velocity by stability class, six values over land and six over water (m/s). "
                      "The guideline's 0.2 is for sites where calms and stagnation are significant, which they are not at this station"),
            ("SWMIN", "lowest vertical turbulence velocity by stability class, over land and over water (m/s)")]
    table = [{"parameter": name, "value": value, "note": note} for name, value, note in settings if note]
    return table + [{"parameter": name, "value": _get(text, name), "note": "not changed from the demonstration file: " + note} for name, note in kept]


def control_file(template: str, sources: list[dict], rates: dict, downwash: dict, receptor_rows: list[dict],
                 start: tuple[int, int, int], n_hours: int, mbdw: int,
                 cells: int | None = None, cell_km: float | None = None) -> tuple[str, list[dict]]:
    """The CALPUFF control file for this case, and the list of its settings.

    ``start`` is the first day (year, month, day), ``n_hours`` the length of
    the run, ``mbdw`` the downwash switch (``MBDW``), ``rates`` the NOx rate of
    each source in g/s and ``downwash`` the parsed BPIPPRM table. The grid
    is the configured one unless ``cells`` and ``cell_km`` are given. The settings
    list holds a row for every option set with a note, for the table in
    ``models/calpuff/settings.csv``.
    """
    settings = [
        *_run_settings(start, n_hours), *_technical_settings(mbdw), *_grid_settings(cells, cell_km), *_output_settings(), *_station_settings(),
        ("NPT1", len(sources), "point sources"), ("NREC", len(receptor_rows), "discrete receptors"),
    ]
    unused = set(config.load("calpuff")["control"]) - {name for name, _, _ in settings}
    if unused:
        raise KeyError(f"options in calpuff.toml that the control file does not set: {', '.join(sorted(unused))}")
    text = _with_settings(template, settings)
    filled = _filled_in(text, _source_lines(sources, rates), _building_lines(sources, downwash, mbdw), _receptor_lines(receptor_rows))
    return filled, _settings_table(settings, text)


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
    modelled = species()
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
        if name != modelled:
            raise ValueError(f"{path}: species {name!r} where {modelled!r} was expected")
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
        cells: int | None = None, cell_km: float | None = None) -> np.ndarray:
    """One CALPUFF run of the full-load engines and the boiler, if there is one, with their NOx rates.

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
                time.sleep(config.load("calpuff")["runs"]["start_delay_s"])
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
    engines = {unit["id"] for unit in config.site()["generator"]["unit"]}
    return {s["id"]: (inventory.generator_case(s["load"]) if s["unit"] in engines else inventory.boiler_case())["rates_g_per_s"]["NOx"]
            for s in sources}


def _balance_rows(work) -> list[list[str]]:
    """The species lines of CALPUFF's hourly mass balance file, one an hour, as fields."""
    name = species()
    lines = (work / "MASSBAL.DAT").read_text(encoding="ascii", errors="replace").splitlines()
    return [parts for parts in map(str.split, lines) if len(parts) == 12 and parts[3] == name]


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
    threshold = config.load("calpuff")["comparison"]["pair_threshold_ug_m3"]
    above = (reference > threshold) | (series > threshold)
    if not above.any():
        raise ConfigError(f"neither model exceeds comparison.pair_threshold_ug_m3 = {threshold:g} in config/calpuff.toml, so no pair is left")
    if not reference.any():
        raise runs.RunError("the reference is zero at every receptor and hour compared, and no ratio to it can be formed")
    return above, series[above] / np.maximum(reference[above], 1e-6)     # the floor only guards against a zero reference


def _within_factor_pct(ratio: np.ndarray) -> float:
    """Share of ratios within the pairing factor of 1, both ways, in %."""
    factor = config.load("calpuff")["comparison"]["pair_factor"]
    return float(np.mean((ratio >= 1.0 / factor) & (ratio <= factor)) * units.PERCENT)


def _correlation(reference: np.ndarray, series: np.ndarray, what: str) -> float:
    """The correlation of paired values. ``what`` names the comparison in the error for values that give none."""
    failed = f"the correlation of {what} cannot be formed, because"
    if reference.size < 2:
        raise runs.RunError(f"{failed} there are fewer than two pairs of values")
    if not (np.isfinite(reference).all() and np.isfinite(series).all()):
        raise runs.RunError(f"{failed} some of the values are not finite")
    if np.ptp(reference) == 0 or np.ptp(series) == 0:
        raise runs.RunError(f"{failed} one of the two models has the same value at all {reference.size} pairs")
    with np.errstate(all="ignore"):              # values too large or too close together leave the range of the numbers
        correlation = float(np.corrcoef(reference, series)[0, 1])
    if not np.isfinite(correlation):
        raise runs.RunError(f"{failed} its sums leave the range of the numbers")
    return round(correlation, 3)


def _row(period: str, model: str, downwash: str, series: np.ndarray, reference: np.ndarray, use: np.ndarray, clock: post.Clock,
         three_year_form: bool, calm: np.ndarray | None = None) -> dict:
    """One row of the comparison: a model's values in the hours ``use``, beside the reference model's.

    ``three_year_form`` forms the statistic as the three-year mean of the
    annual 98th percentile daily maximum. Otherwise it is the daily maximum of
    rank ``comparison.period_rank`` over the hours used, which have to lie on
    at least that many days. Hours outside ``use`` count as zero. Ratios are
    left empty for the reference itself.
    """
    rank = config.load("calpuff")["comparison"]["period_rank"]
    days = int(use.reshape(-1, 24).any(axis=1).sum())
    if not three_year_form and days < rank:
        raise runs.RunError(f"the {period} lie on {days} days, and comparison.period_rank in config/calpuff.toml asks for rank {rank} "
                            "of the daily maxima. List more months in runs.prime_months or lower the rank")
    kept = np.where(use[:, None], np.where(np.isnan(series), 0.0, series), 0.0).astype(np.float32)
    ref = np.where(use[:, None], reference, 0.0).astype(np.float32)

    def form(x: np.ndarray) -> float:
        if three_year_form:
            return float(post.design_value_98(x, clock)[0].max())
        return float(post.nth_highest(post.daily_max(x), rank).max())

    a, c = ref[use], kept[use]
    row = {"period": period, "model": model, "downwash": downwash, "hours": int(use.sum()),
           "highest_1h": round(float(kept.max()), 1), "statistic": round(form(kept), 1), "mean": round(float(c.mean(dtype=np.float64)), 2)}
    if series is reference:
        row |= {"ratio_highest": "", "ratio_statistic": "", "ratio_mean": "", _pairs_field(): "", "correlation_of_pairs": ""}
    else:
        above, ratio = _pairs(a, c)
        base = form(ref)
        if not base:
            raise runs.RunError(f"the statistic of the reference model is zero for {period}, and no ratio to it can be formed")
        threshold = config.load("calpuff")["comparison"]["pair_threshold_ug_m3"]
        what = f"AERMOD and {model} with {downwash} downwash ({period}, pairs above {threshold:g} ug/m3 in either model)"
        row |= {"ratio_highest": round(row["highest_1h"] / float(ref.max()), 2), "ratio_statistic": round(row["statistic"] / base, 2),
                "ratio_mean": round(row["mean"] / float(a.mean(dtype=np.float64)), 2),
                _pairs_field(): round(_within_factor_pct(ratio), 1),
                "correlation_of_pairs": _correlation(a[above], c[above], what)}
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
            _pairs_field(): round(_within_factor_pct(_pairs(a, c)[1]), 1)}


class Compared(NamedTuple):
    """The hours of both models on one clock, as (hours, receptors) in ug/m3."""

    clock: post.Clock
    aermod: np.ndarray
    isc: np.ndarray                      # CALPUFF with ISC-type downwash
    prime: np.ndarray                    # CALPUFF with PRIME downwash, nan where no run wrote the hour

    @property
    def prime_year(self) -> int:
        """The year that the PRIME runs cover."""
        return self.clock.years[config.load("calpuff")["runs"]["prime_year_index"]]

    @property
    def reached(self) -> np.ndarray:
        """Hours the PRIME runs completed."""
        return ~np.isnan(self.prime[:, 0])

    @property
    def both(self) -> np.ndarray:
        """Hours the PRIME runs completed that are valid in AERMOD."""
        return self.clock.valid & self.reached


class Job(NamedTuple):
    """One CALPUFF run of the comparison."""

    tag: str
    downwash: str                        # key of MBDW
    hours: slice                         # hours of the clock, 0-based
    start: tuple[int, int, int]          # first day


def _job(clock: post.Clock, tag: str, downwash: str, year: int, month: int | None = None) -> Job:
    """The run over one year of the clock, or over one month of it."""
    index = np.nonzero((clock.year == year) if month is None else (clock.year == year) & (clock.month == month))[0]
    return Job(tag, downwash, slice(int(index[0]), int(index[-1]) + 1), (year, month or 1, 1))


def _jobs(clock: post.Clock) -> list[Job]:
    """One run per year with ISC-type downwash, then one per listed month with PRIME."""
    plan = config.load("calpuff")["runs"]
    prime_year = clock.years[plan["prime_year_index"]]
    return [*(_job(clock, f"isc_{year}", "isc", year) for year in clock.years),
            *(_job(clock, f"prime_{prime_year}_{month:02d}", "prime", prime_year, month) for month in plan["prime_months"])]


def _run_all(jobs: list[Job], downwash: dict) -> list[np.ndarray]:
    """The concentrations of every run, several runs at a time."""
    with ThreadPoolExecutor(max_workers=config.load("calpuff")["runs"]["workers"]) as pool:
        return list(pool.map(lambda job: run(job.tag, MBDW[job.downwash], job.hours, job.start, downwash), jobs))


def _joined(jobs: list[Job], results: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """The hours of the yearly runs one after another, and those of the PRIME runs in their places among them."""
    isc = np.vstack([result for job, result in zip(jobs, results) if job.downwash == "isc"])
    prime = np.full_like(isc, np.nan)
    for job, result in zip(jobs, results):
        if job.downwash == "prime":
            prime[job.hours] = result
    return isc, prime


def _status(tag: str) -> list[str]:
    """The lines a run left on its hours, how it ended and the temperatures filled."""
    return (work_dir(tag) / "status.txt").read_text(encoding="ascii").splitlines()


def _prime_run_rows(jobs: list[Job]) -> list[dict]:
    """How far each PRIME run came and how it ended."""
    rows = []
    for job in jobs:
        if job.downwash == "prime":
            completed, ending = _status(job.tag)[:2]
            rows.append({"run": f"{job.start[0]}-{job.start[1]:02d}", "hours_completed": completed, "how_it_ended": ending})
    return rows


def _aermod_hours(chi: dict, rates: dict) -> np.ndarray:
    """AERMOD from the unit responses ``chi`` of the sources in ``rates``, at those rates in g/s."""
    return reduce(np.add, (np.float32(rate) * np.asarray(chi[source]) for source, rate in rates.items()))


def _comparison_rows(data: Compared) -> list[dict]:
    """Each model over all the years, and over the hours that the PRIME runs completed."""
    clock, model = data.clock, data.aermod
    reached, both = data.reached, data.both
    span = f"{clock.years[0]} to {clock.years[-1]}"
    part = f"hours of {data.prime_year} that the PRIME runs completed"
    return [
        _row(span, "AERMOD", "PRIME", model, model, clock.valid, clock, True),
        _row(span, "CALPUFF", LABEL["isc"], data.isc, model, clock.valid, clock, True, clock.calm),
        _row(part, "AERMOD", "PRIME", model, model, both, clock, False),
        _row(part, "CALPUFF", LABEL["prime"], data.prime, model, both, clock, False, clock.calm & reached),
        _row(part, "CALPUFF", LABEL["isc"], data.isc, model, both, clock, False, clock.calm & reached),
    ]


def _shifted(values: np.ndarray, hours: int, beyond) -> np.ndarray:
    """``values`` moved to later hours, or to earlier ones when ``hours`` is negative. Hours from beyond the record hold ``beyond``."""
    moved = np.full_like(values, beyond)
    if hours < 0:
        moved[:hours] = values[-hours:]
    else:
        moved[hours:] = values[:max(len(values) - hours, 0)]
    return moved


def _after_missing(missing: np.ndarray) -> np.ndarray:
    """The hours that follow a missing hour within the carry-over time and are not missing themselves.

    No missing hour is taken to lie before the record, because the first run
    starts there with clean air.
    """
    after = np.zeros_like(missing)
    for lag in range(1, config.load("calpuff")["comparison"]["carryover_hours"] + 1):
        after |= _shifted(missing, lag, False)
    return after & ~missing


def _first_hours(jobs: list[Job], downwash: str, n: int) -> np.ndarray:
    """The first hours of every run with one downwash option, among the ``n`` hours of the clock."""
    starts = np.zeros(n, dtype=bool)
    for job in jobs:
        if job.downwash == downwash:
            starts[job.hours.start:job.hours.start + config.load("calpuff")["comparison"]["carryover_hours"]] = True
    return starts


def _carry_rows(data: Compared, jobs: list[Job]) -> list[dict]:
    """The comparison with and without the hours that a filled hour or a start from clean air can reach.

    A filled missing hour is left out, but the puffs released in it are still
    in the air in the hours after it, and each run starts with clean air.
    Leaving out the hours after every missing hour and the first hours of
    every run shows how much the comparison depends on them.
    """
    clock, after = data.clock, _after_missing(data.clock.missing)
    count = _word(config.load("calpuff")["comparison"]["carryover_hours"])
    without = f"without the {count} hours after each missing hour and the first {count} hours of each run"
    rows = []
    for option, series, use in [("isc", data.isc, clock.valid), ("prime", data.prime, data.both)]:
        inner = use & ~after & ~_first_hours(jobs, option, clock.n)
        rows += [_carry_row(LABEL[option], name, series, data.aermod, hours) for name, hours in [("all compared hours", use), (without, inner)]]
    return rows


def _fine_job(clock: post.Clock) -> Job:
    """The month of the first year that is run again with finer cells, which shortens the puff sampling step."""
    first, month = clock.years[0], config.load("calpuff")["numerics"]["month"]
    return _job(clock, f"isc_fine_{first}_{month:02d}", "isc", first, month)


def _numerics_rows(job: Job, base: np.ndarray, fine: np.ndarray) -> list[dict]:
    """The numerical sensitivity, from the valid hours of the run ``job`` with base cells and with fine ones."""
    low, high = config.load("calpuff")["numerics"]["ratio_band"]
    ratio = _pairs(base, fine)[1]
    return [
        {"quantity": f"hours compared ({job.start[0]}-{job.start[1]:02d}, {LABEL['isc']} downwash)", "value": len(base)},
        {"quantity": "highest 1-hour value, fine cells over base cells", "value": round(float(fine.max() / base.max()), 3)},
        {"quantity": "mean over all receptors and hours, fine cells over base cells",
         "value": round(float(fine.mean(dtype=np.float64) / base.mean(dtype=np.float64)), 3)},
        {"quantity": f"receptor-hours within {(high - 1.0) * units.PERCENT:.0f}% of each other, where either exceeds "
                     f"{config.load('calpuff')['comparison']['pair_threshold_ug_m3']:g} ug/m3 (%)",
         "value": round(float(np.mean((ratio >= low) & (ratio <= high)) * units.PERCENT), 1)},
    ]


def _balance_row(year: int, balance: dict, rate_g_per_s: float) -> dict:
    """The mass that CALPUFF emitted in one year against the rate of all sources times its hours."""
    expected = rate_g_per_s * units.SECONDS_PER_HOUR * balance["hours"]
    return {"downwash": LABEL["isc"], "year": year, "hours": balance["hours"],
            "emitted_t": round(balance["emitted_g"] / units.G_PER_TONNE, 3), "expected_t": round(expected / units.G_PER_TONNE, 3),
            "advected_out_t": round(balance["advected_out_g"] / units.G_PER_TONNE, 3),
            "left_in_domain_at_end_kg": round(balance["left_in_domain_g"] / units.G_PER_KG, 2)}


def _calm_on_top(data: Compared) -> tuple[int, int]:
    """The count of the highest hours by CALPUFF value, ISC-type downwash, missing hours set aside, and how many of them are calm."""
    clock = data.clock
    hourly_max = np.where(clock.missing, 0.0, data.isc.max(axis=1))
    n_top = int(round(config.load("calpuff")["comparison"]["top_hours_fraction"] * clock.n))
    return n_top, int(clock.calm[np.argsort(hourly_max)[-n_top:]].sum())


def _hours_rows(data: Compared, filled: int) -> list[dict]:
    """Hour accounting. ``filled`` counts the temperatures that were written into the profile files of the yearly runs."""
    clock, comparison = data.clock, config.load("calpuff")["comparison"]
    n_top, calm_on_top = _calm_on_top(data)
    return [
        {"quantity": hours_total(), "value": int(clock.n)},
        {"quantity": "hours AERMET marks missing, given the meteorology of the last valid hour and left out of every comparison",
         "value": int(clock.missing.sum())},
        {"quantity": "hours whose temperature AERMET substituted in the surface file only, written into the profile file as well "
                     "(a further such hour is one that AERMET marks missing)", "value": filled},
        {"quantity": HOURS_CALM, "value": int(clock.calm.sum())},
        {"quantity": HOURS_COMPARED_ISC, "value": int(clock.valid.sum())},
        {"quantity": f"hours of {data.prime_year} completed by the PRIME runs", "value": int(data.reached.sum())},
        {"quantity": "hours compared, PRIME downwash", "value": int(data.both.sum())},
        {"quantity": f"compared hours that come {_one_to(comparison['carryover_hours'])} hours after a missing hour",
         "value": int((clock.valid & _after_missing(clock.missing)).sum())},
        {"quantity": f"calm hours among the highest {comparison['top_hours_fraction'] * units.PERCENT:g}% of hours ({n_top}) "
                     f"by CALPUFF value, {LABEL['isc']} downwash", "value": calm_on_top},
    ]


def _alignment_rows(data: Compared) -> list[dict]:
    """Alignment of the two clocks. The concentration fields of the two models must correlate best with no shift.

    An hour that the shift takes from beyond the record is left out.
    """
    valid, rows = data.clock.valid, []
    max_lag = config.load("calpuff")["comparison"]["alignment_lag_h"]
    for lag in range(-max_lag, max_lag + 1):
        shifted = _shifted(data.isc, -lag, np.nan)           # CALPUFF at hour t + lag beside AERMOD at hour t
        ok = valid & _shifted(valid, -lag, False)
        rows.append({"calpuff_hour_minus_aermod_hour": lag,
                     "correlation_of_fields": _correlation(data.aermod[ok].ravel(), shifted[ok].ravel(), f"the two models at a shift of {lag} h")})
    return rows


def _quantile_rows(data: Compared) -> list[dict]:
    """Quantiles of the highest receptor value of each compared hour, for the figure."""
    valid, both = data.clock.valid, data.both
    levels = np.concatenate([np.arange(*level) for level in config.load("calpuff")["quantiles"]["levels"]])
    sets = {"aermod_three_years": data.aermod[valid].max(axis=1), "calpuff_isc_three_years": data.isc[valid].max(axis=1),
            "aermod_prime_hours": data.aermod[both].max(axis=1), "calpuff_prime": data.prime[both].max(axis=1)}
    return [{"percentile": round(float(q), 2), **{k: round(float(np.percentile(v, q)), 3) for k, v in sets.items()}} for q in levels]


def _log_rows(rows: list[dict]) -> None:
    """One line for each row of the comparison."""
    for row in rows:
        LOG.info(f"calpuff: {row['period'][:28]:<28} {row['model']:<8} {row['downwash']:<9} highest hour {row['highest_1h']:>8}  statistic {row['statistic']:>8}  "
                 f"mean {row['mean']:>6}  within a factor of {config.load('calpuff')['comparison']['pair_factor']:g} {row[_pairs_field()]}  calm {row['highest_in_calm_hours']}")


def build() -> list[dict]:
    """Run CALPUFF and compare it with AERMOD for the same sources, receptors and hours.

    ISC-type downwash: the modelled years, one run per year. PRIME downwash:
    the months of one year listed in ``calpuff.toml``, one run per month,
    because this release can stop with a numerical error in its PRIME plume
    rise routine and a month is then the most that is lost. Returns the rows
    of ``results/calpuff_comparison.csv``.
    """
    sensitivity.base_run()                                    # follows the case, and is kept when nothing has changed
    unit = aermod.load_unit("sens_base")
    clock = post.Clock(unit["dates"], flags=unit["flags"])
    receptors, sources = sensitivity.near_receptors(), sensitivity.sources()
    rates = emission_rates(sources)
    downwash = bpip.run("base")

    jobs = _jobs(clock)
    isc, prime = _joined(jobs, _run_all(jobs, downwash))
    prime_runs = _prime_run_rows(jobs)
    data = Compared(clock, _aermod_hours(unit["chi"], rates), isc, prime)
    rows, carry = _comparison_rows(data), _carry_rows(data, jobs)

    again, refinement = _fine_job(clock), config.load("calpuff")["numerics"]["refinement"]
    fine = run(again.tag, MBDW[again.downwash], again.hours, again.start, downwash, cells=refinement * grid_cells(), cell_km=grid_km() / refinement)
    use = clock.valid[again.hours]
    numerics = _numerics_rows(again, isc[again.hours][use], fine[use])

    alignment = _alignment_rows(data)

    # The first tables are written here, after the last model run and the checks on what is left to compare.
    config.write_csv(config.RESULTS / "calpuff_carryover.csv", carry)
    config.write_csv(config.RESULTS / "calpuff_numerics.csv", numerics)
    config.write_csv(config.RESULTS / "calpuff_comparison.csv", rows)
    config.write_csv(config.RESULTS / "calpuff_prime_runs.csv", prime_runs)
    yearly = [job for job in jobs if job.downwash == "isc"]
    config.write_csv(config.RESULTS / "calpuff_mass_balance.csv",
                     [_balance_row(job.start[0], mass_balance(work_dir(job.tag)), sum(rates.values())) for job in yearly])

    # The settings table, documented for the first ISC-type run (a full first year).
    template = (config.TOOLS / "calpuff" / "CALPUFF" / "DEMO" / "CPUF.INP").read_text(encoding="latin-1")
    first = yearly[0]
    settings = control_file(template, sources, rates, downwash, receptors, first.start, first.hours.stop - first.hours.start, MBDW["isc"])[1]
    config.write_csv(config.MODELS / "calpuff" / "settings.csv", settings)

    config.write_csv(config.RESULTS / "calpuff_hours.csv", _hours_rows(data, sum(int(_status(job.tag)[2].split()[0]) for job in yearly)))
    config.write_csv(config.RESULTS / "calpuff_alignment.csv", alignment)
    config.write_csv(config.RESULTS / "calpuff_quantiles.csv", _quantile_rows(data))
    _log_rows(rows)
    return rows
