#!/usr/bin/env python3
"""打印一张 ASCII 栅格地图的指纹。

指纹是"计划能不能在这张地图上执行"的唯一凭据：地图换了（改了墙、改了尺寸、
重新建图），指纹就变，附着旧地图的计划会被整单拒绝。这样做的原因很直接——
按过期地图跑出来的导航结果不是"差一点"，而是直接撞墙。

用法：
    python tools/fingerprint.py ros2_ws/src/inspection_bringup/config/fake_map.txt
    python tools/fingerprint.py --check sha256:ad003eb6...  map.txt
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ros2_ws" / "src" / "inspection_mission"))

from inspection_mission.grid import Grid  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="ASCII 栅格地图指纹工具")
    ap.add_argument("map_file", type=Path, help="ASCII 地图文件，# 为障碍物")
    ap.add_argument("--check", metavar="FINGERPRINT", help="与给定指纹比较，不一致返回 1")
    ap.add_argument(
        "--check-plan",
        metavar="PLAN",
        type=Path,
        help="与计划文件里记录的 map_fingerprint 比较（CI 用来防地图换了计划没更新）",
    )
    ap.add_argument("--render", action="store_true", help="顺带把地图打印出来")
    args = ap.parse_args(argv)

    grid = Grid.from_ascii(args.map_file.read_text(encoding="utf-8"))
    fp = grid.fingerprint()
    print(f"size: {grid.width}x{grid.height}")
    print(f"free: {sum(1 for _ in grid.free_cells())} cells")
    print(f"fingerprint: {fp}")

    if args.render:
        print(grid.render())

    expected = args.check.strip() if args.check else None
    if args.check_plan is not None:
        plan = json.loads(args.check_plan.read_text(encoding="utf-8-sig"))
        expected = str(plan.get("map_fingerprint", "")).strip()

    if expected is not None:
        if expected != fp:
            print(f"MISMATCH: expected {expected}", file=sys.stderr)
            return 1
        print("OK: fingerprint matches")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
