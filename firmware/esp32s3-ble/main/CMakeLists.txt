idf_component_register(
    SRCS "main.c" "ble_hid.c" "hid_keys.c" "esp_hid_gap.c"
    INCLUDE_DIRS "."
    REQUIRES esp_hid bt nvs_flash json esp_timer driver
    PRIV_REQUIRES efuse esp_hw_support
)
