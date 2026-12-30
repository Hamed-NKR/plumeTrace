"""Result tables for the README and the method notes.

Tables in the Markdown files sit between marker comments and are rewritten
from the result files by ``python -m plumetrace tables``, so the prose pages
cannot drift from the result files. Numbers in the running text are not
covered. The checks verify that the tables are current.

Reads the result files under ``results/``, ``met/`` and ``models/``, the case
in ``config/site.toml`` and the pages with their tables in
``config/report.toml``. Writes the pages in place, and only those whose tables
differ from the result files.
"""

from __future__ import annotations

import re
from itertools import pairwise
from pathlib import Path

from . import config, inventory
from .schema import column_prefix
from .schema import load_text as load_text  # for the modules that take their words from here

CHECK_FILES = ("hand_checks.csv", "check_report.csv")      # result files that the check-report step writes

# Words for counts and ranks in table labels and result notes.
_COUNT_WORDS = ["no", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]
_ORDINAL_WORDS = ["", "first", "second", "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth", "tenth"]


def count_word(n: int) -> str:
    """A small count in words ("four"), or in figures from 13 on."""
    return _COUNT_WORDS[n] if 0 <= n < len(_COUNT_WORDS) else str(n)


def engines_text(count: int) -> str:
    """A number of generators in words, such as "four engines"."""
    return f"{count_word(count)} {'engine' if count == 1 else 'engines'}"


def boiler_on() -> str:
    """The end of a note on a scenario in which the boiler runs. It is empty for a case without a boiler."""
    return ", boiler on" if inventory.has_boiler() else ""


def factor_text(factor: float) -> str:
    """A comparison factor in words when it is a whole number ("two"), else in figures ("2.5")."""
    return count_word(int(factor)) if float(factor).is_integer() else f"{factor:g}"


def rank_words(rank: int) -> str:
    """A rank from the top in words: "highest", "second-highest", ..., "eighth-highest"."""
    if rank == 1:
        return "highest"
    return f"{_ORDINAL_WORDS[rank]}-highest" if rank < len(_ORDINAL_WORDS) else f"{rank}th-highest"


def _table(header: list[str], rows: list[list], align: str | None = None) -> str:
    """A Markdown table. ``align`` has one letter per column, "l" or "r"; by default only the first column is left-aligned."""
    align = align or "l" + "r" * (len(header) - 1)
    rule = ["---:" if a == "r" else "---" for a in align]
    lines = ["| " + " | ".join(header) + " |", "| " + " | ".join(rule) + " |"]
    lines += ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]
    return "\n".join(lines)


def _cap(text: str) -> str:
    """The text with its first letter in upper case and the rest untouched."""
    return text[:1].upper() + text[1:]


def _n(value, digits: int = 3) -> str:
    """A number with about three significant figures and thousands separators."""
    v = float(value)
    if v == 0:
        return "0"
    if abs(v) >= 1000:
        return f"{v:,.0f}"
    if abs(v) >= 100:
        return f"{v:.0f}"
    if abs(v) >= 10:
        return f"{v:.1f}"
    if abs(v) >= 1:
        return f"{v:.2f}"
    return f"{v:.{digits}g}"


def rates() -> str:
    """Generator rates and exhaust by load, then the boiler if the case has one."""
    site = config.site()
    rows = config.read_csv(config.RESULTS / "emission_rates.csv")
    stacks = {r["case"]: r for r in config.read_csv(config.RESULTS / "stack_parameters.csv")}
    out = []
    for case in [f"{load}% load" for load in site["generator"]["loads_percent"]]:    # case labels of the inventory step
        r = {x["pollutant"]: x for x in rows if x["case"] == case}
        s = stacks[case]
        out.append([case.replace(" load", ""), _n(r["NOx"]["g_per_s"]), _n(r["NOx"]["kg_per_h"]), _n(r["CO"]["g_per_s"]),
                    _n(r["PM"]["g_per_s"]), _n(r["SO2"]["g_per_s"], 2), f"{float(s['temperature_k']):.0f}", f"{float(s['velocity_m_per_s']):.1f}"])
    text = _table(["Load", "NOx (g/s)", "NOx (kg/h)", "CO (g/s)", "PM (g/s)", "SO2 (g/s)", "Exhaust (K)", "Exit velocity (m/s)"], out)
    if not inventory.has_boiler():
        return text
    boiler = {x["pollutant"]: x for x in rows if x["source"] == site["boiler"]["id"]}
    s = next(v for k, v in stacks.items() if k == "full firing")
    text += "\n\n" + _table(["Source", "NOx (g/s)", "CO (g/s)", "PM (g/s)", "SO2 (g/s)", "Exhaust (K)", "Exit velocity (m/s)"], [
        ["Boiler, full firing", _n(boiler["NOx"]["g_per_s"]), _n(boiler["CO"]["g_per_s"]), _n(boiler["PM"]["g_per_s"], 2),
         _n(boiler["SO2"]["g_per_s"], 2), f"{float(s['temperature_k']):.0f}", f"{float(s['velocity_m_per_s']):.1f}"]])
    return text


def evidence() -> str:
    """Data-sheet factors beside the engine standard and AP-42."""
    rows = [r for r in config.read_csv(config.RESULTS / "evidence_comparison.csv")]
    return _table(["Pollutant", "Quantity", "g/bhp-h", "What kind of number it is"],
                  [[r["pollutant"], r["quantity"], f"{float(r['g_per_bhp_h']):.2f}", r["kind"]] for r in rows], "llrl")


def annual() -> str:
    """Annual totals of the pollutants listed in ``config/report.toml``."""
    rows = config.read_csv(config.RESULTS / "annual_emissions.csv")
    return _table(["Source", "Activity", "Hours per unit and year", "Pollutant", "t/y"],
                  [[r["source"], r["activity"], f"{float(r['hours_per_unit_per_year']):.0f}", r["pollutant"], _n(r["t_per_year"], 2)]
                   for r in rows if r["pollutant"] in config.load("report")["annual"]["pollutants"]], "llrlr")


def hand_checks() -> str:
    """The hand calculations of the checks."""
    rows = config.read_csv(config.RESULTS / "hand_checks.csv")
    return _table(["Check", "Steps", "Result", "Expectation"], [[r["check"], r["steps"], r["result"], r["expectation"]] for r in rows], "llll")


def screening() -> str:
    """AERSCREEN results by load."""
    rows = config.read_csv(config.RESULTS / "screening_by_load.csv")
    return _table(["Load", "NOx (g/s)", "Exit velocity (m/s)", "Result per unit rate (µg/m³ per g/s)", "Highest 1-hour NOx (µg/m³)", "At (m)"],
                  [[f"{r['load_percent']}%", _n(r["nox_g_per_s"]), f"{float(r['exit_velocity_m_s']):.1f}", _n(r["per_unit_rate_ug_m3_per_g_s"]),
                    _n(r["max_1h_nox_ug_m3"]), f"{float(r['distance_m']):.0f}"] for r in rows])


def met_summary() -> str:
    """Hour accounting and completeness of the processed meteorology."""
    s = {r["quantity"]: r["value"] for r in config.read_csv(config.RESULTS / "met_summary.csv")}
    threshold = f"{config.load('meteorology')['completeness']['threshold_pct']:g}"     # % recovery of the BC guideline, formatted as met.py writes the key
    rows = [
        ["Hours expected and present", f"{int(s['hours_expected']):,} and {int(s['rows_in_file']):,}"],
        ["Calm hours", f"{int(s['calm_hours']):,} ({float(s['calm_pct']):.1f}%)"],
        ["Longest run of calm hours", f"{s['longest_calm_run_h']} h"],
        ["Hours AERMOD cannot model (missing data)", f"{int(s['missing_hours']):,} ({float(s['missing_pct']):.1f}%)"],
        ["Longest run of missing hours", f"{s['longest_missing_run_h']} h"],
        ["Hours modelled", f"{int(s['valid_model_hours']):,} ({float(s['valid_model_hours_pct']):.1f}%)"],
        ["Hours with cloud cover or temperature substituted by AERMET", f"{s['hours_with_cloud_cover_substituted']} and {s['hours_with_temperature_substituted']}"],
        [f"Months below {threshold}% recovery for any variable, soundings included",
         f"{s[f'months_below_{threshold}pct_any_variable']} (lowest value {float(s['lowest_monthly_completeness_pct']):.0f}%)"],
        ["Days without a morning sounding", s["days_without_a_sounding"]],
        ["Lowest wind speed above zero in the record", f"{float(s['lowest_nonzero_wind_speed_m_s']):.1f} m/s"],
    ]
    return _table(["Quantity", "Value"], rows, "ll")


def surface() -> str:
    """AERMET surface characteristics by season, and the main land cover types around each place."""
    rows = config.read_csv(config.MET / "surface_characteristics.csv")
    out = []
    for season in ["winter", "spring", "summer", "autumn"]:
        sub = [r for r in rows if r["season"] == season]
        z0 = [float(r["roughness_m"]) for r in sub]
        out.append([season, sub[0]["albedo"], sub[0][f"bowen_{config.load('landcover')['method']['moisture']}"], f"{min(z0):.3f} to {max(z0):.3f}"])
    shares = config.read_csv(config.RESULTS / "landcover_shares.csv")
    text = _table(["Season", "Albedo", "Bowen ratio", "Roughness by sector (m)"], out)
    for place in dict.fromkeys(r["place"] for r in shares):
        top = [r for r in shares if r["place"] == place and float(r["share"]) >= config.load("report")["surface"]["min_land_share"]]
        text += f"\n\nLand cover, {place}: " + ", ".join(f"{r['land_type']} {float(r['share']):.0%}" for r in top) + "."
    return text


def baseline() -> str:
    """Baseline station statistics by pollutant and year."""
    rows = config.read_csv(config.RESULTS / "baseline_station.csv")
    return _table(["Pollutant", "Year", "Data capture", "Valid days", "98th percentile of the daily 1-hour maximum", "98th percentile of the daily mean", "Annual mean"],
                  [[r["parameter"].replace("PM25", "PM2.5"), r["year"], f"{float(r['capture_pct']):.1f}%", r["valid_days"], _n(r["p98_daily_max_1h"]),
                    _n(r["p98_daily_mean"]), _n(r["annual_mean"])] for r in rows], "lrrrrrr")


def results(pollutant: str) -> str:
    """Summary rows of one pollutant; the NO2 table also carries the NOx diagnostic rows."""
    rows = [r for r in config.read_csv(config.RESULTS / "results_summary.csv") if r["pollutant"] in (pollutant, "NOx" if pollutant == "NO2" else pollutant)]
    out = []
    for r in rows:
        total = _n(r["total_ug_m3"]) if r["total_ug_m3"] else ""
        out.append([r["scenario"], r["statistic"], r["method"], _n(r["increment_ug_m3"]), _n(r["baseline_ug_m3"]) if r["baseline_ug_m3"] else "",
                    total, _n(r["objective_ug_m3"]) if r["objective_ug_m3"] else "",
                    f"{float(r['total_pct_of_objective']):,.0f}%" if r["total_pct_of_objective"] else "",
                    f"{float(r['distance_from_centre_m']):.0f} m, {r['kind'].split()[0]}"])
    return _table(["Scenario", "Statistic", "Method", "Increment", "Baseline", "Total", "Objective", "Total as share of objective", "Where"], out, "lllrrrrrl")


def scenario_labels(key: str = "label") -> dict[str, str]:
    """The labels of the scenarios by id, in the ``row_order`` of ``config/site.toml``.

    ``key`` is ``label`` for the figures or ``page_label`` for the pages, which
    a scenario leaves out when both read the same.
    """
    site, scenarios = config.site(), config.scenarios()
    engines = engines_text(len(site["generator"]["unit"]))
    return {name: _cap(scenarios[name].get(key, scenarios[name]["label"]).format(engines=engines, boiler=boiler_on()))
            for name in site["scenarios"]["row_order"]}


def headline() -> str:
    """The 1-hour NO2 rows shown in the README."""
    site = config.site()
    rows = [r for r in config.read_csv(config.RESULTS / "results_summary.csv") if r["objective"] == site["objectives_used"]["no2_1h"]]
    out = []
    for scenario, name in scenario_labels("page_label").items():
        for r in [x for x in rows if x["scenario"] == scenario]:
            out.append([name, METHODS[r["method"][:6]],             # "Tier 1" to "Tier 3"
                        _n(r["increment_ug_m3"]), _n(r["baseline_ug_m3"]), _n(r["total_ug_m3"]), f"{float(r['total_pct_of_objective']):,.0f}%"])
    return _table(["Case", "NO2 method", "Increment (µg/m³)", "Baseline (µg/m³)", "Total (µg/m³)", "Share of the objective"], out, "llrrrr")


def conditions() -> str:
    """Hour, meteorology and place of the controlling concentrations."""
    rows = config.read_csv(config.RESULTS / "controlling_conditions.csv")
    return _table(["Scenario", "Quantity", "Value (µg/m³)", "Date and hour ending", "Wind (m/s, from)", "Obukhov length (m, positive is stable)", "Mixing height (m)", "Where"],
                  [[r["scenario"], r["quantity"], _n(r["value_ug_m3"]), f"{r['date']}, {r['hour_ending']}:00",
                    f"{float(r['wind_speed_m_s']):.1f}, {float(r['wind_direction_deg']):.0f} deg", f"{float(r['monin_obukhov_m']):.0f}",
                    f"{float(r['mixing_height_m']):.0f}", f"({float(r['x_m']):.0f}, {float(r['y_m']):.0f}) m, {r['kind'].split()[0]}"] for r in rows], "llrlllll")


def check_summary() -> str:
    """Checks by group: how many were tested, how many passed, how many only report a value."""
    rows = config.read_csv(config.RESULTS / "check_report.csv")
    groups = dict.fromkeys(r["group"] for r in rows)

    def count(group: str, result: str) -> int:
        return sum(1 for r in rows if r["group"] == group and r["result"] == result)

    out = [[_cap(g), count(g, "pass") + count(g, "FAIL"), count(g, "pass"), count(g, "reported") or ""] for g in groups]
    return _table(["Group", "Checks", "Pass", "Values reported, not tested"], out, "lrrr")


def direct_checks() -> str:
    """The comparisons of the summed unit responses with AERMOD's own tables."""
    rows = [r for r in config.read_csv(config.RESULTS / "check_report.csv") if r["group"] == "direct AERMOD runs"]
    return _table(["Comparison with AERMOD's own table", "Result", "Detail"],
                  [[_cap(r["check"]) if r["check"][0].islower() else r["check"], r["result"], r["detail"].replace("ug/m3", "µg/m³")] for r in rows], "lll")


def baseline_methods() -> str:
    """The 1-hour NO2 totals by the fixed and the hour-of-day baseline methods."""
    names, tiers = scenario_labels("page_label"), METHODS
    rows = config.read_csv(config.RESULTS / "no2_baseline_methods.csv")
    return _table(["Case", "NO2 method", "Total, fixed baseline (µg/m³)", "Share of objective", "Total, hour-of-day baseline (µg/m³)", "Share of objective"],
                  [[names[r["scenario"]], tiers[r["no2_method"]], _n(r["total_fixed_baseline_ug_m3"]), f"{float(r['fixed_pct_of_objective']):,.0f}%",
                    _n(r["total_hour_of_day_baseline_ug_m3"]), f"{float(r['hour_of_day_pct_of_objective']):,.0f}%"] for r in rows], "llrrrr")


def _pairs_field(settings: dict) -> str:
    """Column of ``calpuff_comparison.csv`` and ``calpuff_carryover.csv`` with the share of pairs within the factor, as ``calpuff`` names it."""
    return f"pairs_within_factor_{settings['pair_factor']:g}_pct"


def calpuff_comparison() -> str:
    """AERMOD and CALPUFF side by side, one table per compared period; ratios to AERMOD in brackets."""
    rows = config.read_csv(config.RESULTS / "calpuff_comparison.csv")
    settings = config.load("calpuff")["comparison"]          # the rank and the factor of the headings
    pairs = _pairs_field(settings)
    years = count_word(len(config.site()["meteorology"]["years"])).capitalize()    # the first period is every model year

    def cell(r, key, ratio):
        return _n(r[key]) + (f" ({float(r[ratio]):.2f})" if r[ratio] else "")

    out = []
    for k, period in enumerate(dict.fromkeys(r["period"] for r in rows)):
        sub = [r for r in rows if r["period"] == period]
        out.append(f"**{_cap(period)}** ({int(sub[0]['hours']):,} hours)\n\n" + _table(
            ["Model", "Downwash", "Highest 1-hour NOx (µg/m³)",
             f"{years}-year 98th percentile statistic (µg/m³)" if k == 0 else f"{rank_words(settings['period_rank']).capitalize()} daily maximum (µg/m³)", "Mean over all receptors and hours (µg/m³)",
             f"Receptor-hours within a factor of {factor_text(settings['pair_factor'])}", "Correlation of receptor-hours", "Highest value in a calm hour (µg/m³)"],
            [[r["model"], r["downwash"], cell(r, "highest_1h", "ratio_highest"), cell(r, "statistic", "ratio_statistic"), cell(r, "mean", "ratio_mean"),
              f"{float(r[pairs]):.0f}%" if r[pairs] else "",
              f"{float(r['correlation_of_pairs']):.2f}" if r["correlation_of_pairs"] else "",
              _n(r["highest_in_calm_hours"]) if r["highest_in_calm_hours"] else ("not modelled" if r["model"] == "AERMOD" else "")] for r in sub], "llrrrrrr"))
    return "\n\n".join(out)


def calpuff_alignment() -> str:
    """Correlation of the two models' fields with CALPUFF shifted by whole hours."""
    rows = config.read_csv(config.RESULTS / "calpuff_alignment.csv")
    return _table(["CALPUFF hour minus AERMOD hour", "Correlation of the two models' concentrations over all receptors and hours"],
                  [[f"{int(r['calpuff_hour_minus_aermod_hour']):+d}" if int(r["calpuff_hour_minus_aermod_hour"]) else "0",
                    f"{float(r['correlation_of_fields']):.3f}"] for r in rows], "rr")


def calpuff_carryover() -> str:
    """CALPUFF against AERMOD by downwash option and by the hours used."""
    rows = config.read_csv(config.RESULTS / "calpuff_carryover.csv")
    settings = config.load("calpuff")["comparison"]
    pairs = _pairs_field(settings)
    return _table(["Downwash", "Hours used", "Hours", "Highest hour, ratio to AERMOD", "Mean, ratio to AERMOD", f"Receptor-hours within a factor of {factor_text(settings['pair_factor'])}"],
                  [[r["downwash"], _cap(r["hours"]), f"{int(r['hours_compared']):,}", f"{float(r['ratio_highest']):.2f}", f"{float(r['ratio_mean']):.2f}",
                    f"{float(r[pairs]):.0f}%"] for r in rows], "llrrrr")


def calpuff_numerics() -> str:
    """Numerical quantities of the CALPUFF comparison."""
    rows = config.read_csv(config.RESULTS / "calpuff_numerics.csv")
    return _table(["Quantity", "Value"], [[_cap(r["quantity"]).replace("ug/m3", "µg/m³"), f"{float(r['value']):,.3g}"] for r in rows], "lr")


def calpuff_prime_runs() -> str:
    """How far each CALPUFF run with PRIME downwash got."""
    rows = config.read_csv(config.RESULTS / "calpuff_prime_runs.csv")
    return _table(["Run", "Hours completed", "How it ended"], [[r["run"], r["hours_completed"], _cap(r["how_it_ended"])] for r in rows], "lll")


def calpuff_hours() -> str:
    """Hour accounting of the CALPUFF comparison."""
    rows = config.read_csv(config.RESULTS / "calpuff_hours.csv")
    return _table(["Quantity", "Hours"], [[_cap(r["quantity"]), f"{int(r['value']):,}"] for r in rows], "lr")


def calpuff_mass() -> str:
    """Mass balance of the CALPUFF runs by year."""
    rows = config.read_csv(config.RESULTS / "calpuff_mass_balance.csv")
    return _table(["Downwash", "Year", "Hours", "Emitted by the model (t)", "Rate times hours (t)", "Advected out (t)", "Left in the domain at the end (kg)"],
                  [[r["downwash"], r["year"], f"{int(r['hours']):,}", r["emitted_t"], r["expected_t"], r["advected_out_t"], r["left_in_domain_at_end_kg"]]
                   for r in rows], "lrrrrrr")


def calpuff_settings() -> str:
    """The CALPUFF control parameters, as listed in ``models/calpuff/settings.csv``."""
    rows = config.read_csv(config.MODELS / "calpuff" / "settings.csv")
    return _table(["Parameter", "Value", "Meaning here"], [[f"`{r['parameter']}`", r["value"], r["note"]] for r in rows], "lll")


def completeness() -> str:
    """What the months below the recovery rule could change in the 1-hour statistic."""
    rows = config.read_csv(config.RESULTS / "completeness_consequence.csv")
    return _table(["Quantity", "Value"], [[_cap(r["quantity"]), (_n(r["value"]) if r["unit"] == "ug/m3" else r["value"]) + " " + ("day" if r["unit"] == "days" and r["value"] == "1" else UNITS.get(r["unit"], r["unit"]))]
                                          for r in rows], "lr")


def sensitivity_column(column: dict) -> str:
    """The start of the column names of one number in ``sensitivity.csv``, from its entry in ``config/sensitivity.toml``."""
    return f"{column_prefix(column['scenario'])}_{column['statistic']}"


def sensitivity_rows() -> list[dict]:
    """The saved sensitivity cases, the base case first. Stops when the table was made for other columns than those of the configuration."""
    path = config.RESULTS / "sensitivity.csv"
    rows = config.read_csv(path)
    if not rows or rows[0]["case"] != "base":
        raise config.DataError(f"{path} does not start with the base case. Run the sensitivity step again")
    for column in config.load("sensitivity")["columns"]:
        if not {f"{sensitivity_column(column)}_ug_m3", f"{sensitivity_column(column)}_change_pct"} <= rows[0].keys():
            raise config.DataError(f"{path} has no columns for {column['name']!r} of config/sensitivity.toml. Run the sensitivity step again")
    return rows


def sensitivity() -> str:
    """The sensitivity cases, each value with its change from the base case."""
    path = config.RESULTS / "sensitivity.csv"
    if not path.exists():
        return "_Not run._"

    def cell(r, key):
        change = r[f"{key}_change_pct"]                         # empty when the base value is zero
        shown = change and r["case"] != "base" and abs(float(change)) >= config.load("report")["sensitivity"]["min_change_pct_shown"]
        return _n(r[f"{key}_ug_m3"]) + (f" ({float(change):+.0f}%)" if shown else "")

    columns = {sensitivity_column(column): column["heading"] for column in config.load("sensitivity")["columns"]}
    return _table(["Case", "What changes", *columns.values()],
                  [[r["case"], r["what_changes"], *(cell(r, key) for key in columns)] for r in sensitivity_rows()], "ll" + "r" * len(columns))


# Unit spelling in the pages, the NO2 method labels by tier, and the table function of each marker name.
UNITS = {"ug/m3": "µg/m³"}
METHODS = {"Tier 1": "Tier 1, total conversion", "Tier 2": "Tier 2, BC ARM2 curve", "Tier 3": "Tier 3, ozone-limiting method"}
BLOCKS = {"calpuff_alignment": calpuff_alignment, "calpuff_carryover": calpuff_carryover, "calpuff_numerics": calpuff_numerics, "calpuff_comparison": calpuff_comparison, "calpuff_prime_runs": calpuff_prime_runs, "calpuff_hours": calpuff_hours, "calpuff_mass": calpuff_mass,
          "calpuff_settings": calpuff_settings, "baseline_methods": baseline_methods, "completeness": completeness, "rates": rates, "evidence": evidence, "annual": annual, "hand_checks": hand_checks, "screening": screening,
          "met_summary": met_summary, "surface": surface, "baseline": baseline, "results_no2": lambda: results("NO2"),
          "results_pm": lambda: results("PM2.5"), "headline": headline, "conditions": conditions,
          "check_summary": check_summary, "direct_checks": direct_checks, "sensitivity": sensitivity}
MARK = re.compile(r"(<!-- table:(\w+) -->\n)(.*?)(<!-- /table -->)", re.S)
# Any marker of a table block. One that is written in another way than the first two alternatives has no name.
MARKER = re.compile(r"(?P<opens><!-- table:(?P<name>\w+) -->\n)|(?P<closes><!-- /table -->)|<!--\s*(?:/\s*table|table\s*:\s*\S+?)\s*-->")


def _filled(block: re.Match) -> str | None:
    """One table block filled from the result files, or None when ``check-report`` has yet to write its file.

    Any other missing result file is an error.
    """
    try:
        return block.group(1) + BLOCKS[block.group(2)]() + "\n" + block.group(4)
    except FileNotFoundError as error:
        if Path(error.filename).name not in CHECK_FILES:
            raise
        return None


def render(text: str) -> str:
    """The text with every table block filled from the result files. The text between blocks is kept.

    A table of the checks stays as it is until ``check-report`` has written
    its file, so that the steps of a new case can run in order.
    """
    return MARK.sub(lambda m: _filled(m) or m.group(), text)


def _block_is_current(block: re.Match) -> bool:
    """True when one table block equals its result files.

    While a file saved by the checks is missing, an empty block waits for
    ``check-report`` and a filled one is stale.
    """
    filled = _filled(block)
    return not block.group(3) if filled is None else filled == block.group()


def _wrong_blocks(text: str, tables: list[str]) -> str:
    """How the table blocks of a page differ from the tables listed for it, or an empty text.

    A block is an opening marker with a closing one as the next marker. One
    that was deleted or changed takes its block out of the page, and filling a
    block with another marker inside would overwrite the text around it.
    """
    markers = list(MARKER.finditer(text))
    found = [first["name"] for first, second in pairwise(markers) if first["opens"] and second["closes"]]
    missing = [name for name in tables if name not in found]
    extra = [name for k, name in enumerate(found) if name not in tables or name in found[:k]]
    parts = [("no complete block for ", missing), ("one block too many for ", extra)]
    if not missing and not extra and len(markers) != 2 * len(found):
        return "a table marker without its partner"
    return " and ".join(words + ", ".join(names) for words, names in parts if names)


def _is_current(path: Path, tables: list[str]) -> bool:
    """True when a page is there, holds the tables listed for it and each of them equals the result files."""
    if not path.exists():
        return False
    text = path.read_text(encoding="utf-8")
    if _wrong_blocks(text, tables):
        return False
    # Every block is tested before the answer, so that a stale one does not hide a missing result file further down.
    blocks = [_block_is_current(m) for m in MARK.finditer(text)]
    return all(blocks)


def stale() -> list[str]:
    """Pages that are missing, that lack a table or whose tables differ from the result files."""
    return [page for page, tables in config.load("report")["pages"].items() if not _is_current(config.CASE / page, tables)]


def build() -> None:
    """The ``tables`` step: rewrite the table blocks of every page and report which changed.

    A page that is missing or whose blocks are not those of
    ``config/report.toml`` is named and left as it is, since filling a block
    without its closing marker would overwrite the text after it. ``stale``
    still lists that page.
    """
    for page, tables in config.load("report")["pages"].items():
        path = config.CASE / page
        if not path.exists():
            print(f"tables: PROBLEM: {page} is missing")
            continue
        text = path.read_text(encoding="utf-8")
        wrong = _wrong_blocks(text, tables)
        if wrong:
            print(f"tables: PROBLEM: {page} has {wrong}, by the list in config/report.toml, and is left as it is")
            continue
        new = render(text)
        if new != text:
            config.write_whole(path, new.encode("utf-8"))
        blocks = list(MARK.finditer(text))
        waiting = ", those of the checks wait for check-report" if None in map(_filled, blocks) else ""
        print(f"tables: {page}: {len(blocks)} table block(s) {'updated' if new != text else 'current'}{waiting}")
