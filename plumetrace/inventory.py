"""Emissions inventory for the case.

Rates are computed from the evidence register (``inventory/evidence_register.csv``)
and the case definition (``config/site.toml``). The register rows used, the
certification-cycle weights and the load of the annual totals are set in
``config/inventory.toml``. Three kinds of evidence are kept apart: the
manufacturer's data sheet (used for the generators), published emission
factors (used for the boiler, and shown beside the data sheet for comparison)
and a mass balance (fuel sulphur).

Outputs, all under ``results/``:
    emission_rates.csv       g/s and kg/h by source, case and pollutant
    stack_parameters.csv     release parameters by source and case
    annual_emissions.csv     tonnes per year with the hours assumed
    evidence_comparison.csv  data sheet beside AP-42 and the certification standard
"""

from __future__ import annotations

import math

from . import config, schema, units
from .schema import ConfigError

SINGLE_POINT = 100   # register load key of the boiler rows, which have one operating point

# Units of the register that the conversions below start from, as the register writes them.
PER_BRAKE_POWER = "g/bhp-h"             # data-sheet emission factors
AP42_PER_BRAKE_POWER = "lb/bhp-h"       # AP-42 section 3.4
STANDARD = "g/kWh"                      # certification standard
AP42_PER_GAS = "lb/1e6 scf"             # AP-42 section 1.4


def generator_source() -> str:
    """Register key of the generator data sheet."""
    return config.load("inventory")["register"]["generator_source"]


def generator_pollutants() -> list[str]:
    """Pollutants with a factor on the generator data sheet, in the row order of the outputs."""
    return list(config.load("inventory")["register"]["generator_pollutants"])


def has_boiler() -> bool:
    """Whether the case has a boiler. Every step asks here, and the schema holds the files to the same answer."""
    return schema.has_boiler(config.site())


def boiler_pollutants() -> list[str]:
    """Pollutants with an AP-42 factor for the boiler, in the row order of the outputs."""
    return list(config.load("inventory")["register"]["boiler_pollutants"])


def annual_load() -> int:
    """Generator load of the annual totals, in percent."""
    return int(config.load("inventory")["annual"]["load_percent"])


def d2_cycle_weights() -> dict[int, float]:
    """The weights of the D2 test cycle by mode load in percent, in file order. The keys are strings in the file."""
    return {int(mode): weight for mode, weight in config.load("inventory")["d2_cycle"]["weights"].items()}


def register() -> dict[tuple[str, str, str], dict]:
    """The evidence register keyed by (source, parameter, load)."""
    rows = config.read_csv(config.INVENTORY / "evidence_register.csv")
    return {(r["source"], r["parameter"], r["load_percent"]): r for r in rows}


def register_row(reg: dict, source: str, parameter: str, load) -> dict:
    """One row of the register. ``load`` is a load in percent or a key such as "all" or "cycle"."""
    row = reg.get((source, parameter, str(load)))
    if row is None:
        raise ConfigError(f"inventory/evidence_register.csv has no row for source {source!r}, parameter {parameter!r} and load {load}, "
                          "which the configuration asks for")
    return row


def register_value(reg: dict, source: str, parameter: str, load, unit: str) -> float:
    """One register value as a number, from a row of ``register_row``.

    ``unit`` is the unit that the caller converts from. A row in another unit
    is an error, because the conversion would give a wrong rate without a sign.
    """
    row = register_row(reg, source, parameter, load)
    if row.get("unit") != unit:
        raise ConfigError(f"inventory/evidence_register.csv gives source {source!r}, parameter {parameter!r} and load {load} in {row.get('unit')!r}, "
                          f"and the inventory converts it from {unit!r}")
    try:
        value = float(row["value"])
    except ValueError:
        value = math.nan
    if not math.isfinite(value):
        raise ConfigError(f"inventory/evidence_register.csv gives {row['value']!r} for source {source!r}, parameter {parameter!r} and load {load}, "
                          "which is not a number")
    return value


def load_text(load: int) -> str:
    """A load as written in labels: "full load" at 100%, otherwise the percentage."""
    return "full load" if load == 100 else f"{load}% load"


# --------------------------------------------------------------------- generators

def generator_case(load: int) -> dict:
    """Rates and release parameters of one generator at one load.

    Brake-specific factors (g/bhp-h) are multiplied by the brake power at the
    same load. SO2 comes from the fuel rate and the fuel sulphur content, with
    all sulphur leaving as SO2. The exhaust volume on the data sheet is an
    actual volume at the stated temperature, so the exit velocity follows
    without a temperature correction. Rates are in g/s, flow in m3/s.
    """
    site = config.site()
    gen = site["generator"]
    reg, source = register(), generator_source()
    bhp = register_value(reg, source, "brake_power", load, "bhp")
    fuel_l_per_h = register_value(reg, source, "fuel_rate", load, "gal/h") * units.US_GAL_TO_L
    fuel_kg_per_h = fuel_l_per_h * gen["fuel_density_kg_per_l"]
    rates = {p: units.g_per_bhp_h_to_g_per_s(register_value(reg, source, p, load, PER_BRAKE_POWER), bhp) for p in generator_pollutants()}

    # Sulphur balance: kg/h of fuel x kg S per kg fuel x kg SO2 per kg S, then to g/s.
    so2_per_kg_sulphur = units.M_SO2 / units.M_S        # kg of SO2 per kg of sulphur
    rates["SO2"] = (fuel_kg_per_h * gen["fuel_sulphur_mg_per_kg"] * units.KG_PER_MG * so2_per_kg_sulphur
                    * units.G_PER_KG / units.SECONDS_PER_HOUR)

    flow = register_value(reg, source, "exhaust_flow", load, "acfm") * units.CFM_TO_M3_PER_S   # acfm on the sheet
    temperature = units.degf_to_k(register_value(reg, source, "exhaust_temperature", load, "degF"))
    return {
        "load_percent": load,
        "brake_power_bhp": bhp,
        "brake_power_kw": bhp * units.BHP_TO_KW,
        "fuel_l_per_h": fuel_l_per_h,
        "fuel_kg_per_h": fuel_kg_per_h,
        "rates_g_per_s": rates,
        "flow_m3_per_s": flow,
        "temperature_k": temperature,
        "velocity_m_per_s": flow / units.stack_area_m2(gen["stack_diameter_m"]),
        "height_m": gen["stack_height_m"],
        "diameter_m": gen["stack_diameter_m"],
    }


# ------------------------------------------------------------------------- boiler

def boiler_case() -> dict:
    """Rates and release parameters of the boiler at full firing.

    Fuel use follows from the heat input on the higher heating value. The flue
    gas volume uses the EPA Method 19 F factors: the dry volume at zero excess
    oxygen is scaled to the stated oxygen level, and the wet volume adds the
    same excess air to the wet factor. The result, at 20 degC, is brought to
    the stack temperature before the exit velocity is formed.
    """
    site = config.site()
    b = site["boiler"]
    reg = register()
    heat_mmbtu_per_h = b["heat_input_mw_hhv"] * units.MW_TO_MMBTU_PER_H
    fuel_scf_per_h = heat_mmbtu_per_h * units.BTU_PER_MMBTU / b["natural_gas_hhv_btu_per_scf"]

    # AP-42 section 1.4 factors are lb per million scf of gas burned.
    rates = {}
    for pollutant in boiler_pollutants():
        lb_per_h = register_value(reg, b["id"], pollutant, SINGLE_POINT, AP42_PER_GAS) * fuel_scf_per_h / units.SCF_PER_MMSCF
        rates[pollutant] = units.lb_per_h_to_g_per_s(lb_per_h)

    # Method 19: Fd and Fw are scf of flue gas per MMBtu at 0% oxygen and 20 degC.
    fd = register_value(reg, b["id"], "Fd", SINGLE_POINT, "dscf/MMBtu")
    fw = register_value(reg, b["id"], "Fw", SINGLE_POINT, "wscf/MMBtu")
    o2 = b["excess_o2_percent_dry"]
    o2_air = units.O2_AIR_PERCENT_DRY
    dry_at_o2 = fd * o2_air / (o2_air - o2)             # dscf/MMBtu at the stated oxygen
    wet_at_o2 = fw + (dry_at_o2 - fd)                   # wscf/MMBtu, excess air taken as dry
    flow_std = wet_at_o2 * heat_mmbtu_per_h * units.SCF_TO_M3 / units.SECONDS_PER_HOUR
    flow = flow_std * b["stack_temperature_k"] / units.T_STD_K
    return {
        "heat_mmbtu_per_h": heat_mmbtu_per_h,
        "fuel_scf_per_h": fuel_scf_per_h,
        "rates_g_per_s": rates,
        "dry_flue_dscf_per_mmbtu": dry_at_o2,
        "wet_flue_wscf_per_mmbtu": wet_at_o2,
        "flow_std_m3_per_s": flow_std,
        "flow_m3_per_s": flow,
        "temperature_k": b["stack_temperature_k"],
        "velocity_m_per_s": flow / units.stack_area_m2(b["stack_diameter_m"]),
        "height_m": b["stack_height_m"],
        "diameter_m": b["stack_diameter_m"],
    }


# -------------------------------------------------------------------- comparisons

def _d2_stand_in(mode: int, loads: list[int]) -> int:
    """The data-sheet load whose factors serve a D2 mode, by the rule in config/inventory.toml."""
    if mode in loads:
        return mode
    rule = config.load("inventory")["d2_cycle"]["missing_mode_from"]
    if rule == "lowest":
        return min(loads)
    raise ValueError(f"inventory: unknown d2_cycle.missing_mode_from rule {rule!r}")


def evidence_comparison() -> list[dict]:
    """The data sheet beside AP-42 and the certification standard, in g/bhp-h.

    The certification standard is a limit on a weighted average over five
    steady modes, so it is compared with the same weighted average formed from
    the data sheet and never with the rate at one load. A mode the data sheet
    lacks (here 10%) takes the factors of a listed load, which is stated in the
    output. The sheet reports total hydrocarbons, so its NOx plus total HC is a
    slightly high stand-in for the standard's NMHC plus NOx. The weighted value
    is an approximate comparison, not a certification result.
    """
    reg, source = register(), generator_source()
    settings = config.load("inventory")
    rows = []
    loads = config.site()["generator"]["loads_percent"]
    evidence = settings["evidence"]
    for item in settings["comparison"]:
        pollutant = item["pollutant"]
        for load in loads:
            rows.append({"pollutant": pollutant, "quantity": f"data sheet, {load}% load",
                         "g_per_bhp_h": register_value(reg, source, pollutant, load, PER_BRAKE_POWER),
                         "kind": "hourly rate at one load, nominal"})

        # D2 cycle average: sum of weight x factor x power over sum of weight x power.
        # A stand-in mode keeps the listed load's factor, with its power scaled to the mode load.
        num = den = 0.0
        stand_ins = []
        for mode, weight in d2_cycle_weights().items():
            use = _d2_stand_in(mode, loads)
            if use != mode:
                stand_ins.append(f"{mode}% mode from the {use}% value")
            power = register_value(reg, source, "brake_power", use, "bhp") * (mode / use)
            factor = register_value(reg, source, pollutant, use, PER_BRAKE_POWER)
            for extra in item.get("sheet_adds", []):
                factor += register_value(reg, source, extra, use, PER_BRAKE_POWER)
            num += weight * factor * power
            den += weight * power
        note = f" ({', '.join(stand_ins)})" if stand_ins else ""
        sheet_label = item.get("sheet_label", pollutant)
        rows.append({"pollutant": pollutant, "quantity": f"data sheet, D2 cycle-weighted {sheet_label}{note}",
                     "g_per_bhp_h": num / den, "kind": "cycle average"})

        # The standard is in g/kWh in the register; times kW/bhp gives g/bhp-h.
        rows.append({"pollutant": pollutant,
                     "quantity": f"{evidence['standard_name']}, {item.get('standard_label', pollutant)}",
                     "g_per_bhp_h": register_value(reg, source, item["standard"], "cycle", STANDARD) * units.BHP_TO_KW,
                     "kind": "limit on the cycle average"})

        # AP-42 factors are in lb/bhp-h; the variant (controlled, uncontrolled) is read from the parameter name.
        for key in item["ap42"]:
            variant = key.split("ap42")[-1].strip("_")
            rows.append({"pollutant": pollutant,
                         "quantity": evidence["ap42_name"] + (f", {variant}" if variant else ""),
                         "g_per_bhp_h": register_value(reg, source, key, "all", AP42_PER_BRAKE_POWER) * units.LB_TO_G,
                         "kind": "population average, all makers and duty cycles"})
    for row in rows:
        row["g_per_bhp_h"] = round(row["g_per_bhp_h"], 4)
    return rows


# ------------------------------------------------------------------------ outputs

def generator_activities() -> list[tuple[str, float]]:
    """The generator hours behind the annual totals, as (activity label, hours per unit and year).

    Each unit is tested for one hour in every scheduled month, so the test
    hours are the count of scheduled months. Emergency hours are the
    assumption in the case definition.
    """
    sc = config.site()["scenarios"]
    load = load_text(annual_load())
    return [(f"maintenance tests at {load}", float(len(sc["scheduled_months"]))),
            (f"emergency operation at {load} (assumed hours)", float(sc["emergency_hours_per_year_assumed"]))]


def generator_label() -> str:
    """The generators as one source of the annual totals, with their number."""
    count = len(config.site()["generator"]["unit"])
    return "generator (1 unit)" if count == 1 else f"generators ({count} units)"


def in_stack_ratios() -> list[float]:
    """The in-stack ratio of NO2 to NOx of the generators, then that of the boiler."""
    site = config.site()
    ratios = [site["generator"]["no2_in_stack_ratio"]]
    return [*ratios, site["boiler"]["no2_in_stack_ratio"]] if has_boiler() else ratios


def annual_emissions() -> list[dict]:
    """Tonnes per year by source and pollutant, with the hours behind each row."""
    site = config.site()
    sc = site["scenarios"]
    n_units = len(site["generator"]["unit"])
    rows: list[dict] = []

    # Generators: every unit at the annual load for the test and the emergency hours.
    case = generator_case(annual_load())
    for pollutant in generator_pollutants() + ["SO2"]:
        rate = case["rates_g_per_s"][pollutant]
        for label, hours in generator_activities():
            rows.append({"source": generator_label(), "activity": label,
                         "hours_per_unit_per_year": hours, "pollutant": pollutant,
                         "t_per_year": units.tonnes_per_year(rate, hours) * n_units})

    # Boiler at its single operating point for the hours in the case.
    if has_boiler():
        for pollutant, rate in boiler_case()["rates_g_per_s"].items():
            rows.append({"source": "boiler", "activity": "full firing, bound", "hours_per_unit_per_year": float(sc["boiler_hours_per_year"]),
                         "pollutant": pollutant, "t_per_year": units.tonnes_per_year(rate, sc["boiler_hours_per_year"])})
    for row in rows:
        row["t_per_year"] = round(row["t_per_year"], 5)
    return rows


def rate_rows() -> tuple[list[dict], list[dict]]:
    """Emission rates and stack parameters as flat rows for the result files."""
    site = config.site()
    to_kg_h = units.KG_PER_H_PER_G_PER_S
    gen_label = f"{generator_source()} (each unit)"
    rates, stacks = [], []
    for load in site["generator"]["loads_percent"]:
        case = generator_case(load)
        for pollutant, value in case["rates_g_per_s"].items():
            rates.append({"source": gen_label, "case": f"{load}% load", "pollutant": pollutant,
                          "g_per_s": round(value, 6), "kg_per_h": round(value * to_kg_h, 5)})
        stacks.append({"source": gen_label, "case": f"{load}% load", "height_m": case["height_m"],
                       "diameter_m": case["diameter_m"], "temperature_k": round(case["temperature_k"], 2),
                       "velocity_m_per_s": round(case["velocity_m_per_s"], 3), "flow_m3_per_s": round(case["flow_m3_per_s"], 4)})
    if not has_boiler():
        return rates, stacks
    boiler, boiler_id = boiler_case(), site["boiler"]["id"]
    for pollutant, value in boiler["rates_g_per_s"].items():
        rates.append({"source": boiler_id, "case": "full firing", "pollutant": pollutant,
                      "g_per_s": round(value, 6), "kg_per_h": round(value * to_kg_h, 5)})
    stacks.append({"source": boiler_id, "case": "full firing", "height_m": boiler["height_m"], "diameter_m": boiler["diameter_m"],
                   "temperature_k": round(boiler["temperature_k"], 2), "velocity_m_per_s": round(boiler["velocity_m_per_s"], 3),
                   "flow_m3_per_s": round(boiler["flow_m3_per_s"], 4)})
    return rates, stacks


def build() -> None:
    """Write the inventory result files."""
    rates, stacks = rate_rows()
    config.write_csv(config.RESULTS / "emission_rates.csv", rates)
    config.write_csv(config.RESULTS / "stack_parameters.csv", stacks)
    config.write_csv(config.RESULTS / "annual_emissions.csv", annual_emissions())
    config.write_csv(config.RESULTS / "evidence_comparison.csv", evidence_comparison())
    print(f"inventory: {len(rates)} rates, {len(stacks)} release cases written to {config.RESULTS.name}/")
