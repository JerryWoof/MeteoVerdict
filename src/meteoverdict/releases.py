"""Store data files as GitHub Release assets (one release per tag).

The client is frugal with the REST API, whose budget for a workflow's ``GITHUB_TOKEN``
is 1,000 requests an hour per repository (shared by all workflows of the repository):

* the asset list of a release is read once (paginated, 100 a page) and kept up to date
  by ``put``, so ``names``/``assets``/``download`` after the first call cost nothing;
* downloads go to the asset's ``browser_download_url`` (plain HTTPS from GitHub's
  storage, not counted against the API budget; it works without a token for a public
  repository), with the API's asset URL as the fallback (private repositories);
* a response saying the budget is used up (403 or 429 with ``x-ratelimit-remaining:
  0``, ``retry-after`` or "rate limit" in the message) is retried after the wait
  GitHub asks for (``retry-after``, or until ``x-ratelimit-reset``), with backoff for
  the secondary limits.

GitHub allows at most ``MAX_ASSETS`` assets per release. When a release is full, new
assets go to overflow releases ``<tag>.2``, ``<tag>.3``, …, which this client treats
as part of ``<tag>``: ``assets(tag)`` lists them together (each asset says in ``_tag``
which release holds it), ``put`` replaces an asset where it is, and ``tags`` leaves the
overflow releases out.

``put`` never deletes the only copy of a file: it uploads the new content as
``<name>.new``, then deletes the old asset and renames the new one to ``<name>``. A run
stopped in between leaves a ``.new`` asset behind; the listing hides it, or shows it as
``<name>`` when ``<name>`` itself is gone, and the next ``put`` of ``<name>`` cleans it
up. Because a replacement may move an asset out of a full release, the release after a
release with ``MAX_ASSETS - 1`` or more assets is read too.
"""

from __future__ import annotations

import hashlib
import re
import sys
import time
from collections.abc import Callable
from pathlib import Path

import httpx

API = "https://api.github.com"
UPLOADS = "https://uploads.github.com"
#: GitHub's limit of assets per release
MAX_ASSETS = 1000
#: retries of one request held up by a rate limit, and the longest wait accepted
RATE_LIMIT_RETRIES = 6
SERVER_ERROR_WAITS = (2.0, 10.0, 30.0)  # seconds before each retry of a 5xx
IDEMPOTENT = {"GET", "DELETE", "PATCH"}  # an upload (POST) is not repeated blindly
# a put that failed on a 5xx or a broken connection is tried again after these waits, from a
# fresh asset listing (a 502 can come after GitHub stored the upload: the listing then shows it)
UPLOAD_WAITS = (30.0, 120.0)
MAX_WAIT = 3700.0  # the primary limit resets within an hour
#: first wait for a secondary rate limit without a retry-after (doubles each time)
SECONDARY_WAIT = 60.0
#: seconds before each retry of a download that failed with a server error (GitHub storage has
#: 504'd for minutes at a time: 8 and 9 Nov 2026 failed a cycle and the daily at 2/4/8 s)
DOWNLOAD_WAITS = (5.0, 15.0, 45.0, 90.0)
DOWNLOAD_RETRIES = len(DOWNLOAD_WAITS)
#: a download slower than ``SLOW_RATE`` bytes a second over ``SLOW_WINDOW`` seconds is broken
#: off and continued over a new connection, at most ``SLOW_BREAKS`` times per file, then it runs
#: as slow as it is (28 Dec 2026: 0.16-0.27 MB/s instead of about 9, cycles of 82 and 64 min)
SLOW_RATE = 500_000
SLOW_WINDOW = 30.0
SLOW_BREAKS = 3
_OVERFLOW_RE = re.compile(r"\.(\d+)$")
#: suffix of a replacement uploaded but not yet renamed to its final name
PENDING = ".new"


class RateLimitError(httpx.HTTPStatusError):
    """The API budget is used up and the wait for it is longer than allowed."""


def overflow_tag(tag: str, part: int) -> str:
    """Tag of the ``part``-th release of ``tag`` (1 is ``tag`` itself)."""
    return tag if part == 1 else f"{tag}.{part}"


def is_overflow(tag: str) -> bool:
    match = _OVERFLOW_RE.search(tag)
    return match is not None and int(match.group(1)) >= 2


def rate_limit_wait(response: httpx.Response, now: float, attempt: int) -> float | None:
    """Seconds to wait before retrying ``response`` when it is a rate-limit answer
    (None when it is not one)."""
    if response.status_code not in (403, 429):
        return None
    headers = response.headers
    remaining = headers.get("x-ratelimit-remaining")
    text = response.text.lower() if response.status_code == 403 else ""
    limited = remaining == "0" or "rate limit" in text or "retry-after" in headers
    if response.status_code == 403 and not limited:
        return None  # a real "forbidden"
    if "retry-after" in headers:
        try:
            return max(float(headers["retry-after"]), 1.0)
        except ValueError:
            pass
    if remaining == "0" and "x-ratelimit-reset" in headers:
        try:
            return max(float(headers["x-ratelimit-reset"]) - now, 0.0) + 1.0
        except ValueError:
            pass
    return SECONDARY_WAIT * 2**attempt


class SlowDownload(Exception):
    """The transfer fell below ``SLOW_RATE``: worth a new connection."""


def _strong_etag(response: httpx.Response) -> str | None:
    """The ETag that says two parts are of the same bytes (None: none, or a weak one)."""
    etag = response.headers.get("etag", "")
    return etag if etag and not etag.startswith("W/") else None


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def _stderr(message: str) -> None:
    print(message, file=sys.stderr)


class GitHubReleaseStore:
    """Assets of releases in ``repo`` ("owner/name"); releases are created on demand.

    ``notes`` is the release body: a text, or a function of the tag. A release this
    store writes to (``put``) gets its body set to the notes when they differ, so a
    correction of the notes in the code reaches the releases that already exist."""

    def __init__(
        self,
        client: httpx.Client,
        repo: str,
        token: str,
        notes: str | Callable[[str], str] = "",
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.time,
        log: Callable[[str], None] = _stderr,
        max_wait: float = MAX_WAIT,
        timer: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self.repo = repo
        self.notes = notes
        self.sleep, self.clock, self.log, self.max_wait = sleep, clock, log, max_wait
        self.timer = timer
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }
        self._ids: dict[str, int] = {}  # physical tag -> release id
        self._bodies: dict[str, str] = {}  # physical tag -> release body as GitHub has it
        self._missing: set[str] = set()  # physical tags known not to exist
        # tag -> (physical tags in order, their asset counts, assets by name)
        self._listing: dict[str, tuple[list[str], dict[str, int], dict[str, dict]]] = {}
        # tag -> leftover "<name>.new" assets by <name>
        self._pending: dict[str, dict[str, dict]] = {}
        self.api_calls = 0

    # --- requests -------------------------------------------------------------------
    def _request(self, method: str, url: str, **kwargs) -> httpx.Response:
        """One API request, retried while GitHub answers that a rate limit is reached, and
        (GET, DELETE, PATCH) a few times on a 5xx."""
        server_errors = 0
        for attempt in range(RATE_LIMIT_RETRIES + 1):
            self.api_calls += 1
            try:
                response = self.client.request(method, url, **kwargs)
            except httpx.TransportError as error:
                # the server hung up or the connection broke: retried like a 5xx
                if method not in IDEMPOTENT or server_errors >= len(SERVER_ERROR_WAITS):
                    raise
                self.log(f"GitHub connection error for {method} {url} ({error!r}); retrying")
                self.sleep(SERVER_ERROR_WAITS[server_errors])
                server_errors += 1
                continue
            wait = rate_limit_wait(response, self.clock(), attempt)
            if wait is None:
                if (
                    response.status_code >= 500
                    and method in IDEMPOTENT
                    and server_errors < len(SERVER_ERROR_WAITS)
                ):
                    self.log(f"GitHub {response.status_code} for {method} {url}; retrying")
                    self.sleep(SERVER_ERROR_WAITS[server_errors])
                    server_errors += 1
                    continue
                return response
            if attempt == RATE_LIMIT_RETRIES or wait > self.max_wait:
                raise RateLimitError(
                    f"GitHub rate limit for {method} {url} (status {response.status_code}, "
                    f"wait {wait:.0f} s): {response.text[:200]}",
                    request=response.request,
                    response=response,
                )
            self.log(f"GitHub rate limit ({response.status_code}); waiting {wait:.0f} s")
            self.sleep(wait)
        raise AssertionError("unreachable")

    def notes_for(self, tag: str) -> str:
        return self.notes(tag) if callable(self.notes) else self.notes

    def _release_id(self, tag: str, create: bool, notes_tag: str | None = None) -> int | None:
        if tag in self._ids:
            return self._ids[tag]
        response = None
        if tag not in self._missing:
            response = self._request(
                "GET", f"{API}/repos/{self.repo}/releases/tags/{tag}", headers=self.headers
            )
        body = None
        if response is None or response.status_code == 404:
            self._missing.add(tag)
            if not create:
                return None
            body = self.notes_for(notes_tag or tag)
            response = self._request(
                "POST",
                f"{API}/repos/{self.repo}/releases",
                headers=self.headers,
                json={"tag_name": tag, "name": tag, "body": body, "make_latest": "false"},
            )
            self._missing.discard(tag)
        response.raise_for_status()
        release = response.json()
        self._ids[tag] = release["id"]
        self._bodies[tag] = body if body is not None else release.get("body") or ""
        return self._ids[tag]

    def _update_notes(self, tag: str, release: int, notes_tag: str) -> None:
        """Set the body of ``tag`` to the notes if it differs (only stores with notes)."""
        notes = self.notes_for(notes_tag)
        if not notes or self._bodies.get(tag) == notes:
            return
        response = self._request(
            "PATCH",
            f"{API}/repos/{self.repo}/releases/{release}",
            headers=self.headers,
            json={"body": notes},
        )
        response.raise_for_status()
        self._bodies[tag] = notes

    def tags(self, prefix: str = "") -> list[str]:
        """Tags of all releases starting with ``prefix`` (not the overflow releases)."""
        found: list[str] = []
        page = 1
        while True:
            response = self._request(
                "GET",
                f"{API}/repos/{self.repo}/releases",
                headers=self.headers,
                params={"per_page": 100, "page": page},
            )
            response.raise_for_status()
            batch = response.json()
            found += [
                r["tag_name"]
                for r in batch
                if r["tag_name"].startswith(prefix) and not is_overflow(r["tag_name"])
            ]
            if len(batch) < 100:
                return sorted(found)
            page += 1

    def _list_release(self, release: int) -> list[dict]:
        found: list[dict] = []
        page = 1
        while True:
            response = self._request(
                "GET",
                f"{API}/repos/{self.repo}/releases/{release}/assets",
                headers=self.headers,
                params={"per_page": 100, "page": page},
            )
            response.raise_for_status()
            batch = response.json()
            found += batch
            if len(batch) < 100:
                return found
            page += 1

    def _load(self, tag: str) -> tuple[list[str], dict[str, int], dict[str, dict]]:
        """The releases of ``tag`` (itself and its overflow releases) and their assets,
        read once and then kept up to date by ``put``."""
        if tag in self._listing:
            return self._listing[tag]
        parts: list[str] = []
        counts: dict[str, int] = {}
        assets: dict[str, dict] = {}
        pending: dict[str, dict] = {}
        part = 1
        while True:
            physical = overflow_tag(tag, part)
            release = self._release_id(physical, create=False)
            if release is None:
                break
            batch = self._list_release(release)
            parts.append(physical)
            counts[physical] = len(batch)
            for asset in batch:
                name = asset["name"]
                if name.endswith(PENDING):
                    pending.setdefault(name.removesuffix(PENDING), {**asset, "_tag": physical})
                else:
                    assets.setdefault(name, {**asset, "_tag": physical})
            # only a full release has a next one (or one left with a free slot by put)
            if len(batch) < MAX_ASSETS - 1:
                break
            part += 1
        for name, asset in pending.items():
            if name not in assets:  # stopped after the delete: the .new is the file
                assets[name] = {**asset, "name": name}
        self._listing[tag] = (parts, counts, assets)
        self._pending[tag] = pending
        return self._listing[tag]

    def assets(self, tag: str) -> dict[str, dict]:
        """Assets of the release ``tag`` (with its overflow releases) by name: ``id``,
        ``size``, ``label``, ``browser_download_url``, … and ``_tag``, the release that
        holds it. Read from GitHub once per store."""
        return dict(self._load(tag)[2])

    def names(self, tag: str) -> set[str]:
        return set(self._load(tag)[2])

    def forget(self, tag: str | None = None) -> None:
        """Read the asset list of ``tag`` (or of all) from GitHub again next time."""
        if tag is None:
            self._listing.clear()
            self._pending.clear()
        else:
            self._listing.pop(tag, None)
            self._pending.pop(tag, None)

    def put(self, tag: str, name: str, path: Path, label: str = "") -> None:
        """``_put``, tried again (``UPLOAD_WAITS``) when GitHub answers a 5xx or the
        connection breaks."""
        for attempt in range(len(UPLOAD_WAITS) + 1):
            try:
                return self._put(tag, name, path, label)
            except (httpx.HTTPStatusError, httpx.TransportError) as error:
                status = getattr(getattr(error, "response", None), "status_code", None)
                if attempt == len(UPLOAD_WAITS) or (status is not None and status < 500):
                    raise
                self.log(f"upload of {tag}/{name} failed ({error!r}); retrying")
                self.sleep(UPLOAD_WAITS[attempt])
                self.forget(tag)

    def _put(self, tag: str, name: str, path: Path, label: str = "") -> None:
        """Upload ``path`` as ``name``, replacing an existing asset of that name; a new
        asset goes to the first release of ``tag`` with room (``MAX_ASSETS``), a new
        overflow release when all are full. The old asset is deleted only after the new
        content is uploaded (as ``<name>.new``, then renamed)."""
        parts, counts, assets = self._load(tag)
        old = assets.get(name)
        leftover = self._pending[tag].pop(name, None)
        if leftover is not None:  # from a run stopped before the rename
            if old is not None and old["id"] == leftover["id"]:
                old = assets[name] = self._rename(leftover, name, leftover.get("label") or "")
            else:
                self._delete(leftover)
                counts[leftover["_tag"]] -= 1
        # the slot of the upload: beside the old asset if there is room, else as new
        rooms = [p for p in parts if counts[p] < MAX_ASSETS]
        if old is not None and old["_tag"] in rooms:
            physical = old["_tag"]
        elif rooms:
            physical = rooms[0]
        else:
            physical = overflow_tag(tag, len(parts) + 1)
            if parts:
                self.log(f"release {parts[-1]} is full; new assets go to {physical}")
        release = self._release_id(physical, create=True, notes_tag=tag)
        if physical not in counts:
            parts.append(physical)
            counts[physical] = 0
        self._update_notes(physical, release, tag)
        temp = name + PENDING if old is not None else name  # GitHub cannot overwrite
        params = {"name": temp, **({"label": label} if label else {})}
        response = self._request(
            "POST",
            f"{UPLOADS}/repos/{self.repo}/releases/{release}/assets",
            headers={**self.headers, "Content-Type": "application/octet-stream"},
            params=params,
            content=path.read_bytes(),
        )
        response.raise_for_status()
        try:
            uploaded = response.json()
        except ValueError:
            uploaded = {}
        if not isinstance(uploaded, dict):
            uploaded = {}
        new = {"name": temp, "label": label or None, **uploaded, "_tag": physical}
        counts[physical] += 1
        if old is not None:
            self._pending[tag][name] = new
            self._delete(old)
            counts[old["_tag"]] -= 1
            assets[name] = {**new, "name": name}  # until the rename, the .new is the file
            new = self._rename(new, name, label)
            del self._pending[tag][name]
        assets[name] = new

    def _delete(self, asset: dict) -> None:
        response = self._request(
            "DELETE",
            f"{API}/repos/{self.repo}/releases/assets/{asset['id']}",
            headers=self.headers,
        )
        if response.status_code != 404:  # already gone is fine
            response.raise_for_status()

    def _rename(self, asset: dict, name: str, label: str) -> dict:
        response = self._patch_name(asset, name, label)
        if response.status_code == 422:
            # another writer (e.g. runs.yml and the backfill both put runs-state.json)
            # replaced the asset between our delete and this rename: its copy is
            # older than ours, so delete it and rename again (last writer wins)
            release = self._ids.get(asset["_tag"])
            taken = [
                a
                for a in (self._list_release(release) if release is not None else [])
                if a.get("name") == name and a.get("id") != asset["id"]
            ]
            if taken:
                self.log(f"{name} was replaced by another writer; replacing it again")
                for other in taken:
                    self._delete(other)
                response = self._patch_name(asset, name, label)
        response.raise_for_status()
        try:
            renamed = response.json()
        except ValueError:
            renamed = {}
        if not isinstance(renamed, dict):
            renamed = {}
        return {**asset, **renamed, "name": name, "_tag": asset["_tag"]}

    def _patch_name(self, asset: dict, name: str, label: str) -> httpx.Response:
        return self._request(
            "PATCH",
            f"{API}/repos/{self.repo}/releases/assets/{asset['id']}",
            headers=self.headers,
            json={"name": name, **({"label": label} if label else {})},
        )

    def download(self, tag: str, name: str, dest: Path) -> Path:
        """Download the asset ``name`` of ``tag`` to ``dest``: from its
        ``browser_download_url`` (no API request), else through the API. When another
        writer replaced the asset since it was listed (a new id, the old one is gone:
        404), the list is read again and the new one downloaded."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        asset = self._load(tag)[2][name]
        for attempt in range(DOWNLOAD_RETRIES + 1):
            try:
                return self._download(asset, dest)
            except httpx.HTTPStatusError as error:
                if error.response.status_code != 404 or attempt == DOWNLOAD_RETRIES:
                    raise
                self.forget(tag)
                new = self._load(tag)[2].get(name)
                # the same id: really not served. None: between the delete and the rename
                if new is not None and new.get("id") == asset["id"]:
                    raise
                self.log(f"{name} was replaced by another writer; downloading the new one")
                if new is None:
                    self.sleep(DOWNLOAD_WAITS[attempt])
                else:
                    asset = new
        raise AssertionError("unreachable")

    def _download(self, asset: dict, dest: Path) -> Path:
        name = f"{asset['_tag']}/{asset['name']}"
        digest = asset.get("digest") or ""
        if asset.get("browser_download_url") and self._fetch(
            asset["browser_download_url"], {}, dest, digest=digest
        ):
            return dest
        if "id" not in asset:
            raise KeyError(f"{name} has no asset id")
        headers = {**self.headers, "Accept": "application/octet-stream"}
        url = f"{API}/repos/{self.repo}/releases/assets/{asset['id']}"
        self.api_calls += 1
        if not self._fetch(url, headers, dest, api=True, digest=digest):
            raise httpx.HTTPError(f"could not download {name}")
        return dest

    def _fetch(
        self, url: str, headers: dict, dest: Path, api: bool = False, digest: str = ""
    ) -> bool:
        """Stream ``url`` to ``dest``; False when the URL does not serve the file
        (401/403/404 of a browser URL), raising for other errors after retries.
        A connection that breaks or crawls (``SLOW_RATE``) is replaced by a new one, which
        continues where the last one ended when the server says it is the same file (a strong
        ETag and a 206 of the asked range), else from the start. A file put together from
        parts must have the asset's ``digest`` (``sha256:…``), else it is downloaded whole.
        GitHub redirects to its storage host; httpx drops the token on that redirect."""
        part = dest.with_name(dest.name + ".part")
        part.unlink(missing_ok=True)
        try:
            return self._fetch_to(part, url, headers, dest, api, digest)
        except BaseException:
            part.unlink(missing_ok=True)
            raise

    def _fetch_to(
        self, part: Path, url: str, headers: dict, dest: Path, api: bool, digest: str
    ) -> bool:
        attempt = slow = 0
        etag: str | None = None  # of the bytes in ``part``; None: they cannot be continued
        whole = False  # True: no more parts, the last file made of them was wrong
        while True:
            have = part.stat().st_size if etag and part.exists() else 0
            ask = {**headers, "Range": f"bytes={have}-"} if have else headers
            try:
                with self.client.stream("GET", url, headers=ask, follow_redirects=True) as r:
                    if not api and r.status_code in (401, 403, 404):
                        part.unlink(missing_ok=True)
                        return False
                    wait = rate_limit_wait(r, self.clock(), attempt) if api else None
                    if wait is None and r.status_code >= 500:
                        wait = DOWNLOAD_WAITS[min(attempt, DOWNLOAD_RETRIES - 1)]
                    if wait is not None and attempt < DOWNLOAD_RETRIES and wait <= self.max_wait:
                        r.read()
                        problem = f"answered {r.status_code}"
                    elif have and not (
                        r.status_code == 200
                        or (
                            r.status_code == 206
                            and _strong_etag(r) == etag
                            and r.headers.get("content-range", "").startswith(f"bytes {have}-")
                        )
                    ):
                        # another file, or a range the server does not give: from the start
                        self.log(f"download of {url} cannot be continued; starting again")
                        etag = None
                        continue
                    else:
                        r.raise_for_status()
                        resumed = r.status_code == 206
                        etag = None if whole or "content-encoding" in r.headers else _strong_etag(r)
                        limited = etag is not None and slow < SLOW_BREAKS
                        self._save(r, part, resumed, limited)
                        known = resumed and digest.startswith("sha256:")
                        if known and _sha256(part) != digest.removeprefix("sha256:"):
                            self.log(f"download of {url}: joined parts differ; starting again")
                            etag, whole = None, True
                            continue
                        part.replace(dest)
                        return True
            except SlowDownload as error:
                slow += 1
                size = part.stat().st_size
                self.log(f"download of {url} is slow ({error}); new connection from byte {size:,}")
                continue
            except httpx.TransportError as error:
                if attempt == DOWNLOAD_RETRIES:
                    raise
                wait, problem = DOWNLOAD_WAITS[attempt], f"broke off ({error!r})"
            self.log(f"download of {url} {problem}; retrying in {wait:.0f} s")
            self.sleep(wait)
            attempt += 1

    def _save(self, r: httpx.Response, part: Path, append: bool, limited: bool) -> None:
        """The body of ``r`` into ``part``; ``limited``: ``SlowDownload`` when it crawls and the
        rest would still take longer than ``SLOW_WINDOW``."""
        left = int(r.headers.get("content-length") or 0)
        since, got = self.timer(), 0
        with part.open("ab" if append else "wb") as out:
            for chunk in r.iter_bytes(1 << 18):
                out.write(chunk)
                got += len(chunk)
                left -= len(chunk)
                took = self.timer() - since
                if limited and took >= SLOW_WINDOW:
                    if got < SLOW_RATE * took and left > got:
                        raise SlowDownload(f"{got / took / 1e6:.2f} MB/s")
                    since, got = self.timer(), 0
