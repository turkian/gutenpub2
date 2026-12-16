"""Find an open-licence cover image during `init` (design D11).

Sources, in order: Wikimedia Commons (book covers, frontispieces, original illustrations),
then the Met's Open Access collection (CC0 artworks on the book's themes). Only images
with a machine-readable licence on the allow-list are kept. Up to 5 candidates are cached
in books/<slug>/cache/cover/ with credits.yaml. The LLM, when available, looks at
thumbnails and picks one, with an optional crop and whether the image shows the title.

The source clients and the polite HTTP client are in `gutenpub.coversources`.
"""

from __future__ import annotations

import io
from dataclasses import asdict
from pathlib import Path
from typing import Literal

import yaml
from PIL import Image

from gutenpub.config import BookConfig, Cover
from gutenpub.cover import snap_crop
from gutenpub.coversources import (
    MIN_SHORT_SIDE,
    Candidate,
    Http,
    SearchError,
    commons_allowed,
    search_commons,
    search_met,
)
from gutenpub.llm import Client, LLMError, prompt_text, render

MAX_CANDIDATES = 5
MAX_STORED_SIDE = 3000  # keep detail for cropping
THUMB_SIDE = 512


# --------------------------------------------------------------------------- HTTP


# --------------------------------------------------------------------------- relevance


# --------------------------------------------------------------------------- sources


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
        log.append(
            "Wikimedia Commons skipped: its robot policy needs a contact in the User-Agent; "
            "set GUTENPUB_CONTACT to a URL or email where Wikimedia can reach you"
        )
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
            with Image.open(io.BytesIO(data)) as downloaded:
                image = downloaded.convert("RGB")
            image.thumbnail((MAX_STORED_SIDE, MAX_STORED_SIDE), Image.Resampling.LANCZOS)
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
    credit_list = [{k: v for k, v in asdict(c).items() if k not in ("score", "notes")} for c in kept]
    (folder / "credits.yaml").write_text(
        yaml.safe_dump(credit_list, sort_keys=False, allow_unicode=True), encoding="utf-8"
    )
    return kept


def thumbnail(path: Path) -> bytes:
    with Image.open(path) as stored:
        image = stored.convert("RGB")
    image.thumbnail((THUMB_SIDE, THUMB_SIDE), Image.Resampling.LANCZOS)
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
        "crop": {
            "type": "array",
            "items": {"type": "number"},
            "description": "[left, top, right, bottom] as fractions, or [] to keep the whole image",
        },
        "title_in_image": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["choice", "crop", "title_in_image", "reason"],
    "additionalProperties": False,
}


Layout = Literal["band", "full"]


def candidate_cover(candidate: Candidate, crop: list[float] | None = None, layout: Layout = "band") -> Cover:
    return Cover(
        mode="image",
        file=candidate.file,
        artwork_title=candidate.title,
        artist=candidate.artist,
        licence=candidate.licence,
        source_url=candidate.source_url,
        crop=crop or None,
        layout=layout,
    )


def llm_queries(client: Client, config: BookConfig, log: list[str]) -> dict[str, list[str]]:
    """Search queries Claude suggests from the title, author and language."""
    meta = config.meta
    try:
        answer = client.ask(
            "cover_queries",
            prompt_text("cover_system"),
            render(
                "cover_queries",
                title=meta.title,
                author=meta.author,
                illustrator=meta.illustrator or "unknown",
                language=meta.language,
            ),
            QUERY_ANSWER,
        )
    except LLMError as error:
        log.append(f"cover queries: {error}")
        return {}
    return {k: [str(q) for q in v][:4] for k, v in answer.data.items() if isinstance(v, list)}


def _valid_crop(crop: list[float]) -> bool:
    return len(crop) == 4 and all(0 <= v <= 1 for v in crop) and crop[0] < crop[2] and crop[1] < crop[3]


def llm_pick(
    client: Client, config: BookConfig, book_dir: Path, candidates: list[Candidate], log: list[str]
) -> Cover | None:
    """Claude looks at the thumbnails and picks one, with a crop and a layout; None when it cannot answer."""
    listing = "\n".join(
        f"{i}. {c.title} — {c.artist} ({c.source}, {c.licence}, {c.width}x{c.height} px)"
        for i, c in enumerate(candidates, 1)
    )
    try:
        answer = client.ask(
            "cover_pick",
            prompt_text("cover_system"),
            render("cover_pick", title=config.meta.title, author=config.meta.author, candidates=listing),
            PICK_ANSWER,
            images=[thumbnail(book_dir / c.file) for c in candidates if c.file],
        )
    except LLMError as error:
        log.append(f"cover choice: {error}")
        return None
    data = answer.data
    log.append(f"cover choice: {data.get('reason', '')}".strip())
    choice = int(data.get("choice") or 0)
    if not 1 <= choice <= len(candidates):
        return Cover(mode="text")
    crop = [float(v) for v in data.get("crop") or []]
    layout: Layout = "full" if data.get("title_in_image") else "band"
    chosen = candidates[choice - 1]
    if _valid_crop(crop) and chosen.file:
        snapped = snap_crop(book_dir / chosen.file, crop)
        if snapped != crop:
            log.append(f"cover choice: crop {crop} fitted to the illustration: {snapped}")
        crop = snapped
    try:
        return candidate_cover(chosen, crop if len(crop) == 4 else None, layout)
    except ValueError:
        log.append("cover choice: the crop box was invalid and is ignored")
        return candidate_cover(chosen, None, layout)


def find_cover(
    config: BookConfig, book_dir: Path, *, client: Client | None = None, http: Http | None = None
) -> tuple[Cover, list[str]]:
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
        log.append(
            "no candidate matches the book by name and none was checked visually: the cover is text-only"
        )
        return Cover(mode="text"), log
    return candidate_cover(matching[0]), log
