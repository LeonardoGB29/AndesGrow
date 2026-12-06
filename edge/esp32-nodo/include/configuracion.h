// punto unico de configuracion del nodo: carga include/config.h si existe y, si no,
// el ejemplo; despues completa con valores por defecto las opciones que un config.h
// copiado de una version anterior todavia no tenga.

#ifndef ANDESGROW_CONFIGURACION_H
#define ANDESGROW_CONFIGURACION_H

// se usa la ruta relativa porque el sdk de espressif trae otros archivos llamados
// config.h; si la copia local no existe o no es la del nodo, se cae al ejemplo.
#if __has_include("../include/config.h")
#include "../include/config.h"
#endif
#ifndef ANDESGROW_CONFIG_H
#include "../include/config.example.h"
#endif

// ---- sensores presentes (un config.h antiguo asume el kit completo) ----
// SENSOR_AUTO: el firmware busca el sensor al arrancar (solo ds18b20 y tensiometro).
#define SENSOR_AUTO 2
#ifndef TIENE_TENSIOMETRO
#define TIENE_TENSIOMETRO 1
#endif
#ifndef TIENE_HL69_40CM
#define TIENE_HL69_40CM 1
#endif
#ifndef TIENE_DS18B20
#define TIENE_DS18B20 1
#endif

// ---- portal de configuracion wifi ----
#ifndef PIN_BOTON_PORTAL
#define PIN_BOTON_PORTAL 0
#endif
#ifndef BOTON_PORTAL_MS
#define BOTON_PORTAL_MS 3000UL
#endif
#ifndef PORTAL_TIMEOUT_S
#define PORTAL_TIMEOUT_S 300
#endif
#ifndef AP_CLAVE
#define AP_CLAVE ""
#endif

// ---- pantalla ----
#define PANTALLA_NINGUNA 0
#define PANTALLA_LCD_SSD1283A 1
#define PANTALLA_OLED_SH1106 2
#define PANTALLA_OLED_SSD1306 3
// busca una oled por i2c y, si no hay, usa la lcd (ver hardware.h).
#define PANTALLA_AUTO 4
#ifndef PANTALLA
#define PANTALLA PANTALLA_NINGUNA
#endif
// controlador de la oled en modo automatico: 0 sh1106 (modulo jmd1.3a), 1 ssd1306.
#ifndef OLED_SSD1306
#define OLED_SSD1306 0
#endif
#define PANTALLA_ES_OLED (PANTALLA == PANTALLA_OLED_SH1106 || PANTALLA == PANTALLA_OLED_SSD1306)
// lcd ssd1283a por spi (mismo cableado que el validador nfc del equipo).
#ifndef PIN_LCD_SCK
#define PIN_LCD_SCK 18
#endif
#ifndef PIN_LCD_MOSI
#define PIN_LCD_MOSI 23
#endif
#ifndef PIN_LCD_CS
#define PIN_LCD_CS 5
#endif
#ifndef PIN_LCD_DC
#define PIN_LCD_DC 16
#endif
#ifndef PIN_LCD_RST
#define PIN_LCD_RST 17
#endif
// oled por i2c, en un bus propio.
#ifndef PIN_OLED_SDA
#define PIN_OLED_SDA 25
#endif
#ifndef PIN_OLED_SCL
#define PIN_OLED_SCL 33
#endif
#ifndef OLED_DIRECCION
#define OLED_DIRECCION 0x3C
#endif
// cada cuanto se refresca la pagina aunque nada cambie (contadores de segundos).
#ifndef PANTALLA_REFRESCO_MS
#define PANTALLA_REFRESCO_MS 1000UL
#endif
// tras publicar una lectura no se dibuja hasta que llega la orden o pasa este plazo,
// para que el dibujo no retrase la recepcion de la orden ni sume al rtt.
#ifndef PANTALLA_ESPERA_ORDEN_MS
#define PANTALLA_ESPERA_ORDEN_MS 1500UL
#endif

// el hx710b del tensiometro usa por defecto los mismos gpio 16 y 17 que la lcd.
#if PANTALLA == PANTALLA_LCD_SSD1283A && TIENE_TENSIOMETRO == 1 && !MODO_SIMULADO
#if PIN_HX710B_DOUT == PIN_LCD_DC || PIN_HX710B_DOUT == PIN_LCD_RST ||     PIN_HX710B_SCK == PIN_LCD_DC || PIN_HX710B_SCK == PIN_LCD_RST
#error "el tensiometro y la lcd comparten gpio: cambia PIN_HX710B_* o PIN_LCD_DC/RST en config.h"
#endif
#endif

#endif
