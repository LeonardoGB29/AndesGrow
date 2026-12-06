// pantalla unica del nodo y cuando se redibuja. ver interfaz.h.

#include "interfaz.h"

#include <Arduino.h>
#include <WiFi.h>
#include <stdarg.h>

#include "configuracion.h"
#include "pantalla.h"

namespace {

// desde cuanto tiempo presionado se muestra la barra del portal (antes es un toque).
constexpr uint32_t BOTON_AVISO_MS = 500;
constexpr uint32_t REFRESCO_BOTON_MS = 100;
// rtt por debajo del cual la respuesta del fog se marca como buena, y luego como regular.
constexpr long RTT_BUENO_MS = 100;
constexpr long RTT_REGULAR_MS = 300;

bool hay_pantalla = false;
uint32_t ultimo_dibujo_ms = 0;
bool sucio = true;
bool mostrando_boton = false;
// datos que, al cambiar, piden redibujar en el momento y no al siguiente segundo.
uint32_t firma_anterior = 0;

// agrega una linea formateada a la pagina; se ignora si ya esta llena.
void linea(PaginaPantalla& p, Tono tono, const char* formato, ...) {
  if (p.cantidad >= PANTALLA_LINEAS) {
    return;
  }
  LineaPantalla& destino = p.lineas[p.cantidad++];
  va_list args;
  va_start(args, formato);
  vsnprintf(destino.texto, sizeof(destino.texto), formato, args);
  va_end(args);
  destino.tono = tono;
}

// pagina vacia con titulo, estado de conexion y sin barra de progreso.
PaginaPantalla pagina_base(const char* titulo, bool mqtt) {
  PaginaPantalla p = {};
  snprintf(p.titulo, sizeof(p.titulo), "%s", titulo);
  p.progreso = -1;
  p.mqtt = mqtt;
  p.barras_wifi = -1;
  if (WiFi.status() == WL_CONNECTED) {
    int rssi = WiFi.RSSI();
    p.barras_wifi = rssi >= -55 ? 4 : rssi >= -65 ? 3 : rssi >= -75 ? 2 : rssi >= -85 ? 1 : 0;
  }
  return p;
}

// red, ip y senal; si no hay wifi, la red que se esta buscando.
void lineas_red(PaginaPantalla& p, const EstadoNodo& e) {
  if (WiFi.status() != WL_CONNECTED) {
    linea(p, Tono::mal, "Red: %s", e.ssid);
    linea(p, Tono::mal, "Sin WiFi, buscando");
    return;
  }
  linea(p, Tono::bien, "Red: %s", e.ssid);
  linea(p, Tono::normal, "IP: %s", WiFi.localIP().toString().c_str());
  int rssi = WiFi.RSSI();
  const char* calidad = rssi >= -60 ? "buena" : rssi >= -72 ? "media" : "debil";
  linea(p, rssi >= -72 ? Tono::normal : Tono::aviso, "Senal: %d dBm %s", rssi, calidad);
}

// periodo de envio y hace cuanto salio la ultima lectura (o por que no sale).
void linea_envio(PaginaPantalla& p, const EstadoNodo& e) {
  const unsigned long periodo_s = PERIODO_PUBLICACION_MS / 1000;
  if (e.motivo_fallo[0] != '\0') {
    linea(p, Tono::mal, "No envia: %s", e.motivo_fallo);
  } else if (e.enviadas == 0) {
    linea(p, Tono::aviso, "Envio c/%lus: aun no", periodo_s);
  } else {
    unsigned long hace_s = (millis() - e.ultimo_envio_ms) / 1000;
    Tono tono = hace_s * 1000 <= 2 * PERIODO_PUBLICACION_MS ? Tono::bien : Tono::mal;
    linea(p, tono, "Envio c/%lus hace %lus", periodo_s, hace_s);
  }
}

// tiempo de ida y vuelta lectura -> orden del fog.
void linea_rtt(PaginaPantalla& p, const EstadoNodo& e) {
  if (e.rtt_ms < 0) {
    linea(p, Tono::normal, "Resp. fog: --");
    return;
  }
  Tono tono = e.rtt_ms < RTT_BUENO_MS     ? Tono::bien
              : e.rtt_ms < RTT_REGULAR_MS ? Tono::normal
                                          : Tono::aviso;
  linea(p, tono, "Resp. fog: %ld ms", e.rtt_ms);
}

// titulo de la pantalla: el nombre del kit, o aviso de que aun no tiene.
const char* titulo_kit(const char* id_kit) {
  return id_kit[0] != '\0' ? id_kit : "Kit nuevo";
}

PaginaPantalla armar_pagina(const EstadoNodo& e) {
  PaginaPantalla p = pagina_base(titulo_kit(e.id_kit), e.mqtt);
  lineas_red(p, e);
  if (e.id_kit[0] == '\0') {
    linea(p, Tono::aviso, "Pidiendo nombre...");
    return p;
  }
  linea_envio(p, e);
  linea_rtt(p, e);
  return p;
}

// pagina que avisa, mientras se mantiene el boton, cuanto falta para abrir el portal.
void dibujar_boton(const EstadoNodo& e, uint32_t presionado_ms) {
  PaginaPantalla p = pagina_base("Portal WiFi", e.mqtt);
  linea(p, Tono::normal, "Manten BOOT %lu s", static_cast<unsigned long>(BOTON_PORTAL_MS / 1000));
  linea(p, Tono::normal, "para cambiar la red");
  uint32_t avance = presionado_ms * 100 / BOTON_PORTAL_MS;
  p.progreso = static_cast<int8_t>(avance > 100 ? 100 : avance);
  pantalla_dibujar(p);
}

// resume lo que, al cambiar, debe verse enseguida (llega una orden, cae la conexion...).
uint32_t firma(const EstadoNodo& e) {
  return e.enviadas * 31u + e.no_enviadas * 17u + e.ordenes * 7u + (e.mqtt ? 2u : 0u) +
         (WiFi.status() == WL_CONNECTED ? 4u : 0u);
}

}  // namespace

void interfaz_iniciar(const Hardware& hw, const ConfigRed& red) {
  hay_pantalla = pantalla_iniciar(hw.pantalla, hw.oled_direccion);
  if (!hay_pantalla) {
    return;
  }
  PaginaPantalla p = pagina_base(titulo_kit(red.id_kit), false);
  linea(p, Tono::normal, "Iniciando...");
  linea(p, Tono::normal, "Conectando a:");
  linea(p, Tono::bien, "%s", red.ssid);
  linea(p, Tono::normal, "BOOT 3s: cambiar red");
  pantalla_dibujar(p);
}

void interfaz_atender(const EstadoNodo& estado, EventoBoton evento, uint32_t presionado_ms) {
  (void)evento;  // con una sola pantalla, el toque corto no hace nada
  if (!hay_pantalla) {
    return;
  }
  uint32_t ahora = millis();
  // mantener el boton es una accion del usuario: se le responde aunque se espere una orden.
  if (presionado_ms >= BOTON_AVISO_MS) {
    if (ahora - ultimo_dibujo_ms >= REFRESCO_BOTON_MS) {
      dibujar_boton(estado, presionado_ms);
      ultimo_dibujo_ms = ahora;
      mostrando_boton = true;
    }
    return;
  }
  if (mostrando_boton) {
    mostrando_boton = false;
    sucio = true;
  }
  // el dibujo bloquea unos ms: no se hace entre la lectura publicada y su orden.
  if (estado.esperando_orden && ahora - estado.espera_desde_ms < PANTALLA_ESPERA_ORDEN_MS) {
    return;
  }
  uint32_t firma_actual = firma(estado);
  if (!sucio && firma_actual == firma_anterior && ahora - ultimo_dibujo_ms < PANTALLA_REFRESCO_MS) {
    return;
  }
  pantalla_dibujar(armar_pagina(estado));
  ultimo_dibujo_ms = ahora;
  firma_anterior = firma_actual;
  sucio = false;
}

void interfaz_portal(const ConfigRed& red) {
  if (!hay_pantalla) {
    return;
  }
  // se muestra la clave del portal para no tener que buscarla: quien ve la pantalla
  // ya tiene el equipo en la mano.
  PaginaPantalla p = pagina_base("Portal WiFi", false);
  p.barras_wifi = -1;
  linea(p, Tono::normal, "Conecta el celular a:");
  linea(p, Tono::bien, "%s", red.nombre_ap);
  linea(p, Tono::bien, "Clave: %s", red.clave_ap);
  linea(p, Tono::normal, "Abre 192.168.4.1");
  linea(p, Tono::normal, "Se cierra en %d min", PORTAL_TIMEOUT_S / 60);
  pantalla_dibujar(p);
}
