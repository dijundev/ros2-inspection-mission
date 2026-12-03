# 巡检任务中的一个点位步骤。
# 计划在派发前会被校验：动作类型必须在内置白名单内，point_id 必须在点位表内，
# 计划携带的地图指纹必须与当前地图一致。

string point_id          # 点位 ID，必须存在于点位表（config/points.yaml）
string action_type       # 动作类型，见下方 ACTION_* 常量
string params_json       # 动作参数，JSON 对象字符串，无参数时写 "{}"
float32 timeout_sec      # 单步超时，秒；<=0 时使用节点默认值

string ACTION_INSPECT_METER=inspect_meter
string ACTION_INSPECT_INDICATOR=inspect_indicator
string ACTION_THERMAL_SCAN=thermal_scan
string ACTION_READ_GAUGE=read_gauge
string ACTION_GAS_SAMPLE=gas_sample
string ACTION_VISUAL_CHECK=visual_check
