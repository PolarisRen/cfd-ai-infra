"""Small image post-processing helpers for report figures (no Fluent)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional


def crop_whitespace(image_path, out_path=None, padding: int = 10) -> Optional[Path]:
    """Trim near-white margins from a figure; return the cropped file or None.

    The original is never modified. A blank image or a missing Pillow install
    returns ``None`` so report generation falls back to the source picture.
    """
    try:
        from PIL import Image, ImageChops
    except Exception:  # noqa: BLE001
        return None
    src = Path(str(image_path))
    if not src.is_file():
        return None
    try:
        im = Image.open(src).convert("RGB")
        bg = Image.new("RGB", im.size, (255, 255, 255))
        diff = ImageChops.difference(im, bg)
        bbox = diff.getbbox()
        if not bbox:
            return None
        pad = max(0, int(padding))
        box = (max(0, bbox[0] - pad), max(0, bbox[1] - pad),
               min(im.width, bbox[2] + pad), min(im.height, bbox[3] + pad))
        if box == (0, 0, im.width, im.height):
            return None
        out = Path(str(out_path)) if out_path else src.with_name(
            src.stem + "_cropped" + src.suffix)
        im.crop(box).save(out)
        return out
    except Exception:  # noqa: BLE001
        return None
