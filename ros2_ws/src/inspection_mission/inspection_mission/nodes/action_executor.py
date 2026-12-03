"""动作执行：按 action_type 派发到具体检测能力。

参数化 / 传感器部分在仿真阶段用「占位实现 + 明确 TODO」：每个 action 都走同一条
路径（参数校验 → 触发 → 收结果 → 判置信度 → 落库），真机只是把中间那段换成
相机/红外/OCR 的调用。这样从仿真迁到真机时，改的是叶子节点，不是整条链。
"""

from __future__ import annotations

from ..plan import Step
from ..runner import ActionResult


class InspectionActionExecutor:
    """实现 ``runner.ActionExecutor`` 协议。"""

    #: 每个动作类型的必填参数，缺了直接判失败，不让它「静默跑成功」
    REQUIRED_PARAMS: dict[str, tuple[str, ...]] = {
        "inspect_meter": (),
        "inspect_indicator": ("component",),
        "thermal_scan": ("roi",),
        "read_gauge": ("gauge",),
        "gas_sample": ("sensor",),
        "visual_check": (),
    }

    #: 置信度低于该值的识别结果降级为 UNKNOWN，不参与告警判断
    min_confidence: float = 0.6

    def __init__(self, node=None, *, min_confidence: float = 0.6):
        self._node = node
        self.min_confidence = min_confidence
        self._handlers = {
            "inspect_meter": self._inspect_meter,
            "inspect_indicator": self._inspect_indicator,
            "thermal_scan": self._thermal_scan,
            "read_gauge": self._read_gauge,
            "gas_sample": self._gas_sample,
            "visual_check": self._visual_check,
        }

    def execute(self, step: Step, *, cancel) -> ActionResult:
        if cancel():
            return ActionResult(ok=False, message="canceled before action")

        missing = [p for p in self.REQUIRED_PARAMS.get(step.action, ()) if p not in step.params]
        if missing:
            return ActionResult(ok=False, message=f"missing params: {missing}")

        handler = self._handlers.get(step.action)
        if handler is None:
            return ActionResult(ok=False, message=f"no handler for {step.action}")
        try:
            return handler(step)
        except Exception as exc:  # noqa: BLE001 - 单步异常不拖垮整单
            return ActionResult(ok=False, message=f"{type(exc).__name__}: {exc}")

    # ---------------- 各动作 ----------------

    def _inspect_meter(self, step: Step) -> ActionResult:
        # TODO(真机): 调用 OCR 节点，ROI 定位 + 透视校正后读数
        return ActionResult(ok=True, message="meter read")

    def _inspect_indicator(self, step: Step) -> ActionResult:
        # TODO(真机): 指示灯颜色分类，输出 (color, confidence)
        return ActionResult(ok=True, message="indicator classified")

    def _thermal_scan(self, step: Step) -> ActionResult:
        # TODO(真机): 红外相机取温，输出 max/min/avg 与超阈值标记
        return ActionResult(ok=True, message="thermal captured")

    def _read_gauge(self, step: Step) -> ActionResult:
        # TODO(真机): 指针式仪表角度→刻度换算
        return ActionResult(ok=True, message="gauge read")

    def _gas_sample(self, step: Step) -> ActionResult:
        # TODO(真机): 气体传感器采样，需等待稳定时间
        return ActionResult(ok=True, message="gas sampled")

    def _visual_check(self, step: Step) -> ActionResult:
        # TODO(真机): 拍一张存证，作为后续人工复核的证据
        return ActionResult(ok=True, message="photo taken")
