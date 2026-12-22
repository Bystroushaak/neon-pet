"""Slice a 3x2 chibi sprite sheet on white background into transparent PNG poses."""

from __future__ import annotations

import sys
import argparse
from pathlib import Path
from collections import deque

import numpy as np
from PIL import Image

POSE_NAMES = (
    ("idle", "talking", "working"),
    ("thinking", "headpat", "sleepy"),
)
DANCE_POSE_NAMES = (
    ("dance_left", "dance_right"),
    ("dance_jump", "dance_cheer"),
)
SITTING_POSE_NAMES = (("sitting", "sitting_2"),)
SITTING_ACTION_NAMES = (
    ("sitting_talking", "sitting_working"),
    ("sitting_thinking", "sitting_headpat"),
)
RAVE_POSE_NAMES = (
    ("rave_1", "rave_2", "rave_3", "rave_4"),
    ("rave_5", "rave_6", "rave_7", "rave_8"),
)
RAVE_POSE_NAMES_2 = (
    ("rave_9", "rave_10", "rave_11", "rave_12"),
    ("rave_13", "rave_14", "rave_15", "rave_16"),
)
RAVE_POSE_NAMES_3 = (
    ("rave_17", "rave_18", "rave_19", "rave_20"),
    ("rave_21", "rave_22", "rave_23", "rave_24"),
)
PRESETS = {
    "base": POSE_NAMES,
    "dance": DANCE_POSE_NAMES,
    "rave": RAVE_POSE_NAMES,
    "rave_2": RAVE_POSE_NAMES_2,
    "rave_3": RAVE_POSE_NAMES_3,
    "sitting": SITTING_POSE_NAMES,
    "sitting_poses": SITTING_ACTION_NAMES,
}
DEFAULT_TARGET_HEIGHT = 280


def main(argv: list[str] | None = None) -> None:
    """Slice a source sprite sheet into aligned transparent PNGs."""
    parser = argparse.ArgumentParser(description="Slice a sprite sheet into pose PNGs.")
    parser.add_argument("sheet", type=Path, help="Input sprite sheet image.")
    parser.add_argument("output_dir", type=Path, help="Output directory for pose PNGs.")
    parser.add_argument(
        "--preset",
        choices=tuple(PRESETS),
        default="base",
        help="Grid layout preset (`base` 3x2 or `dance` 2x2).",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=DEFAULT_TARGET_HEIGHT,
        help="Target output canvas height in pixels.",
    )
    args = parser.parse_args(argv)

    saved = slice_sprite_sheet(
        args.sheet,
        args.output_dir,
        pose_grid=PRESETS[args.preset],
        target_height=args.height,
    )
    for path in saved:
        print(f"saved {path.name}")


def slice_sprite_sheet(
    sheet_path: Path,
    output_dir: Path,
    pose_grid: tuple[tuple[str, ...], ...] = POSE_NAMES,
    target_height: int = DEFAULT_TARGET_HEIGHT,
) -> list[Path]:
    """
    Split a grid sprite sheet on white background into baseline-aligned RGBA PNGs.

    Args:
        sheet_path: Source sprite sheet image path.
        output_dir: Destination directory for individual pose PNGs.
        pose_grid: 2D tuple of pose names matching rows and columns.
        target_height: Uniform output height in pixels.

    Returns:
        List of written PNG file paths.
    """
    output_dir.mkdir(parents=True, exist_ok=True)
    sheet = Image.open(sheet_path).convert("RGBA")
    width, height = sheet.size
    rows = len(pose_grid)
    cols = len(pose_grid[0])
    cell_w = width // cols
    cell_h = height // rows

    cropped: dict[str, Image.Image] = {}
    for row_idx, row in enumerate(pose_grid):
        for col_idx, pose in enumerate(row):
            box = (
                col_idx * cell_w,
                row_idx * cell_h,
                (col_idx + 1) * cell_w,
                (row_idx + 1) * cell_h,
            )
            cell = sheet.crop(box)
            rgba = remove_white_background(cell)
            cropped[pose] = trim_to_content(rgba)

    max_w = max(img.width for img in cropped.values())
    max_h = max(img.height for img in cropped.values())
    scale = target_height / max_h
    canvas_w = int(round(max_w * scale))
    canvas_h = target_height

    saved: list[Path] = []
    for pose, img in cropped.items():
        new_w = max(1, int(round(img.width * scale)))
        new_h = max(1, int(round(img.height * scale)))
        resized = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        canvas = Image.new("RGBA", (canvas_w, canvas_h), (0, 0, 0, 0))
        offset_x = (canvas_w - new_w) // 2
        offset_y = canvas_h - new_h
        canvas.paste(resized, (offset_x, offset_y), resized)
        out_path = output_dir / f"{pose}.png"
        canvas.save(out_path)
        saved.append(out_path)
    return saved


def slice_single_sprite(
    source_path: Path,
    output_path: Path,
    target_height: int = DEFAULT_TARGET_HEIGHT,
) -> Path:
    """
    Convert a single generated image on white background into a trimmed RGBA sprite PNG.

    Args:
        source_path: Input image path (PNG/JPEG).
        output_path: Destination PNG path.
        target_height: Target sprite height in pixels.

    Returns:
        Path to the saved transparent PNG.
    """
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.open(source_path).convert("RGBA")
    rgba = remove_white_background(img)
    trimmed = trim_to_content(rgba)

    scale = target_height / max(1, trimmed.height)
    new_w = max(1, int(round(trimmed.width * scale)))
    new_h = max(1, int(round(trimmed.height * scale)))
    resized = trimmed.resize((new_w, new_h), Image.Resampling.LANCZOS)
    resized.save(output_path)
    return output_path


def remove_white_background(image: Image.Image) -> Image.Image:
    """
    Flood-fill near-white background pixels from image borders and soften edge halos.

    Args:
        image: Single RGBA sprite cell on a white background.

    Returns:
        RGBA image with exterior white removed and anti-aliased edges cleaned.
    """
    arr = np.array(image, dtype=np.uint8)
    h, w, _ = arr.shape
    rgb = arr[:, :, :3].astype(np.int16)
    luminance = (rgb[:, :, 0] + rgb[:, :, 1] + rgb[:, :, 2]) // 3
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    is_bg_candidate = (luminance >= 232) & (chroma <= 24)

    visited = np.zeros((h, w), dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(w):
        for y in (0, h - 1):
            if is_bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                queue.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if is_bg_candidate[y, x] and not visited[y, x]:
                visited[y, x] = True
                queue.append((y, x))

    while queue:
        cy, cx = queue.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < h and 0 <= nx < w and not visited[ny, nx] and is_bg_candidate[ny, nx]:
                visited[ny, nx] = True
                queue.append((ny, nx))

    arr[visited, 3] = 0
    _remove_enclosed_white_pockets(arr)

    bg_mask = arr[:, :, 3] == 0
    padded = np.pad(bg_mask, 1, mode="constant", constant_values=True)
    touches_bg = (
        padded[:-2, 1:-1] | padded[2:, 1:-1] | padded[1:-1, :-2] | padded[1:-1, 2:]
    ) & (~bg_mask)
    soft_edge = touches_bg & (luminance >= 170) & (chroma <= 35)
    alpha_scale = np.clip((245 - luminance[soft_edge]) * 3, 0, 255).astype(np.uint8)
    arr[soft_edge, 3] = alpha_scale
    return Image.fromarray(arr, mode="RGBA")


def _remove_enclosed_white_pockets(arr: np.ndarray, min_pixels: int = 6) -> None:
    """
    Clear large interior neutral-white background pockets enclosed by lineart.

    Protects sclera (adjacent to any colored iris or mouth in the face band),
    small enclosed highlights/props (such as headlamp lenses or buttons), and
    cyan-bordered props (such as the glowing laptop).
    """
    h, w, _ = arr.shape
    rgb = arr[:, :, :3].astype(np.int16)
    alpha = arr[:, :, 3]
    luminance = (rgb[:, :, 0] + rgb[:, :, 1] + rgb[:, :, 2]) // 3
    chroma = rgb.max(axis=2) - rgb.min(axis=2)
    is_white = (alpha >= 200) & (luminance >= 238) & (chroma <= 18)

    is_cyan_detail = (
        (alpha >= 200) & ((rgb[:, :, 2] - rgb[:, :, 0]) >= 22) & ((rgb[:, :, 1] - rgb[:, :, 0]) >= 18)
    )
    is_pink_mouth = (
        (alpha >= 200) & ((rgb[:, :, 0] - rgb[:, :, 1]) >= 22) & ((rgb[:, :, 0] - rgb[:, :, 2]) >= 10)
    )
    is_colored_face_feature = (alpha >= 200) & (chroma >= 28) & (luminance < 225)
    min_body_hole_pixels = max(min_pixels, int(h * w * 0.004))

    seen = np.zeros((h, w), dtype=bool)
    ys, xs = np.nonzero(is_white)
    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if seen[start_y, start_x]:
            continue

        component: list[tuple[int, int]] = []
        queue: deque[tuple[int, int]] = deque([(start_y, start_x)])
        seen[start_y, start_x] = True
        while queue:
            cy, cx = queue.popleft()
            component.append((cy, cx))
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < h and 0 <= nx < w and not seen[ny, nx] and is_white[ny, nx]:
                    seen[ny, nx] = True
                    queue.append((ny, nx))

        if len(component) < min_pixels:
            continue

        avg_y = sum(cy for cy, _ in component) / len(component)
        avg_x = sum(cx for _, cx in component) / len(component)
        in_face_band = (h * 0.22 <= avg_y < h * 0.50) and (w * 0.24 <= avg_x <= w * 0.76)
        touches_protected = False
        if in_face_band:
            for cy, cx in component:
                y0 = max(0, cy - 3)
                y1 = min(h, cy + 4)
                x0 = max(0, cx - 3)
                x1 = min(w, cx + 4)
                if (
                    is_cyan_detail[y0:y1, x0:x1].any()
                    or is_pink_mouth[y0:y1, x0:x1].any()
                    or is_colored_face_feature[y0:y1, x0:x1].any()
                ):
                    touches_protected = True
                    break
        else:
            if len(component) < min_body_hole_pixels:
                touches_protected = True
            else:
                border_total = 0
                border_cyan = 0
                comp_set = set(component)
                for cy, cx in component:
                    for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                        if 0 <= ny < h and 0 <= nx < w and (ny, nx) not in comp_set:
                            border_total += 1
                            if is_cyan_detail[ny, nx]:
                                border_cyan += 1
                if border_total > 0 and border_cyan / border_total > 0.35:
                    touches_protected = True

        if not touches_protected:
            for cy, cx in component:
                arr[cy, cx, 3] = 0


def trim_to_content(image: Image.Image) -> Image.Image:
    """Crop transparent margins around the sprite."""
    bbox = image.getbbox()
    if bbox is None:
        return image
    return image.crop(bbox)


if __name__ == "__main__":
    try:
        main()
    except ValueError as err:
        print(err, file=sys.stderr)
        sys.exit(1)
