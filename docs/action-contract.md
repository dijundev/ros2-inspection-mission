# 接口契约

三个接口构成这层的全部对外表面。**契约写清"什么情况下会拒绝"，比写清"能做什么"
更重要**——上层要能据此判断是重试、重生成，还是报警。

---

## 1. `RunMission`（Action）

`inspection_interfaces/action/RunMission.action`

```
# Goal
string plan_json          # 完整计划 JSON（必须带 map_fingerprint）
bool   resume             # true：从该 mission_id 已有 journal 的断点继续
bool   stop_on_step_failure   # true：任一步失败即整单 ABORTED
---
# Result
bool   completed
int32  completed_steps
int32  skipped_steps
string summary            # 失败时是逐条拒绝原因；成功时是 "all steps handled"
---
# Feedback
MissionStatus status
```

### 生命周期约定

| 阶段 | 行为 | 上层的正确反应 |
|---|---|---|
| Goal 到达 | 跑三道校验；不过则 `REJECT`（不是 accept 后立刻 abort） | 读 `summary` 里没有内容，改用 `ValidateMission` 拿原因 |
| 执行中 | 每步发一次 `status`（含 `current_index`、`battery_percent`、`state`） | 用它做进度条；**不要**用 feedback 做业务判断 |
| 取消 | `cancel_callback` 返回 `ACCEPT`，但状态机要等当前目标停稳才进 CANCELED | 轮询 `status.state == STATE_CANCELED` 才算停 |
| 结束 | `SUCCEEDED` → succeed()；`CANCELED` → canceled()；其余 → abort() | `summary` 给出 `reason` |

**为什么 Goal 阶段就拒绝而不是 accept-then-abort**：ROS 2 的 action 客户端对
`REJECT` 的语义是"这个目标根本没开始"，对 abort 是"开始了但失败"。混用会让上层
在监控面板上看到大量"跑了 0 秒就失败"的假故障。

### 断点续跑

`resume: true` 时按 `journal.completed_steps()` 定位起点，已完成的步骤不重复执行。

- journal 目录：`$journal_root/<mission_id>/journal.jsonl`
- mission_id 复用 = 续跑；想重新跑同一个任务请换 mission_id（或删目录）。**故意
  不复用**，因为"任务跑了两遍"和"任务跑了一半接着跑"在合规上完全是两件事。

---

## 2. `ValidateMission`（Service）

`inspection_interfaces/srv/ValidateMission.srv`

```
string plan_json
string map_fingerprint    # 留空则用当前加载的地图指纹
---
bool   ok
string[] errors
string normalized_json    # 仅在 ok=true 时非空；失败为空串
```

用途：让上游在派发前自己先问一遍，避免用 goal 的 REJECT 当校验器（那样每次重试都
会在 action 层留一条失败记录）。

`errors` 的文案是给**生成侧**看的，逐条指出哪里错、允许值是什么：

```
steps[1].action: unknown action type 'wave_hand', allowed: ['inspect_meter', ...]
steps[1].point_id: not in points table: 'P99'
steps[3]: duplicate of previous step (P02/inspect_indicator)
map_fingerprint: mismatch (plan=sha256:... current=sha256:...)
```

---

## 3. `/mission/status`（Topic）

`inspection_interfaces/msg/MissionStatus`

```
std_msgs/Header header
string mission_id
uint8  state              # STATE_IDLE .. STATE_RESUMED（见 msg 内常量）
string current_point_id
string current_action
int32  current_index
int32  total_steps
int32  completed_steps
float32 battery_percent
string message
```

**这个状态是从 journal 的最后一个 checkpoint 读出来的，不是内存变量。** 结果就是
节点重启后，面板上的状态和重启前一致——因为事实源在磁盘上，不在进程里。

---

## 状态机

```
                 ┌──────────────► REJECTED（终态）
                 │
IDLE ──start──► RUNNING ──step_done(全部完成)──► SUCCEEDED（终态）
                 │  ▲
                 │  └── RESUMED ◄── resume ◄── PAUSED_FOR_CHARGE
                 │                                   ▲
                 └── 电量低 ───────────────────────────┘
                 │
                 └── 失败/超时 ──► ABORTED（终态）
                 └── 取消确认 ──► CANCELED（终态）
```

- 终态没有出边（`fsm.py` 的 `TRANSITIONS` 里写死，`IllegalTransition` 会抛）
- `SUCCEEDED / ABORTED / CANCELED / REJECTED` 之后必须 `reset()` 才能再跑
- 每一次转移都带 reason，全部进 `checkpoint.trace`，例如：

```
IDLE -> RUNNING  [mission started]
RUNNING -> PAUSED_FOR_CHARGE  [battery 24.0% below 40.0%]
PAUSED_FOR_CHARGE -> RESUMED  [battery recovered to 84.0%]
RESUMED -> RUNNING  [back to running]
RUNNING -> SUCCEEDED  [all steps handled]
```
