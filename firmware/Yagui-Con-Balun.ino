// =========================================================================
// 2. RECEPTOR 1 (RX) - ESP32-U (Antena Yagi CON Balun 4:1 + Bazooka)
// =========================================================================
#include <WiFi.h>
#include <PubSubClient.h>
#include "esp_wifi.h"
#include <math.h>

const char* SSID_AP        = "CSI_YAGI_TX";
const char* PASS_AP        = "12345678";
const char* BROKER_IP      = "192.168.4.2";  // <-- Revisa con 'ipconfig' en tu Laptop
const uint16_t BROKER_PORT = 1883;
const char* NODE_ID        = "con_balun";
  
WiFiClient espClient;
PubSubClient mqtt(espClient);

uint8_t bssidEmisor[6];
bool bssidListo = false;

const uint8_t INDICES_UTILES[56] = {
  36,37,38,39,40,41,42,43,44,45,46,47,48,49,50,51,52,53,54,55,56,57,58,59,60,61,62,63,
   1, 2, 3, 4, 5, 6, 7, 8, 9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28
};

portMUX_TYPE csiMux = portMUX_INITIALIZER_UNLOCKED;
volatile float acumAmp[56] = {0};
volatile float acumRssi = 0;
volatile float acumNf = 0;
volatile uint16_t cuentaPkts = 0;

void IRAM_ATTR csi_rx_callback(void *ctx, wifi_csi_info_t *info) {
  if (!info || !info->buf || !bssidListo) return;
  if (memcmp(info->mac, bssidEmisor, 6) != 0) return;
  if (info->len < 256) return;

  int8_t *ht_buf = info->buf + 128;
  float rssi_dbm = (float)info->rx_ctrl.rssi;
  float p_lin = powf(10.0f, rssi_dbm / 10.0f);

  float ampLocal[56];
  float sumEnergia = 0.0f;

  for (int i = 0; i < 56; i++) {
    uint8_t bin = INDICES_UTILES[i];
    float im = (float)ht_buf[bin * 2];
    float re = (float)ht_buf[bin * 2 + 1];
    float mag2 = re * re + im * im;
    ampLocal[i] = mag2;
    sumEnergia += mag2;
  }

  float escala = sqrtf(p_lin / (sumEnergia / 56.0f + 1e-12f));

  portENTER_CRITICAL_ISR(&csiMux);
  for (int i = 0; i < 56; i++) {
    float h_cal = sqrtf(ampLocal[i]) * escala;
    acumAmp[i] += 10.0f * log10f(h_cal * h_cal + 1e-15f);
  }
  acumRssi += rssi_dbm;
  acumNf   += (float)info->rx_ctrl.noise_floor;
  cuentaPkts++;
  portEXIT_CRITICAL_ISR(&csiMux);
}

void reconectarMQTT() {
  while (!mqtt.connected()) {
    String clientId = String("ESP32_CSI_") + NODE_ID + "_" + String(random(0xffff), HEX);
    if (mqtt.connect(clientId.c_str())) {
      Serial.println("[MQTT] Conectado al broker!");
    } else {
      delay(500);
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(500);

  WiFi.mode(WIFI_STA);
  WiFi.disconnect(true, true);
  delay(200);
  WiFi.setSleep(false);
  WiFi.begin(SSID_AP, PASS_AP);

  Serial.print("Conectando CON_BALUN a AP");
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
  }
  Serial.println("\n[OK] IP: " + WiFi.localIP().toString());

  memcpy(bssidEmisor, WiFi.BSSID(), 6);
  bssidListo = true;

  wifi_csi_config_t csi_config;
  memset(&csi_config, 0, sizeof(csi_config));
  csi_config.lltf_en           = true;
  csi_config.htltf_en          = true;
  csi_config.stbc_htltf2_en    = true;
  csi_config.ltf_merge_en      = true;
  csi_config.channel_filter_en = true;
  csi_config.manu_scale        = false;

  esp_wifi_set_promiscuous(true);
  esp_wifi_set_csi_config(&csi_config);
  esp_wifi_set_csi_rx_cb(&csi_rx_callback, NULL);
  esp_wifi_set_csi(true);

  mqtt.setServer(BROKER_IP, BROKER_PORT);
  mqtt.setBufferSize(1024);
}

void loop() {
  if (!mqtt.connected()) {
    reconectarMQTT();
  }
  mqtt.loop();

  static uint32_t ultimoPub = 0;
  uint32_t ahora = millis();

  if (ahora - ultimoPub >= 100) {
    ultimoPub = ahora;

    float snapAmp[56];
    float rssiProm = 0, nfProm = 0;
    uint16_t n = 0;

    portENTER_CRITICAL(&csiMux);
    n = cuentaPkts;
    if (n > 0) {
      for (int i = 0; i < 56; i++) {
        snapAmp[i] = acumAmp[i] / (float)n;
        acumAmp[i] = 0;
      }
      rssiProm = acumRssi / (float)n;
      nfProm   = acumNf / (float)n;
      acumRssi = 0;
      acumNf   = 0;
      cuentaPkts = 0;
    }
    portEXIT_CRITICAL(&csiMux);

    if (n > 0) {
      char payload[900];
      int pos = snprintf(payload, sizeof(payload),
                         "{\"nodo\":\"%s\",\"ts\":%lu,\"pkts\":%u,\"rssi\":%.2f,\"nf\":%.1f,\"pdb\":[",
                         NODE_ID, ahora, n, rssiProm, nfProm);

      for (int i = 0; i < 56; i++) {
        pos += snprintf(payload + pos, sizeof(payload) - pos,
                        (i < 55) ? "%.2f," : "%.2f]}", snapAmp[i]);
      }

      mqtt.publish("tesis/csi/con_balun", payload);
    }
  }
}