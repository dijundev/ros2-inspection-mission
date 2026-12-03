# journal 格式

一个任务一个文件：`$journal_root/<mission_id>/journal.jsonl`，**一行一个 JSON 事件，
只追加不修改**。

## 为什么是 JSONL 而不是 rosbag / sqlite

| 方案 | 优点 | 为什么没选 |
|---|---|---|
| rosbag | 能存原始话题 | 复盘要看的是**决策**，不是点云；而且非 ROS 环境打不开 |
| sqlite | 有索引、能查询 | 写到一半被 kill 会留下锁文件和半事务；JSONL 半行直接跳过 |
| JSONL | `grep` 能查、`tail -f` 能看、进程被杀不烂尾 | 体积大（可忽略）、没索引（几百行不需要） |

## 写入保证

`Journal.append()` 每次写完都 `flush()` + `os.fsync()`。慢一点，但换来"进程被
`kill -9` 之后，最后一条事件要么完整、要么不存在"，不会出现半行 JSON 让整个文件
解析失败。`load()` 对半行和垃圾行是容忍的：跳过并记一条缺失的 `seq`。

## 事件表

| event | 关键字段 | 含义 |
|---|---|---|
| `mission_started` | `mission_id`, `total`, `start_index`, `map_fingerprint` | 任务开始（`start_index>0` 表示续跑） |
| `step_started` | `step_index`, `point_id`, `action`, `x`, `y` | 开始处理某一步 |
| `step_succeeded` | `step_index`, `distance`, `nav_elapsed`, `recovery_count` | 导航 + 动作都成功 |
| `step_failed` | `step_index`, `reason` | 该步失败（重试耗尽或 `stop_on_step_failure`） |
| `step_skipped` | `step_index`, `reason` | 明确跳过（不阻断整单） |
| `step_canceled` | `step_index` | 收到取消并停在该步 |
| `nav_failed` | `point_id`, `message`, `recovery_count` | Nav2 层失败（含超时） |
| `action_failed` | `point_id`, `action`, `message` | 动作层失败（OCR 置信度不足等） |
| `charge_triggered` | `step_index`, `battery`, `low_percent` | 触发低电量打断 |
| `dock_attempt` | `ok` | 回充对接结果 |
| `charge_finished` | `battery`, `step_index` | 电已充到 `resume_percent` |
| `charge_timeout` | `battery` | 等充电超时，任务在此收尾 |
| `illegal_transition` | `from`, `to`, `reason` | 状态机拒绝了这次转移（正常情况下不该出现） |
| `mission_finished` | `state`, `completed`, `skipped`, `reason` | 终态汇总 |
| `checkpoint` | `state`, `completed`, `skipped`, `charge_events`, `trace` | 每步更新，供 `/mission/status` 读取 |

`seq` 单调递增，从 1 开始；续跑时接着旧文件的最大 `seq` 继续，所以一个 mission_id
下多次运行的事件不会互相覆盖。

## 一段真实的事件流（节选）

```json
{"event":"step_started","seq":6,"step_index":2,"point_id":"P03","action":"read_gauge","x":6,"y":1}
{"event":"step_succeeded","seq":7,"step_index":2,"distance":8.0,"nav_elapsed":16.0,"recovery_count":0}
{"event":"charge_triggered","seq":10,"step_index":4,"battery":24.0,"low_percent":40.0}
{"event":"dock_attempt","seq":11,"ok":true}
{"event":"charge_finished","seq":12,"step_index":4,"battery":84.0}
{"event":"step_started","seq":13,"step_index":4,"point_id":"P05","action":"visual_check"}
{"event":"mission_finished","seq":17,"state":"SUCCEEDED","completed":6,"skipped":0,"reason":"all steps handled"}
{"event":"checkpoint","seq":18,"state":"SUCCEEDED","completed":6,"charge_events":1,
 "trace":["IDLE -> RUNNING  [mission started]",
          "RUNNING -> PAUSED_FOR_CHARGE  [battery 24.0% below 40.0%]",
          "PAUSED_FOR_CHARGE -> RESUMED  [battery recovered to 84.0%]",
          "RESUMED -> RUNNING  [back to running]",
          "RUNNING -> SUCCEEDED  [all steps handled]"]}
```

这段可以直接粘进事故报告：哪一步、几点、为什么停、停在哪个电量、恢复后从哪接上。

## 读它

```bash
# 有没有被打断过
grep -c charge_triggered runs/demo-nightly/journal.jsonl

# 失败都失败在哪
grep -E 'step_failed|nav_failed|action_failed' runs/*/journal.jsonl | jq -r '.point_id'

# 打开回放页面
INSPECTION_JOURNAL_ROOT=$PWD/runs uvicorn web.app:app --port 8080
```
