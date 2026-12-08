idf_component_register(
    SRCS "main.c" "protocol.c" "wifi.c" "ble_hid.c" "hid_keys.c" "esp_hid_gap.c"
    INCLUDE_DIRS "."
    REQUIRES esp_hid bt nvs_flash esp_wifi esp_netif esp_event json lwip esp_timer
    PRIV_REQUIRES efuse esp_hw_support
)
