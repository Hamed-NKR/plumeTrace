"""Figures, drawn from the result tables.

Every figure reads the tables in ``results/`` or the processed meteorology, so
a figure cannot show a number that the checks have not seen. Text that states
a case value (a stack height, the test window, an objective) is built from
``config/site.toml`` or from the tables, and text that states a finding (which
load governs, how much of the objective the baseline takes) is worked out from
the values plotted. Extents, levels and class bounds are read from
``config/figures.toml``. Each figure is written to ``figures/`` as a PNG.

One palette, one type family, thin marks, labels on the marks where they fit.
"""

from __future__ import annotations

import math
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Polygon, Rectangle

from . import config, landcover, met, post, units
from .schema import ConfigError

# ------------------------------------------------------------------- style

# Palette. Neutrals for ink and structure, three accents, one sequential blue.
SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK2 = "#52514e"
MUTED = "#898781"
GRID = "#e1e0d9"
AXIS = "#c3c2b7"
BLUE, ORANGE, AQUA = "#2a78d6", "#eb6834", "#1baf7a"
CRITICAL = "#d03b3b"
BLUES = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]
BUILDING = "#e9e8e2"
WIND_COLOURS = [BLUES[0], BLUES[2], BLUES[3], BLUES[4], BLUES[6]]       # one per wind speed class
RECOVERY_COLOURS = ["#f4b9b9", "#f0efec", BLUES[0], BLUES[2]]           # one per data recovery class, lowest first

# Type sizes, in points.
SIZE_CELL = 7          # numbers inside cells, radial tick labels
SIZE_NOTE = 7.5        # notes on reference lines
SIZE_LABEL = 8         # labels on marks, scale bars, small legends
SIZE_VALUE = 8.5       # values beside marks, annotations, legends
SIZE_BASE = 9          # body text and axis labels
SIZE_PANEL = 9.5       # panel titles
SIZE_TITLE = 10        # figure titles

# Map selection: receptors a little beyond the frame are kept, so the contours reach the edge.
MAP_MARGIN = 1.05

# Plain-language names of the scenario ids in results_summary.csv.
SCENARIO_LABELS = {"Boiler alone": "Boiler alone", "T-sched": "Tests on the monthly schedule",
                   "T-bound": "Test in any window hour (bound)", "E-bound": "{engines} engines in every hour (bound)"}
DISCLAIMER = config.load("figures")["common"]["disclaimer"]

_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]


def style() -> None:
    """Set the Matplotlib defaults shared by every figure."""
    plt.rcParams.update({
        "font.family": "sans-serif", "font.sans-serif": ["Segoe UI", "DejaVu Sans"], "font.size": SIZE_BASE,
        "axes.titlesize": SIZE_TITLE, "axes.titleweight": "semibold",
        "axes.titlelocation": "left", "axes.labelsize": SIZE_BASE, "axes.labelcolor": INK2, "text.color": INK,
        "figure.facecolor": SURFACE, "axes.facecolor": SURFACE, "savefig.facecolor": SURFACE,
        "axes.edgecolor": AXIS, "axes.linewidth": 0.8, "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.6, "axes.axisbelow": True,
        "xtick.color": MUTED, "ytick.color": MUTED, "xtick.labelcolor": INK2, "ytick.labelcolor": INK2,
        "xtick.major.size": 0, "ytick.major.size": 0, "legend.frameon": False, "legend.fontsize": SIZE_VALUE,
        "lines.linewidth": 2.0, "figure.dpi": 100, "savefig.dpi": 200,
    })


# ----------------------------------------------------------------- helpers

def save(fig, name: str) -> None:
    """Write a figure to ``figures/<name>.png`` and close it.

    The Software entry is dropped from the PNG, so a rebuild with another
    Matplotlib version gives the same file when the pixels are the same.
    """
    config.FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(config.FIGURES / f"{name}.png", bbox_inches="tight", pad_inches=0.15, metadata={"Software": None})
    plt.close(fig)
    print(f"figure: {name}.png")


def _settings(figure: str) -> dict:
    """The table of one figure in ``config/figures.toml``."""
    return config.load("figures")[figure]


def _count(n: int) -> str:
    """A small count in words ("four"), or in digits beyond twelve."""
    return _WORDS[n] if 0 <= n < len(_WORDS) else str(n)


def _length(metres: float) -> str:
    """Scale-bar text for a length in metres: "50 m", or "1 km" from a kilometre up."""
    return f"{metres / units.M_PER_KM:g} km" if metres >= units.M_PER_KM else f"{metres:g} m"


def _window(hours: list[int]) -> str:
    """Clock span of hour-ending hours: [10, ..., 17] covers 09:00 to 17:00."""
    return f"{min(hours) - 1:02d}:00 to {max(hours):02d}:00"


def _objective(kind: str) -> dict:
    """The objectives row that site.toml names for one kind of result, such as "no2_1h"."""
    site = config.site()
    wanted = site["objectives_used"][kind]
    return next(o for o in site["objectives"] if o["id"] == wanted)


def _north_and_scale(ax, length: float, label: str) -> None:
    """Draw a scale bar in the lower left and a north arrow in the upper right.

    ``length`` is in the units of the axes (m on the site maps, km on the
    location map).
    """
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    px, py = x0 + 0.05 * (x1 - x0), y0 + 0.06 * (y1 - y0)
    ax.plot([px, px + length], [py, py], color=INK, linewidth=1.5, solid_capstyle="butt")
    ax.text(px + length / 2, py + 0.015 * (y1 - y0), label, ha="center", va="bottom", fontsize=SIZE_LABEL, color=INK2)
    ax.annotate("N", xy=(x1 - 0.05 * (x1 - x0), y1 - 0.05 * (y1 - y0)), xytext=(x1 - 0.05 * (x1 - x0), y1 - 0.16 * (y1 - y0)),
                ha="center", va="center", fontsize=SIZE_BASE, color=INK, arrowprops={"arrowstyle": "-|>", "color": INK, "linewidth": 1.2})


def _site_outline(ax, labels: bool = True, small: bool = False, mask: bool = False) -> None:
    """Draw the property line, the building and the stacks in local metres.

    ``small`` draws smaller stack markers for the wide maps; ``mask`` blanks the
    inside of the property, where there are no receptors.
    """
    site = config.site()
    if mask:
        ax.add_patch(Polygon(site["boundary"]["corners_m"], closed=True, facecolor=SURFACE, edgecolor="none", zorder=2))
    ax.add_patch(Polygon(site["boundary"]["corners_m"], closed=True, fill=False, edgecolor=INK2, linewidth=1.0,
                         linestyle=(0, (4, 2)), zorder=3))
    building = site["building"]
    ax.add_patch(Polygon(building["corners_m"], closed=True, facecolor=BUILDING, edgecolor=INK2, linewidth=0.8, zorder=4))

    # Generator stacks, numbered in the order of site.toml (G1 to G4 in the tables).
    for number, u in enumerate(site["generator"]["unit"], start=1):
        ax.plot(*u["xy_m"], marker="o", markersize=3.5 if small else 6, color=ORANGE, markeredgecolor=SURFACE,
                markeredgewidth=0.8, linestyle="none", zorder=5)
        if labels:
            ax.text(u["xy_m"][0], u["xy_m"][1] + 5, str(number), ha="center", va="bottom", fontsize=SIZE_LABEL, color=INK2, zorder=6)
    b = site["boiler"]
    ax.plot(*b["xy_m"], marker="s", markersize=3.5 if small else 6, color=BLUE, markeredgecolor=SURFACE,
            markeredgewidth=0.8, linestyle="none", zorder=5)

    # The building label sits on the building's centre line, inside its south wall and clear of the boiler.
    if labels:
        ax.text(b["xy_m"][0] + 5, b["xy_m"][1], "boiler", ha="left", va="center", fontsize=SIZE_LABEL, color=INK2, zorder=6)
        xs = [c[0] for c in building["corners_m"]]
        ys = [c[1] for c in building["corners_m"]]
        ax.text(sum(xs) / len(xs), min(ys) + _settings("site_plan")["building_label_offset_m"],
                f"building, {building['height_m']:g} m high", ha="center", va="center", fontsize=SIZE_LABEL, color=INK2, zorder=6)


# ------------------------------------------------------------------- site plan

def site_plan() -> None:
    """Plan of the sources, the building, the property line and the receptors near them."""
    site = config.site()
    cfg = _settings("site_plan")
    rows = config.read_csv(config.RESULTS / "receptors.csv")
    fig, ax = plt.subplots(figsize=(6.4, 5.6))
    x = np.array([float(r["x_m"]) for r in rows])
    y = np.array([float(r["y_m"]) for r in rows])
    kind = np.array([r["kind"] for r in rows])

    # Receptors within the plotting window about the receptor centre, by kind.
    cx, cy = site["receptors"]["centre_m"]
    hx, hy = cfg["window_half_m"]
    near = (np.abs(x - cx) <= hx) & (np.abs(y - cy) <= hy)
    grids = site["receptors"]["grids"]                                   # [half_width_m, spacing_m], innermost first
    grid = near & ~np.char.startswith(kind, "boundary") & ~np.char.startswith(kind, "discrete")
    ax.scatter(x[grid], y[grid], s=5, color=AXIS, linewidths=0,
               label=f"grid receptors ({grids[0][1]:g} m, then {grids[1][1]:g} m)")
    edge = near & np.char.startswith(kind, "boundary")
    ax.scatter(x[edge], y[edge], s=11, color=INK2, linewidths=0, label=f"boundary receptors ({site['boundary']['spacing_m']:g} m)")
    _site_outline(ax)

    # Legend entries for the outline, which is drawn as patches and markers without labels.
    units_n = len(site["generator"]["unit"])
    ax.plot([], [], marker="o", color=ORANGE, linestyle="none", markersize=6,
            label=f"generator stacks 1 to {units_n}, {site['generator']['stack_height_m']:g} m")
    ax.plot([], [], marker="s", color=BLUE, linestyle="none", markersize=6, label=f"boiler stack, {site['boiler']['stack_height_m']:g} m")
    ax.plot([], [], color=INK2, linewidth=1.0, linestyle=(0, (4, 2)), label="property boundary")
    ax.set_xlim(*cfg["xlim_m"])
    ax.set_ylim(*cfg["ylim_m"])
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xlabel("east (m)")
    ax.set_ylabel("north (m)")
    ax.set_title("Site plan: sources, building, boundary and near-field receptors")
    ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0))
    _north_and_scale(ax, cfg["scale_bar_m"], _length(cfg["scale_bar_m"]))
    save(fig, cfg["file"])


# ------------------------------------------------------------------- wind rose

def wind_rose() -> None:
    """Wind roses of all hours and of the test window, on one radial scale."""
    cfg = _settings("wind_rose")
    tag = config.load("meteorology")["run"]["tag"]
    frame = met.read_sfc(met.finished_dir(tag) / f"{tag}.sfc")
    site = config.site()
    window = site["scenarios"]["test_window_hours"]                     # hour-ending, local standard time
    bins = cfg["speed_bins_m_s"]
    labels = ([f"under {bins[1]:g}"] + [f"{lo:g} to {hi:g}" for lo, hi in zip(bins[1:-2], bins[2:-1])]
              + [f"{bins[-2]:g} and over"])
    width = 360.0 / cfg["sectors"]                                      # degrees per sector
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 4.4), subplot_kw={"projection": "polar"})
    for ax, (title, subset) in zip(axes, [("All hours", frame),
                                          (f"Test window, {_window(window)}", frame[frame["hour"].isin(window)])]):
        valid = subset[subset["valid"]]
        calm = subset["calm"].mean()

        # Stack the speed classes sector by sector. Shares are of every hour in the
        # panel, calms and missing hours included, so the bars and the calm share add to 100%.
        sectors = np.arange(0, 360, width)
        index = ((valid["wind_direction"].to_numpy() + width / 2) % 360 // width).astype(int)   # sector 0 is centred on north
        bottom = np.zeros(cfg["sectors"])
        for k in range(len(bins) - 1):
            in_bin = (valid["wind_speed"].to_numpy() >= bins[k]) & (valid["wind_speed"].to_numpy() < bins[k + 1])
            share = np.array([(in_bin & (index == s)).sum() for s in range(cfg["sectors"])]) / max(len(subset), 1) * units.PERCENT
            ax.bar(np.radians(sectors), share, width=np.radians(width * 0.86), bottom=bottom, color=WIND_COLOURS[k],
                   edgecolor=SURFACE, linewidth=0.5, label=labels[k] if ax is axes[0] else None)
            bottom += share

        # Compass orientation: north up, clockwise, direction the wind blows from.
        ax.set_theta_zero_location("N")
        ax.set_theta_direction(-1)
        ax.set_xticks(np.radians([0, 90, 180, 270]), ["N", "E", "S", "W"])
        ax.set_yticks(cfg["radial_ticks_pct"])
        ax.set_yticklabels([f"{t:g}%" for t in cfg["radial_ticks_pct"]], fontsize=SIZE_CELL, color=MUTED)
        ax.set_rlabel_position(12)
        ax.spines["polar"].set_color(AXIS)
        ax.set_title(f"{title}\ncalm {calm:.1%} of hours", fontsize=SIZE_PANEL, loc="center", pad=14)
    outer = max(ax.get_ylim()[1] for ax in axes)                    # one radial scale, so the two roses compare
    for ax in axes:
        ax.set_ylim(0, outer)
    fig.legend(title="wind speed (m/s)", loc="lower center", ncol=len(labels), bbox_to_anchor=(0.5, -0.04),
               fontsize=SIZE_VALUE, title_fontsize=SIZE_VALUE)
    m = site["meteorology"]
    years = m["years"]
    fig.suptitle(f"Wind at {m['surface_station']}, {min(years)} to {max(years)} (direction the wind blows from)",
                 x=0.02, y=1.08, ha="left", fontsize=SIZE_TITLE, fontweight="semibold")
    save(fig, cfg["file"])


# ----------------------------------------------------------- met completeness

def completeness() -> None:
    """Monthly data recovery of each variable, coloured by class, against the 90% rule."""
    cfg = _settings("completeness")
    threshold = config.load("meteorology")["completeness"]["threshold_pct"]     # BC guideline monthly recovery test, percent
    rows = config.read_csv(config.RESULTS / "met_completeness_monthly.csv")
    variables = [("wind_speed_pct", "wind speed"), ("wind_direction_pct", "wind direction"),
                 ("temperature_pct", "temperature"), ("cloud_cover_pct", "cloud cover"),
                 ("soundings_pct", "morning soundings (days)"), ("valid_model_hours_pct", "hours AERMOD can model")]
    data = np.array([[float(r[k]) for r in rows] for k, _ in variables])   # one row per variable, one column per month
    bounds = cfg["class_bounds_pct"]
    fig, ax = plt.subplots(figsize=(9.2, 2.6))
    cmap = ListedColormap(RECOVERY_COLOURS)
    norm = BoundaryNorm(bounds, cmap.N)
    ax.imshow(data, aspect="auto", cmap=cmap, norm=norm)
    ax.set_yticks(range(len(variables)), [v for _, v in variables])

    # Month ticks at January and July; white minor gridlines separate the cells.
    ticks = [i for i, r in enumerate(rows) if r["month"] in ("1", "7")]
    ax.set_xticks(ticks, [f"{'Jan' if rows[i]['month'] == '1' else 'Jul'} {rows[i]['year']}" for i in ticks])
    ax.set_xticks(np.arange(-0.5, len(rows), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(variables), 1), minor=True)
    ax.grid(which="minor", color=SURFACE, linewidth=1.5)
    ax.grid(which="major", visible=False)

    # Months that fail the test carry their value. The last row, the hours
    # AERMOD can model, is a result of the others and is not tested.
    for i in range(data.shape[0] - 1):
        for j in range(data.shape[1]):
            if data[i, j] < threshold:
                ax.text(j, i, f"{data[i, j]:.0f}", ha="center", va="center", fontsize=SIZE_CELL, color=INK)
    for spine in ax.spines.values():
        spine.set_visible(False)
    handles = [Rectangle((0, 0), 1, 1, color=c) for c in RECOVERY_COLOURS]
    names = ([f"under {bounds[1]:g}%"] + [f"{lo:g} to {hi:g}%" for lo, hi in zip(bounds[1:-2], bounds[2:-1])]
             + [f"{bounds[-2]:g}% and over"])
    ax.legend(handles, names, loc="upper left", bbox_to_anchor=(1.01, 1.0), title="share of hours")
    ax.set_title(f"Data recovery by month against the BC guideline's {threshold:g}% rule (numbers mark the months that miss it)")
    save(fig, cfg["file"])


# -------------------------------------------------------------- concentration

def _field_map(column: str, title: str, name: str, half: float, levels: list[float], scale_bar_m: float,
               small: bool, mask: bool, objective: float | None = None, baseline: float | None = None,
               unit_label: str = "µg/m³") -> None:
    """Filled contours of one column of receptor_fields.csv in a square about the receptor centre.

    ``half`` is the half-width of the square in metres. When an objective and a
    baseline are given and the field crosses their difference, that contour is
    drawn in red: the increment that would bring the total to the objective.
    """
    cx, cy = config.site()["receptors"]["centre_m"]
    rows = config.read_csv(config.RESULTS / "receptor_fields.csv")
    x = np.array([float(r["x_m"]) for r in rows])
    y = np.array([float(r["y_m"]) for r in rows])
    z = np.array([float(r[column]) for r in rows])
    keep = (np.abs(x - cx) <= half * MAP_MARGIN) & (np.abs(y - cy) <= half * MAP_MARGIN)
    if z[keep].max() > levels[-1]:                    # the top interval always covers the highest value
        step = levels[-1] - levels[-2]
        levels = levels[:-1] + [float(np.ceil(z[keep].max() / step) * step)]
    fig, ax = plt.subplots(figsize=(6.6, 5.6))
    cmap = ListedColormap(BLUES[:len(levels) - 1])
    norm = BoundaryNorm(levels, cmap.N)
    filled = ax.tricontourf(x[keep], y[keep], z[keep], levels=levels, cmap=cmap, norm=norm, extend="neither")
    ax.tricontour(x[keep], y[keep], z[keep], levels=levels[1:-1], colors=SURFACE, linewidths=0.6)

    # Room left under the objective once the baseline is added.
    if objective is not None and baseline is not None and objective - baseline > 0:
        room = objective - baseline
        if z[keep].max() > room > z[keep].min():
            ax.tricontour(x[keep], y[keep], z[keep], levels=[room], colors=CRITICAL, linewidths=1.6)
            ax.plot([], [], color=CRITICAL, linewidth=1.6, label=f"{room:.0f} {unit_label}: objective minus baseline")
            ax.legend(loc="lower right", fontsize=SIZE_LABEL, framealpha=0.85, facecolor=SURFACE, edgecolor="none")
    _site_outline(ax, labels=False, small=small, mask=mask)

    # Mark the highest receptor and put its label on the side away from the centre.
    top = int(np.argmax(np.where(keep, z, -1)))
    ax.plot(x[top], y[top], marker="x", color=INK, markersize=8, markeredgewidth=1.6, linestyle="none")
    away = np.array([x[top] - cx, y[top] - cy])
    away = away / max(float(np.hypot(*away)), 1e-9) * 34.0          # label offset of 34 points along that direction
    ax.annotate(f"highest: {z[top]:.0f} {unit_label}", xy=(x[top], y[top]), xytext=(away[0], away[1]), textcoords="offset points",
                ha="center", va="center", fontsize=SIZE_VALUE, color=INK,
                bbox={"facecolor": SURFACE, "edgecolor": "none", "alpha": 0.85, "pad": 1.5},
                arrowprops={"arrowstyle": "-", "color": INK2, "linewidth": 0.8})
    ax.set_xlim(cx - half, cx + half)
    ax.set_ylim(cy - half, cy + half)
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xlabel("east (m)")
    ax.set_ylabel("north (m)")
    ax.set_title(title, fontsize=SIZE_PANEL)
    bar = fig.colorbar(filled, ax=ax, shrink=0.82, pad=0.03, ticks=levels)
    bar.outline.set_visible(False)
    bar.set_label(unit_label, color=INK2)
    _north_and_scale(ax, scale_bar_m, _length(scale_bar_m))
    save(fig, name)


def concentration_maps() -> None:
    """Maps of the test bound's 1-hour NO2 design value: near field by total conversion, domain by ARM2."""
    site = config.site()
    objective = _objective("no2_1h")
    quantity = f"{objective['period']} {objective['pollutant']}"         # "1-hour NO2"
    summary = config.read_csv(config.RESULTS / "results_summary.csv")
    baseline = float(next(r["baseline_ug_m3"] for r in summary if r["objective"] == objective["id"]))
    category = site["baseline"]["station_category_for_arm2"]
    outer = max(g[0] for g in site["receptors"]["grids"])               # half-width of the outer grid, m
    near, domain = _settings("map_near"), _settings("map_domain")
    _field_map("tbound_no2_dv_total_conversion",
               f"{SCENARIO_LABELS['T-bound']}: {quantity} in the objective's form, total conversion\n"
               f"Modelled increment near the site. {DISCLAIMER}",
               near["file"], near["half_width_m"], near["levels_ug_m3"], near["scale_bar_m"], near["small_markers"],
               near["mask_property"])
    _field_map("tbound_no2_dv_arm2",
               f"{SCENARIO_LABELS['T-bound']}: {quantity} in the objective's form, BC ARM2 {category} curve\n"
               f"Modelled increment over the {2 * outer / units.M_PER_KM:g} km domain. {DISCLAIMER}",
               domain["file"], outer, domain["levels_ug_m3"], domain["scale_bar_m"], domain["small_markers"],
               domain["mask_property"], objective["value_ug_m3"], baseline)


# --------------------------------------------------------------------- charts

def screening_by_load() -> None:
    """AERSCREEN by load: emission rate, result per unit rate, and their product.

    The notes under each panel read the trend from the values, and the last
    one names the load with the highest result.
    """
    cfg = _settings("screening_by_load")
    rows = config.read_csv(config.RESULTS / "screening_by_load.csv")
    load = [int(r["load_percent"]) for r in rows]
    worst = load[int(np.argmax([float(r["max_1h_nox_ug_m3"]) for r in rows]))]
    governs = "full load" if worst == units.PERCENT else f"{worst}% load"

    def trend(values: list[float], reason: str = "") -> str:
        """Direction of a panel's values from the lowest load to the highest, with the reason if they fall."""
        text = "rises with load" if values[-1] > values[0] else "falls with load"
        return f"{text}: {reason}" if reason and values[-1] < values[0] else text

    panels = [("nox_g_per_s", "NOx emission rate (g/s)", lambda v: trend(v)),
              ("per_unit_rate_ug_m3_per_g_s", "Screening result per unit rate\n(µg/m³ per g/s)", lambda v: trend(v, "more plume rise")),
              ("max_1h_nox_ug_m3", "Screening result, 1-hour NOx (µg/m³)", lambda v: f"the product: {governs} governs")]
    fig, axes = plt.subplots(1, 3, figsize=(9.4, 2.9))
    for ax, (key, label, note) in zip(axes, panels):
        values = [float(r[key]) for r in rows]
        ax.bar(range(len(rows)), values, width=0.56, color=BLUE)
        for i, v in enumerate(values):
            ax.text(i, v, f"{v:,.0f}" if v >= 100 else f"{v:.2f}", ha="center", va="bottom", fontsize=SIZE_LABEL, color=INK)
        ax.set_xticks(range(len(rows)), [f"{l}%" for l in load])
        ax.set_title(label, fontsize=SIZE_BASE)
        ax.set_xlabel(note(values), fontsize=SIZE_VALUE)
        ax.grid(axis="x", visible=False)
        ax.set_ylim(0, max(values) * 1.16)                          # headroom for the value labels
    fig.suptitle(f"One generator screened at {_count(len(rows))} loads with AERSCREEN", x=0.01, ha="left",
                 fontsize=SIZE_TITLE, fontweight="semibold", y=1.04)
    save(fig, cfg["file"])


def evidence_comparison() -> None:
    """NOx of one engine from the data sheet, the certification limit and AP-42, in g/bhp-h."""
    cfg = _settings("evidence_comparison")
    rows = [r for r in config.read_csv(config.RESULTS / "evidence_comparison.csv") if r["pollutant"] == "NOx"]
    fig, ax = plt.subplots(figsize=(7.8, 3.4))

    # Kinds as written by the inventory step: colour, marker, legend text, and the source they come from.
    kinds = {"hourly rate at one load, nominal": (BLUE, "o", "data sheet: hourly rate at one load", "data sheet"),
             "cycle average": (AQUA, "D", "data sheet weighted over the certification cycle", "data sheet"),
             "limit on the cycle average": (INK, "|", "certification limit on that cycle average", "certification"),
             "population average, all makers and duty cycles": (ORANGE, "s", "AP-42: average of many engines", "AP-42")}
    names = []
    for i, r in enumerate(rows):
        colour, marker, _, _ = kinds[r["kind"]]
        value = float(r["g_per_bhp_h"])
        ax.plot([0, value], [i, i], color=GRID, linewidth=1.2, zorder=1)
        ax.plot(value, i, marker=marker, markersize=11 if marker == "|" else 8, color=colour, markeredgewidth=2.2 if marker == "|" else 0.8,
                markeredgecolor=colour if marker == "|" else SURFACE, linestyle="none", zorder=3)
        ax.text(value + 0.18, i, f"{value:.2f}", va="center", fontsize=SIZE_VALUE, color=INK)
        names.append(re.sub(r" \([^()]*\)$", "", r["quantity"]))   # a closing note in brackets is left to the tables
    ax.set_yticks(range(len(rows)), names)
    ax.invert_yaxis()
    ax.set_xlim(*cfg["xlim_g_per_bhp_h"])
    ax.grid(axis="y", visible=False)
    ax.set_xlabel("NOx, g per brake horsepower-hour (the cycle rows include hydrocarbons)")
    for colour, marker, label, _ in kinds.values():
        ax.plot([], [], marker=marker, color=colour, linestyle="none", markersize=8, markeredgewidth=2 if marker == "|" else 0.8, label=label)
    ax.legend(loc="upper right", fontsize=SIZE_LABEL)
    sources = {kinds[r["kind"]][3] for r in rows}
    ax.set_title(f"{_count(len(sources)).capitalize()} kinds of evidence for one engine. They are not interchangeable")
    save(fig, cfg["file"])


def no2_budget() -> None:
    """Baseline plus increment at the highest receptor, per scenario and NO2 tier, against the objective.

    The title states how much of the objective the baseline takes, worked out
    from the baseline and the objective value.
    """
    cfg = _settings("no2_budget")
    site = config.site()
    objective = _objective("no2_1h")
    value = objective["value_ug_m3"]
    quantity = f"{objective['period']} {objective['pollutant']}"
    summary = config.read_csv(config.RESULTS / "results_summary.csv")

    # One row per scenario and tier, in reading order. The tier names are the
    # leading words of the method labels in results_summary.csv.
    picks = [(scenario, tier) for scenario in ("Boiler alone", "T-sched", "T-bound", "E-bound") for tier in ("Tier 3", "Tier 2", "Tier 1")]
    tiers = {"Tier 1": "total conversion", "Tier 2": "ARM2", "Tier 3": "ozone-limiting"}
    labels = {k: v.format(engines=_count(len(site["generator"]["unit"])).capitalize()) for k, v in SCENARIO_LABELS.items()}
    rows = []
    for scenario, tier in picks:
        r = next(r for r in summary if r["scenario"] == scenario and r["objective"] == objective["id"] and r["method"].startswith(tier))
        rows.append((f"{labels[scenario]}, {tiers[tier]}", float(r["increment_ug_m3"]), float(r["baseline_ug_m3"])))
    fig, ax = plt.subplots(figsize=(8.2, 4.6))
    baseline = rows[0][2]
    for i, (label, increment, base) in enumerate(rows):
        ax.plot([base, base + increment], [i, i], color=BLUE, linewidth=2.2, solid_capstyle="round", zorder=2)
        ax.plot(base + increment, i, marker="o", markersize=7.5, color=BLUE, markeredgecolor=SURFACE, markeredgewidth=0.9, zorder=3)
        ax.text((base + increment) * 1.09, i, f"{base + increment:,.0f}", va="center", fontsize=SIZE_VALUE, color=INK)

    # Reference lines for the baseline and the objective, labelled above the first row.
    ax.axvline(baseline, color=MUTED, linewidth=1.2)
    ax.axvline(value, color=CRITICAL, linewidth=1.6)
    ax.text(baseline * 0.97, -0.75, f"baseline {baseline:.0f}", ha="right", va="center", fontsize=SIZE_VALUE, color=INK2)
    ax.text(value * 1.03, -0.75, f"objective {value:g}", ha="left", va="center", fontsize=SIZE_VALUE, color=CRITICAL)
    ax.set_xscale("log")
    ax.set_xlim(*cfg["xlim_ug_m3"])
    ax.set_ylim(len(rows) - 0.5, -1.2)                              # first row on top, room above it for the line labels
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.set_xticks(cfg["xticks_ug_m3"], [f"{t:,}" for t in cfg["xticks_ug_m3"]])
    ax.grid(axis="y", visible=False)
    ax.set_xlabel(f"{quantity} in the objective's form at the highest receptor: baseline plus modelled increment (µg/m³, log scale)")

    share = baseline / value
    if share >= 1.0:
        finding = f"The baseline alone exceeds the {quantity} objective"
    elif share > 0.5:
        finding = f"The baseline already takes most of the {quantity} objective"
    else:
        finding = f"The baseline takes {share:.0%} of the {quantity} objective"
    ax.set_title(finding)
    save(fig, cfg["file"])


def arm2_curves() -> None:
    """The BC ARM2 curve of the baseline station's category beside the US EPA default, as ratio and as NO2."""
    cfg = _settings("arm2_curves")
    category = config.site()["baseline"]["station_category_for_arm2"]
    us_low, us_high = config.load("no2")["arm2"]["us_epa_ratio_bounds"]    # US EPA default bounds, not the BC ones
    nox = np.arange(*cfg["nox_range_ug_m3"])
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 3.2))
    for curve, colour, label in [(category, BLUE, f"BC {category} stations (used here)"),
                                 ("us_epa", ORANGE, "US EPA default (built into AERMOD)")]:
        ratio = post.arm2_ratio(nox, curve) if curve != "us_epa" else np.clip(
            np.polynomial.polynomial.polyval(nox, post.ARM2_COEFFICIENTS["us_epa"]), us_low, us_high)
        axes[0].plot(nox, ratio, color=colour, label=label)
        axes[1].plot(nox, nox * ratio, color=colour)
    axes[0].set_ylim(0, cfg["ratio_ylim"])
    axes[0].set_xlabel("total NOx (µg/m³)")
    axes[0].set_title("NO2 to NOx ratio", fontsize=SIZE_PANEL)
    axes[0].legend(loc="upper right")

    # Second panel: NO2 against NOx, with total conversion (ratio 1) dotted for reference.
    axes[1].plot(nox, nox, color=MUTED, linewidth=1.2, linestyle=(0, (1, 2)))
    axes[1].text(330, 370, "total conversion", rotation=38, fontsize=SIZE_LABEL, color=INK2)
    axes[1].set_xlabel("total NOx (µg/m³)")
    axes[1].set_title("NO2 (µg/m³)", fontsize=SIZE_PANEL)
    axes[1].set_ylim(0, cfg["no2_ylim_ug_m3"])
    fig.suptitle("Tier 2 conversion: the BC ARM2 curve beside the US default", x=0.01, ha="left", fontsize=SIZE_TITLE,
                 fontweight="semibold", y=1.03)
    save(fig, cfg["file"])


# -------------------------------------------------------------- location map

# Colours and legend names of the land use types of landcover.ROUGHNESS.
LAND_COLOURS = {"water": "#c9dcec", "urban": "#e2e1dc", "cultivated land": "#ead9a6", "grassland": "#d7e4b8",
                "desert shrubland": "#c9cfa0", "coniferous forest": "#9dbb97", "deciduous forest": "#b5cfa8", "swamp": "#b9d6cf"}
LAND_LABELS = {"water": "water", "urban": "urban and built-up", "cultivated land": "cropland", "grassland": "grassland",
               "desert shrubland": "shrubland", "coniferous forest": "needleleaf forest", "deciduous forest": "broadleaf and mixed forest", "swamp": "wetland"}


def _edition(coverage: str) -> str:
    """The year of the land cover map, the first four digits in a row of its coverage identifier."""
    year = re.search(r"\d{4}", coverage)
    if not year:
        raise ConfigError(f"the land cover coverage {coverage!r} has no year of four digits, which the location map shows")
    return year.group()


def location_map() -> None:
    """Land cover around the airport station, with the baseline station and the notional site.

    The map is in km on a local plane about the map origin. The circle and the
    box are the areas the meteorology step averages surface roughness and
    albedo and Bowen ratio over.
    """
    cfg = _settings("location_map")
    site = config.site()
    m, b = site["meteorology"], site["baseline"]
    lat0, lon0 = cfg["centre_deg"]
    classes, west, north = landcover.fetch(*cfg["window_lat_deg"], *cfg["window_lon_deg"], "map")
    _, _, dx, dy = landcover.cell_geometry(classes, west, north, lat0, lon0)
    types = landcover.type_array(classes)                           # -1 where the class has no land use type
    names = list(landcover.ROUGHNESS)
    cmap = ListedColormap([LAND_COLOURS[n] for n in names])
    fig, ax = plt.subplots(figsize=(8.4, 5.0))
    ax.pcolormesh(dx / units.M_PER_KM, dy / units.M_PER_KM, np.ma.masked_less(types, 0), cmap=cmap, vmin=-0.5,
                  vmax=len(names) - 0.5, shading="nearest", rasterized=True)

    km_per_deg_lon = units.M_PER_DEG_LON_EQ / units.M_PER_KM
    km_per_deg_lat = units.M_PER_DEG_LAT / units.M_PER_KM

    def xy(lat, lon):
        """Local east and north offsets in km from the map origin."""
        return ((lon - lon0) * km_per_deg_lon * math.cos(math.radians(lat0)), (lat - lat0) * km_per_deg_lat)

    # Airport station with the two averaging areas of the surface characteristics.
    station = config.load("landcover")["around_station"]
    radius_km = station["roughness_radius_m"] / units.M_PER_KM
    box_km = station["box_half_width_m"] / units.M_PER_KM           # half-width of the square
    sx, sy = xy(m["surface_latitude"], m["surface_longitude"])
    ax.add_patch(plt.Circle((sx, sy), radius_km, fill=False, edgecolor=INK, linewidth=1.0))
    ax.add_patch(Rectangle((sx - box_km, sy - box_km), 2 * box_km, 2 * box_km, fill=False, edgecolor=INK, linewidth=1.0,
                           linestyle=(0, (4, 2))))
    ax.plot(sx, sy, marker="^", markersize=8, color=INK, markeredgecolor=SURFACE, linestyle="none")
    ax.annotate(f"airport weather station\n{radius_km:g} km circle: roughness\n{2 * box_km:g} km box: albedo, Bowen ratio",
                xy=(sx, sy), xytext=(sx - 7.4, sy - 2.4),
                fontsize=SIZE_LABEL, color=INK, bbox={"facecolor": SURFACE, "edgecolor": "none", "alpha": 0.82, "pad": 1.5},
                arrowprops={"arrowstyle": "-", "color": INK2, "linewidth": 0.8})

    # Notional site and baseline station; label offsets in km.
    px, py = xy(site["site"]["latitude"], site["site"]["longitude"])
    ax.plot(px, py, marker="*", markersize=13, color=ORANGE, markeredgecolor=SURFACE, linestyle="none")
    ax.annotate("notional site", xy=(px, py), xytext=(px + 1.0, py + 1.6), fontsize=SIZE_VALUE, color=INK,
                bbox={"facecolor": SURFACE, "edgecolor": "none", "alpha": 0.82, "pad": 1.5},
                arrowprops={"arrowstyle": "-", "color": INK2, "linewidth": 0.8})
    qx, qy = xy(b["latitude"], b["longitude"])
    ax.plot(qx, qy, marker="s", markersize=7, color=BLUE, markeredgecolor=SURFACE, linestyle="none")
    ax.annotate(f"{b['station']}\nbaseline station", xy=(qx, qy), xytext=(qx + 1.0, qy - 2.2), fontsize=SIZE_VALUE, color=INK,
                bbox={"facecolor": SURFACE, "edgecolor": "none", "alpha": 0.82, "pad": 1.5},
                arrowprops={"arrowstyle": "-", "color": INK2, "linewidth": 0.8})
    ax.set_xlim(*cfg["xlim_km"])
    ax.set_ylim(*cfg["ylim_km"])
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xticks([])
    ax.set_yticks([])
    for spine in ax.spines.values():
        spine.set_visible(False)

    # Legend of the land use types that cover a visible share of the window.
    present = [n for n in names if (types == names.index(n)).mean() > cfg["min_legend_share"]]
    year = _edition(config.load("landcover")["service"]["coverage"])
    ax.legend([Rectangle((0, 0), 1, 1, color=LAND_COLOURS[n]) for n in present], [LAND_LABELS[n] for n in present],
              loc="upper left", bbox_to_anchor=(1.01, 1.0), title=f"land cover, {year}")
    setting = site["site"]["name"].partition(" on ")[2]               # "the Fraser River delta"
    ax.set_title("Setting: the measurement site, the baseline station and the notional site" + (f" on {setting}" if setting else ""))
    _north_and_scale(ax, cfg["scale_bar_km"], _length(cfg["scale_bar_km"] * units.M_PER_KM))
    save(fig, cfg["file"])


def calpuff_quantiles() -> None:
    """CALPUFF against AERMOD for the same case: quantiles of the highest receptor value of each hour.

    Skipped when the CALPUFF comparison has not been run.
    """
    cfg = _settings("calpuff_quantiles")
    path = config.RESULTS / "calpuff_quantiles.csv"
    if not path.exists():
        return
    rows = config.read_csv(path)
    years = _count(len(config.site()["meteorology"]["years"]))
    factor = config.load("calpuff")["comparison"]["pair_factor"]    # dashed band: within this factor of AERMOD, both ways
    band = _count(int(factor)) if float(factor).is_integer() else f"{factor:g}"
    fig, axes = plt.subplots(1, 2, figsize=(8.6, 4.3), sharex=True, sharey=True)
    lo, hi = cfg["axis_ug_m3"]
    ticks = cfg["ticks_ug_m3"]
    for ax, ref, key, title in [(axes[0], "aermod_prime_hours", "calpuff_prime", "CALPUFF with PRIME downwash (the hours it completed)"),
                                (axes[1], "aermod_three_years", "calpuff_isc_three_years", f"CALPUFF with ISC-type downwash ({years} years)")]:
        a = np.array([float(r[ref]) for r in rows])
        c = np.array([float(r[key]) for r in rows])

        # The 1:1 line and the band within the factor, then the paired quantiles.
        ax.plot([lo, hi], [lo, hi], color=MUTED, linewidth=1.0)
        ax.plot([lo, hi], [factor * lo, factor * hi], color=AXIS, linewidth=0.9, linestyle=(0, (4, 3)))
        ax.plot([lo, hi], [lo / factor, hi / factor], color=AXIS, linewidth=0.9, linestyle=(0, (4, 3)))
        ax.plot(a, c, marker="o", markersize=3.2, linestyle="none", color=BLUE, markeredgecolor="none")
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlim(lo, hi)
        ax.set_ylim(lo, hi)
        ax.set_aspect("equal")
        ax.set_title(title, fontsize=SIZE_PANEL, loc="left")
        ax.set_xlabel("AERMOD (µg/m³)")
        ax.text(lo * 2.3, lo * 3.0, "1 to 1", ha="center", va="center", fontsize=SIZE_NOTE, color=INK2, rotation=45)
        ax.set_xticks(ticks, [f"{t:,}" for t in ticks])
        ax.set_yticks(ticks, [f"{t:,}" for t in ticks])
    axes[0].set_ylabel("CALPUFF (µg/m³)")
    fig.suptitle(f"Quantile against quantile of each hour's highest 1-hour NOx, same sources and receptors (dashed: a factor of {band})",
                 x=0.02, y=1.02, ha="left", fontsize=SIZE_TITLE, fontweight="semibold")
    save(fig, cfg["file"])


def build() -> None:
    """Draw every figure."""
    style()
    site_plan()
    wind_rose()
    completeness()
    screening_by_load()
    evidence_comparison()
    arm2_curves()
    concentration_maps()
    no2_budget()
    location_map()
    calpuff_quantiles()
