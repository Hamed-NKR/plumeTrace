"""Emissions inventory for the case.

Rates are computed from the evidence register (``inventory/evidence_register.csv``)
and the case definition (``config/site.toml``). The register rows used, the
certification-cycle weights and the load of the annual totals are set in
``config/inventory.toml``. Three kinds of evidence are kept apart: the
manufacturer's data sheet (used for the generators), published emission
factors (used for the boiler and the cooling tower, and shown beside the data
sheet for comparison) and a mass balance (fuel sulphur).

Outputs, all under ``results/``:
    emission_rates.csv       g/s and kg/h by source, case and pollutant
    stack_parameters.csv     release parameters by source and case
    annual_emissions.csv     tonnes per year with the hours assumed
    evidence_comparison.csv  data sheet beside AP-42 and the certification standard
"""

from __future__ import annotations

from . import config, units

_CFG = config.load("inventory")

GEN_SOURCE = _CFG["register"]["generator_source"]           # register key of the generator data sheet
GEN_POLLUTANTS = list(_CFG["register"]["generator_pollutants"])
BOILER_POLLUTANTS = list(_CFG["register"]["boiler_pollutants"])
ANNUAL_LOAD = int(_CFG["annual"]["load_percent"])
# TOML keys are strings; the weights are keyed by mode load in percent, in file order.
D2_CYCLE_WEIGHTS = {int(mode): weight for mode, weight in _CFG["d2_cycle"]["weights"].items()}

SINGLE_POINT = 100   # register load key of the boiler and cooling tower rows, which have one operating point


def register() -> dict[tuple[str, str, str], dict]:
    """The evidence register keyed by (source, parameter, load)."""
    rows = config.read_csv(config.INVENTORY / "evidence_register.csv")
    return {(r["source"], r["parameter"], r["load_percent"]): r for r in rows}


def _value(reg: dict, source: str, parameter: str, load) -> float:
    """One register value as a number. ``load`` is a load in percent or a key such as "all" or "cycle"."""
    return float(reg[(source, parameter, str(load))]["value"])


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
    reg = register()
    bhp = _value(reg, GEN_SOURCE, "brake_power", load)
    fuel_l_per_h = _value(reg, GEN_SOURCE, "fuel_rate", load) * units.US_GAL_TO_L
    fuel_kg_per_h = fuel_l_per_h * gen["fuel_density_kg_per_l"]
    rates = {p: units.g_per_bhp_h_to_g_per_s(_value(reg, GEN_SOURCE, p, load), bhp) for p in GEN_POLLUTANTS}

    # Sulphur balance: kg/h of fuel x kg S per kg fuel x kg SO2 per kg S, then to g/s.
    so2_per_kg_sulphur = units.M_SO2 / units.M_S        # kg of SO2 per kg of sulphur
    rates["SO2"] = (fuel_kg_per_h * gen["fuel_sulphur_mg_per_kg"] * units.KG_PER_MG * so2_per_kg_sulphur
                    * units.G_PER_KG / units.SECONDS_PER_HOUR)

    flow = _value(reg, GEN_SOURCE, "exhaust_flow", load) * units.CFM_TO_M3_PER_S   # acfm on the sheet
    temperature = units.degf_to_k(_value(reg, GEN_SOURCE, "exhaust_temperature", load))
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
    for pollutant in BOILER_POLLUTANTS:
        lb_per_h = _value(reg, b["id"], pollutant, SINGLE_POINT) * fuel_scf_per_h / units.SCF_PER_MMSCF
        rates[pollutant] = units.lb_per_h_to_g_per_s(lb_per_h)

    # Method 19: Fd and Fw are scf of flue gas per MMBtu at 0% oxygen and 20 degC.
    fd = _value(reg, b["id"], "Fd", SINGLE_POINT)
    fw = _value(reg, b["id"], "Fw", SINGLE_POINT)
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


# ------------------------------------------------------------------ cooling tower

def cooling_tower_case() -> dict:
    """Particulate from cooling tower drift, by the AP-42 section 13.4 method, in g/s.

    Drift is a fraction of the circulating flow. The solids left when a drift
    droplet evaporates are the dissolved solids it carried. Evaporated water is
    not an emission of particulate.
    """
    site = config.site()
    ct = site["cooling_tower"]
    reg = register()
    drift_fraction = _value(reg, ct["id"], "drift", SINGLE_POINT) / units.PERCENT   # register value is % of flow
    drift_m3_per_h = ct["circulating_flow_m3_per_h"] * drift_fraction
    pm_g_per_h = drift_m3_per_h * ct["total_dissolved_solids_mg_per_l"]  # mg/L equals g/m3
    pm = pm_g_per_h / units.SECONDS_PER_HOUR
    return {
        "drift_m3_per_h": drift_m3_per_h,
        "rates_g_per_s": {"PM": pm, "PM2.5": pm * ct["pm25_fraction_of_drift_pm"]},
    }


# -------------------------------------------------------------------- comparisons

def _d2_stand_in(mode: int, loads: list[int]) -> int:
    """The data-sheet load whose factors serve a D2 mode, by the rule in config/inventory.toml."""
    if mode in loads:
        return mode
    rule = _CFG["d2_cycle"]["missing_mode_from"]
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
    reg = register()
    rows = []
    loads = config.site()["generator"]["loads_percent"]
    evidence = _CFG["evidence"]
    for item in _CFG["comparison"]:
        pollutant = item["pollutant"]
        for load in loads:
            rows.append({"pollutant": pollutant, "quantity": f"data sheet, {load}% load",
                         "g_per_bhp_h": _value(reg, GEN_SOURCE, pollutant, load),
                         "kind": "hourly rate at one load, nominal"})

        # D2 cycle average: sum of weight x factor x power over sum of weight x power.
        # A stand-in mode keeps the listed load's factor, with its power scaled to the mode load.
        num = den = 0.0
        stand_ins = []
        for mode, weight in D2_CYCLE_WEIGHTS.items():
            use = _d2_stand_in(mode, loads)
            if use != mode:
                stand_ins.append(f"{mode}% mode from the {use}% value")
            power = _value(reg, GEN_SOURCE, "brake_power", use) * (mode / use)
            factor = _value(reg, GEN_SOURCE, pollutant, use)
            for extra in item.get("sheet_adds", []):
                factor += _value(reg, GEN_SOURCE, extra, use)
            num += weight * factor * power
            den += weight * power
        note = f" ({', '.join(stand_ins)})" if stand_ins else ""
        sheet_label = item.get("sheet_label", pollutant)
        rows.append({"pollutant": pollutant, "quantity": f"data sheet, D2 cycle-weighted {sheet_label}{note}",
                     "g_per_bhp_h": num / den, "kind": "cycle average"})

        # The standard is in g/kWh in the register; times kW/bhp gives g/bhp-h.
        rows.append({"pollutant": pollutant,
                     "quantity": f"{evidence['standard_name']}, {item.get('standard_label', pollutant)}",
                     "g_per_bhp_h": _value(reg, GEN_SOURCE, item["standard"], "cycle") * units.BHP_TO_KW,
                     "kind": "limit on the cycle average"})

        # AP-42 factors are in lb/bhp-h; the variant (controlled, uncontrolled) is read from the parameter name.
        for key in item["ap42"]:
            variant = key.split("ap42")[-1].strip("_")
            rows.append({"pollutant": pollutant,
                         "quantity": evidence["ap42_name"] + (f", {variant}" if variant else ""),
                         "g_per_bhp_h": _value(reg, GEN_SOURCE, key, "all") * units.LB_TO_G,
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
    load = load_text(ANNUAL_LOAD)
    return [(f"maintenance tests at {load}", float(len(sc["scheduled_months"]))),
            (f"emergency operation at {load} (assumed hours)", float(sc["emergency_hours_per_year_assumed"]))]


def annual_emissions() -> list[dict]:
    """Tonnes per year by source and pollutant, with the hours behind each row."""
    site = config.site()
    sc = site["scenarios"]
    n_units = len(site["generator"]["unit"])
    rows = []

    # Generators: every unit at the annual load for the test and the emergency hours.
    case = generator_case(ANNUAL_LOAD)
    for pollutant in GEN_POLLUTANTS + ["SO2"]:
        rate = case["rates_g_per_s"][pollutant]
        for label, hours in generator_activities():
            rows.append({"source": f"generators ({n_units} units)", "activity": label,
                         "hours_per_unit_per_year": hours, "pollutant": pollutant,
                         "t_per_year": units.tonnes_per_year(rate, hours) * n_units})

    # Boiler and cooling tower at their single operating point for the hours in the case.
    boiler = boiler_case()
    for pollutant, rate in boiler["rates_g_per_s"].items():
        rows.append({"source": "boiler", "activity": "full firing, bound", "hours_per_unit_per_year": float(sc["boiler_hours_per_year"]),
                     "pollutant": pollutant, "t_per_year": units.tonnes_per_year(rate, sc["boiler_hours_per_year"])})
    ct = cooling_tower_case()
    hours = float(site["cooling_tower"]["operating_hours_per_year"])
    rows.append({"source": "cooling tower", "activity": "drift", "hours_per_unit_per_year": hours,
                 "pollutant": "PM", "t_per_year": units.tonnes_per_year(ct["rates_g_per_s"]["PM"], hours)})
    for row in rows:
        row["t_per_year"] = round(row["t_per_year"], 5)
    return rows


def rate_rows() -> tuple[list[dict], list[dict]]:
    """Emission rates and stack parameters as flat rows for the result files."""
    site = config.site()
    to_kg_h = units.KG_PER_H_PER_G_PER_S
    gen_label = f"{GEN_SOURCE} (each unit)"
    boiler_id, tower_id = site["boiler"]["id"], site["cooling_tower"]["id"]
    rates, stacks = [], []
    for load in site["generator"]["loads_percent"]:
        case = generator_case(load)
        for pollutant, value in case["rates_g_per_s"].items():
            rates.append({"source": gen_label, "case": f"{load}% load", "pollutant": pollutant,
                          "g_per_s": round(value, 6), "kg_per_h": round(value * to_kg_h, 5)})
        stacks.append({"source": gen_label, "case": f"{load}% load", "height_m": case["height_m"],
                       "diameter_m": case["diameter_m"], "temperature_k": round(case["temperature_k"], 2),
                       "velocity_m_per_s": round(case["velocity_m_per_s"], 3), "flow_m3_per_s": round(case["flow_m3_per_s"], 4)})
    boiler = boiler_case()
    for pollutant, value in boiler["rates_g_per_s"].items():
        rates.append({"source": boiler_id, "case": "full firing", "pollutant": pollutant,
                      "g_per_s": round(value, 6), "kg_per_h": round(value * to_kg_h, 5)})
    stacks.append({"source": boiler_id, "case": "full firing", "height_m": boiler["height_m"], "diameter_m": boiler["diameter_m"],
                   "temperature_k": round(boiler["temperature_k"], 2), "velocity_m_per_s": round(boiler["velocity_m_per_s"], 3),
                   "flow_m3_per_s": round(boiler["flow_m3_per_s"], 4)})
    ct = cooling_tower_case()
    for pollutant, value in ct["rates_g_per_s"].items():
        rates.append({"source": tower_id, "case": "drift, inventory only", "pollutant": pollutant,
                      "g_per_s": round(value, 6), "kg_per_h": round(value * to_kg_h, 5)})
    return rates, stacks


def build() -> None:
    """Write the inventory result files."""
    rates, stacks = rate_rows()
    config.write_csv(config.RESULTS / "emission_rates.csv", rates)
    config.write_csv(config.RESULTS / "stack_parameters.csv", stacks)
    config.write_csv(config.RESULTS / "annual_emissions.csv", annual_emissions())
    config.write_csv(config.RESULTS / "evidence_comparison.csv", evidence_comparison())
    print(f"inventory: {len(rates)} rates, {len(stacks)} release cases written to {config.RESULTS.name}/")
