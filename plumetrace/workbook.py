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

import subprocess
import zipfile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from . import config, inventory, units

# Usual full-load fuel consumption of a large diesel engine, g/kWh, quoted beside the workbook's result (config/checks.toml).
_BSFC_TYPICAL = config.load("checks")["hand_calculations"]["bsfc_typical_g_per_kwh"]

_PROJECT = config.site()["project"]
_CFG = config.load("inventory")["workbook"]
PATH = config.INVENTORY / _CFG["file"].format(name=_PROJECT["name"])
TITLE = _CFG["title"].format(name=_PROJECT["name"])
AUTHOR = _PROJECT["author"]

# Cell styles: blue for inputs, black for formulas.
INPUT = Font(name="Calibri", size=11, color="1F4E9E")
PLAIN = Font(name="Calibri", size=11)
BOLD = Font(name="Calibri", size=11, bold=True)
NOTE = Font(name="Calibri", size=10, color="666666")
HEAD = PatternFill("solid", fgColor="EEF1F5")

_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"]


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


def build_file() -> dict:
    """Write the workbook with formulas and return the values each checked cell must hold.

    The keys of the returned dictionary are (sheet, cell); the values are the
    inventory module's own numbers for those cells, in the cell's unit.
    """
    site = config.site()
    reg = inventory.register()
    gen, boil, ct = site["generator"], site["boiler"], site["cooling_tower"]
    loads = gen["loads_percent"]
    src_gen = inventory.GEN_SOURCE
    gen_pollutants = inventory.GEN_POLLUTANTS
    boiler_pollutants = inventory.BOILER_POLLUTANTS
    point = str(inventory.SINGLE_POINT)
    s_per_h = _lit(units.SECONDS_PER_HOUR)
    expected: dict[tuple[str, str], float] = {}
    wb = Workbook()
    wb.remove(wb.active)

    # Read me: what the file is and how to read it.
    ws = _sheet(wb, "Read me", [110])
    lines = [
        TITLE,
        f"Hypothetical site: {_count(len(gen['unit']))} standby diesel generator sets, one natural gas boiler, one wet cooling tower.",
        "Blue cells are inputs, copied from the evidence register (sheet Evidence) or the case definition (sheet Constants).",
        "Black cells are formulas. Each derived number can be traced to its inputs in the sheet.",
        "Sheets: Constants, Generator (by load), Boiler, Cooling tower, Annual, Evidence, Documents.",
        "Rates in g/s feed the dispersion model. Annual totals in t/y use the hours stated beside them.",
        "The generator rates are nominal data-sheet values at one load. They are not guaranteed values.",
        "Modelled results built on this inventory describe a hypothetical site and are not a compliance demonstration.",
    ]
    for i, text in enumerate(lines, start=1):
        ws.cell(i, 1, text).font = BOLD if i == 1 else PLAIN

    # Constants: conversions from units.py and case values from site.toml, each named for the formulas.
    ws = _sheet(wb, "Constants", [44, 16, 16, 70])
    _header(ws, 1, ["Constant", "Value", "Unit", "Note"])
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
        ("BOILER_MW", boil["heat_input_mw_hhv"], "MW", "heat input, higher heating value"),
        ("GAS_HHV", boil["natural_gas_hhv_btu_per_scf"], "Btu/scf", "basis of the AP-42 factors"),
        ("BOILER_O2", boil["excess_o2_percent_dry"], "% dry", "flue gas oxygen, case definition"),
        ("BOILER_T", boil["stack_temperature_k"], "K", "stack temperature, case definition"),
        ("BOILER_STACK_D", boil["stack_diameter_m"], "m", "case definition"),
        ("CT_FLOW", ct["circulating_flow_m3_per_h"], "m3/h", "circulating water, case definition"),
        ("CT_TDS", ct["total_dissolved_solids_mg_per_l"], "mg/L", "assumed water quality"),
    ]
    ref = {}                                            # constant name -> absolute cell reference
    for i, (name, value, unit, note) in enumerate(constants, start=2):
        ws.cell(i, 1, name).font = PLAIN
        ws.cell(i, 2, float(value)).font = INPUT
        ws.cell(i, 3, unit).font = PLAIN
        ws.cell(i, 4, note).font = PLAIN
        ref[name] = f"Constants!$B${i}"

    # Generator, one column per load. Rows 3 to 6 are data-sheet inputs; the
    # factor, rate and kg/h blocks follow, each as long as the pollutant list.
    ws = _sheet(wb, "Generator", [46] + [13] * len(loads) + [12, 60])
    _header(ws, 1, ["One generator set, by load"] + [f"{l}%" for l in loads] + ["Unit", "Source or formula"])
    cols = [get_column_letter(2 + i) for i in range(len(loads))]
    n = len(gen_pollutants)
    r_factor = 7                                        # first factor row
    r_kw = r_factor + n + 1                             # kW, L/h, kg/h and fuel consumption rows
    r_rate = r_kw + 5                                   # g/s rows; SO2 follows the factor-based rates
    r_so2 = r_rate + n
    r_kgh = r_so2 + 2                                   # kg/h of every g/s row
    r_exhaust = r_kgh + n + 2                           # flow, temperature, velocity

    def val(parameter):
        """Data-sheet values of one register parameter, one per load."""
        return [float(reg[(src_gen, parameter, str(l))]["value"]) for l in loads]

    _row(ws, 3, "Brake power", val("brake_power"), "bhp", "data sheet", True, "0")
    _row(ws, 4, "Fuel rate", val("fuel_rate"), "US gal/h", "data sheet", True, "0.0")
    _row(ws, 5, "Exhaust flow, actual", val("exhaust_flow"), "acfm", "data sheet", True, "0")
    _row(ws, 6, "Exhaust temperature", val("exhaust_temperature"), "degF", "data sheet", True, "0")
    for r, p in zip(range(r_factor, r_factor + n), gen_pollutants):
        _row(ws, r, f"{p} factor", val(p), "g/bhp-h", "data sheet, nominal", True, "0.00")
    _row(ws, r_kw, "Brake power", [f"={c}3*{ref['BHP_TO_KW']}" for c in cols], "kW", "bhp x kW/bhp", fmt="0.0")
    _row(ws, r_kw + 1, "Fuel rate", [f"={c}4*{ref['GAL_TO_L']}" for c in cols], "L/h", "gal/h x L/gal", fmt="0.0")
    _row(ws, r_kw + 2, "Fuel rate", [f"={c}{r_kw + 1}*{ref['FUEL_DENSITY']}" for c in cols], "kg/h", "L/h x density", fmt="0.0")
    _row(ws, r_kw + 3, "Specific fuel consumption", [f"={c}{r_kw + 2}*{_lit(units.G_PER_KG)}/{c}{r_kw}" for c in cols], "g/kWh",
         f"cross-check: about {_BSFC_TYPICAL[0]:g} to {_BSFC_TYPICAL[1]:g} near full load", fmt="0.0")
    for r, (p, src) in zip(range(r_rate, r_so2), zip(gen_pollutants, range(r_factor, r_factor + n))):
        _row(ws, r, f"{p} rate", [f"={c}{src}*{c}3/{s_per_h}" for c in cols], "g/s", f"factor x brake power / {s_per_h}")
    # Sulphur balance: kg/h x mg/kg x kg/mg x SO2/S x g/kg / s/h.
    _row(ws, r_so2, "SO2 rate",
         [f"={c}{r_kw + 2}*{ref['FUEL_SULPHUR']}*{_lit(units.KG_PER_MG)}*{ref['M_SO2']}/{ref['M_S']}*{_lit(units.G_PER_KG)}/{s_per_h}"
          for c in cols],
         "g/s", f"fuel x sulphur content x {units.M_SO2}/{units.M_S}", fmt="0.000000")
    to_kg_h = _lit(units.KG_PER_H_PER_G_PER_S)
    for r, src in zip(range(r_kgh, r_kgh + n + 1), range(r_rate, r_so2 + 1)):
        _row(ws, r, ws.cell(src, 1).value, [f"={c}{src}*{to_kg_h}" for c in cols], "kg/h", f"g/s x {to_kg_h}")
    _row(ws, r_exhaust, "Exhaust flow, actual", [f"={c}5*{ref['CFM_TO_M3S']}" for c in cols], "m3/s", f"acfm x {units.FT_TO_M}^3 / 60")
    _row(ws, r_exhaust + 1, "Exhaust temperature", [f"=({c}6-32)*5/9+{_lit(units.K_AT_0C)}" for c in cols], "K", "", fmt="0.00")
    _row(ws, r_exhaust + 2, "Exit velocity", [f"={c}{r_exhaust}/(PI()*{ref['GEN_STACK_D']}^2/4)" for c in cols], "m/s",
         "flow / stack area", fmt="0.000")
    gen_rate_rows = dict(zip(gen_pollutants + ["SO2"], range(r_rate, r_so2 + 1)))
    for i, load in enumerate(loads):
        case = inventory.generator_case(load)
        for p, r in gen_rate_rows.items():
            expected[("Generator", f"{cols[i]}{r}")] = case["rates_g_per_s"][p]
        expected[("Generator", f"{cols[i]}{r_exhaust}")] = case["flow_m3_per_s"]
        expected[("Generator", f"{cols[i]}{r_exhaust + 1}")] = case["temperature_k"]
        expected[("Generator", f"{cols[i]}{r_exhaust + 2}")] = case["velocity_m_per_s"]

    # Boiler: heat input and fuel, AP-42 factors and rates, then the Method 19 flue gas volume.
    ws = _sheet(wb, "Boiler", [50, 16, 16, 70])
    _header(ws, 1, ["Natural gas boiler, full firing", "Value", "Unit", "Source or formula"])
    b = inventory.boiler_case()
    nb = len(boiler_pollutants)
    rb_factor = 6
    rb_rate = rb_factor + nb + 1
    rb_flue = rb_rate + nb + 1                          # Fd row; Fw and the flue gas rows follow
    o2_air = _lit(units.O2_AIR_PERCENT_DRY)
    _row(ws, 3, "Heat input", [f"={ref['BOILER_MW']}*{ref['MW_TO_MMBTU_H']}"], "MMBtu/h", f"MW x {units.MW_TO_MMBTU_PER_H:.4f}", fmt="0.000")
    _row(ws, 4, "Fuel use", [f"=B3*{_lit(units.BTU_PER_MMBTU)}/{ref['GAS_HHV']}"], "scf/h", "heat input / heating value", fmt="0")
    for r, p in zip(range(rb_factor, rb_factor + nb), boiler_pollutants):
        _row(ws, r, f"{p} factor", [float(reg[(boil["id"], p, point)]["value"])], "lb/1e6 scf", "AP-42 section 1.4", True, "0.0")
    for r, src, p in zip(range(rb_rate, rb_rate + nb), range(rb_factor, rb_factor + nb), boiler_pollutants):
        _row(ws, r, f"{p} rate", [f"=B{src}*B4/{_lit(units.SCF_PER_MMSCF)}*{ref['LB_TO_G']}/{s_per_h}"], "g/s",
             f"factor x fuel x g/lb / {s_per_h}", fmt="0.000000")
        expected[("Boiler", f"B{r}")] = b["rates_g_per_s"][p]
    _row(ws, rb_flue, "Dry F factor", [float(reg[(boil["id"], "Fd", point)]["value"])], "dscf/MMBtu", "EPA Method 19, 0% oxygen", True, "0")
    _row(ws, rb_flue + 1, "Wet F factor", [float(reg[(boil["id"], "Fw", point)]["value"])], "wscf/MMBtu", "EPA Method 19, 0% oxygen", True, "0")
    _row(ws, rb_flue + 2, "Dry flue gas at the stated oxygen", [f"=B{rb_flue}*{o2_air}/({o2_air}-{ref['BOILER_O2']})"], "dscf/MMBtu",
         f"Fd x {o2_air} / ({o2_air} - O2)", fmt="0.0")
    _row(ws, rb_flue + 3, "Wet flue gas at the stated oxygen", [f"=B{rb_flue + 1}+(B{rb_flue + 2}-B{rb_flue})"], "wscf/MMBtu",
         "Fw plus the dry excess air", fmt="0.0")
    _row(ws, rb_flue + 4, "Flue gas flow at 20 degC", [f"=B{rb_flue + 3}*B3*{ref['SCF_TO_M3']}/{s_per_h}"], "m3/s", "wet, standard temperature")
    _row(ws, rb_flue + 5, "Flue gas flow at stack temperature", [f"=B{rb_flue + 4}*{ref['BOILER_T']}/{ref['T_STD_K']}"], "m3/s", "actual wet volume")
    _row(ws, rb_flue + 6, "Exit velocity", [f"=B{rb_flue + 5}/(PI()*{ref['BOILER_STACK_D']}^2/4)"], "m/s", "flow / stack area", fmt="0.000")
    expected[("Boiler", f"B{rb_flue + 5}")] = b["flow_m3_per_s"]
    expected[("Boiler", f"B{rb_flue + 6}")] = b["velocity_m_per_s"]

    # Cooling tower: drift fraction of the circulating flow, and the solids it carries.
    ws = _sheet(wb, "Cooling tower", [50, 16, 26, 70])
    _header(ws, 1, ["Wet cooling tower, drift", "Value", "Unit", "Source or formula"])
    c = inventory.cooling_tower_case()
    _row(ws, 3, "Total liquid drift", [float(reg[(ct["id"], "drift", point)]["value"])], "% of circulating flow",
         "AP-42 section 13.4, induced draft", True, "0.000")
    _row(ws, 4, "Drift", [f"={ref['CT_FLOW']}*B3/{_lit(units.PERCENT)}"], "m3/h", "circulating flow x drift fraction", fmt="0.0000")
    _row(ws, 5, "PM in drift", [f"=B4*{ref['CT_TDS']}/{s_per_h}"], "g/s", f"drift x dissolved solids (mg/L equals g/m3) / {s_per_h}", fmt="0.000000")
    expected[("Cooling tower", "B5")] = c["rates_g_per_s"]["PM"]

    # Annual totals: rate x s/h x hours x units / g per tonne. Hours are inputs, shown in blue.
    ws = _sheet(wb, "Annual", [34, 44, 12, 14, 14, 12, 14])
    _header(ws, 1, ["Source", "Activity", "Pollutant", "Rate (g/s)", "Hours per unit", "Units", "t per year"])
    r = 2
    full = cols[loads.index(inventory.ANNUAL_LOAD)]     # the Generator column of the annual load
    annual = inventory.annual_emissions()
    sc = site["scenarios"]
    to_t = _lit(units.G_PER_TONNE)
    for p, src in gen_rate_rows.items():
        for activity, hours in inventory.generator_activities():
            row = ["generators", activity, p, f"=Generator!{full}{src}", hours, f"={ref['N_GENERATORS']}",
                   f"=D{r}*{s_per_h}*E{r}*F{r}/{to_t}"]
            for i, v in enumerate(row, start=1):
                ws.cell(r, i, v).font = INPUT if i == 5 else PLAIN
            ws.cell(r, 7).number_format = "0.00000"
            expected[("Annual", f"G{r}")] = next(a["t_per_year"] for a in annual if a["source"].startswith("generators")
                                                 and a["activity"] == activity and a["pollutant"] == p)
            r += 1
    for p, src in zip(boiler_pollutants, range(rb_rate, rb_rate + nb)):
        row = ["boiler", "full firing, bound", p, f"=Boiler!B{src}", float(sc["boiler_hours_per_year"]), 1,
               f"=D{r}*{s_per_h}*E{r}*F{r}/{to_t}"]
        for i, v in enumerate(row, start=1):
            ws.cell(r, i, v).font = INPUT if i == 5 else PLAIN
        ws.cell(r, 7).number_format = "0.00000"
        expected[("Annual", f"G{r}")] = next(a["t_per_year"] for a in annual if a["source"] == "boiler" and a["pollutant"] == p)
        r += 1
    row = ["cooling tower", "drift", "PM", "='Cooling tower'!B5", float(ct["operating_hours_per_year"]), 1,
           f"=D{r}*{s_per_h}*E{r}*F{r}/{to_t}"]
    for i, v in enumerate(row, start=1):
        ws.cell(r, i, v).font = INPUT if i == 5 else PLAIN
    ws.cell(r, 7).number_format = "0.00000"
    expected[("Annual", f"G{r}")] = next(a["t_per_year"] for a in annual if a["source"] == "cooling tower")

    # Evidence and documents, copied as recorded.
    for name, file, widths in [("Evidence", "evidence_register.csv", [10, 26, 8, 10, 22, 30, 52, 14, 28, 60]),
                               ("Documents", "documents.csv", [14, 70, 34, 26, 70, 14, 70])]:
        ws = _sheet(wb, name, widths)
        rows = config.read_csv(config.INVENTORY / file)
        _header(ws, 1, list(rows[0].keys()))
        for i, row in enumerate(rows, start=2):
            for j, value in enumerate(row.values(), start=1):
                ws.cell(i, j, value).font = PLAIN

    # File properties: the author and the title only; every other field the library fills is cleared.
    wb.properties.creator = AUTHOR
    wb.properties.lastModifiedBy = AUTHOR
    wb.properties.title = TITLE
    for field in ("subject", "description", "keywords", "category", "contentStatus", "version", "identifier", "language"):
        setattr(wb.properties, field, None)
    PATH.parent.mkdir(parents=True, exist_ok=True)
    wb.save(PATH)
    return expected


# PowerShell run by final_save: Excel opens the file, recalculates every
# formula, sets the document properties and saves. __PATH__, __AUTHOR__ and
# __TITLE__ are replaced before the script runs.
FINAL_SAVE = r"""
$ErrorActionPreference = 'Stop'
$xl = New-Object -ComObject Excel.Application
$xl.Visible = $false; $xl.DisplayAlerts = $false
try {
  $wb = $xl.Workbooks.Open('__PATH__')
  $xl.CalculateFull()
  $props = $wb.BuiltinDocumentProperties
  $flags = [System.Reflection.BindingFlags]
  function SetProp($name, $value) {
    $item = [System.__ComObject].InvokeMember('Item', $flags::GetProperty, $null, $props, @($name))
    [System.__ComObject].InvokeMember('Value', $flags::SetProperty, $null, $item, @($value))
  }
  SetProp 'Author' '__AUTHOR__'
  SetProp 'Title' '__TITLE__'
  foreach ($name in 'Subject','Keywords','Comments','Category','Manager','Company') {
    try { SetProp $name '' } catch { }
  }
  $wb.Worksheets.Item(1).Activate()
  $wb.Save(); $wb.Close($false)
} finally { $xl.Quit(); [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($xl) }
"""


def final_save() -> None:
    """Let Excel recalculate every formula and make the final save."""
    script = FINAL_SAVE.replace("__PATH__", str(PATH)).replace("__AUTHOR__", AUTHOR).replace("__TITLE__", TITLE)
    subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script], check=True, capture_output=True, text=True)
    strip_local_path()


def strip_local_path() -> None:
    """Remove the folder path that Excel writes into the workbook part when it saves."""
    import re
    import shutil
    temporary = PATH.with_suffix(".tmp")
    with zipfile.ZipFile(PATH) as source, zipfile.ZipFile(temporary, "w", zipfile.ZIP_DEFLATED) as target:
        for item in source.infolist():
            data = source.read(item.filename)
            if item.filename == "xl/workbook.xml":
                # Excel keeps the folder it saved from in an x15ac:absPath element inside mc:AlternateContent.
                text = data.decode("utf-8")
                text = re.sub(r"<mc:AlternateContent[^>]*>\s*<mc:Choice[^>]*>\s*<x15ac:absPath[^>]*/>\s*</mc:Choice>\s*</mc:AlternateContent>", "", text)
                data = text.encode("utf-8")
            target.writestr(item, data)
    shutil.move(str(temporary), str(PATH))


def verify(expected: dict) -> tuple[int, float, list[str]]:
    """Compare the saved cell values with the independent values, and inspect the file's properties.

    Returns the count of cells compared, the largest relative difference
    outside the Annual sheet, and a list of problems (empty when the file
    passes).
    """
    wb = load_workbook(PATH, data_only=True)
    rel_tol, annual_abs_tol = _CFG["rel_tol"], _CFG["annual_abs_tol"]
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
    with zipfile.ZipFile(PATH) as archive:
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
    if f"<dc:creator>{AUTHOR}</dc:creator>" not in core or f"<cp:lastModifiedBy>{AUTHOR}</cp:lastModifiedBy>" not in core:
        problems.append("author or last author is not the owner")
    if any(p.startswith("docProps/custom") or "comments" in p.lower() for p in parts):
        problems.append("custom properties or comments are present")
    return len(expected), worst, problems


def build() -> None:
    """Write the workbook, let Excel save it, and stop with an error if the check finds a problem."""
    expected = build_file()
    final_save()
    count, worst, problems = verify(expected)
    print(f"workbook: {PATH.name}: {count} cells compared with the script, largest relative difference {worst:.1e}")
    for p in problems:
        print(f"workbook: PROBLEM: {p}")
    if problems:
        raise SystemExit(1)
