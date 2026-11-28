"""Sensitivity runs.

Each case changes one choice of the base run and reports the same four
numbers, so the size of each lever can be read from one table. The cases use
the inner receptors (the property line, the 20 m and 50 m grids, which cover a
square of 1 km, and the discrete receptors), where every reported maximum of
the base run lies, and the full-load generator sources with the boiler. The
first row repeats the base case on that reduced set and must reproduce the
full run.

Cases that need a new model run: generator stack height, the stacks without
the building, the urban option, the sounding station, and the roughness length
given to AERMET. Cases formed from the responses of the base run, which also
carries the engines at 75% load: the load during a test, the test window and
the ARM2 curve. A finished model run is kept and reused. Delete its folder
under ``_work/aermod`` to run it again.

The cases, their parameters and their wording are in
``config/sensitivity.toml``. Writes ``results/sensitivity.csv``, and the
model runs under ``_work/aermod/sens_*`` and ``_work/aermet``.
"""

from __future__ import annotations

import numpy as np

from . import aermod, config, inventory, landcover, met, post, units
from .report import load_text

SETTINGS = config.load("sensitivity")
CASES = SETTINGS["cases"]

# Receptor kinds of the near set, matched by prefix: the property line, the
# innermost grids and every discrete receptor.
NEAR_KINDS = ("boundary",
              *(f"grid {spacing:g} m" for _, spacing in config.site()["receptors"]["grids"][:SETTINGS["receptors"]["near_grids"]]),
              "discrete")
URBAN_POPULATION = CASES["urban"]["population"]
TABLE_URBAN_Z0 = max(landcover.ROUGHNESS[CASES["roughness_table"]["land_use"]])   # m, the table value for built-up land, the same in every season

NOX_LOAD = post.GOVERNING_LOAD["NOx"]                 # %, load of the NOx sources in every case


def near_receptors() -> list[dict]:
    """Boundary, the inner grids and the discrete receptors, in the order of ``aermod.receptors``."""
    return [r for r in aermod.receptors() if r["kind"].startswith(NEAR_KINDS)]


def sources(stack_height: float | None = None, loads: tuple[int, ...] = (NOX_LOAD,)) -> list[dict]:
    """Generator sources at the given loads (%) and the boiler, as in the base unit run."""
    return aermod.unit_sources(stack_height, loads)


def model_run(tag: str, **kwargs) -> None:
    """One unit-rate run on the near receptors, unless its output is already there."""
    if (config.WORK / "aermod" / tag / "hour_flags.npy").exists():       # the last file a run writes
        print(f"sensitivity: {tag}: kept from an earlier run")
        return
    aermod.unit_run(tag, receptor_rows=near_receptors(), **kwargs)


def met_run(tag: str, **kwargs) -> None:
    """One AERMET run, unless its surface file is already there."""
    path = met.work_dir(tag) / f"{tag}.sfc"
    if path.exists() and path.stat().st_size > 0:
        print(f"sensitivity: meteorology {tag}: kept from an earlier run")
        return
    met.run(tag, **kwargs)


def metrics(tag: str, met_tag: str = aermod.MET_TAG, load: int = NOX_LOAD, hours: list[int] | None = None,
            category: str | None = None) -> dict:
    """The four reported numbers of one case, in ug/m3.

    ``load`` (%) is the load of the engine on test, ``hours`` the hour-ending
    test window and ``category`` the ARM2 curve; each defaults to the base
    case. The test bound combines the engines hour by hour before the
    statistic, as the main results do.
    """
    site = config.site()
    category = category or site["baseline"]["station_category_for_arm2"]
    hours = hours or site["scenarios"]["test_window_hours"]
    boiler_id = site["boiler"]["id"]
    numbers = range(1, len(site["generator"]["unit"]) + 1)
    unit = aermod.load_unit(tag)
    clock = post.Clock(unit["dates"], met_tag=met_tag, flags=unit["flags"])
    chi = unit["chi"]

    # NOx rates in g/s: the engine on test, the whole fleet in an emergency, and the boiler in every hour.
    (emergency_load,) = post.EMERGENCY_LOADS["NOx"]
    q_gen = np.float32(inventory.generator_case(load)["rates_g_per_s"]["NOx"])
    q_full = np.float32(inventory.generator_case(emergency_load)["rates_g_per_s"]["NOx"])
    boiler = np.float32(inventory.boiler_case()["rates_g_per_s"]["NOx"]) * np.asarray(chi[boiler_id])

    # Test bound: one engine in the window hours with the boiler, the highest engine kept in
    # each hour and at each receptor, as NOx (Tier 1) and as ARM2 NO2 converted engine by engine.
    mask = clock.window(hours).astype(np.float32)[:, None]
    nox = no2 = None
    for engine in numbers:
        series = boiler + q_gen * np.asarray(chi[aermod.source_id(engine, load)]) * mask
        converted = post.no2_arm2(series, category)
        nox = series if nox is None else np.maximum(nox, series)
        no2 = converted if no2 is None else np.maximum(no2, converted)

    # Emergency bound: every engine at the emergency load with the boiler, in every hour.
    emergency = boiler.copy()
    for engine in numbers:
        emergency += q_full * np.asarray(chi[aermod.source_id(engine, emergency_load)])
    return {"tbound_no2_tier1": float(post.design_value_98(nox, clock)[0].max()),
            "tbound_no2_tier2": float(post.design_value_98(no2, clock)[0].max()),
            "ebound_nox_highest_hour": float(emergency.max()),
            "boiler_no2_tier1": float(post.design_value_98(boiler, clock)[0].max())}


def _clock_text(hours: list[int]) -> str:
    """A window of hour-ending values as clock times: [10, ..., 17] reads "09:00 to 17:00"."""
    return f"{min(hours) - 1:02d}:00 to {max(hours):02d}:00"


def _text(case: str, **values) -> tuple[str, str]:
    """Name and description of one case from ``config/sensitivity.toml``, with its fields filled in."""
    entry = CASES[case]
    return entry["name"].format(**values), entry["description"].format(**values)


def build() -> list[dict]:
    """Run every case and write ``results/sensitivity.csv``.

    Each row holds the four numbers in ug/m3 and their change from the base
    case in %.
    """
    site = config.site()
    base_height = site["generator"]["stack_height_m"]
    raised = base_height + CASES["stack_raised"]["height_increment_m"]
    gep = CASES["stack_gep"]["height_m"]
    test_load = CASES["test_load"]["load_percent"]
    midday = CASES["midday_window"]["window_hours"]
    night = CASES["night_window"]["window_hours"]
    alternate_category = CASES["arm2_alternate"]["category"]
    alternate = site["meteorology"]["upper_air_alternate"]

    # Roughness of the land around the site: the mean of its four seasonal values, rounded as given to AERMET.
    here = landcover.setting(site["site"]["latitude"], site["site"]["longitude"])
    z0_site = round(float(np.mean(list(here["z0_1km"].values()))), CASES["roughness_site"]["z0_digits"])

    # Model runs. The base run carries the test load beside full load, for the cases formed from it.
    met_tag = aermod.MET_TAG
    model_run("sens_base", sources=sources(loads=(NOX_LOAD, test_load)))
    for height in (raised, gep):
        model_run(f"sens_h{height:.0f}", stack_height=height, sources=sources(height))
    model_run("sens_urban", sources=sources(), urban_population=URBAN_POPULATION)
    model_run("sens_nobuilding", sources=sources(), building=False)
    met_run(f"{met_tag}_alt", alternate_upper_air=True)
    model_run("sens_alt", met_tag=f"{met_tag}_alt", sources=sources(), upper_air_id=site["meteorology"]["upper_air_alternate_id"])
    met_run(f"{met_tag}_z0", roughness=z0_site)
    model_run("sens_z0", met_tag=f"{met_tag}_z0", sources=sources())
    met_run(f"{met_tag}_z1", roughness=TABLE_URBAN_Z0)
    model_run("sens_z1", met_tag=f"{met_tag}_z1", sources=sources())

    # One row per case, in the order of the table.
    cases = [
        (*_text("base"), metrics("sens_base")),
        (*_text("stack_raised", height=raised, base_height=base_height), metrics(f"sens_h{raised:.0f}")),
        (*_text("stack_gep", height=gep), metrics(f"sens_h{gep:.0f}")),
        (*_text("no_building"), metrics("sens_nobuilding")),
        (*_text("test_load", load=test_load, base_load=load_text(NOX_LOAD)), metrics("sens_base", load=test_load)),
        (*_text("midday_window", window=_clock_text(midday), base_window=_clock_text(site["scenarios"]["test_window_hours"])),
         metrics("sens_base", hours=midday)),
        (*_text("night_window", window=_clock_text(night)), metrics("sens_base", hours=night)),
        (*_text("arm2_alternate", category=alternate_category, base_category=site["baseline"]["station_category_for_arm2"]),
         metrics("sens_base", category=alternate_category)),
        (*_text("urban", population=URBAN_POPULATION), metrics("sens_urban")),
        (*_text("second_sounding", station=alternate), metrics("sens_alt", met_tag=f"{met_tag}_alt")),
        (*_text("roughness_site", z0=z0_site), metrics("sens_z0", met_tag=f"{met_tag}_z0")),
        (*_text("roughness_table", z0=TABLE_URBAN_Z0), metrics("sens_z1", met_tag=f"{met_tag}_z1")),
    ]
    reference = cases[0][2]
    out = []
    for name, text, m in cases:
        row = {"case": name, "what_changes": text}
        for key, value in m.items():
            row[f"{key}_ug_m3"] = round(value, 2)
            row[f"{key}_change_pct"] = round(units.PERCENT * (value / reference[key] - 1.0), 1)
        out.append(row)
    config.write_csv(config.RESULTS / "sensitivity.csv", out)
    for row in out:
        print(f"sensitivity: {row['case']:<18} T-bound Tier 1 {row['tbound_no2_tier1_ug_m3']:>8} ({row['tbound_no2_tier1_change_pct']:+.1f}%)  "
              f"Tier 2 {row['tbound_no2_tier2_ug_m3']:>7}  E-bound hour {row['ebound_nox_highest_hour_ug_m3']:>8} "
              f"({row['ebound_nox_highest_hour_change_pct']:+.1f}%)  boiler {row['boiler_no2_tier1_ug_m3']:>6}")
    return out
