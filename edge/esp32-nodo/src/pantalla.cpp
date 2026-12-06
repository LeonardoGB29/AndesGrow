// elige el controlador de la pantalla detectada y le pasa las paginas. ver pantalla.h.

#include "pantalla.h"

#include <Arduino.h>

#include "pantalla_controladores.h"

namespace {

TipoPantalla activa = TipoPantalla::ninguna;

}  // namespace

bool pantalla_iniciar(TipoPantalla tipo, uint8_t oled_direccion) {
  bool lista = false;
  switch (tipo) {
    case TipoPantalla::lcd:
      lista = lcd_iniciar();
      break;
    case TipoPantalla::oled_sh1106:
    case TipoPantalla::oled_ssd1306:
      lista = oled_iniciar(tipo == TipoPantalla::oled_ssd1306, oled_direccion);
      break;
    default:
      break;
  }
  activa = lista ? tipo : TipoPantalla::ninguna;
  return lista;
}

void pantalla_dibujar(const PaginaPantalla& pagina) {
  switch (activa) {
    case TipoPantalla::lcd:
      lcd_dibujar(pagina);
      break;
    case TipoPantalla::oled_sh1106:
    case TipoPantalla::oled_ssd1306:
      oled_dibujar(pagina);
      break;
    default:
      break;
  }
}
