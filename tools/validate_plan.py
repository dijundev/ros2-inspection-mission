#!/usr/bin/env python3
"""离线跑一遍三道校验：结构 / 点位白名单 / 地图指纹。

不依赖 ROS，不需要起任何节点——所以在 CI 里就能拦住"计划写错"这一类问题，
不必等上机才发现。退出码 0 通过，1 被拒（原因逐条打到 stderr）。

用法：
    python tools/validate_plan.py examples/mission_plan.json \
        --points ros2_ws/src/inspection_mission/config/points.json \
        --map ros2_ws/src/inspection_bringup/config/fake_map.txt
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ros2_ws" / "src" / "inspection_mission"))

from inspection_mission.grid import Grid  # noqa: E402
from inspection_mission.plan import PointsTable, validate  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="巡检计划三道校验（离线）")
    ap.add_argument("plan", type=Path, nargs="?", help="计划 JSON（也可用 --plan 指定）")
    ap.add_argument("--plan", dest="plan_opt", type=Path, help="计划 JSON，与位置参数等价")
    ap.add_argument("--points", type=Path, required=True, help="点位表 JSON")
    ap.add_argument("--map", type=Path, required=True, help="ASCII 地图，用于算指纹")
    ap.add_argument("--print-normalized", action="store_true")
    args = ap.parse_args(argv)

    if args.plan is None:
        args.plan = args.plan_opt
    if args.plan is None:
        ap.error("必须给出计划文件（位置参数或 --plan）")

    table = PointsTable.from_dict(json.loads(args.points.read_text(encoding="utf-8")))
    fp = Grid.from_ascii(args.map.read_text(encoding="utf-8")).fingerprint()

    ok, errors, normalized = validate(args.plan.read_text(encoding="utf-8"), table, fp)
    if not ok:
        print(f"REJECTED  (map_fingerprint={fp})", file=sys.stderr)
        for e in errors:
            print(f"  - {e}", file=sys.stderr)
        return 1

    plan = json.loads(normalized)
    print(f"ACCEPTED  mission_id={plan['mission_id']}  steps={len(plan['steps'])}")
    if args.print_normalized:
        print(normalized)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
