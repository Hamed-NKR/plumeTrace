"""The BPIPPRM input, written from the case definition."""

from plumetrace import bpip, config

HALL = {"id": "HALL", "height_m": 9.0, "corners_m": [[0.0, 0.0], [20.0, 0.0], [20.0, 10.0], [0.0, 10.0]]}
SHED = {"id": "SHED", "height_m": 3.5, "corners_m": [[30.0, 0.0], [36.0, 0.0], [33.0, 4.0]]}


def test_input_of_the_case_is_the_kept_one(tmp_path):
    bpip.write_input(tmp_path / "bpip.inp")
    kept = (config.MODELS / "bpip" / "bpip.inp").read_text()
    assert (tmp_path / "bpip.inp").read_bytes() == kept.replace("\n", "\r\n").encode()


def test_every_building_is_written_with_one_tier(tmp_path, monkeypatch, no_boiler):
    monkeypatch.setitem(config.site(), "building", [HALL, SHED])
    monkeypatch.setitem(config.site()["project"], "name", "yard")
    monkeypatch.setitem(config.site()["site"], "base_elevation_m", 2.0)
    monkeypatch.setitem(config.site()["generator"], "unit", [{"id": "G", "xy_m": [5.0, 12.0]}])
    monkeypatch.setitem(config.site()["generator"], "stack_height_m", 11.0)
    bpip.write_input(tmp_path / "bpip.inp")
    assert (tmp_path / "bpip.inp").read_text().splitlines() == [
        "'yard: two buildings, one stack'",
        "'P'",
        "'METERS' 1.00",
        "'UTMN' 0.00",
        "2",
        "'HALL' 1 2.00",
        "4 9.00",
        "0.00 0.00",
        "20.00 0.00",
        "20.00 10.00",
        "0.00 10.00",
        "'SHED' 1 2.00",
        "3 3.50",
        "30.00 0.00",
        "36.00 0.00",
        "33.00 4.00",
        "1",
        "'G' 2.00 11.00 5.00 12.00",
    ]


def test_stacks_end_with_the_boiler_of_a_case_that_has_one(no_boiler, monkeypatch):
    engines = ["GEN1", "GEN2", "GEN3", "GEN4"]
    assert [stack["id"] for stack in bpip.stacks()] == engines
    monkeypatch.setitem(config.site(), "boiler", {"id": "B", "xy_m": [1.0, 2.0], "stack_height_m": 7.0})
    assert bpip.stacks()[4:] == [{"id": "B", "xy": [1.0, 2.0], "height": 7.0}]
