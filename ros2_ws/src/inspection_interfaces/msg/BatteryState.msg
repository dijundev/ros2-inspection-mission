# 电量快照。低电量回充的判定放在核心状态机里（battery.py），本消息只承载事实。

float32 percent              # 0.0 - 100.0
bool charging
bool docked
float32 voltage
float32 estimated_remaining_min
builtin_interfaces/Time stamp
