"""Building downwash inputs from BPIPPRM.

The program projects the buildings onto each of 36 wind directions and writes,
for every stack, the height, width, length and offsets that the PRIME downwash
algorithm needs. The input is written from the case definition, so the building
corners and stack positions cannot drift apart from the site plan.

Reads the buildings, the stacks and the base elevation from
``config/site.toml``. Runs in ``_work/bpip/<tag>`` and keeps the input, output
and summary of the base case in ``models/bpip``. A finished run with the same
input, program and code is used again (see ``runs``).
"""

from __future__ import annotations

import logging

from . import config, inventory, runs

LOG = logging.getLogger(__name__)
CODE = runs.code_version(__file__)

# AERMOD SO keywords of the direction-specific building dimensions, as BPIPPRM writes them.
KEYWORDS = ["BUILDHGT", "BUILDWID", "BUILDLEN", "XBADJ", "YBADJ"]

N_DIRECTIONS = 36     # BPIPPRM's wind directions, every 10 degrees from 10 to 360

_NUMBER_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
                 "eleven", "twelve"]


def _count(n: int, noun: str) -> str:
    """A count in words for a title, e.g. ``five stacks``. Digits above twelve."""
    word = _NUMBER_WORDS[n] if n < len(_NUMBER_WORDS) else str(n)
    return f"{word} {noun}" if n == 1 else f"{word} {noun}s"


def stacks() -> list[dict]:
    """Every point source of the case with its position (m) and release height (m)."""
    site = config.site()
    out = [{"id": u["id"], "xy": u["xy_m"], "height": site["generator"]["stack_height_m"]}
           for u in site["generator"]["unit"]]
    if inventory.has_boiler():
        b = site["boiler"]
        out.append({"id": b["id"], "xy": b["xy_m"], "height": b["stack_height_m"]})
    return out


def write_input(path, stack_heights: dict[str, float] | None = None) -> None:
    """Write the BPIPPRM input file. ``stack_heights`` overrides release heights (m) by stack id.

    Buildings and stacks stand on the site's base elevation, so BPIPPRM sees no
    difference in base elevation between them.
    """
    site = config.site()
    buildings = site["building"]                   # each of one tier
    base = site["site"]["base_elevation_m"]
    all_stacks = stacks()
    title = f"{site['project']['name']}: {_count(len(buildings), 'building')}, {_count(len(all_stacks), 'stack')}"
    lines = [
        f"'{title}'",
        "'P'",                     # prepare downwash data for the PRIME algorithm
        "'METERS' 1.00",           # input units and their factor to metres
        "'UTMN' 0.00",             # local x-y coordinates with y to true north. Plant north rotated 0 degrees
        str(len(buildings)),
    ]
    # Each building: name, number of tiers and base elevation (m). Then, for its
    # tier, the corner count and height (m), and the corners (m).
    for bld in buildings:
        lines.append(f"'{bld['id']}' 1 {base:.2f}")
        lines.append(f"{len(bld['corners_m'])} {bld['height_m']:.2f}")
        lines += [f"{x:.2f} {y:.2f}" for x, y in bld["corners_m"]]
    # Stacks: name, base elevation, height, x and y (m).
    lines.append(str(len(all_stacks)))
    for s in all_stacks:
        height = (stack_heights or {}).get(s["id"], s["height"])
        lines.append(f"'{s['id']}' {base:.2f} {height:.2f} {s['xy'][0]:.2f} {s['xy'][1]:.2f}")
    path.write_text("\n".join(lines) + "\n", encoding="ascii", newline="\r\n")


def parse_output(path) -> dict[str, dict[str, list[float]]]:
    """Downwash values (m) by stack and keyword, 36 directions each, from the BPIPPRM output.

    Values are in the order of the wind directions, 10 to 360 degrees.
    """
    table: dict[str, dict[str, list[float]]] = {}
    # Lines such as "SO BUILDHGT GEN1 10.00 10.00 ..." carry six directions each.
    for line in path.read_text(encoding="ascii", errors="replace").splitlines():
        parts = line.split()
        if len(parts) > 3 and parts[0] == "SO" and parts[1] in KEYWORDS:
            table.setdefault(parts[2], {}).setdefault(parts[1], []).extend(float(v) for v in parts[3:])
    for stack, block in table.items():
        for keyword in KEYWORDS:
            if len(block.get(keyword, [])) != N_DIRECTIONS:
                raise ValueError(f"BPIPPRM output for {stack} {keyword} holds {len(block.get(keyword, []))} values, "
                                 f"not {N_DIRECTIONS}")
    return table


def _check_output(work) -> runs.Facts:
    """Stop unless the output holds every stack of the case in all directions.

    BPIPPRM reports no success of its own, so its exit code is checked when it ends and its tables here.
    """
    bad = runs.failure_marks(work)
    if bad:
        raise runs.RunError(f'BPIPPRM reported "{bad[0]}" in {work}')
    wanted = {s["id"] for s in stacks()}
    found = set(parse_output(work / "bpip.out"))
    if found != wanted:
        raise runs.RunError(f"{work / 'bpip.out'} holds the stacks {sorted(found)}, not {sorted(wanted)}")
    if not (work / "bpip.sum").stat().st_size:
        raise runs.RunError(f"{work / 'bpip.sum'} is empty")
    return {"outcome": "completed", "stacks": len(found), "directions": N_DIRECTIONS}


def run(tag: str = "base", stack_heights: dict[str, float] | None = None, keep: bool = False) -> dict:
    """Run BPIPPRM for the case and return the parsed downwash table.

    ``tag`` names the work folder of one stack-height case. ``keep`` copies the
    input and output of the base case to ``models/bpip``. Only the ``bpip``
    step does that, since the output carries the date of its run.
    """
    exe = config.TOOLS / "bpip" / "Bpipprm.exe"
    work = config.WORK / "bpip" / tag
    with runs.open_run(work, programs=[exe], code=CODE, verify=_check_output) as r:
        write_input(r.folder / "bpip.inp", stack_heights)
        if not r.reuse():
            r.launch([exe, "bpip.inp", "bpip.out", "bpip.sum"], config.load("runs")["limits_s"]["bpip"])
            if r.wait():
                raise runs.RunError(f"BPIPPRM ended with exit code {r.exit_code}. See run.log")
    table = parse_output(work / "bpip.out")
    if keep and tag == "base":
        kept = config.MODELS / "bpip"
        kept.mkdir(parents=True, exist_ok=True)
        for name in ["bpip.inp", "bpip.out", "bpip.sum"]:
            config.keep_copy(work / name, kept / name)
    return table


def aermod_lines(table: dict, stack_id: str, source_id: str) -> list[str]:
    """Downwash keyword lines for one model source, taken from one stack of the table.

    ``stack_id`` names the BPIPPRM stack and ``source_id`` the AERMOD source
    that takes its values. Each line holds six directions.
    """
    lines = []
    for keyword in KEYWORDS:
        values = table[stack_id][keyword]
        for start in range(0, N_DIRECTIONS, 6):
            chunk = " ".join(f"{v:8.2f}" for v in values[start:start + 6])
            lines.append(f"   {keyword:<8} {source_id:<8} {chunk}")
    return lines


def build() -> None:
    """Run BPIPPRM for the base case, keep its files and report the building dimensions each stack sees."""
    table = run(keep=True)
    for stack, block in table.items():
        LOG.info("bpip: %s: building height %.1f m, projected width %.1f to %.1f m", stack,
                 max(block["BUILDHGT"]), min(block["BUILDWID"]), max(block["BUILDWID"]))
