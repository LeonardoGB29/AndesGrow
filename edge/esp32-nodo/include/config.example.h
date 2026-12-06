// configuracion del nodo edge de andesgrow.
// copiar este archivo a include/config.h y completar los datos de la parcela.
// config.h no se versiona (esta en .gitignore); si no existe, el build usa este ejemplo.

#ifndef ANDESGROW_CONFIG_H
#define ANDESGROW_CONFIG_H

// ---- red wifi de la parcela ----
#define WIFI_SSID "nombre_de_la_red"
#define WIFI_CLAVE "clave_de_la_red"
// cada cuanto se reintenta la conexion wifi si se cae (ms).
#define WIFI_REINTENTO_MS 10000UL

// ---- broker mqtt (mosquitto en la raspberry pi) ----
#define MQTT_HOST "192.168.1.50"
#define MQTT_PUERTO 1883
// cada cuanto se reintenta la conexion al broker si se cae (ms).
#define MQTT_REINTENTO_MS 5000UL
// plazo (s) para abrir el socket tcp y, aparte, para la respuesta del broker;
// cada reintento bloquea como maximo el doble de este valor.
#define MQTT_TIMEOUT_S 2
// segundos sin trafico tras los que el broker da por caido al nodo y publica el last will.
#define MQTT_KEEPALIVE_S 15
// tamano del buffer de pubsubclient (bytes); la lectura json ocupa unos 260.
#define MQTT_BUFFER_BYTES 512

// ---- identidad del nodo ----
// vacio: al conectarse al broker el kit toma el primer nombre libre (KIT_001, KIT_002...)
// y lo guarda; se puede cambiar en el portal. un nombre aqui ("KIT_002") lo fija.
#define ID_KIT ""

// ---- modo de lectura: 0 = sensores reales, 1 = lecturas simuladas ----
// este valor lo usa el entorno por defecto de platformio.ini (nodo). los entornos
// real y simulado lo reemplazan con un build flag, sin editar este archivo.
#ifndef MODO_SIMULADO
#define MODO_SIMULADO 0
#endif

// ---- sensores presentes en el kit (solo modo real): 1 = conectado, 0 = falta ----
// sin tensiometro, SWT_20cm_cBar se estima desde la humedad a 20 cm con la curva
// de retencion del contrato. sin el hl-69 de 40 cm, VWC_40cm_% toma la humedad a 20 cm.
// SENSOR_AUTO: se busca al arrancar (vale para el tensiometro y el ds18b20).
#ifndef TIENE_TENSIOMETRO
#define TIENE_TENSIOMETRO SENSOR_AUTO
#endif
#ifndef TIENE_HL69_40CM
#define TIENE_HL69_40CM 1
#endif
// sin ds18b20, T_soil_C se estima con el ciclo diario del modo simulado (sin ruido).
#ifndef TIENE_DS18B20
#define TIENE_DS18B20 SENSOR_AUTO
#endif

// ---- portal de configuracion wifi ----
// manteniendo presionado el boton BOOT (gpio 0) durante BOTON_PORTAL_MS, el nodo
// crea la red "AndesGrow-{ID_KIT}" con la pagina http://192.168.4.1 para elegir
// otra red wifi y la ip del fog. lo guardado ahi reemplaza a WIFI_SSID, WIFI_CLAVE
// y MQTT_HOST. si no hay red configurada, el portal se abre solo al arrancar.
#define PIN_BOTON_PORTAL 0
#define BOTON_PORTAL_MS 3000UL
// segundos que el portal espera antes de cerrarse y reiniciar el nodo.
#define PORTAL_TIMEOUT_S 300
// clave wpa2 de la red del portal (8 caracteres o mas). vacia: cada kit genera la suya,
// la guarda y la muestra en la pantalla al abrir el portal (y por el puerto serie).
#define AP_CLAVE ""

// ---- pantalla ----
// PANTALLA_AUTO busca una oled por i2c y, si no hay, usa la lcd. tambien se puede fijar:
// PANTALLA_NINGUNA, PANTALLA_LCD_SSD1283A (lcd 1,6" 130x130 por spi),
// PANTALLA_OLED_SH1106 u PANTALLA_OLED_SSD1306 (oled 1,3" 128x64 por i2c).
// en automatico la oled se trata como sh1106; si su imagen sale corrida 2 pixeles,
// definir OLED_SSD1306 1.
// muestra el kit, la red, el envio y la respuesta del fog; con el portal, su red y clave.
// cableado lcd: sda 23, sck 18, cs 5, a0 16, rst 17, vcc y led a 3v3.
// cableado oled: sda 25, scl 33, vcc a 3v3. otros pines: PIN_LCD_* y PIN_OLED_*.
// la lcd usa por defecto los gpio 16 y 17 del tensiometro: si el kit tiene ambos, se
// usa el tensiometro y la pantalla queda apagada (mover uno con PIN_LCD_* o PIN_HX710B_*).
#ifndef PANTALLA
#define PANTALLA PANTALLA_AUTO
#endif

// ---- pines ----
// los hl-69 van a entradas del adc1 (gpio 32 a 39): el adc2 no funciona con el wifi encendido.
#define PIN_HL69_20CM 34
#define PIN_HL69_40CM 35
// linea de datos onewire del ds18b20 (con resistencia de 4.7 k a 3.3 v).
#define PIN_DS18B20 4
// hx710b del tensiometro (sensor de presion mps20n0040d).
#define PIN_HX710B_DOUT 16
#define PIN_HX710B_SCK 17
// salida que representa la valvula: led integrado o modulo rele.
#define PIN_VALVULA 2
// nivel logico que abre la valvula (HIGH para el led; muchos reles se activan con LOW).
#define NIVEL_VALVULA_ABIERTA HIGH

// ---- calibracion de los hl-69 (valor crudo del adc de 12 bits, 0 a 4095) ----
// adc con la sonda al aire (0 %) y sumergida en agua (100 %).
#define HL69_20CM_ADC_SECO 4095
#define HL69_20CM_ADC_HUMEDO 1400
#define HL69_40CM_ADC_SECO 4095
#define HL69_40CM_ADC_HUMEDO 1400
// muestras del adc que se promedian en cada lectura.
#define HL69_MUESTRAS 8

// ---- calibracion del tensiometro: cbar = (crudo - offset) * factor ----
// offset: valor crudo del hx710b con el tensiometro abierto a la atmosfera (0 cbar).
#define TENSIOMETRO_OFFSET 0L
// factor: cbar por cuenta del hx710b, obtenido con una succion conocida.
#define TENSIOMETRO_FACTOR 0.00001f
// espera maxima a que el hx710b tenga un dato listo (ms); si vence, la lectura falla.
#define HX710B_TIMEOUT_MS 200UL

// ---- publicacion ----
// periodo entre lecturas publicadas (ms).
#define PERIODO_PUBLICACION_MS 10000UL
// cuantas lecturas enviadas se recuerdan para calcular el rtt de las ordenes.
#define TAM_BUFFER_RTT 16

// ---- riego ----
// milisegundos que la valvula queda abierta por cada minuto de la orden.
// demo: 1000 (1 minuto real = 1 segundo). campo: 60000.
#define MS_POR_MINUTO_RIEGO 1000UL

// ---- modo simulado ----
// horas de desfase del ciclo diario entre kits consecutivos.
#define SIM_DESFASE_HORAS_POR_KIT 0.5f
// amplitud del ruido que se suma a cada medida simulada.
#define SIM_RUIDO_HUMEDAD 0.6f
#define SIM_RUIDO_TEMPERATURA 0.3f
#define SIM_RUIDO_TENSION 0.8f

// ---- reloj ----
// servidor ntp de la red local (la raspberry pi), para tener hora sin internet.
// se consulta primero; la pi debe servir hora (por ejemplo con chrony).
#define NTP_SERVIDOR_LOCAL "192.168.1.50"
// servidor ntp de internet, de respaldo.
#define NTP_SERVIDOR "pool.ntp.org"
// zona horaria de lima en formato posix (utc-5, sin horario de verano).
#define ZONA_HORARIA "<-05>5"

#endif
