// pantalla lcd ssd1283a de 1,6" (130x130, spi) con la libreria arduino_gfx.
// se dibuja en un lienzo en ram (33 kb) y se envia entero de una vez: asi no
// parpadea y el envio por spi a 27 mhz tarda unos 10 ms.
// cableado por defecto (configuracion.h): sck 18, mosi/sda 23, cs 5, a0/dc 16, rst 17;
// vcc y led a 3v3.

#include <Arduino.h>
#include <Arduino_GFX_Library.h>

#include "configuracion.h"
#include "pantalla_controladores.h"

namespace {

constexpr int16_t ANCHO = 130;
constexpr int16_t ALTO = 130;
constexpr int32_t VELOCIDAD_SPI = 27000000;

constexpr int16_t ALTO_CABECERA = 16;
constexpr int16_t Y_PRIMERA_LINEA = 23;
constexpr int16_t ALTO_LINEA = 18;
constexpr int16_t X_TEXTO = 3;
constexpr int16_t Y_PROGRESO = 113;
constexpr int16_t Y_PUNTOS = 125;

// colores rgb565.
constexpr uint16_t NEGRO = 0x0000;
constexpr uint16_t BLANCO = 0xFFFF;
constexpr uint16_t GRIS = 0x8410;
constexpr uint16_t VERDE = 0x07E0;
constexpr uint16_t VERDE_OSCURO = 0x0320;
constexpr uint16_t AMARILLO = 0xFFE0;
constexpr uint16_t ROJO = 0xF800;

Arduino_DataBus* bus = nullptr;
Arduino_GFX* lcd = nullptr;
Arduino_Canvas* lienzo = nullptr;
bool lista = false;

// color del texto de una linea segun su tono.
// parametros: tono, resaltado pedido por la pagina.
// retorna: color rgb565.
uint16_t color_de(Tono tono) {
  switch (tono) {
    case Tono::bien:
      return VERDE;
    case Tono::aviso:
      return AMARILLO;
    case Tono::mal:
      return ROJO;
    default:
      return BLANCO;
  }
}

// dibuja las barras de senal wifi en la esquina derecha de la cabecera.
// parametros: barras, 0 a 4, o -1 sin wifi (se dibuja una x roja).
void dibujar_wifi(int8_t barras) {
  const int16_t x0 = 110;
  const int16_t base = 12;
  if (barras < 0) {
    lienzo->drawLine(x0, base - 8, x0 + 8, base, ROJO);
    lienzo->drawLine(x0, base, x0 + 8, base - 8, ROJO);
    return;
  }
  for (int8_t i = 0; i < 4; i++) {
    int16_t alto = 3 + 2 * i;
    int16_t x = x0 + 4 * i;
    if (i < barras) {
      lienzo->fillRect(x, base - alto, 3, alto, BLANCO);
    } else {
      lienzo->drawRect(x, base - alto, 3, alto, GRIS);
    }
  }
}

// dibuja la cabecera: titulo, estado del broker y senal wifi.
// parametros: pagina, de donde salen el titulo, mqtt y las barras.
void dibujar_cabecera(const PaginaPantalla& pagina) {
  lienzo->fillRect(0, 0, ANCHO, ALTO_CABECERA, VERDE_OSCURO);
  lienzo->setTextSize(1);
  lienzo->setTextColor(BLANCO);
  lienzo->setCursor(X_TEXTO, 4);
  lienzo->print(pagina.titulo);
  // m verde con sesion mqtt, roja sin ella.
  lienzo->setTextColor(pagina.mqtt ? VERDE : ROJO);
  lienzo->setCursor(100, 4);
  lienzo->print('M');
  dibujar_wifi(pagina.barras_wifi);
}

// dibuja la barra de progreso y los puntos que indican la pagina actual.
// parametros: pagina, con progreso (-1 sin barra), indice y total.
void dibujar_pie(const PaginaPantalla& pagina) {
  if (pagina.progreso >= 0) {
    int16_t lleno = static_cast<int16_t>((ANCHO - 8) * pagina.progreso / 100);
    lienzo->drawRect(3, Y_PROGRESO, ANCHO - 6, 8, BLANCO);
    lienzo->fillRect(4, Y_PROGRESO + 1, lleno, 6, AMARILLO);
  }
  if (pagina.total == 0) {
    return;
  }
  const int16_t paso = 10;
  int16_t x = ANCHO / 2 - (pagina.total - 1) * paso / 2;
  for (uint8_t i = 0; i < pagina.total; i++, x += paso) {
    if (i == pagina.indice) {
      lienzo->fillCircle(x, Y_PUNTOS, 3, BLANCO);
    } else {
      lienzo->drawCircle(x, Y_PUNTOS, 2, GRIS);
    }
  }
}

}  // namespace

bool lcd_iniciar() {
  bus = new Arduino_ESP32SPI(PIN_LCD_DC, PIN_LCD_CS, PIN_LCD_SCK, PIN_LCD_MOSI, GFX_NOT_DEFINED);
  lcd = new Arduino_SSD1283A(bus, PIN_LCD_RST, 0);
  lienzo = new Arduino_Canvas(ANCHO, ALTO, lcd);
  lista = lienzo->begin(VELOCIDAD_SPI);
  if (!lista) {
    Serial.println("pantalla: la lcd no arranco (sin memoria para el lienzo)");
  }
  return lista;
}

void lcd_dibujar(const PaginaPantalla& pagina) {
  if (!lista) {
    return;
  }
  lienzo->fillScreen(NEGRO);
  dibujar_cabecera(pagina);
  lienzo->setTextSize(1);
  for (uint8_t i = 0; i < pagina.cantidad && i < PANTALLA_LINEAS; i++) {
    lienzo->setTextColor(color_de(pagina.lineas[i].tono));
    lienzo->setCursor(X_TEXTO, Y_PRIMERA_LINEA + i * ALTO_LINEA);
    lienzo->print(pagina.lineas[i].texto);
  }
  dibujar_pie(pagina);
  lienzo->flush();
}
