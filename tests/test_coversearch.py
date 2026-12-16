"""Cover search, choice and composition (spec: book-cover). Recorded answers, no live network."""

from __future__ import annotations

import io
import json
import shutil
import zipfile

import httpx
import pytest
import yaml
from PIL import Image

from conftest import FIXTURES, MINI, make_config
from gutenpub.build import build_book
from gutenpub.config import parse_config
from gutenpub.cover import BAND, image_cover
from gutenpub.coversearch import find_cover
from gutenpub.coversources import Http, relevance
from gutenpub.init import init_book
from gutenpub.llm import ScriptedClient

COMMONS = json.loads((FIXTURES / "http" / "commons-gods-of-mars.json").read_text())


def jpeg(size=(700, 1000), colour="navy") -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, colour).save(buffer, "JPEG")
    return buffer.getvalue()


class FakeWeb:
    """Commons, the Met and the image hosts, as recorded; counts requests."""

    def __init__(self, commons=COMMONS, busy_first=False, met=True):
        self.commons, self.busy_first, self.met = commons, busy_first, met
        self.requests: list[httpx.URL] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        self.requests.append(url)
        if url.host == "commons.wikimedia.org":
            if self.busy_first:
                self.busy_first = False
                return httpx.Response(
                    200, json={"error": {"code": "cirrussearch-too-busy-error", "info": "busy"}}
                )
            if "Mars" in url.params.get("gsrsearch", ""):
                return httpx.Response(200, json=self.commons)
            return httpx.Response(200, json={"batchcomplete": ""})
        if url.host == "collectionapi.metmuseum.org":
            if not self.met:
                return httpx.Response(200, json={"total": 0, "objectIDs": None})
            if url.path.endswith("/search"):
                return httpx.Response(200, json={"total": 2, "objectIDs": [1, 2]})
            object_id = int(url.path.rsplit("/", 1)[1])
            return httpx.Response(
                200,
                json={
                    "objectID": object_id,
                    "title": f"Planet {object_id}",
                    "artistDisplayName": "Anon",
                    "isPublicDomain": object_id == 1,
                    "primaryImage": f"https://images.metmuseum.org/{object_id}.jpg",
                    "objectURL": f"https://www.metmuseum.org/art/collection/search/{object_id}",
                },
            )
        if url.host in ("upload.wikimedia.org", "images.metmuseum.org"):
            return httpx.Response(200, content=jpeg(), headers={"content-type": "image/jpeg"})
        return httpx.Response(404)


def http_for(web: FakeWeb, sleeps: list | None = None) -> Http:
    client = httpx.Client(transport=httpx.MockTransport(web))
    return Http(client, delay=0, sleep=(sleeps.append if sleeps is not None else lambda s: None))


@pytest.fixture
def gods_config(gods):
    return make_config(gods).model_copy(
        update={
            "meta": parse_config(
                {
                    "source": {"sha256": gods.sha256},
                    "meta": {"title": "The Gods of Mars", "author": "Edgar Rice Burroughs", "language": "en"},
                    "body": {"start": 23, "end": 122},
                }
            ).meta
        }
    )


# --------------------------------------------------------------------------- search


def test_candidates_found_with_credits(tmp_path, gods_config):
    web = FakeWeb()
    cover, log = find_cover(gods_config, tmp_path, http=http_for(web))
    folder = tmp_path / "cache" / "cover"
    credit_list = yaml.safe_load((folder / "credits.yaml").read_text())
    assert 3 <= len(credit_list) <= 5 and len(list(folder.glob("*.jpg"))) == len(credit_list)
    assert [c["source"] for c in credit_list[:2]] == [
        "Wikimedia Commons"
    ] * 2  # the book's own art ranks first
    for credit in credit_list:
        assert credit["artist"] and credit["licence"] and credit["source_url"] and credit["file"]
    assert any(
        c["source"] == "The Metropolitan Museum of Art" for c in credit_list
    )  # Commons had fewer than 3
    assert cover.mode == "image" and cover.file == "cache/cover/01.jpg" and cover.layout == "band"
    assert any("cover candidate(s)" in line for line in log)


def test_unknown_licence_rejected(tmp_path, gods_config):
    web = FakeWeb()
    find_cover(gods_config, tmp_path, http=http_for(web))
    credit_list = (tmp_path / "cache" / "cover" / "credits.yaml").read_text()
    assert "poster" not in credit_list
    assert not any("poster" in str(url) for url in web.requests)  # never even downloaded
    assert (
        "Bohov" not in credit_list and "Thuvia" not in credit_list
    )  # too small; another book and not a bitmap
    met_two = [u for u in web.requests if u.host == "images.metmuseum.org" and u.path == "/2.jpg"]
    assert not met_two  # not public domain at the Met


def test_busy_service_retried(tmp_path, gods_config):
    sleeps: list[float] = []
    cover, _ = find_cover(gods_config, tmp_path, http=http_for(FakeWeb(busy_first=True), sleeps))
    assert cover.mode == "image" and sleeps == [2]


def test_no_candidates_gives_text_cover(tmp_path, gods_config):
    web = FakeWeb(commons={"batchcomplete": ""}, met=False)
    cover, log = find_cover(gods_config, tmp_path, http=http_for(web))
    assert cover.mode == "text" and any("text-only" in line for line in log)


def test_relevance():
    assert relevance("Gods of Mars-1918.jpg", "The Gods of Mars", "Edgar Rice Burroughs") == 1.0
    assert relevance("Thuvia, Maid of Mars - Burroughs", "The Gods of Mars", "Edgar Rice Burroughs") == 0.75
    assert (
        relevance(
            "Voyage au centre de la Terre 1867 (140964573).jpg", "Voyage au centre de la Terre", "Jules Verne"
        )
        == 1.0
    )


# --------------------------------------------------------------------------- LLM choice


def test_llm_choice_with_crop_and_title(tmp_path, gods_config):
    client = ScriptedClient(
        {
            "cover_queries": [{"commons": ["Gods of Mars Schoonover"], "museum": ["Mars planet"]}],
            "cover_pick": [
                {"choice": 2, "crop": [0.1, 0.2, 0.9, 0.7], "title_in_image": True, "reason": "cover art"}
            ],
        }
    )
    cover, log = find_cover(gods_config, tmp_path, client=client, http=http_for(FakeWeb()))
    assert (
        cover.file == "cache/cover/02.jpg" and cover.crop == [0.1, 0.2, 0.9, 0.7] and cover.layout == "full"
    )
    assert client.images == [0, 3]  # the pick saw a thumbnail of every candidate
    assert "Gods of Mars Schoonover" in client.prompts[0][1] or "Edgar Rice Burroughs" in client.prompts[0][1]
    assert "cover choice: cover art" in log


def test_llm_choice_invalid_crop_ignored(tmp_path, gods_config):
    client = ScriptedClient(
        {
            "cover_queries": [{"commons": [], "museum": []}],
            "cover_pick": [{"choice": 1, "crop": [0.9, 0, 0.1, 1], "title_in_image": False, "reason": "x"}],
        }
    )
    cover, log = find_cover(gods_config, tmp_path, client=client, http=http_for(FakeWeb()))
    assert cover.file == "cache/cover/01.jpg" and cover.crop is None
    assert any("crop box was invalid" in line for line in log)


def test_llm_choice_none_suitable(tmp_path, gods_config):
    client = ScriptedClient(
        {
            "cover_queries": [{"commons": [], "museum": []}],
            "cover_pick": [{"choice": 0, "crop": [], "title_in_image": False, "reason": "all text"}],
        }
    )
    cover, _ = find_cover(gods_config, tmp_path, client=client, http=http_for(FakeWeb()))
    assert cover.mode == "text"


# --------------------------------------------------------------------------- book.yaml and build


def built_cover(build_root, slug: str) -> bytes:
    with zipfile.ZipFile(build_root / slug / f"{slug}.epub") as archive:
        return archive.read("OEBPS/images/cover.jpg")


def test_credit_in_config_and_switch_candidate(tmp_path):
    shutil.copyfile(MINI / "gods-mini.txt", tmp_path / "gods.txt")
    result = init_book(
        tmp_path / "gods.txt", tmp_path / "books", use_llm=False, epubcheck=False, http=http_for(FakeWeb())
    )
    book_dir = result.book_dir
    data = yaml.safe_load((book_dir / "book.yaml").read_text())
    cover = data["cover"]
    assert cover["mode"] == "image" and cover["file"] == "cache/cover/01.jpg"
    assert cover["artist"] and cover["licence"] and cover["source_url"]
    first = build_book(book_dir, tmp_path / "build", check=False)
    assert not first.notes  # not text-only
    epub_cover = built_cover(tmp_path / "build", book_dir.name)

    # Switch to another cached candidate: replace the picture so the change is visible.
    credit_list = yaml.safe_load((book_dir / "cache" / "cover" / "credits.yaml").read_text())
    other = credit_list[1]
    (book_dir / other["file"]).write_bytes(jpeg(colour="darkred"))
    data["cover"] = {
        "mode": "image",
        "file": other["file"],
        "artwork_title": other["title"],
        "artist": other["artist"],
        "licence": other["licence"],
        "source_url": other["source_url"],
    }
    (book_dir / "book.yaml").write_text(yaml.safe_dump(data, sort_keys=False, allow_unicode=True))
    build_book(book_dir, tmp_path / "build", check=False)
    assert built_cover(tmp_path / "build", book_dir.name) != epub_cover


# --------------------------------------------------------------------------- composition


def page_scan(path):
    """A 'book page': white paper, black text bars above and below, a red plate with a margin."""
    image = Image.new("RGB", (1000, 1500), "white")
    for y in range(80, 1450, 40):
        if not 240 <= y <= 1050:  # a white margin around the plate, as on real pages
            image.paste((20, 20, 20), (100, y, 900, y + 12))
    image.paste((200, 30, 30), (200, 300, 800, 1000))
    image.save(path)
    return path


def mean(image, box):
    from PIL import ImageStat

    return tuple(round(v) for v in ImageStat.Stat(image.crop(box)).mean)


def test_page_scan_cropped(tmp_path):
    scan = page_scan(tmp_path / "scan.jpg")
    cover = Image.open(io.BytesIO(image_cover(scan, "Title", None, "Author", [0.2, 0.2, 0.8, 2 / 3], "band")))
    r, g, b = mean(cover, (100, 100, 1500, 1500))
    assert r > 150 and g < 80 and b < 80  # only the plate: no paper, no text bars


def test_artwork_with_title_has_no_band(tmp_path):
    art = tmp_path / "art.jpg"
    Image.new("RGB", (648, 990), (30, 90, 160)).save(art)
    cover = Image.open(io.BytesIO(image_cover(art, "Title", None, "Author", None, "full")))
    assert cover.size == (1600, 2560)
    bottom = mean(cover, (400, 2000, 1200, 2300))
    assert bottom != BAND and bottom[2] > 120  # the artwork reaches the bottom: no dark title band


def test_user_agent_and_commons_needs_contact(tmp_path, gods_config, monkeypatch):
    from gutenpub.coversources import user_agent

    assert user_agent("https://example.org/me").startswith(
        "gutenpub/0.1.0 (https://example.org/me; ebook cover search) python-httpx/"
    )
    assert "(ebook cover search)" in user_agent("")
    monkeypatch.delenv("GUTENPUB_CONTACT")
    web = FakeWeb()
    _, log = find_cover(gods_config, tmp_path, http=http_for(web))
    assert not any(u.host == "commons.wikimedia.org" for u in web.requests)
    assert any("GUTENPUB_CONTACT" in line for line in log)


def test_without_llm_museum_results_are_not_used(tmp_path, gods_config):
    web = FakeWeb(commons={"batchcomplete": ""})
    cover, log = find_cover(gods_config, tmp_path, http=http_for(web))
    assert cover.mode == "text"
    assert any("none was checked visually" in line for line in log)


def test_cover_command_updates_only_the_cover(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from gutenpub import coversources
    from gutenpub.cli import app

    shutil.copyfile(MINI / "gods-mini.txt", tmp_path / "gods.txt")
    result = init_book(tmp_path / "gods.txt", tmp_path / "books", use_llm=False, epubcheck=False, cover=False)
    path = result.book_dir / "book.yaml"
    before = path.read_text()
    monkeypatch.setattr(coversources, "DEFAULT_TRANSPORT", httpx.MockTransport(FakeWeb()))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "no-config"))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.chdir(tmp_path)
    out = CliRunner().invoke(app, ["cover", "the-gods-of-mars", "--books-dir", "books"])
    assert out.exit_code == 0, out.output
    after = path.read_text()
    assert "file: cache/cover/01.jpg" in after
    assert after.split("cover:")[0] == before.split("cover:")[0]  # header comment and the rest unchanged


def test_crop_snapped_to_the_plate(tmp_path):
    from gutenpub.cover import snap_crop

    scan = page_scan(tmp_path / "scan.jpg")  # plate at [0.2, 0.2, 0.8, 0.667]
    snapped = snap_crop(scan, [0.12, 0.1, 0.6, 0.6])  # an approximate box, off to the top left
    assert [round(v, 2) for v in snapped] == [0.2, 0.2, 0.8, 0.67]
    assert snap_crop(scan, [0.0, 0.92, 0.3, 0.99]) == [0.0, 0.92, 0.3, 0.99]  # text only: kept as given


def test_llm_crop_is_snapped(tmp_path, gods_config):
    web = FakeWeb()
    client = ScriptedClient(
        {
            "cover_queries": [{"commons": [], "museum": []}],
            "cover_pick": [
                {"choice": 1, "crop": [0.12, 0.1, 0.6, 0.6], "title_in_image": False, "reason": "plate"}
            ],
        }
    )
    original = Http.bytes

    def scan_bytes(self, url):
        buffer = io.BytesIO()
        page_scan(tmp_path / "page.jpg")
        Image.open(tmp_path / "page.jpg").save(buffer, "JPEG")
        return buffer.getvalue()

    try:
        Http.bytes = scan_bytes
        cover, log = find_cover(gods_config, tmp_path, client=client, http=http_for(web))
    finally:
        Http.bytes = original
    assert [round(v, 2) for v in cover.crop] == [0.2, 0.2, 0.8, 0.67]
    assert any("fitted to the illustration" in line for line in log)
