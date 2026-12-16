"""Compose the cover: an open-licence image with a title band, or a text-only cover.

Following the guide: 1600x2560, the image fills the top ~64 % after thin uniform borders
are trimmed, a dark band below holds the title, subtitle and author. The image is enlarged
at most 2.5 times; a blurred backdrop of the same image fills any space left. With
`layout: full` the image fills the whole cover. Output is a baseline JPEG without metadata.
"""

from __future__ import annotations

import io
import warnings
from collections import deque
from pathlib import Path
from typing import Literal

from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

from gutenpub.config import BookConfig, ConfigError, ConfigIssue

Font = ImageFont.FreeTypeFont | ImageFont.ImageFont
Colour = tuple[int, int, int]

WIDTH, HEIGHT = 1600, 2560
IMAGE_HEIGHT = int(HEIGHT * 0.64)
MAX_UPSCALE = (
    2.5  # covers only: a small painting enlarged up to 2.5x still looks smooth; beyond, a backdrop fills
)
BAND = (24, 26, 30)
INK = (240, 236, 226)
MUTED = (190, 184, 170)
TEXT_BACKGROUND = (40, 52, 66)

FONT_CANDIDATES = {
    "serif-bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/Library/Fonts/Georgia Bold.ttf",
        "C:/Windows/Fonts/georgiab.ttf",
    ],
    "serif": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/noto/NotoSerif-Regular.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/Library/Fonts/Georgia.ttf",
        "C:/Windows/Fonts/georgia.ttf",
    ],
}


def load_font(style: str, size: int) -> Font:
    for path in FONT_CANDIDATES[style]:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    warnings.warn(f"no {style} system font found; the cover uses Pillow's default font", stacklevel=2)
    return ImageFont.load_default(size=size)


# --------------------------------------------------------------------------- image helpers


def trim_borders(image: Image.Image, tolerance: int = 18, max_fraction: float = 0.12) -> Image.Image:
    """Remove thin uniform borders (scanner frames, white margins) around a picture."""
    rgb = image.convert("RGB")
    background = Image.new("RGB", rgb.size, rgb.getpixel((0, 0)))
    diff = ImageChops.difference(rgb, background).convert("L").point(lambda v: 255 if v > tolerance else 0)
    box = diff.getbbox()
    if not box:
        return rgb
    left, top, right, bottom = box
    w, h = rgb.size
    if (
        left > w * max_fraction
        or top > h * max_fraction
        or (w - right) > w * max_fraction
        or (h - bottom) > h * max_fraction
    ):
        return rgb  # not a thin border: probably part of the picture
    return rgb.crop(box)


def fit_image(
    image: Image.Image, width: int, height: int, background: tuple[int, int, int], max_scale: float = 1.0
) -> Image.Image:
    """Fill width x height (centre crop), enlarging the image at most `max_scale` times."""
    scale = min(max(width / image.width, height / image.height), max_scale)
    resized = (
        image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
        if scale != 1
        else image
    )
    canvas = Image.new("RGB", (width, height), background)
    x = (width - resized.width) // 2
    y = (height - resized.height) // 2
    if resized.width > width or resized.height > height:
        left, top = max(0, -x), max(0, -y)
        resized = resized.crop(
            (left, top, left + min(width, resized.width), top + min(height, resized.height))
        )
        x, y = max(0, x), max(0, y)
    canvas.paste(resized, (x, y))
    return canvas


# --------------------------------------------------------------------------- text helpers


def wrap(draw: ImageDraw.ImageDraw, text: str, font: Font, max_width: int) -> list[str]:
    """Wrap on separators (·, :, —) first, then on spaces, never inside words."""
    lines: list[str] = []
    for chunk in [c.strip() for c in text.replace(" · ", "\n").split("\n") if c.strip()]:
        words, current = chunk.split(), ""
        for word in words:
            trial = f"{current} {word}".strip()
            if draw.textlength(trial, font=font) <= max_width or not current:
                current = trial
            else:
                lines.append(current)
                current = word
        if current:
            lines.append(current)
    return lines


def balanced(draw: ImageDraw.ImageDraw, text: str, font: Font, max_width: int) -> list[str]:
    """Wrap with the same number of lines as a greedy wrap, but lines of even length."""
    lines = wrap(draw, text, font, max_width)
    low, high = 1, max_width
    while low < high:  # the narrowest width that does not add a line
        middle = (low + high) // 2
        if len(wrap(draw, text, font, middle)) <= len(lines):
            high = middle
        else:
            low = middle + 1
    return wrap(draw, text, font, low)


def fitted_lines(
    draw: ImageDraw.ImageDraw, text: str, style: str, start_size: int, max_width: int, max_lines: int
) -> tuple[Font, list[str], int]:
    """The largest font size (shrinking by 12 % steps, down to 40 px) that fits in `max_lines`."""
    size = start_size
    while True:
        font = load_font(style, size)
        lines = balanced(draw, text, font, max_width)
        if len(lines) <= max_lines or size <= 40:
            return font, lines, size
        size = int(size * 0.88)


def draw_centered(
    draw: ImageDraw.ImageDraw, lines: list[str], font: Font, size: int, top: int, fill: Colour
) -> int:
    """Draw each line centred; return the top of the next line."""
    for line in lines:
        width = draw.textlength(line, font=font)
        draw.text(((WIDTH - width) / 2, top), line, font=font, fill=fill)
        top += int(size * 1.18)
    return top


def draw_titles(
    draw: ImageDraw.ImageDraw, title: str, subtitle: str | None, author: str, top: int, bottom: int
) -> None:
    """Title, subtitle, a short rule and the author, centred vertically between top and bottom."""
    margin = 140
    title_font, title_lines, title_size = fitted_lines(draw, title, "serif-bold", 150, WIDTH - 2 * margin, 3)
    sub = fitted_lines(draw, subtitle, "serif", 70, WIDTH - 2 * margin, 2) if subtitle else None
    author_font, author_lines, author_size = fitted_lines(draw, author, "serif", 80, WIDTH - 2 * margin, 2)
    total = len(title_lines) * title_size * 1.18 + (len(sub[1]) * sub[2] * 1.18 + 40 if sub else 0)
    total += 90 + len(author_lines) * author_size * 1.18
    y = top + max(0, int((bottom - top - total) / 2))
    y = draw_centered(draw, title_lines, title_font, title_size, y, INK)
    if sub:
        y = draw_centered(draw, sub[1], sub[0], sub[2], y + 40, MUTED)
    rule = y + 45 - int(title_size * 0.18)
    draw.line(((WIDTH - 160) / 2, rule, (WIDTH + 160) / 2, rule), fill=MUTED, width=3)
    draw_centered(draw, author_lines, author_font, author_size, y + 90, MUTED)


# --------------------------------------------------------------------------- covers


def to_jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, "JPEG", quality=85, optimize=True, progressive=False)
    return buffer.getvalue()


SNAP_WIDTH = 300  # working width for snapping a crop box to an illustration
SNAP_LEVEL = 0.3  # threshold between paper (0) and the illustration's centre (1)


def snap_crop(image_path: Path, box: list[float]) -> list[float]:
    """Fit an approximate crop box to the illustration it points at, on a scanned page.

    Engravings are much darker than the paper and text around them once blurred: starting from
    the box centre, the dark region is flood-filled and its bounds become the crop. Falls back to
    the given box when the result is implausible (too small, too large, or elsewhere).
    """
    with Image.open(image_path) as source:
        page = source.convert("L")
    page.thumbnail((SNAP_WIDTH, SNAP_WIDTH * page.height // page.width))
    w, h = page.size
    dark = ImageChops.invert(page).filter(ImageFilter.BoxBlur(3))
    pixels = dark.tobytes()  # one byte per pixel in mode L, row after row

    def px(x: int, y: int) -> int:
        return pixels[y * w + x]

    left, top, right, bottom = box
    cx, cy = min(w - 1, int((left + right) / 2 * w)), min(h - 1, int((top + bottom) / 2 * h))
    histogram, quarter, paper = dark.histogram(), w * h // 4, 0
    while quarter >= histogram[paper]:  # the 25th percentile: the paper's darkness
        quarter -= histogram[paper]
        paper += 1
    around = sorted(
        px(x, y) for x in range(max(0, cx - 5), min(w, cx + 5)) for y in range(max(0, cy - 5), min(h, cy + 5))
    )
    centre = around[len(around) // 2]
    if centre - paper < 20:
        return box  # the centre is not on an illustration: nothing to snap to
    threshold = paper + SNAP_LEVEL * (centre - paper)
    seen = bytearray(w * h)
    queue = deque([(cx, cy)])
    x0, y0, x1, y1 = cx, cy, cx, cy
    while queue:
        x, y = queue.popleft()
        if not (0 <= x < w and 0 <= y < h) or seen[y * w + x] or px(x, y) < threshold:
            continue
        seen[y * w + x] = 1
        x0, y0, x1, y1 = min(x0, x), min(y0, y), max(x1, x), max(y1, y)
        queue.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    snapped = [x0 / w, y0 / h, (x1 + 1) / w, (y1 + 1) / h]

    def area(b: list[float]) -> float:
        return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])

    overlap = [
        max(box[0], snapped[0]),
        max(box[1], snapped[1]),
        min(box[2], snapped[2]),
        min(box[3], snapped[3]),
    ]
    union = area(box) + area(snapped) - area(overlap)
    if union == 0 or area(overlap) / union < 0.3 or not 0.3 <= area(snapped) / area(box) <= 2.5:
        return box
    return [round(v, 3) for v in snapped]


def crop_fraction(image: Image.Image, box: list[float] | None) -> Image.Image:
    """Keep the [left, top, right, bottom] fraction of the image (e.g. the plate on a page scan)."""
    if not box:
        return image
    left, top, right, bottom = box
    w, h = image.size
    return image.crop((round(left * w), round(top * h), round(right * w), round(bottom * h)))


def backdrop(picture: Image.Image, width: int, height: int) -> Image.Image:
    """A blurred, darkened enlargement of the picture: fills the frame without showing upscaled detail."""
    scale = max(width / picture.width, height / picture.height)
    large = picture.resize(
        (round(picture.width * scale) + 1, round(picture.height * scale) + 1), Image.Resampling.BILINEAR
    )
    left, top = (large.width - width) // 2, (large.height - height) // 2
    blurred = large.crop((left, top, left + width, top + height)).filter(ImageFilter.GaussianBlur(40))
    return ImageEnhance.Brightness(blurred).enhance(0.45)


def full_image(picture: Image.Image, width: int, height: int) -> Image.Image:
    """The whole picture, as large as fits (enlarged at most MAX_UPSCALE times), centred on its backdrop."""
    scale = min(width / picture.width, height / picture.height, MAX_UPSCALE)
    sharp = (
        picture.resize(
            (round(picture.width * scale), round(picture.height * scale)), Image.Resampling.LANCZOS
        )
        if scale != 1
        else picture
    )
    canvas = backdrop(picture, width, height)
    canvas.paste(sharp, ((width - sharp.width) // 2, (height - sharp.height) // 2))
    return canvas


def image_cover(
    image_path: Path,
    title: str,
    subtitle: str | None,
    author: str,
    crop: list[float] | None = None,
    layout: Literal["band", "full"] = "band",
) -> bytes:
    """The cover from an image: above a title band, or alone (`full`) when it shows the title."""
    with Image.open(image_path) as source:
        source.seek(0)
        picture = trim_borders(crop_fraction(source.convert("RGB"), crop))
    if layout == "full":  # the artwork shows the title already: no band
        return to_jpeg(full_image(picture, WIDTH, HEIGHT))
    canvas = Image.new("RGB", (WIDTH, HEIGHT), BAND)
    scale = min(max(WIDTH / picture.width, IMAGE_HEIGHT / picture.height), MAX_UPSCALE)
    if picture.width * scale < WIDTH or picture.height * scale < IMAGE_HEIGHT:
        canvas.paste(full_image(picture, WIDTH, IMAGE_HEIGHT), (0, 0))  # too small to fill: no stretching
    else:
        canvas.paste(fit_image(picture, WIDTH, IMAGE_HEIGHT, BAND, MAX_UPSCALE), (0, 0))
    draw_titles(ImageDraw.Draw(canvas), title, subtitle, author, IMAGE_HEIGHT, HEIGHT)
    return to_jpeg(canvas)


def text_cover(title: str, subtitle: str | None, author: str) -> bytes:
    """A typographic cover: title, subtitle and author in a frame."""
    canvas = Image.new("RGB", (WIDTH, HEIGHT), TEXT_BACKGROUND)
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((90, 90, WIDTH - 90, HEIGHT - 90), outline=MUTED, width=4)
    draw_titles(draw, title, subtitle, author, 300, HEIGHT - 300)
    return to_jpeg(canvas)


REQUIRED_CREDIT = ("artist", "licence", "source_url")


def check_cover_credit(config: BookConfig) -> None:
    """An image cover needs its file and full credit; raise ConfigError otherwise."""
    cover = config.cover
    if cover.mode != "image":
        return
    missing = [f"cover.{name}" for name in ("file", *REQUIRED_CREDIT) if not getattr(cover, name)]
    if missing:
        raise ConfigError([ConfigIssue(path, "required for an image cover (credit)") for path in missing])


def make_cover(config: BookConfig, book_dir: Path) -> tuple[bytes, str | None]:
    """(JPEG bytes, note). The note says when the cover fell back to text-only."""
    meta = config.meta
    if config.cover.mode == "image":
        check_cover_credit(config)
        path = book_dir / (config.cover.file or "")
        if not path.is_file():
            raise ConfigError([ConfigIssue("cover.file", f"{config.cover.file} does not exist")])
        return image_cover(
            path, meta.title, meta.subtitle, meta.author, config.cover.crop, config.cover.layout
        ), None
    return text_cover(meta.title, meta.subtitle, meta.author), "the cover is text-only (no image chosen)"
