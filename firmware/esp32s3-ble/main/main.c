/*
 * wxAi ESP32-S3 USB HID 桥。
 *
 * 架构：PC(agent-pc) ──WiFi/TCP──▶ 本固件 ──USB HID──▶ Windows/微信
 *
 * 职责：
 * - 只执行「移动 / 点击 / 按键 / 粘贴」这类原子动作，不理解业务；
 * - 每条命令必须带 token；ACK 原样带回 seq，PC 据此确认；
 * - 断链、空闲超时、看门狗都会 release_all，避免按键卡死；
 * - 键盘鼠标动作之间加入 persona 抖动，降低机械特征。
 *
 * 不做什么：不联外网、不存消息内容、不跳过 token。
 */

#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "cJSON.h"
#include "esp_log.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lwip/inet.h"
#include "lwip/netdb.h"
#include "lwip/sockets.h"
#include "nvs_flash.h"
#include "sdkconfig.h"

#include "hid.h"
#include "protocol.h"
#include "wifi.h"

/* 本地凭据（gitignore）：WiFi 与共享 token 覆盖 Kconfig，避免进公开仓库。 */
#if defined(__has_include)
#  if __has_include("wifi_creds.h")
#    include "wifi_creds.h"
#  endif
#endif
#ifndef WXAI_TOKEN_STR
#define WXAI_TOKEN_STR CONFIG_WXAI_TOKEN
#endif

static const char *TAG = "wxai.main";

#define RX_CAP (WXAI_MAX_PAYLOAD + WXAI_FRAME_OVERHEAD + 512)
#define TX_CAP (WXAI_MAX_PAYLOAD + WXAI_FRAME_OVERHEAD)
#define IDLE_RELEASE_MS CONFIG_WXAI_IDLE_RELEASE_MS
#define WATCHDOG_PERIOD_MS 500

static int s_sock = -1;
static volatile int64_t s_last_rx_ms;
static char s_account[40] = "";

/* ------------------------------------------------------------------------- */
/* 工具                                                                       */
/* ------------------------------------------------------------------------- */

static int64_t now_ms(void)
{
    return esp_timer_get_time() / 1000;
}

static bool token_ok(cJSON *root)
{
    const char *want = WXAI_TOKEN_STR;
    if (!want || !want[0]) {
        return true;  /* 未配置 token：仅限隔离实验网，README 已警告 */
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

static bool send_all(int sock, const uint8_t *buf, size_t len)
{
    size_t off = 0;
    while (off < len) {
        int n = send(sock, buf + off, len - off, 0);
        if (n <= 0) {
            if (errno == EINTR) continue;
            return false;
        }
        off += (size_t)n;
    }
    return true;
}

static void send_frame(int sock, uint8_t type, uint16_t seq, cJSON *body)
{
    char *text = NULL;
    if (body) {
        text = cJSON_PrintUnformatted(body);
    }
    uint8_t tx[TX_CAP];
    int len = wxai_frame_encode(type, seq, (const uint8_t *)(text ? text : ""),
                                (uint16_t)(text ? strlen(text) : 0), tx, sizeof(tx));
    if (len > 0) {
        send_all(sock, tx, (size_t)len);
    }
    if (text) cJSON_free(text);
}

static void send_ack(int sock, uint16_t seq, cJSON *body)
{
    send_frame(sock, WXAI_TYPE_ACK, seq, body);
}

static void ack_ok(int sock, uint16_t seq)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", true);
    send_ack(sock, seq, o);
    cJSON_Delete(o);
}

static void ack_err(int sock, uint16_t seq, const char *err)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddBoolToObject(o, "ok", false);
    cJSON_AddStringToObject(o, "err", err);
    send_ack(sock, seq, o);
    cJSON_Delete(o);
}

/* ------------------------------------------------------------------------- */
/* 命令                                                                       */
/* ------------------------------------------------------------------------- */

static void do_move(cJSON *root)
{
    int x = jint(root, "x", 0);
    int y = jint(root, "y", 0);
    bool abs = true;
    cJSON *a = cJSON_GetObjectItemCaseSensitive(root, "abs");
    if (cJSON_IsBool(a)) abs = cJSON_IsTrue(a);
    if (abs) {
        hid_mouse_abs(x, y);
    } else {
        hid_mouse_rel(x, y);
    }
}

static void do_click(cJSON *root)
{
    uint8_t bit = hid_mouse_button_bit(jstr(root, "button", "left"));
    int count = jint(root, "count", 1);
    hid_mouse_click(bit, count);
}

static uint8_t mods_from(cJSON *root)
{
    uint8_t mods = 0;
    cJSON *arr = cJSON_GetObjectItemCaseSensitive(root, "mods");
    if (cJSON_IsArray(arr)) {
        cJSON *it = NULL;
        cJSON_ArrayForEach(it, arr) {
            if (cJSON_IsString(it)) mods |= hid_modifier_bit(it->valuestring);
        }
    }
    return mods;
}

static void do_key(cJSON *root)
{
    uint8_t code = hid_keycode_from_name(jstr(root, "code", ""));
    if (!code) {
        ESP_LOGW(TAG, "未知按键：%s", jstr(root, "code", "?"));
        return;
    }
    int hold = jint(root, "hold", 0);
    hid_key_press(mods_from(root), code, (uint32_t)(hold > 0 ? hold : 0));
}

static void dispatch(int sock, const wxai_frame_t *f)
{
    cJSON *root = cJSON_ParseWithLength((const char *)f->payload, f->len);
    if (!root) {
        ack_err(sock, f->seq, "bad json");
        return;
    }
    const char *cmd = jstr(root, "cmd", "");

    if (strcmp(cmd, "hello") == 0) {
        if (!token_ok(root)) {
            ack_err(sock, f->seq, "auth");
            cJSON_Delete(root);
            ESP_LOGE(TAG, "hello token 不匹配，拒绝会话");
            shutdown(sock, SHUT_RDWR);
            return;
        }
        const char *acc = jstr(root, "account", "");
        strncpy(s_account, acc, sizeof(s_account) - 1);
        s_account[sizeof(s_account) - 1] = 0;

        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddStringToObject(o, "device", "wxai-esp32s3");
        cJSON_AddStringToObject(o, "fw", "0.1.0");
        cJSON_AddStringToObject(o, "persona", hid_persona_name());
        cJSON_AddBoolToObject(o, "mounted", hid_ready());
        send_ack(sock, f->seq, o);
        cJSON_Delete(o);
        ESP_LOGI(TAG, "hello account=%s mounted=%d", s_account, hid_ready());
        cJSON_Delete(root);
        return;
    }

    /* ping 允许未鉴权，便于网线/链路排查 */
    if (strcmp(cmd, "ping") == 0) {
        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddNumberToObject(o, "uptimeMs", (double)now_ms());
        send_ack(sock, f->seq, o);
        cJSON_Delete(o);
        cJSON_Delete(root);
        return;
    }

    if (!token_ok(root)) {
        ack_err(sock, f->seq, "auth");
        cJSON_Delete(root);
        ESP_LOGE(TAG, "命令 %s token 不匹配", cmd);
        return;
    }

    if (strcmp(cmd, "status") == 0) {
        cJSON *o = cJSON_CreateObject();
        cJSON_AddBoolToObject(o, "ok", true);
        cJSON_AddStringToObject(o, "persona", hid_persona_name());
        cJSON_AddBoolToObject(o, "mounted", hid_ready());
        cJSON_AddBoolToObject(o, "active", hid_is_active());
        cJSON_AddStringToObject(o, "account", s_account);
        cJSON_AddNumberToObject(o, "uptimeMs", (double)now_ms());
        send_ack(sock, f->seq, o);
        cJSON_Delete(o);
    } else if (strcmp(cmd, "persona") == 0) {
        hid_set_persona(jstr(root, "level", "standard"));
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "screen") == 0) {
        hid_mouse_set_screen(jint(root, "x", 0), jint(root, "y", 0),
                             jint(root, "w", 1920), jint(root, "h", 1080));
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "move") == 0) {
        do_move(root);
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "move_rel") == 0) {
        hid_mouse_rel(jint(root, "dx", 0), jint(root, "dy", 0));
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "click") == 0) {
        do_click(root);
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "wheel") == 0) {
        hid_mouse_wheel(jint(root, "delta", 0));
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "key") == 0) {
        do_key(root);
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "key_down") == 0) {
        uint8_t code = hid_keycode_from_name(jstr(root, "code", ""));
        if (code) hid_key_down(code);
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "key_up") == 0) {
        uint8_t code = hid_keycode_from_name(jstr(root, "code", ""));
        if (code) hid_key_up(code);
        ack_ok(sock, f->seq);
    } else if (strcmp(cmd, "release_all") == 0) {
        hid_release_all();
        ack_ok(sock, f->seq);
    } else {
        ESP_LOGW(TAG, "未知命令：%s", cmd);
        ack_err(sock, f->seq, "unknown cmd");
    }

    cJSON_Delete(root);
}

/* ------------------------------------------------------------------------- */
/* 会话                                                                       */
/* ------------------------------------------------------------------------- */

static void run_session(int sock)
{
    struct timeval tv = {.tv_sec = 1, .tv_usec = 0};
    setsockopt(sock, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    int one = 1;
    setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

    static uint8_t rx[RX_CAP];
    size_t len = 0;
    s_last_rx_ms = now_ms();

    ESP_LOGI(TAG, "PC 已连接");

    while (true) {
        int n = recv(sock, rx + len, sizeof(rx) - len, 0);
        if (n > 0) {
            len += (size_t)n;
            s_last_rx_ms = now_ms();
        } else if (n == 0) {
            ESP_LOGW(TAG, "PC 断开");
            break;
        } else {
            if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR) {
                /* 空闲：继续等，看门狗负责释放按键 */
                continue;
            }
            ESP_LOGW(TAG, "recv 错误：errno=%d", errno);
            break;
        }

        size_t off = 0;
        while (off < len) {
            wxai_frame_t f;
            int rc = wxai_frame_parse(rx + off, len - off, &f);
            if (rc > 0) {
                if (f.type == WXAI_TYPE_CMD) {
                    dispatch(sock, &f);
                }
                off += (size_t)rc;
            } else if (rc == 0) {
                break;  /* 半帧，等待更多数据 */
            } else {
                off += 1;  /* 坏帧/坏 magic：逐字节重同步 */
            }
        }
        if (off > 0) {
            memmove(rx, rx + off, len - off);
            len -= off;
        }
        if (len == sizeof(rx)) {
            ESP_LOGE(TAG, "接收缓冲已满且无法成帧，清空");
            len = 0;
        }
    }

    hid_release_all();
    shutdown(sock, SHUT_RDWR);
    close(sock);
    s_sock = -1;
}

static void discovery_task(void *arg)
{
    (void)arg;
    int s = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    if (s < 0) {
        ESP_LOGE(TAG, "discovery socket 失败：errno=%d", errno);
        vTaskDelete(NULL);
        return;
    }
    struct timeval tv = {.tv_sec = 1, .tv_usec = 0};
    setsockopt(s, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    int one = 1;
    setsockopt(s, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));

    struct sockaddr_in addr = {
        .sin_family = AF_INET,
        .sin_port = htons(CONFIG_WXAI_DISCOVERY_PORT),
        .sin_addr.s_addr = htonl(INADDR_ANY),
    };
    if (bind(s, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        ESP_LOGE(TAG, "discovery bind %d 失败：errno=%d", CONFIG_WXAI_DISCOVERY_PORT, errno);
        close(s);
        vTaskDelete(NULL);
        return;
    }
    ESP_LOGI(TAG, "UDP 发现监听 %d", CONFIG_WXAI_DISCOVERY_PORT);

    char rx[96];
    char tx[256];
    while (true) {
        struct sockaddr_in from;
        socklen_t flen = sizeof(from);
        int n = recvfrom(s, rx, sizeof(rx) - 1, 0, (struct sockaddr *)&from, &flen);
        if (n <= 0) {
            continue;
        }
        rx[n] = 0;
        if (strncmp(rx, "WXAI_DISCOVER", 13) != 0) {
            continue;
        }
        int len = snprintf(
            tx, sizeof(tx),
            "{\"device\":\"wxai-esp32s3\",\"ip\":\"%s\",\"port\":%d,\"serial\":\"%s\",\"fw\":\"0.1.0\"}",
            wifi_ip_str(), CONFIG_WXAI_TCP_PORT, hid_serial());
        if (len > 0) {
            sendto(s, tx, (size_t)len, 0, (struct sockaddr *)&from, flen);
        }
    }
}

static void server_task(void *arg)
{
    (void)arg;
    int ls = socket(AF_INET, SOCK_STREAM, IPPROTO_TCP);
    if (ls < 0) {
        ESP_LOGE(TAG, "socket 创建失败：errno=%d", errno);
        vTaskDelete(NULL);
        return;
    }
    int one = 1;
    setsockopt(ls, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));

    struct sockaddr_in addr = {
        .sin_family = AF_INET,
        .sin_port = htons(CONFIG_WXAI_TCP_PORT),
        .sin_addr.s_addr = htonl(INADDR_ANY),
    };
    if (bind(ls, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        ESP_LOGE(TAG, "bind %d 失败：errno=%d", CONFIG_WXAI_TCP_PORT, errno);
        close(ls);
        vTaskDelete(NULL);
        return;
    }
    if (listen(ls, 1) != 0) {
        ESP_LOGE(TAG, "listen 失败：errno=%d", errno);
        close(ls);
        vTaskDelete(NULL);
        return;
    }
    ESP_LOGI(TAG, "TCP 监听 0.0.0.0:%d（单连接，符合一机一号一 ESP32）", CONFIG_WXAI_TCP_PORT);

    while (true) {
        struct sockaddr_in peer;
        socklen_t plen = sizeof(peer);
        int cs = accept(ls, (struct sockaddr *)&peer, &plen);
        if (cs < 0) {
            vTaskDelay(pdMS_TO_TICKS(200));
            continue;
        }
        char ip[16];
        inet_ntoa_r(peer.sin_addr, ip, sizeof(ip));
        ESP_LOGI(TAG, "新连接来自 %s:%d", ip, ntohs(peer.sin_port));
        s_sock = cs;
        run_session(cs);
    }
}

/* ------------------------------------------------------------------------- */
/* 看门狗：断链/空闲时释放所有按键                                             */
/* ------------------------------------------------------------------------- */

static void watchdog_task(void *arg)
{
    (void)arg;
    while (true) {
        if (s_sock >= 0) {
            int64_t idle = now_ms() - s_last_rx_ms;
            if (idle > IDLE_RELEASE_MS && hid_is_active()) {
                ESP_LOGW(TAG, "空闲 %lld ms，释放所有按键", (long long)idle);
                hid_release_all();
            }
        }
        vTaskDelay(pdMS_TO_TICKS(WATCHDOG_PERIOD_MS));
    }
}

/* ------------------------------------------------------------------------- */
/* 入口                                                                       */
/* ------------------------------------------------------------------------- */

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        ESP_ERROR_CHECK(nvs_flash_erase());
        err = nvs_flash_init();
    }
    ESP_ERROR_CHECK(err);

    ESP_LOGI(TAG, "wxAi ESP32-S3 HID bridge 启动");

    /* 先起 USB/BLE，保证上电即是一个可用的键鼠设备 */
    hid_init();
    hid_set_persona(CONFIG_WXAI_PERSONA);
    hid_release_all();

    /* 先初始化网络栈（esp_netif/lwIP），再开 TCP 任务；
       否则 server_task 的 socket() 会早于 lwIP 初始化，触发 tcpip "Invalid mbox"。 */
    bool wifi_ok = (wifi_sta_connect() == ESP_OK);
    if (!wifi_ok) {
        ESP_LOGE(TAG, "WiFi 连接失败，仅 HID 可用；请检查 WiFi SSID/密码");
    }

    xTaskCreate(server_task, "tcp_server", 8192, NULL, 5, NULL);
    xTaskCreate(watchdog_task, "watchdog", 3072, NULL, 3, NULL);

    if (wifi_ok) {
        xTaskCreate(discovery_task, "discovery", 4096, NULL, 4, NULL);
        ESP_LOGI(TAG, "就绪：%s:%d", wifi_ip_str(), CONFIG_WXAI_TCP_PORT);
    }
}
