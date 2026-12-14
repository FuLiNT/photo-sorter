"""Search, duplicate detection and sorting logic. No OCR or UI here."""
import csv
import hashlib
import math
import os
import re
import shutil
import sqlite3
import sys
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageOps, ImageStat
from rapidfuzz import fuzz

EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
OUTPUT_MARKS = ("_sorted_", "_search_", "_unique_", "_ayrilmis_", "_arama_")
LABELS = ("Other", "No text", "Duplicates")
HASH_SIZE = 16
HASH_DISTANCE = 12  # at most this many differing bits out of 256 count as "the same picture"
TEXT_SIMILARITY = 95
COLOR_MEAN = 6  # allowed mean difference between colour signatures
COLOR_PEAK = 40  # and in any single cell, so a small mark that moved is noticed
ASPECT_TOLERANCE = 0.03

_ASCII = str.maketrans("çğıİöşüÇĞÖŞÜâîûÂÎÛ", "cgiiosuCGOSUaiuAIU")
_RESERVED = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)}


@dataclass
class Item:
    path: Path
    sha: str
    phash: int
    pixels: int
    text: str
    error: str = ""
    color: bytes = b""  # 16x16 colour signature
    vector: bytes = b""  # visual model vector
    aspect: float = 0.0  # width / height


def list_images(folder: Path) -> list[Path]:
    found = []
    for root, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if not any(m in d for m in OUTPUT_MARKS)]
        found += [Path(root) / f for f in files if Path(f).suffix.lower() in EXTENSIONS]
    return sorted(found, key=lambda p: str(p.relative_to(folder)).lower())


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).translate(_ASCII).casefold()


def _contains(word: str, text: str) -> bool:
    if word in text or word.replace(" ", "") in text.replace(" ", ""):
        return True
    # No fuzzy matching for queries with digits: K552 and K553 are different models.
    if len(word) < 5 or any(c.isdigit() for c in word) or len(text) < len(word):
        return False
    return fuzz.partial_ratio(word, text) >= 85


def matches(query: str, text: str) -> bool:
    """True when the whole phrase is found, or every one of its words is."""
    q, t = " ".join(fold(query).split()), " ".join(fold(text).split())
    if not q:
        return False
    return _contains(q, t) or (" " in q and all(_contains(word, t) for word in q.split()))


def highlight_spans(query: str, text: str) -> list[tuple[int, int]]:
    """Where the query occurs in the text. Indexes refer to the NFC form of the text."""
    phrase = " ".join(fold(query).split())
    if not phrase:
        return []
    folded, origin = "", []
    for index, char in enumerate(unicodedata.normalize("NFC", text)):
        piece = fold(char)
        folded += piece
        origin += [index] * len(piece)
    # The whole phrase if it is there, otherwise each word on its own.
    needles = [phrase] if phrase in folded else phrase.split()
    spans = set()
    for needle in needles:
        start = folded.find(needle)
        while start >= 0:
            spans.add((origin[start], origin[start + len(needle) - 1] + 1))
            start = folded.find(needle, start + len(needle))
    return sorted(spans)

def matching_boxes(query: str, words: list[tuple[str, tuple]]) -> list[tuple]:
    """Boxes of the recognised words that contain one of the searched words."""
    needles = fold(query).split()
    return [box for word, box in words if any(needle in fold(word) for needle in needles)]


def similar(groups: list[list[Item]], target: list[Item], count: int = 12) -> list[list[Item]]:
    """The groups that look most like `target`, best first."""
    wanted = memoryview(target[0].vector).cast("f")
    if not wanted:
        return []
    scored = [
        (math.sumprod(wanted, memoryview(group[0].vector).cast("f")), group)
        for group in groups
        if group is not target and len(group[0].vector) == len(target[0].vector)
    ]
    scored.sort(key=lambda pair: -pair[0])
    return [group for _value, group in scored[:count]]


def data_dir() -> Path:
    """Where settings, rules and the cache live: beside the code, or in the user profile for the exe."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent
    folder = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "PhotoSorter"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def model_dir() -> Path:
    if getattr(sys, "frozen", False):
        beside = Path(sys.executable).parent / "models" / "siglip2"
        if beside.is_dir():
            return beside
    return data_dir() / "models" / "siglip2"


def read_rules(path: Path) -> str | None:
    """The saved rules, also when an editor saved them in the old Turkish Windows encoding."""
    try:
        data = path.read_bytes()
    except OSError:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1254", errors="replace")


def on_screen(geometry: str, width: int, height: int) -> bool:
    """True when a saved "WxH+X+Y" still shows the title bar, e.g. after a second monitor is unplugged."""
    found = re.fullmatch(r"(\d+)x(\d+)\+(-?\d+)\+(-?\d+)", geometry)
    if not found:
        return False
    window_width, _window_height, x, y = map(int, found.groups())
    return x + window_width > 100 and x < width - 100 and -20 <= y < height - 100


def parse_rules(raw: str) -> list[tuple[str, list[str]]]:
    rules = []
    for line in raw.splitlines():
        name, _, words = line.partition(":")
        name = name.strip()
        if name:
            keywords = [w.strip() for w in words.split(",") if w.strip()]
            rules.append((name, keywords or [name]))
    return rules


def safe_name(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")[:80]
    if not cleaned or cleaned.split(".")[0].strip().upper() in _RESERVED:
        cleaned = "_" + cleaned
    return cleaned


def categorize(item: Item, rules, other: str = LABELS[0], no_text: str = LABELS[1], looks=None) -> str:
    """looks(item, description) evaluates visual rules written as "@description"."""
    if item.error:
        return other
    for name, keywords in rules:
        for keyword in keywords:
            if keyword.startswith("@"):
                hit = looks is not None and looks(item, keyword[1:].strip())
            else:
                hit = matches(keyword, item.text)
            if hit:
                return safe_name(name)
    return other if item.text.strip() else no_text

def _same(a: Item, b: Item) -> bool:
    if a.sha == b.sha:
        return True
    if a.error or b.error or (a.phash ^ b.phash).bit_count() > HASH_DISTANCE:
        return False
    # A black and a red shirt of the same cut look equal in grayscale, so compare colour too.
    if a.color and b.color:
        differences = [abs(x - y) for x, y in zip(a.color, b.color)]
        if sum(differences) / len(differences) > COLOR_MEAN or max(differences) > COLOR_PEAK:
            return False
    if a.aspect and b.aspect and abs(a.aspect - b.aspect) > ASPECT_TOLERANCE * a.aspect:
        return False
    ta, tb = " ".join(fold(a.text).split()), " ".join(fold(b.text).split())
    return re.findall(r"\d+", ta) == re.findall(r"\d+", tb) and fuzz.ratio(ta, tb) >= TEXT_SIMILARITY


def group_duplicates(items: list[Item]) -> list[list[Item]]:
    """Groups identical pictures. The first item of each group has the highest resolution."""
    groups: list[list[Item]] = []
    for item in sorted(items, key=lambda i: -i.pixels):
        for group in groups:
            if _same(group[0], item):
                group.append(item)
                break
        else:
            groups.append([item])
    return groups


def open_rgb(path: Path) -> Image.Image:
    """The picture upright and without transparency, on a background its content stands out from."""
    with Image.open(path) as source:
        img = ImageOps.exif_transpose(source)
        if not img.has_transparency_data:
            return img.convert("RGB")
        img = img.convert("RGBA")
    alpha = img.getchannel("A")
    seen = alpha.point(lambda value: 255 if value > 127 else 0)
    light = seen.getbbox() and ImageStat.Stat(img.convert("L"), seen).mean[0] > 127
    background = Image.new("RGB", img.size, "black" if light else "white")
    background.paste(img, mask=alpha)
    return background


def fingerprint(path: Path) -> tuple[str, int, int, bytes, float]:
    """(SHA-256, perceptual hash, pixel count, colour signature, width / height)"""
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    img = open_rgb(path)
    pixels, aspect = img.width * img.height, img.width / img.height
    small = img.convert("L").resize((HASH_SIZE + 1, HASH_SIZE), Image.Resampling.LANCZOS)
    data = small.tobytes()
    color = img.resize((16, 16), Image.Resampling.BOX).tobytes()
    value = 0
    for y in range(HASH_SIZE):
        row = data[y * (HASH_SIZE + 1) : (y + 1) * (HASH_SIZE + 1)]
        for x in range(HASH_SIZE):
            value = value << 1 | (row[x] > row[x + 1])
    return sha, value, pixels, color, aspect


def _open_cache(db_path: Path) -> sqlite3.Connection:
    """The cache only saves time, so a damaged one is thrown away and started again."""
    table = ("CREATE TABLE IF NOT EXISTS photos_v2 "
             "(sha TEXT PRIMARY KEY, phash TEXT, pixels INT, text TEXT, color BLOB, vector BLOB, aspect REAL)")
    db = sqlite3.connect(db_path)
    try:
        db.execute(table)
        return db
    except sqlite3.OperationalError:  # busy or locked: not damaged, do not delete
        db.close()
        raise
    except sqlite3.DatabaseError:
        db.close()
        db_path.unlink()
    db = sqlite3.connect(db_path)
    db.execute(table)
    return db


def scan(folder: Path, read_text, db_path: Path, progress=None, embed=None, should_stop=None) -> list[Item]:
    paths = list_images(folder)
    db = _open_cache(db_path)
    items = []
    try:
        for number, path in enumerate(paths, 1):
            if should_stop and should_stop():
                break
            sha = ""
            try:
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                row = db.execute(
                    "SELECT phash, pixels, text, color, vector, aspect FROM photos_v2 WHERE sha = ?", (sha,)
                ).fetchone()
                if row:
                    phash, pixels, text, color, vector, aspect = int(row[0], 16), *row[1:]
                else:
                    sha, phash, pixels, color, aspect = fingerprint(path)
                    text, vector = read_text(path), b""
                if embed and not vector:
                    try:
                        vector = embed(path)
                    except Exception:  # keep the OCR text even if the visual model fails
                        vector = b""
                db.execute(
                    "INSERT OR REPLACE INTO photos_v2 VALUES (?,?,?,?,?,?,?)",
                    (sha, f"{phash:x}", pixels, text, color, vector, aspect),
                )
                db.commit()
                items.append(Item(path, sha, phash, pixels, text, color=color, vector=vector, aspect=aspect))
            except Exception as error:  # one broken file must not stop the scan
                items.append(Item(path, sha or str(path), 0, 0, "", str(error) or type(error).__name__))
            if progress:
                progress(number, len(paths))
    finally:
        db.close()
    return items

def add_rule(raw: str, query: str, visual: bool) -> str:
    """Adds a folder rule from the search box text; leaves an identical rule alone."""
    name = " ".join(query.replace(",", " ").replace(":", " ").replace("@", " ").split())
    if not name:
        return raw
    line = f"{name}: @{name}" if visual else f"{name}: {name}"
    lines = [existing for existing in raw.splitlines() if existing.strip()]
    if line in lines:
        return raw
    return "\n".join([line] + lines) + "\n"  # on top: the first matching rule wins


def _stat(path: Path, field: str) -> float:
    try:
        return getattr(path.stat(), field)
    except OSError:
        return 0


def sort_groups(groups: list[list[Item]], order: str) -> list[list[Item]]:
    """order: "name", "newest" or "largest"."""
    by_name = sorted(groups, key=lambda g: str(g[0].path).lower())
    if order == "name":
        return by_name
    field = "st_mtime" if order == "newest" else "st_size"
    return sorted(by_name, key=lambda g: -_stat(g[0].path, field))


def export_csv(target: Path, groups: list[list[Item]], folder: Path, header) -> None:
    """One row per picture: file, its duplicates, the text in it."""

    def cell(value: str) -> str:
        # Text comes from pictures; do not let a spreadsheet run it as a formula.
        return "'" + value if value.startswith(("=", "+", "-", "@", "\t", "\r")) else value

    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(header)
        for group in groups:
            names = [str(item.path.relative_to(folder)) for item in group]
            writer.writerow([cell(names[0]), cell(", ".join(names[1:])), cell(group[0].text)])


def copy_unique(src: Path, dest_dir: Path) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    target, number = dest_dir / src.name, 2
    while target.exists():
        target = dest_dir / f"{src.stem} ({number}){src.suffix}"
        number += 1
    shutil.copy2(src, target)
    return target


def new_output_folder(source: Path, mark: str, stamp: str) -> Path:
    base = f"{source.name or 'resimler'}{mark}{stamp}"
    target, number = source.parent / base, 2
    while target.exists():
        target = source.parent / f"{base} ({number})"
        number += 1
    target.mkdir()
    return target


def month_of(path: Path) -> str:
    """"2024-03": when the photo was taken, or else when the file was last changed."""
    try:
        with Image.open(path) as img:
            taken = img.getexif().get_ifd(0x8769).get(36867, "")
        return datetime.strptime(taken[:7], "%Y:%m").strftime("%Y-%m")
    except (OSError, ValueError, TypeError):
        pass
    modified = _stat(path, "st_mtime")
    return datetime.fromtimestamp(modified).strftime("%Y-%m")


def plan_sort(items: list[Item], rules, labels=LABELS, looks=None, groups=None,
              by_month: bool = False) -> list[tuple[str, Item]]:
    """Which file goes to which folder. Copies nothing."""
    other, no_text, duplicates = labels
    planned = []
    for group in groups if groups is not None else group_duplicates(items):
        planned.append((categorize(group[0], rules, other, no_text, looks), group[0]))
        planned += [(duplicates, item) for item in group[1:]]
    if by_month:
        planned = [(f"{folder}/{month_of(item.path)}", item) for folder, item in planned]
    return planned


def copy_planned(planned, source: Path, stamp: str, mark: str = "_sorted_") -> tuple[Path, list[Path]]:
    """Copies (folder, item) pairs. Files removed since the scan are skipped and returned."""
    out = new_output_folder(source, mark, stamp)
    missing = []
    for folder, item in planned:
        if item.path.is_file():
            copy_unique(item.path, out / folder)
        else:
            missing.append(item.path)
    return out, missing


def sort_into(items: list[Item], rules, source: Path, stamp: str, labels=LABELS, looks=None) -> Path:
    return copy_planned(plan_sort(items, rules, labels, looks), source, stamp)[0]


def eta_seconds(elapsed: float, done: int, total: int) -> int | None:
    return round(elapsed / done * (total - done)) if done else None