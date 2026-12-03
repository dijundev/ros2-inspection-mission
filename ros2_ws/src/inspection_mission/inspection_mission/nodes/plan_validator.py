"""plan_validator：只做校验、不执行任务的轻量节点。

给上游系统（LLM 生成侧、规则引擎、调度器）一个独立的「计划能不能跑」的判定口，
不必启动整个执行栈。校验逻辑与 MissionManager 完全同一份代码（``plan.validate``）。
"""

from __future__ import annotations

from pathlib import Path

import rclpy
from rclpy.node import Node

from inspection_interfaces.srv import ValidateMission

from ..plan import PointsTable, validate


class PlanValidator(Node):
    def __init__(self) -> None:
        super().__init__("plan_validator")
        self.declare_parameter("points_file", "")
        self.declare_parameter("map_fingerprint", "")
        self.declare_parameter("reject_log", "")

        self._map_fp = str(self.get_parameter("map_fingerprint").value)
        self._table = self._load_points()
        self._reject_log = str(self.get_parameter("reject_log").value)

        self.create_service(ValidateMission, "validate_mission", self._on_validate)
        self.get_logger().info(f"plan_validator ready: points={len(self._table)}")

    def _load_points(self) -> PointsTable:
        path = str(self.get_parameter("points_file").value)
        if not path:
            self.get_logger().warn("points_file 未设置，白名单为空")
            return PointsTable([])
        return PointsTable.from_json(Path(path).read_text(encoding="utf-8"))

    def _on_validate(self, request, response):
        ok, errors, normalized = validate(request.plan_json, self._table, self._map_fp)
        response.ok = ok
        response.errors = errors
        response.normalized_json = normalized
        if not ok:
            self.get_logger().warn(f"rejected ({len(errors)}): {errors[:3]}")
            if self._reject_log:
                # 拒绝样本是改进生成侧最值钱的语料，攒起来
                with open(self._reject_log, "a", encoding="utf-8") as fh:
                    fh.write(request.plan_json.replace("\n", " ") + "\n")
        else:
            self.get_logger().info("plan accepted")
        return response


def main() -> None:
    rclpy.init()
    node = PlanValidator()
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        rclpy.shutdown()


if __name__ == "__main__":
    main()
