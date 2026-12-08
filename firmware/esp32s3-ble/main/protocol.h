#pragma once

#include <stddef.h>
#include <stdint.h>

#define WXAI_MAGIC0 'W'
#define WXAI_MAGIC1 'A'
#define WXAI_VERSION 1
#define WXAI_MAX_PAYLOAD 4096
#define WXAI_HEADER_LEN 8
#define WXAI_CRC_LEN 2
#define WXAI_FRAME_OVERHEAD (WXAI_HEADER_LEN + WXAI_CRC_LEN)

#define WXAI_TYPE_HELLO 1
#define WXAI_TYPE_CMD 2
#define WXAI_TYPE_ACK 3
#define WXAI_TYPE_EVENT 4

typedef struct {
    uint8_t type;
    uint16_t seq;
    uint16_t len;
    const uint8_t *payload;
} wxai_frame_t;

/* CRC16-CCITT-FALSE: poly 0x1021, init 0xFFFF，与 PC 端完全一致 */
uint16_t wxai_crc16(const uint8_t *data, size_t len);

/*
 * 返回值：
 *   >0  消耗的字节数（一帧完整且 CRC 正确）
 *    0  数据不足，需要继续收
 *   -1  当前字节非法（调用方丢弃 1 字节后重同步）
 */
int wxai_frame_parse(const uint8_t *buf, size_t avail, wxai_frame_t *out);

/*
 * 编码一帧。返回总长度；失败返回 -1。
 */
int wxai_frame_encode(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len,
                      uint8_t *out, size_t cap);
