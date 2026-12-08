#pragma once

#include <stdbool.h>

#include "esp_err.h"

esp_err_t wifi_sta_connect(void);
bool wifi_is_connected(void);
const char *wifi_ip_str(void);
