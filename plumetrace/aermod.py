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
hourly responses per source, the receptor list and the calm and missing
hours), and for the base run also ``models/aermod/unit`` and
``results/receptors.csv``.
"""

from __future__ import annotations

import shutil
import struct
import subprocess

import numpy as np

from . import bpip, config, inventory

SETTINGS = config.load("aermod")
REFINED_LOADS = SETTINGS["loads"]["refined_percent"]          # %, load cases carried by the unit run
UNIT_POLLUTANT = SETTINGS["run"]["unit_pollutant"]
UNIT_AVERAGING = SETTINGS["run"]["unit_averaging"]
EDGE_TOLERANCE_M = SETTINGS["receptors"]["edge_tolerance_m"]
MET_TAG = config.load("meteorology")["run"]["tag"]            # file stem of the base AERMET run

# AERMOD writes dates as YYMMDDHH. The century is taken from the first model
# year, which assumes that the period does not cross a century.
CENTURY = min(config.site()["meteorology"]["years"]) // 100 * 100


def source_id(number: int, load: int) -> str:
    """AERMOD source id of generator ``number`` (1-based position in the unit list) at ``load`` %."""
    return SETTINGS["sources"]["id_format"].format(number=number, load=load)


# ---------------------------------------------------------------------- receptors

def _inside(x: float, y: float, corners: list[list[float]]) -> bool:
    """True when a point lies strictly inside a polygon (ray casting)."""
    inside = False
    n = len(corners)
    for i in range(n):
        x1, y1 = corners[i]
        x2, y2 = corners[(i + 1) % n]
        # Count crossings of a ray from the point towards +x; an odd count is inside.
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def _on_edge(x: float, y: float, corners: list[list[float]], tolerance: float = EDGE_TOLERANCE_M) -> bool:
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
                if _inside(x, y, boundary) or _on_edge(x, y, boundary):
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

    Generator cases come first, load by load (``REFINED_LOADS`` unless
    ``loads`` is given) and unit by unit, then the boiler. ``stack_height``
    in metres replaces the generator stack height of every case. Temperatures
    are in K, exit velocities in m/s, diameters in m.
    """
    site = config.site()
    out = []
    for load in (REFINED_LOADS if loads is None else loads):
        case = inventory.generator_case(load)
        for number, unit in enumerate(site["generator"]["unit"], start=1):
            out.append({"id": source_id(number, load), "stack": unit["id"], "unit": unit["id"], "load": load,
                        "xy": unit["xy_m"], "height": stack_height or case["height_m"],
                        "temperature": case["temperature_k"], "velocity": case["velocity_m_per_s"],
                        "diameter": case["diameter_m"]})
    b = inventory.boiler_case()
    boiler_id = site["boiler"]["id"]
    # The boiler has one firing case; its "load" of 100 marks full firing.
    out.append({"id": boiler_id, "stack": boiler_id, "unit": boiler_id, "load": 100, "xy": site["boiler"]["xy_m"],
                "height": b["height_m"], "temperature": b["temperature_k"], "velocity": b["velocity_m_per_s"],
                "diameter": b["diameter_m"]})
    return out


# ------------------------------------------------------------------------- inputs

def write_input(path, title: str, sources: list[dict], rates: dict[str, float], downwash: dict,
                groups: dict[str, list[str]], pollutant: str = UNIT_POLLUTANT, averaging: str = UNIT_AVERAGING,
                post_groups: list[str] | None = None, hour_factors: dict[str, list[float]] | None = None,
                tables: list[str] | None = None, met_tag: str = MET_TAG, extra_co: list[str] | None = None,
                receptor_rows: list[dict] | None = None, upper_air_id: str | None = None,
                urban_population: int | None = None, olm: dict | None = None) -> None:
    """Write one AERMOD input file, with CRLF line ends.

    ``rates`` gives the emission rate of each source id in g/s. ``downwash``
    is the BPIPPRM output, or None to model the stacks without the building.
    ``groups`` maps source group names to their members ("ALL" for every
    source). ``hour_factors`` gives 24 hour-of-day factors per source id
    (EMISFACT HROFDY, hour-ending 1 to 24). ``urban_population`` turns the
    urban option on for every source. ``olm`` turns on the ozone-limiting
    method with one combined plume: a dictionary with the hourly ozone file
    (``file``, in ug/m3), the in-stack ratio of each source (``ratios``) and,
    optionally, ``no_ozone_floor`` to turn off the minimum ozone AERMOD
    applies in stable hours.
    """
    site = config.site()
    met = site["meteorology"]
    run = SETTINGS["run"]
    elevation = SETTINGS["elevations"]["datum_elevation_m"]
    hill = SETTINGS["elevations"]["hill_height_m"]
    if config.site()["receptors"]["flagpole_m"] != 0.0:          # DISCCART lines here carry no flagpole height
        raise ValueError("the AERMOD input here uses ground-level receptors; receptors.flagpole_m must be 0")

    # Control pathway: titles, options, averaging period and pollutant.
    lines = [
        "CO STARTING",
        f"   TITLEONE  {title}",
        f"   TITLETWO  {run['title_two']}",
        f"   MODELOPT  {run['modelopt']}" + (" OLM" if olm else "") + (" NOMINO3" if olm and olm.get("no_ozone_floor") else ""),
        f"   AVERTIME  {averaging}",
        f"   POLLUTID  {pollutant}",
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
        if downwash is not None:                      # None models the stacks without the building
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
        lines.append(f"   DISCCART  {r['x']:10.2f} {r['y']:10.2f} {elevation:.1f} {hill:.1f}")   # x, y, elevation, hill height; no flagpole field
    # Meteorology pathway. SURFDATA carries the WBAN half of the USAF-WBAN
    # identifier, UAIRDATA the WMO number of the sounding station, both with the
    # first year; PROFBASE is the elevation of the surface station.
    lines += ["RE FINISHED", "", "ME STARTING",
              f"   SURFFILE  {met_tag}.sfc",
              f"   PROFFILE  {met_tag}.pfl",
              f"   SURFDATA  {met['surface_usaf_wban'].split('-')[1]} {min(met['years'])}",
              f"   UAIRDATA  {int(upper_air_id or met['upper_air_id'])} {min(met['years'])}",
              f"   PROFBASE  {met['surface_elevation_m']:.1f} METERS",
              "ME FINISHED", "", "OU STARTING"]

    # Output pathway: the highest value table by default, one unformatted
    # POSTFILE of hourly values per requested group, and the summary.
    lines += tables or ["   RECTABLE  1 FIRST"]
    for group in post_groups or []:
        lines.append(f"   POSTFILE  1 {group} UNFORM post_{group}.bin")
    lines += ["   SUMMFILE  summary.txt", "OU FINISHED", ""]
    path.write_text("\n".join(lines), encoding="ascii", newline="\r\n")


def run(work, name: str = "aermod") -> str:
    """Run AERMOD in a folder and stop if it did not finish; returns a status line."""
    exe = config.TOOLS / "aermod" / "aermod.exe"
    with (work / "run.log").open("w") as log:
        subprocess.run([str(exe), f"{name}.inp", f"{name}.out"], cwd=work, stdout=log, stderr=subprocess.STDOUT, check=False)
    # AERMOD's exit code is not a reliable sign of success; its listing is.
    text = (work / f"{name}.out").read_text(encoding="ascii", errors="replace")
    if "AERMOD Finishes Successfully" not in text:
        raise RuntimeError(f"AERMOD did not finish successfully in {work}")
    return "AERMOD finished successfully"


def stage_met(work, met_tag: str = MET_TAG) -> None:
    """Copy the AERMET surface and profile files beside the input file."""
    source = config.WORK / "aermet" / met_tag
    for ext in ("sfc", "pfl"):
        shutil.copyfile(source / f"{met_tag}.{ext}", work / f"{met_tag}.{ext}")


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
    return np.array(data["date"]), np.asarray(data["conc"], dtype=np.float32)


def hour_flags(errors_path, dates: np.ndarray) -> np.ndarray:
    """Calm and missing hours as AERMOD itself lists them, aligned with the model hours.

    Returns a boolean array of shape (2, hours): row 0 calm, row 1 missing.
    """
    stamp = {int(d) + CENTURY * 1000000: i for i, d in enumerate(dates)}   # YYMMDDHH to YYYYMMDDHH
    flags = np.zeros((2, len(dates)), dtype=bool)
    for line in errors_path.read_text(encoding="ascii", errors="replace").splitlines():
        parts = line.split()
        # Message I440 marks a calm hour and I460 a missing hour; the last field is YYYYMMDDHH.
        if len(parts) > 3 and parts[1] in ("I440", "I460"):
            flags[0 if parts[1] == "I440" else 1, stamp[int(parts[-1])]] = True
    return flags


def unit_run(tag: str = "unit", met_tag: str = MET_TAG, stack_height: float | None = None,
             sources: list[dict] | None = None, receptor_rows: list[dict] | None = None,
             upper_air_id: str | None = None, urban_population: int | None = None, building: bool = True) -> None:
    """Run the unit-rate case and store one array of hourly responses per source.

    The arrays are in ug/m3 per g/s, of shape (hours, receptors), saved as
    ``chi_<source id>.npy`` under ``_work/aermod/<tag>``. The other arguments
    are those of the sensitivity cases; the defaults give the base run.
    """
    site = config.site()
    work = config.WORK / "aermod" / tag
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)

    # A stack height other than the base one needs its own BPIPPRM run; the boiler keeps its height.
    heights = {s["id"]: stack_height for s in bpip.stacks() if s["id"] != site["boiler"]["id"]} if stack_height else None
    downwash = bpip.run(tag if stack_height else "base", heights) if building else None
    sources = sources or unit_sources(stack_height)
    rows = receptor_rows or receptors()
    stage_met(work, met_tag)
    rate = SETTINGS["run"]["unit_rate_g_per_s"]
    write_input(work / "aermod.inp", f"{site['project']['name']} unit-rate responses ({tag})", sources,
                {s["id"]: rate for s in sources}, downwash, {s["id"]: [s["id"]] for s in sources},
                post_groups=[s["id"] for s in sources], met_tag=met_tag, receptor_rows=rows,
                upper_air_id=upper_air_id, urban_population=urban_population)
    print(f"aermod: {tag}: {len(sources)} sources, {len(rows)} receptors: {run(work)}")

    # One POSTFILE per source group, each converted to an array and removed.
    # Every group must hold the same hours.
    dates = None
    for s in sources:
        d, conc = read_postfile(work / f"post_{s['id']}.bin", len(rows))
        if dates is None:
            dates = d
            np.save(work / "dates.npy", dates)
        elif not np.array_equal(d, dates):
            raise ValueError("POSTFILE dates differ between source groups")
        np.save(work / f"chi_{s['id']}.npy", conc / np.float32(rate))     # concentration per 1 g/s
        (work / f"post_{s['id']}.bin").unlink()
    config.write_csv(work / "receptors.csv", [{"index": r["index"], "kind": r["kind"], "x_m": r["x"], "y_m": r["y"]} for r in rows])
    np.save(work / "hour_flags.npy", hour_flags(work / "errors.out", dates))

    # The base run keeps its input file and summary under models/ and its receptors under results/.
    if tag == "unit":
        keep = config.MODELS / "aermod" / "unit"
        keep.mkdir(parents=True, exist_ok=True)
        config.keep_copy(work / "aermod.inp", keep / "aermod.inp")
        config.keep_copy(work / "summary.txt", keep / "summary.txt")
        config.write_csv(config.RESULTS / "receptors.csv",
                         [{"index": r["index"], "kind": r["kind"], "x_m": r["x"], "y_m": r["y"]} for r in rows])


def load_unit(tag: str = "unit") -> dict:
    """Dates, receptors, unit responses (memory-mapped, by source id) and hour flags of a finished unit run."""
    work = config.WORK / "aermod" / tag
    rows = config.read_csv(work / "receptors.csv")
    chi = {p.stem[4:]: np.load(p, mmap_mode="r") for p in sorted(work.glob("chi_*.npy"))}   # stem "chi_<id>"
    return {"dates": np.load(work / "dates.npy"), "receptors": rows, "chi": chi,
            "flags": np.load(work / "hour_flags.npy")}


def build() -> None:
    """The ``aermod`` step: the base unit-rate run on every receptor."""
    unit_run("unit")
