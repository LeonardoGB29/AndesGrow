// configuracion de red e identidad del nodo: lee y guarda en la nvs la red wifi, la
// ip del fog y el nombre del kit, y abre un portal (punto de acceso propio + pagina
// web) para cambiarlos en campo, manteniendo presionado el boton boot. usa wifimanager.

#include "red.h"

#include <Arduino.h>
#include <Preferences.h>
#include <WiFi.h>
#include <WiFiManager.h>
#include <ctype.h>
#include <esp_wifi.h>

#include "configuracion.h"

// espacio de nombres de la nvs y sus claves.
static const char* NVS_ESPACIO = "andesgrow";
static const char* NVS_SSID = "ssid";
static const char* NVS_CLAVE = "clave";
static const char* NVS_MQTT = "mqtt";
static const char* NVS_KIT = "kit";
static const char* NVS_CLAVE_AP = "clave_ap";
// wpa2 exige al menos 8 caracteres en la clave del punto de acceso.
static const size_t AP_CLAVE_MINIMA = 8;
// largo de la clave de portal generada; sin caracteres que se confunden (0/O, 1/l/I).
static const size_t AP_CLAVE_GENERADA = 10;
static const char ALFABETO_CLAVE[] = "abcdefghjkmnpqrstuvwxyz23456789";
// texto de ejemplo de config.example.h, que no es una red real.
static const char* SSID_EJEMPLO = "nombre_de_la_red";
// pulsacion minima del boton para contarla (filtra el rebote del contacto).
static const uint32_t BOTON_REBOTE_MS = 40;
// nombre del kit: "KIT_" y tres digitos, como exige la nube.
static const char* PREFIJO_KIT = "KIT_";
static const size_t LARGO_KIT = 7;

// reinicia el esp32. ESP.restart() no esta marcada noreturn, por eso el bucle final.
[[noreturn]] static void reiniciar() {
  Serial.println("portal: reiniciando");
  delay(500);
  ESP.restart();
  while (true) {
    delay(1000);
  }
}

// copia un texto en un buffer fijo, siempre terminado en nulo.
// parametros: destino y tam, buffer de salida; origen, texto a copiar.
static void copiar(char* destino, size_t tam, const char* origen) {
  snprintf(destino, tam, "%s", origen != nullptr ? origen : "");
}

bool red_kit_valido(const char* id_kit) {
  if (id_kit == nullptr || strlen(id_kit) != LARGO_KIT ||
      strncmp(id_kit, PREFIJO_KIT, strlen(PREFIJO_KIT)) != 0) {
    return false;
  }
  for (size_t i = strlen(PREFIJO_KIT); i < LARGO_KIT; i++) {
    if (!isdigit(static_cast<unsigned char>(id_kit[i]))) {
      return false;
    }
  }
  return true;
}

// arma el nombre de la red del portal: con el nombre del kit o, si aun no tiene,
// con el final de la mac para distinguir kits nuevos.
static void armar_nombre_ap(ConfigRed& cfg) {
  if (cfg.id_kit[0] != '\0') {
    snprintf(cfg.nombre_ap, sizeof(cfg.nombre_ap), "AndesGrow-%s", cfg.id_kit);
    return;
  }
  uint64_t mac = ESP.getEfuseMac();
  // la mac se guarda con el primer byte en la parte baja: los dos ultimos bytes estan arriba.
  unsigned final_mac = static_cast<unsigned>((mac >> 32) & 0xFFFF);
  snprintf(cfg.nombre_ap, sizeof(cfg.nombre_ap), "AndesGrow-%04X",
           ((final_mac & 0xFF) << 8) | (final_mac >> 8));
}

// genera una clave aleatoria para el portal con el generador por hardware.
static void generar_clave(char* destino, size_t tam) {
  size_t largo = AP_CLAVE_GENERADA < tam - 1 ? AP_CLAVE_GENERADA : tam - 1;
  for (size_t i = 0; i < largo; i++) {
    destino[i] = ALFABETO_CLAVE[esp_random() % (sizeof(ALFABETO_CLAVE) - 1)];
  }
  destino[largo] = '\0';
}

// elige la clave del portal: AP_CLAVE de config.h si tiene 8 caracteres o mas; si no,
// la propia del kit guardada en la nvs, que se genera la primera vez.
static void cargar_clave_ap(ConfigRed& cfg, Preferences& prefs, bool nvs_abierta) {
  if (strlen(AP_CLAVE) >= AP_CLAVE_MINIMA) {
    copiar(cfg.clave_ap, sizeof(cfg.clave_ap), AP_CLAVE);
    return;
  }
  if (nvs_abierta && prefs.isKey(NVS_CLAVE_AP)) {
    copiar(cfg.clave_ap, sizeof(cfg.clave_ap), prefs.getString(NVS_CLAVE_AP).c_str());
    if (strlen(cfg.clave_ap) >= AP_CLAVE_MINIMA) {
      return;
    }
  }
  generar_clave(cfg.clave_ap, sizeof(cfg.clave_ap));
  Preferences escritura;
  if (escritura.begin(NVS_ESPACIO, false)) {
    escritura.putString(NVS_CLAVE_AP, cfg.clave_ap);
    escritura.end();
  }
}

ConfigRed red_cargar() {
  ConfigRed cfg;
  copiar(cfg.ssid, sizeof(cfg.ssid), WIFI_SSID);
  copiar(cfg.clave, sizeof(cfg.clave), WIFI_CLAVE);
  copiar(cfg.mqtt_host, sizeof(cfg.mqtt_host), MQTT_HOST);
  copiar(cfg.id_kit, sizeof(cfg.id_kit), red_kit_valido(ID_KIT) ? ID_KIT : "");

  Preferences prefs;
  // la primera vez el espacio no existe: se usan los valores de config.h.
  bool nvs_abierta = prefs.begin(NVS_ESPACIO, true);
  if (nvs_abierta) {
    if (prefs.isKey(NVS_SSID)) {
      copiar(cfg.ssid, sizeof(cfg.ssid), prefs.getString(NVS_SSID).c_str());
      copiar(cfg.clave, sizeof(cfg.clave), prefs.getString(NVS_CLAVE).c_str());
    }
    if (prefs.isKey(NVS_MQTT)) {
      copiar(cfg.mqtt_host, sizeof(cfg.mqtt_host), prefs.getString(NVS_MQTT).c_str());
    }
    if (prefs.isKey(NVS_KIT) && red_kit_valido(prefs.getString(NVS_KIT).c_str())) {
      copiar(cfg.id_kit, sizeof(cfg.id_kit), prefs.getString(NVS_KIT).c_str());
    }
  }
  cargar_clave_ap(cfg, prefs, nvs_abierta);
  if (nvs_abierta) {
    prefs.end();
  }
  armar_nombre_ap(cfg);
  return cfg;
}

bool red_configurada(const ConfigRed& cfg) {
  return cfg.ssid[0] != '\0' && strcmp(cfg.ssid, SSID_EJEMPLO) != 0;
}

bool red_guardar_kit(ConfigRed& cfg, const char* id_kit) {
  if (!red_kit_valido(id_kit)) {
    return false;
  }
  Preferences prefs;
  if (!prefs.begin(NVS_ESPACIO, false)) {
    return false;
  }
  prefs.putString(NVS_KIT, id_kit);
  prefs.end();
  copiar(cfg.id_kit, sizeof(cfg.id_kit), id_kit);
  armar_nombre_ap(cfg);
  return true;
}

EventoBoton red_leer_boton(uint32_t& presionado_ms) {
  static bool presionado = false;
  static uint32_t desde_ms = 0;
  presionado_ms = 0;
  if (digitalRead(PIN_BOTON_PORTAL) != LOW) {
    if (!presionado) {
      return EventoBoton::ninguno;
    }
    presionado = false;
    // menos que esto es rebote del contacto, no una pulsacion.
    return millis() - desde_ms >= BOTON_REBOTE_MS ? EventoBoton::corto : EventoBoton::ninguno;
  }
  if (!presionado) {
    presionado = true;
    desde_ms = millis();
    return EventoBoton::ninguno;
  }
  presionado_ms = millis() - desde_ms;
  return presionado_ms >= BOTON_PORTAL_MS ? EventoBoton::largo : EventoBoton::ninguno;
}

// aplica el nombre escrito en el portal: valido se guarda, vacio borra el guardado
// (el kit vuelve a pedir uno al broker) y cualquier otro texto se ignora.
static void guardar_kit_portal(Preferences& prefs, const char* id_kit) {
  if (id_kit == nullptr || id_kit[0] == '\0') {
    prefs.remove(NVS_KIT);
    Serial.println("portal: nombre del kit borrado; se asignara uno al conectar");
  } else if (red_kit_valido(id_kit)) {
    prefs.putString(NVS_KIT, id_kit);
  } else {
    Serial.printf("portal: nombre %s ignorado (formato KIT_001)\n", id_kit);
  }
}

// guarda en la nvs la red que quedo configurada en el wifi, el host del broker y el kit.
// parametros: mqtt_host e id_kit, textos escritos en el portal.
// retorna: true si se guardo; false si el portal no dejo ninguna red.
static bool guardar_red(const char* mqtt_host, const char* id_kit) {
  wifi_config_t conf;
  if (esp_wifi_get_config(WIFI_IF_STA, &conf) != ESP_OK || conf.sta.ssid[0] == '\0') {
    return false;
  }
  Preferences prefs;
  if (!prefs.begin(NVS_ESPACIO, false)) {
    Serial.println("portal: no se pudo abrir la nvs");
    return false;
  }
  prefs.putString(NVS_SSID, reinterpret_cast<const char*>(conf.sta.ssid));
  prefs.putString(NVS_CLAVE, reinterpret_cast<const char*>(conf.sta.password));
  if (mqtt_host != nullptr && mqtt_host[0] != '\0') {
    prefs.putString(NVS_MQTT, mqtt_host);
  }
  guardar_kit_portal(prefs, id_kit);
  prefs.end();
  Serial.printf("portal: guardada la red %s, fog %s\n",
                reinterpret_cast<const char*>(conf.sta.ssid), mqtt_host);
  return true;
}

void red_abrir_portal(const ConfigRed& actual) {
  if (strlen(actual.clave_ap) < AP_CLAVE_MINIMA) {
    // sin clave valida el punto de acceso quedaria abierto: se prefiere no abrirlo.
    Serial.println("portal: la clave del portal debe tener al menos 8 caracteres");
    delay(2000);
    reiniciar();
  }
  WiFiManager portal;
  bool guardado = false;
  WiFiManagerParameter campo_mqtt("mqtt", "IP del nodo fog (broker MQTT)", actual.mqtt_host,
                                  RED_TAM_HOST - 1);
  WiFiManagerParameter campo_kit("kit", "Nombre del kit (KIT_001...; vacio = automatico)",
                                 actual.id_kit, RED_TAM_KIT - 1);
  portal.addParameter(&campo_mqtt);
  portal.addParameter(&campo_kit);
  portal.setTitle("AndesGrow");
  portal.setConfigPortalTimeout(PORTAL_TIMEOUT_S);
  // guarda aunque la red elegida no responda en ese momento (por ejemplo, fuera de alcance).
  portal.setBreakAfterConfig(true);
  portal.setSaveConfigCallback([&guardado]() { guardado = true; });

  Serial.printf("portal: abierto, red %s, clave %s, pagina http://192.168.4.1 (%d s)\n",
                actual.nombre_ap, actual.clave_ap, PORTAL_TIMEOUT_S);
  portal.startConfigPortal(actual.nombre_ap, actual.clave_ap);

  if (!guardado || !guardar_red(campo_mqtt.getValue(), campo_kit.getValue())) {
    Serial.println("portal: cerrado sin cambios");
  }
  reiniciar();
}
