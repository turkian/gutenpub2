"""Find an open-licence cover image during `init` (design D11).

Sources, in order: Wikimedia Commons (book covers, frontispieces, original illustrations),
then the Met's Open Access collection (CC0 artworks on the book's themes). Only images
with a machine-readable licence on the allow-list are kept. Up to 5 candidates are cached
in books/<slug>/cache/cover/ with credits.yaml. The LLM, when available, looks at
thumbnails and picks one, with an optional crop and whether the image shows the title.

HTTP is polite: a generic User-Agent without personal data, one request per second, and
retries with back-off when a service is busy.
"""

from __future__ import annotations

import html
import io
import os
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

import httpx
import yaml
from PIL import Image

from gutenpub import __version__
from gutenpub.config import BookConfig, Cover

def user_agent(contact: str | None = None) -> str:
    """Wikimedia's User-Agent policy: client/version (contact) library/version.

    The contact (a URL or email of whoever runs gutenpub) comes from GUTENPUB_CONTACT; it is
    never guessed, so no personal data is sent unless the user sets it.
    """
    contact = contact if contact is not None else os.environ.get("GUTENPUB_CONTACT", "").strip()
    inner = f"{contact}; ebook cover search" if contact else "ebook cover search"
    return f"gutenpub/{__version__} ({inner}) python-httpx/{httpx.__version__}"


def commons_allowed() -> bool:
    return bool(os.environ.get("GUTENPUB_CONTACT", "").strip())
COMMONS_API = "https://commons.wikimedia.org/w/api.php"
MET_SEARCH = "https://collectionapi.metmuseum.org/public/collection/v1.1/search"
MET_OBJECT = "https://collectionapi.metmuseum.org/public/collection/v1/objects/{id}"
LICENCE_RE = re.compile(r"^(pd|cc0|cc-by-\d[\d.]*|cc-by-sa-\d[\d.]*)$")  # no NC, no ND
MIN_SHORT_SIDE = 600
MAX_CANDIDATES = 5
MAX_STORED_SIDE = 3000  # keep detail for cropping
THUMB_SIDE = 512
DEFAULT_TRANSPORT: httpx.BaseTransport | None = None  # tests replace it so nothing reaches the network
DEFAULT_DELAY = 1.0
STOPWORDS = {
    "the", "and", "of", "a", "an", "in", "on", "to", "de", "la", "le", "les", "des", "du", "au", "aux",
    "et", "un", "une", "with", "from", "for", "par",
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


# --------------------------------------------------------------------------- HTTP


class Http:
    """GET with a generic User-Agent, throttling and retries with back-off."""

    def __init__(self, client: httpx.Client | None = None, delay: float | None = None, retries: int = 3,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        self.client = client or httpx.Client(headers={"User-Agent": user_agent()}, timeout=30, follow_redirects=True,
                                             transport=DEFAULT_TRANSPORT)
        self.delay = DEFAULT_DELAY if delay is None else delay
        self.retries, self.sleep = retries, sleep
        self._last = 0.0

    def _throttle(self) -> None:
        wait = self._last + self.delay - time.monotonic()
        if wait > 0:
            self.sleep(wait)
        self._last = time.monotonic()

    def get(self, url: str, params: dict | None = None) -> httpx.Response:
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

    def json(self, url: str, params: dict | None = None) -> dict:
        response = self.get(url, params)
        if response.status_code != 200:
            raise SearchError(f"{httpx.URL(url).host}: HTTP {response.status_code}")
        return response.json()

    def bytes(self, url: str) -> bytes:
        response = self.get(url)
        if response.status_code != 200 or not response.headers.get("content-type", "").startswith("image/"):
            raise SearchError(f"{httpx.URL(url).host}: no image (HTTP {response.status_code})")
        return response.content


def _too_busy(response: httpx.Response) -> bool:
    if "json" not in response.headers.get("content-type", ""):
        return False
    try:
        code = response.json().get("error", {}).get("code", "")
    except ValueError:
        return False
    return code in ("cirrussearch-too-busy-error", "maxlag", "ratelimited")


# --------------------------------------------------------------------------- relevance


def words(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]{3,}", text.lower()) if w not in STOPWORDS}


def relevance(text: str, title: str, author: str) -> float:
    """Share of the book's title words found in the text, plus a bonus for the author's name."""
    title_words = words(title)
    found = words(text)
    share = len(title_words & found) / len(title_words) if title_words else 0.0
    surname = author.split()[-1].lower() if author.split() else ""
    return share + (0.25 if surname and surname in found else 0.0)


def plain_text(value: str) -> str:
    text = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def shape_score(width: int, height: int) -> float:
    """Portrait images of decent size make better covers."""
    ratio = height / width if width else 0
    portrait = 1.0 if 1.15 <= ratio <= 1.9 else 0.4 if ratio >= 1 else 0.0
    return portrait + min(min(width, height) / 1600, 1.0)


# --------------------------------------------------------------------------- sources


def search_commons(http: Http, query: str, title: str, author: str, limit: int = 20) -> list[Candidate]:
    data = http.json(COMMONS_API, {
        "action": "query", "format": "json", "generator": "search", "gsrnamespace": 6,
        "gsrlimit": limit, "gsrsearch": f"{query} filetype:bitmap",
        "prop": "imageinfo", "iiprop": "url|size|mime|extmetadata", "iiurlwidth": 1600,
        "iiextmetadatafilter": "License|LicenseShortName|Artist|ObjectName",
    })
    if "error" in data:
        raise SearchError(f"Commons: {data['error'].get('info', data['error'])}")
    found = []
    for page in data.get("query", {}).get("pages", {}).values():
        info = (page.get("imageinfo") or [{}])[0]
        meta = info.get("extmetadata", {})
        licence = (meta.get("License", {}).get("value") or "").lower()
        if not LICENCE_RE.match(licence):
            continue  # unknown or restrictive licence: never a candidate
        if info.get("mime") not in ("image/jpeg", "image/png"):
            continue
        width, height = info.get("width", 0), info.get("height", 0)
        if min(width, height) < MIN_SHORT_SIDE:
            continue
        name = page.get("title", "").removeprefix("File:")
        object_name = plain_text(meta.get("ObjectName", {}).get("value", ""))
        score = relevance(f"{name} {object_name}", title, author)
        if score < 0.5:
            continue  # another book or an unrelated picture
        artist = plain_text(meta.get("Artist", {}).get("value", ""))[:150]
        if not artist:
            continue  # no credit, no cover
        short = plain_text(meta.get("LicenseShortName", {}).get("value", "")) or licence
        found.append(Candidate(
            source="Wikimedia Commons",
            title=object_name or re.sub(r"\.\w+$", "", name),
            artist=artist,
            licence=short,
            source_url=info.get("descriptionurl", ""),
            image_url=info.get("thumburl") or info.get("url", ""),
            width=width, height=height,
            score=2 * score + shape_score(width, height),
        ))
    return found


def search_met(http: Http, query: str, limit: int = 8) -> list[Candidate]:
    data = http.json(MET_SEARCH, {"q": query, "hasImages": "true", "limit": 20})
    found = []
    for object_id in (data.get("objectIDs") or [])[:limit * 2]:
        item = http.json(MET_OBJECT.format(id=object_id))
        if not item.get("isPublicDomain") or not item.get("primaryImage"):
            continue  # the search filter is not reliable: check each object
        found.append(Candidate(
            source="The Metropolitan Museum of Art",
            title=item.get("title") or "Untitled",
            artist=item.get("artistDisplayName") or "Unknown artist",
            licence="CC0 (The Met Open Access)",
            source_url=item.get("objectURL") or MET_OBJECT.format(id=object_id),
            image_url=item["primaryImage"],
            width=0, height=0,
            score=0.5,
        ))
        if len(found) >= limit:
            break
    return found


# --------------------------------------------------------------------------- search


def default_queries(config: BookConfig) -> dict[str, list[str]]:
    meta = config.meta
    surname = meta.author.split()[-1] if meta.author.split() else ""
    commons = [f'"{meta.title}"', f"{meta.title} {surname}".strip()]
    if meta.illustrator:
        commons.append(f"{meta.title} {meta.illustrator}")
    return {"commons": commons, "museum": [meta.title]}


def search(http: Http, config: BookConfig, queries: dict[str, list[str]], log: list[str]) -> list[Candidate]:
    """Commons first; the museum only when Commons has fewer than 3 candidates."""
    meta = config.meta
    seen: dict[str, Candidate] = {}
    if not commons_allowed():
        log.append("Wikimedia Commons skipped: its robot policy needs a contact in the User-Agent; "
                   "set GUTENPUB_CONTACT to a URL or email where Wikimedia can reach you")
        queries = {**queries, "commons": []}
    for query in queries.get("commons", []):
        try:
            for c in search_commons(http, query, meta.title, meta.author):
                if c.source_url not in seen or seen[c.source_url].score < c.score:
                    seen[c.source_url] = c
        except SearchError as error:
            log.append(f"Commons search {query!r} failed: {error}")
    if len(seen) < 3:
        for query in queries.get("museum", []):
            try:
                for c in search_met(http, query):
                    seen.setdefault(c.source_url, c)
            except SearchError as error:
                log.append(f"Met search {query!r} failed: {error}")
    return sorted(seen.values(), key=lambda c: -c.score)


def store(http: Http, candidates: list[Candidate], folder: Path, log: list[str]) -> list[Candidate]:
    """Download up to MAX_CANDIDATES images as JPEG, and write credits.yaml."""
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.jpg"):
        old.unlink()
    kept: list[Candidate] = []
    for candidate in candidates:
        if len(kept) >= MAX_CANDIDATES:
            break
        try:
            data = http.bytes(candidate.image_url)
            with Image.open(io.BytesIO(data)) as image:
                image = image.convert("RGB")
                image.thumbnail((MAX_STORED_SIDE, MAX_STORED_SIDE), Image.LANCZOS)
                candidate.width, candidate.height = image.size
                if min(image.size) < MIN_SHORT_SIDE:
                    continue
                name = f"{len(kept) + 1:02d}.jpg"
                image.save(folder / name, "JPEG", quality=90)
        except (SearchError, OSError) as error:
            log.append(f"download failed for {candidate.source_url}: {error}")
            continue
        candidate.file = f"cache/cover/{name}"
        kept.append(candidate)
    credits = [{k: v for k, v in asdict(c).items() if k not in ("score", "notes")} for c in kept]
    (folder / "credits.yaml").write_text(yaml.safe_dump(credits, sort_keys=False, allow_unicode=True), encoding="utf-8")
    return kept


def thumbnail(path: Path) -> bytes:
    with Image.open(path) as image:
        image = image.convert("RGB")
        image.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.LANCZOS)
        buffer = io.BytesIO()
        image.save(buffer, "JPEG", quality=80)
        return buffer.getvalue()


# --------------------------------------------------------------------------- choice


QUERY_ANSWER = {
    "type": "object",
    "properties": {
        "commons": {"type": "array", "items": {"type": "string"}},
        "museum": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["commons", "museum"],
    "additionalProperties": False,
}

PICK_ANSWER = {
    "type": "object",
    "properties": {
        "choice": {"type": "integer", "description": "1-based candidate number, 0 if none is suitable"},
        "crop": {"type": "array", "items": {"type": "number"},
                 "description": "[left, top, right, bottom] as fractions, or [] to keep the whole image"},
        "title_in_image": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["choice", "crop", "title_in_image", "reason"],
    "additionalProperties": False,
}


def candidate_cover(candidate: Candidate, crop: list[float] | None = None, layout: str = "band") -> Cover:
    return Cover(mode="image", file=candidate.file, artwork_title=candidate.title, artist=candidate.artist,
                 licence=candidate.licence, source_url=candidate.source_url, crop=crop or None, layout=layout)


def llm_queries(client, config: BookConfig, log: list[str]) -> dict[str, list[str]]:
    from gutenpub.llm import LLMError, prompt_text, render

    meta = config.meta
    try:
        answer = client.ask("cover_queries", prompt_text("cover_system"),
                            render("cover_queries", title=meta.title, author=meta.author,
                                   illustrator=meta.illustrator or "unknown", language=meta.language),
                            QUERY_ANSWER)
    except LLMError as error:
        log.append(f"cover queries: {error}")
        return {}
    return {k: [str(q) for q in v][:4] for k, v in answer.data.items() if isinstance(v, list)}


def llm_pick(client, config: BookConfig, book_dir: Path, candidates: list[Candidate], log: list[str]) -> Cover | None:
    from gutenpub.llm import LLMError, prompt_text, render

    listing = "\n".join(
        f"{i}. {c.title} — {c.artist} ({c.source}, {c.licence}, {c.width}x{c.height} px)"
        for i, c in enumerate(candidates, 1)
    )
    try:
        answer = client.ask("cover_pick", prompt_text("cover_system"),
                            render("cover_pick", title=config.meta.title, author=config.meta.author, candidates=listing),
                            PICK_ANSWER, images=[thumbnail(book_dir / c.file) for c in candidates])
    except LLMError as error:
        log.append(f"cover choice: {error}")
        return None
    data = answer.data
    log.append(f"cover choice: {data.get('reason', '')}".strip())
    choice = int(data.get("choice") or 0)
    if not 1 <= choice <= len(candidates):
        return Cover(mode="text")
    crop = [float(v) for v in data.get("crop") or []]
    layout = "full" if data.get("title_in_image") else "band"
    chosen = candidates[choice - 1]
    if len(crop) == 4 and all(0 <= v <= 1 for v in crop) and crop[0] < crop[2] and crop[1] < crop[3]:
        from gutenpub.cover import snap_crop

        snapped = snap_crop(book_dir / chosen.file, crop)
        if snapped != crop:
            log.append(f"cover choice: crop {crop} fitted to the illustration: {snapped}")
        crop = snapped
    try:
        return candidate_cover(candidates[choice - 1], crop if len(crop) == 4 else None, layout)
    except ValueError:
        log.append("cover choice: the crop box was invalid and is ignored")
        return candidate_cover(candidates[choice - 1], None, layout)


def find_cover(config: BookConfig, book_dir: Path, *, client=None, http: Http | None = None) -> tuple[Cover, list[str]]:
    """Search, cache and choose. Returns the cover for book.yaml and a log for the user."""
    log: list[str] = []
    http = http or Http()
    queries = default_queries(config)
    if client is not None:
        extra = llm_queries(client, config, log)
        for key in ("commons", "museum"):
            queries[key] = list(dict.fromkeys(queries[key] + extra.get(key, [])))
    candidates = store(http, search(http, config, queries, log), book_dir / "cache" / "cover", log)
    if not candidates:
        log.append("no open-licence cover image found: the cover is text-only")
        return Cover(mode="text"), log
    log.append(f"{len(candidates)} cover candidate(s) in cache/cover/ (credits.yaml)")
    if client is not None:
        cover = llm_pick(client, config, book_dir, candidates, log)
        if cover is not None:
            return cover, log
    # Without Claude to look at them, only images whose names match the book are used.
    matching = [c for c in candidates if c.source == "Wikimedia Commons"]
    if not matching:
        log.append("no candidate matches the book by name and none was checked visually: the cover is text-only")
        return Cover(mode="text"), log
    return candidate_cover(matching[0]), log
