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
void hid_mouse_click(uint8_t button, int count);
void hid_mouse_wheel(int delta);

void hid_set_persona(const char *level);

/* 名称 → USB HID usage / 修饰键位；未识别返回 0 */
uint8_t hid_keycode_from_name(const char *name);
uint8_t hid_modifier_bit(const char *name);
uint8_t hid_mouse_button_bit(const char *name);
const char *hid_persona_name(void);
const char *hid_serial(void);
