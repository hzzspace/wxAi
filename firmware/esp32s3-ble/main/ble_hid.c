/*
 * BLE HID 后端（iPhone 用）：Bluetooth LE + HID over GATT（Bluedroid esp_hidd）。
 *
 * 与 USB 版 hid.c 暴露同一套 hid_* 接口，main.c / protocol.c 不用改。
 * - 键盘：Report ID 1，8 字节（mods + 保留 + 6 键）
 * - 鼠标：Report ID 2，4 字节（按键 + dx + dy + wheel），相对位移
 *
 * 注意：iOS 的 BLE 鼠标是相对指针（带加速），绝对坐标只能近似换算成增量；
 * 精确点按最终仍以 PC 截屏闭环校验为准。
 */

#include "hid.h"

#include <stdio.h>
#include <string.h>
#include <strings.h>

#include "esp_efuse.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#include "esp_hid_gap.h"
#include "esp_hid_common.h"
#include "esp_hidd.h"
#include "esp_hidd_gatts.h"
#include "esp_gatts_api.h"

static const char *TAG = "wxai.ble";

/* esp_hid_gap.c 在配对完成后会调用它（示例里用于启动串口演示任务）。
   我们由 TCP 驱动，不需要演示任务，提供空实现即可。 */
void ble_hid_task_start_up(void) {}

#define REPORT_ID_KEYBOARD 1
#define REPORT_ID_MOUSE 2
#define ABS_MAX 32767

/* 组合报告描述符：键盘(ID1) + 相对鼠标(ID2) */
static const uint8_t comboReportMap[] = {
    /* ---- Keyboard ---- */
    0x05, 0x01,        /* Usage Page (Generic Desktop) */
    0x09, 0x06,        /* Usage (Keyboard) */
    0xA1, 0x01,        /* Collection (Application) */
    0x85, REPORT_ID_KEYBOARD,
    0x05, 0x07,        /*   Usage Page (Keyboard/Keypad) */
    0x19, 0xE0,        /*   Usage Minimum (224) */
    0x29, 0xE7,        /*   Usage Maximum (231) */
    0x15, 0x00,        /*   Logical Minimum (0) */
    0x25, 0x01,        /*   Logical Maximum (1) */
    0x75, 0x01,        /*   Report Size (1) */
    0x95, 0x08,        /*   Report Count (8) */
    0x81, 0x02,        /*   Input (Data,Var,Abs) */
    0x95, 0x01,        /*   Report Count (1) */
    0x75, 0x08,        /*   Report Size (8) */
    0x81, 0x01,        /*   Input (Const) */
    0x95, 0x06,        /*   Report Count (6) */
    0x75, 0x08,        /*   Report Size (8) */
    0x15, 0x00,        /*   Logical Minimum (0) */
    0x25, 0x65,        /*   Logical Maximum (101) */
    0x05, 0x07,        /*   Usage Page (Keyboard/Keypad) */
    0x19, 0x00,        /*   Usage Minimum (0) */
    0x29, 0x65,        /*   Usage Maximum (101) */
    0x81, 0x00,        /*   Input (Data,Array) */
    0xC0,              /* End Collection */

    /* ---- Mouse (relative) ---- */
    0x05, 0x01,        /* Usage Page (Generic Desktop) */
    0x09, 0x02,        /* Usage (Mouse) */
    0xA1, 0x01,        /* Collection (Application) */
    0x85, REPORT_ID_MOUSE,
    0x09, 0x01,        /*   Usage (Pointer) */
    0xA1, 0x00,        /*   Collection (Physical) */
    0x05, 0x09,        /*     Usage Page (Button) */
    0x19, 0x01,        /*     Usage Minimum (1) */
    0x29, 0x03,        /*     Usage Maximum (3) */
    0x15, 0x00,        /*     Logical Minimum (0) */
    0x25, 0x01,        /*     Logical Maximum (1) */
    0x95, 0x03,        /*     Report Count (3) */
    0x75, 0x01,        /*     Report Size (1) */
    0x81, 0x02,        /*     Input (Data,Var,Abs) */
    0x95, 0x01,        /*     Report Count (1) */
    0x75, 0x05,        /*     Report Size (5) */
    0x81, 0x03,        /*     Input (Cnst,Var,Abs) */
    0x05, 0x01,        /*     Usage Page (Generic Desktop) */
    0x09, 0x30,        /*     Usage (X) */
    0x09, 0x31,        /*     Usage (Y) */
    0x09, 0x38,        /*     Usage (Wheel) */
    0x15, 0x81,        /*     Logical Minimum (-127) */
    0x25, 0x7F,        /*     Logical Maximum (127) */
    0x75, 0x08,        /*     Report Size (8) */
    0x95, 0x03,        /*     Report Count (3) */
    0x81, 0x06,        /*     Input (Data,Var,Rel) */
    0xC0,              /*   End Collection */
    0xC0,              /* End Collection */
};

static esp_hid_raw_report_map_t s_report_maps[] = {
    { .data = comboReportMap, .len = sizeof(comboReportMap) },
};

static char s_serial[16] = "WXAI-000000";

static esp_hid_device_config_t s_hid_config = {
    .vendor_id = 0x16C0,
    .product_id = 0x05DF,
    .version = 0x0100,
    .device_name = "wxAi HID",
    .manufacturer_name = "wxAi",
    .serial_number = s_serial,
    .report_maps = s_report_maps,
    .report_maps_len = 1,
};

typedef enum { PERSONA_SAFE, PERSONA_STANDARD, PERSONA_FAST } persona_t;

static SemaphoreHandle_t s_mtx;
static esp_hidd_dev_t *s_dev;
static volatile bool s_connected;
static uint8_t s_mods;
static uint8_t s_keys[6];
static uint8_t s_buttons;
static persona_t s_persona = PERSONA_STANDARD;

/* 目标屏（PC 通过 screen 命令告知，默认 iPhone 12） */
static int s_vs_w = 1170;
static int s_vs_h = 2532;
static int s_last_px_x = 585;
static int s_last_px_y = 1266;

static uint32_t persona_hold_ms(void)
{
    switch (s_persona) {
        case PERSONA_SAFE: return 90;
        case PERSONA_FAST: return 25;
        default: return 55;
    }
}

static void make_serial(void)
{
    uint8_t mac[6] = {0};
    esp_efuse_mac_get_default(mac);
    snprintf(s_serial, sizeof(s_serial), "WXAI-%02X%02X%02X", mac[3], mac[4], mac[5]);
}

static void report_kb_locked(void)
{
    if (!s_dev || !s_connected) return;
    uint8_t rep[8] = {s_mods, 0, 0, 0, 0, 0, 0, 0};
    memcpy(rep + 2, s_keys, 6);
    esp_hidd_dev_input_set(s_dev, 0, REPORT_ID_KEYBOARD, rep, sizeof(rep));
}

static void mouse_send(int buttons, int dx, int dy, int wheel)
{
    if (!s_dev || !s_connected) return;
    uint8_t rep[4];
    do {
        int sx = dx > 127 ? 127 : (dx < -127 ? -127 : dx);
        int sy = dy > 127 ? 127 : (dy < -127 ? -127 : dy);
        rep[0] = (uint8_t)buttons;
        rep[1] = (uint8_t)(int8_t)sx;
        rep[2] = (uint8_t)(int8_t)sy;
        rep[3] = 0;
        esp_hidd_dev_input_set(s_dev, 0, REPORT_ID_MOUSE, rep, sizeof(rep));
        dx -= sx;
        dy -= sy;
        if (dx || dy) vTaskDelay(pdMS_TO_TICKS(3));
    } while (dx || dy);

    if (wheel) {
        if (wheel > 127) wheel = 127;
        if (wheel < -127) wheel = -127;
        rep[0] = (uint8_t)buttons;
        rep[1] = 0;
        rep[2] = 0;
        rep[3] = (uint8_t)(int8_t)wheel;
        esp_hidd_dev_input_set(s_dev, 0, REPORT_ID_MOUSE, rep, sizeof(rep));
    }
}

static void on_hidd_event(void *arg, esp_event_base_t base, int32_t id, void *event_data)
{
    (void)arg;
    (void)base;
    (void)event_data;
    esp_hidd_event_t event = (esp_hidd_event_t)id;

    switch (event) {
        case ESP_HIDD_START_EVENT:
            ESP_LOGI(TAG, "HID 已启动，开始 BLE 广播");
            esp_hid_ble_gap_adv_start();
            break;
        case ESP_HIDD_CONNECT_EVENT:
            s_connected = true;
            ESP_LOGI(TAG, "BLE 主机已连接");
            break;
        case ESP_HIDD_DISCONNECT_EVENT:
            s_connected = false;
            ESP_LOGW(TAG, "BLE 断开，重新广播");
            esp_hid_ble_gap_adv_start();
            break;
        case ESP_HIDD_OUTPUT_EVENT:
            break;
        default:
            break;
    }
}

void hid_init(void)
{
    s_mtx = xSemaphoreCreateMutex();
    make_serial();

    esp_err_t ret = esp_hid_gap_init(HIDD_BLE_MODE);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "esp_hid_gap_init 失败: %s", esp_err_to_name(ret));
        return;
    }

    esp_ble_gatts_register_callback(esp_hidd_gatts_event_handler);
    ret = esp_hid_ble_gap_adv_init(ESP_HID_APPEARANCE_KEYBOARD, s_hid_config.device_name);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "BLE 广播初始化失败: %s", esp_err_to_name(ret));
        return;
    }
    ret = esp_hidd_dev_init(&s_hid_config, ESP_HID_TRANSPORT_BLE, on_hidd_event, &s_dev);
    if (ret != ESP_OK) {
        ESP_LOGE(TAG, "HID 设备初始化失败: %s", esp_err_to_name(ret));
        return;
    }
    ESP_LOGI(TAG, "BLE HID 就绪 name=%s serial=%s", s_hid_config.device_name, s_serial);
}

bool hid_ready(void)
{
    return s_dev != NULL && s_connected;
}

bool hid_is_active(void)
{
    if (!s_mtx) return false;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    bool active = s_mods || s_buttons;
    for (int i = 0; i < 6; i++) active = active || s_keys[i];
    xSemaphoreGive(s_mtx);
    return active;
}

/* ---- 键盘 ---- */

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
    report_kb_locked();

    vTaskDelay(pdMS_TO_TICKS(hold_ms ? hold_ms : persona_hold_ms()));

    s_mods = saved_mods;
    memcpy(s_keys, saved_keys, 6);
    report_kb_locked();
    xSemaphoreGive(s_mtx);
}

void hid_key_down(uint8_t code)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    key_add_locked(code);
    report_kb_locked();
    xSemaphoreGive(s_mtx);
}

void hid_key_up(uint8_t code)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    key_remove_locked(code);
    report_kb_locked();
    xSemaphoreGive(s_mtx);
}

void hid_release_all(void)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    s_mods = 0;
    memset(s_keys, 0, sizeof(s_keys));
    s_buttons = 0;
    report_kb_locked();
    mouse_send(0, 0, 0, 0);
    xSemaphoreGive(s_mtx);
}

/* ---- 鼠标 ---- */

void hid_mouse_set_screen(int x, int y, int w, int h)
{
    (void)x;
    (void)y;
    if (w <= 0 || h <= 0) return;
    s_vs_w = w;
    s_vs_h = h;
    s_last_px_x = w / 2;
    s_last_px_y = h / 2;
    ESP_LOGI(TAG, "目标屏 w=%d h=%d", w, h);
}

void hid_mouse_abs(int x, int y)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    int dx = x - s_last_px_x;
    int dy = y - s_last_px_y;
    s_last_px_x = x;
    s_last_px_y = y;
    mouse_send(s_buttons, dx, dy, 0);
    xSemaphoreGive(s_mtx);
}

void hid_mouse_rel(int dx, int dy)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    s_last_px_x += dx;
    s_last_px_y += dy;
    mouse_send(s_buttons, dx, dy, 0);
    xSemaphoreGive(s_mtx);
}

void hid_mouse_home(void)
{
    if (!s_mtx) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    /* 连续快速推向右上：iOS 指针会在屏幕边缘停住，多次推一定到角落 */
    for (int i = 0; i < 28; i++) {
        mouse_send(0, 127, -127, 0);
        vTaskDelay(pdMS_TO_TICKS(10));
    }
    vTaskDelay(pdMS_TO_TICKS(90));
    /* 回到角落内几像素，避免指针一半在屏幕外点不中 */
    mouse_send(0, -6, 6, 0);
    s_last_px_x = 0;
    s_last_px_y = 0;
    vTaskDelay(pdMS_TO_TICKS(60));
    xSemaphoreGive(s_mtx);
}

void hid_mouse_slow(int dx, int dy, int step, int delay_ms)
{
    if (!s_mtx) return;
    if (step < 1) step = 8;
    if (step > 64) step = 64;
    if (delay_ms < 4) delay_ms = 4;
    if (delay_ms > 40) delay_ms = 40;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    while (dx != 0 || dy != 0) {
        int sx = 0, sy = 0;
        if (dx > 0) { sx = dx > step ? step : dx; }
        else if (dx < 0) { sx = dx < -step ? -step : dx; }
        if (dy > 0) { sy = dy > step ? step : dy; }
        else if (dy < 0) { sy = dy < -step ? -step : dy; }
        mouse_send(0, sx, sy, 0);
        s_last_px_x += sx;
        s_last_px_y += sy;
        dx -= sx;
        dy -= sy;
        vTaskDelay(pdMS_TO_TICKS(delay_ms));
    }
    xSemaphoreGive(s_mtx);
}

void hid_mouse_press(uint16_t hold_ms)
{
    if (!s_mtx) return;
    if (hold_ms < 100) hold_ms = 100;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    s_buttons |= 0x01;
    mouse_send(s_buttons, 0, 0, 0);
    vTaskDelay(pdMS_TO_TICKS(hold_ms));
    s_buttons &= (uint8_t)~0x01;
    mouse_send(s_buttons, 0, 0, 0);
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
        mouse_send(s_buttons, 0, 0, 0);
        vTaskDelay(pdMS_TO_TICKS(persona_hold_ms()));
        s_buttons &= (uint8_t)~button;
        mouse_send(s_buttons, 0, 0, 0);
        xSemaphoreGive(s_mtx);
        if (c + 1 < count) vTaskDelay(pdMS_TO_TICKS(90));
    }
}

void hid_mouse_wheel(int delta)
{
    if (!s_mtx || delta == 0) return;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    mouse_send(s_buttons, 0, 0, delta);
    xSemaphoreGive(s_mtx);
}

void hid_mouse_drag(int dx, int dy, int step, int delay_ms)
{
    if (!s_mtx) return;
    if (step < 1) step = 8;
    if (step > 64) step = 64;
    if (delay_ms < 4) delay_ms = 4;
    if (delay_ms > 40) delay_ms = 40;
    xSemaphoreTake(s_mtx, portMAX_DELAY);
    s_buttons |= 0x01;
    mouse_send(s_buttons, 0, 0, 0);
    vTaskDelay(pdMS_TO_TICKS(40));
    while (dx != 0 || dy != 0) {
        int sx = 0, sy = 0;
        if (dx > 0) { sx = dx > step ? step : dx; }
        else if (dx < 0) { sx = dx < -step ? -step : dx; }
        if (dy > 0) { sy = dy > step ? step : dy; }
        else if (dy < 0) { sy = dy < -step ? -step : dy; }
        mouse_send(s_buttons, sx, sy, 0);
        s_last_px_x += sx;
        s_last_px_y += sy;
        dx -= sx;
        dy -= sy;
        vTaskDelay(pdMS_TO_TICKS(delay_ms));
    }
    vTaskDelay(pdMS_TO_TICKS(60));
    s_buttons &= (uint8_t)~0x01;
    mouse_send(s_buttons, 0, 0, 0);
    xSemaphoreGive(s_mtx);
}

/* ---- persona / 序列号 ---- */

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
    return s_serial;
}
