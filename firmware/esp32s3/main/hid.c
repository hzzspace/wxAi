/*
 * 复合 HID：键盘 + 绝对坐标鼠标（含滚轮）。
 *
 * 为什么鼠标用「绝对」而不是「相对」：
 * - Windows 对相对鼠标会应用指针加速（Enhance pointer precision），
 *   发送 dx=200 并不一定让指针移动 200px，点击会偏；
 * - 绝对 HID 把 0..32767 直接映射到虚拟桌面，无加速、可重复，
 *   适合「OCR 定位 → 精确点击微信消息」这种硬要求；
 * - PC 端在下发 screen 命令时告诉固件虚拟桌面范围（多屏/负坐标都能算）。
 *
 * 仍然保留 move_rel 命令：按当前跟踪的绝对位置换算增量，便于调试。
 *
 * 重要：所有按键/按钮状态都有互斥锁保护；断链、看门狗、tud_umount
 * 都会调用 hid_release_all()，避免「按键卡住」。
 */

#include "hid.h"

#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>

#include "class/hid/hid_device.h"
#include "esp_efuse.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_random.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "tinyusb.h"
#include "tusb.h"

static const char *TAG = "wxai.hid";

#define REPORT_ID_KEYBOARD 1
#define REPORT_ID_MOUSE 2
#define EPNUM_HID 0x81
#define HID_EP_SIZE 64
#define HID_POLL_MS 8

#define ABS_MAX 32767

enum { ITF_NUM_HID = 0, ITF_NUM_TOTAL };
#define CONFIG_TOTAL_LEN (TUD_CONFIG_DESC_LEN + TUD_HID_DESC_LEN)

/* ------------------------------------------------------------------------- */
/* HID report descriptor                                                     */
/* ------------------------------------------------------------------------- */

static const uint8_t desc_report[] = {
    /* Keyboard: modifiers + reserved + 6 keys */
    0x05, 0x01,        // Usage Page (Generic Desktop)
    0x09, 0x06,        // Usage (Keyboard)
    0xA1, 0x01,        // Collection (Application)
    0x85, REPORT_ID_KEYBOARD,
    0x05, 0x07,        //   Usage Page (Keyboard/Keypad)
    0x19, 0xE0,        //   Usage Minimum (224)
    0x29, 0xE7,        //   Usage Maximum (231)
    0x15, 0x00,        //   Logical Minimum (0)
    0x25, 0x01,        //   Logical Maximum (1)
    0x75, 0x01,        //   Report Size (1)
    0x95, 0x08,        //   Report Count (8)
    0x81, 0x02,        //   Input (Data,Var,Abs)
    0x95, 0x01,        //   Report Count (1)
    0x75, 0x08,        //   Report Size (8)
    0x81, 0x01,        //   Input (Const)
    0x95, 0x06,        //   Report Count (6)
    0x75, 0x08,        //   Report Size (8)
    0x15, 0x00,        //   Logical Minimum (0)
    0x25, 0x65,        //   Logical Maximum (101)
    0x05, 0x07,        //   Usage Page (Keyboard/Keypad)
    0x19, 0x00,        //   Usage Minimum (0)
    0x29, 0x65,        //   Usage Maximum (101)
    0x81, 0x00,        //   Input (Data,Array)
    0xC0,              // End Collection

    /* Mouse: 3 buttons + 5 pad + absolute X/Y (16bit) + relative wheel */
    0x05, 0x01,        // Usage Page (Generic Desktop)
    0x09, 0x02,        // Usage (Mouse)
    0xA1, 0x01,        // Collection (Application)
    0x85, REPORT_ID_MOUSE,
    0x09, 0x01,        //   Usage (Pointer)
    0xA1, 0x00,        //   Collection (Physical)
    0x05, 0x09,        //     Usage Page (Button)
    0x19, 0x01,        //     Usage Minimum (1)
    0x29, 0x03,        //     Usage Maximum (3)
    0x15, 0x00,        //     Logical Minimum (0)
    0x25, 0x01,        //     Logical Maximum (1)
    0x95, 0x03,        //     Report Count (3)
    0x75, 0x01,        //     Report Size (1)
    0x81, 0x02,        //     Input (Data,Var,Abs)
    0x95, 0x01,        //     Report Count (1)
    0x75, 0x05,        //     Report Size (5)
    0x81, 0x01,        //     Input (Const)
    0x05, 0x01,        //     Usage Page (Generic Desktop)
    0x09, 0x30,        //     Usage (X)
    0x09, 0x31,        //     Usage (Y)
    0x16, 0x00, 0x00,  //     Logical Minimum (0)
    0x26, 0xFF, 0x7F,  //     Logical Maximum (32767)
    0x75, 0x10,        //     Report Size (16)
    0x95, 0x02,        //     Report Count (2)
    0x81, 0x02,        //     Input (Data,Var,Abs)
    0x09, 0x38,        //     Usage (Wheel)
    0x15, 0x81,        //     Logical Minimum (-127)
    0x25, 0x7F,        //     Logical Maximum (127)
    0x75, 0x08,        //     Report Size (8)
    0x95, 0x01,        //     Report Count (1)
    0x81, 0x06,        //     Input (Data,Var,Rel)
    0xC0,              //   End Collection
    0xC0,              // End Collection
};

static const tusb_desc_device_t desc_device = {
    .bLength = sizeof(tusb_desc_device_t),
    .bDescriptorType = TUSB_DESC_DEVICE,
    .bcdUSB = 0x0200,
    .bDeviceClass = 0x00,
    .bDeviceSubClass = 0x00,
    .bDeviceProtocol = 0x00,
    .bMaxPacketSize0 = 64,
    .idVendor = 0x303A,      /* Espressif VID（原型；量产需申请自己的 VID/PID） */
    .idProduct = 0x8A01,
    .bcdDevice = 0x0100,
    .iManufacturer = 0x01,
    .iProduct = 0x02,
    .iSerialNumber = 0x03,
    .bNumConfigurations = 0x01,
};

static const uint8_t desc_configuration[] = {
    TUD_CONFIG_DESCRIPTOR(1, ITF_NUM_TOTAL, 0, CONFIG_TOTAL_LEN, 0x00, 100),
    TUD_HID_DESCRIPTOR(ITF_NUM_HID, 0, HID_ITF_PROTOCOL_NONE, sizeof(desc_report),
                       EPNUM_HID, HID_EP_SIZE, HID_POLL_MS),
};

static char serial_str[16] = "WXAI-000000";

static void make_serial(void)
{
    uint8_t mac[6] = {0};
    esp_efuse_mac_get_default(mac);
    snprintf(serial_str, sizeof(serial_str), "WXAI-%02X%02X%02X", mac[3], mac[4], mac[5]);
}

uint8_t const *tud_hid_descriptor_report_cb(uint8_t instance) { (void)instance; return desc_report; }

uint16_t tud_hid_get_report_cb(uint8_t instance, uint8_t report_id, hid_report_type_t report_type,
                               uint8_t *buffer, uint16_t reqlen)
{
    (void)instance; (void)report_id; (void)report_type; (void)buffer; (void)reqlen;
    return 0;
}

void tud_hid_set_report_cb(uint8_t instance, uint8_t report_id, hid_report_type_t report_type,
                           uint8_t const *buffer, uint16_t bufsize)
{
    (void)instance; (void)report_id; (void)report_type; (void)buffer; (void)bufsize;
    /* 键盘 LED（Caps/Num）暂不处理 */
}

static char langid_str[2] = {0x09, 0x04};  /* en-US，UTF-16LE */

/* esp_tinyusb 1.4.x 由组件提供 tud_descriptor_*_cb，用户只传描述符指针；
   自己再定义同名回调会与 descriptors_control.c 重复符号。 */
static const char *hid_string_desc[4] = {langid_str, "wxAi", "wxAi HID Bridge", serial_str};

/* ------------------------------------------------------------------------- */
/* 状态                                                                       */
/* ------------------------------------------------------------------------- */

typedef enum { PERSONA_SAFE, PERSONA_STANDARD, PERSONA_FAST } persona_t;

static SemaphoreHandle_t s_mtx;
static uint8_t s_mods;
static uint8_t s_keys[6];
static uint8_t s_buttons;
static int8_t s_wheel;
static persona_t s_persona = PERSONA_STANDARD;

/* 虚拟桌面（物理像素）：默认 1920x1080 @ (0,0)，由 PC 的 screen 命令覆盖 */
static int s_vs_x = 0;
static int s_vs_y = 0;
static int s_vs_w = 1920;
static int s_vs_h = 1080;

/* 当前绝对坐标（0..32767），用于 move_rel 与断链后不跳动 */
static uint16_t s_abs_x = ABS_MAX / 2;
static uint16_t s_abs_y = ABS_MAX / 2;

static uint32_t persona_hold_ms(void)
{
    switch (s_persona) {
        case PERSONA_SAFE: return 90;
        case PERSONA_FAST: return 25;
        default: return 55;
    }
}

static int persona_jitter(void)
{
    switch (s_persona) {
        case PERSONA_SAFE: return 2;
        case PERSONA_FAST: return 0;
        default: return 1;
    }
}

static uint32_t persona_step_ms(void)
{
    switch (s_persona) {
        case PERSONA_SAFE: return 7;
        case PERSONA_FAST: return 2;
        default: return 4;
    }
}

static void report_keyboard_locked(void)
{
    uint8_t rep[8] = {s_mods, 0, 0, 0, 0, 0, 0, 0};
    memcpy(rep + 2, s_keys, 6);
    if (tud_mounted() && tud_hid_ready()) {
        tud_hid_report(REPORT_ID_KEYBOARD, rep, sizeof(rep));
    }
}

static void report_mouse_locked(void)
{
    uint8_t rep[6];
    rep[0] = s_buttons;
    rep[1] = (uint8_t)(s_abs_x & 0xFF);
    rep[2] = (uint8_t)(s_abs_x >> 8);
    rep[3] = (uint8_t)(s_abs_y & 0xFF);
    rep[4] = (uint8_t)(s_abs_y >> 8);
    rep[5] = (uint8_t)s_wheel;
    if (tud_mounted() && tud_hid_ready()) {
        tud_hid_report(REPORT_ID_MOUSE, rep, sizeof(rep));
    }
    s_wheel = 0;
}

static int clamp_int(int v, int lo, int hi)
{
    if (v < lo) return lo;
    if (v > hi) return hi;
    return v;
}

static uint16_t pixel_to_abs_x(int x)
{
    int span = s_vs_w > 1 ? s_vs_w - 1 : 1;
    int rel = clamp_int(x - s_vs_x, 0, span);
    return (uint16_t)((int64_t)rel * ABS_MAX / span);
}

static uint16_t pixel_to_abs_y(int y)
{
    int span = s_vs_h > 1 ? s_vs_h - 1 : 1;
    int rel = clamp_int(y - s_vs_y, 0, span);
    return (uint16_t)((int64_t)rel * ABS_MAX / span);
}

void hid_init(void)
{
    s_mtx = xSemaphoreCreateMutex();
    make_serial();

    /* esp_tinyusb 1.4.x：描述符必须通过配置结构体传入，回调由组件实现 */
    tinyusb_config_t cfg = {0};
    cfg.device_descriptor = &desc_device;
    cfg.configuration_descriptor = desc_configuration;
    cfg.string_descriptor = hid_string_desc;
    cfg.string_descriptor_count = 4;
    esp_err_t err = tinyusb_driver_install(&cfg);
    if (err != ESP_OK) {
        ESP_LOGE(TAG, "tinyusb_driver_install 失败: %s", esp_err_to_name(err));
        return;
    }
    ESP_LOGI(TAG, "USB HID 已启动 serial=%s", serial_str);
}

bool hid_ready(void) { return tud_mounted() && tud_hid_ready(); }

bool hid_is_active(void)
{
    if (!s_mtx) return false;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    bool active = s_mods || s_buttons;
    for (int i = 0; i < 6; i++) active = active || s_keys[i];
    xSemaphoreGive(s_mtx);
    return active;
}

/* ------------------------------------------------------------------------- */
/* 键盘                                                                       */
/* ------------------------------------------------------------------------- */

static void key_add_locked(uint8_t code)
{
    if (code >= 0xE0 && code <= 0xE7) {
        s_mods |= (uint8_t)(1u << (code - 0xE0));
        return;
    }
    for (int i = 0; i < 6; i++) {
        if (s_keys[i] == code) return;
    }
    for (int i = 0; i < 6; i++) {
        if (s_keys[i] == 0) { s_keys[i] = code; return; }
    }
}

static void key_remove_locked(uint8_t code)
{
    if (code >= 0xE0 && code <= 0xE7) {
        s_mods &= (uint8_t)~(1u << (code - 0xE0));
        return;
    }
    for (int i = 0; i < 6; i++) {
        if (s_keys[i] == code) s_keys[i] = 0;
    }
}

void hid_key_press(uint8_t mods, uint8_t key, uint32_t hold_ms)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    uint8_t saved_mods = s_mods;
    uint8_t saved_keys[6];
    memcpy(saved_keys, s_keys, 6);

    s_mods |= mods;
    if (key) key_add_locked(key);
    report_keyboard_locked();

    vTaskDelay(pdMS_TO_TICKS(hold_ms ? hold_ms : persona_hold_ms()));

    s_mods = saved_mods;
    memcpy(s_keys, saved_keys, 6);
    report_keyboard_locked();
    xSemaphoreGive(s_mtx);
}

void hid_key_down(uint8_t code)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    key_add_locked(code);
    report_keyboard_locked();
    xSemaphoreGive(s_mtx);
}

void hid_key_up(uint8_t code)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    key_remove_locked(code);
    report_keyboard_locked();
    xSemaphoreGive(s_mtx);
}

void hid_release_all(void)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    s_mods = 0;
    memset(s_keys, 0, sizeof(s_keys));
    s_buttons = 0;
    s_wheel = 0;
    report_keyboard_locked();
    report_mouse_locked();
    xSemaphoreGive(s_mtx);
}

/* ------------------------------------------------------------------------- */
/* 鼠标（绝对坐标）                                                           */
/* ------------------------------------------------------------------------- */

void hid_mouse_set_screen(int x, int y, int w, int h)
{
    if (!s_mtx) return;
    if (w <= 0 || h <= 0) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    s_vs_x = x;
    s_vs_y = y;
    s_vs_w = w;
    s_vs_h = h;
    xSemaphoreGive(s_mtx);
    ESP_LOGI(TAG, "虚拟桌面 x=%d y=%d w=%d h=%d", x, y, w, h);
}

void hid_mouse_abs(int x, int y)
{
    if (!s_mtx) return;
    uint16_t tx = pixel_to_abs_x(x);
    uint16_t ty = pixel_to_abs_y(y);

    xSemaphoreTake(s_mtx, portMAX_DELAY);
    uint16_t sx = s_abs_x;
    uint16_t sy = s_abs_y;
    int dx = (int)tx - (int)sx;
    int dy = (int)ty - (int)sy;
    int adx = dx < 0 ? -dx : dx;
    int ady = dy < 0 ? -dy : dy;
    int maxd = adx > ady ? adx : ady;

    /* 小位移直接到位；大位移分几步，避免瞬移抖动 */
    int steps = maxd / 1500 + 1;
    if (steps > 12) steps = 12;
    uint32_t per = persona_step_ms();

    for (int i = 1; i <= steps; i++) {
        s_abs_x = (uint16_t)((int)sx + dx * i / steps);
        s_abs_y = (uint16_t)((int)sy + dy * i / steps);
        if (i < steps && persona_jitter() > 0) {
            int j = persona_jitter();
            int jx = (int)(esp_random() % (2 * j + 1)) - j;
            int jy = (int)(esp_random() % (2 * j + 1)) - j;
            s_abs_x = (uint16_t)clamp_int((int)s_abs_x + jx, 0, ABS_MAX);
            s_abs_y = (uint16_t)clamp_int((int)s_abs_y + jy, 0, ABS_MAX);
        }
        if (i == steps) {
            s_abs_x = tx;
            s_abs_y = ty;
        }
        report_mouse_locked();
        if (i < steps) vTaskDelay(pdMS_TO_TICKS(per));
    }
    xSemaphoreGive(s_mtx);
}

void hid_mouse_rel(int dx, int dy)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    int vx = s_vs_w > 1 ? s_vs_w - 1 : 1;
    int vy = s_vs_h > 1 ? s_vs_h - 1 : 1;
    int nx = (int)s_abs_x + (int)((int64_t)dx * ABS_MAX / vx);
    int ny = (int)s_abs_y + (int)((int64_t)dy * ABS_MAX / vy);
    s_abs_x = (uint16_t)clamp_int(nx, 0, ABS_MAX);
    s_abs_y = (uint16_t)clamp_int(ny, 0, ABS_MAX);
    report_mouse_locked();
    xSemaphoreGive(s_mtx);
}

void hid_mouse_click(uint8_t button, int count)
{
    if (!s_mtx) return;
    if (count < 1) count = 1;
    if (count > 3) count = 3;

    for (int c = 0; c < count; c++) {
        xSemaphoreTake(s_mtx, portMAX_DELAY);
        s_buttons |= button;
        report_mouse_locked();
        vTaskDelay(pdMS_TO_TICKS(persona_hold_ms()));
        s_buttons &= (uint8_t)~button;
        report_mouse_locked();
        xSemaphoreGive(s_mtx);
        if (c + 1 < count) vTaskDelay(pdMS_TO_TICKS(90));
    }
}

void hid_mouse_wheel(int delta)
{
    if (!s_mtx || delta == 0) return;
    if (delta > 127) delta = 127;
    if (delta < -127) delta = -127;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    s_wheel = (int8_t)delta;
    report_mouse_locked();
    xSemaphoreGive(s_mtx);
}

void hid_set_persona(const char *level)
{
    if (!level) return;
    if (strcasecmp(level, "safe") == 0) s_persona = PERSONA_SAFE;
    else if (strcasecmp(level, "fast") == 0) s_persona = PERSONA_FAST;
    else s_persona = PERSONA_STANDARD;
    ESP_LOGI(TAG, "persona=%s", hid_persona_name());
}

const char *hid_persona_name(void)
{
    switch (s_persona) {
        case PERSONA_SAFE: return "safe";
        case PERSONA_FAST: return "fast";
        default: return "standard";
    }
}

const char *hid_serial(void)
{
    return serial_str;
}

/* ------------------------------------------------------------------------- */
/* 名称映射                                                                   */
/* ------------------------------------------------------------------------- */

uint8_t hid_modifier_bit(const char *name)
{
    if (!name) return 0;
    if (!strcasecmp(name, "ctrl") || !strcasecmp(name, "control")) return 0x01;
    if (!strcasecmp(name, "shift")) return 0x02;
    if (!strcasecmp(name, "alt")) return 0x04;
    if (!strcasecmp(name, "gui") || !strcasecmp(name, "win") || !strcasecmp(name, "meta")) return 0x08;
    if (!strcasecmp(name, "rctrl")) return 0x10;
    if (!strcasecmp(name, "rshift")) return 0x20;
    if (!strcasecmp(name, "ralt")) return 0x40;
    if (!strcasecmp(name, "rgui")) return 0x80;
    return 0;
}

uint8_t hid_mouse_button_bit(const char *name)
{
    if (!name) return 0x01;
    if (!strcasecmp(name, "right")) return 0x02;
    if (!strcasecmp(name, "middle")) return 0x04;
    return 0x01;
}

uint8_t hid_keycode_from_name(const char *name)
{
    if (!name || !name[0]) return 0;
    if (!name[1]) {
        char c = (char)toupper((unsigned char)name[0]);
        if (c >= 'A' && c <= 'Z') return (uint8_t)(0x04 + (c - 'A'));
        if (c >= '1' && c <= '9') return (uint8_t)(0x1E + (c - '1'));
        if (c == '0') return 0x27;
        switch (c) {
            case '-': return 0x2D;
            case '=': return 0x2E;
            case '[': return 0x2F;
            case ']': return 0x30;
            case '\\': return 0x31;
            case ';': return 0x33;
            case '\'': return 0x34;
            case '`': return 0x35;
            case ',': return 0x36;
            case '.': return 0x37;
            case '/': return 0x38;
            case ' ': return 0x2C;
            default: return 0;
        }
    }

    static const struct { const char *n; uint8_t code; } map[] = {
        {"ENTER", 0x28}, {"RETURN", 0x28}, {"ESC", 0x29}, {"ESCAPE", 0x29},
        {"BACKSPACE", 0x2A}, {"TAB", 0x2B}, {"SPACE", 0x2C},
        {"CAPSLOCK", 0x39}, {"DELETE", 0x4C}, {"INSERT", 0x49},
        {"HOME", 0x4A}, {"END", 0x4D}, {"PAGEUP", 0x4B}, {"PAGEDOWN", 0x4E},
        {"RIGHT", 0x4F}, {"LEFT", 0x50}, {"DOWN", 0x51}, {"UP", 0x52},
        {"PRINTSCREEN", 0x46}, {"PAUSE", 0x48},
        {"CTRL", 0xE0}, {"SHIFT", 0xE1}, {"ALT", 0xE2}, {"GUI", 0xE3},
        {"WIN", 0xE3}, {"RCTRL", 0xE4}, {"RSHIFT", 0xE5}, {"RALT", 0xE6}, {"RGUI", 0xE7},
    };
    for (size_t i = 0; i < sizeof(map) / sizeof(map[0]); i++) {
        if (!strcasecmp(name, map[i].n)) return map[i].code;
    }
    if ((name[0] == 'F' || name[0] == 'f') && isdigit((unsigned char)name[1])) {
        int n = atoi(name + 1);
        if (n >= 1 && n <= 12) return (uint8_t)(0x3A + n - 1);
    }
    return 0;
}
