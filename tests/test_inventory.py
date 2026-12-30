"""The inventory reads each register value in the unit that it converts from."""

import pytest

from plumetrace import config, inventory
from plumetrace.schema import ConfigError

BOILER = config.site()["boiler"]["id"]
GENERATOR = inventory.generator_source()


@pytest.fixture
def register(monkeypatch):
    """The evidence register, with a function that writes another unit into every row of one parameter."""
    rows = inventory.register()
    monkeypatch.setattr(inventory, "register", lambda: rows)

    def change(source, parameter, unit):
        found = [row for row in rows.values() if (row["source"], row["parameter"]) == (source, parameter)]
        assert found
        for row in found:
            assert row["unit"] != unit
            row["unit"] = unit

    return change


@pytest.mark.parametrize(
    ("source", "parameter", "unit", "read"),
    [
        (GENERATOR, "brake_power", "kW", lambda: inventory.generator_case(100)),
        (GENERATOR, "fuel_rate", "L/h", lambda: inventory.generator_case(100)),
        (GENERATOR, "exhaust_flow", "scfm", lambda: inventory.generator_case(100)),
        (GENERATOR, "exhaust_temperature", "degC", lambda: inventory.generator_case(100)),
        (GENERATOR, "NOx", "g/kWh", lambda: inventory.generator_case(100)),
        (BOILER, "NOx", "lb/MMBtu", inventory.boiler_case),
        (BOILER, "Fd", "dscm/J", inventory.boiler_case),
        (BOILER, "Fw", "dscf/MMBtu", inventory.boiler_case),
        (GENERATOR, "brake_power", "kW", inventory.evidence_comparison),
        (GENERATOR, "PM", "g/kWh", inventory.evidence_comparison),
        (GENERATOR, "HC", "g/kWh", inventory.evidence_comparison),
        (GENERATOR, "CO_tier2", "g/bhp-h", inventory.evidence_comparison),
        (GENERATOR, "CO_ap42", "lb/MMBtu", inventory.evidence_comparison),
    ],
)
def test_register_row_in_another_unit_is_an_error(register, source, parameter, unit, read):
    read()
    register(source, parameter, unit)
    with pytest.raises(ConfigError, match=rf"source '{source}', parameter '{parameter}' and load \w+ in '{unit}'"):
        read()


def test_register_without_units_is_an_error():
    rows = {key: {k: v for k, v in row.items() if k != "unit"} for key, row in inventory.register().items()}
    with pytest.raises(ConfigError, match="in None, and the inventory converts it from 'bhp'"):
        inventory.register_value(rows, GENERATOR, "brake_power", 100, "bhp")


def test_case_without_a_boiler_has_the_rows_of_the_generators_alone(no_boiler):
    assert not inventory.has_boiler()
    rates, stacks = inventory.rate_rows()
    generators = f"{GENERATOR} (each unit)"
    assert {row["source"] for row in rates} == {row["source"] for row in stacks} == {generators}
    assert [row["case"] for row in stacks] == ["25% load", "50% load", "75% load", "100% load"]
    assert {row["source"] for row in inventory.annual_emissions()} == {"generators (4 units)"}
    assert inventory.in_stack_ratios() == [0.083]


def test_boiler_adds_its_rows_and_its_ratio():
    assert inventory.has_boiler()
    assert inventory.rate_rows()[1][-1]["source"] == BOILER
    assert inventory.annual_emissions()[-1]["source"] == "boiler"
    assert inventory.in_stack_ratios() == [0.083, 0.1]


def test_annual_totals_of_one_generator(no_boiler, monkeypatch):
    unit = config.site()["generator"]["unit"]
    four = [row["t_per_year"] for row in inventory.annual_emissions() if row["pollutant"] == "NOx"]
    monkeypatch.setitem(config.site()["generator"], "unit", unit[:1])
    rows = [row for row in inventory.annual_emissions() if row["pollutant"] == "NOx"]
    assert {row["source"] for row in rows} == {"generator (1 unit)"}
    # 6.20 g/bhp-h at 3280 bhp for 12 hours of tests and 24 hours in an emergency, in tonnes.
    assert [row["t_per_year"] for row in rows] == pytest.approx([0.24403, 0.48806], abs=6e-6)
    assert four == pytest.approx([0.97613, 1.95226], abs=6e-6)
