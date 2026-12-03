"""计划校验：三道关（结构 / 点位白名单 / 地图指纹）。"""

import json

import pytest

from inspection_mission.plan import (
    ACTION_TYPES,
    Plan,
    PlanError,
    Point,
    PointsTable,
    parse,
    replan_from,
    validate,
)

FP = "sha256:deadbeefdeadbeefdeadbeefdeadbeef"

TABLE = PointsTable(
    [
        Point("P01", 1, 1, 0.0, "入口"),
        Point("P02", 3, 2, 1.57, "机柜"),
        Point("P03", 5, 4, 3.14, "仪表墙"),
    ]
)


def make_plan(**over):
    data = {
        "mission_id": "M-1",
        "map_fingerprint": FP,
        "steps": [
            {"point_id": "P01", "action": "visual_check", "params": {}, "timeout_sec": 30},
            {"point_id": "P02", "action": "thermal_scan", "params": {"roi": "cab"}, "timeout_sec": 60},
        ],
    }
    data.update(over)
    return data


def test_valid_plan_passes():
    ok, errors, normalized = validate(make_plan(), TABLE, FP)
    assert ok, errors
    assert errors == []
    norm = json.loads(normalized)
    assert norm["mission_id"] == "M-1"
    assert len(norm["steps"]) == 2


def test_normalized_json_is_canonical():
    ok1, _, n1 = validate(make_plan(), TABLE, FP)
    ok2, _, n2 = validate(make_plan(), TABLE, FP)
    assert ok1 and ok2
    assert n1 == n2
    # 键序稳定，便于做指纹/去重
    assert n1.index("map_fingerprint") < n1.index("steps")


def test_unknown_action_rejected():
    plan = make_plan()
    plan["steps"][0]["action"] = "open_door"
    ok, errors, normalized = validate(plan, TABLE, FP)
    assert not ok and normalized == ""
    assert any("unknown action type" in e for e in errors)


def test_missing_mission_id_rejected():
    plan = make_plan()
    del plan["mission_id"]
    ok, errors, _ = validate(plan, TABLE, FP)
    assert not ok
    assert any(e.startswith("mission_id") for e in errors)


def test_empty_steps_rejected():
    ok, errors, _ = validate(make_plan(steps=[]), TABLE, FP)
    assert not ok
    assert any("steps: required non-empty" in e for e in errors)


def test_bad_json_rejected():
    ok, errors, _ = validate("{not json", TABLE, FP)
    assert not ok
    assert "invalid_json" in errors[0]


def test_point_not_in_whitelist_rejected():
    plan = make_plan()
    plan["steps"][1]["point_id"] = "P99"
    ok, errors, _ = validate(plan, TABLE, FP)
    assert not ok
    assert any("not in points table" in e and "P99" in e for e in errors)


def test_map_fingerprint_mismatch_rejected():
    ok, errors, _ = validate(make_plan(), TABLE, "sha256:0000")
    assert not ok
    assert any("map_fingerprint: mismatch" in e for e in errors)


def test_all_structural_errors_collected_at_once():
    plan = make_plan()
    del plan["mission_id"]
    plan["steps"][0]["action"] = "fly"
    plan["steps"][1]["point_id"] = ""
    ok, errors, normalized = validate(plan, TABLE, FP)
    assert not ok and normalized == ""
    assert len(errors) >= 3


def test_semantic_errors_aggregate():
    plan = make_plan()
    plan["steps"][0]["point_id"] = "P404"
    plan["steps"][1]["point_id"] = "P405"
    ok, errors, _ = validate(plan, TABLE, "sha256:other")
    assert not ok
    # 1 条地图指纹 + 2 条点位白名单，一次全给，不做「报一个改一个」
    assert len(errors) == 3


def test_duplicate_consecutive_step_flagged():
    plan = make_plan(
        steps=[
            {"point_id": "P01", "action": "visual_check"},
            {"point_id": "P01", "action": "visual_check"},
        ]
    )
    ok, errors, _ = validate(plan, TABLE, FP)
    assert not ok
    assert any("duplicate of previous step" in e for e in errors)


def test_numeric_timeout_is_coerced_and_defaulted():
    plan = make_plan(
        steps=[
            {"point_id": "P01", "action": "visual_check", "timeout_sec": "45"},
            {"point_id": "P02", "action": "gas_sample"},
        ]
    )
    parsed = parse(plan)
    assert parsed.steps[0].timeout_sec == 45.0
    assert parsed.steps[1].timeout_sec == 30.0


def test_negative_timeout_rejected():
    plan = make_plan(steps=[{"point_id": "P01", "action": "visual_check", "timeout_sec": -5}])
    with pytest.raises(PlanError) as exc:
        parse(plan)
    assert any("must be > 0" in e for e in exc.value.errors)


def test_params_must_be_object():
    plan = make_plan(steps=[{"point_id": "P01", "action": "visual_check", "params": "roi=cab"}])
    with pytest.raises(PlanError):
        parse(plan)


def test_too_many_steps_rejected():
    steps = [{"point_id": "P01", "action": "visual_check"} for _ in range(201)]
    ok, errors, _ = validate(make_plan(steps=steps), TABLE, FP)
    assert not ok
    assert any("too many steps" in e for e in errors)


def test_replan_from_drops_completed_prefix():
    parsed = parse(make_plan())
    tail = replan_from(parsed, 1)
    assert len(tail) == 1
    assert tail.steps[0].point_id == "P02"
    assert tail.steps[0].index == 0
    assert tail.map_fingerprint == FP


def test_replan_from_beyond_end_is_empty():
    parsed = parse(make_plan())
    assert len(replan_from(parsed, 99)) == 0
    assert len(replan_from(parsed, -3)) == 2


def test_points_table_dict_form():
    table = PointsTable.from_dict({"P1": {"x": 0, "y": 0}})
    assert "P1" in table
    assert table.get("P1").x == 0.0


def test_points_table_rejects_duplicates():
    with pytest.raises(ValueError):
        PointsTable([Point("A", 0, 0), Point("A", 1, 1)])


def test_points_table_nearest():
    assert TABLE.nearest(5.2, 4.1).point_id == "P03"


def test_action_types_are_documented_set():
    assert "thermal_scan" in ACTION_TYPES
    assert len(set(ACTION_TYPES)) == len(ACTION_TYPES)


def test_plan_len_and_json_roundtrip():
    parsed = parse(make_plan())
    assert len(parsed) == 2
    assert parse(parsed.to_json()).to_dict() == parsed.to_dict()
    assert isinstance(parsed, Plan)
