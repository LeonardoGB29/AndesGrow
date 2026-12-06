// datos de red y de identidad del nodo, y portal para cambiarlos sin recompilar.
// los valores guardados con el portal viven en la nvs y tienen prioridad sobre
// WIFI_SSID, WIFI_CLAVE, MQTT_HOST e ID_KIT de config.h.
// un kit sin nombre lo pide al conectarse al broker (ver main.cpp, asignar_nombre).

#ifndef ANDESGROW_RED_H
#define ANDESGROW_RED_H

#include <stddef.h>
#include <stdint.h>

static const size_t RED_TAM_SSID = 33;
static const size_t RED_TAM_CLAVE = 65;
static const size_t RED_TAM_HOST = 41;
static const size_t RED_TAM_KIT = 12;
static const size_t RED_TAM_CLAVE_AP = 17;
static const size_t RED_TAM_NOMBRE_AP = 24;

struct ConfigRed {
  char ssid[RED_TAM_SSID];
  char clave[RED_TAM_CLAVE];
  char mqtt_host[RED_TAM_HOST];
  char id_kit[RED_TAM_KIT];            // "KIT_001"...; vacio si aun no tiene nombre
  char clave_ap[RED_TAM_CLAVE_AP];     // clave wpa2 del portal
  char nombre_ap[RED_TAM_NOMBRE_AP];   // red del portal: AndesGrow-{id_kit o mac}
};

// devuelve la configuracion guardada en la nvs o, si no hay, la de config.h. si no
// hay AP_CLAVE en config.h, genera una clave de portal propia del kit y la guarda.
ConfigRed red_cargar();

// indica si hay una red wifi utilizable (no vacia ni el texto de ejemplo).
bool red_configurada(const ConfigRed& cfg);

// indica si un nombre cumple el formato del contrato: KIT_ y tres digitos.
bool red_kit_valido(const char* id_kit);

// guarda el nombre del kit en la nvs y actualiza cfg (tambien el nombre del portal).
// retorna: false si el nombre no es valido o la nvs no se pudo abrir.
bool red_guardar_kit(ConfigRed& cfg, const char* id_kit);

// que paso con el boton boot desde la consulta anterior.
enum class EventoBoton : uint8_t {
  ninguno,
  corto,  // se solto antes de BOTON_PORTAL_MS
  largo,  // lleva BOTON_PORTAL_MS presionado: abrir el portal
};

// lee el boton del portal sin bloquear.
// parametros: presionado_ms, salida con cuanto lleva presionado (0 si esta suelto).
// retorna: el evento; corto solo al soltarlo, largo en cuanto se cumple el plazo.
EventoBoton red_leer_boton(uint32_t& presionado_ms);

// abre la red cfg.nombre_ap con la pagina de configuracion. bloquea hasta que se
// guarda una red o vence PORTAL_TIMEOUT_S y luego reinicia el esp32.
[[noreturn]] void red_abrir_portal(const ConfigRed& actual);

#endif
