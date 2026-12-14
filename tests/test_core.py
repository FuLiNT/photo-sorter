import array
import csv
import hashlib
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw

import core

K552 = "Redragon K552 Kumara mekanik klavye kirmizi switch"


def picture(path: Path, size=(800, 600), box=(100, 100, 400, 300)):
    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", size, "white")
    scale = size[0] / 800
    ImageDraw.Draw(img).rectangle([v * scale for v in box], fill="black")
    img.save(path)
    return path


def item(path, sha="a", phash=0, pixels=100, text="", error=""):
    return core.Item(Path(path), sha, phash, pixels, text, error)


def digests(folder: Path):
    return {p: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.rglob("*") if p.is_file()}


def test_fold_is_turkish_insensitive():
    assert core.matches("ışık", "IŞIK açık")
    assert core.matches("IŞIK", "ışık")
    assert core.matches("isik", "Işık")
    assert core.matches("IŞIK", "İŞİK")


def test_matches_tolerates_small_ocr_errors_in_words_only():
    assert core.matches("keyboard", "mechanical keyb0ard")
    assert core.matches("k552", "Redragon K 552")
    assert not core.matches("k5520", "Redragon K5530")
    assert not core.matches("", "anything")
    assert not core.matches("fatura", "klavye")


def test_parse_rules():
    rules = core.parse_rules("Klavye: klavye, keyboard\n\nFatura\n : bos\n")
    assert rules == [("Klavye", ["klavye", "keyboard"]), ("Fatura", ["Fatura"])]


def test_safe_name_cannot_escape_output():
    for bad in ["..\\x", "../x", "..", "CON", "nul.txt", "a:b", "   "]:
        name = core.safe_name(bad)
        assert name and name not in (".", "..")
        assert not set(name) & set('<>:"/\\|?*')
        assert name.split(".")[0].upper() not in ("CON", "NUL")


def test_categorize():
    rules = [("Klavye", ["klavye"]), ("Alisveris", ["redragon"])]
    assert core.categorize(item("a", text=K552), rules) == "Klavye"
    assert core.categorize(item("a", text="merhaba"), rules) == "Other"
    assert core.categorize(item("a", text="  "), rules) == "No text"
    assert core.categorize(item("a", error="bozuk"), rules) == "Other"


def test_same_layout_different_text_is_not_duplicate():
    a = item("a", "1", text=K552)
    b = item("b", "2", text=K552.replace("K552", "K530"))
    assert len(core.group_duplicates([a, b])) == 2


def test_resized_copy_is_duplicate_best_first():
    small = item("s", "1", pixels=10, text=K552)
    big = item("b", "2", pixels=99, text=K552)
    assert core.group_duplicates([small, big]) == [[big, small]]


def test_fingerprint_of_resized_copy_is_close(tmp_path):
    a = core.fingerprint(picture(tmp_path / "a.png"))
    b = core.fingerprint(picture(tmp_path / "b.jpg", size=(400, 300)))
    c = core.fingerprint(picture(tmp_path / "c.png", box=(500, 50, 750, 550)))
    assert a[0] != b[0]
    assert bin(a[1] ^ b[1]).count("1") <= core.HASH_DISTANCE
    assert bin(a[1] ^ c[1]).count("1") > core.HASH_DISTANCE
    assert a[2] == 800 * 600


def test_list_images_skips_other_files_and_outputs(tmp_path):
    picture(tmp_path / "a.PNG")
    picture(tmp_path / "sub" / "b.jpg")
    picture(tmp_path / "x_ayrilmis_1" / "c.jpg")
    (tmp_path / "note.txt").write_text("no")
    assert [p.name for p in core.list_images(tmp_path)] == ["a.PNG", "b.jpg"]


def test_scan_survives_corrupt_image_and_caches(tmp_path):
    src = tmp_path / "src"
    picture(src / "good.png")
    (src / "bad.png").write_bytes(b"not an image")
    calls = []

    def read(path):
        calls.append(path.name)
        return K552

    db = tmp_path / "cache.db"
    items = core.scan(src, read, db)
    again = core.scan(src, read, db)
    assert calls == ["good.png"]
    assert {i.path.name: bool(i.error) for i in items} == {"bad.png": True, "good.png": False}
    assert [i.text for i in again] == [i.text for i in items]


def test_sort_copies_everything_and_leaves_originals(tmp_path):
    src = tmp_path / "resimler"
    a = picture(src / "one" / "ss.png")
    b = picture(src / "two" / "ss.png", box=(500, 50, 750, 550))
    dup = picture(src / "dup.png")
    before = digests(src)
    items = [
        item(a, "1", phash=0, pixels=9, text=K552),
        item(b, "2", phash=2**200 - 1, text="klavye baska model"),
        item(dup, "1", phash=0, pixels=1, text=K552),
    ]
    rules = [("..\\Klavye", ["klavye"])]
    out = core.sort_into(items, rules, src, "20261213-1200")
    second = core.sort_into(items, rules, src, "20261213-1200")
    assert out.parent == tmp_path and out.name == "resimler_sorted_20261213-1200"
    assert second != out
    folder = out / core.safe_name("..\\Klavye")
    assert sorted(p.name for p in folder.iterdir()) == ["ss (2).png", "ss.png"]
    assert [p.name for p in (out / "Duplicates").iterdir()] == ["dup.png"]
    assert digests(src) == before


def test_search_treats_turkish_letters_as_their_plain_forms():
    for plain, turkish in [("u", "ü"), ("o", "ö"), ("s", "ş"), ("c", "ç"), ("g", "ğ"), ("i", "ı"), ("I", "İ")]:
        assert core.matches(f"ab{plain}d", f"AB{turkish.upper()}D"), turkish
        assert core.matches(f"ab{turkish}d", f"ab{plain}d"), turkish
    assert core.matches("guncelleme", "Şifre GÜNCELLEME")


def test_highlight_spans_point_into_original_text():
    text = "Işık ayarı, ışık hızı"
    assert [text[a:b] for a, b in core.highlight_spans("isik", text)] == ["Işık", "ışık"]
    assert core.highlight_spans("", text) == []
    assert core.highlight_spans("yok", text) == []


def test_turkish_folder_labels(tmp_path):
    src = tmp_path / "src"
    a = picture(src / "a.png")
    out = core.sort_into([item(a, text="")], [], src, "1", ("Diğer", "Yazısız", "Kopyalar"))
    assert (out / "Yazısız" / "a.png").exists()


def test_list_images_skips_every_output_folder(tmp_path):
    for mark in ("_sorted_", "_search_", "_unique_", "_ayrilmis_", "_arama_"):
        picture(tmp_path / f"x{mark}1" / "c.jpg")
    assert core.list_images(tmp_path) == []

def test_same_shape_in_another_colour_is_not_duplicate(tmp_path):
    def shirt(name, colour):
        img = Image.new("RGB", (400, 400), (225, 225, 220))
        ImageDraw.Draw(img).rectangle([100, 100, 300, 320], fill=colour)
        img.save(tmp_path / name)

    shirt("black.png", (15, 15, 18))
    shirt("red.png", (200, 30, 30))
    Image.open(tmp_path / "black.png").resize((200, 200)).save(tmp_path / "black_small.jpg")
    items = core.scan(tmp_path, lambda path: "", tmp_path / "cache.db")
    groups = sorted(sorted(i.path.name for i in g) for g in core.group_duplicates(items))
    assert groups == [["black.png", "black_small.jpg"], ["red.png"]]


def test_visual_rule_sorts_photo_without_text():
    rules = core.parse_rules("Shirts: @black t-shirt")
    seen = []

    def looks(photo, description):
        seen.append(description)
        return photo.sha == "a"

    assert core.categorize(item("a"), rules, looks=looks) == "Shirts"
    assert core.categorize(item("b", sha="b"), rules, looks=looks) == "No text"
    assert seen == ["black t-shirt", "black t-shirt"]
    assert core.categorize(item("a", text="@black t-shirt"), rules) == "Other"


def test_scan_stores_vectors_and_fills_missing_ones(tmp_path):
    src = tmp_path / "src"
    picture(src / "a.png")
    db = tmp_path / "cache.db"
    calls = []

    def embed(path):
        calls.append(path.name)
        return b"vec"

    assert core.scan(src, lambda p: "t", db)[0].vector == b""
    assert core.scan(src, lambda p: "t", db, embed=embed)[0].vector == b"vec"
    assert core.scan(src, lambda p: "t", db, embed=embed)[0].vector == b"vec"
    assert calls == ["a.png"]

def test_scan_keeps_text_when_visual_model_fails(tmp_path):
    src = tmp_path / "src"
    picture(src / "a.png")

    def embed(path):
        raise RuntimeError("model broken")

    [found] = core.scan(src, lambda p: "t", tmp_path / "cache.db", embed=embed)
    assert (found.text, found.error, found.vector) == ("t", "", b"")


def test_scan_can_be_stopped(tmp_path):
    src = tmp_path / "src"
    for name in "abc":
        picture(src / f"{name}.png")
    done = []
    items = core.scan(
        src, lambda p: "t", tmp_path / "cache.db",
        progress=lambda n, total: done.append(n), should_stop=lambda: len(done) >= 1,
    )
    assert [i.path.name for i in items] == ["a.png"]


def test_plan_sort_lists_every_file_with_its_folder():
    items = [item("a", "1", pixels=9, text="klavye"), item("b", "1", pixels=1, text="klavye"), item("c", "2", phash=2**200 - 1)]
    planned = core.plan_sort(items, [("Keys", ["klavye"])])
    assert sorted((folder, i.path.name) for folder, i in planned) == [("Duplicates", "b"), ("Keys", "a"), ("No text", "c")]


def test_add_rule_from_a_search():
    raw = core.add_rule("Invoice: invoice\n", "black, t-shirt: new", visual=True)
    assert core.parse_rules(raw)[0] == ("black t-shirt new", ["@black t-shirt new"])
    assert core.add_rule(raw, "black t-shirt new", visual=True) == raw
    assert core.parse_rules(core.add_rule("", "k552", visual=False)) == [("k552", ["k552"])]
    assert core.add_rule("x: y\n", "   ", visual=False) == "x: y\n"

def test_every_word_of_a_search_must_appear_in_any_order():
    assert core.matches("klavye redragon", K552)
    assert core.matches("switch K552", K552)
    assert not core.matches("klavye logitech", K552)
    assert not core.matches("redragon k530", K552)


def test_highlight_marks_each_word():
    text = "Redragon K552 klavye"
    assert [text[a:b] for a, b in core.highlight_spans("klavye redragon", text)] == ["Redragon", "klavye"]


def test_sort_groups_by_name_date_and_size(tmp_path):
    old = picture(tmp_path / "b.png")
    new = picture(tmp_path / "a.png", size=(400, 300))
    os.utime(old, (1_000_000, 1_000_000))
    groups = [[item(old, "1")], [item(new, "2")]]
    names = lambda order: [g[0].path.name for g in core.sort_groups(groups, order)]
    assert names("name") == ["a.png", "b.png"]
    assert names("newest") == ["a.png", "b.png"]
    assert names("largest") == [p.name for p in sorted([old, new], key=lambda p: -p.stat().st_size)]


def test_export_csv_lists_text_and_neutralises_formulas(tmp_path):
    groups = [[item(tmp_path / "a.png", text="=HYPERLINK(1)\nışık"), item(tmp_path / "b.png")]]
    target = tmp_path / "list.csv"
    core.export_csv(target, groups, tmp_path, ("File", "Duplicates", "Text"))
    with target.open(encoding="utf-8-sig", newline="") as handle:
        assert list(csv.reader(handle)) == [["File", "Duplicates", "Text"], ["a.png", "b.png", "'=HYPERLINK(1)\nışık"]]

def test_copying_skips_files_removed_after_the_scan(tmp_path):
    src = tmp_path / "src"
    here = picture(src / "a.png")
    planned = [("Keys", item(here)), ("Keys", item(src / "gone.png", "2"))]
    out, missing = core.copy_planned(planned, src, "1")
    assert [p.name for p in (out / "Keys").iterdir()] == ["a.png"]
    assert [p.name for p in missing] == ["gone.png"]


def test_remaining_time():
    assert core.eta_seconds(10.0, 5, 20) == 30
    assert core.eta_seconds(10.0, 0, 20) is None
    assert core.eta_seconds(10.0, 20, 20) == 0

def vec(*values):
    return array.array("f", values).tobytes()


def test_similar_photos_are_ranked_without_the_target():
    groups = [[item("t", "1")], [item("far", "2")], [item("near", "3")], [item("none", "4")]]
    for group, vector in zip(groups, [vec(1, 0), vec(0, 1), vec(0.9, 0.1), b""]):
        group[0].vector = vector
    assert [g[0].path.name for g in core.similar(groups, groups[0])] == ["near", "far"]
    assert core.similar(groups, groups[3]) == []


def test_boxes_of_words_that_match_the_search():
    words = [("Redragon", (0, 0, 1, 1)), ("K552", (1, 0, 1, 1)), ("IŞIK", (2, 0, 1, 1))]
    assert core.matching_boxes("k552 ışık", words) == [(1, 0, 1, 1), (2, 0, 1, 1)]
    assert core.matching_boxes("  ", words) == []

def test_rules_saved_in_windows_encoding_are_still_read(tmp_path):
    target = tmp_path / "rules.txt"
    target.write_bytes("Fatura: ödeme, şifre".encode("cp1254"))
    assert core.read_rules(target) == "Fatura: ödeme, şifre"
    target.write_bytes("\ufeffFatura: ödeme".encode("utf-8"))
    assert core.read_rules(target) == "Fatura: ödeme"
    assert core.read_rules(tmp_path / "missing.txt") is None

def test_month_comes_from_the_camera_date_then_the_file_date(tmp_path):
    taken = tmp_path / "taken.jpg"
    exif = Image.Exif()
    exif[0x8769] = {36867: "2024:03:05 10:00:00"}
    Image.new("RGB", (8, 8)).save(taken, exif=exif)
    plain = picture(tmp_path / "plain.png")
    os.utime(plain, (1_700_000_000, 1_700_000_000))  # November 2023
    assert core.month_of(taken) == "2024-03"
    assert core.month_of(plain) == "2023-11"
    planned = core.plan_sort([item(plain, text="klavye")], [("Keys", ["klavye"])], by_month=True)
    assert [folder for folder, _item in planned] == ["Keys/2023-11"]


def test_damaged_cache_is_rebuilt(tmp_path):
    src = tmp_path / "src"
    picture(src / "a.png")
    db = tmp_path / "cache.db"
    db.write_bytes(b"this is not a database" * 100)
    [found] = core.scan(src, lambda p: "t", db)
    assert (found.text, found.error) == ("t", "")

def test_transparent_background_keeps_text_visible(tmp_path):
    for name, ink, background in (("dark.png", (0, 0, 0, 255), 255), ("light.png", (255, 255, 255, 255), 0)):
        img = Image.new("RGBA", (60, 40), (0, 0, 0, 0))
        ImageDraw.Draw(img).rectangle([20, 10, 30, 20], fill=ink)
        img.save(tmp_path / name)
        flat = core.open_rgb(tmp_path / name)
        assert flat.mode == "RGB"
        assert flat.getpixel((0, 0)) == (background,) * 3
        assert flat.getpixel((25, 15)) == ink[:3]


def scanned(folder):
    items = core.scan(folder, lambda path: "", folder.parent / "cache.db")
    return sorted(sorted(i.path.name for i in g) for g in core.group_duplicates(items))


def test_different_mostly_empty_pictures_are_not_duplicates(tmp_path):
    src = tmp_path / "src"
    src.mkdir()
    for name, size, box in (
        ("left.png", (1000, 600), (60, 60, 130, 130)),
        ("right.png", (1000, 600), (800, 420, 870, 490)),
        ("wide.png", (1200, 30), None),
        ("tall.png", (30, 1200), None),
    ):
        img = Image.new("RGB", size, "white")
        if box:
            ImageDraw.Draw(img).ellipse(box, fill=(40, 40, 40))
        img.save(src / name)
    Image.open(src / "left.png").resize((500, 300)).save(src / "left_small.jpg", quality=70)
    assert scanned(src) == [["left.png", "left_small.jpg"], ["right.png"], ["tall.png"], ["wide.png"]]

def test_saved_window_position_is_only_used_when_it_is_on_screen():
    assert core.on_screen("1180x820+100+50", 1920, 1080)
    assert core.on_screen("1180x820+-7+0", 1920, 1080)
    assert not core.on_screen("1180x820+2500+50", 1920, 1080)
    assert not core.on_screen("1180x820+-32000+-32000", 1920, 1080)
    assert not core.on_screen("junk", 1920, 1080)

def test_packaged_app_keeps_user_data_outside_its_own_folder(tmp_path, monkeypatch):
    assert core.data_dir() == Path(core.__file__).resolve().parent
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert core.data_dir() == tmp_path / "PhotoSorter"
    assert (tmp_path / "PhotoSorter").is_dir()


def test_packaged_app_finds_the_model_next_to_the_exe(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "data"))
    monkeypatch.setattr(sys, "executable", str(tmp_path / "app" / "PhotoSorter.exe"))
    assert core.model_dir() == tmp_path / "data" / "PhotoSorter" / "models" / "siglip2"
    (tmp_path / "app" / "models" / "siglip2").mkdir(parents=True)
    assert core.model_dir() == tmp_path / "app" / "models" / "siglip2"