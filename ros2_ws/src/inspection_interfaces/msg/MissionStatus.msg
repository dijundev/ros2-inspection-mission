# 任务执行状态快照，既作为 RunMission 的 feedback，也作为 /mission/status 话题发布。
# state 取值只允许下面这些常量；终态（SUCCEEDED / ABORTED / CANCELED / REJECTED）
# 一旦写入不再变化，见 docs/action-contract.md。

uint8 STATE_IDLE=0
uint8 STATE_RUNNING=1
uint8 STATE_SUCCEEDED=2
uint8 STATE_ABORTED=3
uint8 STATE_CANCELED=4
uint8 STATE_REJECTED=5
uint8 STATE_PAUSED_FOR_CHARGE=6
uint8 STATE_RESUMED=7

string mission_id
uint8 state
uint16 current_index       # 当前执行的步骤下标，从 0 开始；未开始时为 0
uint16 total_steps
uint16 completed_steps
string current_point_id
string current_action
float32 battery_percent
string message             # 人读的状态说明 / 终止原因，进日志与 UI
builtin_interfaces/Time stamp
