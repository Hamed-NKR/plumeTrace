import math

import pytest

from plumetrace import units

# The expected values are written out from the definitions, not taken from units.py.


@pytest.mark.parametrize("deg_f, kelvin", [(32.0, 273.15), (212.0, 373.15), (-40.0, 233.15), (900.0, 755.372222)])
def test_degf_to_k(deg_f, kelvin):
    assert units.degf_to_k(deg_f) == pytest.approx(kelvin, rel=1e-7)


def test_brake_specific_factor():
    # 6.0 g/bhp-h at 3,000 bhp is 18,000 g/h, which is 5 g/s.
    assert units.g_per_bhp_h_to_g_per_s(6.0, 3000.0) == pytest.approx(5.0)


def test_lb_per_h():
    assert units.lb_per_h_to_g_per_s(1.0) == pytest.approx(453.59237 / 3600.0)


def test_stack_area():
    assert units.stack_area_m2(2.0) == pytest.approx(math.pi)


def test_cfm():
    # 1,000 acfm is 28.3168 m3/min.
    assert units.CFM_TO_M3_PER_S * 1000.0 == pytest.approx(0.3048 ** 3 * 1000.0 / 60.0)


def test_ppb_of_no2():
    # The BC NO2 guidance factor is 1.880 ug/m3 per ppb at 25 degC.
    assert units.ppb_to_ug_m3(1.0, units.M_NO2) == pytest.approx(units.NO2_UG_M3_PER_PPB, rel=1e-3)
    assert units.ppb_to_ug_m3(100.0, units.M_NO2) == pytest.approx(100.0 * 46.0055 / 24.465)


def test_tonnes_per_year():
    # 1 g/s held for a whole year is 31.536 t.
    assert units.tonnes_per_year(1.0, 8760) == pytest.approx(31.536)
