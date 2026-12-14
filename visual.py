"""Matches pictures by what they show, using SigLIP 2. Everything runs on this computer."""
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np
import onnxruntime as ort
from PIL import Image
from tokenizers import Tokenizer

from core import model_dir, open_rgb

MODEL_DIR = model_dir()
FILES = ("vision_model_fp16.onnx", "text_model_fp16.onnx", "tokenizer.json")

_lock = threading.Lock()
_loaded: dict = {}


def available() -> bool:
    return all((MODEL_DIR / name).is_file() for name in FILES)


def _load(name: str):
    with _lock:
        if name not in _loaded:
            if name == "tokenizer":
                tokenizer = Tokenizer.from_file(str(MODEL_DIR / "tokenizer.json"))
                tokenizer.enable_truncation(64)
                _loaded[name] = tokenizer
            else:
                _loaded[name] = ort.InferenceSession(str(MODEL_DIR / name), providers=["CPUExecutionProvider"])
        return _loaded[name]


def _unit(vector: np.ndarray) -> np.ndarray:
    return (vector / np.linalg.norm(vector)).astype(np.float32)


def image_vector(path: Path) -> bytes:
    img = open_rgb(path).resize((224, 224), Image.Resampling.BILINEAR)
    pixels = np.asarray(img, np.float32).transpose(2, 0, 1)[None] / 127.5 - 1
    session = _load("vision_model_fp16.onnx")
    return _unit(session.run(["pooler_output"], {"pixel_values": pixels})[0][0]).tobytes()


@lru_cache(maxsize=256)
def text_vector(description: str) -> np.ndarray:
    lowered = description.strip().replace("İ", "i")
    ids = np.array([_load("tokenizer").encode(lowered.lower()).ids], np.int64)
    session = _load("text_model_fp16.onnx")
    return _unit(session.run(["pooler_output"], {"input_ids": ids})[0][0])


def score(vector: bytes, description: str) -> float:
    if not vector or not description.strip():
        return 0.0
    return float(np.frombuffer(vector, np.float32) @ text_vector(description))
