# 架构

## 一句话

**把"任务"当数据，不当代码。** 上层给一个 JSON 计划，这层负责校验它、把它拆成串行
目标、逐个派发给 Nav2、把每次成功/失败/打断都写进日志，然后能在任何一次中断之后
从断点接着跑。

## 分层

```
            ┌──────────────────────────────────────────┐
 上游         │ 自然语言 / 规则引擎 / 排班系统            │
            └───────────────────┬──────────────────────┘
                                │ plan_json（附着地图指纹）
            ┌───────────────────▼──────────────────────┐
 ROS 接口层   │ mission_manager  (RunMission Action)      │
 (nodes/)    │ plan_validator   (ValidateMission 服务)   │
             │ battery_monitor  (电量话题)               │
             │ nav2_adapter / fake_nav_server            │
            └───────────────────┬──────────────────────┘
                                │ 纯 Python 调用，无 rclpy
            ┌───────────────────▼──────────────────────┐
 核心 (纯     │ plan.py     三道校验                      │
 Python)     │ fsm.py      终态机（显式转移表）           │
             │ queue.py    串行目标队列 + 单写锁          │
             │ runner.py   MissionRunner：执行 + 断点     │
             │ battery.py  低电量迟滞 + 回充状态机         │
             │ journal.py  JSONL 事件日志（fsync）        │
             │ grid.py / astar.py  栅格与规划             │
            └───────────────────┬──────────────────────┘
                                │
            ┌───────────────────▼──────────────────────┐
 平台        │ Nav2 (NavigateToPose) / 底盘 / 相机 / OCR │
            └──────────────────────────────────────────┘
```

## 为什么核心不 import rclpy

这不是洁癖，是三条具体收益：

1. **可测**。`pytest test/` 114 个用例 0.2 秒跑完，不装 ROS 也能跑。CI 里跑得动的
   测试才会被真跑。
2. **可复现**。线上出问题，把 journal 拉下来用同一套核心代码离线重放，不需要还原
   当时的 ROS 环境。
3. **换平台不重写**。真机是 ROS 2，仿真也是 ROS 2，但评测脚本、离线校验、Web
   回放都不是。核心不绑 rclpy，这些工具就能复用同一份逻辑。

## 数据流（一次任务）

```
goal.plan_json
   │
   ├─ parse()          结构：字段/类型/动作类型/步数上限
   ├─ check_map()      地图指纹必须等于当前加载的地图
   └─ check_points()   点位必须在白名单里，且不允许连续重复步
   │
   ▼  任一不过 → goal REJECT（不做部分执行）
Plan
   │
   ├─ Journal(mission_id)           runs/<id>/journal.jsonl
   ├─ MissionFSM                    IDLE → RUNNING
   └─ for each step:
        ├─ 取消标记检查
        ├─ BatteryGuard.needs_charge() → PAUSED_FOR_CHARGE → dock() → 等到 resume% → RESUMED → RUNNING
        ├─ Nav2Navigator.goto(point)   NavigateToPose（含 feedback/cancel 收敛）
        ├─ ActionExecutor.execute()    仪表/红外/气体…
        └─ journal.append("step_succeeded" | "step_failed")
   │
   ▼
RunReport(state, completed, skipped, reason)  +  checkpoint（含完整状态机轨迹）
```

## 三个关键设计决策

### 1. 拒绝是整单的，不是部分的

计划里出现一个不存在的点位，整单拒绝，不做"跳过这一步先跑别的"。原因：巡检是
**合规动作**，跳过一步而任务显示"成功"比直接失败更危险。所以 `validate()` 在失败时
返回空的 `normalized_json`——不给"修一修还能跑"的口子。

### 2. 取消不是状态跳转，是一个握手

`request_cancel()` 只置标记，不直接进 CANCELED。必须等当前目标停下（`goto` 返回、
动作返回）才 `cancel()`。理由很朴素：状态机显示"已取消"但车还在动，是人会信、
机器也会信的谎。

### 3. 电量打断要迟滞 + 连续确认

`BatteryGuard` 有两个参数：`low_percent` 触发、`resume_percent` 恢复，且要求
`require_consecutive` 次连续采样。单次抖动就停机会让任务永远跑不完；没有迟滞
则会在 78%/81% 之间反复横跳。这两个坑都在 `test_battery.py` 里钉了用例。

## 真机替换清单（照这个顺序接）

| 位置 | 现状 | 接到真机要做什么 |
|---|---|---|
| `nav2_adapter.Nav2Navigator` | 通用，无需改 | 确认底盘 `base_frame`、`map` 坐标系与 AMCL 输出一致 |
| `action_executor.InspectionActionExecutor` | 6 个 handler 返回桩结果 | 每个 handler 里填真实的相机/OCR/红外调用，保留 `min_confidence` 降级逻辑 |
| `mission_manager._dock()` | 返回 False（无对接驱动） | 调底盘的回充服务，返回 True 表示已对接 |
| `battery_monitor` | 里程虚拟扣电 | 换成订阅 BMS 的真实 `BatteryState`，或直接删掉这个节点 |
| `config/points.json` | 8 个示意图点位 | 用建图后的实际坐标替换，保持 `point_id` 不变（计划不用改） |
| `config/fake_map.txt` | 手绘 29×11 | 换成 SLAM 出的地图，重跑 `tools/ascii_to_pgm.py` 生成 PGM，指纹自动更新 |

## 目录

```
ros2_ws/src/
  inspection_interfaces/   3 msg + 1 srv + 2 action（接口即契约）
  inspection_mission/      核心逻辑 + 4 个节点 + 114 个测试
  inspection_bringup/      launch / urdf / worlds / rviz / nav2 参数 / 地图
tools/                     离线工具：指纹、计划校验、ASCII→PGM/SDF、离线重放
web/                       任务回放（FastAPI + 单页，只读 journal）
```
