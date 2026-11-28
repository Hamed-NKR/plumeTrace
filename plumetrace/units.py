"""Unit conversions used across the package.

Conversions and physical constants are written once here and imported where
they are needed. The checks repeat some of them as independent arithmetic on
purpose, so that a wrong constant here would be caught there.
"""

import math

# Exact or defined values.
LB_TO_G = 453.59237                    # g per lb (exact)
BHP_TO_KW = 0.745699872                # kW per mechanical horsepower
US_GAL_TO_L = 3.785411784              # L per US gallon (exact)
FT_TO_M = 0.3048                       # m per ft (exact)
CFM_TO_M3_PER_S = FT_TO_M ** 3 / 60.0  # m3/s per ft3/min
SCF_TO_M3 = FT_TO_M ** 3               # m3 per ft3 at the same conditions
MW_TO_MMBTU_PER_H = 3.412141633        # MMBtu/h per MW (IT Btu)
SECONDS_PER_HOUR = 3600.0
HOURS_PER_YEAR = 8760                  # a year of 365 days
PERCENT = 100.0                        # fraction to percent
G_PER_KG = 1000.0
G_PER_TONNE = 1.0e6
UG_PER_G = 1.0e6                       # ug/m3 from g/m3
KG_PER_MG = 1.0e-6                     # mg/kg to kg/kg
M_PER_KM = 1000.0
KG_PER_H_PER_G_PER_S = 3.6             # kg/h from g/s
BTU_PER_MMBTU = 1.0e6
SCF_PER_MMSCF = 1.0e6                  # AP-42 factors are per million scf
K_AT_0C = 273.15

# Geodesy, for small offsets near the site (local flat-earth approximation).
M_PER_DEG_LAT = 111132.0               # metres per degree of latitude near 49 deg N
M_PER_DEG_LON_EQ = 111320.0            # metres per degree of longitude at the equator, times cos(latitude)

# Reference conditions.
T_STD_K = 293.15                       # 20 degC, the basis of EPA Method 19 F factors
MOLAR_VOLUME_25C_L = 24.465            # L/mol at 25 degC and 1 atm

P_STD_PA = 101325.0                    # 1 atm
R_GAS = 8.314462                       # J/(mol K)
O2_AIR_PERCENT_DRY = 20.9              # oxygen in dry air, the basis of the Method 19 F-factor correction
DIESEL_STOICH_AFR = 14.5               # stoichiometric air to fuel mass ratio of diesel fuel

# Molar masses, g/mol.
M_AIR = 28.9                           # dry air, rounded as in the hand checks
M_NO2 = 46.0055
M_SO2 = 64.066
M_S = 32.065

M_O3 = 48.0
M_NO2_AERMOD = 46.0                    # AERMOD's rounded NO2 molar mass in its ozone conversion

# The BC NO2 guidance fixes this factor for NO2 and NOx as NO2 (25 degC, 760 mm Hg).
NO2_UG_M3_PER_PPB = 1.880


def degf_to_k(deg_f: float) -> float:
    """Temperature in kelvin from degrees Fahrenheit."""
    return (deg_f - 32.0) * 5.0 / 9.0 + K_AT_0C


def g_per_bhp_h_to_g_per_s(factor_g_per_bhp_h: float, brake_power_bhp: float) -> float:
    """Mass rate in g/s from a brake-specific factor and the brake power at that load."""
    return factor_g_per_bhp_h * brake_power_bhp / SECONDS_PER_HOUR


def lb_per_h_to_g_per_s(rate_lb_per_h: float) -> float:
    """Mass rate in g/s from lb/h."""
    return rate_lb_per_h * LB_TO_G / SECONDS_PER_HOUR


def stack_area_m2(diameter_m: float) -> float:
    """Cross-section of a circular stack."""
    return math.pi * diameter_m ** 2 / 4.0


def ppb_to_ug_m3(ppb: float, molar_mass_g_per_mol: float) -> float:
    """Mass concentration at 25 degC and 1 atm from a volume mixing ratio."""
    return ppb * molar_mass_g_per_mol / MOLAR_VOLUME_25C_L


def tonnes_per_year(rate_g_per_s: float, hours_per_year: float) -> float:
    """Annual mass in tonnes from a rate in g/s held for a number of hours."""
    return rate_g_per_s * SECONDS_PER_HOUR * hours_per_year / G_PER_TONNE
