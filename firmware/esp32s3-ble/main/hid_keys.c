/* USB HID usage 映射（USB 与 BLE 后端共用，纯函数，无状态）。 */

#include "hid.h"

#include <ctype.h>
#include <stdlib.h>
#include <strings.h>
#include <stdint.h>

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
