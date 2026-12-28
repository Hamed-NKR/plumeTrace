"""Labels of the figures that are read from the configuration."""

import pytest

from plumetrace import config, plots
from plumetrace.schema import ConfigError


def test_year_of_the_land_cover_map():
    assert plots._edition(config.load("landcover")["service"]["coverage"]) == "2020"
    with pytest.raises(ConfigError, match="'landcover-latest' has no year"):
        plots._edition("landcover-latest")
