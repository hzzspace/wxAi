#pragma once

#include <stdbool.h>
#include <stdint.h>

/* 初始化 TinyUSB；必须在 WiFi/TCP 之前调用 */
void hid_init(void);

bool hid_ready(void);
bool hid_is_active(void);

void hid_key_press(uint8_t mods, uint8_t key, uint32_t hold_ms);
void hid_key_down(uint8_t code);
void hid_key_up(uint8_t code);
void hid_release_all(void);

/* 绝对坐标鼠标：screen 命令告知虚拟桌面范围（物理像素） */
void hid_mouse_set_screen(int x, int y, int w, int h);
void hid_mouse_abs(int x, int y);
void hid_mouse_rel(int dx, int dy);
/* 归位：连续向左上推到屏幕角落，得到确定的起点；再偏移几像素避免贴边点不中 */
void hid_mouse_home(void);
/* 慢速相对移动：按 step 计数逐包发送，接近 1:1，便于校准与精确点按 */
void hid_mouse_slow(int dx, int dy, int step, int delay_ms);
/* 长按左键 hold_ms 毫秒（用于微信「引用」菜单） */
void hid_mouse_press(uint16_t hold_ms);
void hid_mouse_click(uint8_t button, int count);
void hid_mouse_wheel(int delta);
/* 拖拽：按下左键 → 相对移动 → 松开，用于列表滚动 */
void hid_mouse_drag(int dx, int dy, int step, int delay_ms);
void hid_set_persona(const char *level);

/* 名称 → USB HID usage / 修饰键位；未识别返回 0 */
uint8_t hid_keycode_from_name(const char *name);
uint8_t hid_modifier_bit(const char *name);
uint8_t hid_mouse_button_bit(const char *name);
const char *hid_persona_name(void);
const char *hid_serial(void);
