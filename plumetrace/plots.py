"""Figures, drawn from the result tables.

Every figure reads the tables in ``results/`` or the processed meteorology, so
a figure cannot show a number that the checks have not seen. Text that states
a case value (a stack height, the test window, an objective) is built from
``config/site.toml`` or from the tables, and text that states a finding (which
load governs, how much of the objective the baseline takes) is worked out from
the values plotted. Colours, type sizes, figure sizes, extents, levels
and class bounds are read from ``config/figures.toml``, and the colours and
names of the land use types from ``config/landcover.toml``. Each figure is
written to ``figures/`` as a PNG.

One palette, one type family, thin marks, labels on the marks where they fit.
"""

from __future__ import annotations

import calendar
import math
import re

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.patches import Polygon, Rectangle

from . import config, inventory, landcover, met, post, units
from .report import scenario_labels
from .schema import ConfigError, field_column

# ------------------------------------------------------------------- style

CONCENTRATION_UNIT = "µg/m³"

_WORDS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve"]


def style() -> None:
    """Set the Matplotlib defaults shared by every figure."""
    settings = _settings("style")
    lines = settings["lines_pt"]
    plt.rcParams.update({
        "font.family": "sans-serif", "font.sans-serif": settings["fonts"], "font.size": _size("body"),
        "axes.titlesize": _size("title"), "axes.titleweight": "semibold",
        "axes.titlelocation": "left", "axes.labelsize": _size("body"), "axes.labelcolor": _colour("soft_ink"), "text.color": _colour("ink"),
        "figure.facecolor": _colour("surface"), "axes.facecolor": _colour("surface"), "savefig.facecolor": _colour("surface"),
        "axes.edgecolor": _colour("axis"), "axes.linewidth": lines["axes"], "axes.spines.top": False, "axes.spines.right": False,
        "axes.grid": True, "grid.color": _colour("grid"), "grid.linewidth": lines["grid"], "axes.axisbelow": True,
        "xtick.color": _colour("muted"), "ytick.color": _colour("muted"), "xtick.labelcolor": _colour("soft_ink"), "ytick.labelcolor": _colour("soft_ink"),
        "xtick.major.size": 0, "ytick.major.size": 0, "legend.frameon": False, "legend.fontsize": _size("value"),
        "lines.linewidth": lines["data"], "figure.dpi": settings["screen_dpi"], "savefig.dpi": settings["saved_dpi"],
    })


# ----------------------------------------------------------------- helpers

def save(fig, name: str) -> None:
    """Write a figure to ``figures/<name>.png`` and close it.

    The Software entry is dropped from the PNG, so a rebuild with another
    Matplotlib version gives the same file when the pixels are the same.
    """
    config.FIGURES.mkdir(parents=True, exist_ok=True)
    fig.savefig(config.FIGURES / f"{name}.png", bbox_inches="tight", pad_inches=_settings("style")["margin_in"], metadata={"Software": None})
    plt.close(fig)
    print(f"figure: {name}.png")


def _leave_out(name: str) -> None:
    """Remove a figure that the case no longer has, so that an old one does not stand for the present settings."""
    (config.FIGURES / f"{name}.png").unlink(missing_ok=True)


def _settings(figure: str) -> dict:
    """The table of one figure in ``config/figures.toml``."""
    return config.load("figures")[figure]


def _colour(name: str) -> str:
    """One colour of the palette, which has neutrals for ink and structure, three accents and one for an objective."""
    return _settings("style")["colours"][name]


def _size(name: str) -> float:
    """One type size, in points."""
    return _settings("style")["type_pt"][name]


def _map(name: str) -> float:
    """One size, gap or width that the concentration maps share, in the unit that the configuration states."""
    return _settings("style")["maps"][name]


def _mark(name: str) -> float:
    """One size or width of the stacks, the buildings and the property line, in the unit that the configuration states."""
    return _settings("style")["site_marks"][name]


def _dashes(name: str) -> tuple[int, tuple[float, ...]]:
    """A dash pattern of the configuration as a Matplotlib line style."""
    return 0, tuple(_settings("style")["dashes"][name])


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
    frame = _settings("style")["map_frame"]
    x0, x1 = ax.get_xlim()
    y0, y1 = ax.get_ylim()
    px, py = x0 + frame["side_inset"] * (x1 - x0), y0 + frame["bar_inset"] * (y1 - y0)
    ax.plot([px, px + length], [py, py], color=_colour("ink"), linewidth=frame["bar_width_pt"], solid_capstyle="butt")
    ax.text(px + length / 2, py + frame["bar_label_gap"] * (y1 - y0), label, ha="center", va="bottom", fontsize=_size("label"), color=_colour("soft_ink"))
    arrow_x = x1 - frame["side_inset"] * (x1 - x0)
    ax.annotate("N", xy=(arrow_x, y1 - frame["arrow_tip_inset"] * (y1 - y0)), xytext=(arrow_x, y1 - frame["arrow_label_inset"] * (y1 - y0)),
                ha="center", va="center", fontsize=_size("body"), color=_colour("ink"),
                arrowprops={"arrowstyle": "-|>", "color": _colour("ink"), "linewidth": frame["arrow_width_pt"]})


def _site_outline(ax, labels: bool = True, small: bool = False, mask: bool = False) -> None:
    """Draw the property line, the buildings and the stacks in local metres.

    ``small`` draws smaller stack markers for the wide maps, and ``mask`` blanks the
    inside of the property, where there are no receptors.
    """
    site = config.site()
    size = _mark("small_marker_pt") if small else _mark("marker_pt")
    edge, gap = _mark("edge_width_pt"), _mark("label_gap_m")
    if mask:
        ax.add_patch(Polygon(site["boundary"]["corners_m"], closed=True, facecolor=_colour("surface"), edgecolor="none", zorder=2))
    ax.add_patch(Polygon(site["boundary"]["corners_m"], closed=True, fill=False, edgecolor=_colour("soft_ink"), linewidth=_mark("property_width_pt"),
                         linestyle=_dashes("outline"), zorder=3))
    for building in site["building"]:
        ax.add_patch(Polygon(building["corners_m"], closed=True, facecolor=_colour("building"), edgecolor=_colour("soft_ink"), linewidth=edge, zorder=4))

    # Generator stacks, numbered in the order of site.toml (G1 to G4 in the tables).
    for number, u in enumerate(site["generator"]["unit"], start=1):
        ax.plot(*u["xy_m"], marker="o", markersize=size, color=_colour("orange"), markeredgecolor=_colour("surface"),
                markeredgewidth=edge, linestyle="none", zorder=5)
        if labels:
            ax.text(u["xy_m"][0], u["xy_m"][1] + gap, str(number), ha="center", va="bottom", fontsize=_size("label"), color=_colour("soft_ink"), zorder=6)
    if inventory.has_boiler():
        x, y = site["boiler"]["xy_m"]
        ax.plot(x, y, marker="s", markersize=size, color=_colour("blue"), markeredgecolor=_colour("surface"),
                markeredgewidth=edge, linestyle="none", zorder=5)
        if labels:
            ax.text(x + gap, y, "boiler", ha="left", va="center", fontsize=_size("label"), color=_colour("soft_ink"), zorder=6)

    # The label of a building sits on its centre line, north of its south wall by the offset or, in a shallow one, half its depth.
    for building in site["building"] if labels else []:
        xs = [c[0] for c in building["corners_m"]]
        ys = [c[1] for c in building["corners_m"]]
        offset = min(_settings("site_plan")["building_label_offset_m"], (max(ys) - min(ys)) / 2)
        ax.text(sum(xs) / len(xs), min(ys) + offset, f"building, {building['height_m']:g} m high", ha="center", va="center",
                fontsize=_size("label"), color=_colour("soft_ink"), zorder=6, clip_on=True)


# ------------------------------------------------------------------- site plan

def site_plan() -> None:
    """Plan of the sources, the buildings, the property line and the receptors near them."""
    site = config.site()
    cfg = _settings("site_plan")
    rows = config.read_csv(config.RESULTS / "receptors.csv")
    fig, ax = plt.subplots(figsize=cfg["figure_size_in"])
    x = np.array([float(r["x_m"]) for r in rows])
    y = np.array([float(r["y_m"]) for r in rows])
    kind = np.array([r["kind"] for r in rows])

    # Receptors within the plotting window about the receptor centre, by kind.
    cx, cy = site["receptors"]["centre_m"]
    hx, hy = cfg["window_half_m"]
    near = (np.abs(x - cx) <= hx) & (np.abs(y - cy) <= hy)
    grids = site["receptors"]["grids"]                                   # [half_width_m, spacing_m], innermost first
    grid = near & ~np.char.startswith(kind, "boundary") & ~np.char.startswith(kind, "discrete")
    ax.scatter(x[grid], y[grid], s=5, color=_colour("axis"), linewidths=0,
               label=f"grid receptors ({grids[0][1]:g} m, then {grids[1][1]:g} m)")
    edge = near & np.char.startswith(kind, "boundary")
    ax.scatter(x[edge], y[edge], s=11, color=_colour("soft_ink"), linewidths=0, label=f"boundary receptors ({site['boundary']['spacing_m']:g} m)")
    _site_outline(ax)

    # Legend entries for the outline, which is drawn as patches and markers without labels.
    units_n, height = len(site["generator"]["unit"]), site["generator"]["stack_height_m"]
    ax.plot([], [], marker="o", color=_colour("orange"), linestyle="none", markersize=_mark("marker_pt"),
            label=f"generator {'stack 1' if units_n == 1 else f'stacks 1 to {units_n}'}, {height:g} m")
    if inventory.has_boiler():
        ax.plot([], [], marker="s", color=_colour("blue"), linestyle="none", markersize=_mark("marker_pt"),
                label=f"boiler stack, {site['boiler']['stack_height_m']:g} m")
    ax.plot([], [], color=_colour("soft_ink"), linewidth=_mark("property_width_pt"), linestyle=_dashes("outline"), label="property boundary")
    ax.set_xlim(*cfg["xlim_m"])
    ax.set_ylim(*cfg["ylim_m"])
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xlabel("east (m)")
    ax.set_ylabel("north (m)")
    ax.set_title(f"Site plan: sources, {'building' if len(site['building']) == 1 else 'buildings'}, boundary and near-field receptors")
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
    fig, axes = plt.subplots(1, 2, figsize=cfg["figure_size_in"], subplot_kw={"projection": "polar"})
    for ax, (title, subset) in zip(axes, [("All hours", frame),
                                          (f"Test window, {_window(window)}", frame[frame["hour"].isin(window)])]):
        valid = subset[subset["valid"]]
        calm = subset["calm"].mean()

        # Stack the speed classes sector by sector. Shares are of every hour in the
        # panel, so the bars, the calm share and the missing hours add to 100%.
        sectors = np.arange(0, 360, width)
        index = ((valid["wind_direction"].to_numpy() + width / 2) % 360 // width).astype(int)   # sector 0 is centred on north
        bottom = np.zeros(cfg["sectors"])
        for k in range(len(bins) - 1):
            in_bin = (valid["wind_speed"].to_numpy() >= bins[k]) & (valid["wind_speed"].to_numpy() < bins[k + 1])
            share = np.array([(in_bin & (index == s)).sum() for s in range(cfg["sectors"])]) / max(len(subset), 1) * units.PERCENT
            ax.bar(np.radians(sectors), share, width=np.radians(width * cfg["bar_width_share"]), bottom=bottom, color=cfg["class_colours"][k],
                   edgecolor=_colour("surface"), linewidth=0.5, label=labels[k] if ax is axes[0] else None)
            bottom += share

        # Compass orientation: north up, clockwise, direction the wind blows from.
        ax.set_theta_zero_location("N")
        ax.set_theta_direction(-1)
        ax.set_xticks(np.radians([0, 90, 180, 270]), ["N", "E", "S", "W"])
        ax.set_yticks(cfg["radial_ticks_pct"])
        ax.set_yticklabels([f"{t:g}%" for t in cfg["radial_ticks_pct"]], fontsize=_size("cell"), color=_colour("muted"))
        ax.set_rlabel_position(12)
        ax.spines["polar"].set_color(_colour("axis"))
        ax.set_title(f"{title}\ncalm {calm:.1%} of hours", fontsize=_size("panel"), loc="center", pad=14)
    outer = max(ax.get_ylim()[1] for ax in axes)                    # one radial scale, so the two roses compare
    for ax in axes:
        ax.set_ylim(0, outer)
    fig.legend(title="wind speed (m/s)", loc="lower center", ncol=len(labels), bbox_to_anchor=(0.5, -0.04),
               fontsize=_size("value"), title_fontsize=_size("value"))
    m = site["meteorology"]
    years = m["years"]
    fig.suptitle(f"Wind at {m['surface_station']}, {min(years)} to {max(years)} (direction the wind blows from)",
                 x=0.02, y=1.08, ha="left", fontsize=_size("title"), fontweight="semibold")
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
    fig, ax = plt.subplots(figsize=cfg["figure_size_in"])
    cmap = ListedColormap(cfg["class_colours"])
    norm = BoundaryNorm(bounds, cmap.N)
    ax.imshow(data, aspect="auto", cmap=cmap, norm=norm)
    ax.set_yticks(range(len(variables)), [v for _, v in variables])

    # Ticks at the months of the configuration. White minor gridlines separate the cells.
    ticks = [i for i, r in enumerate(rows) if int(r["month"]) in cfg["tick_months"]]
    ax.set_xticks(ticks, [f"{calendar.month_abbr[int(rows[i]['month'])]} {rows[i]['year']}" for i in ticks])
    ax.set_xticks(np.arange(-0.5, len(rows), 1), minor=True)
    ax.set_yticks(np.arange(-0.5, len(variables), 1), minor=True)
    ax.grid(which="minor", color=_colour("surface"), linewidth=1.5)
    ax.grid(which="major", visible=False)

    # Months that fail the test carry their value. The last row, the hours
    # AERMOD can model, is a result of the others and is not tested.
    for i in range(data.shape[0] - 1):
        for j in range(data.shape[1]):
            if data[i, j] < threshold:
                ax.text(j, i, f"{data[i, j]:.0f}", ha="center", va="center", fontsize=_size("cell"), color=_colour("ink"))
    for spine in ax.spines.values():
        spine.set_visible(False)
    handles = [Rectangle((0, 0), 1, 1, color=c) for c in cfg["class_colours"]]
    names = ([f"under {bounds[1]:g}%"] + [f"{lo:g} to {hi:g}%" for lo, hi in zip(bounds[1:-2], bounds[2:-1])]
             + [f"{bounds[-2]:g}% and over"])
    ax.legend(handles, names, loc="upper left", bbox_to_anchor=(1.01, 1.0), title="share of hours")
    ax.set_title(f"Data recovery by month against the BC guideline's {threshold:g}% rule (numbers mark the months that miss it)")
    save(fig, cfg["file"])


# -------------------------------------------------------------- concentration

def _field_map(column: str, title: str, cfg: dict, half: float, objective: float | None = None, baseline: float | None = None,
               unit_label: str = CONCENTRATION_UNIT) -> None:
    """Filled contours of one column of receptor_fields.csv in a square about the receptor centre.

    ``cfg`` is the table of the map in ``config/figures.toml`` and ``half`` the
    half-width of the square in metres. When an objective and a
    baseline are given and the field crosses their difference, that contour is
    drawn as well. It is the increment that would bring the total to the
    objective.
    """
    cx, cy = config.site()["receptors"]["centre_m"]
    rows = config.read_csv(config.RESULTS / "receptor_fields.csv")
    x = np.array([float(r["x_m"]) for r in rows])
    y = np.array([float(r["y_m"]) for r in rows])
    z = np.array([float(r[column]) for r in rows])
    keep = (np.abs(x - cx) <= half * _map("receptor_margin")) & (np.abs(y - cy) <= half * _map("receptor_margin"))
    levels = cfg["levels_ug_m3"]
    if z[keep].max() > levels[-1]:                    # the top interval always covers the highest value
        step = levels[-1] - levels[-2]
        levels = levels[:-1] + [float(np.ceil(z[keep].max() / step) * step)]
    fig, ax = plt.subplots(figsize=cfg["figure_size_in"])
    cmap = ListedColormap(_settings("style")["colours"]["sequence"][:len(levels) - 1])
    norm = BoundaryNorm(levels, cmap.N)
    filled = ax.tricontourf(x[keep], y[keep], z[keep], levels=levels, cmap=cmap, norm=norm, extend="neither")
    ax.tricontour(x[keep], y[keep], z[keep], levels=levels[1:-1], colors=_colour("surface"), linewidths=_map("contour_width_pt"))

    # Room left under the objective once the baseline is added.
    if objective is not None and baseline is not None and objective - baseline > 0:
        room = objective - baseline
        if z[keep].max() > room > z[keep].min():
            ax.tricontour(x[keep], y[keep], z[keep], levels=[room], colors=_colour("critical"), linewidths=_map("limit_width_pt"))
            ax.plot([], [], color=_colour("critical"), linewidth=_map("limit_width_pt"), label=f"{room:.0f} {unit_label}: objective minus baseline")
            ax.legend(loc="lower right", fontsize=_size("label"))
    _site_outline(ax, labels=False, small=cfg["small_markers"], mask=cfg["mask_property"])

    # Mark the highest receptor inside the frame and put its label on the side away from the centre.
    inside = (np.abs(x - cx) <= half) & (np.abs(y - cy) <= half)
    top = int(np.argmax(np.where(inside, z, -1)))
    ax.plot(x[top], y[top], marker="x", color=_colour("ink"), markersize=_map("highest_marker_pt"),
            markeredgewidth=_map("highest_marker_width_pt"), linestyle="none")
    away = np.array([x[top] - cx, y[top] - cy])
    away = away / max(float(np.hypot(*away)), 1e-9) * _map("highest_label_gap_pt")   # label offset along that direction
    ax.annotate(f"highest: {z[top]:.0f} {unit_label}", xy=(x[top], y[top]), xytext=(away[0], away[1]), textcoords="offset points",
                ha="center", va="center", fontsize=_size("value"), color=_colour("ink"),
                bbox={"facecolor": _colour("surface"), "edgecolor": "none", "alpha": _map("box_opacity"), "pad": _map("box_margin_pt")},
                arrowprops={"arrowstyle": "-", "color": _colour("soft_ink"), "linewidth": _map("pointer_width_pt")})
    ax.set_xlim(cx - half, cx + half)
    ax.set_ylim(cy - half, cy + half)
    ax.set_aspect("equal")
    ax.grid(False)
    ax.set_xlabel("east (m)")
    ax.set_ylabel("north (m)")
    ax.set_title(title, fontsize=_size("panel"))
    bar = fig.colorbar(filled, ax=ax, shrink=_map("colour_bar_length"), pad=_map("colour_bar_gap"), ticks=levels)
    bar.outline.set_visible(False)
    bar.set_label(unit_label, color=_colour("soft_ink"))
    _north_and_scale(ax, cfg["scale_bar_m"], _length(cfg["scale_bar_m"]))
    save(fig, cfg["file"])


def concentration_maps() -> None:
    """Maps of the 1-hour NO2 design value of the scenario that each map names: near field by total conversion, domain by ARM2.

    A map whose settings name no scenario is not drawn.
    """
    site, near, domain = config.site(), _settings("map_near"), _settings("map_domain")
    for unused in (cfg for cfg in (near, domain) if "scenario" not in cfg):
        _leave_out(unused["file"])
    if "scenario" not in near and "scenario" not in domain:
        return
    objective = _objective("no2_1h")
    quantity = f"{objective['period']} {objective['pollutant']}"         # "1-hour NO2"
    summary = config.read_csv(config.RESULTS / "results_summary.csv")
    baseline = float(next(r["baseline_ug_m3"] for r in summary if r["objective"] == objective["id"]))
    category = site["baseline"]["station_category_for_arm2"]
    outer = max(g[0] for g in site["receptors"]["grids"])               # half-width of the outer grid, m
    labels, disclaimer = scenario_labels(), _settings("common")["disclaimer"]
    if "scenario" in near:
        _field_map(field_column(near["scenario"], "no2_dv_total_conversion"),
                   f"{labels[near['scenario']]}: {quantity} in the objective's form, total conversion\n"
                   f"Modelled increment near the site. {disclaimer}",
                   near, near["half_width_m"])
    if "scenario" in domain:
        _field_map(field_column(domain["scenario"], "no2_dv_arm2"),
                   f"{labels[domain['scenario']]}: {quantity} in the objective's form, BC ARM2 {category} curve\n"
                   f"Modelled increment over the {2 * outer / units.M_PER_KM:g} km domain. {disclaimer}",
                   domain, outer, objective["value_ug_m3"], baseline)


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

    titles = cfg["titles"]
    panels = [("nox_g_per_s", titles["emission_rate"], lambda v: trend(v)),
              ("per_unit_rate_ug_m3_per_g_s", titles["per_unit_rate"].format(unit=CONCENTRATION_UNIT), lambda v: trend(v, "more plume rise")),
              ("max_1h_nox_ug_m3", titles["result"].format(unit=CONCENTRATION_UNIT), lambda v: f"the product: {governs} governs")]
    fig, axes = plt.subplots(1, 3, figsize=cfg["figure_size_in"])
    for ax, (key, label, note) in zip(axes, panels):
        values = [float(r[key]) for r in rows]
        ax.bar(range(len(rows)), values, width=cfg["bar_width"], color=_colour("blue"))
        for i, v in enumerate(values):
            ax.text(i, v, f"{v:,.0f}" if v >= cfg["whole_numbers_from"] else f"{v:.2f}", ha="center", va="bottom",
                    fontsize=_size("label"), color=_colour("ink"))
        ax.set_xticks(range(len(rows)), [f"{l}%" for l in load])
        ax.set_title(label, fontsize=_size("body"))
        ax.set_xlabel(note(values), fontsize=_size("value"))
        ax.grid(axis="x", visible=False)
        ax.set_ylim(0, max(values) * cfg["headroom"])   # room for the value labels
    fig.suptitle(f"One generator screened at {_count(len(rows))} loads with AERSCREEN", x=0.01, ha="left",
                 fontsize=_size("title"), fontweight="semibold", y=1.04)
    save(fig, cfg["file"])


def evidence_comparison() -> None:
    """One pollutant of one engine from the data sheet, the certification limit and AP-42, in g/bhp-h."""
    cfg = _settings("evidence_comparison")
    rows = [r for r in config.read_csv(config.RESULTS / "evidence_comparison.csv") if r["pollutant"] == cfg["pollutant"]]
    fig, ax = plt.subplots(figsize=cfg["figure_size_in"])

    # Kinds as written by the inventory step: colour, marker, legend text, and the source they come from.
    kinds = {"hourly rate at one load, nominal": (_colour("blue"), "o", "data sheet: hourly rate at one load", "data sheet"),
             "cycle average": (_colour("aqua"), "D", "data sheet weighted over the certification cycle", "data sheet"),
             "limit on the cycle average": (_colour("ink"), "|", "certification limit on that cycle average", "certification"),
             "population average, all makers and duty cycles": (_colour("orange"), "s", cfg["population_label"], "AP-42")}
    names = []
    for i, r in enumerate(rows):
        colour, marker, _, _ = kinds[r["kind"]]
        value = float(r["g_per_bhp_h"])
        ax.plot([0, value], [i, i], color=_colour("grid"), linewidth=1.2, zorder=1)
        ax.plot(value, i, marker=marker, markersize=11 if marker == "|" else 8, color=colour, markeredgewidth=2.2 if marker == "|" else 0.8,
                markeredgecolor=colour if marker == "|" else _colour("surface"), linestyle="none", zorder=3)
        ax.text(value + 0.18, i, f"{value:.2f}", va="center", fontsize=_size("value"), color=_colour("ink"))
        names.append(re.sub(r" \([^()]*\)$", "", r["quantity"]))   # a closing note in brackets is left to the tables
    ax.set_yticks(range(len(rows)), names)
    ax.invert_yaxis()
    ax.set_xlim(*cfg["xlim_g_per_bhp_h"])
    ax.grid(axis="y", visible=False)
    adds = any(item["pollutant"] == cfg["pollutant"] and "sheet_adds" in item for item in config.load("inventory")["comparison"])
    ax.set_xlabel(cfg["x_label"].format(pollutant=cfg["pollutant"]) + (cfg["adds_remark"] if adds else ""))
    for colour, marker, label, _ in kinds.values():
        ax.plot([], [], marker=marker, color=colour, linestyle="none", markersize=8, markeredgewidth=2 if marker == "|" else 0.8, label=label)
    ax.legend(loc="upper right", fontsize=_size("label"))
    sources = {kinds[r["kind"]][3] for r in rows}
    ax.set_title(f"{_count(len(sources)).capitalize()} kinds of evidence for one engine. They are not interchangeable")
    save(fig, cfg["file"])


def no2_budget() -> None:
    """Baseline plus increment at the highest receptor, per scenario and NO2 tier, against the objective.

    The title states how much of the objective the baseline takes, worked out
    from the baseline and the objective value. A case in which no scenario has
    the 1-hour statistic has no such figure.
    """
    cfg = _settings("no2_budget")
    objective = _objective("no2_1h")
    value = objective["value_ug_m3"]
    quantity = f"{objective['period']} {objective['pollutant']}"
    summary = config.read_csv(config.RESULTS / "results_summary.csv")

    # One row per tier for each scenario with this statistic, in reading order. The
    # tier names are the leading words of the method labels in results_summary.csv.
    labels = {name: label for name, label in scenario_labels().items() if "no2_1h" in config.scenarios()[name]["results"]}
    picks = [(scenario, tier) for scenario in labels for tier in ("Tier 3", "Tier 2", "Tier 1")]
    tiers = {"Tier 1": "total conversion", "Tier 2": "ARM2", "Tier 3": "ozone-limiting"}
    if not picks:
        _leave_out(cfg["file"])
        return
    rows = []
    for scenario, tier in picks:
        r = next(r for r in summary if r["scenario"] == scenario and r["objective"] == objective["id"] and r["method"].startswith(tier))
        rows.append((f"{labels[scenario]}, {tiers[tier]}", float(r["increment_ug_m3"]), float(r["baseline_ug_m3"])))
    fig, ax = plt.subplots(figsize=cfg["figure_size_in"])
    baseline = rows[0][2]
    for i, (label, increment, base) in enumerate(rows):
        ax.plot([base, base + increment], [i, i], color=_colour("blue"), linewidth=2.2, solid_capstyle="round", zorder=2)
        ax.plot(base + increment, i, marker="o", markersize=7.5, color=_colour("blue"), markeredgecolor=_colour("surface"), markeredgewidth=0.9, zorder=3)
        ax.text((base + increment) * 1.09, i, f"{base + increment:,.0f}", va="center", fontsize=_size("value"), color=_colour("ink"))

    # Reference lines for the baseline and the objective, labelled above the first row.
    ax.axvline(baseline, color=_colour("muted"), linewidth=1.2)
    ax.axvline(value, color=_colour("critical"), linewidth=1.6)
    ax.text(baseline * 0.97, -0.75, f"baseline {baseline:.0f}", ha="right", va="center", fontsize=_size("value"), color=_colour("soft_ink"))
    ax.text(value * 1.03, -0.75, f"objective {value:g}", ha="left", va="center", fontsize=_size("value"), color=_colour("critical"))
    ax.set_xscale("log")
    ax.set_xlim(*cfg["xlim_ug_m3"])
    ax.set_ylim(len(rows) - 1 + cfg["room_below_rows"], -cfg["room_above_rows"])   # first row on top
    ax.set_yticks(range(len(rows)), [r[0] for r in rows])
    ax.set_xticks(cfg["xticks_ug_m3"], [f"{t:,}" for t in cfg["xticks_ug_m3"]])
    ax.grid(axis="y", visible=False)
    ax.set_xlabel(f"{quantity} in the objective's form at the highest receptor: baseline plus modelled increment ({CONCENTRATION_UNIT}, log scale)")

    share = baseline / value
    if share > 1.0:
        finding = f"The baseline alone exceeds the {quantity} objective"
    elif share > cfg["most_share"]:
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
    fig, axes = plt.subplots(1, 2, figsize=cfg["figure_size_in"])
    for curve, colour, label in [(category, _colour("blue"), f"BC {category} stations (used here)"),
                                 ("us_epa", _colour("orange"), "US EPA default (built into AERMOD)")]:
        ratio = post.arm2_ratio(nox, curve) if curve != "us_epa" else np.clip(
            np.polynomial.polynomial.polyval(nox, post.arm2_coefficients()["us_epa"]), us_low, us_high)
        axes[0].plot(nox, ratio, color=colour, label=label)
        axes[1].plot(nox, nox * ratio, color=colour)
    axes[0].set_ylim(0, cfg["ratio_ylim"])
    axes[0].set_xlabel(cfg["x_label"].format(unit=CONCENTRATION_UNIT))
    axes[0].set_title(cfg["ratio_title"], fontsize=_size("panel"))
    axes[0].legend(loc="upper right")

    # Second panel: NO2 against NOx, with total conversion (ratio 1) dotted for reference.
    axes[1].plot(nox, nox, color=_colour("muted"), linewidth=1.2, linestyle=_dashes("dots"))
    axes[1].text(*cfg["line_label_at_ug_m3"], "total conversion", rotation=cfg["line_label_angle_deg"], fontsize=_size("label"), color=_colour("soft_ink"))
    axes[1].set_xlabel(cfg["x_label"].format(unit=CONCENTRATION_UNIT))
    axes[1].set_title(cfg["no2_title"].format(unit=CONCENTRATION_UNIT), fontsize=_size("panel"))
    axes[1].set_ylim(0, cfg["no2_ylim_ug_m3"])
    fig.suptitle("Tier 2 conversion: the BC ARM2 curve beside the US default", x=0.01, ha="left", fontsize=_size("title"),
                 fontweight="semibold", y=1.03)
    save(fig, cfg["file"])


# -------------------------------------------------------------- location map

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
    names = list(landcover.tables()["roughness"])
    colours, labels = config.load("landcover")["land_use"]["colours"], config.load("landcover")["land_use"]["labels"]
    cmap = ListedColormap([colours[n] for n in names])
    fig, ax = plt.subplots(figsize=cfg["figure_size_in"])
    ax.pcolormesh(dx / units.M_PER_KM, dy / units.M_PER_KM, np.ma.masked_less(types, 0), cmap=cmap, vmin=-0.5,
                  vmax=len(names) - 0.5, shading="nearest", rasterized=True)

    km_per_deg_lon = units.M_PER_DEG_LON_EQ / units.M_PER_KM
    km_per_deg_lat = units.M_PER_DEG_LAT / units.M_PER_KM

    def xy(lat, lon):
        """Local east and north offsets in km from the map origin."""
        return ((lon - lon0) * km_per_deg_lon * math.cos(math.radians(lat0)), (lat - lat0) * km_per_deg_lat)

    def beside(x, y, offset):
        """The place of a label, at a configured distance east and north of its mark."""
        return x + cfg[offset][0], y + cfg[offset][1]

    # Airport station with the two averaging areas of the surface characteristics.
    station = config.load("landcover")["around_station"]
    radius_km = station["roughness_radius_m"] / units.M_PER_KM
    box_km = station["box_half_width_m"] / units.M_PER_KM           # half-width of the square
    sx, sy = xy(m["surface_latitude"], m["surface_longitude"])
    ax.add_patch(plt.Circle((sx, sy), radius_km, fill=False, edgecolor=_colour("ink"), linewidth=1.0))
    ax.add_patch(Rectangle((sx - box_km, sy - box_km), 2 * box_km, 2 * box_km, fill=False, edgecolor=_colour("ink"), linewidth=1.0,
                           linestyle=_dashes("outline")))
    ax.plot(sx, sy, marker="^", markersize=8, color=_colour("ink"), markeredgecolor=_colour("surface"), linestyle="none")
    ax.annotate(f"airport weather station\n{radius_km:g} km circle: roughness\n{2 * box_km:g} km box: albedo, Bowen ratio",
                xy=(sx, sy), xytext=beside(sx, sy, "airport_label_offset_km"),
                fontsize=_size("label"), color=_colour("ink"),
                bbox={"facecolor": _colour("surface"), "edgecolor": "none", "alpha": cfg["label_box_opacity"], "pad": _map("box_margin_pt")},
                arrowprops={"arrowstyle": "-", "color": _colour("soft_ink"), "linewidth": _map("pointer_width_pt")})

    # Notional site and baseline station.
    px, py = xy(site["site"]["latitude"], site["site"]["longitude"])
    ax.plot(px, py, marker="*", markersize=13, color=_colour("orange"), markeredgecolor=_colour("surface"), linestyle="none")
    ax.annotate("notional site", xy=(px, py), xytext=beside(px, py, "site_label_offset_km"), fontsize=_size("value"), color=_colour("ink"),
                bbox={"facecolor": _colour("surface"), "edgecolor": "none", "alpha": cfg["label_box_opacity"], "pad": _map("box_margin_pt")},
                arrowprops={"arrowstyle": "-", "color": _colour("soft_ink"), "linewidth": _map("pointer_width_pt")})
    qx, qy = xy(b["latitude"], b["longitude"])
    ax.plot(qx, qy, marker="s", markersize=7, color=_colour("blue"), markeredgecolor=_colour("surface"), linestyle="none")
    ax.annotate(f"{b['station']}\nbaseline station", xy=(qx, qy), xytext=beside(qx, qy, "baseline_label_offset_km"),
                fontsize=_size("value"), color=_colour("ink"),
                bbox={"facecolor": _colour("surface"), "edgecolor": "none", "alpha": cfg["label_box_opacity"], "pad": _map("box_margin_pt")},
                arrowprops={"arrowstyle": "-", "color": _colour("soft_ink"), "linewidth": _map("pointer_width_pt")})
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
    ax.legend([Rectangle((0, 0), 1, 1, color=colours[n]) for n in present], [labels[n] for n in present],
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
    fig, axes = plt.subplots(1, 2, figsize=cfg["figure_size_in"], sharex=True, sharey=True)
    lo, hi = cfg["axis_ug_m3"]
    ticks = cfg["ticks_ug_m3"]
    for ax, ref, key, title in [(axes[0], "aermod_prime_hours", "calpuff_prime", "CALPUFF with PRIME downwash (the hours it completed)"),
                                (axes[1], "aermod_three_years", "calpuff_isc_three_years", f"CALPUFF with ISC-type downwash ({years} years)")]:
        a = np.array([float(r[ref]) for r in rows])
        c = np.array([float(r[key]) for r in rows])

        # The 1:1 line and the band within the factor, then the paired quantiles.
        ax.plot([lo, hi], [lo, hi], color=_colour("muted"), linewidth=1.0)
        ax.plot([lo, hi], [factor * lo, factor * hi], color=_colour("axis"), linewidth=0.9, linestyle=_dashes("band"))
        ax.plot([lo, hi], [lo / factor, hi / factor], color=_colour("axis"), linewidth=0.9, linestyle=_dashes("band"))
        ax.plot(a, c, marker="o", markersize=3.2, linestyle="none", color=_colour("blue"), markeredgecolor="none")
        ax.set_xscale("log")
        ax.set_yscale("log")
        ax.set_xlim(lo, hi)
        ax.set_ylim(lo, hi)
        ax.set_aspect("equal")
        ax.set_title(title, fontsize=_size("panel"), loc="left")
        ax.set_xlabel(f"AERMOD ({CONCENTRATION_UNIT})")
        ax.text(lo * 2.3, lo * 3.0, "1 to 1", ha="center", va="center", fontsize=_size("note"), color=_colour("soft_ink"), rotation=cfg["line_label_angle_deg"])
        ax.set_xticks(ticks, [f"{t:,}" for t in ticks])
        ax.set_yticks(ticks, [f"{t:,}" for t in ticks])
    axes[0].set_ylabel(f"CALPUFF ({CONCENTRATION_UNIT})")
    fig.suptitle(cfg["title"].format(factor=band),
                 x=0.02, y=1.02, ha="left", fontsize=_size("title"), fontweight="semibold")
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
