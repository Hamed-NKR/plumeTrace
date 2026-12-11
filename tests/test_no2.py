import numpy as np
import pytest

from plumetrace import post


def test_arm2_coastal_curve_matches_table_a2():
    no2 = post.no2_arm2(np.array([100.0, 200.0]), "coastal")
    assert no2 == pytest.approx([76.013292, 83.089536], rel=1e-6)


def test_arm2_is_applied_to_the_summed_nox():
    # Two plumes of 100 ug/m3 in the same hour are one NOx of 200, not twice the NO2 of 100.
    one, both = post.no2_arm2(np.array([100.0, 200.0]), "coastal")
    assert both < 2 * one


@pytest.mark.parametrize("category", sorted(post.ARM2_COEFFICIENTS))
def test_arm2_ratio_stays_within_the_guidance_bounds(category):
    ratio = post.arm2_ratio(np.arange(0.0, 3000.0, 0.5), category)
    assert ratio.min() >= post.ARM2_MIN
    assert ratio.max() <= post.ARM2_MAX


def test_arm2_urban_curve_is_held_at_its_floor():
    # The fitted polynomial reaches 0.2 at 571 ug/m3 and swings above 1 by 1,200.
    assert post.arm2_floor_from("urban") == pytest.approx(571.0, abs=1.0)
    assert np.polynomial.polynomial.polyval(1200.0, post.ARM2_COEFFICIENTS["urban"]) > 1.0
    assert post.arm2_ratio(np.array([1200.0]), "urban")[0] == post.ARM2_MIN


def test_olm_at_high_and_low_nox():
    # In-stack ratio 0.1 and 30 ppb of ozone, which is 56.4 ug/m3 as NO2.
    # At 1,000 ozone limits the result to 100 + 56.4. At 50 the equilibrium ratio holds it at 45.
    nox = np.array([[1000.0], [50.0]], dtype=np.float32)
    no2 = post.no2_olm(nox, 0.1 * nox, np.array([30.0, 30.0]))
    assert no2[:, 0] == pytest.approx([156.4, 45.0], rel=1e-5)
