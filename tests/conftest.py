"""Shared helpers for the tests.

The tests cover the unit conversions, the NO2 methods, the statistics and the
command line, which run without the model programs or downloaded data. The
model runs themselves are checked by ``python -m plumetrace check``.
"""

import numpy as np
import pytest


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
