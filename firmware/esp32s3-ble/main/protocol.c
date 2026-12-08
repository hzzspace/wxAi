#include "protocol.h"

#include <string.h>

uint16_t wxai_crc16(const uint8_t *data, size_t len)
{
    uint16_t crc = 0xFFFF;
    for (size_t i = 0; i < len; i++) {
        crc ^= (uint16_t)data[i] << 8;
        for (int b = 0; b < 8; b++) {
            if (crc & 0x8000) {
                crc = (uint16_t)((crc << 1) ^ 0x1021);
            } else {
                crc = (uint16_t)(crc << 1);
            }
        }
    }
    return crc;
}

int wxai_frame_parse(const uint8_t *buf, size_t avail, wxai_frame_t *out)
{
    if (avail < 2) {
        return 0;
    }
    if (buf[0] != WXAI_MAGIC0 || buf[1] != WXAI_MAGIC1) {
        return -1;
    }
    if (avail < WXAI_HEADER_LEN) {
        return 0;
    }
    if (buf[2] != WXAI_VERSION) {
        return -1;
    }
    uint8_t type = buf[3];
    uint16_t seq = (uint16_t)buf[4] | ((uint16_t)buf[5] << 8);
    uint16_t len = (uint16_t)buf[6] | ((uint16_t)buf[7] << 8);
    if (len > WXAI_MAX_PAYLOAD) {
        return -1;
    }
    size_t total = (size_t)WXAI_FRAME_OVERHEAD + len;
    if (avail < total) {
        return 0;
    }
    uint16_t want = (uint16_t)buf[WXAI_HEADER_LEN + len] |
                    ((uint16_t)buf[WXAI_HEADER_LEN + len + 1] << 8);
    if (want != wxai_crc16(buf + 2, (size_t)WXAI_HEADER_LEN - 2 + len)) {
        return -1;
    }
    if (out) {
        out->type = type;
        out->seq = seq;
        out->len = len;
        out->payload = buf + WXAI_HEADER_LEN;
    }
    return (int)total;
}

int wxai_frame_encode(uint8_t type, uint16_t seq, const uint8_t *payload, uint16_t len,
                      uint8_t *out, size_t cap)
{
    if (len > WXAI_MAX_PAYLOAD || cap < (size_t)WXAI_FRAME_OVERHEAD + len) {
        return -1;
    }
    out[0] = WXAI_MAGIC0;
    out[1] = WXAI_MAGIC1;
    out[2] = WXAI_VERSION;
    out[3] = type;
    out[4] = (uint8_t)(seq & 0xFF);
    out[5] = (uint8_t)(seq >> 8);
    out[6] = (uint8_t)(len & 0xFF);
    out[7] = (uint8_t)(len >> 8);
    if (len && payload) {
        memcpy(out + WXAI_HEADER_LEN, payload, len);
    }
    uint16_t crc = wxai_crc16(out + 2, (size_t)WXAI_HEADER_LEN - 2 + len);
    out[WXAI_HEADER_LEN + len] = (uint8_t)(crc & 0xFF);
    out[WXAI_HEADER_LEN + len + 1] = (uint8_t)(crc >> 8);
    return (int)((size_t)WXAI_FRAME_OVERHEAD + len);
}
