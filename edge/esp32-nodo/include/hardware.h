// deteccion del hardware del kit al arrancar, para usar el mismo firmware en todos:
// - pantalla: si una oled responde por i2c (sda 25, scl 33) se usa la oled; si no, y
//   los gpio 16/17 no tienen un hx710b, se asume la lcd ssd1283a (que no se puede
//   leer por spi: si no esta, dibujar no tiene efecto).
// - tensiometro: el hx710b baja DOUT cuando tiene un dato listo (unas 10 veces por s).
// los valores TIENE_TENSIOMETRO y PANTALLA de config.h distintos de AUTO mandan sobre
// la deteccion.

#ifndef ANDESGROW_HARDWARE_H
#define ANDESGROW_HARDWARE_H

#include <stdint.h>

enum class TipoPantalla : uint8_t { ninguna, lcd, oled_sh1106, oled_ssd1306 };

struct Hardware {
  TipoPantalla pantalla;
  uint8_t oled_direccion;  // 0x3C o 0x3D si la pantalla es oled
  bool tensiometro;
};

// detecta el hardware. bloquea como maximo unos 250 ms; llamar una vez en setup,
// antes de iniciar la pantalla y los sensores.
Hardware hardware_detectar();

// nombre corto para el log serial.
const char* hardware_nombre_pantalla(TipoPantalla tipo);

#endif
