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

// ---- identidad del nodo: KIT_001, KIT_002 o KIT_003 ----
#define ID_KIT "KIT_001"

// ---- modo de lectura: 0 = sensores reales, 1 = lecturas simuladas ----
// este valor lo usa el entorno por defecto de platformio.ini (nodo). los entornos
// real y simulado lo reemplazan con un build flag, sin editar este archivo.
#ifndef MODO_SIMULADO
#define MODO_SIMULADO 0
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
