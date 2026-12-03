"""低电量回充状态机：迟滞、连续确认、先停后动。"""

import pytest

from inspection_mission.battery import Action, BatteryGuard, ChargeState


def test_normal_battery_does_nothing():
    g = BatteryGuard()
    assert g.update(90) is Action.NONE
    assert g.state is ChargeState.NORMAL
    assert g.triggers == 0


def test_single_sample_is_not_enough():
    g = BatteryGuard(require_consecutive=2)
    assert g.update(20) is Action.NONE     # 第一次只进入 LOW，不动
    assert g.state is ChargeState.LOW
    assert g.update(20) is Action.STOP_AND_DOCK
    assert g.triggers == 1


def test_glitch_sample_does_not_trigger():
    g = BatteryGuard(require_consecutive=3)
    g.update(19)                            # 毛刺
    g.update(88)                            # 回来了
    assert g.triggers == 0
    assert g.state is ChargeState.NORMAL


def test_hysteresis_dead_zone():
    g = BatteryGuard(low_percent=25, resume_percent=80, require_consecutive=1)
    g.update(20)                            # 触发
    g.on_dock_started()
    g.on_dock_reached()
    # 60% 处在死区，既不该恢复，也不该再触发
    assert g.update(60, charging=True, docked=True) is Action.WAIT
    assert g.resumes == 0


def test_charge_cycle_resumes_once():
    g = BatteryGuard(low_percent=25, resume_percent=80, require_consecutive=1)
    assert g.update(24) is Action.STOP_AND_DOCK
    g.on_dock_started()
    assert g.update(40, docked=False) is Action.WAIT
    g.on_dock_reached(docked=True)
    assert g.update(50, charging=True, docked=True) is Action.WAIT
    assert g.update(81, charging=True, docked=True) is Action.RESUME
    assert g.resumes == 1
    # RESUME 只发一次，后续采样回到正常
    assert g.update(82, charging=True, docked=True) is Action.NONE
    assert g.state is ChargeState.NORMAL


def test_dock_failure_falls_back_to_low():
    g = BatteryGuard(require_consecutive=1)
    g.update(10)
    g.on_dock_started()
    g.on_dock_failed("apriltag not found")
    assert g.state is ChargeState.LOW
    assert g.needs_charge()


def test_dock_callbacks_are_order_checked():
    g = BatteryGuard()
    with pytest.raises(RuntimeError):
        g.on_dock_started()                 # 还没触发电量告警
    with pytest.raises(RuntimeError):
        g.on_dock_reached()


def test_out_of_range_percent_rejected():
    g = BatteryGuard()
    with pytest.raises(ValueError):
        g.update(101)
    with pytest.raises(ValueError):
        g.update(-1)


def test_invalid_thresholds_rejected():
    with pytest.raises(ValueError):
        BatteryGuard(low_percent=90, resume_percent=50)
    with pytest.raises(ValueError):
        BatteryGuard(low_percent=0)
    with pytest.raises(ValueError):
        BatteryGuard(require_consecutive=0)


def test_describe_and_reset():
    g = BatteryGuard(require_consecutive=1)
    g.update(10)
    assert "state=low" in g.describe()
    g.reset()
    assert g.state is ChargeState.NORMAL
    assert not g.needs_charge()
