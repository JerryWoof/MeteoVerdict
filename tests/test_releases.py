import hashlib
import json

import httpx

from meteoverdict.releases import GitHubReleaseStore


def fake_github(existing_assets: int = 0):
    calls: list[tuple[str, str]] = []
    releases: dict[str, int] = {}
    assets: list[str] = [f"a{i}.parquet" for i in range(existing_assets)]

    def handler(request: httpx.Request) -> httpx.Response:
        url = request.url
        calls.append((request.method, f"{url.host}{url.path}"))
        assert request.headers["Authorization"] == "Bearer t0ken"
        if url.path.startswith("/repos/o/r/releases/tags/"):
            tag = url.path.rsplit("/", 1)[1]
            if tag in releases or existing_assets:
                return httpx.Response(200, json={"id": 7})
            return httpx.Response(404)
        if request.method == "POST" and url.path == "/repos/o/r/releases":
            body = json.loads(request.content)
            releases[body["tag_name"]] = 7
            assert body["make_latest"] == "false" and body["body"] == "notes"
            return httpx.Response(201, json={"id": 7})
        if url.path == "/repos/o/r/releases/7/assets" and url.host == "api.github.com":
            page = int(url.params["page"])
            return httpx.Response(200, json=[{"name": n} for n in assets[(page - 1) * 100 :][:100]])
        if url.host == "uploads.github.com":
            assets.append(url.params["name"])
            assert request.headers["Content-Type"] == "application/octet-stream"
            return httpx.Response(201, json={})
        return httpx.Response(500)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    return GitHubReleaseStore(client, "o/r", "t0ken", notes="notes"), calls, assets


def test_missing_release_has_no_names_and_is_not_created():
    store, calls, _ = fake_github()
    assert store.names("aladin-2026-10") == set()
    assert [m for m, _ in calls] == ["GET"]


def test_put_creates_the_release_and_uploads(tmp_path):
    store, calls, assets = fake_github()
    path = tmp_path / "x.parquet"
    path.write_bytes(b"data")
    store.put("aladin-2026-10", "x.parquet", path)
    assert assets == ["x.parquet"]
    assert ("POST", "api.github.com/repos/o/r/releases") in calls
    assert store.names("aladin-2026-10") == {"x.parquet"}


def test_names_follow_pagination():
    store, _, _ = fake_github(existing_assets=230)
    assert len(store.names("aladin-2026-10")) == 230


def notes_github(body: str):
    """One existing release (id 7) whose body is ``body``; records the PATCHes."""
    patches: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == "/repos/o/r/releases/tags/satellite-2025-12":
            return httpx.Response(200, json={"id": 7, "body": body})
        if request.method == "PATCH" and path == "/repos/o/r/releases/7":
            patches.append(json.loads(request.content))
            return httpx.Response(200, json={"id": 7})
        if path == "/repos/o/r/releases/7/assets":
            return httpx.Response(200, json=[])
        if request.url.host == "uploads.github.com":
            return httpx.Response(201, json={})
        return httpx.Response(500)

    return httpx.Client(transport=httpx.MockTransport(handler)), patches


def test_put_corrects_the_notes_of_an_existing_release(tmp_path):
    client, patches = notes_github("old notes")
    store = GitHubReleaseStore(client, "o/r", "t0ken", notes=lambda tag: f"notes of {tag}")
    path = tmp_path / "x.tar"
    path.write_bytes(b"data")
    store.put("satellite-2025-12", "x.tar", path)
    store.put("satellite-2025-12", "y.tar", path)
    assert patches == [{"body": "notes of satellite-2025-12"}]  # once


def test_notes_already_right_or_none_are_left_alone(tmp_path):
    path = tmp_path / "x.tar"
    path.write_bytes(b"data")
    client, patches = notes_github("notes")
    GitHubReleaseStore(client, "o/r", "t0ken", notes="notes").put("satellite-2025-12", "x", path)
    client, patches_without = notes_github("old notes")
    GitHubReleaseStore(client, "o/r", "t0ken").put("satellite-2025-12", "x", path)
    assert patches == patches_without == []


def test_reading_does_not_touch_the_notes():
    client, patches = notes_github("old notes")
    store = GitHubReleaseStore(client, "o/r", "t0ken", notes="notes")
    assert store.names("satellite-2025-12") == set()
    assert patches == []


# --- rate limits, caching, downloads and the asset cap -------------------------------
import pytest  # noqa: E402

from meteoverdict import releases as rel  # noqa: E402


class CutStream(httpx.SyncByteStream):
    """A body whose connection closes before the end."""

    def __iter__(self):
        yield b"fi"
        raise httpx.RemoteProtocolError("peer closed connection without sending complete body")


class FakeGitHub:
    """Releases by tag with assets; counts API requests; can answer rate limits first."""

    def __init__(self, releases: dict[str, list[str]], public: bool = True) -> None:
        self.releases = {
            tag: {"id": i + 1, "assets": list(names)}
            for i, (tag, names) in enumerate(releases.items())
        }
        self.public = public
        self.api: list[tuple[str, str]] = []
        self.storage: list[str] = []
        self.limited: list[httpx.Response] = []  # answered before the real answer
        self.next_asset = 1000
        self.fail_uploads: bool | int = False  # True: always; n: the next n uploads
        self.stored_then_502 = 0

    def _by_id(self, release_id: int) -> str:
        return next(t for t, r in self.releases.items() if r["id"] == release_id)

    def asset(self, tag: str, name: str) -> dict:
        n = self.releases[tag]["assets"].index(name)
        aid = self.releases[tag]["id"] * 100000 + n
        return {
            "id": aid,
            "name": name,
            "size": 4,
            "label": None,
            "browser_download_url": f"https://github.com/o/r/releases/download/{tag}/{name}",
        }

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        if url.host == "github.com":
            self.storage.append(url.path)
            assert "Authorization" not in request.headers
            if getattr(self, "cut_downloads", 0):
                self.cut_downloads -= 1
                return httpx.Response(200, stream=CutStream())
            if getattr(self, "storage_errors", None):
                return httpx.Response(self.storage_errors.pop(0))
            if not self.public:
                return httpx.Response(404)
            return httpx.Response(200, content=b"file")
        self.api.append((request.method, url.path))
        if self.limited:
            item = self.limited.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        path = url.path.removeprefix("/repos/o/r")
        if path.startswith("/releases/tags/"):
            tag = path.rsplit("/", 1)[1]
            if tag not in self.releases:
                return httpx.Response(404)
            return httpx.Response(200, json={"id": self.releases[tag]["id"], "body": ""})
        if path == "/releases" and request.method == "GET":
            return httpx.Response(200, json=[{"tag_name": t} for t in self.releases])
        if path == "/releases" and request.method == "POST":
            tag = json.loads(request.content)["tag_name"]
            self.releases[tag] = {"id": len(self.releases) + 1, "assets": []}
            return httpx.Response(201, json={"id": self.releases[tag]["id"]})
        if path.startswith("/releases/assets/") and request.method == "DELETE":
            aid = int(path.rsplit("/", 1)[1])
            tag = self._by_id(aid // 100000)
            self.releases[tag]["assets"][aid % 100000] = None
            return httpx.Response(204)
        if path.startswith("/releases/assets/") and request.method == "PATCH":
            aid = int(path.rsplit("/", 1)[1])
            tag = self._by_id(aid // 100000)
            names = self.releases[tag]["assets"]
            new_name = json.loads(request.content)["name"]
            if new_name in names:
                return httpx.Response(422, json={"message": "already_exists"})
            names[aid % 100000] = new_name
            return httpx.Response(200, json=self.asset(tag, new_name))
        if path.startswith("/releases/assets/"):
            return httpx.Response(200, content=b"via api")
        if path.endswith("/assets") and url.host == "uploads.github.com":
            tag = self._by_id(int(path.split("/")[2]))
            names = self.releases[tag]["assets"]
            if self.fail_uploads:
                if isinstance(self.fail_uploads, int) and self.fail_uploads is not True:
                    self.fail_uploads -= 1
                return httpx.Response(502)
            if self.stored_then_502:  # GitHub kept the file but answered 502
                self.stored_then_502 -= 1
                names.append(url.params["name"])
                return httpx.Response(502)
            if sum(n is not None for n in names) >= rel.MAX_ASSETS:
                return httpx.Response(422, json={"message": "too many assets"})
            names.append(url.params["name"])
            return httpx.Response(201, json=self.asset(tag, url.params["name"]))
        if path.endswith("/assets"):
            tag = self._by_id(int(path.split("/")[2]))
            page = int(url.params["page"])
            live = [n for n in self.releases[tag]["assets"] if n is not None]
            batch = live[(page - 1) * 100 :][:100]
            return httpx.Response(200, json=[self.asset(tag, n) for n in batch])
        return httpx.Response(500)

    def store(self, **kwargs) -> rel.GitHubReleaseStore:
        client = httpx.Client(transport=httpx.MockTransport(self.handler))
        self.waits: list[float] = []
        return rel.GitHubReleaseStore(
            client,
            "o/r",
            "t0ken",
            sleep=self.waits.append,
            clock=lambda: 1000.0,
            log=lambda _: None,
            **kwargs,
        )


def test_rate_limit_is_waited_out_until_the_reset():
    gh = FakeGitHub({"chmi-2026": ["a"]})
    gh.limited = [
        httpx.Response(
            403,
            headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1120"},
            json={"message": "API rate limit exceeded"},
        ),
        httpx.Response(429, headers={"retry-after": "30"}),
        httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"}),
    ]
    store = gh.store()
    assert store.names("chmi-2026") == {"a"}
    assert gh.waits == [121.0, 30.0, 240.0]  # reset - now + 1; retry-after; backoff


def test_a_wait_longer_than_allowed_raises():
    gh = FakeGitHub({"chmi-2026": ["a"]})
    gh.limited = [
        httpx.Response(403, headers={"x-ratelimit-remaining": "0", "x-ratelimit-reset": "9999"})
    ]
    with pytest.raises(rel.RateLimitError):
        gh.store(max_wait=600).names("chmi-2026")


def test_a_plain_forbidden_is_not_retried():
    gh = FakeGitHub({"chmi-2026": ["a"]})
    gh.limited = [httpx.Response(403, json={"message": "Resource not accessible"})]
    with pytest.raises(httpx.HTTPStatusError):
        gh.store().names("chmi-2026")
    assert gh.waits == []


def test_listing_paginates_once_and_downloads_cost_no_api_requests(tmp_path):
    names = [f"h{i:04d}.parquet" for i in range(250)]
    gh = FakeGitHub({"chmi-history-1": names})
    store = gh.store()
    assert len(store.assets("chmi-history-1")) == 250
    for name in names[:50]:
        store.download("chmi-history-1", name, tmp_path / name)
    # the release by tag, then 3 pages; no listing per download, no API download
    assert len(gh.api) == 4
    assert len(gh.storage) == 50
    assert (tmp_path / names[0]).read_bytes() == b"file"
    assert store.api_calls == 4


def test_a_download_waits_out_a_storage_outage_of_a_few_minutes(tmp_path):
    gh = FakeGitHub({"data-latest": ["x.json"]})
    store = gh.store()
    gh.storage_errors = [504, 504, 504, 504]
    store.download("data-latest", "x.json", tmp_path / "x.json")
    assert (tmp_path / "x.json").read_bytes() == b"file"
    assert gh.waits == list(rel.DOWNLOAD_WAITS)  # 150 s in all, not 14 s


def test_a_download_cut_off_midway_is_started_again(tmp_path):
    gh = FakeGitHub({"data-latest": ["x.json"]})
    store = gh.store()
    gh.cut_downloads = 2
    store.download("data-latest", "x.json", tmp_path / "x.json")
    assert (tmp_path / "x.json").read_bytes() == b"file"
    assert gh.waits == list(rel.DOWNLOAD_WAITS[:2])


def test_a_download_that_keeps_breaking_raises_and_leaves_no_file(tmp_path):
    gh = FakeGitHub({"data-latest": ["x.json"]})
    store = gh.store()
    gh.cut_downloads = 99
    with pytest.raises(httpx.RemoteProtocolError):
        store.download("data-latest", "x.json", tmp_path / "x.json")
    assert gh.waits == list(rel.DOWNLOAD_WAITS)
    assert list(tmp_path.iterdir()) == []


def replaced_while_downloading(gh, monkeypatch, listings_without: int = 0):
    """x.json gets a new id during the first download; the old id and the browser URL answer 404,
    the next ``listings_without`` lists do not have it yet."""
    old, new = gh.asset("data-latest", "x.json"), {**gh.asset("data-latest", "x.json"), "id": 77}
    left = [listings_without]
    inner = gh.handler

    def handler(request):
        path = request.url.path
        if path.endswith(f"/releases/assets/{old['id']}"):
            gh.gone = True
            return httpx.Response(404)
        if path.endswith("/releases/assets/77"):
            return httpx.Response(200, content=b"the new one")
        if getattr(gh, "gone", False) and path.endswith("/assets"):
            left[0] -= 1
            return httpx.Response(200, json=[] if left[0] >= 0 else [new])
        return inner(request)

    monkeypatch.setattr(gh, "handler", handler)


@pytest.mark.parametrize("listings_without", [0, 1])
def test_an_asset_replaced_during_its_download_is_looked_up_again(
    tmp_path, monkeypatch, listings_without
):
    gh = FakeGitHub({"data-latest": ["x.json"]}, public=False)
    replaced_while_downloading(gh, monkeypatch, listings_without)
    store = gh.store()
    store.download("data-latest", "x.json", tmp_path / "x.json")
    assert (tmp_path / "x.json").read_bytes() == b"the new one"
    assert gh.waits == list(rel.DOWNLOAD_WAITS[:listings_without])


def test_an_asset_that_is_not_served_still_raises(tmp_path, monkeypatch):
    gh = FakeGitHub({"data-latest": ["x.json"]}, public=False)
    inner = gh.handler
    monkeypatch.setattr(
        gh,
        "handler",
        lambda r: httpx.Response(404) if "/releases/assets/" in r.url.path else inner(r),
    )
    with pytest.raises(httpx.HTTPStatusError):
        gh.store().download("data-latest", "x.json", tmp_path / "x.json")
    assert gh.waits == [] and list(tmp_path.iterdir()) == []


def test_download_falls_back_to_the_api_for_a_private_repository(tmp_path):
    gh = FakeGitHub({"data-latest": ["x.json"]}, public=False)
    store = gh.store()
    store.download("data-latest", "x.json", tmp_path / "x.json")
    assert (tmp_path / "x.json").read_bytes() == b"via api"


def test_a_full_release_overflows_into_the_next(tmp_path):
    full = [f"h{i:04d}.parquet" for i in range(rel.MAX_ASSETS)]
    gh = FakeGitHub({"chmi-history-1": full})
    store = gh.store()
    path = tmp_path / "new.parquet"
    path.write_bytes(b"data")
    store.put("chmi-history-1", "new.parquet", path)
    assert gh.releases["chmi-history-1.2"]["assets"] == ["new.parquet"]
    assets = store.assets("chmi-history-1")
    assert len(assets) == rel.MAX_ASSETS + 1
    assert assets["new.parquet"]["_tag"] == "chmi-history-1.2"
    # replacing an asset of the full release moves it to the one with room
    store.put("chmi-history-1", "h0001.parquet", path)
    assert "h0001.parquet" not in gh.releases["chmi-history-1"]["assets"]
    assert "h0001.parquet" in gh.releases["chmi-history-1.2"]["assets"]
    # and the next replacement fills the freed slot
    store.put("chmi-history-1", "h0002.parquet", path)
    assert "h0002.parquet" in gh.releases["chmi-history-1"]["assets"]
    # a new store finds both releases as one; tags() hides the overflow
    fresh = gh.store()
    assert len(fresh.names("chmi-history-1")) == rel.MAX_ASSETS + 1
    assert fresh.assets("chmi-history-1")["h0001.parquet"]["_tag"] == "chmi-history-1.2"
    assert fresh.tags("chmi-history") == ["chmi-history-1"]
    fresh.download("chmi-history-1", "new.parquet", tmp_path / "got")
    assert gh.storage[-1] == "/o/r/releases/download/chmi-history-1.2/new.parquet"


def test_put_never_exceeds_the_cap(tmp_path):
    gh = FakeGitHub({"t": [f"a{i}" for i in range(rel.MAX_ASSETS - 1)]})
    store = gh.store()
    path = tmp_path / "f"
    path.write_bytes(b"x")
    for i in range(3):
        store.put("t", f"b{i}", path)
    assert len(gh.releases["t"]["assets"]) == rel.MAX_ASSETS
    assert gh.releases["t.2"]["assets"] == ["b1", "b2"]


def test_rate_limit_wait_reads_the_headers():
    def resp(status, **headers):
        return httpx.Response(status, headers=headers)

    assert rel.rate_limit_wait(resp(200), 0, 0) is None
    assert rel.rate_limit_wait(resp(404), 0, 0) is None
    assert rel.rate_limit_wait(resp(429), 0, 2) == rel.SECONDARY_WAIT * 4
    assert rel.rate_limit_wait(resp(403, **{"retry-after": "5"}), 0, 0) == 5
    reset = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "50"}
    assert rel.rate_limit_wait(resp(403, **reset), 100, 0) == 1  # already reset


def live(gh: FakeGitHub, tag: str) -> list[str]:
    return [n for n in gh.releases[tag]["assets"] if n is not None]


def test_replace_uploads_first_then_deletes_and_renames(tmp_path):
    gh = FakeGitHub({"data-2026-10": ["obs-2026-10.parquet", "fc-2026-10.parquet"]})
    store = gh.store()
    path = tmp_path / "f"
    path.write_bytes(b"x")
    store.put("data-2026-10", "obs-2026-10.parquet", path, label="sha")
    methods = [m for m, _ in gh.api]
    assert methods[-3:] == ["POST", "DELETE", "PATCH"]
    assert sorted(live(gh, "data-2026-10")) == ["fc-2026-10.parquet", "obs-2026-10.parquet"]
    asset = store.assets("data-2026-10")["obs-2026-10.parquet"]
    assert asset["name"] == "obs-2026-10.parquet" and asset["id"] % 100000 == 2


def test_replace_survives_another_writer_replacing_the_same_asset(tmp_path):
    gh = FakeGitHub({"runs-state": ["runs-state.json"]})
    path = tmp_path / "f"
    path.write_bytes(b"x")
    real = gh.handler
    raced: list[bool] = []

    def racing(request: httpx.Request) -> httpx.Response:
        response = real(request)
        if request.method == "DELETE" and not raced:  # the other writer's rename lands
            gh.releases["runs-state"]["assets"].append("runs-state.json")
            raced.append(True)
        return response

    gh.handler = racing
    store = gh.store()
    store.put("runs-state", "runs-state.json", path)
    assert live(gh, "runs-state") == ["runs-state.json"]
    asset = store.assets("runs-state")["runs-state.json"]
    assert asset["id"] % 100000 == 1  # ours, the upload; the other copy is deleted


def test_a_failed_upload_leaves_the_old_asset(tmp_path):
    gh = FakeGitHub({"data-2026-10": ["obs-2026-10.parquet"]})
    store = gh.store()
    path = tmp_path / "f"
    path.write_bytes(b"x")
    gh.fail_uploads = True
    with pytest.raises(httpx.HTTPStatusError):
        store.put("data-2026-10", "obs-2026-10.parquet", path)
    assert not any(m == "DELETE" for m, _ in gh.api)
    assert live(gh, "data-2026-10") == ["obs-2026-10.parquet"]
    assert "obs-2026-10.parquet" in gh.store().names("data-2026-10")


def test_an_upload_that_fails_once_is_tried_again(tmp_path):
    gh = FakeGitHub({"latest": ["outlook.json"]})
    store = gh.store()
    path = tmp_path / "f"
    path.write_bytes(b"x")
    gh.fail_uploads = 1
    store.put("latest", "outlook.json", path)
    assert gh.waits == [rel.UPLOAD_WAITS[0]]
    assert live(gh, "latest") == ["outlook.json"]


def test_an_upload_stored_despite_a_502_is_not_doubled(tmp_path):
    gh = FakeGitHub({"latest": ["outlook.json"]})
    store = gh.store()
    path = tmp_path / "f"
    path.write_bytes(b"x")
    gh.stored_then_502 = 1
    store.put("latest", "outlook.json", path)
    assert live(gh, "latest") == ["outlook.json"]
    gh.stored_then_502 = 1
    store.put("latest", "new.json", path)
    assert sorted(live(gh, "latest")) == ["new.json", "outlook.json"]


def test_a_leftover_new_asset_is_hidden_and_cleaned_up(tmp_path):
    gh = FakeGitHub({"data-2026-10": ["obs-2026-10.parquet", "obs-2026-10.parquet.new"]})
    store = gh.store()
    assert store.names("data-2026-10") == {"obs-2026-10.parquet"}
    assert store.assets("data-2026-10")["obs-2026-10.parquet"]["id"] % 100000 == 0
    path = tmp_path / "f"
    path.write_bytes(b"x")
    store.put("data-2026-10", "obs-2026-10.parquet", path)
    assert live(gh, "data-2026-10") == ["obs-2026-10.parquet"]


def test_a_leftover_without_its_original_is_the_file(tmp_path):
    gh = FakeGitHub({"data-2026-10": ["fc-2026-10.parquet", "obs-2026-10.parquet.new"]})
    store = gh.store()
    assert store.names("data-2026-10") == {"fc-2026-10.parquet", "obs-2026-10.parquet"}
    store.download("data-2026-10", "obs-2026-10.parquet", tmp_path / "got")
    assert gh.storage[-1].endswith("/obs-2026-10.parquet.new")
    path = tmp_path / "f"
    path.write_bytes(b"x")
    store.put("data-2026-10", "obs-2026-10.parquet", path)  # renamed, then replaced
    assert sorted(live(gh, "data-2026-10")) == ["fc-2026-10.parquet", "obs-2026-10.parquet"]
    assert gh.store().names("data-2026-10") == {"fc-2026-10.parquet", "obs-2026-10.parquet"}


def test_replace_in_a_release_with_one_free_slot(tmp_path):
    names = [f"a{i}" for i in range(rel.MAX_ASSETS - 1)]
    gh = FakeGitHub({"t": names})
    store = gh.store()
    path = tmp_path / "f"
    path.write_bytes(b"x")
    store.put("t", "a5", path)
    assert len(live(gh, "t")) == rel.MAX_ASSETS - 1
    assert "a5" in live(gh, "t") and "t.2" not in gh.releases


def test_a_server_error_is_retried_for_a_delete_but_not_for_an_upload():
    gh = FakeGitHub({"chmi-2026": ["a"]})
    gh.limited = [httpx.Response(500), httpx.Response(502)]
    store = gh.store()
    assert store.names("chmi-2026") == {"a"}
    assert gh.waits == [2.0, 10.0]
    gh.limited = [httpx.Response(500)]
    response = gh.store()._request("POST", "https://uploads.github.com/x")
    assert response.status_code == 500 and gh.waits == []


def test_a_server_error_that_lasts_is_returned_after_the_retries():
    gh = FakeGitHub({"chmi-2026": ["a"]})
    gh.limited = [httpx.Response(500)] * 4
    with pytest.raises(httpx.HTTPStatusError):
        gh.store().names("chmi-2026")
    assert gh.waits == [2.0, 10.0, 30.0]


def test_a_dropped_connection_is_retried_for_a_get_but_not_for_an_upload():
    gh = FakeGitHub({"chmi-2026": ["a"]})
    gh.limited = [httpx.RemoteProtocolError("Server disconnected"), httpx.ReadError("reset")]
    assert gh.store().names("chmi-2026") == {"a"}
    assert gh.waits == [2.0, 10.0]
    gh.limited = [httpx.RemoteProtocolError("Server disconnected")]
    with pytest.raises(httpx.RemoteProtocolError):
        gh.store()._request("POST", "https://uploads.github.com/x")


# --- downloads continued over a new connection ---------------------------------------
BODY = bytes(range(256)) * 8192  # 2 MiB


class Storage:
    """One file with ranges; ``plan``: per request how the body goes ("ok", "slow", "cut")."""

    def __init__(self, plan, etag='"e1"', ranges=True):
        self.plan, self.etag, self.ranges = list(plan), etag, ranges
        self.now, self.asked = 0.0, []
        self.logs, self.waits = [], []

    def handler(self, request):
        if request.url.host == "api.github.com":
            if request.url.path.endswith("/assets"):
                return httpx.Response(200, json=[self.asset])
            return httpx.Response(200, json={"id": 1, "body": ""})
        asked = request.headers.get("range")
        self.asked.append(asked)
        start = int(asked.removeprefix("bytes=").rstrip("-")) if asked and self.ranges else 0
        how = self.plan.pop(0) if self.plan else "ok"
        if how == "changed":
            self.etag = '"e2"'
        headers = {"content-length": str(len(BODY) - start)}
        if self.etag:
            headers["etag"] = self.etag
        if start:
            headers["content-range"] = f"bytes {start}-{len(BODY) - 1}/{len(BODY)}"

        def body():
            for i, at in enumerate(range(start, len(BODY), 1 << 18)):
                self.now += 10.0 if how == "slow" else 0.01
                if how == "cut" and i == 2:
                    raise httpx.RemoteProtocolError("cut")
                piece = BODY[at : at + (1 << 18)]
                yield b"x" * len(piece) if how == "wrong" else piece

        class Body(httpx.SyncByteStream):
            def __iter__(self):
                return body()

        return httpx.Response(206 if start else 200, headers=headers, stream=Body())

    def get(self, dest, digest=None):
        sha = hashlib.sha256(BODY).hexdigest() if digest is None else digest
        self.asset = {
            "id": 5,
            "name": "big",
            "size": len(BODY),
            "digest": f"sha256:{sha}",
            "browser_download_url": "https://github.com/o/r/releases/download/t/big",
        }
        store = rel.GitHubReleaseStore(
            httpx.Client(transport=httpx.MockTransport(self.handler)),
            "o/r",
            "t0ken",
            sleep=self.waits.append,
            log=self.logs.append,
            timer=lambda: self.now,
        )
        store.download("t", "big", dest)
        assert dest.read_bytes() == BODY
        assert [p.name for p in dest.parent.iterdir()] == [dest.name]


def test_a_slow_download_continues_over_a_new_connection(tmp_path):
    s = Storage(["slow", "ok"])
    s.get(tmp_path / "big")
    assert s.asked == [None, f"bytes={3 << 18}-"]  # broken off after 30 s, nothing lost
    assert s.waits == [] and "is slow (0.03 MB/s)" in s.logs[0]


def test_a_download_that_stays_slow_is_let_run_after_three_connections(tmp_path, monkeypatch):
    monkeypatch.setattr(rel, "SLOW_WINDOW", 10.0)
    s = Storage(["slow"] * 9)
    s.get(tmp_path / "big")
    assert len(s.asked) == 1 + rel.SLOW_BREAKS


def test_a_download_cut_off_continues_where_it_ended(tmp_path):
    s = Storage(["cut", "cut", "ok"])
    s.get(tmp_path / "big")
    assert s.asked == [None, f"bytes={2 << 18}-", f"bytes={4 << 18}-"]
    assert s.waits == list(rel.DOWNLOAD_WAITS[:2])


@pytest.mark.parametrize("etag", ["", 'W/"weak"'])
def test_without_a_strong_etag_nothing_is_joined_or_broken_off(tmp_path, etag):
    s = Storage(["cut", "slow"], etag=etag)
    s.get(tmp_path / "big")
    assert s.asked == [None, None]


def test_a_file_replaced_meanwhile_is_downloaded_from_the_start(tmp_path):
    s = Storage(["cut", "changed", "ok"])
    s.get(tmp_path / "big")
    assert s.asked == [None, f"bytes={2 << 18}-", None]


def test_a_server_without_ranges_sends_the_whole_file_again(tmp_path):
    s = Storage(["cut", "ok"], ranges=False)
    s.get(tmp_path / "big")
    assert s.asked == [None, f"bytes={2 << 18}-"]


def test_joined_parts_that_differ_from_the_digest_are_downloaded_whole(tmp_path):
    s = Storage(["cut", "wrong", "ok"])
    s.get(tmp_path / "big")
    assert s.asked == [None, f"bytes={2 << 18}-", None]
    assert any("differ" in line for line in s.logs)


def test_a_whole_download_does_not_look_at_the_digest(tmp_path):
    # the browser URL serves the newest file of that name, maybe newer than the listing
    Storage(["ok"]).get(tmp_path / "big", digest="0" * 64)
