"""Hourly station observations from ČHMÚ 10-minute data.

The verified variables come from the 10-minute files (see docs/data-sources.md):

* ``temperature_2m``: element ``T`` (2 m) at the full hour.
* ``wind_speed_10m``: element ``F`` (10 m) at the full hour.
* ``precipitation``: sum of the six ``SRA10M`` values ending at the hour (HH-1:10 to HH:00),
  only when all six are present. This equals ČHMÚ's own hourly ``SRA1H`` and matches
  Open-Meteo, whose hourly precipitation is the sum over the preceding hour.
* ``wind_gusts_10m``: the largest of the six ``Fmax`` values (maximum gust in each
  10 minutes, m/s) ending at the hour (HH-1:10 to HH:00), only when all six are present.
  This matches Open-Meteo's hourly ``wind_gusts_10m``, the maximum of the preceding
  hour. Used by the farmers' event scores (``farm``), not by the D+N scores.

Extra elements (stored apart from the verified ones, in ``obs-extra/``, see
``EXTRA_VARIABLES``), all instants at HH:00: ``relative_humidity_2m`` (``H``, %),
``wind_direction_10m`` (``D``, degrees), ``temperature_5cm`` (``TPM``, °C, air 5 cm above
the ground), ``snow_depth`` (``SCEa``, cm), ``snow_water_equivalent`` (``SVHa``, mm) and
the derived ``dew_point_2m`` (°C, Magnus formula from ``T`` and ``H`` of the same hour).

Times are UTC. Per station and month the data comes from ``recent/`` (checked data of
the last 12 months), ``historical/`` (closed years) or, for days not published there
yet, the day files: ``recent/`` (the current month, written about noon the next day),
else ``now/`` (last ~3 days, unchecked). The ``now/`` file of a day is written just after
midnight and often lacks the last slot (23:50) at some or all stations, without which
the hour ending 00:00 of the next day has no precipitation and gust.
"""

from __future__ import annotations

import calendar
import logging
import time
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import polars as pl

from meteoverdict import partitions
from meteoverdict.chmi import BASE_URL, parse_collection

ELEMENTS = {
    "T": "temperature_2m",
    "F": "wind_speed_10m",
    "SRA10M": "precipitation",
    "Fmax": "wind_gusts_10m",
    "H": "relative_humidity_2m",
    "D": "wind_direction_10m",
    "TPM": "temperature_5cm",
    "SCEa": "snow_depth",
    "SVHa": "snow_water_equivalent",
}
#: Hourly (``1H``) elements, read from the hourly files of the stations that have them
#: (``hourly_station_ids``): the value stamped HH:00 is the instant at the hour.
HOURLY_ELEMENTS = {"P_hm": "pressure_msl"}
#: Variables that are not verified (yet): kept in ``obs-extra/``, not ``obs/``, so that
#: everything reading ``obs/`` sees exactly what it did before they existed.
EXTRA_VARIABLES = (
    "relative_humidity_2m",
    "wind_direction_10m",
    "temperature_5cm",
    "snow_depth",
    "snow_water_equivalent",
    "dew_point_2m",
    "pressure_msl",
)
#: Instant values at HH:00 (the rest are built from six 10-minute values).
INSTANT = (
    "temperature_2m",
    "wind_speed_10m",
    "relative_humidity_2m",
    "wind_direction_10m",
    "temperature_5cm",
    "snow_depth",
    "snow_water_equivalent",
    "pressure_msl",
)
#: Magnus formula constants (WMO-style, over water) for the dew point.
MAGNUS_A, MAGNUS_B = 17.62, 243.12
#: The elements of the verified variables: they decide which stations are automatic.
#: ``Fmax`` (gusts, an extra) is left out so the station list stays as it was.
VERIFIED_ELEMENTS = ("T", "F", "SRA10M")
#: Hourly values built from the six 10-minute values of the hour ending at HH:00, only
#: when all six are there: variable -> aggregation.
HOURLY_FROM_SIX = {"precipitation": "sum", "wind_gusts_10m": "max"}
#: now/ keeps about three days; older day files are never asked for.
NOW_KEEPS_DAYS = 4

#: Physically plausible hourly values; anything outside is dropped as a sensor or
#: transmission error. Czech records: -42.2 °C and 40.4 °C; gusts over 60 m/s on Sněžka.
PLAUSIBLE = {
    "temperature_2m": (-50.0, 50.0),
    "wind_speed_10m": (0.0, 75.0),
    "precipitation": (0.0, 120.0),
    "wind_gusts_10m": (0.0, 75.0),
    "relative_humidity_2m": (1.0, 100.0),
    "wind_direction_10m": (0.0, 360.0),
    "temperature_5cm": (-50.0, 60.0),
    "snow_depth": (0.0, 500.0),
    "snow_water_equivalent": (0.0, 1e6),
    "dew_point_2m": (-80.0, 50.0),
    "pressure_msl": (850.0, 1100.0),
}

#: QUALITY codes (meta4) we keep: 0 good, 3 estimated, 5 unknown (unchecked now/ data).
#: Dropped: 1 suspect, 2 poor, 4 missing.
KEEP_QUALITY = (0, 3, 5)

SCHEMA = {
    "station_id": pl.String,
    "time": pl.Datetime("us", "UTC"),
    "variable": pl.String,
    "value": pl.Float32,
    "quality": pl.UInt8,
    "source": pl.String,
}


def month_urls(wsi: str, year: int, month: int) -> list[tuple[str, str]]:
    """Candidate monthly files, best first: ``(source, url)``."""
    stamp = f"{year}{month:02d}"
    return [
        ("recent", f"{BASE_URL}/recent/data/10min/{month:02d}/10m-{wsi}-{stamp}.json"),
        ("historical", f"{BASE_URL}/historical/data/10min/{year}/10m-{wsi}-{stamp}.json"),
    ]


def day_url(wsi: str, day: date) -> str:
    return f"{BASE_URL}/now/data/10m-{wsi}-{day:%Y%m%d}.json"


def recent_day_url(wsi: str, day: date) -> str:
    """The current month's day file in ``recent/`` (no month folder)."""
    return f"{BASE_URL}/recent/data/10min/10m-{wsi}-{day:%Y%m%d}.json"


def hourly_month_urls(wsi: str, year: int, month: int) -> list[tuple[str, str]]:
    """Candidate monthly files of the hourly (``1H``) elements, best first."""
    stamp = f"{year}{month:02d}"
    return [
        ("recent", f"{BASE_URL}/recent/data/1hour/{month:02d}/1h-{wsi}-{stamp}.json"),
        ("historical", f"{BASE_URL}/historical/data/1hour/{year}/1h-{wsi}-{stamp}.json"),
    ]


def hourly_day_urls(wsi: str, day: date) -> list[str]:
    """The day file of the hourly elements: ``now/``, else the current month's ``recent/``."""
    return [
        f"{BASE_URL}/now/data/1h-{wsi}-{day:%Y%m%d}.json",
        f"{BASE_URL}/recent/data/1hour/1h-{wsi}-{day:%Y%m%d}.json",
    ]


log = logging.getLogger(__name__)

#: pauses (s) before retrying a ČHMÚ file after a network or server error or a body that
#: is not JSON (seen: a 200 with an empty body for a now/ file, 14 Oct 2026)
RETRY_WAITS = (2, 5, 15)


def _get(
    client: httpx.Client,
    url: str,
    sleep: Callable[[float], None] = time.sleep,
    unreadable: list[str] | None = None,
) -> dict | None:
    """One ČHMÚ JSON file, or None when it does not exist. Network and server errors and
    unreadable bodies are retried; a body that stays unreadable is skipped with a warning
    (one station-day missing, not a failed run) and its URL added to ``unreadable``;
    errors that persist are raised."""
    for wait in (*RETRY_WAITS, None):
        try:
            response = client.get(url)
        except httpx.TransportError:
            if wait is None:
                raise
        else:
            if response.status_code == 404:
                return None
            if response.status_code < 500 and response.status_code != 429:
                response.raise_for_status()
                try:
                    return response.json()
                except ValueError:
                    if wait is None:
                        log.warning("skipping %s: not JSON (%d bytes)", url, len(response.content))
                        if unreadable is not None:
                            unreadable.append(url)
                        return None
            elif wait is None:
                response.raise_for_status()
        sleep(wait)
    return None


def _months(start: date, end: date) -> list[tuple[int, int]]:
    months, y, m = [], start.year, start.month
    while (y, m) <= (end.year, end.month):
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return months


def raw_station(
    client: httpx.Client,
    wsi: str,
    start: date,
    end: date,
    today: date | None = None,
    unreadable: list[str] | None = None,
) -> list[tuple[str, pl.DataFrame]]:
    """10-minute rows for ``wsi`` covering ``start`` to ``end``: ``[(source, rows)]``.
    Monthly files that exist but could not be read are added to ``unreadable`` (their
    days then come from the day files only, if at all)."""
    today = today or datetime.now(UTC).date()
    oldest_in_now = today - timedelta(days=NOW_KEEPS_DAYS)
    # recent/ holds the day files of the current month
    oldest_day_file = min(oldest_in_now, today.replace(day=1))
    parts = []
    for year, month in _months(start, end):
        first = max(start, date(year, month, 1))
        last = min(end, date(year, month, calendar.monthrange(year, month)[1]))
        for source, url in month_urls(wsi, year, month):
            if (doc := _get(client, url, unreadable=unreadable)) is not None:
                rows = parse_collection(doc)
                parts.append((source, rows))
                if rows.height:  # a partly published month: the rest may be in now/
                    first = max(first, date.fromisoformat(rows["DT"].max()[:10]) + timedelta(1))
                else:
                    first = last + timedelta(days=1)
                break
        day = max(first, oldest_day_file)  # days not in a monthly file: day files
        while day <= last:
            # recent/ first: it has the late slots that now/ lacks
            doc = _get(client, recent_day_url(wsi, day))
            if doc is None and day >= oldest_in_now:
                doc = _get(client, day_url(wsi, day))
            if doc is not None:
                parts.append(("now", parse_collection(doc)))
            day += timedelta(days=1)
    return parts


def normalize(raw: pl.DataFrame, source: str, elements: dict[str, str] = ELEMENTS) -> pl.DataFrame:
    """Long 10-minute rows → typed rows of the elements we use, bad quality dropped."""
    if raw.height == 0:
        return pl.DataFrame(schema={**SCHEMA, "time": pl.Datetime("us", "UTC")})
    return (
        raw.filter(pl.col("ELEMENT").is_in(list(elements)))
        .select(
            pl.col("STATION").alias("station_id"),
            pl.col("DT").str.to_datetime("%Y-%m-%dT%H:%M:%SZ", time_zone="UTC").alias("time"),
            pl.col("ELEMENT").replace_strict(elements).alias("variable"),
            # missing values come as "" (QUALITY 4); real values as numbers
            pl.col("VAL").cast(pl.String).cast(pl.Float32, strict=False).alias("value"),
            pl.col("QUALITY").cast(pl.UInt8).alias("quality"),
            pl.lit(source).alias("source"),
        )
        .filter(pl.col("quality").is_in(KEEP_QUALITY), pl.col("value").is_not_null())
    )


def to_hourly(ten_minute: pl.DataFrame) -> pl.DataFrame:
    """Hourly values: instant values (``INSTANT``) at HH:00, precipitation summed and gusts
    maximised over the hour ending at HH:00 (all six 10-minute values required), and the
    dew point from T and H of the same hour."""
    full_hour = pl.col("time").dt.minute() == 0
    instant = ten_minute.filter(pl.col("variable").is_in(list(INSTANT)), full_hour)
    parts = [instant.select(list(SCHEMA))]
    for variable, how in HOURLY_FROM_SIX.items():
        slots = ten_minute.filter(pl.col("variable") == variable)
        value = pl.col("value").sum() if how == "sum" else pl.col("value").max()
        parts.append(
            # the slot ending at HH:10 … HH+1:00 belongs to the hour ending HH+1:00
            slots.with_columns(
                (pl.col("time") - pl.duration(minutes=1)).dt.truncate("1h").alias("h")
            )
            .group_by("station_id", "h")
            .agg(value, pl.col("quality").max(), pl.col("source").first(), pl.len().alias("n"))
            .filter(pl.col("n") == 6)
            .select(
                "station_id",
                (pl.col("h") + pl.duration(hours=1)).alias("time"),
                pl.lit(variable).alias("variable"),
                "value",
                "quality",
                "source",
            )
            .cast(SCHEMA)
        )
    # the dew point only from values that passed the plausibility checks
    hourly = pl.concat(parts).filter(plausible())
    return pl.concat([hourly, _dew_point(hourly)]).filter(plausible())


def _dew_point(hourly: pl.DataFrame) -> pl.DataFrame:
    """Dew point (°C) where temperature and humidity exist at the same station and hour."""
    keys = ["station_id", "time"]
    t = hourly.filter(pl.col("variable") == "temperature_2m")
    h = hourly.filter(pl.col("variable") == "relative_humidity_2m").select(
        *keys, pl.col("value").alias("rh"), pl.col("quality").alias("q_h")
    )
    temp = pl.col("value").cast(pl.Float64)
    gamma = (pl.col("rh").cast(pl.Float64) / 100).log() + MAGNUS_A * temp / (MAGNUS_B + temp)
    return (
        t.join(h, on=keys)
        .with_columns((MAGNUS_B * gamma / (MAGNUS_A - gamma)).alias("dew"))
        .select(
            "station_id",
            "time",
            pl.lit("dew_point_2m").alias("variable"),
            pl.col("dew").alias("value"),
            pl.max_horizontal("quality", "q_h").alias("quality"),
            "source",
        )
        .cast(SCHEMA)
    )


def plausible() -> pl.Expr:
    """True for values inside ``PLAUSIBLE`` for their variable."""
    checks = [
        (pl.col("variable") == var) & pl.col("value").is_between(low, high)
        for var, (low, high) in PLAUSIBLE.items()
    ]
    return pl.any_horizontal(checks)


def fetch_observations(
    client: httpx.Client,
    station_ids: Iterable[str],
    start: date,
    end: date,
    workers: int = 8,
    today: date | None = None,
    unreadable: list[str] | None = None,
) -> pl.DataFrame:
    """Hourly observations for the stations, ``start`` 00:00 to ``end`` 23:00 UTC.

    The day before ``start`` is read too, so the first hour's precipitation is complete.
    URLs of monthly files that exist but could not be read are added to ``unreadable``.
    """

    def one(wsi: str) -> pl.DataFrame:
        parts = raw_station(client, wsi, start - timedelta(days=1), end, today, unreadable)
        rows = [normalize(raw, source) for source, raw in parts]
        return to_hourly(pl.concat(rows)) if rows else pl.DataFrame(schema=SCHEMA)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        frames = [pl.DataFrame(schema=SCHEMA), *pool.map(one, list(station_ids))]
    first = datetime.combine(start, datetime.min.time(), UTC)
    last = datetime.combine(end, datetime.min.time(), UTC) + timedelta(hours=23)
    return (
        pl.concat(frames)
        .filter(pl.col("time").is_between(first, last))
        .unique(["station_id", "time", "variable"], keep="first", maintain_order=True)
        .sort("station_id", "variable", "time")
    )


def hourly_station_ids(meta2: pl.DataFrame) -> set[str]:
    """Stations that report one of ``HOURLY_ELEMENTS`` every hour (from ``meta2``)."""
    return set(
        meta2.filter(
            pl.col("OBS_TYPE") == "1H", pl.col("EG_EL_ABBREVIATION").is_in(list(HOURLY_ELEMENTS))
        )["WSI"].to_list()
    )


def fetch_hourly_elements(
    client: httpx.Client,
    station_ids: Iterable[str],
    start: date,
    end: date,
    workers: int = 8,
    today: date | None = None,
    unreadable: list[str] | None = None,
) -> pl.DataFrame:
    """Hourly values of ``HOURLY_ELEMENTS`` (instants at HH:00), ``start`` 00:00 to
    ``end`` 23:00 UTC, from the hourly files: the monthly file, and for the days it does
    not hold yet the day files (``now/``, else this month's ``recent/``)."""
    today = today or datetime.now(UTC).date()

    def one(wsi: str) -> pl.DataFrame:
        parts: list[pl.DataFrame] = []
        for year, month in _months(start, end):
            first = max(start, date(year, month, 1))
            last = min(end, date(year, month, calendar.monthrange(year, month)[1]))
            for source, url in hourly_month_urls(wsi, year, month):
                if (doc := _get(client, url, unreadable=unreadable)) is not None:
                    rows = parse_collection(doc)
                    parts.append(normalize(rows, source, HOURLY_ELEMENTS))
                    first = (
                        max(first, date.fromisoformat(rows["DT"].max()[:10]) + timedelta(1))
                        if rows.height
                        else last + timedelta(days=1)
                    )
                    break
            # the current month has no monthly file yet: its day files are in recent/
            day = first if (year, month) == (today.year, today.month) else last + timedelta(days=1)
            while day <= last:
                for url in hourly_day_urls(wsi, day):
                    if (doc := _get(client, url, unreadable=unreadable)) is not None:
                        parts.append(normalize(parse_collection(doc), "now", HOURLY_ELEMENTS))
                        break
                day += timedelta(days=1)
        return pl.concat(parts) if parts else pl.DataFrame(schema=SCHEMA)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        frames = [pl.DataFrame(schema=SCHEMA), *pool.map(one, list(station_ids))]
    first = datetime.combine(start, datetime.min.time(), UTC)
    last = datetime.combine(end, datetime.min.time(), UTC) + timedelta(hours=23)
    return (
        pl.concat(frames)
        .filter(plausible(), pl.col("time").is_between(first, last))
        .cast(SCHEMA)
        .unique(["station_id", "time", "variable"], keep="first", maintain_order=True)
        .sort("station_id", "variable", "time")
    )


def automatic_station_ids(meta2: pl.DataFrame) -> set[str]:
    """Stations that report at least one of our elements every 10 minutes (from ``meta2``).

    The other stations (manual rain gauges) only have daily data.
    """
    return set(
        meta2.filter(
            pl.col("OBS_TYPE") == "10M", pl.col("EG_EL_ABBREVIATION").is_in(VERIFIED_ELEMENTS)
        )["WSI"].to_list()
    )


def verification_stations(stations: pl.DataFrame, meta2: pl.DataFrame) -> pl.DataFrame:
    """Stations we verify hourly: automatic ones in today's ``meta2``, plus inactive ones
    (which are not in today's ``meta2``, so their elements are unknown)."""
    automatic = automatic_station_ids(meta2)
    return stations.filter(pl.col("id").is_in(list(automatic)) | ~pl.col("active"))


def scan(data_dir: Path, first: date, last: date) -> pl.LazyFrame | None:
    """Hourly observations (``obs/``) and rain-gauge totals (``gauges/``) of the months."""
    scans = [partitions.scan_months(data_dir / kind, first, last) for kind in ("obs", "gauges")]
    found = [s for s in scans if s is not None]
    return pl.concat(found) if found else None


def split_extra(observations: pl.DataFrame) -> tuple[pl.DataFrame, pl.DataFrame]:
    """``(verified rows, extra rows)`` of hourly observations (see ``EXTRA_VARIABLES``)."""
    is_extra = pl.col("variable").is_in(EXTRA_VARIABLES)
    return observations.filter(~is_extra), observations.filter(is_extra)


def write_hourly(observations: pl.DataFrame, data_dir: Path) -> list[Path]:
    """Write hourly observations into ``data_dir/obs`` (verified variables) and
    ``data_dir/obs-extra`` (the rest); returns the files written."""
    core, extra = split_extra(observations)
    written = write_monthly(core, data_dir / "obs") if core.height else []
    if extra.height:
        written += write_monthly(extra, data_dir / "obs-extra")
    return written


def write_monthly(observations: pl.DataFrame, out_dir: Path) -> list[Path]:
    """Merge into ``out_dir/YYYY-MM.parquet``: new rows replace old ones with the same
    station, time and variable (e.g. checked ``recent/`` data replacing ``now/`` data)."""
    return partitions.write_monthly(observations, out_dir, ["station_id", "time", "variable"])
