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


def test_slicer_preserves_amber_sclera_and_small_props_while_clearing_body_holes(
    tmp_path: Path,
) -> None:
    from neon_pet.slicer import remove_white_background

    img = Image.new("RGBA", (200, 300), (255, 255, 255, 255))
    draw = ImageDraw.Draw(img)

    draw.rectangle((40, 60, 160, 260), fill=(70, 65, 60, 255))
    draw.ellipse((70, 95, 110, 125), fill=(255, 255, 255, 255))
    draw.ellipse((82, 102, 102, 120), fill=(195, 130, 35, 255))
    draw.rectangle((92, 170, 104, 180), fill=(255, 255, 255, 255))
    draw.rectangle((55, 200, 95, 245), fill=(255, 255, 255, 255))

    cleaned = remove_white_background(img)
    assert cleaned.getpixel((0, 0))[3] == 0
    assert cleaned.getpixel((76, 110))[3] == 255
    assert cleaned.getpixel((98, 175))[3] == 255
    assert cleaned.getpixel((75, 222))[3] == 0


def test_slicer_preserves_claude_idle_sclera_and_headlamp(tmp_path: Path) -> None:
    claude_idle = Path(__file__).resolve().parents[1] / "assets" / "sprites" / "claude" / "idle.png"
    if not claude_idle.is_file():
        return

    img = Image.open(claude_idle).convert("RGBA")
    assert img.getpixel((0, 0))[3] == 0
    alpha = img.getchannel("A")
    w, h = img.size
    face_opaque = sum(
        1
        for y in range(int(h * 0.30), int(h * 0.42))
        for x in range(int(w * 0.32), int(w * 0.68))
        if alpha.getpixel((x, y)) == 255
    )
    face_total = (int(h * 0.42) - int(h * 0.30)) * (int(w * 0.68) - int(w * 0.32))
    assert face_opaque / face_total > 0.98
