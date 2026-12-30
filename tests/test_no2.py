import numpy as np
import pytest

from plumetrace import config, post
from plumetrace.schema import ConfigError


def test_arm2_coastal_curve_matches_table_a2():
    no2 = post.no2_arm2(np.array([100.0, 200.0]), "coastal")
    assert no2 == pytest.approx([76.013292, 83.089536], rel=1e-6)


def test_arm2_is_applied_to_the_summed_nox():
    # Two plumes of 100 ug/m3 in the same hour are one NOx of 200, not twice the NO2 of 100.
    one, both = post.no2_arm2(np.array([100.0, 200.0]), "coastal")
    assert both < 2 * one


@pytest.mark.parametrize("category", sorted(post.arm2_coefficients()))
def test_arm2_ratio_stays_within_the_guidance_bounds(category):
    ratio = post.arm2_ratio(np.arange(0.0, 3000.0, 0.5), category)
    low, high = post.arm2_bounds()
    assert ratio.min() >= low
    assert ratio.max() <= high


def test_arm2_urban_curve_is_held_at_its_floor():
    # The fitted polynomial reaches 0.2 at 571 ug/m3 and swings above 1 by 1,200.
    assert post.arm2_floor_from("urban") == pytest.approx(571.0, abs=1.0)
    assert np.polynomial.polynomial.polyval(1200.0, post.arm2_coefficients()["urban"]) > 1.0
    assert post.arm2_ratio(np.array([1200.0]), "urban")[0] == post.arm2_bounds()[0]


def test_search_that_ends_before_the_floor_is_an_error(monkeypatch):
    # Up to 500 ug/m3 the urban curve stays above 0.2, and an endless range would let the ratio follow it to 1.1.
    monkeypatch.setitem(config.load("no2")["arm2"], "floor_search_ug_m3", [0.0, 500.0, 1.0])
    with pytest.raises(ConfigError, match=r"floor_search_ug_m3 .* ends before the curve 'urban' falls to 0\.2"):
        post.arm2_ratio(np.array([1200.0]), "urban")


def three_engines(monkeypatch, clock):
    """A day of three engines and a boiler at one receptor, where the second engine gives the highest NO2 and the third
    the highest NOx. The coastal curve gives 76.0, 83.1 and 75.4 ug/m3 of NO2."""
    load = post.governing_load()["NOx"]
    chi = {
        config.site()["boiler"]["id"]: np.zeros((24, 1), dtype=np.float32),
        post.aermod.source_id(1, load): np.full((24, 1), 100.0, dtype=np.float32),
        post.aermod.source_id(2, load): np.full((24, 1), 200.0, dtype=np.float32),
        post.aermod.source_id(3, load): np.full((24, 1), 350.0, dtype=np.float32),
    }
    monkeypatch.setattr(post.inventory, "generator_case", lambda load: {"rates_g_per_s": {"NOx": 1.0}})
    monkeypatch.setattr(post.inventory, "boiler_case", lambda: {"rates_g_per_s": {"NOx": 1.0}})
    monkeypatch.setitem(config.site()["generator"], "unit", [{"id": "one"}, {"id": "two"}, {"id": "three"}])
    hours = clock(24)
    hours.window = lambda window: np.ones(24, dtype=bool)
    return {"chi": chi}, hours


def test_test_bound_converts_each_engine_and_keeps_the_highest(monkeypatch, clock):
    unit, hours = three_engines(monkeypatch, clock)
    no2 = post.arm2_series("T-bound", unit, hours, "coastal")
    assert no2.dtype == np.float32
    assert no2[:, 0] == pytest.approx([83.089536] * 24, rel=1e-6)


def test_scenario_with_engines_needs_a_generator(monkeypatch, clock):
    unit, hours = three_engines(monkeypatch, clock)
    monkeypatch.setitem(config.site()["generator"], "unit", [])
    with pytest.raises(ConfigError, match="lists no generator"):
        post.arm2_series("T-bound", unit, hours, "coastal")
    with pytest.raises(ConfigError, match="lists no generator"):
        post.scenario_series("T-bound", "NOx", unit, hours)
    assert post.scenario_series("Boiler alone", "NOx", unit, hours).shape == (24, 1)


def test_olm_at_high_and_low_nox():
    # In-stack ratio 0.1 and 30 ppb of ozone, which is 56.4 ug/m3 as NO2.
    # At 1,000 ozone limits the result to 100 + 56.4. At 50 the equilibrium ratio holds it at 45.
    nox = np.array([[1000.0], [50.0]], dtype=np.float32)
    no2 = post.no2_olm(nox, 0.1 * nox, np.array([30.0, 30.0]))
    assert no2[:, 0] == pytest.approx([156.4, 45.0], rel=1e-5)
