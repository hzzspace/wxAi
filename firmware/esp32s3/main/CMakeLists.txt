idf_component_register(
    SRCS "main.c" "protocol.c" "hid.c" "wifi.c"
    INCLUDE_DIRS "."
    REQUIRES esp_wifi esp_netif esp_event nvs_flash json lwip
    PRIV_REQUIRES esp_timer
)
