"""The inventory as a workbook, for a reader who wants to follow each number.

Inputs are copied from the evidence register and the case definition. Every
derived cell is a formula, so the arithmetic can be traced in the sheet. Excel
recalculates and saves the file, and the saved values are then compared with
the values the inventory module computes on its own.

Reads ``config/site.toml``, ``config/inventory.toml`` and the register and
document list under ``inventory/``. Writes ``inventory/<name>_inventory.xlsx``,
named after ``project.name``. The step needs Excel on Windows.
"""

from __future__ import annotations

import re
import subprocess
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import config, inventory, units

# Cell styles: blue for inputs, black for formulas.
INPUT = Font(name="Calibri", size=11, color="1F4E9E")
PLAIN = Font(name="Calibri", size=11)
BOLD = Font(name="Calibri", size=11, bold=True)
NOTE = Font(name="Calibri", size=10, color="666666")
HEAD = PatternFill("solid", fgColor="EEF1F5")

_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


def path() -> Path:
    """The workbook file under ``inventory/``, named after the project."""
    return config.INVENTORY / config.load("inventory")["workbook"]["file"].format(name=config.site()["project"]["name"])


def title() -> str:
    """The first line of the Read me sheet, which is the title in the file's properties too."""
    return config.load("inventory")["workbook"]["title"].format(name=config.site()["project"]["name"])


def author() -> str:
    """The author in the file's properties."""
    return config.site()["project"]["author"]


def _count(n: int) -> str:
    """A small count in words, as in running text; digits above ten."""
    return _WORDS[n] if 0 <= n < len(_WORDS) else str(n)


def _lit(x: float) -> str:
    """A constant written into a formula or a note, without a trailing zero or exponent (3600, 0.000001, 3.6)."""
    return f"{x:.12f}".rstrip("0").rstrip(".")


def _sheet(wb, name: str, widths: list[float]):
    """A new worksheet with the given column widths, in characters."""
    ws = wb.create_sheet(name)
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(i)].width = w
    return ws


def _row(ws, r: int, label: str, values: list, unit: str = "", note: str = "", is_input: bool = False, fmt: str = "0.0000") -> None:
    """One labelled row: values (numbers or formulas) from column B, then the unit and a note."""
    ws.cell(r, 1, label).font = PLAIN
    for i, v in enumerate(values):
        c = ws.cell(r, 2 + i, v)
        c.font = INPUT if is_input else PLAIN
        if not is_input or isinstance(v, float):
            c.number_format = fmt
    ws.cell(r, 2 + len(values), unit).font = PLAIN
    ws.cell(r, 3 + len(values), note).font = NOTE


def _header(ws, r: int, cells: list[str]) -> None:
    """A shaded, bold header row."""
    for i, text in enumerate(cells, start=1):
        c = ws.cell(r, i, text)
        c.font, c.fill = BOLD, HEAD
        c.alignment = Alignment(wrap_text=True, vertical="top")


S_PER_H = _lit(units.SECONDS_PER_HOUR)       # s/h as the formulas write it
Expected = dict[tuple[str, str], float]      # the value that each checked cell must hold, by sheet and cell


def _read_me_sheet(wb, engines: int) -> None:
    """What the file is and how to read it."""
    ws = _sheet(wb, "Read me", [110])
    sets = f"{_count(engines)} standby diesel generator {'set' if engines == 1 else 'sets'}"
    boiler = inventory.has_boiler()
    lines = [
        title(),
        f"Hypothetical site: {sets}{' and one natural gas boiler' if boiler else ''}.",
        "Blue cells are inputs, copied from the evidence register (sheet Evidence) or the case definition (sheet Constants).",
        "Black cells are formulas. Each derived number can be traced to its inputs in the sheet.",
        f"Sheets: Constants, Generator (by load), {'Boiler, ' if boiler else ''}Annual, Evidence, Documents.",
        "Rates in g/s feed the dispersion model. Annual totals in t/y use the hours stated beside them.",
        "The generator rates are nominal data-sheet values at one load. They are not guaranteed values.",
        "Modelled results built on this inventory describe a hypothetical site and are not a compliance demonstration.",
    ]
    for i, text in enumerate(lines, start=1):
        ws.cell(i, 1, text).font = BOLD if i == 1 else PLAIN


def _boiler_constants(boil: dict) -> list[tuple[str, float, str, str]]:
    """The case values of the boiler, as name, value, unit and note."""
    return [
        ("BOILER_MW", boil["heat_input_mw_hhv"], "MW", "heat input, higher heating value"),
        ("GAS_HHV", boil["natural_gas_hhv_btu_per_scf"], "Btu/scf", "basis of the AP-42 factors"),
        ("BOILER_O2", boil["excess_o2_percent_dry"], "% dry", "flue gas oxygen, case definition"),
        ("BOILER_T", boil["stack_temperature_k"], "K", "stack temperature, case definition"),
        ("BOILER_STACK_D", boil["stack_diameter_m"], "m", "case definition"),
    ]


def _constants_sheet(wb, site: dict) -> dict[str, str]:
    """Conversions from units.py and case values from site.toml. Returns the cell of each constant by its name, for the formulas."""
    ws = _sheet(wb, "Constants", [44, 16, 16, 70])
    _header(ws, 1, ["Constant", "Value", "Unit", "Note"])
    gen = site["generator"]
    constants = [
        ("LB_TO_G", units.LB_TO_G, "g/lb", "exact"),
        ("BHP_TO_KW", units.BHP_TO_KW, "kW/bhp", "mechanical horsepower"),
        ("GAL_TO_L", units.US_GAL_TO_L, "L/US gal", "exact"),
        ("CFM_TO_M3S", units.CFM_TO_M3_PER_S, "m3/s per cfm", f"{units.FT_TO_M}^3 / 60"),
        ("SCF_TO_M3", units.SCF_TO_M3, "m3/ft3", "same conditions"),
        ("MW_TO_MMBTU_H", units.MW_TO_MMBTU_PER_H, "MMBtu/h per MW", ""),
        ("T_STD_K", units.T_STD_K, "K", "20 degC, basis of the EPA Method 19 F factors"),
        ("M_SO2", units.M_SO2, "g/mol", ""),
        ("M_S", units.M_S, "g/mol", ""),
        ("FUEL_DENSITY", gen["fuel_density_kg_per_l"], "kg/L", "No. 2 diesel, case definition"),
        ("FUEL_SULPHUR", gen["fuel_sulphur_mg_per_kg"], "mg/kg", "ultra-low sulphur diesel, case definition"),
        ("GEN_STACK_D", gen["stack_diameter_m"], "m", "case definition"),
        ("N_GENERATORS", float(len(gen["unit"])), "", "case definition"),
    ]
    if inventory.has_boiler():
        constants += _boiler_constants(site["boiler"])
    ref = {}                                            # constant name -> absolute cell reference
    for i, (name, value, unit, note) in enumerate(constants, start=2):
        ws.cell(i, 1, name).font = PLAIN
        ws.cell(i, 2, float(value)).font = INPUT
        ws.cell(i, 3, unit).font = PLAIN
        ws.cell(i, 4, note).font = PLAIN
        ref[name] = f"Constants!$B${i}"
    return ref


class _GeneratorRows:
    """Rows of the Generator sheet, which follow from the number of pollutants.

    Rows 3 to 6 are data-sheet inputs. The factor block follows with one row
    per pollutant, then the g/s and kg/h blocks, which hold one row more for
    the SO2 of the sulphur balance.
    """

    def __init__(self, pollutants: list[str]):
        n = len(pollutants)
        self.factors = range(7, 7 + n)
        self.kw = self.factors.stop + 1                                 # kW, L/h, kg/h and fuel consumption
        self.rates = range(self.kw + 5, self.kw + 5 + n)                # g/s, SO2 follows the factor-based rates
        self.so2 = self.rates.stop
        self.kg_per_h = range(self.so2 + 2, self.so2 + 3 + n)           # kg/h of every g/s row
        self.exhaust = self.kg_per_h.stop + 1                           # flow, temperature, velocity
        self.rate_of = {**dict(zip(pollutants, self.rates)), "SO2": self.so2}


def _generator_inputs(ws, reg: dict, loads: list[int], rows: _GeneratorRows) -> None:
    """The data-sheet values of one engine, one column per load."""

    def val(parameter, unit):
        """Values of one register parameter in the unit the register has to give, one per load."""
        return [inventory.register_value(reg, inventory.generator_source(), parameter, l, unit) for l in loads]

    _row(ws, 3, "Brake power", val("brake_power", "bhp"), "bhp", "data sheet", True, "0")
    _row(ws, 4, "Fuel rate", val("fuel_rate", "gal/h"), "US gal/h", "data sheet", True, "0.0")
    _row(ws, 5, "Exhaust flow, actual", val("exhaust_flow", "acfm"), "acfm", "data sheet", True, "0")
    _row(ws, 6, "Exhaust temperature", val("exhaust_temperature", "degF"), "degF", "data sheet", True, "0")
    for r, p in zip(rows.factors, inventory.generator_pollutants()):
        _row(ws, r, f"{p} factor", val(p, inventory.PER_BRAKE_POWER), "g/bhp-h", "data sheet, nominal", True, "0.00")


def _generator_formulas(ws, ref: dict[str, str], cols: list[str], rows: _GeneratorRows) -> None:
    """Power and fuel in SI units, the rates in g/s and kg/h, and the exhaust, worked out from the inputs."""
    kw = rows.kw
    low, high = config.load("checks")["hand_calculations"]["bsfc_typical_g_per_kwh"]    # usual at full load for a large diesel engine
    _row(ws, kw, "Brake power", [f"={c}3*{ref['BHP_TO_KW']}" for c in cols], "kW", "bhp x kW/bhp", fmt="0.0")
    _row(ws, kw + 1, "Fuel rate", [f"={c}4*{ref['GAL_TO_L']}" for c in cols], "L/h", "gal/h x L/gal", fmt="0.0")
    _row(ws, kw + 2, "Fuel rate", [f"={c}{kw + 1}*{ref['FUEL_DENSITY']}" for c in cols], "kg/h", "L/h x density", fmt="0.0")
    _row(ws, kw + 3, "Specific fuel consumption", [f"={c}{kw + 2}*{_lit(units.G_PER_KG)}/{c}{kw}" for c in cols], "g/kWh",
         f"cross-check: about {low:g} to {high:g} near full load", fmt="0.0")
    for r, (p, src) in zip(rows.rates, zip(inventory.generator_pollutants(), rows.factors)):
        _row(ws, r, f"{p} rate", [f"={c}{src}*{c}3/{S_PER_H}" for c in cols], "g/s", f"factor x brake power / {S_PER_H}")
    # Sulphur balance: kg/h x mg/kg x kg/mg x SO2/S x g/kg / s/h.
    _row(ws, rows.so2, "SO2 rate",
         [f"={c}{kw + 2}*{ref['FUEL_SULPHUR']}*{_lit(units.KG_PER_MG)}*{ref['M_SO2']}/{ref['M_S']}*{_lit(units.G_PER_KG)}/{S_PER_H}"
          for c in cols],
         "g/s", f"fuel x sulphur content x {units.M_SO2}/{units.M_S}", fmt="0.000000")
    to_kg_h = _lit(units.KG_PER_H_PER_G_PER_S)
    for r, src in zip(rows.kg_per_h, [*rows.rates, rows.so2]):
        _row(ws, r, ws.cell(src, 1).value, [f"={c}{src}*{to_kg_h}" for c in cols], "kg/h", f"g/s x {to_kg_h}")
    _row(ws, rows.exhaust, "Exhaust flow, actual", [f"={c}5*{ref['CFM_TO_M3S']}" for c in cols], "m3/s", f"acfm x {units.FT_TO_M}^3 / 60")
    _row(ws, rows.exhaust + 1, "Exhaust temperature", [f"=({c}6-32)*5/9+{_lit(units.K_AT_0C)}" for c in cols], "K", "", fmt="0.00")
    _row(ws, rows.exhaust + 2, "Exit velocity", [f"={c}{rows.exhaust}/(PI()*{ref['GEN_STACK_D']}^2/4)" for c in cols], "m/s",
         "flow / stack area", fmt="0.000")


def _generator_sheet(wb, reg: dict, ref: dict[str, str], loads: list[int]) -> tuple[dict[str, str], Expected]:
    """One engine, one column per load. Returns the cell of each rate at the annual load, and the checked cells."""
    ws = _sheet(wb, "Generator", [46] + [13] * len(loads) + [12, 60])
    _header(ws, 1, ["One generator set, by load"] + [f"{l}%" for l in loads] + ["Unit", "Source or formula"])
    cols = [get_column_letter(2 + i) for i in range(len(loads))]
    rows = _GeneratorRows(inventory.generator_pollutants())
    _generator_inputs(ws, reg, loads, rows)
    _generator_formulas(ws, ref, cols, rows)
    expected: Expected = {}
    for col, load in zip(cols, loads):
        case = inventory.generator_case(load)
        values = {r: case["rates_g_per_s"][p] for p, r in rows.rate_of.items()}
        values |= {rows.exhaust: case["flow_m3_per_s"], rows.exhaust + 1: case["temperature_k"], rows.exhaust + 2: case["velocity_m_per_s"]}
        expected |= {("Generator", f"{col}{r}"): value for r, value in values.items()}
    full = cols[loads.index(inventory.annual_load())]
    return {p: f"Generator!{full}{r}" for p, r in rows.rate_of.items()}, expected


def _boiler_sheet(wb, reg: dict, ref: dict[str, str], source: str) -> tuple[dict[str, str], Expected]:
    """Heat input and fuel, AP-42 factors and rates, then the Method 19 flue gas volume.

    Returns the cell of each rate, and the checked cells.
    """

    def val(parameter, unit):
        """One register value in the unit the register has to give."""
        return [inventory.register_value(reg, source, parameter, inventory.SINGLE_POINT, unit)]

    ws = _sheet(wb, "Boiler", [50, 16, 16, 70])
    _header(ws, 1, ["Natural gas boiler, full firing", "Value", "Unit", "Source or formula"])
    pollutants = inventory.boiler_pollutants()
    factors = range(6, 6 + len(pollutants))
    rates = range(factors.stop + 1, factors.stop + 1 + len(pollutants))
    flue = rates.stop + 1                               # Fd row; Fw and the flue gas rows follow
    o2_air = _lit(units.O2_AIR_PERCENT_DRY)
    _row(ws, 3, "Heat input", [f"={ref['BOILER_MW']}*{ref['MW_TO_MMBTU_H']}"], "MMBtu/h", f"MW x {units.MW_TO_MMBTU_PER_H:.4f}", fmt="0.000")
    _row(ws, 4, "Fuel use", [f"=B3*{_lit(units.BTU_PER_MMBTU)}/{ref['GAS_HHV']}"], "scf/h", "heat input / heating value", fmt="0")
    for r, p in zip(factors, pollutants):
        _row(ws, r, f"{p} factor", val(p, inventory.AP42_PER_GAS), "lb/1e6 scf", "AP-42 section 1.4", True, "0.0")
    for r, src, p in zip(rates, factors, pollutants):
        _row(ws, r, f"{p} rate", [f"=B{src}*B4/{_lit(units.SCF_PER_MMSCF)}*{ref['LB_TO_G']}/{S_PER_H}"], "g/s",
             f"factor x fuel x g/lb / {S_PER_H}", fmt="0.000000")
    _row(ws, flue, "Dry F factor", val("Fd", "dscf/MMBtu"), "dscf/MMBtu", "EPA Method 19, 0% oxygen", True, "0")
    _row(ws, flue + 1, "Wet F factor", val("Fw", "wscf/MMBtu"), "wscf/MMBtu", "EPA Method 19, 0% oxygen", True, "0")
    _row(ws, flue + 2, "Dry flue gas at the stated oxygen", [f"=B{flue}*{o2_air}/({o2_air}-{ref['BOILER_O2']})"], "dscf/MMBtu",
         f"Fd x {o2_air} / ({o2_air} - O2)", fmt="0.0")
    _row(ws, flue + 3, "Wet flue gas at the stated oxygen", [f"=B{flue + 1}+(B{flue + 2}-B{flue})"], "wscf/MMBtu",
         "Fw plus the dry excess air", fmt="0.0")
    _row(ws, flue + 4, "Flue gas flow at 20 degC", [f"=B{flue + 3}*B3*{ref['SCF_TO_M3']}/{S_PER_H}"], "m3/s", "wet, standard temperature")
    _row(ws, flue + 5, "Flue gas flow at stack temperature", [f"=B{flue + 4}*{ref['BOILER_T']}/{ref['T_STD_K']}"], "m3/s", "actual wet volume")
    _row(ws, flue + 6, "Exit velocity", [f"=B{flue + 5}/(PI()*{ref['BOILER_STACK_D']}^2/4)"], "m/s", "flow / stack area", fmt="0.000")
    case = inventory.boiler_case()
    values = {r: case["rates_g_per_s"][p] for r, p in zip(rates, pollutants)}
    values |= {flue + 5: case["flow_m3_per_s"], flue + 6: case["velocity_m_per_s"]}
    return {p: f"Boiler!B{r}" for r, p in zip(rates, pollutants)}, {("Boiler", f"B{r}"): value for r, value in values.items()}


def _tonnes(annual: list[dict], source: str, pollutant: str, activity: str | None = None) -> float:
    """One total of the annual emissions in t/y. The generators have one for each activity."""
    return next(a["t_per_year"] for a in annual
                if a["source"].startswith(source) and a["pollutant"] == pollutant and activity in (None, a["activity"]))


def _annual_sheet(wb, engine_rates: dict[str, str], boiler_rates: dict[str, str], n_engines: str) -> Expected:
    """Annual totals: rate x s/h x hours x units / g per tonne. Hours are inputs, shown in blue.

    ``engine_rates`` and ``boiler_rates`` name the cell of each rate, the
    second with none in a case without a boiler, and ``n_engines`` the cell of
    the number of engines.
    """
    ws = _sheet(wb, "Annual", [34, 44, 12, 14, 14, 12, 14])
    _header(ws, 1, ["Source", "Activity", "Pollutant", "Rate (g/s)", "Hours per unit", "Units", "t per year"])
    site, annual = config.site(), inventory.annual_emissions()
    engines = "generator" if len(site["generator"]["unit"]) == 1 else "generators"
    lines: list[tuple] = [(engines, activity, p, f"={cell}", hours, f"={n_engines}")
                          for p, cell in engine_rates.items() for activity, hours in inventory.generator_activities()]
    totals = [_tonnes(annual, engines, p, activity) for _, activity, p, *_ in lines]
    lines += [("boiler", "full firing, bound", p, f"={cell}", float(site["scenarios"]["boiler_hours_per_year"]), 1) for p, cell in boiler_rates.items()]
    totals += [_tonnes(annual, "boiler", p) for p in boiler_rates]
    to_t = _lit(units.G_PER_TONNE)
    for r, line in enumerate(lines, start=2):
        for i, v in enumerate([*line, f"=D{r}*{S_PER_H}*E{r}*F{r}/{to_t}"], start=1):
            ws.cell(r, i, v).font = INPUT if i == 5 else PLAIN
        ws.cell(r, 7).number_format = "0.00000"
    return {("Annual", f"G{r}"): total for r, total in enumerate(totals, start=2)}


def _record_sheets(wb) -> None:
    """Evidence and documents, copied as recorded."""
    for name, file, widths in [("Evidence", "evidence_register.csv", [10, 26, 8, 10, 22, 30, 52, 14, 28, 60]),
                               ("Documents", "documents.csv", [14, 70, 34, 26, 70, 14, 70])]:
        ws = _sheet(wb, name, widths)
        rows = config.read_csv(config.INVENTORY / file)
        _header(ws, 1, list(rows[0].keys()))
        for i, row in enumerate(rows, start=2):
            for j, value in enumerate(row.values(), start=1):
                ws.cell(i, j, value).font = PLAIN


def _set_properties(wb) -> None:
    """The author and the title only. Every other field the library fills is cleared."""
    wb.properties.creator = author()
    wb.properties.lastModifiedBy = author()
    wb.properties.title = title()
    for field in ("subject", "description", "keywords", "category", "contentStatus", "version", "identifier", "language"):
        setattr(wb.properties, field, None)


def build_file() -> dict:
    """Write the workbook with formulas and return the values each checked cell must hold.

    The keys of the returned dictionary are (sheet, cell); the values are the
    inventory module's own numbers for those cells, in the cell's unit.
    """
    site = config.site()
    gen = site["generator"]
    reg = inventory.register()
    wb = Workbook()
    wb.remove(wb.active)
    _read_me_sheet(wb, len(gen["unit"]))
    ref = _constants_sheet(wb, site)
    engine_rates, engine_cells = _generator_sheet(wb, reg, ref, gen["loads_percent"])
    boiler_rates, boiler_cells = _boiler_sheet(wb, reg, ref, site["boiler"]["id"]) if inventory.has_boiler() else ({}, {})
    annual_cells = _annual_sheet(wb, engine_rates, boiler_rates, ref["N_GENERATORS"])
    _record_sheets(wb)
    _set_properties(wb)
    path().parent.mkdir(parents=True, exist_ok=True)
    wb.save(path())
    return engine_cells | boiler_cells | annual_cells


# PowerShell run by final_save: Excel opens the file, recalculates every
# formula, sets the document properties and saves. __PATH__, __AUTHOR__ and
# __TITLE__ are replaced by quoted texts before the script runs.
FINAL_SAVE = r"""
$ErrorActionPreference = 'Stop'
$xl = New-Object -ComObject Excel.Application
$xl.Visible = $false; $xl.DisplayAlerts = $false
try {
  $wb = $xl.Workbooks.Open(__PATH__)
  $xl.CalculateFull()
  $props = $wb.BuiltinDocumentProperties
  $flags = [System.Reflection.BindingFlags]
  function SetProp($name, $value) {
    $item = [System.__ComObject].InvokeMember('Item', $flags::GetProperty, $null, $props, @($name))
    [System.__ComObject].InvokeMember('Value', $flags::SetProperty, $null, $item, @($value))
  }
  SetProp 'Author' __AUTHOR__
  SetProp 'Title' __TITLE__
  foreach ($name in 'Subject','Keywords','Comments','Category','Manager','Company') {
    try { SetProp $name '' } catch { }
  }
  $wb.Worksheets.Item(1).Activate()
  $wb.Save(); $wb.Close($false)
} finally { $xl.Quit(); [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($xl) }
"""


def _quoted(text: str) -> str:
    """A text as a PowerShell string that is taken as it stands.

    PowerShell ends such a string at a straight or a curly apostrophe, and a
    doubled one is part of the text.
    """
    return "'" + re.sub("(['\u2018-\u201b])", r"\1\1", text) + "'"


def _save_script() -> str:
    """``FINAL_SAVE`` with the workbook's path, author and title."""
    texts = {"__PATH__": str(path()), "__AUTHOR__": author(), "__TITLE__": title()}
    return re.sub("|".join(texts), lambda found: _quoted(texts[found.group()]), FINAL_SAVE)


def final_save() -> None:
    """Let Excel recalculate every formula and make the final save."""
    script = _save_script()
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, capture_output=True, text=True)
    strip_local_path()


def strip_local_path() -> None:
    """Remove the folder path that Excel writes into the workbook part when it saves."""
    import shutil
    book = path()
    temporary = book.with_suffix(".tmp")
    with zipfile.ZipFile(book) as source, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/workbook.xml":
                # Excel keeps the folder it saved from in an x15ac:absPath element inside mc:AlternateContent.
                text = data.decode("utf-8")
                text = re.sub(r"<mc:AlternateContent[^>]*>\s*<mc:Choice[^>]*>\s*<x15ac:absPath[^>]*/>\s*</mc:Choice>\s*</mc:AlternateContent>", "", text)
                data = text.encode("utf-8")
            target.writestr(item, data)
    shutil.move(str(temporary), str(book))


def verify(expected: dict) -> tuple[int, float, list[str]]:
    """Compare the saved cell values with the independent values, and inspect the file's properties.

    Returns the count of cells compared, the largest relative difference
    outside the Annual sheet, and a list of problems (empty when the file
    passes).
    """
    wb = load_workbook(path(), data_only=True)
    settings, owner = config.load("inventory")["workbook"], author()
    rel_tol, annual_abs_tol = settings["rel_tol"], settings["annual_abs_tol"]
    worst, problems = 0.0, []

    # Saved values against the script. Annual rows are compared within an absolute band,
    # because the script rounds them to five decimals and the workbook does not.
    for (sheet, cell), value in expected.items():
        saved = wb[sheet][cell].value
        if saved is None:
            problems.append(f"{sheet}!{cell} holds no saved value")
            continue
        scale = max(abs(value), 1e-12)                  # guard against a zero expected value
        tolerance = rel_tol if sheet != "Annual" else annual_abs_tol / scale
        diff = abs(float(saved) - value) / scale
        worst = max(worst, diff if sheet != "Annual" else 0.0)
        if diff > tolerance:
            problems.append(f"{sheet}!{cell}: workbook {saved}, script {value}")

    # The file itself: no local paths, no library names in the properties, the owner as author,
    # no custom properties and no comments.
    with zipfile.ZipFile(path()) as archive:
        core = archive.read("docProps/core.xml").decode("utf-8")
        app = archive.read("docProps/app.xml").decode("utf-8")
        parts = archive.namelist()
        for part in parts:
            if part.endswith((".xml", ".rels")):
                text = archive.read(part).decode("utf-8", errors="replace")
                if "absPath" in text or ":\\" in text or "Users\\" in text:
                    problems.append(f"{part} holds a local path")
    for needle in ("openpyxl", "python"):
        if needle in (core + app).lower():
            problems.append(f"file properties mention {needle}")
    properties = {item.tag.rpartition("}")[2]: item.text for item in ElementTree.fromstring(core)}     # by name, without the namespace
    if properties.get("creator") != owner or properties.get("lastModifiedBy") != owner:
        problems.append("author or last author is not the owner")
    if any(p.startswith("docProps/custom") or "comments" in p.lower() for p in parts):
        problems.append("custom properties or comments are present")
    return len(expected), worst, problems


def build() -> None:
    """Write the workbook, let Excel save it, and stop with an error if the check finds a problem."""
    expected = build_file()
    final_save()
    count, worst, problems = verify(expected)
    print(f"workbook: {path().name}: {count} cells compared with the script, largest relative difference {worst:.1e}")
    for p in problems:
        print(f"workbook: PROBLEM: {p}")
    if problems:
        raise SystemExit(1)
