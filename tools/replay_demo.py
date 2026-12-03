#!/usr/bin/env python3
"""跑一次完整任务，产出可回放的 journal —— 不需要 ROS、不需要真车。

存在的理由：面试或复盘时最能说明问题的不是"我做过巡检调度"，而是一条事件流：
第 4 步因为电量低被打断 → 回充到 80% → 从第 4 步接着跑完。这条流用纯 Python
跑出来，格式和真机完全一致，可以直接丢给 web/ 回放。

    python tools/replay_demo.py --fresh
    python tools/replay_demo.py --fresh --initial-battery 45 --low-battery 40
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "ros2_ws" / "src" / "inspection_mission"))
POINTS_FILE = REPO / "ros2_ws" / "src" / "inspection_mission" / "config" / "points.json"

from inspection_mission.battery import BatteryGuard  # noqa: E402
from inspection_mission.grid import Grid  # noqa: E402
from inspection_mission.journal import Journal  # noqa: E402
from inspection_mission.plan import Point, PointsTable, parse  # noqa: E402
from inspection_mission.runner import MissionRunner, NavResult, RunConfig  # noqa: E402
from inspection_mission.sim import (  # noqa: E402
    SimActionExecutor,
    SimBattery,
    SimNavigator,
    ascii_map_with_points,
)


class BatteryAwareNavigator:
    """包一层 SimNavigator：导航成功就按实际里程扣电。

    为什么不在 runner 里扣：电量是**平台**的事（真机由 BMS 给），runner 只负责
    读一个数。把这个耦合留在仿真适配层，runner 才能对真机/仿真一视同仁。
    """

    def __init__(self, sim: SimNavigator, battery: SimBattery) -> None:
        self.sim = sim
        self.battery = battery

    def goto(self, target: Point, *, timeout: float, cancel: Callable[[], bool]) -> NavResult:
        result = self.sim.goto(target, timeout=timeout, cancel=cancel)
        if result.ok:
            self.battery.consume(meters=result.distance)
        return result


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=Path.home() / ".ros" / "inspection_runs")
    ap.add_argument("--mission-id", default="demo-nightly")
    ap.add_argument("--initial-battery", type=float, default=60.0)
    ap.add_argument("--low-battery", type=float, default=40.0, help="低于此值触发回充")
    ap.add_argument("--resume-battery", type=float, default=80.0)
    ap.add_argument("--drain-per-meter", type=float, default=2.0, help="米耗电百分比，调大便于观察打断")
    ap.add_argument("--fresh", action="store_true", help="先删同名旧 journal")
    ap.add_argument(
        "--inline",
        action="store_true",
        help="用内联的 7x5 演示地图（自包含，不读仓库资产）；默认读真实资产",
    )
    ap.add_argument(
        "--plan",
        type=Path,
        default=REPO / "ros2_ws" / "src" / "inspection_bringup" / "missions" / "demo_plan.json",
        help="计划 JSON，默认用 bringup 里那份 8 步 demo（与地图/点位同源）",
    )
    args = ap.parse_args(argv)

    if args.inline:
        grid, raw_points = ascii_map_with_points()
        table = PointsTable(raw_points.values())
        route = [
            ("P01", "visual_check", {}, 30),
            ("P02", "thermal_scan", {"roi": [0, 0, 320, 240]}, 60),
            ("P03", "read_gauge", {"gauge": "G1"}, 30),
            ("P04", "inspect_meter", {}, 45),
            ("P05", "visual_check", {}, 30),
            ("P01", "inspect_indicator", {"component": "cabinet-A1"}, 30),
        ]
        plan = parse(
            json.dumps(
                {
                    "mission_id": args.mission_id,
                    "map_fingerprint": grid.fingerprint(),
                    "steps": [
                        {"point_id": pid, "action": act, "params": prm, "timeout_sec": ts}
                        for pid, act, prm, ts in route
                    ],
                },
                ensure_ascii=False,
            )
        )
    else:
        # 读真实资产：地图只有一份（bringup/config/fake_map.txt），点位和计划都挂在它上面。
        # 这样 demo 出来的 journal 和仓库里的 demo_plan.json 对得上，演示页画出来的
        # 坐标也才对得上——否则网页上的点会落在墙里。
        bringup = REPO / "ros2_ws" / "src" / "inspection_bringup"
        grid = Grid.from_ascii((bringup / "config" / "fake_map.txt").read_text(encoding="utf-8"))
        raw_points = json.loads((POINTS_FILE).read_text(encoding="utf-8"))
        table = PointsTable.from_dict(raw_points)
        resolution = float(raw_points.get("resolution", 0.5))
        raw_plan = json.loads(args.plan.read_text(encoding="utf-8-sig"))
        raw_plan["mission_id"] = args.mission_id
        plan = parse(json.dumps(raw_plan, ensure_ascii=False))

    run_dir = args.out / args.mission_id
    if args.fresh and run_dir.exists():
        import shutil

        shutil.rmtree(run_dir)

    battery = SimBattery(percent=args.initial_battery, drain_per_meter=args.drain_per_meter)
    journal = Journal(args.out, args.mission_id)
    nav_res = 1.0 if args.inline else resolution

    runner = MissionRunner(
        plan,
        table,
        BatteryAwareNavigator(SimNavigator(grid, start=(1, 1), resolution=nav_res), battery),
        SimActionExecutor(),
        journal,
        guard=BatteryGuard(
            low_percent=args.low_battery, resume_percent=args.resume_battery
        ),
        battery_provider=battery.poll,
        dock=battery.dock,
        config=RunConfig(max_step_retries=1, stop_on_step_failure=False),
    )

    report = runner.run()
    journal.close()

    path = run_dir / "journal.jsonl"
    print(f"state        : {report.state.name}")
    print(f"completed    : {report.completed} / skipped: {report.skipped}")
    print(f"reason       : {report.reason or '-'}")
    print(f"battery_left : {battery.percent:.1f}%")
    print(f"journal      : {path}")
    print(f"events       : {sum(1 for _ in path.open(encoding='utf-8'))}")
    return 0 if report.state.name == "SUCCEEDED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
