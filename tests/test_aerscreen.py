"""The reader of AERSCREEN's output, on the kept output of the case, and the building it is given."""

import pytest

from plumetrace import aerscreen, config, runs

KEPT = config.MODELS / "aerscreen"


@pytest.fixture
def text():
    return (KEPT / "gen_load_100" / "AERSCREEN.OUT").read_text(encoding="ascii")


def test_kept_output_gives_the_saved_table():
    rows = config.read_csv(config.RESULTS / "screening_by_load.csv")
    assert len(rows) == len(list(KEPT.iterdir()))
    for row in rows:
        folder = KEPT / f"gen_load_{int(row['load_percent']):03d}"
        read = aerscreen.parse((folder / "AERSCREEN.OUT").read_text(encoding="ascii"))
        for name, column in [
            ("max_1h", "max_1h_nox_ug_m3"),
            ("boundary_1h", "boundary_1h_nox_ug_m3"),
            ("distance_m", "distance_m"),
            ("flow_direction_deg", "flow_direction_deg"),
            ("wind_speed_m_s", "wind_speed_m_s"),
            ("monin_obukhov_m", "monin_obukhov_m"),
            ("mixing_height_m", "mixing_height_m"),
            ("ambient_k", "ambient_k"),
        ]:
            assert read[name] == float(row[column])


def test_exponents_of_both_signs_are_read(text):
    row = " FLAT TERRAIN        1485.       1485.       1336.       890.8       148.5    "
    boundary = "AMBIENT BOUNDARY    1354. "
    assert text.count(row) == text.count(boundary) == 1
    changed = text.replace(row, " FLAT TERRAIN       0.8415E-02  0.8415E-02  0.7574E-02  0.5049E-02  0.8415E-03 ")
    read = aerscreen.parse(changed.replace(boundary, "AMBIENT BOUNDARY   0.2700E+05"))
    assert (read["max_1h"], read["scaled_24h"], read["scaled_annual"]) == (0.008415, 0.005049, 0.0008415)
    assert read["boundary_1h"] == 27000.0


@pytest.mark.parametrize(
    ("old", "new", "part"),
    [
        ("FLAT TERRAIN  ", "TERRAIN  ", "the maximum on flat terrain with its place"),
        ("  890.8  ", "  *****  ", "the maximum on flat terrain with its place"),
        ("  890.8  ", "  8.9.8  ", "the maximum on flat terrain with its place"),
        ("  890.8  ", "         ", "the maximum on flat terrain with its place"),
        ("  890.8  ", "  1E+999 ", "the maximum on flat terrain with its place"),
        ("AMBIENT BOUNDARY    1354.  ", "AMBIENT BOUNDARY    *****  ", "the value at the ambient boundary"),
        ("AMBIENT BOUNDARY    1354.  ", "AMBIENT BOUNDARY    0.27E  ", "the value at the ambient boundary"),
        ("AMBIENT BOUNDARY    1354.  ", "AMBIENT BOUNDARY           ", "the value at the ambient boundary"),
        ("OVERALL MAXIMUM IMPACT", "MAXIMUM IMPACT", "the meteorology of the overall maximum"),
        # The next block holds another hour under the same headers, and that one must not be taken instead.
        ("0.020 -999. ", "0.020-999.  ", "the meteorology of the overall maximum"),
        ("  10 05 04   4 01", "  10 05 04   4   ", "the meteorology of the overall maximum"),
        ("  305.1    2.0", "  *****    2.0", "the meteorology of the overall maximum"),
        ("  305.1    2.0", "           2.0", "the meteorology of the overall maximum"),
        ("REF TA ", "TA     ", "the meteorology of the overall maximum"),
    ],
)
def test_missing_part_of_the_summary_is_named(text, old, new, part):
    assert old in text
    with pytest.raises(runs.RunError, match=f"lacks part of its summary, {part}"):
        aerscreen.parse(text.replace(old, new))


@pytest.mark.parametrize("first", ["     H0 ", " -10.08  ", "     HT  REF TA ", "   10.0   305.1 "])
def test_lines_lost_up_to_the_next_block_are_noticed(text, first):
    # What is left of the first block then runs on into the block of the ambient boundary.
    start = text.index(first)
    end = text.index("PREDICT AMBIENT BOUNDARY IMPACT")
    assert start < end
    with pytest.raises(runs.RunError, match="the meteorology of the overall maximum"):
        aerscreen.parse(text[:start] + text[end:])


@pytest.mark.parametrize("first", ["     H0 ", " -10.08  "])
def test_lines_lost_beyond_the_title_of_the_next_block_are_noticed(text, first):
    # The same line of the second block then follows the title of the first.
    header = "     H0 "
    start = text.index(first)
    second = text.index(header, text.index(header) + 1)
    end = second if first == header else text.index("  48.63 ", second)
    with pytest.raises(runs.RunError, match="the meteorology of the overall maximum"):
        aerscreen.parse(text[:start] + text[end:])


def test_building_is_the_one_that_the_screening_names(monkeypatch):
    shed = {"id": "SHED", "height_m": 4.0, "corners_m": [[100.0, 0.0], [110.0, 0.0], [110.0, 30.0], [100.0, 30.0]]}
    monkeypatch.setitem(config.site(), "building", [*config.site()["building"], shed])
    first = aerscreen.building_geometry([105.0, 40.0])
    assert (first["height"], first["max_dim"], first["min_dim"], first["orientation"]) == (10.0, 60.0, 40.0, 90.0)
    monkeypatch.setitem(config.site()["screening"], "building", "SHED")
    # The stack is 25 m north of the middle of the shed, whose long side runs north to south.
    assert aerscreen.building_geometry([105.0, 40.0]) == {
        "height": 4.0,
        "max_dim": 30.0,
        "min_dim": 10.0,
        "orientation": 0.0,
        "stack_direction": 0.0,
        "stack_distance": 25.0,
    }
