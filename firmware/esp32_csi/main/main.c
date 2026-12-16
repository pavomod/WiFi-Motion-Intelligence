/*
 * Wi-Fi Motion Intelligence — ESP32 CSI sensing node (ESP-IDF >= 5.0)
 *
 * Every node:
 *   - joins the Wi-Fi network (STA),
 *   - transmits a small UDP broadcast "beacon" at WMI_TX_HZ so that the other
 *     nodes have traffic to measure (role TX / TXRX),
 *   - captures the CSI of frames received from the router and from the other
 *     nodes (role RX / TXRX) and streams it to the server as JSON over UDP:
 *
 *     {"node":"ESP-01","mac":"24:6f:28:00:00:01","tx":"24:6f:28:00:01:02",
 *      "ts":1712345678.123,"rssi":-52,"csi":[imag0,real0,imag1,real1,...]}
 *
 *   - forwards only the CSI of frames sent by the router (BSSID) and by the
 *     other sensing nodes, learned from their beacons ("wmi:<mac>"): CSI of
 *     unrelated nearby devices captured in promiscuous mode is dropped.
 *
 *   - answers the server's discovery / sync broadcasts on WMI_CTRL_PORT.
 *
 * Configure with `idf.py menuconfig` (Wi-Fi Motion Intelligence menu) or edit
 * the defaults below. Build: idf.py set-target esp32 && idf.py build flash monitor
 */
#include <stdio.h>
#include <string.h>
#include <stdbool.h>
#include <sys/time.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/queue.h"
#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_sntp.h"
#include "nvs_flash.h"
#include "lwip/sockets.h"

#ifndef CONFIG_WMI_WIFI_SSID
#define CONFIG_WMI_WIFI_SSID "my-ssid"
#define CONFIG_WMI_WIFI_PASS "my-password"
#define CONFIG_WMI_SERVER_IP "192.168.1.10"
#define CONFIG_WMI_NODE_ID "ESP-01"
#endif
#define WMI_DATA_PORT 5500      /* server UDP port (WMI_UDP_PORT) */
#define WMI_CTRL_PORT 5501      /* discovery / sync broadcasts from the server */
#define WMI_BEACON_PORT 5502    /* node-to-node beacons (payload ignored) */
#define WMI_TX_HZ 50
#define WMI_ROLE_TX 1
#define WMI_ROLE_RX 1

static const char *TAG = "wmi";
static int s_sock = -1;
static struct sockaddr_in s_server;
static QueueHandle_t s_csi_q;
static char s_my_mac[18];

/* Allowed transmitters: router BSSID + peers announced by their beacons.
 * Written by one task, read by the Wi-Fi task: a torn read only drops a frame. */
#define WMI_MAX_PEERS 24
static uint8_t s_allowed[WMI_MAX_PEERS + 1][6];
static volatile int s_n_allowed = 0;

static bool mac_allowed(const uint8_t *mac) {
#if CONFIG_WMI_FORWARD_ALL
    return true;
#else
    int n = s_n_allowed;
    for (int i = 0; i < n; i++)
        if (memcmp(s_allowed[i], mac, 6) == 0) return true;
    return false;
#endif
}

static void allow_mac(const uint8_t *mac) {
    if (mac_allowed(mac) || s_n_allowed > WMI_MAX_PEERS) return;
    memcpy(s_allowed[s_n_allowed], mac, 6);
    s_n_allowed = s_n_allowed + 1;
}

typedef struct {
    uint8_t mac[6];
    int8_t rssi;
    uint16_t len;
    int8_t buf[128];
    int64_t ts_us;
} csi_item_t;

static int64_t now_us(void) {
    struct timeval tv;
    gettimeofday(&tv, NULL);
    return (int64_t)tv.tv_sec * 1000000LL + tv.tv_usec;
}

/* Called from the Wi-Fi task: copy and defer, never block here. */
static void csi_cb(void *ctx, wifi_csi_info_t *info) {
    if (!info || !info->buf || !mac_allowed(info->mac)) return;
    csi_item_t it = {0};
    memcpy(it.mac, info->mac, 6);
    it.rssi = info->rx_ctrl.rssi;
    it.len = info->len > sizeof(it.buf) ? sizeof(it.buf) : info->len;
    memcpy(it.buf, info->buf, it.len);
    it.ts_us = now_us();
    xQueueSend(s_csi_q, &it, 0);   /* drop if the sender is behind */
}

static void csi_sender_task(void *arg) {
    static char json[1400];
    csi_item_t it;
    for (;;) {
        if (xQueueReceive(s_csi_q, &it, portMAX_DELAY) != pdTRUE) continue;
        int n = snprintf(json, sizeof(json),
                         "{\"node\":\"%s\",\"mac\":\"%s\",\"tx\":\"%02x:%02x:%02x:%02x:%02x:%02x\",\"ts\":%.6f,\"rssi\":%d,\"csi\":[",
                         CONFIG_WMI_NODE_ID, s_my_mac, it.mac[0], it.mac[1], it.mac[2], it.mac[3], it.mac[4], it.mac[5],
                         it.ts_us / 1e6, it.rssi);
        for (int i = 0; i < it.len && n < (int)sizeof(json) - 8; i++)
            n += snprintf(json + n, sizeof(json) - n, i ? ",%d" : "%d", it.buf[i]);
        n += snprintf(json + n, sizeof(json) - n, "]}");
        sendto(s_sock, json, n, 0, (struct sockaddr *)&s_server, sizeof(s_server));
    }
}

static void beacon_task(void *arg) {
    int bs = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    int yes = 1;
    setsockopt(bs, SOL_SOCKET, SO_BROADCAST, &yes, sizeof(yes));
    struct sockaddr_in dst = {.sin_family = AF_INET, .sin_port = htons(WMI_BEACON_PORT), .sin_addr.s_addr = htonl(INADDR_BROADCAST)};
    char payload[24];
    snprintf(payload, sizeof(payload), "wmi:%s", s_my_mac);
    TickType_t last = xTaskGetTickCount();
    for (;;) {
        sendto(bs, payload, strlen(payload), 0, (struct sockaddr *)&dst, sizeof(dst));
        vTaskDelayUntil(&last, pdMS_TO_TICKS(1000 / WMI_TX_HZ));
    }
}

/* Peer beacons "wmi:aa:bb:cc:dd:ee:ff" -> add the peer to the allowed transmitters. */
static void peer_task(void *arg) {
    int ps = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(WMI_BEACON_PORT), .sin_addr.s_addr = htonl(INADDR_ANY)};
    bind(ps, (struct sockaddr *)&a, sizeof(a));
    char buf[32];
    for (;;) {
        int n = recv(ps, buf, sizeof(buf) - 1, 0);
        if (n < 21 || strncmp(buf, "wmi:", 4) != 0) continue;
        buf[n] = 0;
        unsigned m[6];
        if (sscanf(buf + 4, "%2x:%2x:%2x:%2x:%2x:%2x", &m[0], &m[1], &m[2], &m[3], &m[4], &m[5]) == 6) {
            uint8_t mac[6] = {m[0], m[1], m[2], m[3], m[4], m[5]};
            if (strcmp(buf + 4, s_my_mac) != 0) allow_mac(mac);
        }
    }
}

/* Server control messages: {"cmd":"discover"} -> announce, {"cmd":"sync","server_time":...} -> set clock */
static void ctrl_task(void *arg) {
    int cs = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    struct sockaddr_in a = {.sin_family = AF_INET, .sin_port = htons(WMI_CTRL_PORT), .sin_addr.s_addr = htonl(INADDR_ANY)};
    bind(cs, (struct sockaddr *)&a, sizeof(a));
    char buf[256];
    for (;;) {
        int n = recv(cs, buf, sizeof(buf) - 1, 0);
        if (n <= 0) continue;
        buf[n] = 0;
        if (strstr(buf, "\"sync\"")) {
            const char *p = strstr(buf, "server_time");
            if (p && (p = strchr(p, ':'))) {
                double t = atof(p + 1);
                struct timeval tv = {.tv_sec = (time_t)t, .tv_usec = (suseconds_t)((t - (time_t)t) * 1e6)};
                settimeofday(&tv, NULL);
                ESP_LOGI(TAG, "clock synced to server");
            }
        }
        /* "discover": nothing to do, streaming CSI already announces the node */
    }
}

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data) {
    if (base == WIFI_EVENT && id == WIFI_EVENT_STA_DISCONNECTED) esp_wifi_connect();
    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        wifi_ap_record_t ap;
        if (esp_wifi_sta_get_ap_info(&ap) == ESP_OK) allow_mac(ap.bssid);   /* router frames */
    }
    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) ESP_LOGI(TAG, "connected, streaming CSI to %s:%d", CONFIG_WMI_SERVER_IP, WMI_DATA_PORT);
}

void app_main(void) {
    ESP_ERROR_CHECK(nvs_flash_init());
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_event, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL);
    wifi_config_t wc = {0};
    strncpy((char *)wc.sta.ssid, CONFIG_WMI_WIFI_SSID, sizeof(wc.sta.ssid));
    strncpy((char *)wc.sta.password, CONFIG_WMI_WIFI_PASS, sizeof(wc.sta.password));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));   /* no power save: stable sampling */
    ESP_ERROR_CHECK(esp_wifi_start());
    esp_wifi_connect();
    uint8_t mac[6];
    esp_wifi_get_mac(WIFI_IF_STA, mac);
    snprintf(s_my_mac, sizeof(s_my_mac), "%02x:%02x:%02x:%02x:%02x:%02x", mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);

    esp_sntp_setoperatingmode(SNTP_OPMODE_POLL);
    esp_sntp_setservername(0, "pool.ntp.org");
    esp_sntp_init();

    s_sock = socket(AF_INET, SOCK_DGRAM, IPPROTO_IP);
    s_server.sin_family = AF_INET;
    s_server.sin_port = htons(WMI_DATA_PORT);
    inet_pton(AF_INET, CONFIG_WMI_SERVER_IP, &s_server.sin_addr);
    s_csi_q = xQueueCreate(64, sizeof(csi_item_t));

#if WMI_ROLE_RX
    wifi_csi_config_t csi = {
        .lltf_en = true, .htltf_en = false, .stbc_htltf2_en = false,
        .ltf_merge_en = true, .channel_filter_en = false, .manu_scale = false,
    };
    ESP_ERROR_CHECK(esp_wifi_set_promiscuous(true));
    ESP_ERROR_CHECK(esp_wifi_set_csi_config(&csi));
    ESP_ERROR_CHECK(esp_wifi_set_csi_rx_cb(csi_cb, NULL));
    ESP_ERROR_CHECK(esp_wifi_set_csi(true));
    xTaskCreate(csi_sender_task, "csi_tx", 4096, NULL, 5, NULL);
    xTaskCreate(peer_task, "peers", 3072, NULL, 4, NULL);
#endif
#if WMI_ROLE_TX
    xTaskCreate(beacon_task, "beacon", 3072, NULL, 4, NULL);
#endif
    xTaskCreate(ctrl_task, "ctrl", 3072, NULL, 3, NULL);
}
