"""The days the Prague clock changes: 28 March 2027 has 23 hours (02:00 does not exist),
25 October 2026 and 31 October 2027 have 25 (02:00 happens twice)."""

from datetime import UTC, date, datetime, timedelta

import polars as pl
import pytest

from meteoverdict import farm, observed_map, quality, station_fc

#: day -> (hours of the day, hours of its night 00:00-06:00, night 18:00-09:00 inclusive)
DAYS = {
    date(2027, 3, 28): (23, 5, 15),
    date(2026, 10, 25): (25, 7, 17),
    date(2027, 10, 31): (25, 7, 17),
}


@pytest.mark.parametrize("day", DAYS)
def test_periods_and_nights_have_their_clock_hours(day):
    total, night, frost_night = DAYS[day]
    assert observed_map.expected_hours(day, "day") == total
    assert observed_map.expected_hours(day, "night") == night
    lit = observed_map.daylight(50.08, 14.42, day)
    assert lit[-1] == pytest.approx(sum(lit[:-1]), abs=0.2)
    assert farm.nights(day - timedelta(days=1), day - timedelta(days=1))["hours"][0] == frost_night


@pytest.mark.parametrize("day", DAYS)
def test_a_stations_daily_values_use_every_hour_of_the_day(day):
    start, end = observed_map.day_bounds(day)
    ends = [
        start + timedelta(hours=k + 1) for k in range(int((end - start).total_seconds() // 3600))
    ]
    obs = pl.DataFrame(
        {
            "station_id": ["S"] * len(ends),
            "time": ends,
            "variable": ["precipitation"] * len(ends),
            "value": [1.0] * len(ends),
        }
    )
    got = station_fc.daily_observations(obs, day, day)
    assert got["r"].to_list() == [float(DAYS[day][0])]


@pytest.mark.parametrize("day", DAYS)
def test_the_midnight_check_counts_in_utc(tmp_path, day):
    """``mvd check --midnight`` looks at hour 00 UTC of yesterday: the clock change at
    01:00 UTC does not move it."""
    (tmp_path / "obs").mkdir()
    hours = [datetime(day.year, day.month, day.day, h, tzinfo=UTC) for h in range(24)]
    pl.DataFrame(
        {
            "station_id": ["S"] * 24,
            "time": hours,
            "variable": ["precipitation"] * 24,
            "value": [0.0] * 24,
        }
    ).write_parquet(tmp_path / "obs" / f"{day:%Y-%m}.parquet")
    now = datetime(day.year, day.month, day.day, 6, tzinfo=UTC) + timedelta(days=1)
    assert quality.midnight_precipitation(tmp_path, now) is None
