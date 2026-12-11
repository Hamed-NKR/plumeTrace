import numpy as np
import pytest

from plumetrace import background, post


def test_eighth_highest_of_a_year():
    values = np.arange(365, dtype=np.float64).reshape(-1, 1)
    assert post.nth_highest(values, 8)[0] == 357.0


@pytest.mark.parametrize("days, rank", [(366, 8), (351, 8), (350, 7), (301, 7), (300, 6), (251, 6), (50, 1), (10, 1)])
def test_98th_percentile_rank_follows_valid_days(days, rank):
    assert background.percentile_rank(days) == rank


def test_daily_mean_with_calm_hours(clock):
    # Twelve valid hours at 18 and twelve calm hours give 216 / 18 = 12, not 9 (over 24) or 18 (over 12).
    series = np.zeros((24, 1), dtype=np.float32)
    series[:12, 0] = 18.0
    value = post.daily_means(series, clock(24, years=[2001], invalid=np.arange(12, 24)))[0, 0]
    assert value == pytest.approx(12.0)


def test_rolling_24_hours_across_midnight(clock):
    # With 100 from hour 13 of day one to hour 12 of day two, each calendar day averages 50 and the rolling window 100.
    series = np.zeros((48, 1), dtype=np.float32)
    series[12:36, 0] = 100.0
    c = clock(48, years=[2001, 2001])
    assert post.daily_means(series, c)[:, 0] == pytest.approx([50.0, 50.0])
    assert post.rolling_24h_max(series, c)[0] == pytest.approx(100.0)


def test_three_year_statistic_is_formed_per_receptor(clock):
    # Annual values [100, 0, 100] at one receptor and [0, 100, 0] at the other give 66.7 at most, not 100.
    years = [2001] * 365 + [2002] * 365 + [2003] * 365
    series = np.zeros((len(years) * 24, 2), dtype=np.float32)
    day_year = np.array(years)
    for receptor, pattern in enumerate([[100.0, 0.0, 100.0], [0.0, 100.0, 0.0]]):
        for year, level in zip([2001, 2002, 2003], pattern):
            for day in np.nonzero(day_year == year)[0][:8]:      # eight days at the level, so the eighth highest equals it
                series[day * 24 + 10, receptor] = level
    design, per_year = post.design_value_98(series, clock(len(years) * 24, years=years))
    assert design == pytest.approx([200.0 / 3.0, 100.0 / 3.0], rel=1e-5)
    assert per_year[2002] == pytest.approx([0.0, 100.0])


def test_engines_are_combined_before_the_statistic(clock):
    # Twelve test days a year are shared by three engines, so no engine alone has eight high days but the fleet does.
    engines = np.zeros((3, 365 * 24, 1), dtype=np.float32)
    for k in range(12):
        engines[k % 3, (k * 30 + 5) * 24 + 10, 0] = 100.0
    c = clock(365 * 24, years=[2001] * 365)
    assert max(post.design_value_98(e, c)[0].max() for e in engines) == 0.0
    assert post.design_value_98(engines.max(axis=0), c)[0].max() == pytest.approx(100.0)

