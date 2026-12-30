"""Sensitivity runs.

Each case changes one choice of the base run and reports the same numbers, so
the size of each lever can be read from one table. The cases use the inner
receptors (the property line, the 20 m and 50 m grids, which cover a square of
1 km, and the discrete receptors), where every reported maximum of the base run
lies, and the generators at the loads of the scenarios that are reported, with
the boiler of a case that has one. The first row repeats the base case on that
reduced set and must reproduce the full run.

Cases that need a new model run: generator stack height, the stacks without
the buildings, the urban option, the sounding station, and the roughness length
given to AERMET. Cases formed from the responses of the base run, which also
carries the engines at the alternate test load: the load during a test, the
test window and the ARM2 curve. A finished model run is used again as long as
its inputs, the program and the code are the same (see ``runs``).

The cases, their parameters and wording, and the scenarios reported are in
``config/sensitivity.toml``. Writes ``results/sensitivity.csv``, and the
model runs under ``_work/aermod/sens_*`` and ``_work/aermet``.
"""

from __future__ import annotations

import logging

import numpy as np

from . import aermod, config, landcover, met, post, report, units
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
    """Generator sources at the given loads (%), by default the base load, and any boiler, as in the base unit run."""
    return aermod.unit_sources(stack_height, (base_load(),) if loads is None else loads)


def model_run(tag: str, **kwargs) -> None:
    """One unit-rate run on the near receptors, or its finished run when nothing has changed."""
    aermod.unit_run(tag, receptor_rows=near_receptors(), **kwargs)


def base_run() -> None:
    """The base run. It carries the alternate test load beside the governing one, for the cases formed from it."""
    model_run("sens_base", sources=sources(loads=(base_load(), cases()["test_load"]["load_percent"])))


def metrics(tag: str, met_tag: str | None = None, load: int | None = None, hours: list[int] | None = None,
            category: str | None = None) -> dict:
    """The reported numbers of one case, in ug/m3, which are the columns of ``config/sensitivity.toml``.

    ``load`` (%) takes the place of the governing load, ``hours`` that of the
    hour-ending test window, both in the scenarios that use them, and
    ``category`` names the ARM2 curve. Each defaults to the base case.
    """
    unit = aermod.load_unit(tag)
    clock = post.Clock(unit["dates"], met_tag=met.base_tag() if met_tag is None else met_tag, flags=unit["flags"])
    found = {}
    for column in config.load("sensitivity")["columns"]:
        if column["statistic"] == "no2_tier2":
            series = post.arm2_series(column["scenario"], unit, clock, category or post.arm2_category(), load=load, window=hours)
        else:
            series = post.scenario_series(column["scenario"], "NOx", unit, clock, load=load, window=hours)
        highest = series if column["statistic"] == "nox_highest_hour" else post.design_value_98(series, clock)[0]
        found[report.sensitivity_column(column)] = float(highest.max())
    return found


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


def _change(value: float, base: float) -> float | str:
    """The change from the base case in percent. It is empty for a base value of zero, such as that of a short outage."""
    return round(units.PERCENT * (value / base - 1.0), 1) if base else ""


def _signed(change: float | str) -> str:
    """A change in percent for the log, with words for the empty one."""
    return "no percentage, base value 0" if change == "" else f"{change:+.1f}%"


def build() -> list[dict]:
    """Run every case and write ``results/sensitivity.csv``.

    Each row holds the numbers in ug/m3 and their change from the base case
    in %.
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
        row: dict[str, str | float] = {"case": name, "what_changes": text}
        for key, value in m.items():
            row[f"{key}_ug_m3"] = round(value, 2)
            row[f"{key}_change_pct"] = _change(value, reference[key])
        out.append(row)
    config.write_csv(config.RESULTS / "sensitivity.csv", out)
    for row in out:
        values = [f"{column['name']} {row[f'{name}_ug_m3']:>8} ({_signed(row[f'{name}_change_pct'])})"
                  for column in config.load("sensitivity")["columns"] for name in [report.sensitivity_column(column)]]
        LOG.info(f"sensitivity: {row['case']:<18} {'  '.join(values)}")
    return out
