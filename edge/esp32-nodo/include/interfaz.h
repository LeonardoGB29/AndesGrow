// interfaz del nodo en la pantalla: una sola pagina con el kit, la red (nombre, ip y
// senal), el envio de lecturas y la respuesta del fog; al abrir el portal muestra su
// red y su clave. main.cpp anota en EstadoNodo lo que pasa y llama a
// interfaz_atender en cada vuelta del ciclo.
// para no sumar latencia, no se dibuja mientras se espera la orden de una lectura.

#ifndef ANDESGROW_INTERFAZ_H
#define ANDESGROW_INTERFAZ_H

#include <stddef.h>
#include <stdint.h>

#include "hardware.h"
#include "red.h"

static const size_t INTERFAZ_TAM_TEXTO = 12;

// lo que el nodo hizo hasta ahora; lo escribe main.cpp y solo lo lee la interfaz.
struct EstadoNodo {
  const char* id_kit = "";     // nombre del kit; vacio mientras se asigna (vive en ConfigRed)
  const char* ssid = "";       // red configurada (vive en ConfigRed, global)
  const char* fog_host = "";   // ip del broker (idem)
  bool mqtt = false;           // sesion activa con el broker
  bool reloj = false;          // hora sincronizada por ntp

  // envios
  uint32_t enviadas = 0;
  uint32_t no_enviadas = 0;
  uint32_t ultimo_seq = 0;
  uint32_t ultimo_envio_ms = 0;  // millis() del ultimo envio; valido si enviadas > 0
  char motivo_fallo[INTERFAZ_TAM_TEXTO] = "";  // ultimo intento fallido; vacio si el ultimo salio
  bool esperando_orden = false;  // se publico una lectura y su orden no llego
  uint32_t espera_desde_ms = 0;

  // ultima lectura enviada
  float hum20 = 0, hum40 = 0, temp_suelo = 0, tension20 = 0, tension40 = 0, temp_aire = 0;

  // ultima orden recibida
  uint32_t ordenes = 0;
  char accion[INTERFAZ_TAM_TEXTO] = "";
  uint32_t minutos = 0;
  long rtt_ms = -1;  // -1 si no se pudo medir
  bool valvula = false;
  uint32_t riego_resta_ms = 0;
};

// pone en marcha la pantalla detectada y muestra que el nodo esta arrancando.
void interfaz_iniciar(const Hardware& hw, const ConfigRed& red);

// atiende el boton y redibuja si hace falta; no bloquea mas que el dibujo.
// parametros: estado, lo que anoto main.cpp; evento y presionado_ms, de red_leer_boton.
void interfaz_atender(const EstadoNodo& estado, EventoBoton evento, uint32_t presionado_ms);

// muestra la red y la clave del portal (antes de que este bloquee).
void interfaz_portal(const ConfigRed& red);

#endif
