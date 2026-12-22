"""Report image whitespace trimming."""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from PIL import Image, ImageDraw
from cfdautopipe.image_ops import crop_whitespace


def test_crop_reduces_white_margin():
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "pressure.png"
        im = Image.new("RGB", (400, 240), "white")
        d = ImageDraw.Draw(im)
        d.rectangle((80, 50, 310, 180), fill=(20, 60, 120))
        im.save(src)
        out = crop_whitespace(src, padding=5)
        assert out is not None and out.is_file()
        assert Image.open(out).size[0] < 400
        assert Image.open(out).size[1] < 240


def test_blank_image_is_unchanged():
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / "blank.png"
        Image.new("RGB", (100, 80), "white").save(src)
        assert crop_whitespace(src) is None


if __name__ == "__main__":
    test_crop_reduces_white_margin()
    test_blank_image_is_unchanged()
    print("all image-ops checks passed (2)")
