"""Labels of the figures that are read from the configuration."""

import inspect

import matplotlib.pyplot as plt
import numpy as np
import pytest

from plumetrace import config, plots
from plumetrace.schema import ConfigError


def test_year_of_the_land_cover_map():
    assert plots._edition(config.load("landcover")["service"]["coverage"]) == "2020"
    with pytest.raises(ConfigError, match="'landcover-latest' has no year"):
        plots._edition("landcover-latest")


@pytest.fixture
def drawn(monkeypatch):
    """The figures that a test draws, by name, in place of files."""
    figures = {}
    monkeypatch.setattr(plots, "save", lambda fig, name: figures.setdefault(name, fig))
    with plt.rc_context():
        plots.style()
        yield figures
    plt.close("all")


@pytest.fixture
def change(monkeypatch):
    """Sets a key of ``figures.toml`` for one test, given as a path such as "no2_budget/most_share"."""

    def set_value(path, value):
        *tables, key = path.split("/")
        table = config.load("figures")
        for name in tables:
            table = table[name]
        assert key in table
        monkeypatch.setitem(table, key, value)

    return set_value


def texts(fig):
    return [text.get_text() for text in fig.findobj(plt.Text) if text.get_text()]


def names(table):
    for name, value in table.items():
        yield name
        if isinstance(value, dict):
            yield from names(value)


FUNCTIONS = {
    "common": [plots],
    "style": [plots],
    "site_plan": [plots.site_plan, plots._site_outline],
    "wind_rose": [plots.wind_rose],
    "completeness": [plots.completeness],
    "map_near": [plots._field_map, plots.concentration_maps],
    "map_domain": [plots._field_map, plots.concentration_maps],
    "screening_by_load": [plots.screening_by_load],
    "evidence_comparison": [plots.evidence_comparison],
    "no2_budget": [plots.no2_budget],
    "arm2_curves": [plots.arm2_curves],
    "location_map": [plots.location_map],
    "calpuff_quantiles": [plots.calpuff_quantiles],
}


@pytest.mark.parametrize("section", config.load("figures"))
def test_every_setting_is_named_in_the_function_that_draws_the_figure(section):
    source = "".join(inspect.getsource(item) for item in FUNCTIONS[section])
    assert [name for name in names(config.load("figures")[section]) if f'"{name}"' not in source] == []


FIGURES_FROM_TABLES = {
    "site_plan": plots.site_plan,
    "completeness": plots.completeness,
    "screening_by_load": plots.screening_by_load,
    "evidence_comparison": plots.evidence_comparison,
    "no2_budget": plots.no2_budget,
    "arm2_curves": plots.arm2_curves,
    "calpuff_quantiles": plots.calpuff_quantiles,
    "map_near": plots.concentration_maps,
    "map_domain": plots.concentration_maps,
}


@pytest.mark.parametrize("figure", FIGURES_FROM_TABLES)
def test_figure_has_its_configured_size(drawn, change, figure):
    change(f"{figure}/figure_size_in", [5.0, 3.0])
    FIGURES_FROM_TABLES[figure]()
    assert list(drawn[config.load("figures")[figure]["file"]].get_size_inches()) == [5.0, 3.0]


def test_saved_figure_has_the_configured_margin(change, monkeypatch, tmp_path):
    saved = {}
    monkeypatch.setattr(config, "FIGURES", tmp_path / "figures")
    fig = plt.figure()
    monkeypatch.setattr(fig, "savefig", lambda path, **options: saved.update(options, name=path.name))
    change("style/margin_in", 0.4)
    plots.save(fig, "one")
    assert (saved["name"], saved["pad_inches"]) == ("one.png", 0.4)


def test_style_takes_widths_and_resolution_from_the_configuration(change):
    change("style/lines_pt/axes", 1.5)
    change("style/lines_pt/grid", 1.25)
    change("style/lines_pt/data", 3.0)
    change("style/saved_dpi", 150)
    change("style/screen_dpi", 90)
    names = ["axes.linewidth", "grid.linewidth", "lines.linewidth", "savefig.dpi", "figure.dpi"]
    with plt.rc_context():
        plots.style()
        assert [plt.rcParams[name] for name in names] == [1.5, 1.25, 3.0, 150, 90]


@pytest.mark.parametrize(("small", "size"), [(False, 9), (True, 2)])
def test_stack_markers_follow_the_size_of_the_map(change, small, size):
    change("style/site_marks/marker_pt", 9)
    change("style/site_marks/small_marker_pt", 2)
    fig, ax = plt.subplots()
    plots._site_outline(ax, labels=False, small=small)
    plt.close(fig)
    stacks = len(config.site()["generator"]["unit"]) + 1
    assert [line.get_markersize() for line in ax.lines] == [size] * stacks


@pytest.fixture
def yard(monkeypatch, no_boiler):
    """Two buildings beside one generator, and no boiler."""
    site = config.site()
    shed = {"id": "SHED", "height_m": 3.0, "corners_m": [[70.0, 5.0], [90.0, 5.0], [90.0, 25.0], [70.0, 25.0]]}
    monkeypatch.setitem(site, "building", [*site["building"], shed])
    monkeypatch.setitem(site["generator"], "unit", site["generator"]["unit"][:1])


def test_every_building_is_drawn_and_named(yard, change):
    change("site_plan/building_label_offset_m", 2)
    kiosk = {"id": "KIOSK", "height_m": 2.0, "corners_m": [[500.0, 0.0], [510.0, 0.0], [510.0, 3.0], [500.0, 3.0]]}
    config.site()["building"].append(kiosk)
    fig, ax = plt.subplots()
    plots._site_outline(ax)
    plt.close(fig)
    outlines = [patch.get_xy()[:-1].tolist() for patch in ax.patches[1:]]  # the first is the property line
    assert outlines == [building["corners_m"] for building in config.site()["building"]]
    assert len(ax.lines) == 1  # the stack of the generator
    labels = [text for text in ax.texts if "building" in text.get_text()]
    assert [text.get_position() for text in labels] == [(30.0, 2.0), (80.0, 7.0), (505.0, 1.5)]
    assert all(text.get_clip_on() for text in labels)  # one outside the plan does not widen the figure
    assert "boiler" not in [text.get_text() for text in ax.texts]


def test_site_plan_of_one_generator_and_two_buildings(yard, drawn):
    plots.site_plan()
    found = texts(drawn["site_plan"])
    assert "Site plan: sources, buildings, boundary and near-field receptors" in found
    assert "generator stack 1, 12 m" in found
    assert not [text for text in found if "boiler" in text]


def test_budget_has_no_row_for_a_boiler_that_is_not_there(yard, drawn):
    plots.no2_budget()
    found = texts(drawn["no2_budget"])
    assert "One engine in every hour (bound)" in " ".join(found)
    assert "Boiler alone" not in " ".join(found)


def test_scale_bar_and_arrow_stand_at_their_fractions_of_the_map(change):
    for key, value in {"side_inset": 0.1, "bar_inset": 0.2, "arrow_tip_inset": 0.12, "arrow_label_inset": 0.3}.items():
        change(f"style/map_frame/{key}", value)
    fig, ax = plt.subplots()
    ax.set(xlim=(0, 100), ylim=(0, 10))
    plots._north_and_scale(ax, 20, "20 m")
    plt.close(fig)
    assert ax.lines[0].get_xydata().tolist() == [[10, 2], [30, 2]]
    arrow = ax.texts[1]
    assert (arrow.xy, arrow.get_position()) == ((90, 8.8), (90, 7))


def test_months_with_a_label_come_from_the_configuration(drawn, change):
    change("completeness/tick_months", [4])
    plots.completeness()
    labels = [label.get_text() for label in drawn["met_completeness"].axes[0].get_xticklabels()]
    years = config.site()["meteorology"]["years"]
    assert labels == [f"Apr {year}" for year in years]


@pytest.mark.parametrize(("limit", "whole"), [(0, True), (1e9, False)])
def test_bar_labels_lose_their_decimals_from_the_configured_value(drawn, change, limit, whole):
    change("screening_by_load/whole_numbers_from", limit)
    plots.screening_by_load()
    labels = [text.get_text() for ax in drawn["screening_by_load"].axes for text in ax.texts]
    assert len(labels) == 12
    assert all(("." not in label) == whole for label in labels)


def test_screening_axis_has_the_configured_headroom(drawn, change):
    change("screening_by_load/headroom", 2)
    plots.screening_by_load()
    for ax in drawn["screening_by_load"].axes:
        assert ax.get_ylim()[1] == pytest.approx(2 * max(bar.get_height() for bar in ax.patches))


@pytest.mark.parametrize(
    ("pollutant", "label"),
    [
        ("NOx", "NOx, g per brake horsepower-hour (the cycle rows include hydrocarbons)"),
        ("CO", "CO, g per brake horsepower-hour"),
        ("PM", "PM, g per brake horsepower-hour"),
    ],
)
def test_evidence_of_a_pollutant(drawn, change, pollutant, label):
    change("evidence_comparison/pollutant", pollutant)
    plots.evidence_comparison()
    (ax,) = drawn["evidence_comparison"].axes
    rows = [row for row in config.read_csv(config.RESULTS / "evidence_comparison.csv") if row["pollutant"] == pollutant]
    assert [text.get_text() for text in ax.texts] == [f"{float(row['g_per_bhp_h']):.2f}" for row in rows]
    assert ax.get_xlabel() == label


@pytest.mark.parametrize(("share", "words"), [(0.5, "already takes most of"), (1, "% of the 1-hour NO2 objective")])
def test_budget_title_says_most_above_the_configured_share(drawn, change, share, words):
    change("no2_budget/most_share", share)
    plots.no2_budget()
    assert words in drawn["no2_budget"].axes[0].get_title(loc="left")


def test_budget_axis_has_the_configured_room(drawn, change):
    change("no2_budget/room_above_rows", 3)
    change("no2_budget/room_below_rows", 2)
    plots.no2_budget()
    assert drawn["no2_budget"].axes[0].get_ylim() == (13, -3)  # 12 rows, the first at 0 and the last at 11


def test_texts_with_a_unit_or_a_factor_are_filled_in(drawn):
    plots.arm2_curves()
    plots.screening_by_load()
    plots.calpuff_quantiles()
    found = [text for fig in drawn.values() for text in texts(fig)]
    assert not [text for text in found if "{" in text]
    assert "total NOx (\u00b5g/m\u00b3)" in found
    assert any(text.endswith("(dashed: a factor of two)") for text in found)


def test_wind_rose_takes_colours_and_bar_width(drawn, change, monkeypatch):
    colours = [f"#0000{k}0" for k in range(1, 6)]
    change("wind_rose/class_colours", colours)
    change("wind_rose/bar_width_share", 0.5)
    change("wind_rose/figure_size_in", [5.0, 3.0])
    pandas = pytest.importorskip("pandas")
    hours = pandas.DataFrame(
        {"hour": [12] * 5, "valid": True, "calm": False, "wind_speed": [1, 3, 5, 7, 9], "wind_direction": 90.0}
    )
    monkeypatch.setattr(plots.met, "finished_dir", lambda tag: config.ROOT)
    monkeypatch.setattr(plots.met, "read_sfc", lambda path: hours)
    plots.wind_rose()
    assert list(drawn["wind_rose"].get_size_inches()) == [5.0, 3.0]
    bars = drawn["wind_rose"].axes[0].patches
    assert len(bars) == 16 * 5
    assert [plt.matplotlib.colors.to_hex(bars[16 * k].get_facecolor()) for k in range(5)] == colours
    assert {round(bar.get_width(), 9) for bar in bars} == {round(np.radians(11.25), 9)}


@pytest.fixture
def two_types(monkeypatch):
    """A land cover window of two classes, one row each, that starts at the centre of the map, and their land use types."""
    centre = plots.landcover.to_grid(*config.load("figures")["location_map"]["centre_deg"])
    classes = {land_use: number for number, land_use in plots.landcover.class_to_type().items()}
    first, second = list(classes)[:2]
    cells = np.array([[classes[first]] * 4, [classes[second]] * 4])
    monkeypatch.setattr(plots.landcover, "fetch", lambda *window: (cells, *centre))
    return first, second


def test_location_map_takes_its_size_and_label_places(drawn, change, two_types):
    change("location_map/figure_size_in", [5.0, 3.0])
    change("location_map/site_label_offset_km", [2.0, -3.0])
    plots.location_map()
    fig = drawn["location_map"]
    assert list(fig.get_size_inches()) == [5.0, 3.0]
    label = next(text for text in fig.axes[0].texts if text.get_text() == "notional site")
    assert np.subtract(label.get_position(), label.xy) == pytest.approx([2.0, -3.0])


def test_location_map_takes_the_colours_and_names_of_the_land_use_types(drawn, two_types, monkeypatch):
    settings = config.load("landcover")["land_use"]
    look = dict(zip(two_types, (("#123456", "one name"), ("#abcdef", "another name")), strict=True))
    for land_use, (colour, name) in look.items():
        monkeypatch.setitem(settings["colours"], land_use, colour)
        monkeypatch.setitem(settings["labels"], land_use, name)
    plots.location_map()
    fig = drawn["location_map"]
    fig.canvas.draw()
    ax, to_hex = fig.axes[0], plt.matplotlib.colors.to_hex
    legend, cells = ax.get_legend(), ax.collections[0]
    shown = zip((patch.get_facecolor() for patch in legend.get_patches()), legend.get_texts(), strict=True)
    assert {to_hex(colour): text.get_text() for colour, text in shown} == dict(look.values())
    assert cells.get_visible()
    drawn_colours = [to_hex(colour, keep_alpha=True) for colour in cells.get_facecolor().reshape(-1, 4)]
    assert drawn_colours == ["#123456ff"] * 4 + ["#abcdefff"] * 4


def test_highest_receptor_of_a_map_lies_inside_its_frame(drawn, change, monkeypatch):
    """The highest value stands 210 m east of the centre, where the wider margin keeps it for the contours."""
    x0, y0 = config.site()["receptors"]["centre_m"]
    places = [(x, y) for x in (-210, -100, 0, 100, 210) for y in (-210, 0, 210)]
    rows = [
        {"x_m": x0 + x, "y_m": y0 + y, "field": 9 if (x, y) == (210, 0) else 5 if (x, y) == (100, 0) else 1}
        for x, y in places
    ]
    monkeypatch.setattr(config, "read_csv", lambda path: rows)
    change("map_near/levels_ug_m3", [0, 2, 4, 10])
    plots._field_map("field", "title", config.load("figures")["map_near"], 200.0)
    (ax, _) = drawn["map_no2_test_bound_near"].axes
    (label,) = [text for text in ax.texts if text.get_text().startswith("highest")]
    assert label.get_text().startswith("highest: 5 ")
    assert label.xy == (x0 + 100, y0)
