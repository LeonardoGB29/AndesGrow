// controladores de cada pantalla; solo los usa pantalla.cpp para despachar.

#ifndef ANDESGROW_PANTALLA_CONTROLADORES_H
#define ANDESGROW_PANTALLA_CONTROLADORES_H

#include "pantalla.h"

bool lcd_iniciar();
void lcd_dibujar(const PaginaPantalla& pagina);

bool oled_iniciar(bool ssd1306, uint8_t direccion);
void oled_dibujar(const PaginaPantalla& pagina);

#endif
