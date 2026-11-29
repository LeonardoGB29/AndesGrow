// nodo edge de andesgrow para esp32.
// que hace: cada 10 s lee (o simula) humedad a 20 y 40 cm, temperatura del suelo
// y tension, publica la lectura por mqtt al fog y obedece la orden de riego que
// el fog devuelve, encendiendo el led o rele que representa la valvula.
// tambien mide el tiempo de ida y vuelta de cada orden para el experimento e1.
// los mensajes y topicos siguen docs/contrato.md; las constantes estan en config.h.

#include <Arduino.h>
#include <ArduinoJson.h>
#include <DallasTemperature.h>
#include <HX711.h>
#include <OneWire.h>
#include <PubSubClient.h>
#include <WiFi.h>
#include <math.h>
#include <sys/time.h>
#include <time.h>

// se usa la ruta relativa porque el sdk de espressif trae otros archivos llamados
// config.h; si la copia local no existe o no es la del nodo, se cae al ejemplo.
#if __has_include("../include/config.h")
#include "../include/config.h"
#endif
#ifndef ANDESGROW_CONFIG_H
#include "../include/config.example.h"
#endif

// medidas de un ciclo, con los mismos campos del contrato; nan indica sensor con falla.
struct Lectura {
  float humedad_20cm;
  float humedad_40cm;
  float temp_suelo;
  float tension_20cm;
  float tension_40cm;
  float temp_ambiente;
};

// orden del fog ya interpretada; valida es false si el json no cumple el contrato.
struct Orden {
  bool valida;
  bool regar;
  bool revisar;
  uint32_t minutos;
  uint32_t seq_ref;
};

// registro de una lectura enviada, para calcular el rtt cuando llega su orden.
struct Envio {
  bool ocupado;
  uint32_t seq;
  int64_t ts_envio_ms;
};

// epoca minima que se acepta como reloj sincronizado (noviembre de 2023).
static const time_t EPOCA_MINIMA_S = 1700000000;
static const size_t TAM_TOPICO = 48;
// valores crudos de 24 bits que el hx710b solo entrega si esta desconectado o saturado.
static const long HX710B_CRUDO_MAXIMO = 0x7FFFFFL;
static const long HX710B_CRUDO_MINIMO = -0x800000L;

static WiFiClient cliente_wifi;
static PubSubClient mqtt(cliente_wifi);
static OneWire bus_onewire(PIN_DS18B20);
static DallasTemperature sonda_suelo(&bus_onewire);
static HX711 tensiometro;

static char topico_lectura[TAM_TOPICO];
static char topico_orden[TAM_TOPICO];
static char topico_estado[TAM_TOPICO];
static char topico_metricas[TAM_TOPICO];

static uint32_t seq_actual = 0;
static Envio envios[TAM_BUFFER_RTT];
static size_t indice_envio = 0;

static bool valvula_abierta = false;
static uint32_t riego_inicio_ms = 0;
static uint32_t riego_duracion_ms = 0;

// indica si el reloj ya fue ajustado por ntp.
// parametros: ninguno.
// retorna: true si la hora del sistema es posterior a la epoca minima aceptada.
static bool reloj_sincronizado() {
  return time(nullptr) > EPOCA_MINIMA_S;
}

// obtiene la hora actual del reloj del sistema.
// parametros: ninguno.
// retorna: milisegundos desde la epoca unix (utc) en 64 bits.
static int64_t ahora_epoca_ms() {
  struct timeval tv;
  gettimeofday(&tv, nullptr);
  return static_cast<int64_t>(tv.tv_sec) * 1000LL + tv.tv_usec / 1000;
}

// calcula la hora local de lima como numero decimal.
// parametros: ninguno (usa la zona horaria configurada en el arranque).
// retorna: hora del dia entre 0 y 24, con minutos y segundos como fraccion.
static float hora_local_decimal() {
  time_t ahora = time(nullptr);
  struct tm local;
  localtime_r(&ahora, &local);
  return local.tm_hour + local.tm_min / 60.0f + local.tm_sec / 3600.0f;
}

// escribe la hora local en formato iso 8601 con segundos y sin zona.
// parametros: destino, buffer de salida; tam, capacidad del buffer (minimo 20).
// retorna: nada; deja en destino un texto como 2026-12-01t10:15:00 (con t mayuscula).
static void formatear_timestamp(char* destino, size_t tam) {
  time_t ahora = time(nullptr);
  struct tm local;
  localtime_r(&ahora, &local);
  strftime(destino, tam, "%Y-%m-%dT%H:%M:%S", &local);
}

// redondea una medida a un decimal para que el json sea compacto.
// parametros: valor, medida a redondear.
// retorna: el valor con un decimal.
static float redondear_1(float valor) {
  return roundf(valor * 10.0f) / 10.0f;
}

// limita un valor a un intervalo cerrado.
// parametros: valor, numero a limitar; minimo y maximo, extremos del intervalo.
// retorna: el valor si esta dentro del intervalo, o el extremo mas cercano.
static float acotar(float valor, float minimo, float maximo) {
  return fminf(fmaxf(valor, minimo), maximo);
}

// arma los cuatro topicos mqtt del nodo a partir de su identificador.
// parametros: ninguno (usa el id del kit de config.h).
// retorna: nada; efecto secundario: llena los buffers globales de topicos.
static void armar_topicos() {
  snprintf(topico_lectura, TAM_TOPICO, "andesgrow/%s/lectura", ID_KIT);
  snprintf(topico_orden, TAM_TOPICO, "andesgrow/%s/orden", ID_KIT);
  snprintf(topico_estado, TAM_TOPICO, "andesgrow/%s/estado", ID_KIT);
  snprintf(topico_metricas, TAM_TOPICO, "andesgrow/%s/metricas", ID_KIT);
}

// mantiene la conexion wifi sin bloquear el ciclo principal.
// parametros: ninguno (usa la red y la clave de config.h).
// retorna: true si el wifi esta conectado; si no, lanza un intento cada
// WIFI_REINTENTO_MS y retorna false de inmediato.
bool conectar_wifi() {
  static bool primer_intento = true;
  static uint32_t ultimo_intento_ms = 0;
  if (WiFi.status() == WL_CONNECTED) {
    return true;
  }
  uint32_t ahora = millis();
  if (!primer_intento && ahora - ultimo_intento_ms < WIFI_REINTENTO_MS) {
    return false;
  }
  primer_intento = false;
  ultimo_intento_ms = ahora;
  Serial.printf("wifi: conectando a %s\n", WIFI_SSID);
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_CLAVE);
  return false;
}

// mantiene la sesion con el broker mqtt del fog.
// parametros: ninguno (usa host, puerto e id del kit de config.h).
// retorna: true si hay sesion activa. si no la hay y ya paso MQTT_REINTENTO_MS,
// intenta conectar registrando el last will "offline" retenido (qos 1); al
// lograrlo publica "online" retenido y se suscribe a la orden con qos 1.
// el intento bloquea como maximo 2 * MQTT_TIMEOUT_S: un plazo para abrir el
// socket tcp y otro para recibir la respuesta del broker.
// nota: el contrato pide qos 1 para el estado, pero pubsubclient solo publica
// en qos 0, asi que "online" sale en qos 0; al ser retenido y enviarse justo
// despues de conectar por tcp en la red local, el riesgo de perderlo es minimo.
bool conectar_mqtt() {
  static bool primer_intento = true;
  static uint32_t ultimo_intento_ms = 0;
  if (mqtt.connected()) {
    return true;
  }
  uint32_t ahora = millis();
  if (!primer_intento && ahora - ultimo_intento_ms < MQTT_REINTENTO_MS) {
    return false;
  }
  primer_intento = false;
  ultimo_intento_ms = ahora;
  if (!mqtt.connect("andesgrow-" ID_KIT, topico_estado, 1, true, "offline")) {
    Serial.printf("mqtt: sin conexion, estado=%d\n", mqtt.state());
    return false;
  }
  mqtt.publish(topico_estado, "online", true);
  mqtt.subscribe(topico_orden, 1);
  Serial.printf("mqtt: conectado a %s:%d\n", MQTT_HOST, MQTT_PUERTO);
  return true;
}

// prepara el ds18b20 y el hx710b para el modo real.
// parametros: ninguno (usa los pines de config.h).
// retorna: nada; efecto secundario: deja pedida la primera conversion de temperatura.
static void iniciar_sensores() {
  analogReadResolution(12);
  sonda_suelo.begin();
  // la conversion tarda unos 750 ms; se pide sin esperar y se recoge en el ciclo siguiente.
  sonda_suelo.setWaitForConversion(false);
  sonda_suelo.requestTemperatures();
  // ganancia 128 = 25 pulsos de reloj, que en el hx710b selecciona la entrada diferencial.
  tensiometro.begin(PIN_HX710B_DOUT, PIN_HX710B_SCK, 128);
  // la libreria deja dout sin pull-up en el esp32; se activa para que un cable
  // suelto se lea en alto, es decir, como dato no listo.
  pinMode(PIN_HX710B_DOUT, INPUT_PULLUP);
}

// indica si un valor crudo del hx710b es imposible con el sensor conectado.
// parametros: crudo, valor de 24 bits con signo leido del hx710b.
// retorna: true si todos los bits salieron iguales (0 o -1, linea de datos fija)
// o si el conversor esta saturado en uno de sus extremos.
static bool crudo_tension_invalido(long crudo) {
  return crudo == 0 || crudo == -1 || crudo >= HX710B_CRUDO_MAXIMO ||
         crudo <= HX710B_CRUDO_MINIMO;
}

// lee un hl-69 por el adc y lo convierte a porcentaje de humedad.
// parametros: pin, entrada del adc1; adc_seco y adc_humedo, calibracion de esa sonda.
// retorna: humedad volumetrica entre 0 y 100; nan si la calibracion es invalida.
static float leer_humedad(uint8_t pin, int adc_seco, int adc_humedo) {
  if (adc_seco == adc_humedo) {
    return NAN;
  }
  long suma = 0;
  for (int i = 0; i < HL69_MUESTRAS; i++) {
    suma += analogRead(pin);
  }
  float crudo = static_cast<float>(suma) / HL69_MUESTRAS;
  float porcentaje = (adc_seco - crudo) * 100.0f / (adc_seco - adc_humedo);
  return acotar(porcentaje, 0.0f, 100.0f);
}

// recoge la temperatura del ds18b20 y deja pedida la conversion siguiente.
// parametros: ninguno.
// retorna: temperatura del suelo en grados celsius; nan si la sonda no responde.
static float leer_temperatura_suelo() {
  float grados = sonda_suelo.getTempCByIndex(0);
  sonda_suelo.requestTemperatures();
  return grados == DEVICE_DISCONNECTED_C ? NAN : grados;
}

// lee el tensiometro (mps20n0040d + hx710b) y convierte a centibares.
// parametros: ninguno (usa offset y factor de config.h).
// retorna: tension del suelo entre 0 y 100 cbar; nan si el hx710b no entrega dato
// a tiempo o entrega un valor crudo imposible (desconectado o saturado).
static float leer_tension() {
  if (!tensiometro.wait_ready_timeout(HX710B_TIMEOUT_MS)) {
    return NAN;
  }
  long crudo = tensiometro.read();
  if (crudo_tension_invalido(crudo)) {
    return NAN;
  }
  float cbar = (crudo - TENSIOMETRO_OFFSET) * TENSIOMETRO_FACTOR;
  return acotar(cbar, 0.0f, 100.0f);
}

// estima la tension a 40 cm, donde el kit no tiene tensiometro.
// parametros: humedad_40cm, humedad volumetrica a 40 cm en porcentaje.
// retorna: tension en cbar con la curva de retencion del contrato; nan si la humedad es nan.
static float estimar_tension_40cm(float humedad_40cm) {
  float seco = 1.0f - humedad_40cm / 100.0f;
  return 100.0f * seco * seco;
}

// estima la temperatura del aire, que el kit no mide.
// parametros: temp_suelo, temperatura del suelo; hora, hora local decimal.
// retorna: temperatura ambiente con el termino diurno del contrato; nan si la del suelo es nan.
static float estimar_temp_ambiente(float temp_suelo, float hora) {
  return temp_suelo + 2.5f * sinf((hora - 7.0f) * PI / 12.0f);
}

// lee los tres sensores del nodo y arma la lectura.
// parametros: ninguno (usa los pines y la calibracion de config.h).
// retorna: struct lectura con humedad, temperatura y tension, mas los dos campos
// estimados; valores nan si un sensor falla.
Lectura leer_sensores() {
  Lectura lectura;
  lectura.humedad_20cm = leer_humedad(PIN_HL69_20CM, HL69_20CM_ADC_SECO, HL69_20CM_ADC_HUMEDO);
  lectura.humedad_40cm = leer_humedad(PIN_HL69_40CM, HL69_40CM_ADC_SECO, HL69_40CM_ADC_HUMEDO);
  lectura.temp_suelo = leer_temperatura_suelo();
  lectura.tension_20cm = leer_tension();
  lectura.tension_40cm = estimar_tension_40cm(lectura.humedad_40cm);
  lectura.temp_ambiente = estimar_temp_ambiente(lectura.temp_suelo, hora_local_decimal());
  return lectura;
}

// calcula la radiacion solar relativa de una hora del dia.
// parametros: hora, hora decimal entre 0 y 24.
// retorna: 0 de noche y una media onda senoidal entre las 6 y las 18, con pico 1 al mediodia.
static float radiacion_solar(float hora) {
  if (hora < 6.0f || hora > 18.0f) {
    return 0.0f;
  }
  return sinf((hora - 6.0f) / 12.0f * PI);
}

// genera un ruido uniforme pequeno para las medidas simuladas.
// parametros: amplitud, desviacion maxima hacia cada lado.
// retorna: numero aleatorio entre -amplitud y +amplitud.
static float ruido(float amplitud) {
  return random(-1000, 1001) / 1000.0f * amplitud;
}

// calcula el desfase horario del kit para que los nodos simulados no sean identicos.
// parametros: ninguno (toma el numero final del id del kit).
// retorna: horas de desfase; 0 para el primer kit.
static float desfase_del_kit() {
  const char* guion = strrchr(ID_KIT, '_');
  int numero = guion != nullptr ? atoi(guion + 1) : 1;
  return (numero - 1) * SIM_DESFASE_HORAS_POR_KIT;
}

// genera una lectura realista sin sensores, con el mismo ciclo diario del simulador del fog.
// parametros: ninguno (usa la hora local, el id del kit y los ruidos de config.h).
// retorna: struct lectura completa; el suelo se seca y se calienta en las horas de sol.
Lectura simular_lectura() {
  float hora = fmodf(hora_local_decimal() + desfase_del_kit(), 24.0f);
  float sol = radiacion_solar(hora);
  Lectura lectura;
  lectura.humedad_20cm = acotar(45.0f - 18.0f * sol + ruido(SIM_RUIDO_HUMEDAD), 0.0f, 100.0f);
  lectura.humedad_40cm = acotar(52.0f - 10.0f * sol + ruido(SIM_RUIDO_HUMEDAD), 0.0f, 100.0f);
  lectura.temp_suelo = 15.0f + 9.0f * sol + ruido(SIM_RUIDO_TEMPERATURA);
  lectura.tension_20cm = acotar(10.0f + 50.0f * sol + ruido(SIM_RUIDO_TENSION), 0.0f, 100.0f);
  lectura.tension_40cm = acotar(8.0f + 35.0f * sol + ruido(SIM_RUIDO_TENSION), 0.0f, 100.0f);
  lectura.temp_ambiente = 14.0f + 12.0f * sol + ruido(SIM_RUIDO_TEMPERATURA);
  return lectura;
}

// comprueba que ninguna medida de la lectura sea nan.
// parametros: lectura, medidas del ciclo.
// retorna: true si todos los sensores entregaron un valor.
static bool lectura_completa(const Lectura& lectura) {
  return !isnan(lectura.humedad_20cm) && !isnan(lectura.humedad_40cm) &&
         !isnan(lectura.temp_suelo) && !isnan(lectura.tension_20cm) &&
         !isnan(lectura.tension_40cm) && !isnan(lectura.temp_ambiente);
}

// guarda en el buffer circular el instante de envio de una lectura.
// parametros: seq, numero de la lectura; ts_envio_ms, epoca en ms en que se envio.
// retorna: nada; efecto secundario: sobrescribe el registro mas antiguo.
static void recordar_envio(uint32_t seq, int64_t ts_envio_ms) {
  envios[indice_envio] = {true, seq, ts_envio_ms};
  indice_envio = (indice_envio + 1) % TAM_BUFFER_RTT;
}

// busca en el buffer circular cuando se envio una lectura.
// parametros: seq, numero de la lectura buscada.
// retorna: epoca en ms del envio, o -1 si ese seq ya no esta en el buffer.
static int64_t buscar_envio(uint32_t seq) {
  for (const Envio& envio : envios) {
    if (envio.ocupado && envio.seq == seq) {
      return envio.ts_envio_ms;
    }
  }
  return -1;
}

// publica una lectura en el topico del kit con el formato del contrato.
// parametros: lectura, medidas del ciclo (reales o simuladas).
// retorna: true si se publico. no publica (retorna false) si algun sensor fallo,
// si el reloj aun no esta sincronizado por ntp o si no hay sesion mqtt.
// efectos secundarios: incrementa el seq y registra el envio para medir el rtt.
bool publicar_lectura(const Lectura& lectura) {
  if (!lectura_completa(lectura)) {
    Serial.println("lectura descartada: un sensor no respondio");
    return false;
  }
  if (!reloj_sincronizado() || !mqtt.connected()) {
    return false;
  }
  char timestamp[20];
  formatear_timestamp(timestamp, sizeof(timestamp));
  int64_t ts_envio_ms = ahora_epoca_ms();

  JsonDocument doc;
  doc["id_kit"] = ID_KIT;
  doc["seq"] = seq_actual;
  doc["ts_envio_ms"] = ts_envio_ms;
  doc["timestamp"] = timestamp;
  doc["VWC_20cm_%"] = redondear_1(lectura.humedad_20cm);
  doc["VWC_40cm_%"] = redondear_1(lectura.humedad_40cm);
  doc["T_soil_C"] = redondear_1(lectura.temp_suelo);
  doc["SWT_20cm_cBar"] = redondear_1(lectura.tension_20cm);
  doc["SWT_40cm_cBar"] = redondear_1(lectura.tension_40cm);
  doc["temperatura_ambiente"] = redondear_1(lectura.temp_ambiente);
  doc["modo"] = MODO_SIMULADO ? "simulado" : "real";

  char carga[MQTT_BUFFER_BYTES];
  size_t largo = serializeJson(doc, carga, sizeof(carga));
  // el contrato pide qos 1 para la lectura, pero pubsubclient solo publica en qos 0.
  // se acepta porque el broker esta en la misma red local y cada lectura lleva seq,
  // de modo que el fog puede detectar huecos; la suscripcion a la orden si usa qos 1.
  if (!mqtt.publish(topico_lectura, reinterpret_cast<const uint8_t*>(carga), largo, false)) {
    Serial.println("mqtt: no se pudo publicar la lectura");
    return false;
  }
  recordar_envio(seq_actual, ts_envio_ms);
  seq_actual++;
  return true;
}

// cambia el estado de la salida que representa la valvula.
// parametros: abrir, true para encender el led o rele y false para apagarlo.
// retorna: nada; efecto secundario: escribe el pin de la valvula.
static void fijar_valvula(bool abrir) {
  valvula_abierta = abrir;
  digitalWrite(PIN_VALVULA, abrir ? NIVEL_VALVULA_ABIERTA : !NIVEL_VALVULA_ABIERTA);
}

// cierra la valvula cuando se cumple el tiempo de riego, sin usar delay.
// parametros: ninguno; se llama en cada vuelta del ciclo principal.
// retorna: nada; efecto secundario: apaga el led o rele al vencer el riego.
static void actualizar_valvula() {
  if (valvula_abierta && millis() - riego_inicio_ms >= riego_duracion_ms) {
    fijar_valvula(false);
    Serial.println("riego: terminado");
  }
}

// ejecuta la decision del fog sobre la valvula.
// parametros: orden, orden ya interpretada.
// retorna: nada. si la accion es regar y la valvula esta cerrada, la abre durante
// minutos por MS_POR_MINUTO_RIEGO. el fog manda una orden por lectura, asi que
// mientras hay un riego en curso las ordenes regar, vigilar y no_regar se ignoran
// y el riego termina por tiempo; solo revisar lo corta antes.
void aplicar_orden(const Orden& orden) {
  if (orden.revisar) {
    if (valvula_abierta) {
      fijar_valvula(false);
      Serial.println("riego: cortado por orden revisar");
    }
    return;
  }
  if (valvula_abierta || !orden.regar || orden.minutos == 0) {
    return;
  }
  riego_inicio_ms = millis();
  riego_duracion_ms = orden.minutos * MS_POR_MINUTO_RIEGO;
  fijar_valvula(true);
  Serial.printf("riego: %u min (%u ms)\n", static_cast<unsigned>(orden.minutos),
                static_cast<unsigned>(riego_duracion_ms));
}

// convierte el json de una orden en un struct.
// parametros: carga, bytes recibidos; largo, cantidad de bytes.
// retorna: orden con valida en false si el json no se puede leer o le faltan
// accion, minutos o seq_ref con el tipo del contrato.
static Orden interpretar_orden(const uint8_t* carga, unsigned int largo) {
  Orden orden = {false, false, false, 0, 0};
  JsonDocument doc;
  if (deserializeJson(doc, carga, largo) != DeserializationError::Ok) {
    return orden;
  }
  if (!doc["accion"].is<const char*>() || !doc["minutos"].is<uint32_t>() ||
      !doc["seq_ref"].is<uint32_t>()) {
    return orden;
  }
  orden.valida = true;
  const char* accion = doc["accion"].as<const char*>();
  orden.regar = strcmp(accion, "regar") == 0;
  orden.revisar = strcmp(accion, "revisar") == 0;
  orden.minutos = doc["minutos"].as<uint32_t>();
  orden.seq_ref = doc["seq_ref"].as<uint32_t>();
  return orden;
}

// calcula y reporta el tiempo de ida y vuelta de una orden (experimento e1).
// parametros: seq_ref, lectura que origino la orden; ts_recepcion_ms, epoca en ms de llegada.
// retorna: nada. si el seq sigue en el buffer imprime "rtt seq=<n> ms=<n>" por
// serial y publica la metrica del contrato en el topico de metricas (qos 0).
static void reportar_rtt(uint32_t seq_ref, int64_t ts_recepcion_ms) {
  int64_t ts_envio_ms = buscar_envio(seq_ref);
  if (ts_envio_ms < 0) {
    return;
  }
  long rtt_ms = static_cast<long>(ts_recepcion_ms - ts_envio_ms);
  Serial.printf("rtt seq=%u ms=%ld\n", static_cast<unsigned>(seq_ref), rtt_ms);

  JsonDocument doc;
  doc["id_kit"] = ID_KIT;
  doc["seq_ref"] = seq_ref;
  doc["rtt_ms"] = rtt_ms;
  doc["ts_envio_ms"] = ts_envio_ms;
  doc["ts_recepcion_ms"] = ts_recepcion_ms;
  char carga[160];
  size_t largo = serializeJson(doc, carga, sizeof(carga));
  mqtt.publish(topico_metricas, reinterpret_cast<const uint8_t*>(carga), largo, false);
}

// atiende los mensajes mqtt entrantes; pubsubclient la llama desde mqtt.loop().
// parametros: topico, topico del mensaje; carga, bytes del json; largo, cantidad de bytes.
// retorna: nada. si el mensaje es una orden valida para este kit, mide el rtt y
// aplica la orden; cualquier otro mensaje se ignora.
void al_recibir_orden(char* topico, uint8_t* carga, unsigned int largo) {
  // la hora se toma antes de interpretar el json para no sumar ese tiempo al rtt.
  int64_t ts_recepcion_ms = ahora_epoca_ms();
  if (strcmp(topico, topico_orden) != 0) {
    return;
  }
  // se interpreta antes de publicar la metrica porque publicar reutiliza el buffer de carga.
  Orden orden = interpretar_orden(carga, largo);
  if (!orden.valida) {
    Serial.println("orden descartada: json invalido");
    return;
  }
  reportar_rtt(orden.seq_ref, ts_recepcion_ms);
  aplicar_orden(orden);
}

// obtiene las medidas del ciclo segun el modo compilado.
// parametros: ninguno.
// retorna: lectura simulada si MODO_SIMULADO vale 1; si no, la de los sensores.
static Lectura obtener_lectura() {
  return MODO_SIMULADO ? simular_lectura() : leer_sensores();
}

// arranque del nodo.
// parametros: ninguno.
// retorna: nada; configura serial, valvula, sensores, wifi, reloj ntp y cliente mqtt.
void setup() {
  Serial.begin(115200);
  pinMode(PIN_VALVULA, OUTPUT);
  fijar_valvula(false);
  randomSeed(esp_random());
  armar_topicos();
  if (!MODO_SIMULADO) {
    iniciar_sensores();
  }
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  // el servidor local va primero para que el nodo tenga hora aunque no haya internet.
  configTzTime(ZONA_HORARIA, NTP_SERVIDOR_LOCAL, NTP_SERVIDOR);
  // plazo de apertura del socket tcp, en segundos; sin esto el cliente espera 3 s.
  cliente_wifi.setTimeout(MQTT_TIMEOUT_S);
  mqtt.setServer(MQTT_HOST, MQTT_PUERTO);
  mqtt.setCallback(al_recibir_orden);
  mqtt.setBufferSize(MQTT_BUFFER_BYTES);
  mqtt.setKeepAlive(MQTT_KEEPALIVE_S);
  mqtt.setSocketTimeout(MQTT_TIMEOUT_S);
  Serial.printf("andesgrow %s modo=%s\n", ID_KIT, MODO_SIMULADO ? "simulado" : "real");
}

// ciclo principal sin esperas bloqueantes.
// parametros: ninguno.
// retorna: nada; controla la valvula, mantiene wifi y mqtt, atiende ordenes y
// publica una lectura cada PERIODO_PUBLICACION_MS.
void loop() {
  static uint32_t ultima_publicacion_ms = 0;
  // la valvula se revisa antes de reconectar porque un intento de conexion al
  // broker puede bloquear unos segundos.
  actualizar_valvula();
  if (conectar_wifi() && conectar_mqtt()) {
    mqtt.loop();
  }
  uint32_t ahora = millis();
  if (ahora - ultima_publicacion_ms >= PERIODO_PUBLICACION_MS) {
    ultima_publicacion_ms = ahora;
    publicar_lectura(obtener_lectura());
  }
}
