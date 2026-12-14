"""Reads the text in a picture with the OCR engine built into Windows."""
import asyncio
from pathlib import Path

from PIL import Image
from winrt.windows.globalization import Language
from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
from winrt.windows.media.ocr import OcrEngine
from winrt.windows.storage.streams import DataWriter

from core import open_rgb


def _engine():
    engine = OcrEngine.try_create_from_language(Language("tr")) or OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        raise RuntimeError("Windows OCR engine not found. Add an OCR language in Windows language settings.")
    return engine


async def _recognize(bitmap):
    return await _engine().recognize_async(bitmap)


def _recognize_file(path: Path):
    """OCR result of the picture, and the size of the bitmap it was read from."""
    img = open_rgb(path).convert("RGBA")
    longest = max(img.size)
    # Small text in small pictures reads better when enlarged.
    target = min(longest * 2 if longest < 1600 else longest, OcrEngine.max_image_dimension)
    if target != longest:
        scale = target / longest
        size = (max(1, int(img.width * scale)), max(1, int(img.height * scale)))
        img = img.resize(size, Image.Resampling.LANCZOS)
    writer = DataWriter()
    writer.write_bytes(img.tobytes())
    bitmap = SoftwareBitmap.create_copy_from_buffer(
        writer.detach_buffer(), BitmapPixelFormat.RGBA8, img.width, img.height
    )
    return asyncio.run(_recognize(bitmap)), img.width, img.height


def read_text(path: Path) -> str:
    result, _width, _height = _recognize_file(path)
    return "\n".join(line.text for line in result.lines)


def read_words(path: Path) -> list[tuple[str, tuple]]:
    """(word, (left, top, width, height)) with positions as fractions of the picture."""
    result, width, height = _recognize_file(path)
    words = []
    for line in result.lines:
        for word in line.words:
            box = word.bounding_rect
            words.append((word.text, (box.x / width, box.y / height, box.width / width, box.height / height)))
    return words