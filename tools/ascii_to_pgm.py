#!/usr/bin/env python3
"""把 ASCII 栅格图转成 map_server 能吃的 PGM + YAML。

为什么需要它：本仓库的仿真地图是以 ASCII 为准的唯一事实源（人和 AI 都能读、能
diff），但 Nav2 的 map_server 只认图像。于是用这个脚本单向生成，生成物提交进仓库
方便别人直接跑；改了 ASCII 就重跑一次，不要手改 PGM。

坐标约定：ASCII 的第一行对应地图的**最下面**一行（image 行序自上而下，
而世界 y 向上增大），这样 cell*resolution 得到的世界坐标与地图对齐。

    python tools/ascii_to_pgm.py ros2_ws/src/inspection_bringup/config/fake_map.txt \
        --out ros2_ws/src/inspection_bringup/maps --name demo_map --resolution 0.5
"""

from __future__ import annotations

import argparse
from pathlib import Path

OCCUPIED = 0
FREE = 254


def load_ascii(path: Path) -> list[str]:
    rows = [ln.rstrip("\n") for ln in path.read_text(encoding="utf-8").splitlines()]
    rows = [r for r in rows if r.strip("\r")]
    widths = {len(r) for r in rows}
    if len(widths) != 1:
        raise SystemExit(f"各行列宽不一致: {sorted(widths)}")
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("map_ascii", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--name", default="demo_map")
    ap.add_argument("--resolution", type=float, default=0.5)
    args = ap.parse_args(argv)

    rows = load_ascii(args.map_ascii)
    height, width = len(rows), len(rows[0])

    # PGM P5：魔数 / 宽 高 / 最大灰度 / 像素
    pixels = bytearray()
    for row in reversed(rows):                      # ASCII 首行 -> 图像末行
        for ch in row:
            pixels.append(OCCUPIED if ch == "#" else FREE)

    args.out.mkdir(parents=True, exist_ok=True)
    pgm = args.out / f"{args.name}.pgm"
    pgm.write_bytes(f"P5\n{width} {height}\n255\n".encode("ascii") + bytes(pixels))

    yaml_path = args.out / f"{args.name}.yaml"
    yaml_path.write_text(
        "\n".join(
            [
                f"image: {pgm.name}",
                f"resolution: {args.resolution}",
                "origin: [0.0, 0.0, 0.0]",
                "negate: 0",
                "occupied_thresh: 0.65",
                "free_thresh: 0.196",
                "",
            ]
        ),
        encoding="utf-8",
    )
    free = sum(1 for px in pixels if px == FREE)
    print(f"{pgm.name}: {width}x{height}, free={free}, resolution={args.resolution}")
    print(f"{yaml_path.name} written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
