"""Sensitivity runs.

Each case changes one choice of the base run and reports the same four
numbers, so the size of each lever can be read from one table. The cases use
the inner receptors (the property line, the 20 m and 50 m grids, which cover a
square of 1 km, and the discrete receptors), where every reported maximum of
the base run lies, and the generators at their governing load with the boiler.
The first row repeats the base case on that reduced set and must reproduce the
full run.

Cases that need a new model run: generator stack height, the stacks without
the building, the urban option, the sounding station, and the roughness length
given to AERMET. Cases formed from the responses of the base run, which also
carries the engines at the alternate test load: the load during a test, the
test window and the ARM2 curve. A finished model run is used again as long as
its inputs, the program and the code are the same (see ``runs``).

The cases, their parameters and their wording are in
``config/sensitivity.toml``. Writes ``results/sensitivity.csv``, and the
model runs under ``_work/aermod/sens_*`` and ``_work/aermet``.
"""

from __future__ import annotations

import logging

import numpy as np

from . import aermod, config, inventory, landcover, met, post, units
from .schema import ConfigError, case_fields, repeated_names

LOG = logging.getLogger(__name__)


def cases() -> dict[str, dict]:
    """The cases of ``config/sensitivity.toml`` by name."""
    return config.load("sensitivity")["cases"]


def base_load() -> int:
    """Load (%) of the NOx sources in every case that does not change it."""
    return post.governing_load()["NOx"]


def near_kinds() -> tuple[str, ...]:
    """Receptor kinds of the near set, matched by prefix: the property line, the innermost grids and every discrete receptor."""
    grids = config.site()["receptors"]["grids"][:config.load("sensitivity")["receptors"]["near_grids"]]
    return ("boundary", *(f"grid {spacing:g} m" for _, spacing in grids), "discrete")


def near_receptors() -> list[dict]:
    """Boundary, the inner grids and the discrete receptors, in the order of ``aermod.receptors``."""
    kinds = near_kinds()
    return [r for r in aermod.receptors() if r["kind"].startswith(kinds)]


def sources(stack_height: float | None = None, loads: tuple[int, ...] | None = None) -> list[dict]:
    """Generator sources at the given loads (%), by default the base load, and the boiler, as in the base unit run."""
    return aermod.unit_sources(stack_height, (base_load(),) if loads is None else loads)


def model_run(tag: str, **kwargs) -> None:
    """One unit-rate run on the near receptors, or its finished run when nothing has changed."""
    aermod.unit_run(tag, receptor_rows=near_receptors(), **kwargs)


def base_run() -> None:
    """The base run. It carries the alternate test load beside the governing one, for the cases formed from it."""
    model_run("sens_base", sources=sources(loads=(base_load(), cases()["test_load"]["load_percent"])))


def metrics(tag: str, met_tag: str | None = None, load: int | None = None, hours: list[int] | None = None,
            category: str | None = None) -> dict:
    """The four reported numbers of one case, in ug/m3.

    ``load`` (%) is the load of the engine on test, ``hours`` the hour-ending
    test window and ``category`` the ARM2 curve. Each defaults to the base
    case. The test bound combines the engines hour by hour before the
    statistic, as the main results do.
    """
    site = config.site()
    met_tag = met.base_tag() if met_tag is None else met_tag
    load = base_load() if load is None else load
    category = category or site["baseline"]["station_category_for_arm2"]
    hours = hours or site["scenarios"]["test_window_hours"]
    boiler_id = site["boiler"]["id"]
    numbers = range(1, len(site["generator"]["unit"]) + 1)
    unit = aermod.load_unit(tag)
    clock = post.Clock(unit["dates"], met_tag=met_tag, flags=unit["flags"])
    chi = unit["chi"]

    # NOx rates in g/s: the engine on test, the whole fleet in an emergency, and the boiler in every hour.
    (emergency_load,) = post.emergency_loads()["NOx"]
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


def case_texts(z0_site: float) -> dict[str, tuple[str, str]]:
    """Name and description of each case from ``config/sensitivity.toml``, with the fields filled in.

    ``z0_site`` (m) is the roughness length of the land around the site. The
    tables find a case by its name, so a name that comes twice is an error.
    """
    entries = cases()
    fields = case_fields(entries, config.site(), landcover.tables()["roughness"], base_load())
    fields["roughness_site"]["z0"] = z0_site
    texts = {case: (entry["name"].format(**fields[case]), entry["description"].format(**fields[case])) for case, entry in entries.items()}
    problems = [f"sensitivity.toml: {key} {reason}." for key, reason in repeated_names({case: name for case, (name, _) in texts.items()})]
    if problems:
        raise ConfigError("\n".join(problems))
    return texts


def build() -> list[dict]:
    """Run every case and write ``results/sensitivity.csv``.

    Each row holds the four numbers in ug/m3 and their change from the base
    case in %.
    """
    site, settings = config.site(), cases()
    raised = site["generator"]["stack_height_m"] + settings["stack_raised"]["height_increment_m"]
    gep = settings["stack_gep"]["height_m"]
    test_load = settings["test_load"]["load_percent"]
    midday = settings["midday_window"]["window_hours"]
    night = settings["night_window"]["window_hours"]

    # Roughness of the land around the site: the mean of its four seasonal values, rounded as given to AERMET.
    here = landcover.setting(site["site"]["latitude"], site["site"]["longitude"])
    z0_site = round(float(np.mean(list(here["z0_1km"].values()))), settings["roughness_site"]["z0_digits"])
    texts = case_texts(z0_site)                # before the runs, so that a repeated name stops the step early

    # Model runs.
    met_tag = met.base_tag()
    base_run()
    for height in (raised, gep):
        model_run(f"sens_h{height:.2f}", stack_height=height, sources=sources(height))
    model_run("sens_urban", sources=sources(), urban_population=settings["urban"]["population"])
    model_run("sens_nobuilding", sources=sources(), building=False)
    met.run(f"{met_tag}_alt", alternate_upper_air=True)
    model_run("sens_alt", met_tag=f"{met_tag}_alt", sources=sources(), upper_air_id=site["meteorology"]["upper_air_alternate_id"])
    met.run(f"{met_tag}_z0", roughness=z0_site)
    model_run("sens_z0", met_tag=f"{met_tag}_z0", sources=sources())
    built_up = landcover.tables()["roughness"][settings["roughness_table"]["land_use"]]     # m, by season
    met.run(f"{met_tag}_z1", roughness=max(built_up))
    model_run("sens_z1", met_tag=f"{met_tag}_z1", sources=sources())

    # One row per case, in the order of the table.
    results = [
        (*texts["base"], metrics("sens_base")),
        (*texts["stack_raised"], metrics(f"sens_h{raised:.2f}")),
        (*texts["stack_gep"], metrics(f"sens_h{gep:.2f}")),
        (*texts["no_building"], metrics("sens_nobuilding")),
        (*texts["test_load"], metrics("sens_base", load=test_load)),
        (*texts["midday_window"], metrics("sens_base", hours=midday)),
        (*texts["night_window"], metrics("sens_base", hours=night)),
        (*texts["arm2_alternate"], metrics("sens_base", category=settings["arm2_alternate"]["category"])),
        (*texts["urban"], metrics("sens_urban")),
        (*texts["second_sounding"], metrics("sens_alt", met_tag=f"{met_tag}_alt")),
        (*texts["roughness_site"], metrics("sens_z0", met_tag=f"{met_tag}_z0")),
        (*texts["roughness_table"], metrics("sens_z1", met_tag=f"{met_tag}_z1")),
    ]
    reference = results[0][2]
    out = []
    for name, text, m in results:
        row = {"case": name, "what_changes": text}
        for key, value in m.items():
            row[f"{key}_ug_m3"] = round(value, 2)
            row[f"{key}_change_pct"] = round(units.PERCENT * (value / reference[key] - 1.0), 1)
        out.append(row)
    config.write_csv(config.RESULTS / "sensitivity.csv", out)
    for row in out:
        LOG.info(f"sensitivity: {row['case']:<18} T-bound Tier 1 {row['tbound_no2_tier1_ug_m3']:>8} ({row['tbound_no2_tier1_change_pct']:+.1f}%)  "
                 f"Tier 2 {row['tbound_no2_tier2_ug_m3']:>7}  E-bound hour {row['ebound_nox_highest_hour_ug_m3']:>8} "
                 f"({row['ebound_nox_highest_hour_change_pct']:+.1f}%)  boiler {row['boiler_no2_tier1_ug_m3']:>6}")
    return out
