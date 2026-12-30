"""Screening runs with AERSCREEN.

One generator is screened at each load of the data sheet, as the BC guideline
asks for sources whose emissions, exhaust flow and exhaust temperature change
together (section 3.4.2). The run with the highest result names the governing
load for the refined model.

AERSCREEN is an interactive program. It is driven here by a file of answers in
the order of its prompts, and it writes its own restart file, which is kept
with the output so that a run can be repeated by hand.

Reads the unit, building, property line and screening meteorology from
``config/site.toml``, the answers that are method choices from
``config/screening.toml``, the release parameters from the inventory and the
surface table ``met/surface_characteristics.csv``. Runs in
``_work/aerscreen/<case>``, keeps the output, restart file and answers in
``models/aerscreen/<case>`` and writes ``results/screening_by_load.csv``. A
finished run with the same answers, programs and code is used again (see
``runs``).
"""

from __future__ import annotations

import logging
import math
import os
import re
import shutil

from . import config, inventory, runs

LOG = logging.getLogger(__name__)
CODE = runs.code_version(__file__)
_NUMBER = r"([-+]?(?:\d+\.?\d*|\.\d+)(?:E[-+]?\d+)?)"           # 1354. or 0.2700E+05 or 0.8415E-02, as the program prints them


def _distance_to_boundary(xy: list[float]) -> float:
    """Shortest distance (m) from a point inside the property to its boundary."""
    corners = config.site()["boundary"]["corners_m"]
    best = float("inf")
    # Distance to each edge of the closed polygon: the foot of the perpendicular,
    # held between the two corners of the edge.
    for (x1, y1), (x2, y2) in zip(corners, corners[1:] + corners[:1]):
        dx, dy = x2 - x1, y2 - y1
        t = max(0.0, min(1.0, ((xy[0] - x1) * dx + (xy[1] - y1) * dy) / (dx * dx + dy * dy)))
        best = min(best, math.hypot(xy[0] - (x1 + t * dx), xy[1] - (y1 + t * dy)))
    return best


def building_geometry(xy: list[float]) -> dict:
    """The single-building description AERSCREEN asks for, from the site plan.

    Lengths in m, angles in degrees from true north. The stack direction and
    distance are measured from the building centre to the stack at ``xy``. The
    building is the one that ``screening.building`` names.
    """
    site = config.site()
    bld = next(b for b in site["building"] if b["id"] == site["screening"]["building"])
    xs = [c[0] for c in bld["corners_m"]]
    ys = [c[1] for c in bld["corners_m"]]
    width, depth = max(xs) - min(xs), max(ys) - min(ys)
    centre = ((max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2)
    dx, dy = xy[0] - centre[0], xy[1] - centre[1]
    return {
        "height": bld["height_m"],
        "max_dim": max(width, depth),
        "min_dim": min(width, depth),
        "orientation": 90.0 if width >= depth else 0.0,   # long side east-west or north-south
        "stack_direction": (math.degrees(math.atan2(dx, dy)) + 360.0) % 360.0,
        "stack_distance": math.hypot(dx, dy),
    }


def surface_values() -> dict:
    """Annual albedo, Bowen ratio and roughness (m) from the AERMET surface table.

    Albedo is the arithmetic mean of every season and sector, the Bowen ratio
    and roughness the geometric means, each rounded as it is entered at the prompt.
    """
    rows = config.read_csv(config.MET / "surface_characteristics.csv")
    bowen_column = f"bowen_{config.load('landcover')['method']['moisture']}"
    digits = config.load("screening")["meteorology"]["surface_digits"]
    albedo = sum(float(r["albedo"]) for r in rows) / len(rows)
    bowen = math.exp(sum(math.log(float(r[bowen_column])) for r in rows) / len(rows))
    rough = math.exp(sum(math.log(float(r["roughness_m"])) for r in rows) / len(rows))
    return {"albedo": round(albedo, digits["albedo"]), "bowen": round(bowen, digits["bowen"]),
            "roughness": round(rough, digits["roughness"])}


def answers(title: str, rate: float, case: dict, xy: list[float], screening: dict) -> str:
    """The prompt answers for one point source with one building, flat terrain.

    ``rate`` is in g/s, ``case`` holds the release parameters of one load and
    ``screening`` the case's screening meteorology from site.toml. An empty
    answer takes the program's default.
    """
    site, settings = config.site(), config.load("screening")
    if site["site"]["terrain"] != "flat":
        raise ValueError("the AERSCREEN answers are written for flat terrain. Terrain heights need their own prompts")
    # Other answers to these prompts open further prompts (in-stack ratio and ozone for NO2 options,
    # population for urban, seasonal tables for other surface options), which are not written here.
    supported = {("source", "rural_urban"): "R", ("source", "no2_option"): "1", ("building", "downwash"): "Y",
                 ("meteorology", "surface_option"): "1", ("fumigation", "inversion_breakup"): "N", ("fumigation", "shoreline"): "N"}
    for (table, key), answer in supported.items():
        if settings[table][key] != answer:
            raise ValueError(f"screening.toml [{table}] {key} = {settings[table][key]!r}: only {answer!r} is written out here")
    if site["receptors"]["flagpole_m"] != 0.0:
        raise ValueError("the AERSCREEN and AERMOD inputs here use ground-level receptors, so receptors.flagpole_m must be 0")
    geo = building_geometry(xy)
    surf = surface_values()
    digits = settings["meteorology"]["surface_digits"]
    source, met, fumigation = settings["source"], settings["meteorology"], settings["fumigation"]
    lines = [
        # Source: title, metric units, point source, then rate (g/s), height (m),
        # diameter (m), temperature (K), velocity option 1 (exit velocity in m/s)
        # and the velocity.
        title, "M", "P",
        f"{rate:.6f}", f"{case['height_m']:.2f}", f"{case['diameter_m']:.3f}", f"{case['temperature_k']:.2f}",
        "1", f"{case['velocity_m_per_s']:.3f}",
        source["rural_urban"],
        f"{_distance_to_boundary(xy):.1f}",          # minimum distance to ambient air, m
        source["no2_option"],
        # Building: downwash on, no BPIPPRM file of its own, then height,
        # longest and shortest side (m), orientation of the long side, and the
        # stack's direction and distance from the building centre.
        settings["building"]["downwash"], "N",
        f"{geo['height']:.2f}", f"{geo['max_dim']:.2f}", f"{geo['min_dim']:.2f}",
        f"{geo['orientation']:.1f}", f"{geo['stack_direction']:.1f}", f"{geo['stack_distance']:.2f}",
        # Receptors: no terrain heights (flat site), probe distance (m), no
        # discrete receptors, no flagpole receptors, source elevation left at
        # the default of 0 m.
        "N", f"{_probe_distance()}", "N", "N", "",
        # MAKEMET: temperature range (K), lowest wind speed (m/s), anemometer
        # height (m), then the surface option and its three values.
        f"{screening['min_temperature_k']:.2f}", f"{screening['max_temperature_k']:.2f}",
        f"{screening['min_wind_speed_m_per_s']:.1f}", f"{site['meteorology']['anemometer_height_m']:.1f}",
        met["surface_option"], f"{surf['albedo']:.{digits['albedo']}f}", f"{surf['bowen']:.{digits['bowen']}f}",
        f"{surf['roughness']:.{digits['roughness']}f}",
        met["adjust_ustar"],
        # Fumigation, then debug off, default output name, and start the run.
        fumigation["inversion_breakup"], fumigation["shoreline"], "", "", "",
    ]
    return "\n".join(lines) + "\n\n\n"


def _numbers(count: int) -> str:
    """A pattern for numbers side by side on one line, each a group of its own."""
    return " +".join([_NUMBER] * count)


def _read(pattern: str, text: str, what: str) -> list[float]:
    """The numbers that a pattern takes from AERSCREEN.OUT, or an error that names the part they should come from."""
    found = re.search(pattern, text)
    numbers = [float(number) for number in found.groups()] if found else []
    if not numbers or not all(map(math.isfinite, numbers)):
        raise runs.RunError(f"AERSCREEN.OUT lacks part of its summary, {what}")
    return numbers


def parse(text: str) -> dict:
    """Maximum one-hour result, its place and its meteorology from AERSCREEN.OUT.

    Concentrations in ug/m3, distance in m, the flow direction in degrees.
    The 24-hour and annual values are AERSCREEN's scaled one-hour result. A
    part that is missing, or a value that is no number, raises ``RunError``.
    Each pattern takes a whole row, so that a value left out does not move
    the next one into its place.
    """
    # Summary table, flat-terrain row: 1-hour, 3-hour, 8-hour, 24-hour and
    # annual values, then the distance and direction of the maximum.
    peak, _, _, daily, annual, distance, direction = _read(
        rf"FLAT TERRAIN +{_numbers(5)} *\n\s*DISTANCE FROM SOURCE +{_numbers(1)} meters directed toward +(\d+) degrees", text,
        "the maximum on flat terrain with its place")
    boundary = _read(rf"AMBIENT BOUNDARY +{_numbers(5)} *\n", text, "the value at the ambient boundary")[0]
    # The meteorology of the overall maximum is read with its title, the date and the rows under REF WS and REF TA.
    # The block after it has the same headers and holds the hour of the ambient boundary, so no line may be missing here
    # and the title of that block has to follow.
    heat_flux, ustar, _, _, convective, mechanical, length, _, _, _, wind, _, ambient, _ = _read(
        r"OVERALL MAXIMUM IMPACT *\n[ -]+\n\s*YR MO DY JDY HR *\n[ -]+\n(?: +\d+){5} *\n"
        rf"\s*H0 .*REF WS *\n[ -]+\n *{_numbers(11)} *\n"
        rf"\s*HT +REF TA +HT *\n[ -]+\n *{_numbers(3)} *\n(?s:.*)PREDICT AMBIENT BOUNDARY IMPACT", text, "the meteorology of the overall maximum")
    return {"max_1h": peak, "scaled_24h": daily, "scaled_annual": annual, "distance_m": distance, "flow_direction_deg": int(direction),
            "boundary_1h": boundary, "heat_flux_w_m2": heat_flux, "ustar_m_s": ustar, "mixing_height_m": max(convective, mechanical),
            "monin_obukhov_m": length, "wind_speed_m_s": wind, "ambient_k": ambient}


def _probe_distance() -> int:
    """The longest distance screened, in whole m as AERSCREEN is given it: the half-width of the outermost receptor grid."""
    return round(max(half for half, _ in config.site()["receptors"]["grids"]))


def _check_output(work) -> runs.Facts:
    """Stop unless AERSCREEN reported success and its table of maxima reaches the longest distance."""
    runs.check_success(work, "aerscreen", console="transcript.txt")
    text = (work / "AERSCREEN.OUT").read_text(encoding="ascii", errors="replace")
    table = text.partition("AERSCREEN AUTOMATED DISTANCES")[2].partition("MAXIMUM IMPACT SUMMARY")[0]
    # Distance and concentration, two pairs to a line, with concentrations such as 1354. or 0.2700E+05.
    pairs = re.findall(r"(\d+\.\d\d)\s+(\d[\d.]*(?:E[+-]?\d+)?)", table)
    if not pairs or max(float(d) for d, _ in pairs) < _probe_distance():
        raise runs.RunError(f"the distances in {work / 'AERSCREEN.OUT'} do not reach {_probe_distance()} m")
    # The last line gives the distance and direction of the value at the ambient boundary.
    if not re.search(r"AMBIENT BOUNDARY.*directed toward\s+\d+ degrees\s*$", text, re.DOTALL):
        raise runs.RunError(f"{work / 'AERSCREEN.OUT'} is cut short")
    kept = work / "aerscreen.inp"
    if not kept.is_file() or not kept.stat().st_size:
        raise runs.RunError(f"AERSCREEN left no {kept.name} in {work}")
    try:
        parse(text)
    except runs.RunError as error:
        raise runs.RunError(f"{error}. See {work}") from None
    return {"outcome": "completed", "distances": len(pairs)}


def run_case(tag: str, title: str, rate: float, case: dict, xy: list[float]) -> dict:
    """Run AERSCREEN once in its own folder, or use its finished run, and return the parsed result."""
    screening = config.site()["screening"]
    work = config.WORK / "aerscreen" / tag
    # AERSCREEN calls MAKEMET, BPIPPRM and AERMOD itself, so each run folder
    # holds its own copy of the four programs.
    programs = {"aerscreen.exe": config.TOOLS / "aerscreen" / "AERSCREEN.exe",
                "makemet.exe": config.TOOLS / "aerscreen" / "MAKEMET.exe",
                "aermod.exe": config.TOOLS / "aermod" / "aermod.exe",
                "bpipprm.exe": config.TOOLS / "bpip" / "Bpipprm.exe"}
    with runs.open_run(work, programs=list(programs.values()), code=CODE, verify=_check_output) as r:
        (r.folder / "answers.txt").write_text(answers(title, rate, case, xy, screening), encoding="ascii")
        if not r.reuse():
            for name, source in programs.items():
                shutil.copyfile(source, r.folder / name)
            env = dict(os.environ)
            env["PATH"] = str(r.folder) + os.pathsep + env.get("PATH", "")   # AERSCREEN starts its helpers by name
            env.pop("NoDefaultCurrentDirectoryInExePath", None)          # lets Windows find them in the run folder
            r.launch([r.folder / "aerscreen.exe"], config.load("screening")["run"]["timeout_s"], console="transcript.txt",
                     answers="answers.txt", env=env)
            if r.wait():
                raise runs.RunError(f"AERSCREEN ended with exit code {r.exit_code}. See transcript.txt")
    result = parse((work / "AERSCREEN.OUT").read_text(encoding="ascii", errors="replace"))
    keep = config.MODELS / "aerscreen" / tag
    keep.mkdir(parents=True, exist_ok=True)
    for name in ["AERSCREEN.OUT", "aerscreen.inp", "answers.txt"]:
        config.keep_copy(work / name, keep / name)
    return result


def build() -> list[dict]:
    """Screen one generator at every load and write the summary table.

    Returns the rows of ``results/screening_by_load.csv``.
    """
    site = config.site()
    unit = next(u for u in site["generator"]["unit"] if u["id"] == site["screening"]["unit"])
    pollutant = config.load("screening")["source"]["pollutant"]
    key = pollutant.lower()                                   # column names, e.g. max_1h_nox_ug_m3
    rows = []
    for load in site["generator"]["loads_percent"]:
        case = inventory.generator_case(load)
        rate = case["rates_g_per_s"][pollutant]
        title = f"{site['project']['name']} {unit['id']} screening, {load}% load, {pollutant}"
        result = run_case(f"gen_load_{load:03d}", title, rate, case, unit["xy_m"])
        rows.append({
            "load_percent": load, f"{key}_g_per_s": round(rate, 4),
            "exit_velocity_m_s": round(case["velocity_m_per_s"], 2), "exit_temperature_k": round(case["temperature_k"], 1),
            f"max_1h_{key}_ug_m3": result["max_1h"], "per_unit_rate_ug_m3_per_g_s": round(result["max_1h"] / rate, 1),
            "distance_m": result["distance_m"], "flow_direction_deg": result["flow_direction_deg"],
            f"boundary_1h_{key}_ug_m3": result["boundary_1h"],
            "wind_speed_m_s": result["wind_speed_m_s"], "monin_obukhov_m": result["monin_obukhov_m"],
            "mixing_height_m": result["mixing_height_m"], "ambient_k": result["ambient_k"],
        })
        LOG.info("aerscreen: %3d%% load, %s %.3f g/s -> maximum 1-hour %.0f ug/m3 at %.0f m (wind %s m/s, L %s m)",
                 load, pollutant, rate, result["max_1h"], result["distance_m"], result["wind_speed_m_s"], result["monin_obukhov_m"])
    config.write_csv(config.RESULTS / "screening_by_load.csv", rows)
    governing = max(rows, key=lambda r: r[f"max_1h_{key}_ug_m3"])
    LOG.info("aerscreen: governing load %s%%", governing["load_percent"])
    return rows
