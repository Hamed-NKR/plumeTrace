"""AERMOD inputs, runs and hourly output.

The refined model is run once with a unit emission rate (1 g/s) for every
source and load case, each in its own source group, and the hourly
concentration at every receptor is saved. AERMOD is a steady-state model with
no memory between hours and the pollutants are treated as passive, so the
concentration from any combination of sources, rates and hourly schedules is a
weighted sum of these unit responses. Each load case keeps its own exit
velocity and temperature, because plume rise does not scale with the rate.

A second kind of run, with real rates and an hourly schedule, exists only to
check that sum against AERMOD's own tables (see ``checks``).

Reads the case from ``config/site.toml``, the model settings from
``config/aermod.toml``, the release parameters from the inventory, the
downwash inputs from BPIPPRM and the AERMET files of the meteorology step.
Writes each run under ``_work/aermod/<tag>`` (input, listing, one array of
hourly responses per source, the receptor list, the calm and missing hours and
the completion record), and for the base run also ``models/aermod/unit`` and
``results/receptors.csv``. A finished run with the same inputs, program and
code is used again (see ``runs``).
"""

from __future__ import annotations

import logging
import re
import shutil
import struct
from collections.abc import Callable
from pathlib import Path

import numpy as np

from . import bpip, config, inventory, met, runs

LOG = logging.getLogger(__name__)
CODE = runs.code_version(__file__, config.__file__)           # the code that turns the program's output into the stored files


def refined_loads() -> list[int]:
    """Load cases (%) carried by the unit run."""
    return config.load("aermod")["loads"]["refined_percent"]


def century() -> int:
    """The year that the two-digit years of AERMOD's dates are added to."""
    # AERMOD writes dates as YYMMDDHH. The century is taken from the first model
    # year, which assumes that the period does not cross a century.
    return min(config.site()["meteorology"]["years"]) // 100 * 100


def source_id(number: int, load: int) -> str:
    """AERMOD source id of generator ``number`` (1-based position in the unit list) at ``load`` %."""
    return config.load("aermod")["sources"]["id_format"].format(number=number, load=load)


# ---------------------------------------------------------------------- receptors

def _inside(x: float, y: float, corners: list[list[float]]) -> bool:
    """True when a point lies strictly inside a polygon (ray casting)."""
    inside = False
    n = len(corners)
    for i in range(n):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % n]
        # Count crossings of a ray from the point towards +x. An odd count is inside.
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _on_edge(x: float, y: float, corners: list[list[float]], tolerance: float) -> bool:
    """True when a point lies within ``tolerance`` metres of the polygon's outline."""
    n = len(corners)
    for i in range(n):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % n]
        dx, dy = x2 - x1, y2 - y1
        # Position of the nearest point along the side, held to the side's ends (0 to 1).
        t = max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / (dx * dx + dy * dy)))
        if ((x - (x1 + t * dx)) ** 2 + (y - (y1 + t * dy)) ** 2) ** 0.5 <= tolerance:
            return True
    return False


def receptors() -> list[dict]:
    """Boundary, nested grid and discrete receptors, in a fixed order.

    Each receptor has ``kind`` ("boundary", "grid <spacing> m" or
    "discrete <id>"), local coordinates ``x`` and ``y`` in metres and its
    0-based ``index`` in this list, which is also its column in the hourly
    arrays.
    """
    site = config.site()
    boundary = site["boundary"]["corners_m"]
    step = site["boundary"]["spacing_m"]
    out = []

    # Property line: each side divided into whole steps close to the stated spacing.
    for (x1, y1), (x2, y2) in zip(boundary, boundary[1:] + boundary[:1]):
        length = ((x2 - x1) ** 2 + (y2 - y1) ** 2) ** 0.5
        n = int(round(length / step))
        for k in range(n):
            out.append({"kind": "boundary", "x": x1 + (x2 - x1) * k / n, "y": y1 + (y2 - y1) * k / n})

    # Nested grids about the receptor centre, finest first. Each grid leaves out
    # the square that the finer grid inside it already covers.
    tolerance = config.load("aermod")["receptors"]["edge_tolerance_m"]
    cx, cy = site["receptors"]["centre_m"]
    previous = 0.0
    for half, spacing in site["receptors"]["grids"]:
        n = int(round(half / spacing))
        for i in range(-n, n + 1):
            for j in range(-n, n + 1):
                dx, dy = i * spacing, j * spacing
                if previous and abs(dx) <= previous and abs(dy) <= previous:
                    continue                       # covered by the finer grid
                x, y = cx + dx, cy + dy
                if _inside(x, y, boundary) or _on_edge(x, y, boundary, tolerance):
                    continue                       # inside the property, or on its line
                out.append({"kind": f"grid {spacing:g} m", "x": x, "y": y})
        previous = half

    for r in site["receptors"]["discrete"]:
        out.append({"kind": f"discrete {r['id']}", "x": r["xy_m"][0], "y": r["xy_m"][1]})
    for index, r in enumerate(out):
        r["index"] = index
    return out


# ------------------------------------------------------------------------ sources

def unit_sources(stack_height: float | None = None, loads: list[int] | tuple[int, ...] | None = None) -> list[dict]:
    """Every source and load case of the refined model, with release parameters.

    Generator cases come first, load by load (``refined_loads`` unless
    ``loads`` is given) and unit by unit, then the boiler if the case has one.
    ``stack_height`` in metres replaces the generator stack height of every
    case. Temperatures are in K, exit velocities in m/s, diameters in m.
    """
    site = config.site()
    out = []
    for load in (refined_loads() if loads is None else loads):
        case = inventory.generator_case(load)
        for number, unit in enumerate(site["generator"]["unit"], start=1):
            out.append({"id": source_id(number, load), "stack": unit["id"], "unit": unit["id"], "load": load,
                        "xy": unit["xy_m"], "height": stack_height or case["height_m"],
                        "temperature": case["temperature_k"], "velocity": case["velocity_m_per_s"],
                        "diameter": case["diameter_m"]})
    if inventory.has_boiler():
        b = inventory.boiler_case()
        boiler_id = site["boiler"]["id"]
        # The boiler has one firing case. Its "load" of 100 marks full firing.
        out.append({"id": boiler_id, "stack": boiler_id, "unit": boiler_id, "load": 100, "xy": site["boiler"]["xy_m"],
                    "height": b["height_m"], "temperature": b["temperature_k"], "velocity": b["velocity_m_per_s"],
                    "diameter": b["diameter_m"]})
    return out


# ------------------------------------------------------------------------- inputs

def write_input(path, title: str, sources: list[dict], rates: dict[str, float], downwash: dict,
                groups: dict[str, list[str]], pollutant: str | None = None, averaging: str | None = None,
                post_groups: list[str] | None = None, hour_factors: dict[str, list[float]] | None = None,
                tables: list[str] | None = None, met_tag: str | None = None, extra_co: list[str] | None = None,
                receptor_rows: list[dict] | None = None, upper_air_id: str | None = None,
                urban_population: int | None = None, olm: dict | None = None) -> None:
    """Write one AERMOD input file, with CRLF line ends.

    ``rates`` gives the emission rate of each source id in g/s. ``downwash``
    is the BPIPPRM output, or None to model the stacks without the buildings.
    ``groups`` maps source group names to their members ("ALL" for every
    source). ``pollutant`` and ``averaging`` default to those of the unit run
    and ``met_tag`` to the base AERMET run. ``hour_factors`` gives 24 hour-of-day factors per source id
    (EMISFACT HROFDY, hour-ending 1 to 24). ``urban_population`` turns the
    urban option on for every source. ``olm`` turns on the ozone-limiting
    method with one combined plume: a dictionary with the hourly ozone file
    (``file``, in ug/m3), the in-stack ratio of each source (``ratios``) and,
    optionally, ``no_ozone_floor`` to turn off the minimum ozone AERMOD
    applies in stable hours.
    """
    site = config.site()
    weather = site["meteorology"]
    met_tag = met.base_tag() if met_tag is None else met_tag
    run, elevations = config.load("aermod")["run"], config.load("aermod")["elevations"]
    elevation, hill = elevations["datum_elevation_m"], elevations["hill_height_m"]
    if config.site()["receptors"]["flagpole_m"] != 0.0:          # DISCCART lines here carry no flagpole height
        raise ValueError("the AERMOD input here uses ground-level receptors, so receptors.flagpole_m must be 0")

    # Control pathway: titles, options, averaging period and pollutant.
    lines = [
        "CO STARTING",
        f"   TITLEONE  {title}",
        f"   TITLETWO  {run['title_two']}",
        f"   MODELOPT  {run['modelopt']}" + (" OLM" if olm else "") + (" NOMINO3" if olm and olm.get("no_ozone_floor") else ""),
        f"   AVERTIME  {run['unit_averaging'] if averaging is None else averaging}",
        f"   POLLUTID  {run['unit_pollutant'] if pollutant is None else pollutant}",
        "   RUNORNOT  RUN",
        "   ERRORFIL  errors.out",                    # the calm and missing hours are read back from this file
    ]
    lines += extra_co or []
    if urban_population:
        lines.append(f"   URBANOPT  {urban_population}")
    if olm:
        lines.append(f"   OZONEFIL  {olm['file']} UG/M3")
    lines += ["CO FINISHED", "", "SO STARTING"]

    # Source pathway: position and base elevation, release parameters, building
    # dimensions by 10-degree sector, hourly factors, and the source groups.
    for s in sources:
        lines.append(f"   LOCATION  {s['id']:<8} POINT {s['xy'][0]:10.2f} {s['xy'][1]:10.2f} {elevation:.1f}")
    for s in sources:
        # Rate (g/s), stack height (m), exit temperature (K), exit velocity (m/s), diameter (m).
        lines.append(f"   SRCPARAM  {s['id']:<8} {rates[s['id']]:.6f} {s['height']:.2f} {s['temperature']:.2f} "
                     f"{s['velocity']:.3f} {s['diameter']:.3f}")
    for s in sources:
        if downwash is not None:                      # None models the stacks without the buildings
            lines += bpip.aermod_lines(downwash, s["stack"], s["id"])
    for sid, factors in (hour_factors or {}).items():
        for start in range(0, 24, 6):                 # six factors per line, hours 1-6, 7-12, 13-18, 19-24
            lines.append(f"   EMISFACT  {sid:<8} HROFDY " + " ".join(f"{f:.1f}" for f in factors[start:start + 6]))
    if urban_population:
        lines.append("   URBANSRC  ALL")
    if olm:
        lines += [f"   NO2RATIO  {s['id']:<8} {olm['ratios'][s['id']]:.3f}" for s in sources]
        lines.append("   OLMGROUP  ALL")                # all plumes combined before the ozone limit
    for group, members in groups.items():
        lines.append("   SRCGROUP  ALL" if group == "ALL" else f"   SRCGROUP  {group:<8} " + " ".join(members))
    lines += ["SO FINISHED", "", "RE STARTING"]

    # Receptor pathway: x, y, ground elevation and hill height scale, in metres.
    for r in (receptor_rows or receptors()):
        lines.append(f"   DISCCART  {r['x']:10.2f} {r['y']:10.2f} {elevation:.1f} {hill:.1f}")   # x, y, elevation, hill height, and no flagpole field
    # Meteorology pathway. SURFDATA carries the WBAN half of the USAF-WBAN
    # identifier, UAIRDATA the WMO number of the sounding station, both with the
    # first year. PROFBASE is the elevation of the surface station.
    lines += ["RE FINISHED", "", "ME STARTING",
              f"   SURFFILE  {met_tag}.sfc",
              f"   PROFFILE  {met_tag}.pfl",
              f"   SURFDATA  {weather['surface_usaf_wban'].split('-')[1]} {min(weather['years'])}",
              f"   UAIRDATA  {int(upper_air_id or weather['upper_air_id'])} {min(weather['years'])}",
              f"   PROFBASE  {weather['surface_elevation_m']:.1f} METERS",
              "ME FINISHED", "", "OU STARTING"]

    # Output pathway: the highest value table by default, one unformatted
    # POSTFILE of hourly values per requested group, and the summary.
    lines += tables or ["   RECTABLE  1 FIRST"]
    for group in post_groups or []:
        lines.append(f"   POSTFILE  1 {group} UNFORM post_{group}.bin")
    lines += ["   SUMMFILE  summary.txt", "OU FINISHED", ""]
    path.write_text("\n".join(lines), encoding="ascii", newline="\r\n")


def _program():
    """The AERMOD program file."""
    return config.TOOLS / "aermod" / "aermod.exe"


def _execute(model_run: runs.Run) -> None:
    """Start AERMOD in the folder of a run and wait for it to end."""
    model_run.launch([_program(), "aermod.inp", "aermod.out"], config.load("runs")["limits_s"]["aermod"])
    model_run.wait()                                  # the listing shows success, and the exit code does not


def _met_dates(path) -> np.ndarray:
    """The hours of an AERMET surface file, as AERMOD writes them (YYMMDDHH)."""
    with path.open(encoding="ascii", errors="replace") as handle:
        next(handle)                                  # the header record
        fields = [line.split()[:5] for line in handle]            # year, month, day, day of the year, hour
    return np.array([((int(y) % 100 * 100 + int(m)) * 100 + int(d)) * 100 + int(h) for y, m, d, _, h in fields], dtype=np.int32)


def _met_files(work) -> tuple[Path, Path]:
    """The surface file and the profile file that the input file of a run names."""
    words = [line.split() for line in (work / "aermod.inp").read_text(encoding="ascii").splitlines()]
    files = {line[0]: line[1] for line in words if len(line) == 2}               # keywords with one value
    return work / files["SURFFILE"], work / files["PROFFILE"]


def _check_listing(work) -> runs.Facts:
    """Stop unless AERMOD reported success for every hour of its meteorology and filled its plot files.

    Returns the hours and the number of receptors of the run.
    """
    runs.check_success(work, "aermod", "aermod")
    words = [line.split() for line in (work / "aermod.inp").read_text(encoding="ascii").splitlines()]
    summary_file = next(line[1] for line in words if line and line[0] == "SUMMFILE")
    given = np.array([[float(v) for v in line[1:3]] for line in words if line and line[0] == "DISCCART"])           # x, y
    surface, profile = _met_files(work)
    if not profile.is_file() or not profile.stat().st_size:
        raise runs.RunError(f"{work} holds no profile file {profile.name}")
    hours = len(_met_dates(surface))
    summary = (work / summary_file).read_text(encoding="ascii", errors="replace")
    processed = re.search(r"A Total of\s+(\d+) Hours Were Processed", summary)
    if not processed or int(processed.group(1)) != hours:
        raise runs.RunError(f"AERMOD processed {processed.group(1) if processed else 'an unknown number of'} hours in {work}, not {hours}")
    for line in words:
        if line and line[0] == "PLOTFILE":
            text = (work / line[-1]).read_text(encoding="ascii", errors="replace")
            rows = [row.split() for row in text.splitlines() if row.strip() and not row.startswith("*")]
            if len(rows) != len(given):
                raise runs.RunError(f"{work / line[-1]} holds {len(rows)} receptors, not {len(given)}")
            # The third field is the concentration, and the averaging period and the group follow it.
            if len({len(row) for row in rows}) != 1 or not text.endswith("\n") or not np.isfinite([float(row[2]) for row in rows]).all():
                raise runs.RunError(f"{work / line[-1]} is cut short")
            # Values are matched to receptors by their position. The input file gives x and y to 0.01 m.
            if not np.allclose([[float(v) for v in row[:2]] for row in rows], given, rtol=0, atol=0.005):
                raise runs.RunError(f"{work / line[-1]} does not hold the receptors of the input file in their order")
    return {"outcome": "completed", "hours": hours, "receptors": len(given)}


def prepared_run(work, prepare: Callable[[Path], None], repeat: bool = False) -> str:
    """Run AERMOD on the files that ``prepare`` writes, or use the finished run in ``work``. Returns a status line.

    ``prepare`` is given the folder to write ``aermod.inp`` and the files it
    names into. ``repeat`` runs the model even when nothing has changed.
    """
    with runs.open_run(work, programs=[_program()], code=CODE, verify=_check_listing) as r:
        prepare(r.folder)
        if r.reuse(repeat):
            return "finished run kept"
        _execute(r)
    return "AERMOD finished successfully"


def finished(work) -> bool:
    """True when a run of ``prepared_run`` is in ``work``. Stops when that run is not whole."""
    if not (work / "aermod.out").exists():
        return False
    runs.require(work, _check_listing)
    return True


def stage_met(work, met_tag: str | None = None) -> None:
    """Copy the AERMET surface and profile files, by default those of the base run, beside the input file."""
    met_tag = met.base_tag() if met_tag is None else met_tag
    source = met.finished_dir(met_tag)
    names = [f"{met_tag}.{ext}" for ext in ("sfc", "pfl")]
    for name in names:
        shutil.copyfile(source / name, work / name)
    # Both files have to come from one AERMET run, so they are compared once both are there.
    if any(runs.sha256(source / name) != runs.sha256(work / name) for name in names):
        raise runs.RunError(f"{source} was replaced while its files were copied. Run the step again")


def met_used(tag: str, met_tag: str) -> Path:
    """The folder of an AERMOD run, which keeps the surface and profile files the run used.

    Stops when they are not those of the AERMET run ``met_tag``.
    """
    work = config.WORK / "aermod" / tag
    if {copy.stem for copy in _met_files(work)} != {met_tag}:
        raise runs.RunError(f"the AERMOD run {tag} was not made with the weather files {met_tag}. Run that step again")
    return work


# ------------------------------------------------------------------ hourly output

def read_postfile(path, n_receptors: int) -> tuple[np.ndarray, np.ndarray]:
    """Hourly concentrations from an unformatted POSTFILE.

    Each record holds the date as YYMMDDHH, the averaging period in hours, the
    group name and one double-precision value per receptor, between the record
    markers that sequential unformatted Fortran output carries. Returns the
    dates (one per hour) and a float32 array of shape (hours, receptors).
    """
    payload = 4 + 4 + 8 + 8 * n_receptors              # bytes: date, hours, group name, values
    record = np.dtype([("head", "<i4"), ("date", "<i4"), ("hours", "<i4"), ("group", "S8"),
                       ("conc", "<f8", (n_receptors,)), ("tail", "<i4")])
    with open(path, "rb") as handle:
        first = struct.unpack("<i", handle.read(4))[0]
    if first != payload:
        raise ValueError(f"{path}: record length {first} does not match {n_receptors} receptors ({payload})")
    data = np.memmap(path, dtype=record, mode="r")
    if not (np.all(data["head"] == payload) and np.all(data["tail"] == payload)):
        raise ValueError(f"{path}: inconsistent record markers")
    if not np.all(data["hours"] == 1):
        raise ValueError(f"{path}: the values are not 1-hour averages")
    return np.array(data["date"]), np.asarray(data["conc"], dtype=np.float32)


def hour_flags(errors_path, dates: np.ndarray) -> np.ndarray:
    """Calm and missing hours as AERMOD itself lists them, aligned with the model hours.

    Returns a boolean array of shape (2, hours): row 0 calm, row 1 missing.
    """
    start = century() * 1000000
    stamp = {int(d) + start: i for i, d in enumerate(dates)}               # YYMMDDHH to YYYYMMDDHH
    flags = np.zeros((2, len(dates)), dtype=bool)
    for line in errors_path.read_text(encoding="ascii", errors="replace").splitlines():
        parts = line.split()
        # Message I440 marks a calm hour and I460 a missing hour. The last field is YYYYMMDDHH.
        if len(parts) > 3 and parts[1] in ("I440", "I460"):
            flags[0 if parts[1] == "I440" else 1, stamp[int(parts[-1])]] = True
    return flags


def _store_responses(work, sources: list[dict], n_receptors: int, rate: float) -> None:
    """Turn the POSTFILE of each source into an array and remove it, and store the hours and their flags.

    Every group must hold the same hours.
    """
    dates = None
    for s in sources:
        d, conc = read_postfile(work / f"post_{s['id']}.bin", n_receptors)
        if dates is None:
            dates = d
            np.save(work / "dates.npy", dates)
        elif not np.array_equal(d, dates):
            raise ValueError("POSTFILE dates differ between source groups")
        np.save(work / f"chi_{s['id']}.npy", conc / np.float32(rate))     # concentration per 1 g/s
        (work / f"post_{s['id']}.bin").unlink()
    np.save(work / "hour_flags.npy", hour_flags(work / "errors.out", dates))


def _check_arrays(work) -> tuple[np.ndarray, int]:
    """Stop unless the stored arrays of a unit run fit together. Returns its hours and the number of its receptors.

    A POSTFILE is removed once it is converted, so one that is still there
    shows a conversion that was cut short.
    """
    if any(work.glob("post_*.bin")):
        raise runs.RunError(f"{work}: the output is not converted to the end")
    dates, n_receptors = np.load(work / "dates.npy"), len(config.read_csv(work / "receptors.csv"))
    shapes = {path.name: (len(dates), n_receptors) for path in sorted(work.glob("chi_*.npy"))} | {"hour_flags.npy": (2, len(dates))}
    for name, shape in shapes.items():
        values = np.load(work / name, mmap_mode="r")
        if values.shape != shape:
            raise runs.RunError(f"{work}: {name} has the shape {values.shape}, not {shape}")
        if not np.isfinite(values).all():
            raise runs.RunError(f"{work}: {name} holds values that are not numbers")
    return dates, n_receptors


def _check_unit(work) -> runs.Facts:
    """Stop unless a unit run is whole: every source has a response at every receptor in every hour.

    The hours have to be those of the surface file, one by one.
    """
    facts = _check_listing(work)
    dates, n_receptors = _check_arrays(work)
    summary = (work / "summary.txt").read_text(encoding="ascii", errors="replace")
    totals = [int(n) for n in re.findall(r"A Total of\s+(\d+) (?:Calm|Missing) Hours Identified", summary)]
    flagged = np.load(work / "hour_flags.npy").sum(axis=1).tolist()
    if flagged != totals:
        raise runs.RunError(f"{work}: {flagged} calm and missing hours are flagged, and AERMOD counted {totals}")
    if not np.array_equal(dates, _met_dates(_met_files(work)[0])):
        raise runs.RunError(f"{work}: the {len(dates)} hours of the output are not the {facts['hours']} hours of the surface file")
    if n_receptors != facts["receptors"]:
        raise runs.RunError(f"{work}: the receptor list does not hold the {facts['receptors']} receptors of the input file")
    text = (work / "aermod.inp").read_text(encoding="ascii")
    ids = re.findall(r"^\s*LOCATION\s+(\S+)", text, re.MULTILINE)
    if {p.stem for p in work.glob("chi_*.npy")} != {f"chi_{sid}" for sid in ids}:
        raise runs.RunError(f"{work} does not hold one response for each of the sources {', '.join(ids)}")
    return facts | {"sources": len(ids)}


def unit_run(tag: str = "unit", met_tag: str | None = None, stack_height: float | None = None,
             sources: list[dict] | None = None, receptor_rows: list[dict] | None = None,
             upper_air_id: str | None = None, urban_population: int | None = None, building: bool = True) -> None:
    """Run the unit-rate case and store one array of hourly responses per source.

    The arrays are in ug/m3 per g/s, of shape (hours, receptors), saved as
    ``chi_<source id>.npy`` under ``_work/aermod/<tag>``. The other arguments
    are those of the sensitivity cases, and the defaults give the base run. A
    finished run that matches is used again. Delete its folder to repeat it.
    """
    site = config.site()
    work = config.WORK / "aermod" / tag
    met_tag = met.base_tag() if met_tag is None else met_tag

    # A stack height other than the base one needs its own BPIPPRM run. A boiler keeps its height.
    heights = {u["id"]: stack_height for u in site["generator"]["unit"]} if stack_height else None
    downwash = bpip.run(tag if stack_height else "base", heights) if building else None
    sources = sources or unit_sources(stack_height)
    rows = receptor_rows or receptors()
    rate = config.load("aermod")["run"]["unit_rate_g_per_s"]
    with runs.open_run(work, programs=[_program()], code=CODE, verify=_check_unit, settings={"unit_rate_g_per_s": rate}) as r:
        stage_met(r.folder, met_tag)
        write_input(r.folder / "aermod.inp", f"{site['project']['name']} unit-rate responses ({tag})", sources,
                    {s["id"]: rate for s in sources}, downwash, {s["id"]: [s["id"]] for s in sources},
                    post_groups=[s["id"] for s in sources], met_tag=met_tag, receptor_rows=rows,
                    upper_air_id=upper_air_id, urban_population=urban_population)
        config.write_csv(r.folder / "receptors.csv", [{"index": q["index"], "kind": q["kind"], "x_m": q["x"], "y_m": q["y"]} for q in rows])
        if not r.reuse():
            _execute(r)
            _check_listing(r.folder)
            LOG.info("aermod: %s: %d %s, %d receptors: AERMOD finished successfully", tag, len(sources), "source" if len(sources) == 1 else "sources", len(rows))
            _store_responses(r.folder, sources, len(rows), rate)

    # The base run keeps its input file and summary under models/ and its receptors under results/.
    if tag == "unit":
        keep = config.MODELS / "aermod" / "unit"
        keep.mkdir(parents=True, exist_ok=True)
        config.keep_copy(work / "aermod.inp", keep / "aermod.inp")
        config.keep_copy(work / "summary.txt", keep / "summary.txt")
        config.write_csv(config.RESULTS / "receptors.csv",
                         [{"index": r["index"], "kind": r["kind"], "x_m": r["x"], "y_m": r["y"]} for r in rows])


def load_unit(tag: str = "unit") -> dict:
    """Dates, receptors, unit responses (memory-mapped, by source id) and hour flags of a finished unit run.

    Stops when the surface or profile file in the meteorology folder is no
    longer the one the run used, because the steps that read both would
    combine two different records. A file that is missing there is not
    compared.
    """
    work = config.WORK / "aermod" / tag
    runs.require(work, _check_unit)
    for copy in _met_files(work):
        source = met.work_dir(copy.stem) / copy.name
        if source.exists() and source.read_bytes() != copy.read_bytes():
            raise runs.RunError(f"{source} has changed since the AERMOD run {tag} was made. Run that step again")
    rows = config.read_csv(work / "receptors.csv")
    chi = {p.stem[4:]: np.load(p, mmap_mode="r") for p in sorted(work.glob("chi_*.npy"))}   # stem "chi_<id>"
    return {"dates": np.load(work / "dates.npy"), "receptors": rows, "chi": chi,
            "flags": np.load(work / "hour_flags.npy")}


def build() -> None:
    """The ``aermod`` step: the base unit-rate run on every receptor."""
    unit_run("unit")
