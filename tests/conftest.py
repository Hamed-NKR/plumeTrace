"""Shared helpers for the tests.

The tests run without the model programs or downloaded data. The model runs
themselves are checked by ``python -m plumetrace validate``.
"""

import numpy as np
import pytest

from plumetrace import config


class FakeClock:
    """Synthetic hours, all valid unless listed in ``invalid``.

    ``years`` gives the year of each day, so its length is the number of days.
    """

    def __init__(self, n_hours, years=None, invalid=None):
        self.n = n_hours
        self.valid = np.ones(n_hours, dtype=bool)
        if invalid is not None:
            self.valid[np.asarray(invalid)] = False
        self.year = np.repeat(np.asarray(years), 24) if years is not None else np.full(n_hours, 2001)
        self.years = sorted(set(int(y) for y in self.year))


@pytest.fixture
def clock():
    return FakeClock


@pytest.fixture
def no_boiler(monkeypatch):
    """The case without its boiler and the scenario of the boiler alone.

    Its keys in the inventory and the checks file stay, as a shared file has them.
    """
    scenarios, sensitivity = config.site()["scenarios"], config.load("sensitivity")
    alone = [scenario["id"] for scenario in scenarios["run"] if scenario["engines"] == "none"]
    monkeypatch.delitem(config.site(), "boiler")
    monkeypatch.delitem(scenarios, "boiler_hours_per_year")
    monkeypatch.setitem(scenarios, "run", [scenario for scenario in scenarios["run"] if scenario["id"] not in alone])
    monkeypatch.setitem(scenarios, "row_order", [name for name in scenarios["row_order"] if name not in alone])
    columns = [column for column in sensitivity["columns"] if column["scenario"] not in alone]
    monkeypatch.setitem(sensitivity, "columns", columns)
