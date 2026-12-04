"""Keys and integrity checks for reusable actual-export PNGs."""

import hashlib
import json
from pathlib import Path


def key(*values):
    return hashlib.sha256(json.dumps(values, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def load(index):
    try:
        rows = json.loads(Path(index).read_text())["shots"]
        return {shot["file"]: shot for shot in rows if isinstance(shot.get("render_key"), str)}
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {}


def reuse(previous, relative_path, render_key, image):
    if not render_key or not (row := previous.get(relative_path)) or row["render_key"] != render_key:
        return None
    try:
        digest = hashlib.sha256(Path(image).read_bytes()).hexdigest()
    except OSError:
        return None
    return digest if row.get("image_sha256") == digest else None
