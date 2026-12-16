"""The cover image sources and their HTTP client: Wikimedia Commons and the Met (design D11).

Only images with a machine-readable licence on the allow-list are kept. HTTP is polite: a
generic User-Agent without personal data, one request per second, and retries with back-off
when a service is busy. Choosing among the candidates is `gutenpub.coversearch`'s job.
"""

from __future__ import annotations

import html
import os
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx

from gutenpub import __version__


def user_agent(contact: str | None = None) -> str:
    """Wikimedia's User-Agent policy: client/version (contact) library/version.

    The contact (a URL or email of whoever runs gutenpub) comes from GUTENPUB_CONTACT; it is
    never guessed, so no personal data is sent unless the user sets it.
    """
    contact = contact if contact is not None else os.environ.get("GUTENPUB_CONTACT", "").strip()
    inner = f"{contact}; ebook cover search" if contact else "ebook cover search"
    return f"gutenpub/{__version__} ({inner}) python-httpx/{httpx.__version__}"


def commons_allowed() -> bool:
    """Wikimedia's robot policy asks for a contact; without one, Commons is not queried."""
    return bool(os.environ.get("GUTENPUB_CONTACT", "").strip())


# aislop-ignore-next-line ai-slop/hardcoded-url -- a fixed public API endpoint, not a deployment setting
COMMONS_API = "https://commons.wikimedia.org/w/api.php"


MET_SEARCH = "https://collectionapi.metmuseum.org/public/collection/v1.1/search"


MET_OBJECT = "https://collectionapi.metmuseum.org/public/collection/v1/objects/{id}"


LICENCE_RE = re.compile(r"^(pd|cc0|cc-by-\d[\d.]*|cc-by-sa-\d[\d.]*)$")  # no NC, no ND


MIN_SHORT_SIDE = 600


MAX_ARTIST_CHARS = 150


MIN_RELEVANCE = 0.5  # below, a Commons image is another book or an unrelated picture


DEFAULT_TRANSPORT: httpx.BaseTransport | None = None  # tests replace it so nothing reaches the network


DEFAULT_DELAY = 1.0


STOPWORDS = {
    "the",
    "and",
    "of",
    "a",
    "an",
    "in",
    "on",
    "to",
    "de",
    "la",
    "le",
    "les",
    "des",
    "du",
    "au",
    "aux",
    "et",
    "un",
    "une",
    "with",
    "from",
    "for",
    "par",
}


class SearchError(Exception):
    pass


@dataclass
class Candidate:
    source: str
    title: str
    artist: str
    licence: str
    source_url: str
    image_url: str
    width: int
    height: int
    score: float = 0.0
    file: str | None = None
    notes: list[str] = field(default_factory=list)


class Http:
    """GET with a generic User-Agent, throttling and retries with back-off."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        delay: float | None = None,
        retries: int = 3,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.client = client or httpx.Client(
            headers={"User-Agent": user_agent()},
            timeout=30,
            follow_redirects=True,
            transport=DEFAULT_TRANSPORT,
        )
        self.delay = DEFAULT_DELAY if delay is None else delay
        self.retries, self.sleep = retries, sleep
        self._last = 0.0

    def _throttle(self) -> None:
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            self.sleep(wait)
        self._last = time.monotonic()

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        for attempt in range(self.retries + 1):
            self._throttle()
            try:
                response = self.client.get(url, params=params)
            except httpx.TransportError as error:
                if attempt == self.retries:
                    raise SearchError(f"cannot reach {httpx.URL(url).host}: {error}") from error
                self.sleep(2 ** (attempt + 1))
                continue
            busy = response.status_code == 429 or response.status_code >= 500 or _too_busy(response)
            if not busy:
                return response
            if attempt == self.retries:
                raise SearchError(f"{httpx.URL(url).host} is busy (HTTP {response.status_code})")
            retry_after = response.headers.get("retry-after", "")
            self.sleep(float(retry_after) if retry_after.isdigit() else 2 ** (attempt + 1))
        raise AssertionError("unreachable")

    def json(self, url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        response = self.get(url, params)
        if response.status_code != 200:
            raise SearchError(f"{httpx.URL(url).host}: HTTP {response.status_code}")
        try:
            data = response.json()
        except ValueError as error:
            raise SearchError(f"{httpx.URL(url).host}: the answer is not JSON") from error
        if not isinstance(data, dict):
            raise SearchError(f"{httpx.URL(url).host}: unexpected answer")
        return data

    def bytes(self, url: str) -> bytes:
        response = self.get(url)
        if response.status_code != 200 or not response.headers.get("content-type", "").startswith("image/"):
            raise SearchError(f"{httpx.URL(url).host}: no image (HTTP {response.status_code})")
        return response.content


def _too_busy(response: httpx.Response) -> bool:
    if "json" not in response.headers.get("content-type", ""):
        return False
    try:
        data = response.json()
    except ValueError:
        return False
    error = data.get("error") if isinstance(data, dict) else None
    return isinstance(error, dict) and error.get("code") in (
        "cirrussearch-too-busy-error",
        "maxlag",
        "ratelimited",
    )


def _meta_value(meta: dict[str, Any], name: str) -> str:
    """The `value` of one extmetadata field of a Commons image, "" when absent or malformed."""
    entry = meta.get(name)
    value = entry.get("value") if isinstance(entry, dict) else None
    return value if isinstance(value, str) else ""


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]{3,}", text.lower()) if w not in STOPWORDS}


def relevance(text: str, title: str, author: str) -> float:
    """Share of the book's title words found in the text, plus a bonus for the author's name."""
    title_words = words(title)
    found = words(text)
    share = len(title_words & found) / len(title_words) if title_words else 0.0
    surname = author.rsplit(maxsplit=1)[-1].lower() if author.split() else ""
    return share + (0.25 if surname and surname in found else 0.0)


def plain_text(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def shape_score(width: int, height: int) -> float:
    """Portrait images of decent size make better covers."""
    ratio = height / width if width else 0
    portrait = 1.0 if 1.15 <= ratio <= 1.9 else 0.4 if ratio >= 1 else 0.0
    return portrait + min(min(width, height) / 1600, 1.0)


def search_commons(http: Http, query: str, title: str, author: str, limit: int = 20) -> list[Candidate]:
    data = http.json(
        COMMONS_API,
        {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrnamespace": 6,
            "gsrlimit": limit,
            "gsrsearch": f"{query} filetype:bitmap",
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": 1600,
            "iiextmetadatafilter": "License|LicenseShortName|Artist|ObjectName",
        },
    )
    if "error" in data:
        raise SearchError(f"Commons: {data['error'].get('info', data['error'])}")
    found = []
    pages = (data.get("query") or {}).get("pages") or {}
    for page in pages.values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata") or {}
        licence = _meta_value(meta, "License").lower()
        if not LICENCE_RE.match(licence):
            continue  # unknown or restrictive licence: never a candidate
        if info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        width, height = info.get("width", 0), info.get("height", 0)
        if min(width, height) < MIN_SHORT_SIDE:
            continue
        name = page.get("title", "").removeprefix("File:")
        object_name = plain_text(_meta_value(meta, "ObjectName"))
        score = relevance(f"{name} {object_name}", title, author)
        if score < MIN_RELEVANCE:
            continue
        artist = plain_text(_meta_value(meta, "Artist"))[:MAX_ARTIST_CHARS]
        if not artist:
            continue  # no credit, no cover
        short = plain_text(_meta_value(meta, "LicenseShortName")) or licence
        found.append(
            Candidate(
                source="Wikimedia Commons",
                title=object_name or re.sub(r"\.\w+$", "", name),
                artist=artist,
                licence=short,
                source_url=info.get("descriptionurl", ""),
                image_url=info.get("thumburl") or info.get("url", ""),
                width=width,
                height=height,
                score=2 * score + shape_score(width, height),
            )
        )
    return found


def search_met(http: Http, query: str, limit: int = 8) -> list[Candidate]:
    data = http.json(MET_SEARCH, {"q": query, "hasImages": "true", "limit": 20})
    found = []
    for object_id in (data.get("objectIDs") or [])[: limit * 2]:
        item = http.json(MET_OBJECT.format(id=object_id))
        if not item.get("isPublicDomain") or not item.get("primaryImage"):
            continue  # the search filter is not reliable: check each object
        found.append(
            Candidate(
                source="The Metropolitan Museum of Art",
                title=item.get("title") or "Untitled",
                artist=item.get("artistDisplayName") or "Unknown artist",
                licence="CC0 (The Met Open Access)",
                source_url=item.get("objectURL") or MET_OBJECT.format(id=object_id),
                image_url=item["primaryImage"],
                width=0,
                height=0,
                score=0.5,
            )
        )
        if len(found) >= limit:
            break
    return found
