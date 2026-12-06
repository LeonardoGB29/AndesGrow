// pantalla del nodo: dibuja una pagina de texto (titulo y hasta 5 lineas) en la
// pantalla detectada al arrancar (ver hardware.h). la misma pagina sirve para la lcd
// ssd1283a de 130x130 (spi) y para la oled de 1,3" de 128x64 (i2c).
// solo usa caracteres ascii: las fuentes de las pantallas no traen tildes.

#ifndef ANDESGROW_PANTALLA_H
#define ANDESGROW_PANTALLA_H

#include <stddef.h>
#include <stdint.h>

#include "hardware.h"

// caracteres visibles por linea en ambas pantallas (6 px por caracter).
static const size_t PANTALLA_COLUMNAS = 21;
// lineas de una pagina bajo el titulo: es lo que cabe en la oled de 64 px.
static const size_t PANTALLA_LINEAS = 5;

// como se resalta una linea: color en la lcd; en la oled, aviso y mal van en negativo.
enum class Tono : uint8_t { normal, bien, aviso, mal };

struct LineaPantalla {
  char texto[PANTALLA_COLUMNAS + 1];
  Tono tono;
};

struct PaginaPantalla {
  char titulo[PANTALLA_COLUMNAS + 1];
  LineaPantalla lineas[PANTALLA_LINEAS];
  uint8_t cantidad;    // lineas usadas
  uint8_t indice;      // pagina actual, desde 0
  uint8_t total;       // paginas que hay; 0 oculta el indicador
  int8_t barras_wifi;  // 0 a 4; -1 sin wifi
  bool mqtt;           // sesion con el broker activa
  int8_t progreso;     // 0 a 100 dibuja una barra abajo; -1 la oculta
};

// pone en marcha la pantalla del tipo indicado (oled_direccion solo para la oled).
// retorna false si no hay pantalla o no responde (el nodo sigue sin ella).
bool pantalla_iniciar(TipoPantalla tipo, uint8_t oled_direccion);

// dibuja la pagina completa. bloquea unos 10 ms en la lcd y hasta unos 25 ms en la
// oled (solo envia las franjas que cambiaron); no hace nada si la pantalla no arranco.
void pantalla_dibujar(const PaginaPantalla& pagina);

#endif
