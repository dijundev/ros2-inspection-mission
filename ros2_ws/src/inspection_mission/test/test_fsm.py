"""终态机：合法转移走得通，非法转移必须炸。"""

import pytest

from inspection_mission.fsm import (
    TERMINAL,
    TRANSITIONS,
    IllegalTransition,
    MissionFSM,
    State,
)


def test_happy_path():
    fsm = MissionFSM("M-1")
    fsm.start()
    fsm.step_done()
    fsm.succeed()
    assert fsm.state is State.SUCCEEDED
    assert fsm.is_terminal


def test_illegal_transition_raises():
    fsm = MissionFSM()
    with pytest.raises(IllegalTransition):
        fsm.succeed()          # IDLE 不能直接成功


def test_terminal_states_have_no_outgoing_edges():
    for st in TERMINAL:
        assert TRANSITIONS[st] == frozenset()


def test_terminal_is_absorbing():
    fsm = MissionFSM()
    fsm.start()
    fsm.abort("estop")
    assert fsm.state is State.ABORTED
    with pytest.raises(IllegalTransition):
        fsm.succeed()
    with pytest.raises(IllegalTransition):
        fsm.step_done()
    assert fsm.state is State.ABORTED


def test_abort_requires_reason():
    fsm = MissionFSM()
    fsm.start()
    with pytest.raises(IllegalTransition):
        fsm.to(State.ABORTED, "")
    assert fsm.state is State.RUNNING


def test_reject_from_idle():
    fsm = MissionFSM()
    fsm.reject("plan failed validation")
    assert fsm.state is State.REJECTED
    assert "validation" in fsm.reason


def test_cancel_request_does_not_jump_to_terminal():
    fsm = MissionFSM()
    fsm.start()
    fsm.request_cancel()
    # 只是打标记，等当前 step 停稳再落 CANCELED
    assert fsm.state is State.RUNNING
    assert fsm.cancel_requested
    fsm.cancel()
    assert fsm.state is State.CANCELED


def test_cancel_from_idle_is_terminal():
    fsm = MissionFSM()
    fsm.request_cancel()
    assert fsm.state is State.CANCELED


def test_cancel_after_terminal_is_noop():
    fsm = MissionFSM()
    fsm.start()
    fsm.succeed()
    assert fsm.request_cancel() is State.SUCCEEDED
    assert fsm.state is State.SUCCEEDED


def test_charge_pause_and_resume():
    fsm = MissionFSM()
    fsm.start()
    fsm.pause_for_charge("battery 18%")
    assert fsm.state is State.PAUSED_FOR_CHARGE
    fsm.resume("battery 82%")
    assert fsm.state is State.RESUMED
    fsm.step_done()
    assert fsm.state is State.RUNNING
    fsm.succeed()
    assert fsm.state is State.SUCCEEDED


def test_resume_without_pause_is_illegal():
    fsm = MissionFSM()
    fsm.start()
    with pytest.raises(IllegalTransition):
        fsm.resume()


def test_history_is_recorded_in_order():
    fsm = MissionFSM()
    fsm.start()
    fsm.pause_for_charge("low")
    fsm.resume("ok")
    fsm.cancel("operator")
    names = [f"{tr.src.name}->{tr.dst.name}" for tr in fsm.history]
    assert names == [
        "IDLE->RUNNING",
        "RUNNING->PAUSED_FOR_CHARGE",
        "PAUSED_FOR_CHARGE->RESUMED",
        "RESUMED->CANCELED",
    ]
    assert len(list(fsm.trace())) == 4


def test_reset_recovers_from_terminal():
    fsm = MissionFSM()
    fsm.start()
    fsm.abort("boom")
    fsm.reset()
    assert fsm.state is State.IDLE
    assert fsm.history == ()


def test_reset_rejected_while_running():
    fsm = MissionFSM()
    fsm.start()
    with pytest.raises(IllegalTransition):
        fsm.reset()


def test_can_query():
    fsm = MissionFSM()
    assert fsm.can(State.RUNNING)
    assert not fsm.can(State.SUCCEEDED)
