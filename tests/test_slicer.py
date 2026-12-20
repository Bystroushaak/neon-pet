"""Tests for the 3x2 chibi sprite-sheet slicer."""

from __future__ import annotations

from pathlib import Path

from PIL import Image
from PIL import ImageDraw

from neon_pet.slicer import POSE_NAMES
from neon_pet.slicer import slice_sprite_sheet


def test_slice_sprite_sheet_removes_white_bg_and_aligns_poses(tmp_path: Path) -> None:
    sheet_path = tmp_path / "sheet.png"
    sheet = Image.new("RGB", (300, 200), (255, 255, 255))
    draw = ImageDraw.Draw(sheet)

    colors = [
        (40, 40, 60),
        (50, 200, 200),
        (140, 60, 200),
        (60, 80, 100),
        (90, 50, 120),
        (30, 50, 70),
    ]
    idx = 0
    for row in range(2):
        for col in range(3):
            x0 = col * 100 + 25
            y0 = row * 100 + (20 if row == 0 else 35)
            draw.ellipse((x0, y0, x0 + 50, row * 100 + 85), fill=colors[idx])
            idx += 1
    sheet.save(sheet_path)

    out_dir = tmp_path / "out"
    saved = slice_sprite_sheet(sheet_path, out_dir, target_height=100)

    expected_names = [pose for row in POSE_NAMES for pose in row]
    assert [path.stem for path in saved] == expected_names

    sizes = set()
    for path in saved:
        img = Image.open(path)
        assert img.mode == "RGBA"
        sizes.add(img.size)
        assert img.getpixel((0, 0))[3] == 0
        assert img.getpixel((img.width // 2, img.height - 5))[3] == 255

    assert len(sizes) == 1
    assert next(iter(sizes))[1] == 100
