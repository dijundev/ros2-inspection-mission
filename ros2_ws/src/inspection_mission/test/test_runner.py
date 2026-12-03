"""端到端：计划 → 导航 → 动作 → 日志 → 状态机。

这些用例就是「真机上最难复现的那几条路径」：导航失败重试、动作失败跳过、
整单中止、执行中被取消、低电量中断续航、断电后断点续跑。
"""

from __future__ import annotations

import json

import pytest

from inspection_mission.battery import BatteryGuard
from inspection_mission.fsm import State
from inspection_mission.journal import Journal
from inspection_mission.plan import PointsTable, parse, validate
from inspection_mission.runner import ActionResult, MissionRunner, RunConfig
from inspection_mission.sim import (
    SimActionExecutor,
    SimBattery,
    SimNavigator,
    ascii_map_with_points,
    plan_json_for,
)


def build_table(points):
    return PointsTable.from_dict(
        {
            "points": {
                pid: {"x": p.x, "y": p.y, "yaw": p.yaw, "name": p.name} for pid, p in points.items()
            }
        }
    )


@pytest.fixture()
def world():
    grid, points = ascii_map_with_points()
    table = build_table(points)
    fp = grid.fingerprint()
    ok, errors, normalized = validate(plan_json_for(points, fp), table, fp)
    assert ok, errors
    return grid, points, table, parse(normalized)


def make_runner(tmp_path, world, *, nav=None, execu=None, cfg=None, **kw):
    grid, points, table, plan = world
    nav = nav or SimNavigator(grid=grid, speed=1.0, start=(1, 1))
    execu = execu or SimActionExecutor()
    journal = Journal(tmp_path, plan.mission_id)
    return MissionRunner(
        plan,
        table,
        nav,
        execu,
        journal,
        config=cfg or RunConfig(),
        **kw,
    )


# ---------------- 顺利跑完 ----------------


def test_happy_path_completes_all_steps(tmp_path, world):
    grid, points, table, plan = world
    nav = SimNavigator(grid=grid, speed=1.0, start=(1, 1))
    execu = SimActionExecutor()
    runner = make_runner(tmp_path, world, nav=nav, execu=execu)
    report = runner.run()

    assert report.state is State.SUCCEEDED
    assert report.completed == 4
    assert report.skipped == 0
    assert [c["point_id"] for c in report.step_log] == ["P01", "P02", "P03", "P04"]
    assert nav.trips == 4
    assert len(execu.executed) == 4
    assert nav.total_distance > 0


def test_journal_records_every_step(tmp_path, world):
    runner = make_runner(tmp_path, world)
    runner.run()
    recs = runner.journal.load()
    events = [r.event for r in recs]
    assert events[0] == "mission_started"
    assert events.count("step_started") == 4
    assert events.count("step_succeeded") == 4
    assert events[-2] == "mission_finished"
    assert events[-1] == "checkpoint"
    for rec in recs:
        if rec.event == "step_succeeded":
            assert "distance" in rec.data
            assert "nav_elapsed" in rec.data


# ---------------- 导航失败 ----------------


def test_nav_failure_is_retried_then_succeeds(tmp_path, world):
    grid, *_ = world
    nav = SimNavigator(grid=grid, speed=1.0, start=(1, 1), fail_points={"P02"}, fail_times=1)
    runner = make_runner(tmp_path, world, nav=nav)
    report = runner.run()

    assert report.state is State.SUCCEEDED
    assert report.completed == 4
    p02 = next(c for c in report.step_log if c["point_id"] == "P02")
    assert p02["attempts"] == 2
    assert runner.journal.events("nav_failed")


def test_nav_failure_persistent_skips_step(tmp_path, world):
    grid, *_ = world
    nav = SimNavigator(grid=grid, speed=1.0, start=(1, 1), fail_points={"P03"}, fail_times=99)
    runner = make_runner(tmp_path, world, nav=nav, cfg=RunConfig(max_step_retries=1))
    report = runner.run()

    assert report.state is State.SUCCEEDED
    assert report.completed == 3
    assert report.skipped == 1
    assert runner.journal.events("step_skipped")[0].data["step_index"] == 2


def test_stop_on_step_failure_aborts_mission(tmp_path, world):
    grid, *_ = world
    nav = SimNavigator(grid=grid, speed=1.0, start=(1, 1), fail_points={"P02"}, fail_times=99)
    cfg = RunConfig(max_step_retries=0, stop_on_step_failure=True)
    runner = make_runner(tmp_path, world, nav=nav, cfg=cfg)
    report = runner.run()

    assert report.state is State.ABORTED
    assert report.completed == 1
    assert report.stopped_at_index == 1
    assert "step 1 failed" in report.reason


# ---------------- 动作失败 ----------------


def test_action_failure_skips_only_that_step(tmp_path, world):
    execu = SimActionExecutor(fail_actions={"read_gauge"})
    runner = make_runner(tmp_path, world, execu=execu)
    report = runner.run()

    assert report.state is State.SUCCEEDED
    assert report.completed == 3
    assert report.skipped == 1
    assert [p for p, a in execu.executed] == ["P01", "P02", "P04"]


def test_point_specific_failure(tmp_path, world):
    execu = SimActionExecutor(fail_pairs={("P04", "inspect_meter")})
    runner = make_runner(tmp_path, world, execu=execu, cfg=RunConfig(max_step_retries=0, stop_on_step_failure=True))
    report = runner.run()
    assert report.state is State.ABORTED
    assert report.stopped_at_index == 3


# ---------------- 取消 ----------------


class CancelingExecutor:
    """执行第一个动作前主动请求取消，模拟人工急停。"""

    def __init__(self, runner_ref):
        self.ref = runner_ref
        self.calls = 0

    def execute(self, step, *, cancel):
        self.calls += 1
        runner = self.ref()
        runner.request_cancel()
        return ActionResult(ok=False, message="canceled by operator")


def test_cancel_during_action(tmp_path, world):
    holder = {}
    execu = CancelingExecutor(lambda: holder["runner"])
    runner = make_runner(tmp_path, world, execu=execu)
    holder["runner"] = runner
    report = runner.run()

    assert report.state is State.CANCELED
    assert report.completed == 0
    assert runner.journal.events("step_canceled")
    assert report.reason.startswith("canceled")


def test_cancel_before_first_step(tmp_path, world):
    runner = make_runner(tmp_path, world)
    runner.request_cancel()
    report = runner.run()
    assert report.state is State.CANCELED
    assert report.completed == 0


# ---------------- 低电量回充 ----------------


def test_low_battery_docks_charges_and_resumes(tmp_path, world):
    battery = SimBattery(percent=24.0)
    guard = BatteryGuard(low_percent=25, resume_percent=80, require_consecutive=1)
    runner = make_runner(
        tmp_path,
        world,
        guard=guard,
        battery_provider=battery.poll,
        dock=battery.dock,
        cfg=RunConfig(charge_poll_steps=50),
    )
    report = runner.run()

    assert report.state is State.SUCCEEDED
    assert report.charge_events == 1
    assert report.completed == 4
    events = [r.event for r in runner.journal.load()]
    assert "charge_triggered" in events
    assert "dock_attempt" in events
    assert "charge_finished" in events
    assert guard.resumes == 1


def test_charge_timeout_aborts(tmp_path, world):
    guard = BatteryGuard(low_percent=25, resume_percent=80, require_consecutive=1)
    runner = make_runner(
        tmp_path,
        world,
        guard=guard,
        battery_provider=lambda: 18.0,       # 永远充不上
        dock=lambda: False,
        cfg=RunConfig(charge_poll_steps=5),
    )
    report = runner.run()

    assert report.state is State.ABORTED
    assert "charging timeout" in report.reason
    assert report.completed == 0


# ---------------- 断点续跑 ----------------


def test_resume_after_crash_skips_completed_prefix(tmp_path, world):
    grid, points, table, plan = world
    journal = Journal(tmp_path, plan.mission_id)
    # 模拟「跑到第 2 步时进程被 kill」：前两步已落盘，其余没有
    journal.append("mission_started", total=4)
    journal.append("step_succeeded", step_index=0, point_id="P01")
    journal.append("step_succeeded", step_index=1, point_id="P02")

    idx = journal.resume_index(len(plan))
    assert idx == 2

    nav = SimNavigator(grid=grid, speed=1.0, start=(1, 1))
    execu = SimActionExecutor()
    runner = MissionRunner(plan, table, nav, execu, journal)
    report = runner.run(start_index=idx)

    assert report.state is State.SUCCEEDED
    assert report.completed == 2
    assert [p for p, _ in execu.executed] == ["P03", "P04"]
    assert journal.completed_steps() == {0, 1, 2, 3}
    assert journal.resume_index(len(plan)) == 4


def test_report_is_json_serializable(tmp_path, world):
    runner = make_runner(tmp_path, world)
    report = runner.run()
    blob = json.dumps(report.to_dict(), ensure_ascii=False)
    assert '"state": "SUCCEEDED"' in blob
