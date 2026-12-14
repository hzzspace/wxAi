/*
 * wxAi ESP32-S3 BLE HID 固件（USB 串口版）
 *
 * 链路：
 *   PC ──USB(COM5, UART0)──▶ 本固件 ──BLE HID──▶ iPhone
 *
 * 串口协议：一行一个 JSON，前缀 "WXAI "，例如
 *   PC →  WXAI {"cmd":"status","token":"..."}
 *   设备 → WXAI {"ok":true,"mounted":true,...}
 * 日志也是 UART0 文本，PC 只解析以 "WXAI " 开头的行。
 */

#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "cJSON.h"
#include "driver/uart.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

#include "hid.h"

#if defined(__has_include)
#  if __has_include("wifi_creds.h")
#    include "wifi_creds.h"
#  endif
#endif
#ifndef WXAI_TOKEN_STR
#define WXAI_TOKEN_STR CONFIG_WXAI_TOKEN
#endif

static const char *TAG = "wxai.main";

#define UART_PORT UART_NUM_0
#define CMD_PREFIX "WXAI "
#define LINE_MAX 4096
#define IDLE_RELEASE_MS CONFIG_WXAI_IDLE_RELEASE_MS

static volatile int64_t s_last_cmd_ms;

static int64_t now_ms(void) { return esp_timer_get_time() / 1000; }

static void send_obj(cJSON *obj)
{
    char *text = cJSON_PrintUnformatted(obj);
    if (text) {
        printf("WXAI %s\n", text);
        cJSON_free(text);
    }
}

static void ack_ok(void)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    send_obj(o);
    cJSON_Delete(o);
}

static void ack_err(const char *err)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", false);
    cJSON_AddStringToObject(o, "err", err);
    send_obj(o);
    cJSON_Delete(o);
}

static bool token_ok(cJSON *root)
{
    const char *want = WXAI_TOKEN_STR;
    if (!want || !want[0]) {
        return true;
    }
    cJSON *tok = cJSON_GetObjectItemCaseSensitive(root, "token");
    return cJSON_IsString(tok) && strcmp(tok->valuestring, want) == 0;
}

static int jint(cJSON *root, const char *key, int def)
{
    cJSON *it = cJSON_GetObjectItemCaseSensitive(root, key);
    return cJSON_IsNumber(it) ? it->valueint : def;
}

static const char *jstr(cJSON *root, const char *key, const char *def)
{
    cJSON *it = cJSON_GetObjectItemCaseSensitive(root, key);
    return cJSON_IsString(it) ? it->valuestring : def;
}

static uint8_t mods_from(cJSON *root)
{
    uint8_t mods = 0;
    cJSON *arr = cJSON_GetObjectItemCaseSensitive(root, "mods");
    if (cJSON_IsArray(arr)) {
        cJSON *it = NULL;
        cJSON_ArrayForEach(it, arr) {
            if (cJSON_IsString(it)) {
                mods |= hid_modifier_bit(it->valuestring);
            }
        }
    }
    return mods;
}

static void handle(cJSON *root)
{
    const char *cmd = jstr(root, "cmd", "");

    if (strcmp(cmd, "hello") == 0) {
        if (!token_ok(root)) {
            ack_err("auth");
            return;
        }
        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddStringToObject(o, "device", "wxai-esp32s3");
        cJSON_AddStringToObject(o, "fw", "0.3.0-serial");
        cJSON_AddStringToObject(o, "persona", hid_persona_name());
        cJSON_AddBoolToObject(o, "mounted", hid_ready());
        send_obj(o);
        cJSON_Delete(o);
        s_last_cmd_ms = now_ms();
        return;
    }
    if (strcmp(cmd, "ping") == 0) {
        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddNumberToObject(o, "uptimeMs", (double)now_ms());
        send_obj(o);
        cJSON_Delete(o);
        return;
    }
    if (!token_ok(root)) {
        ack_err("auth");
        return;
    }
    s_last_cmd_ms = now_ms();

    if (strcmp(cmd, "status") == 0) {
        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddStringToObject(o, "persona", hid_persona_name());
        cJSON_AddBoolToObject(o, "mounted", hid_ready());
        cJSON_AddBoolToObject(o, "active", hid_is_active());
        cJSON_AddStringToObject(o, "account", "serial");
        cJSON_AddNumberToObject(o, "uptimeMs", (double)now_ms());
        send_obj(o);
        cJSON_Delete(o);
    } else if (strcmp(cmd, "persona") == 0) {
        hid_set_persona(jstr(root, "level", "standard"));
        ack_ok();
    } else if (strcmp(cmd, "screen") == 0) {
        hid_mouse_set_screen(jint(root, "x", 0), jint(root, "y", 0),
                             jint(root, "w", 1170), jint(root, "h", 2532));
        ack_ok();
    } else if (strcmp(cmd, "move") == 0) {
        int x = jint(root, "x", 0);
        int y = jint(root, "y", 0);
        cJSON *a = cJSON_GetObjectItemCaseSensitive(root, "abs");
        bool abs = cJSON_IsBool(a) ? cJSON_IsTrue(a) : true;
        if (abs) {
            hid_mouse_abs(x, y);
        } else {
            hid_mouse_rel(x, y);
        }
        ack_ok();
    } else if (strcmp(cmd, "move_rel") == 0) {
        hid_mouse_rel(jint(root, "dx", 0), jint(root, "dy", 0));
        ack_ok();
    } else if (strcmp(cmd, "home") == 0) {
        hid_mouse_home();
        ack_ok();
    } else if (strcmp(cmd, "move_slow") == 0) {
        hid_mouse_slow(jint(root, "dx", 0), jint(root, "dy", 0),
                       jint(root, "step", 8), jint(root, "delay", 12));
        ack_ok();
    } else if (strcmp(cmd, "press") == 0) {
        hid_mouse_press((uint16_t)jint(root, "hold", 800));
        ack_ok();
    } else if (strcmp(cmd, "click") == 0) {
        hid_mouse_click(hid_mouse_button_bit(jstr(root, "button", "left")), jint(root, "count", 1));
        ack_ok();
    } else if (strcmp(cmd, "wheel") == 0) {
        hid_mouse_wheel(jint(root, "delta", 0));
        ack_ok();
    } else if (strcmp(cmd, "drag") == 0) {
        hid_mouse_drag(jint(root, "dx", 0), jint(root, "dy", 0),
                       jint(root, "step", 32), jint(root, "delay", 8));
        ack_ok();
    } else if (strcmp(cmd, "key") == 0) {
        uint8_t code = hid_keycode_from_name(jstr(root, "code", ""));
        if (!code) {
            ack_err("unknown key");
            return;
        }
        int hold = jint(root, "hold", 0);
        hid_key_press(mods_from(root), code, (uint32_t)(hold > 0 ? hold : 0));
        ack_ok();
    } else if (strcmp(cmd, "key_down") == 0) {
        uint8_t code = hid_keycode_from_name(jstr(root, "code", ""));
        if (!code) {
            ack_err("unknown key");
            return;
        }
        hid_key_down(code);
        ack_ok();
    } else if (strcmp(cmd, "key_up") == 0) {
        uint8_t code = hid_keycode_from_name(jstr(root, "code", ""));
        if (!code) {
            ack_err("unknown key");
            return;
        }
        hid_key_up(code);
        ack_ok();
    } else if (strcmp(cmd, "release_all") == 0) {
        hid_release_all();
        ack_ok();
    } else {
        ack_err("unknown cmd");
    }
}

static void serial_task(void *arg)
{
    (void)arg;
    static char line[LINE_MAX];
    size_t len = 0;
    uint8_t ch = 0;
    while (true) {
        int n = uart_read_bytes(UART_PORT, &ch, 1, pdMS_TO_TICKS(100));
        if (n <= 0) {
            continue;
        }
        if (ch == '\n' || ch == '\r') {
            if (len > 0) {
                line[len] = '\0';
                if (strncmp(line, CMD_PREFIX, 5) == 0) {
                    cJSON *root = cJSON_Parse(line + 5);
                    if (root) {
                        handle(root);
                        cJSON_Delete(root);
                    }
                }
                len = 0;
            }
        } else if (len < sizeof(line) - 1) {
            line[len++] = (char)ch;
        } else {
            len = 0;  /* 超长行丢弃 */
        }
    }
}

static void idle_task(void *arg)
{
    (void)arg;
    while (true) {
        if (hid_is_active() && now_ms() - s_last_cmd_ms > IDLE_RELEASE_MS) {
            ESP_LOGW(TAG, "空闲 %lld ms，释放所有按键", (long long)(now_ms() - s_last_cmd_ms));
            hid_release_all();
        }
        vTaskDelay(pdMS_TO_TICKS(500));
    }
}

static void serial_init(void)
{
    uart_config_t cfg = {
        .baud_rate = 115200,
        .data_bits = UART_DATA_8_BITS,
        .parity = UART_PARITY_DISABLE,
        .stop_bits = UART_STOP_BITS_1,
        .flow_ctrl = UART_HW_FLOWCTRL_DISABLE,
        .source_clk = UART_SCLK_DEFAULT,
    };
    uart_param_config(UART_PORT, &cfg);
    uart_set_pin(UART_PORT, UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE,
                 UART_PIN_NO_CHANGE, UART_PIN_NO_CHANGE);
    uart_driver_install(UART_PORT, 8192, 8192, 0, NULL, 0);
}

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    ESP_LOGI(TAG, "wxAi ESP32-S3 BLE HID（USB 串口版）启动");

    hid_init();
    hid_set_persona(CONFIG_WXAI_PERSONA);
    hid_release_all();
    s_last_cmd_ms = now_ms();

    serial_init();
    xTaskCreate(serial_task, "serial_cmd", 8192, NULL, 6, NULL);
    xTaskCreate(idle_task, "idle", 3072, NULL, 3, NULL);

    ESP_LOGI(TAG, "串口指令就绪（115200, WXAI 前缀）；BLE HID name=%s", CONFIG_WXAI_HID_NAME);
}
