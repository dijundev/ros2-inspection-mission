# ros2-inspection-mission

[![ci](https://github.com/dijundev/ros2-inspection-mission/actions/workflows/ci.yml/badge.svg)](https://github.com/dijundev/ros2-inspection-mission/actions/workflows/ci.yml)
![ros2](https://img.shields.io/badge/ROS%202-Jazzy-22314E)
![python](https://img.shields.io/badge/python-3.10%20%7C%203.11%20%7C%203.12-3776AB)
![license](https://img.shields.io/badge/license-MIT-green)

**▶ 在线看效果：[dijundev.github.io/ros2-inspection-mission](https://dijundev.github.io/ros2-inspection-mission/)** ——
不用装 ROS、不用显卡，打开就是一整单巡检的可视回放（8 步、低电量回充、断点续跑）。

ROS 2 Jazzy 上的**巡检任务执行层**：接一句 `plan_json`，把它拆成串行导航目标，
逐个派给 Nav2，途中遇到低电量自己回充、遇到中断能从断点接着跑，全程留一份可以
离线复盘的日志。

不是又一个导航算法，也不是又一个仿真器 —— 是**任务这一层**：谁在什么时候该去哪、
失败了几次、为什么停、停在哪一步、恢复后从哪继续。

```
plan_json ──► 三道校验 ──► 串行目标队列 ──► Nav2 NavigateToPose ──► 动作（仪表/红外/气体）
                  │                │                                    │
                  └── 拒单 ────────┴── 低电量回充 ── 断点续跑 ──────────┘
                                        │
                                   journal.jsonl（一次任务一个文件，只追加）
```

## 它解决的问题

巡检机器人跑一天，真正难的不是"怎么从 A 到 B"，而是这四件事：

1. **计划是脏的**。上游 LLM 或排班系统给出的点位可能不存在、动作类型没声明、
   地图换过了还拿着旧计划。**错在门口拦掉，不要让车跑出去才发现。**
2. **任务被打断之后没人知道断在哪**。断电、急停、手动接管、低电量回充——每种
   中断都发生在"某一步的中间"。
3. **状态是内存里的，进程一死就没人知道现场什么情况**。
4. **取消不可靠**。面板显示"已取消"，车还在往前滑三米。

这个仓库就是把这四件事各做一个明确的答案，并且用 114 个测试钉住。

## 三个不显然的设计决策

### 拒绝是整单的

计划里有一个点位不在白名单，整单拒绝，**不做"跳过这一步先跑别的"**。巡检是合规
动作——跳过一步而任务显示"成功"，比直接失败危险得多。所以校验失败时
`normalized_json` 返回空串，不给"修一修还能跑"的口子。

### 取消是一次握手，不是一次跳转

`request_cancel()` 只置标记。状态机要等当前 `NavigateToPose` 真正停下（或返回
`STATUS_CANCELED`）才进 `CANCELED`。理由很朴素：状态机说"已取消"而车还在动，
是人会信、机器也会信的谎。

`nav2_adapter.py` 里对应的一段：

```python
# 发 cancel 之后必须等到 goal 真的收敛，否则下一个目标会被 Nav2 直接拒掉
self._goal.cancel_goal_async()
# ... 等 status 变成 STATUS_CANCELED 才 return
```

### 电量打断要迟滞 + 连续确认

`BatteryGuard(low_percent=25, resume_percent=80, require_consecutive=2)`：

- 没有迟滞 → 在 78%/81% 之间反复横跳，任务永远跑不完
- 单次采样就停机 → 一个抖动采样就白停一次

这两个坑都在 `test_battery.py` 里有用例。

## 快速开始

### 只想看逻辑跑起来（不需要装 ROS）

```bash
export PYTHONPATH=ros2_ws/src/inspection_mission
python -m pytest ros2_ws/src/inspection_mission/test -q          # 114 passed, ~0.2s

python tools/replay_demo.py --out /tmp/runs                       # 跑一遍完整任务
python tools/validate_plan.py --plan examples/mission_plan.json \
       --points ros2_ws/src/inspection_mission/config/points.json \
       --map ros2_ws/src/inspection_bringup/config/fake_map.txt   # ACCEPTED

# 反例：结构层错（未声明动作 + 负超时）
python tools/validate_plan.py --plan examples/bad_plan.json ...
# 反例：范围层错（地图指纹过期 + 点位不存在 + 连续重复步）
python tools/validate_plan.py --plan examples/bad_plan_scope.json ...
```

### 有 ROS 2 Jazzy，但没有 Gazebo（最快看到 action 跑通）

```bash
cd ros2_ws
colcon build --symlink-install
source install/setup.bash

# fake_nav_server 用同一份 A* 顶替 Nav2 的 NavigateToPose 服务端
ros2 launch inspection_bringup sim_fake.launch.py demo:=true
```

demo 会自己发一个 8 步的 `RunMission` goal，跑到 60%→40% 时触发回充，80% 后
继续。想手动发：

```bash
ros2 action send_goal /run_mission inspection_interfaces/action/RunMission \
  "{plan_json: '$(cat src/inspection_bringup/missions/demo_plan.json | tr -d '\n')', resume: false}"
```

### 有 Gazebo（Harmonic / gz-sim）

```bash
sudo apt install ros-jazzy-ros-gz-sim ros-jazzy-ros-gz-bridge   # 没装过才需要

ros2 launch inspection_bringup gazebo.launch.py                   # 图形界面
ros2 launch inspection_bringup gazebo.launch.py headless:=true    # 服务器上跑
ros2 launch inspection_bringup gazebo.launch.py use_nav2:=false   # 只看机器人动起来
```

会起 `gz sim`、`ros_gz_bridge`（桥 `/clock /cmd_vel /odom /scan /camera/image_raw /tf`）、
机器人（差速底盘 + 2D 雷达 + 相机）、`nav2_bringup`、`battery_monitor`、`mission_manager`。

**用的是 Gazebo Harmonic，不是 Gazebo Classic。** Classic 已经 EOL，Jazzy 上官方只有
`ros_gz`，所以 URDF 里的插件是 `gz-sim-diff-drive-system` 这类名字，世界文件里显式
声明了 `gz-sim-physics-system` / `gz-sim-sensors-system` 等系统插件——不写这几个，
加载出来是一片静止的灰，容易误判成"机器人不会动"。

### 看回放

```bash
pip install -r web/requirements.txt
INSPECTION_JOURNAL_ROOT=$PWD/examples/sample_journal uvicorn web.app:app --port 8080
```

`examples/sample_journal/` 里是一次真实中断过（24% 触发回充、84% 恢复）的任务日志，
打开就能看到事件流和状态机的五步轨迹。

## 仓库结构

```
ros2_ws/src/
  inspection_interfaces/    3 msg + 1 srv + 2 action —— 接口即契约
  inspection_mission/       核心逻辑（纯 Python）+ 4 个节点 + 114 个测试
    inspection_mission/
      plan.py      三道校验（结构 / 地图指纹 / 点位白名单）
      fsm.py       终态机，显式转移表，终态无出边
      queue.py     串行目标队列 + 单写锁（不可重入）
      battery.py   低电量迟滞 + 回充状态机
      journal.py   JSONL 事件日志，每次 append 都 fsync
      runner.py    MissionRunner：执行、重试、断点、收尾
      grid.py      ASCII 栅格 + 指纹（sha256 前 32 位）
      astar.py     A*（8 邻域，禁止贴角穿墙）+ 去共线点
      sim.py       纯 Python 假导航/假动作/假电量，供测试与离线复现
      nodes/       mission_manager / plan_validator / battery_monitor /
                   nav2_adapter / fake_nav_server
  inspection_bringup/       launch / urdf / worlds / rviz / nav2 参数 / 地图
tools/                      指纹、离线校验、ASCII→PGM、ASCII→world、离线重放
web/                        任务回放（FastAPI + 单页，只读 journal）
docs/                       architecture / action-contract / journal-format
```

## 接口

| 接口 | 类型 | 用途 |
|---|---|---|
| `RunMission` | action | 派发整单任务，feedback 带进度与电量，支持 `resume` |
| `NavigateToPoint` | action | 单点导航（本仓库内部用；外部一般直接给 Nav2） |
| `ValidateMission` | service | 派发前先问一遍，别拿 goal 的 REJECT 当校验器 |
| `/mission/status` | topic | 当前状态，**从 journal 的 checkpoint 读，不读内存** |

契约细节（含每种拒绝的文案）见 [`docs/action-contract.md`](docs/action-contract.md)。

## 日志

一次任务一个文件，一行一个事件，只追加。`grep` 能查、`tail -f` 能看、进程被
`kill -9` 之后最后一条要么完整要么不存在（每次 `append` 都 `fsync`）。

```
$ grep -c charge_triggered runs/demo-nightly/journal.jsonl
1

$ tail -1 runs/demo-nightly/journal.jsonl | jq '.trace'
["IDLE -> RUNNING  [mission started]",
 "RUNNING -> PAUSED_FOR_CHARGE  [battery 24.0% below 40.0%]",
 "PAUSED_FOR_CHARGE -> RESUMED  [battery recovered to 84.0%]",
 "RESUMED -> RUNNING  [back to running]",
 "RUNNING -> SUCCEEDED  [all steps handled]"]
```

16 种事件与字段见 [`docs/journal-format.md`](docs/journal-format.md)。

## 测试

```
114 passed in 0.21s
```

覆盖：栅格与指纹、A* 与可达性、三道校验（含两个反例）、状态机全部合法/非法转移、
单写锁与队列计数、电量迟滞与连续确认、journal 半行截断恢复、runner 的重试/跳过/
取消/回充/断点续跑、地图资产指纹一致性。

CI 两个 job：`core-tests`（Python 3.10/3.11/3.12 矩阵，不需要 ROS）与
`colcon-build`（Jazzy 上真编译 + `colcon test` + launch 冒烟）。

## 边界（如实说明）

- **没有在真机上验证过。** `action_executor.py` 的 6 个 handler 是桩，`_dock()`
  返回 False（没有底盘对接驱动）。真机替换清单见
  [`docs/architecture.md`](docs/architecture.md#真机替换清单照这个顺序接)。
- 规划用的是栅格 A*，**不是** Nav2 的生产级规划器；它的位置在"没有 Nav2 时也能
  验证 action 契约"，仿真里真正的全局规划由 Nav2 的 `Navfn`/`Smac` 负责。
- 单机器人。多机协同需要把 `mission_id` 与地图指纹的粒度改到 fleet 级，目前没做。
- **Gazebo 那条路径在 CI 里只做了静态校验**（xacro 展开 → `check_urdf`、世界文件解析、
  插件名不许出现 `libgazebo_ros`、nav2 参数 YAML 结构）。GitHub Actions 的 runner
  没有显卡，`gz sim` 起不来，所以"打开 Gazebo 截图"这件事得在你自己机器上跑一次。

## License

MIT
