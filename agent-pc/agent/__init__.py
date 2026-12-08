"""agent-pc — L2 半隔离 PC 侧代理。

职责边界（刻意做小）：
- 截屏、OCR、模板匹配（只读）
- 调 Brain 拿回答（唯一出网点）
- 把「移动/点击/按键」编码成指令，经 WiFi 发给 ESP32-S3
- **不**在本机调用 SendInput / keybd_event / mouse_event

中文输入：PC 写剪贴板 → ESP32 按 Ctrl+V。HID 打不出中文。
"""

__version__ = "0.1.0"
