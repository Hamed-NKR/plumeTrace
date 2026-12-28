"""The inventory reads each register value in the unit that it converts from."""

import pytest

from plumetrace import config, inventory
from plumetrace.schema import ConfigError

BOILER = config.site()["boiler"]["id"]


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
        (inventory.GEN_SOURCE, "brake_power", "kW", lambda: inventory.generator_case(100)),
        (inventory.GEN_SOURCE, "fuel_rate", "L/h", lambda: inventory.generator_case(100)),
        (inventory.GEN_SOURCE, "exhaust_flow", "scfm", lambda: inventory.generator_case(100)),
        (inventory.GEN_SOURCE, "exhaust_temperature", "degC", lambda: inventory.generator_case(100)),
        (inventory.GEN_SOURCE, "NOx", "g/kWh", lambda: inventory.generator_case(100)),
        (BOILER, "NOx", "lb/MMBtu", inventory.boiler_case),
        (BOILER, "Fd", "dscm/J", inventory.boiler_case),
        (BOILER, "Fw", "dscf/MMBtu", inventory.boiler_case),
        (inventory.GEN_SOURCE, "brake_power", "kW", inventory.evidence_comparison),
        (inventory.GEN_SOURCE, "PM", "g/kWh", inventory.evidence_comparison),
        (inventory.GEN_SOURCE, "HC", "g/kWh", inventory.evidence_comparison),
        (inventory.GEN_SOURCE, "CO_tier2", "g/bhp-h", inventory.evidence_comparison),
        (inventory.GEN_SOURCE, "CO_ap42", "lb/MMBtu", inventory.evidence_comparison),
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
        inventory.register_value(rows, inventory.GEN_SOURCE, "brake_power", 100, "bhp")
