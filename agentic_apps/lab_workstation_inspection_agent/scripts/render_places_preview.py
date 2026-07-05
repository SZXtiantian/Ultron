#!/usr/bin/env python3
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Any

import yaml
from PIL import Image, ImageDraw, ImageFont


APP_DIR = Path(__file__).resolve().parents[1]
PACKAGE_PARENT = APP_DIR.parent
if str(PACKAGE_PARENT) not in sys.path:
    sys.path.insert(0, str(PACKAGE_PARENT))

from lab_workstation_inspection_agent.grid_planner import OccupancyGridPlanner  # noqa: E402


DEFAULT_MAP_YAML = APP_DIR / "maps" / "map_01_clean_v3.yaml"
DEFAULT_PLACES_YAML = APP_DIR / "maps" / "map_01_clean_v3_places.yaml"
DEFAULT_OUTPUT = APP_DIR / "maps" / "map_01_clean_v3_places_latest_preview.png"


def main() -> None:
    args = _parse_args()
    map_yaml = Path(args.map_yaml).expanduser().resolve()
    places_yaml = Path(args.places_yaml).expanduser().resolve()
    output = Path(args.output).expanduser().resolve()

    map_data = _read_yaml(map_yaml)
    places_data = _read_yaml(places_yaml)
    image_path = Path(str(map_data["image"]))
    if not image_path.is_absolute():
        image_path = map_yaml.parent / image_path

    image = Image.open(image_path).convert("RGB")
    planner = OccupancyGridPlanner.from_map_yaml(map_yaml, inflation_radius_m=float(args.inflation_radius_m))

    if args.show_inflation:
        _draw_inflation(image, planner)

    scale = max(1, int(args.scale))
    if scale != 1:
        image = image.resize((image.width * scale, image.height * scale), _nearest_resample())

    draw = ImageDraw.Draw(image)
    font = _font(size=12)
    places = dict(places_data.get("places") or {})
    placed_label_boxes: list[tuple[int, int, int, int]] = []
    for name, place in places.items():
        pose_px = _pose_pixel(place, planner)
        yaml_px = _yaml_pixel(place)
        marker_px = yaml_px if args.source == "pixel" and yaml_px is not None else pose_px
        if marker_px is None:
            continue
        marker_px = _scale_pixel(marker_px, scale)
        color = _color_for_place(place)
        _draw_place(draw, marker_px, name, color, font, placed_label_boxes, image.size)
        if yaml_px is not None and pose_px is not None and yaml_px != pose_px:
            _draw_pixel_mismatch(draw, _scale_pixel(yaml_px, scale))

    output.parent.mkdir(parents=True, exist_ok=True)
    image.save(output)
    print(str(output))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render lab workstation place markers on the SLAM map.")
    parser.add_argument("--map-yaml", default=str(DEFAULT_MAP_YAML))
    parser.add_argument("--places-yaml", default=str(DEFAULT_PLACES_YAML))
    parser.add_argument("--output", default=str(DEFAULT_OUTPUT))
    parser.add_argument("--source", choices=["pose", "pixel"], default="pose")
    parser.add_argument("--scale", type=int, default=4)
    parser.add_argument("--show-inflation", action="store_true")
    parser.add_argument("--inflation-radius-m", type=float, default=0.2)
    return parser.parse_args()


def _read_yaml(path: Path) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def _pose_pixel(place: dict[str, Any], planner: OccupancyGridPlanner) -> tuple[int, int] | None:
    pose = dict(place.get("pose") or {})
    if "x" not in pose or "y" not in pose:
        return None
    px = int(round((float(pose["x"]) - planner.origin[0]) / planner.resolution))
    py_from_bottom = int(round((float(pose["y"]) - planner.origin[1]) / planner.resolution))
    py = planner.height - 1 - py_from_bottom
    return px, py


def _yaml_pixel(place: dict[str, Any]) -> tuple[int, int] | None:
    pixel = dict(place.get("pixel") or {})
    if "x" not in pixel or "y" not in pixel:
        return None
    return int(pixel["x"]), int(pixel["y"])


def _scale_pixel(pixel: tuple[int, int], scale: int) -> tuple[int, int]:
    return int(pixel[0] * scale), int(pixel[1] * scale)


def _draw_inflation(image: Image.Image, planner: OccupancyGridPlanner) -> None:
    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    overlay_pixels = overlay.load()
    inflation_cells = planner.free_cells - planner.traversable_cells
    for x, y in inflation_cells:
        overlay_pixels[x, y] = (255, 220, 0, 115)
    image.alpha_composite(overlay) if image.mode == "RGBA" else image.paste(Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB"))


def _draw_place(
    draw: ImageDraw.ImageDraw,
    pixel: tuple[int, int],
    name: str,
    color: tuple[int, int, int],
    font: ImageFont.ImageFont,
    placed_label_boxes: list[tuple[int, int, int, int]],
    image_size: tuple[int, int],
) -> None:
    x, y = pixel
    radius = 4
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color, outline=(0, 0, 0), width=1)
    draw.line((x - 7, y, x + 7, y), fill=(0, 0, 0), width=1)
    draw.line((x, y - 7, x, y + 7), fill=(0, 0, 0), width=1)
    label_pos, bbox = _label_position(draw, pixel, name, font, placed_label_boxes, image_size)
    draw.rectangle(bbox, fill=(255, 255, 255))
    draw.text(label_pos, name, fill=(0, 0, 0), font=font)
    placed_label_boxes.append(bbox)


def _label_position(
    draw: ImageDraw.ImageDraw,
    pixel: tuple[int, int],
    name: str,
    font: ImageFont.ImageFont,
    placed_label_boxes: list[tuple[int, int, int, int]],
    image_size: tuple[int, int],
) -> tuple[tuple[int, int], tuple[int, int, int, int]]:
    x, y = pixel
    text_bbox = draw.textbbox((0, 0), name, font=font)
    text_w = text_bbox[2] - text_bbox[0]
    text_h = text_bbox[3] - text_bbox[1]
    candidates = [
        (x + 8, y - text_h - 6),
        (x + 8, y + 8),
        (x - text_w - 8, y - text_h - 6),
        (x - text_w - 8, y + 8),
        (x - text_w // 2, y - text_h - 22),
        (x - text_w // 2, y + 22),
        (x + 20, y - text_h // 2),
        (x - text_w - 20, y - text_h // 2),
    ]
    scored: list[tuple[int, int, tuple[int, int], tuple[int, int, int, int]]] = []
    for label_pos in candidates:
        bbox = _padded_text_bbox(draw, label_pos, name, font)
        overflow = _bbox_overflow(bbox, image_size)
        overlap = sum(_overlap_area(bbox, placed) for placed in placed_label_boxes)
        scored.append((overflow, overlap, label_pos, bbox))
        if overflow == 0 and overlap == 0:
            return label_pos, bbox
    _overflow, _overlap, label_pos, bbox = min(scored, key=lambda item: (item[0], item[1]))
    return label_pos, bbox


def _padded_text_bbox(
    draw: ImageDraw.ImageDraw,
    label_pos: tuple[int, int],
    name: str,
    font: ImageFont.ImageFont,
) -> tuple[int, int, int, int]:
    bbox = draw.textbbox(label_pos, name, font=font)
    return bbox[0] - 2, bbox[1] - 1, bbox[2] + 2, bbox[3] + 1


def _bbox_overflow(bbox: tuple[int, int, int, int], image_size: tuple[int, int]) -> int:
    width, height = image_size
    left = max(0, -bbox[0])
    top = max(0, -bbox[1])
    right = max(0, bbox[2] - width)
    bottom = max(0, bbox[3] - height)
    return left + top + right + bottom


def _overlap_area(a: tuple[int, int, int, int], b: tuple[int, int, int, int]) -> int:
    x1 = max(a[0], b[0])
    y1 = max(a[1], b[1])
    x2 = min(a[2], b[2])
    y2 = min(a[3], b[3])
    if x2 <= x1 or y2 <= y1:
        return 0
    return (x2 - x1) * (y2 - y1)


def _draw_pixel_mismatch(draw: ImageDraw.ImageDraw, pixel: tuple[int, int]) -> None:
    x, y = pixel
    draw.line((x - 5, y - 5, x + 5, y + 5), fill=(0, 120, 255), width=1)
    draw.line((x - 5, y + 5, x + 5, y - 5), fill=(0, 120, 255), width=1)


def _color_for_place(place: dict[str, Any]) -> tuple[int, int, int]:
    place_type = str(place.get("type") or "")
    if place_type == "garage":
        return (255, 150, 0)
    if place_type == "entrance":
        return (40, 120, 255)
    if place_type == "workstation_patrol":
        return (255, 70, 70)
    return (60, 180, 75)


def _font(size: int) -> ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _nearest_resample() -> int:
    resampling = getattr(Image, "Resampling", None)
    if resampling is not None:
        return int(resampling.NEAREST)
    return int(Image.NEAREST)


if __name__ == "__main__":
    main()
