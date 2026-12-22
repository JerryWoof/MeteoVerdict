import json
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import httpx
import polars as pl
import pytest

from meteoverdict import observations as obs
from meteoverdict.chmi import parse_collection

FIXTURES = Path(__file__).parent / "fixtures" / "chmi"
LIBUS = "0-20000-0-11520"
SEPTEMBER = json.loads((FIXTURES / f"10m-{LIBUS}-202609.json").read_text(encoding="utf-8"))
OCT_10 = json.loads((FIXTURES / f"10m-{LIBUS}-20261010.json").read_text(encoding="utf-8"))


def at(h: int, day: date, minute: int = 0) -> datetime:
    return datetime(day.year, day.month, day.day, h, minute, tzinfo=UTC)


def values(table: pl.DataFrame, variable: str) -> dict[datetime, float]:
    rows = table.filter(pl.col("variable") == variable).select("time", "value").rows()
    return {t: round(v, 2) for t, v in rows}


def server(files: dict[str, dict]) -> tuple[httpx.Client, list[str]]:
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.path)
        for suffix, body in files.items():
            if request.url.path.endswith(suffix):
                return httpx.Response(200, json=body)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handler)), seen


def test_urls():
    assert obs.month_urls(LIBUS, 2025, 3) == [
        ("recent", f"{obs.BASE_URL}/recent/data/10min/03/10m-{LIBUS}-202503.json"),
        ("historical", f"{obs.BASE_URL}/historical/data/10min/2025/10m-{LIBUS}-202503.json"),
    ]
    assert obs.day_url(LIBUS, date(2026, 10, 10)).endswith(
        "/now/data/10m-0-20000-0-11520-20261010.json"
    )


def test_normalize_keeps_our_elements_and_good_quality():
    raw = parse_collection(SEPTEMBER)
    rows = obs.normalize(raw, "recent")
    # the real file has wind direction (D) besides the verified elements
    assert set(rows["variable"]) == {
        "temperature_2m",
        "wind_speed_10m",
        "precipitation",
        "wind_direction_10m",
    }
    assert rows.schema == pl.Schema(obs.SCHEMA)
    # the real file has a missing Casmax ("" with QUALITY 4); Casmax is not ours anyway
    assert "" in raw["VAL"].cast(pl.String).to_list()
    # estimated values (QUALITY 3) are kept
    assert 3 in rows["quality"].to_list()


def test_normalize_drops_missing_and_suspect_values():
    # rows shaped like the real ones; "" with QUALITY 4 is how ČHMÚ marks missing values
    raw = pl.DataFrame(
        [
            [LIBUS, "T", "2026-09-15T20:40:00Z", "", "", 4.0],
            [LIBUS, "T", "2026-09-15T20:50:00Z", "12.5", "", 1.0],
            [LIBUS, "T", "2026-09-15T21:00:00Z", "12.4", "", 0.0],
        ],
        schema=["STATION", "ELEMENT", "DT", "VAL", "FLAG", "QUALITY"],
        orient="row",
    )
    rows = obs.normalize(raw, "recent")
    assert rows["value"].to_list() == pytest.approx([12.4])


def test_hourly_values_from_the_real_september_file():
    day = date(2026, 9, 5)
    hourly = obs.to_hourly(obs.normalize(parse_collection(SEPTEMBER), "recent"))
    rain = values(hourly, "precipitation")
    # ČHMÚ's own hourly SRA1H for these hours: 0.4, 0.1, 1.6, 0.5 mm
    assert [rain[at(h, day)] for h in (2, 3, 4, 5)] == [0.4, 0.1, 1.6, 0.5]
    # 2026-09-04 23:00 has only one 10-minute slot in the fixture: no hourly sum
    assert at(23, date(2026, 9, 4)) not in rain
    temperature = values(hourly, "temperature_2m")
    assert set(temperature) == {at(h, day) for h in range(6)} | {
        at(23, date(2026, 9, 4)),
        at(12, date(2026, 9, 17)),
        at(13, date(2026, 9, 17)),
    }
    assert all(t.minute == 0 for t in values(hourly, "wind_speed_10m"))


def test_fetch_uses_monthly_files_and_falls_back_to_now():
    client, seen = server({f"-{LIBUS}-202609.json": SEPTEMBER, f"-{LIBUS}-20261010.json": OCT_10})
    table = obs.fetch_observations(client, [LIBUS], date(2026, 9, 5), date(2026, 9, 5))
    assert set(table["source"]) == {"recent"}
    assert table["time"].min() == at(0, date(2026, 9, 5))  # day before read, not returned
    assert table["time"].max() <= at(23, date(2026, 9, 5))

    client, seen = server({f"-{LIBUS}-20261010.json": OCT_10})
    table = obs.fetch_observations(
        client, [LIBUS], date(2026, 10, 10), date(2026, 10, 10), today=date(2026, 10, 12)
    )
    assert set(table["source"]) == {"now"}
    assert values(table, "precipitation").keys() == {
        at(4, date(2026, 10, 10)),
        at(5, date(2026, 10, 10)),
    }
    # recent and historical monthly files were tried first, then the day files
    assert [p.rsplit("/", 1)[1] for p in seen if p.endswith("-202610.json")] == [
        f"10m-{LIBUS}-202610.json",
        f"10m-{LIBUS}-202610.json",
    ]
    assert any(p.endswith("20261009.json") for p in seen)


def test_partly_published_month_continues_with_now():
    client, seen = server({f"-{LIBUS}-202609.json": SEPTEMBER})
    obs.fetch_observations(
        client, [LIBUS], date(2026, 9, 17), date(2026, 9, 18), today=date(2026, 9, 19)
    )
    # the September file ends on 2026-09-17, so only 18 September is asked for in now/
    assert [p for p in seen if "/now/" in p] == [
        f"/meteorology/climate/now/data/10m-{LIBUS}-20260918.json"
    ]


def test_server_errors_are_not_swallowed(monkeypatch):
    monkeypatch.setattr(obs, "RETRY_WAITS", (0, 0, 0))  # retried, then raised
    client = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    with pytest.raises(httpx.HTTPStatusError):
        obs.fetch_observations(client, [LIBUS], date(2026, 9, 5), date(2026, 9, 5))


def test_automatic_station_ids():
    meta2 = pl.DataFrame(
        {
            "OBS_TYPE": ["10M", "10M", "1H", "1H"],
            "WSI": ["a", "b", "b", "c"],
            "EG_EL_ABBREVIATION": ["T", "D", "SRA1H", "SRA1H"],
        }
    )
    assert obs.automatic_station_ids(meta2) == {"a"}  # b only has wind direction


def test_write_monthly_replaces_matching_rows(tmp_path):
    first = obs.to_hourly(obs.normalize(parse_collection(SEPTEMBER), "now"))
    obs.write_monthly(first, tmp_path)
    assert {p.name for p in tmp_path.iterdir()} == {"2026-09.parquet"}
    newer = first.head(3).with_columns(
        pl.lit("recent").alias("source"), pl.lit(99.0, pl.Float32).alias("value")
    )
    obs.write_monthly(newer, tmp_path)
    merged = pl.read_parquet(tmp_path / "2026-09.parquet")
    assert merged.height == first.height
    assert merged.filter(pl.col("source") == "recent")["value"].to_list() == [99.0] * 3


def test_old_days_are_not_looked_for_in_now():
    client, seen = server({})
    table = obs.fetch_observations(
        client, ["closed"], date(2024, 3, 1), date(2024, 3, 31), today=date(2026, 10, 12)
    )
    assert table.height == 0
    assert not [p for p in seen if "/now/" in p]
    assert len(seen) == 4  # Feb (day before start) and March, recent + historical each


def test_no_stations_gives_an_empty_table():
    client, seen = server({})
    table = obs.fetch_observations(client, [], date(2026, 9, 5), date(2026, 9, 5))
    assert table.height == 0 and table.schema == pl.Schema(obs.SCHEMA)
    assert seen == []


def test_a_chmi_file_that_is_not_json_is_retried_then_skipped():
    from meteoverdict import observations

    answers = iter([httpx.Response(200, content=b""), httpx.Response(200, json={"ok": 1})])
    transport = httpx.MockTransport(lambda request: next(answers))
    waits = []
    with httpx.Client(transport=transport) as client:
        assert observations._get(client, "https://x/a.json", waits.append) == {"ok": 1}
    assert waits == [2]

    transport = httpx.MockTransport(lambda request: httpx.Response(200, content=b"<html>"))
    unreadable = []
    with httpx.Client(transport=transport) as client:
        assert observations._get(client, "https://x/a.json", waits.append) is None
        assert observations._get(client, "https://x/b.json", waits.append, unreadable) is None
    assert unreadable == ["https://x/b.json"]  # not the same as a file that does not exist


def test_chmi_server_errors_are_retried_and_raised_when_they_persist():
    from meteoverdict import observations

    answers = iter([httpx.Response(503), httpx.Response(404)])
    with httpx.Client(transport=httpx.MockTransport(lambda r: next(answers))) as client:
        assert observations._get(client, "https://x/a.json", lambda _: None) is None
    transport = httpx.MockTransport(lambda request: httpx.Response(502))
    with httpx.Client(transport=transport) as client, pytest.raises(httpx.HTTPStatusError):
        observations._get(client, "https://x/a.json", lambda _: None)


def test_hourly_gust_is_the_largest_fmax_of_the_hour():
    def slot(minute_offset, value, quality=0.0):
        t = datetime(2026, 10, 14, 0, tzinfo=UTC) + timedelta(minutes=minute_offset)
        return [LIBUS, "Fmax", f"{t:%Y-%m-%dT%H:%M:%SZ}", value, "", quality]

    raw = pl.DataFrame(
        # hour ending 01:00: 00:10 … 01:00, all six; hour ending 02:00: one suspect value
        [slot(m, str(3.0 + m / 10)) for m in range(10, 70, 10)]
        + [slot(m, "9.9", 1.0 if m == 80 else 0.0) for m in range(70, 130, 10)]
        + [[LIBUS, "F", "2026-10-14T01:00:00Z", "1.5", "", 0.0]],
        schema=["STATION", "ELEMENT", "DT", "VAL", "FLAG", "QUALITY"],
        orient="row",
    )
    hourly = obs.to_hourly(obs.normalize(raw, "now"))
    gusts = values(hourly, "wind_gusts_10m")
    assert gusts == {datetime(2026, 10, 14, 1, tzinfo=UTC): pytest.approx(9.0)}
    assert values(hourly, "wind_speed_10m") == {datetime(2026, 10, 14, 1, tzinfo=UTC): 1.5}


def test_gusts_do_not_change_the_automatic_stations():
    meta2 = pl.DataFrame(
        {
            "WSI": ["a", "b"],
            "OBS_TYPE": ["10M", "10M"],
            "EG_EL_ABBREVIATION": ["T", "Fmax"],
        }
    )
    assert obs.automatic_station_ids(meta2) == {"a"}


def ten_minute(rows):
    """10-minute rows ``(element, 'HH:MM', value[, quality])`` of 14 Oct 2026."""
    data = [[LIBUS, e, f"2026-10-14T{t}:00Z", v, "", q[0] if q else 0.0] for e, t, v, *q in rows]
    return pl.DataFrame(
        data, schema=["STATION", "ELEMENT", "DT", "VAL", "FLAG", "QUALITY"], orient="row"
    )


def hourly_of(rows):
    return obs.to_hourly(obs.normalize(ten_minute(rows), "now"))


def test_extra_elements_are_instants_at_the_full_hour():
    hourly = hourly_of(
        [
            (e, t, v)
            for e, v in [("H", "80"), ("D", "270"), ("TPM", "-1.5"), ("SCEa", "12"), ("SVHa", "30")]
            for t in ("01:00", "01:10")
        ]
    )
    one = datetime(2026, 10, 14, 1, tzinfo=UTC)
    assert values(hourly, "relative_humidity_2m") == {one: 80.0}
    assert values(hourly, "wind_direction_10m") == {one: 270.0}
    assert values(hourly, "temperature_5cm") == {one: -1.5}
    assert values(hourly, "snow_depth") == {one: 12.0}
    assert values(hourly, "snow_water_equivalent") == {one: 30.0}
    assert set(hourly["variable"]) <= set(obs.EXTRA_VARIABLES)  # no T: no dew point


def test_dew_point_needs_temperature_and_humidity_of_the_same_hour():
    hourly = hourly_of(
        [
            ("T", "01:00", "20"),
            ("H", "01:00", "50"),
            ("T", "02:00", "20"),  # no humidity at 02:00
            ("H", "03:00", "50"),  # no temperature at 03:00
            ("T", "04:00", "-5"),
            ("H", "04:00", "100"),
        ]
    )
    dew = values(hourly, "dew_point_2m")
    assert dew == {
        datetime(2026, 10, 14, 1, tzinfo=UTC): pytest.approx(9.27, abs=0.01),
        datetime(2026, 10, 14, 4, tzinfo=UTC): pytest.approx(-5.0, abs=0.01),  # saturated
    }


def test_dew_point_skips_bad_quality_and_implausible_humidity():
    hourly = hourly_of(
        [
            ("T", "01:00", "10"),
            ("H", "01:00", "50", 1.0),  # suspect humidity
            ("T", "02:00", "10"),
            ("H", "02:00", "130"),  # impossible humidity
        ]
    )
    assert values(hourly, "dew_point_2m") == {}
    assert values(hourly, "relative_humidity_2m") == {}


@pytest.mark.parametrize(
    ("element", "variable", "bad", "good"),
    [
        ("H", "relative_humidity_2m", ["0", "101"], ["1", "100"]),
        ("D", "wind_direction_10m", ["-1", "361"], ["0", "360"]),
        ("TPM", "temperature_5cm", ["-51", "61"], ["-50", "60"]),
        ("SCEa", "snow_depth", ["-1", "501"], ["0", "500"]),
        ("SVHa", "snow_water_equivalent", ["-0.5"], ["0", "250"]),
    ],
)
def test_extra_elements_are_dropped_outside_their_plausible_range(element, variable, bad, good):
    rows = [(element, f"{h:02d}:00", v) for h, v in enumerate(bad + good, start=1)]
    kept = values(hourly_of(rows), variable)
    assert sorted(kept.values()) == sorted(float(v) for v in good)


def test_extra_variables_are_written_apart_from_the_verified_ones(tmp_path):
    hourly = hourly_of([("T", "01:00", "20"), ("H", "01:00", "50"), ("SCEa", "01:00", "3")])
    obs.write_hourly(hourly, tmp_path)
    core = pl.read_parquet(tmp_path / "obs" / "2026-10.parquet")
    extra = pl.read_parquet(tmp_path / "obs-extra" / "2026-10.parquet")
    assert set(core["variable"]) == {"temperature_2m"}
    assert set(extra["variable"]) == {
        "relative_humidity_2m",
        "snow_depth",
        "dew_point_2m",
    }
    assert set(obs.EXTRA_VARIABLES).isdisjoint(core["variable"])


def test_extra_elements_do_not_change_the_automatic_stations():
    meta2 = pl.DataFrame(
        {
            "WSI": ["a", "b", "c"],
            "OBS_TYPE": ["10M"] * 3,
            "EG_EL_ABBREVIATION": ["T", "H", "SCEa"],
        }
    )
    assert obs.automatic_station_ids(meta2) == {"a"}


def day_file(day: date, slots: list[datetime]) -> dict:
    rows = [[LIBUS, "SRA10M", f"{t:%Y-%m-%dT%H:%M:%SZ}", 0.1, "", 0.0] for t in slots]
    header = "STATION,ELEMENT,DT,VAL,FLAG,QUALITY"
    return {"data": {"data": {"header": header, "values": rows}}}


def test_midnight_precipitation_when_now_lacks_the_last_slot():
    before, day = date(2026, 12, 10), date(2026, 12, 11)
    late = [at(23, before, m) for m in (10, 20, 30, 40, 50)]
    files = {
        f"/now/data/10m-{LIBUS}-20261210.json": day_file(before, late[:-1]),
        f"/now/data/10m-{LIBUS}-20261211.json": day_file(day, [at(0, day)]),
    }

    def rain(files: dict) -> dict[datetime, float]:
        client, _ = server(files)
        table = obs.fetch_observations(client, [LIBUS], day, day, today=date(2026, 12, 12))
        return values(table, "precipitation")

    assert rain(files) == {}
    # recent/ has the whole day, also long after now/ has dropped it
    files[f"/recent/data/10min/10m-{LIBUS}-20261210.json"] = day_file(before, late)
    assert rain(files) == {at(0, day): 0.6}
    client, seen = server(files)
    table = obs.fetch_observations(client, [LIBUS], day, day, today=date(2026, 12, 22))
    assert values(table, "precipitation") == {}  # 11 December is in neither folder here
    assert any(p.endswith(f"/recent/data/10min/10m-{LIBUS}-20261211.json") for p in seen)
    assert not any("/now/" in p for p in seen)
