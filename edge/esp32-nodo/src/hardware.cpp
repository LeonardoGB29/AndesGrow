// deteccion del hardware del kit. ver hardware.h.

#include "hardware.h"

#include <Arduino.h>
#include <Wire.h>

#include "configuracion.h"

namespace {

// direcciones i2c posibles de la oled (la serigrafia 0x78/0x7A es la misma en 8 bits).
constexpr uint8_t OLED_DIRECCIONES[] = {0x3C, 0x3D};
constexpr uint32_t VELOCIDAD_I2C = 400000;
constexpr int PULSOS_LIBERAR = 9;
// el hx710b entrega unos 10 datos por segundo: en 250 ms tiene que bajar DOUT.
constexpr uint32_t ESPERA_HX710B_MS = 250;

// comprueba que el bus i2c de la oled este libre. una oled que no se reinicio con el
// esp32 puede quedar reteniendo sda (se suelta con pulsos de reloj) o scl (solo se
// suelta quitando la corriente). retorna: true si sda y scl quedaron en alto.
bool liberar_bus_oled() {
  pinMode(PIN_OLED_SDA, INPUT_PULLUP);
  pinMode(PIN_OLED_SCL, INPUT_PULLUP);
  delayMicroseconds(10);
  if (digitalRead(PIN_OLED_SCL) == LOW) {
    return false;
  }
  pinMode(PIN_OLED_SCL, OUTPUT_OPEN_DRAIN);
  for (int i = 0; i < PULSOS_LIBERAR && digitalRead(PIN_OLED_SDA) == LOW; i++) {
    digitalWrite(PIN_OLED_SCL, LOW);
    delayMicroseconds(5);
    digitalWrite(PIN_OLED_SCL, HIGH);
    delayMicroseconds(5);
  }
  pinMode(PIN_OLED_SCL, INPUT_PULLUP);
  return digitalRead(PIN_OLED_SDA) == HIGH;
}

// busca la oled en su bus. retorna: su direccion, o 0 si no responde.
uint8_t buscar_oled() {
  if (!liberar_bus_oled()) {
    Serial.println("hardware: bus i2c de la oled bloqueado (scl en bajo); desenchufa el usb 15 s");
    return 0;
  }
  Wire.begin(PIN_OLED_SDA, PIN_OLED_SCL, VELOCIDAD_I2C);
  for (uint8_t direccion : OLED_DIRECCIONES) {
    Wire.beginTransmission(direccion);
    if (Wire.endTransmission() == 0) {
      return direccion;
    }
  }
  // sin oled se devuelven los pines para que no queden tomados por el i2c.
  Wire.end();
  return 0;
}

// indica si hay un hx710b en sus pines: con SCK en bajo, DOUT baja al tener un dato.
bool hay_hx710b() {
  pinMode(PIN_HX710B_SCK, OUTPUT);
  digitalWrite(PIN_HX710B_SCK, LOW);
  pinMode(PIN_HX710B_DOUT, INPUT_PULLUP);
  uint32_t inicio = millis();
  while (millis() - inicio < ESPERA_HX710B_MS) {
    if (digitalRead(PIN_HX710B_DOUT) == LOW) {
      return true;
    }
    delay(1);
  }
  return false;
}

TipoPantalla tipo_oled() {
  return OLED_SSD1306 ? TipoPantalla::oled_ssd1306 : TipoPantalla::oled_sh1106;
}

// pantalla fijada en config.h (cualquier valor distinto de PANTALLA_AUTO).
TipoPantalla pantalla_fija() {
  switch (PANTALLA) {
    case PANTALLA_LCD_SSD1283A:
      return TipoPantalla::lcd;
    case PANTALLA_OLED_SH1106:
      return TipoPantalla::oled_sh1106;
    case PANTALLA_OLED_SSD1306:
      return TipoPantalla::oled_ssd1306;
    default:
      return TipoPantalla::ninguna;
  }
}

// los pines del tensiometro chocan con los de la lcd (dc y rst por defecto).
bool tensiometro_choca_con_lcd() {
  return PIN_HX710B_DOUT == PIN_LCD_DC || PIN_HX710B_DOUT == PIN_LCD_RST ||
         PIN_HX710B_SCK == PIN_LCD_DC || PIN_HX710B_SCK == PIN_LCD_RST;
}

}  // namespace

Hardware hardware_detectar() {
  Hardware hw = {TipoPantalla::ninguna, 0, false};
  bool pantalla_auto = PANTALLA == PANTALLA_AUTO;
  bool oled_posible = pantalla_auto || PANTALLA_ES_OLED;
  if (oled_posible) {
    hw.oled_direccion = buscar_oled();
  }
  if (!pantalla_auto) {
    hw.pantalla = pantalla_fija();
    if (hw.oled_direccion == 0) {
      hw.oled_direccion = OLED_DIRECCION;
    }
  } else if (hw.oled_direccion != 0) {
    hw.pantalla = tipo_oled();
  }

  if (MODO_SIMULADO || TIENE_TENSIOMETRO == 0) {
    hw.tensiometro = false;
  } else if (TIENE_TENSIOMETRO == 1) {
    hw.tensiometro = true;
  } else {
    hw.tensiometro = hay_hx710b();
  }

  // en modo automatico y sin oled, la lcd se asume salvo que sus pines los use el hx710b.
  if (pantalla_auto && hw.pantalla == TipoPantalla::ninguna) {
    hw.pantalla = hw.tensiometro && tensiometro_choca_con_lcd() ? TipoPantalla::ninguna
                                                                : TipoPantalla::lcd;
  }
  if (hw.pantalla == TipoPantalla::lcd && hw.tensiometro && tensiometro_choca_con_lcd()) {
    Serial.println("hardware: la lcd y el tensiometro comparten gpio; se usa solo el tensiometro");
    hw.pantalla = TipoPantalla::ninguna;
  }
  return hw;
}

const char* hardware_nombre_pantalla(TipoPantalla tipo) {
  switch (tipo) {
    case TipoPantalla::lcd:
      return "lcd ssd1283a";
    case TipoPantalla::oled_sh1106:
      return "oled sh1106";
    case TipoPantalla::oled_ssd1306:
      return "oled ssd1306";
    default:
      return "ninguna";
  }
}
