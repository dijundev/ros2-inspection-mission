"""巡检计划的校验与规范化。

设计原则只有一条：**执行层不做业务判断，业务判断全部挡在派发之前。**

一个来自上游（自然语言解析、规则引擎、别的系统）的计划，必须先通过三道校验：
1. 结构校验（Schema）—— 字段齐全、类型正确、无未声明动作类型；
2. 点位白名单 —— point_id 必须存在于点位表，防止「编出来一个点位」；
3. 地图指纹 —— 计划附着的地图必须与当前加载的地图一致，防止按过期地图执行。

任一不过就整单拒绝，不做部分执行。拒绝原因逐条返回，供生成侧重新生成。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable

# 与 msg/MissionStep.msg 中的常量保持一致。
ACTION_TYPES = (
    "inspect_meter",
    "inspect_indicator",
    "thermal_scan",
    "read_gauge",
    "gas_sample",
    "visual_check",
)

DEFAULT_STEP_TIMEOUT = 30.0
MAX_STEPS = 200


class PlanError(ValueError):
    """计划不可用。errors 为逐条原因。"""

    def __init__(self, errors: Iterable[str]):
        self.errors = list(errors)
        super().__init__("; ".join(self.errors))


@dataclass(frozen=True)
class Step:
    index: int
    point_id: str
    action: str
    params: dict[str, Any] = field(default_factory=dict)
    timeout_sec: float = DEFAULT_STEP_TIMEOUT

    def to_dict(self) -> dict[str, Any]:
        return {
            "point_id": self.point_id,
            "action": self.action,
            "params": dict(self.params),
            "timeout_sec": self.timeout_sec,
        }


@dataclass(frozen=True)
class Plan:
    mission_id: str
    map_fingerprint: str
    steps: tuple[Step, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "mission_id": self.mission_id,
            "map_fingerprint": self.map_fingerprint,
            "steps": [s.to_dict() for s in self.steps],
        }

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def __len__(self) -> int:
        return len(self.steps)


@dataclass(frozen=True)
class Point:
    point_id: str
    x: float
    y: float
    yaw: float = 0.0
    name: str = ""


class PointsTable:
    """点位表。ID 到坐标的唯一来源，也是白名单的唯一来源。"""

    def __init__(self, points: Iterable[Point]):
        self._by_id: dict[str, Point] = {}
        for p in points:
            if p.point_id in self._by_id:
                raise ValueError(f"duplicate point_id: {p.point_id}")
            self._by_id[p.point_id] = p

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "PointsTable":
        raw = data.get("points", data)
        if isinstance(raw, dict):
            items = []
            for pid, spec in raw.items():
                items.append(Point(point_id=pid, **(spec or {})))
            return cls(items)
        if isinstance(raw, list):
            return cls(Point(**spec) for spec in raw)
        raise ValueError("points table must be a mapping or a list")

    @classmethod
    def from_json(cls, text: str) -> "PointsTable":
        return cls.from_dict(json.loads(text))

    def __len__(self) -> int:
        return len(self._by_id)

    def __contains__(self, point_id: object) -> bool:
        return point_id in self._by_id

    def get(self, point_id: str) -> Point:
        return self._by_id[point_id]

    def ids(self) -> list[str]:
        return list(self._by_id)

    def nearest(self, x: float, y: float) -> Point:
        return min(self._by_id.values(), key=lambda p: (p.x - x) ** 2 + (p.y - y) ** 2)


def _as_float(value: Any, errors: list[str], where: str, name: str, default: float) -> float:
    if value is None:
        return default
    try:
        out = float(value)
    except (TypeError, ValueError):
        errors.append(f"{where}: {name} is not a number: {value!r}")
        return default
    if out <= 0:
        errors.append(f"{where}: {name} must be > 0, got {out}")
        return default
    return out


def parse(raw: str | dict[str, Any]) -> Plan:
    """只做结构校验，不查点位表、不查地图。结构错直接抛 PlanError。"""
    errors: list[str] = []
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8-sig")
    if isinstance(raw, str):
        # Windows 侧导出的 JSON 经常带 BOM，json.loads 会直接报 Unexpected UTF-8 BOM。
        # 这类问题不该让整单巡检停在门口，这里吃掉。
        raw = raw.lstrip("\ufeff")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise PlanError([f"invalid_json: {exc.msg} at pos {exc.pos}"]) from exc
    else:
        data = raw

    if not isinstance(data, dict):
        raise PlanError(["root must be a JSON object"])

    mission_id = data.get("mission_id")
    if not isinstance(mission_id, str) or not mission_id.strip():
        errors.append("mission_id: required non-empty string")

    fp = data.get("map_fingerprint")
    if not isinstance(fp, str) or not fp.strip():
        errors.append("map_fingerprint: required non-empty string")

    raw_steps = data.get("steps")
    if not isinstance(raw_steps, list) or not raw_steps:
        errors.append("steps: required non-empty array")
        raw_steps = []
    if len(raw_steps) > MAX_STEPS:
        errors.append(f"steps: too many steps ({len(raw_steps)} > {MAX_STEPS})")

    steps: list[Step] = []
    for i, s in enumerate(raw_steps):
        where = f"steps[{i}]"
        if not isinstance(s, dict):
            errors.append(f"{where}: must be an object")
            continue
        pid = s.get("point_id")
        if not isinstance(pid, str) or not pid.strip():
            errors.append(f"{where}.point_id: required non-empty string")
            pid = ""
        action = s.get("action")
        if not isinstance(action, str) or not action.strip():
            errors.append(f"{where}.action: required non-empty string")
            action = ""
        elif action not in ACTION_TYPES:
            errors.append(f"{where}.action: unknown action type {action!r}, allowed: {list(ACTION_TYPES)}")
        params = s.get("params", {})
        if not isinstance(params, dict):
            errors.append(f"{where}.params: must be an object")
            params = {}
        timeout = _as_float(s.get("timeout_sec"), errors, where, "timeout_sec", DEFAULT_STEP_TIMEOUT)
        steps.append(Step(index=i, point_id=pid, action=action, params=dict(params), timeout_sec=timeout))

    if errors:
        raise PlanError(errors)
    return Plan(mission_id=mission_id.strip(), map_fingerprint=fp.strip(), steps=tuple(steps))


def check_points(plan: Plan, table: PointsTable) -> list[str]:
    errors = []
    for s in plan.steps:
        if s.point_id not in table:
            errors.append(f"steps[{s.index}].point_id: not in points table: {s.point_id!r}")
    # 同一任务里重复点位不一定是错，但连续重复基本是生成侧出错，提示出来
    for prev, cur in zip(plan.steps, plan.steps[1:]):
        if prev.point_id == cur.point_id and prev.action == cur.action:
            errors.append(
                f"steps[{cur.index}]: duplicate of previous step ({cur.point_id}/{cur.action})"
            )
    return errors


def check_map(plan: Plan, current_fingerprint: str) -> list[str]:
    if plan.map_fingerprint != current_fingerprint:
        return [
            "map_fingerprint: mismatch "
            f"(plan={plan.map_fingerprint} current={current_fingerprint})"
        ]
    return []


def validate(
    raw: str | dict[str, Any],
    table: PointsTable,
    current_fingerprint: str,
) -> tuple[bool, list[str], str]:
    """三道校验一次跑完。返回 (ok, errors, normalized_json)。

    normalized_json 在校验失败时为空串——拒绝就是拒绝，不给「修修补补还能跑」的口子。
    """
    try:
        plan = parse(raw)
    except PlanError as exc:
        return False, exc.errors, ""

    errors = check_map(plan, current_fingerprint) + check_points(plan, table)
    if errors:
        return False, errors, ""
    return True, [], plan.to_json()


def replan_from(
    plan: Plan,
    completed: int,
    *,
    map_fingerprint: str | None = None,
) -> Plan:
    """断点续跑：丢掉已完成的前 completed 步，重排下标。"""
    if completed < 0:
        completed = 0
    remaining = plan.steps[completed:]
    steps = tuple(
        Step(index=i, point_id=s.point_id, action=s.action, params=s.params, timeout_sec=s.timeout_sec)
        for i, s in enumerate(remaining)
    )
    return Plan(
        mission_id=plan.mission_id,
        map_fingerprint=map_fingerprint or plan.map_fingerprint,
        steps=steps,
    )
