// pantalla oled de 1,3" (128x64, i2c) con la libreria u8g2: controlador sh1106
// o ssd1306 (OLED_SSD1306 en config.h). si la imagen sale corrida
// 2 pixeles o con ruido en un borde, el modulo lleva el otro controlador.
// va en un bus i2c propio (sda 25, scl 33 por defecto). solo se envian las franjas
// de 8 filas que cambiaron: la pantalla entera por i2c a 400 khz tarda unos 25 ms.

#include <Arduino.h>
#include <U8g2lib.h>
#include <Wire.h>
#include <string.h>

#include "configuracion.h"
#include "pantalla_controladores.h"

namespace {

constexpr int ANCHO = 128;
constexpr int ALTO = 64;
constexpr int FRANJAS = ALTO / 8;
constexpr uint32_t VELOCIDAD_I2C = 400000;
constexpr int ALTO_CABECERA = 11;
constexpr int ALTO_LINEA = 10;

// se crea al iniciar, con el controlador que corresponda.
U8G2* oled = nullptr;

bool lista = false;
// copia de lo ultimo enviado, para mandar solo las franjas que cambiaron.
uint8_t enviado[FRANJAS * ANCHO];
bool enviado_valido = false;

// envia a la oled solo las franjas de 8 filas distintas de la copia anterior.
void enviar_cambios() {
  const uint8_t* buffer = oled->getBufferPtr();
  if (!enviado_valido) {
    oled->sendBuffer();
    memcpy(enviado, buffer, sizeof(enviado));
    enviado_valido = true;
    return;
  }
  for (int franja = 0; franja < FRANJAS; franja++) {
    const size_t inicio = static_cast<size_t>(franja) * ANCHO;
    if (memcmp(enviado + inicio, buffer + inicio, ANCHO) == 0) {
      continue;
    }
    oled->updateDisplayArea(0, franja, ANCHO / 8, 1);
    memcpy(enviado + inicio, buffer + inicio, ANCHO);
  }
}

// dibuja las barras de senal wifi en la esquina derecha de la cabecera.
// parametros: barras, 0 a 4, o -1 sin wifi (se dibuja una x).
void dibujar_wifi(int8_t barras) {
  const int x0 = 113;
  const int base = 8;
  if (barras < 0) {
    oled->drawLine(x0, base - 7, x0 + 7, base);
    oled->drawLine(x0, base, x0 + 7, base - 7);
    return;
  }
  for (int8_t i = 0; i < 4; i++) {
    int alto = 2 + 2 * i;
    int x = x0 + 4 * i;
    if (i < barras) {
      oled->drawBox(x, base - alto + 1, 3, alto);
    } else {
      oled->drawPixel(x + 1, base);
    }
  }
}

// dibuja la cabecera: titulo, pagina, estado del broker y senal wifi.
void dibujar_cabecera(const PaginaPantalla& pagina) {
  oled->drawStr(0, 0, pagina.titulo);
  if (pagina.total > 0) {
    char numero[8];
    snprintf(numero, sizeof(numero), "%u/%u", pagina.indice + 1, pagina.total);
    oled->drawStr(84, 0, numero);
  }
  // m con sesion mqtt; un punto sin ella.
  if (pagina.mqtt) {
    oled->drawStr(104, 0, "M");
  } else {
    oled->drawPixel(106, 6);
  }
  dibujar_wifi(pagina.barras_wifi);
  oled->drawHLine(0, ALTO_CABECERA - 1, ANCHO);
}

// dibuja una linea; las de aviso o mal van en negativo para que se noten sin color.
void dibujar_linea(const LineaPantalla& linea, int y) {
  bool negativo = linea.tono == Tono::aviso || linea.tono == Tono::mal;
  if (negativo) {
    oled->drawBox(0, y - 1, ANCHO, ALTO_LINEA);
    oled->setDrawColor(0);
  }
  oled->drawStr(1, y, linea.texto);
  oled->setDrawColor(1);
}

// dibuja la barra de progreso en las ultimas filas.
void dibujar_progreso(int8_t progreso) {
  if (progreso < 0) {
    return;
  }
  oled->drawFrame(0, ALTO - 6, ANCHO, 6);
  oled->drawBox(1, ALTO - 5, (ANCHO - 2) * progreso / 100, 4);
}

}  // namespace

bool oled_iniciar(bool ssd1306, uint8_t direccion) {
  // el bus ya lo dejo listo hardware_detectar() al encontrar la oled.
  if (ssd1306) {
    oled = new U8G2_SSD1306_128X64_NONAME_F_HW_I2C(U8G2_R0, U8X8_PIN_NONE);
  } else {
    oled = new U8G2_SH1106_128X64_NONAME_F_HW_I2C(U8G2_R0, U8X8_PIN_NONE);
  }
  oled->setI2CAddress(direccion << 1);
  oled->begin();
  oled->setBusClock(VELOCIDAD_I2C);
  oled->setFont(u8g2_font_6x10_tf);
  oled->setFontPosTop();
  oled->setFontMode(1);
  lista = true;
  return true;
}

void oled_dibujar(const PaginaPantalla& pagina) {
  if (!lista) {
    return;
  }
  oled->clearBuffer();
  dibujar_cabecera(pagina);
  for (uint8_t i = 0; i < pagina.cantidad && i < PANTALLA_LINEAS; i++) {
    dibujar_linea(pagina.lineas[i], ALTO_CABECERA + 1 + i * ALTO_LINEA);
  }
  dibujar_progreso(pagina.progreso);
  enviar_cambios();
}
