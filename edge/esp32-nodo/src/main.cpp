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

#include "configuracion.h"
#include "hardware.h"
#include "interfaz.h"
#include "red.h"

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
  char accion[INTERFAZ_TAM_TEXTO];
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
// mayor numero de kit que se asigna solo (KIT_001 a KIT_999).
static const int NUMERO_KIT_MAXIMO = 999;
// tiempo que se escuchan los estados retenidos de los kits al pedir nombre.
static const uint32_t ESPERA_RETENIDOS_MS = 1500;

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

// red wifi e ip del fog: de la nvs (portal) o, si no hay, de config.h.
static ConfigRed red;
// lo que muestra la pantalla: envios, ultima lectura y ultima orden.
static EstadoNodo estado_ui;
// hardware detectado al arrancar y sensores que se leen (los demas se estiman).
static Hardware hw;
static bool tiene_ds18b20 = false;
static bool tiene_tensiometro = false;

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
// parametros: ninguno (usa el nombre del kit de la nvs o de config.h).
// retorna: nada; efecto secundario: llena los buffers globales de topicos.
static void armar_topicos() {
  snprintf(topico_lectura, TAM_TOPICO, "andesgrow/%s/lectura", red.id_kit);
  snprintf(topico_orden, TAM_TOPICO, "andesgrow/%s/orden", red.id_kit);
  snprintf(topico_estado, TAM_TOPICO, "andesgrow/%s/estado", red.id_kit);
  snprintf(topico_metricas, TAM_TOPICO, "andesgrow/%s/metricas", red.id_kit);
}

// mantiene la conexion wifi sin bloquear el ciclo principal.
// parametros: ninguno (usa la red guardada por el portal o la de config.h).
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
  // estado del intento anterior: 1 red no encontrada, 4 fallo (suele ser la clave),
  // 6 desconectado (aun negociando o rechazado por el router).
  Serial.printf("wifi: conectando a %s (estado anterior=%d)\n", red.ssid, WiFi.status());
  WiFi.disconnect();
  WiFi.begin(red.ssid, red.clave);
  return false;
}

void al_recibir_orden(char* topico, uint8_t* carga, unsigned int largo);

// anota el kit de un topico andesgrow/{id_kit}/estado como nombre ya usado.
// parametros: topico, topico recibido; ocupados, numeros de kit ya vistos (indice = numero).
static void anotar_kit_ocupado(const char* topico, bool* ocupados) {
  const char* inicio = strchr(topico, '/');
  const char* fin = inicio != nullptr ? strchr(inicio + 1, '/') : nullptr;
  if (fin == nullptr || static_cast<size_t>(fin - inicio - 1) >= RED_TAM_KIT) {
    return;
  }
  char id_kit[RED_TAM_KIT];
  snprintf(id_kit, sizeof(id_kit), "%.*s", static_cast<int>(fin - inicio - 1), inicio + 1);
  if (red_kit_valido(id_kit)) {
    ocupados[atoi(id_kit + 4)] = true;
  }
}

// le pone nombre a un kit nuevo: lee del broker los estados retenidos de los kits que
// ya existen (andesgrow/+/estado; cada kit deja "online" u "offline" retenido) y toma
// el primer KIT_NNN libre, que queda guardado en la nvs. si dos kits nuevos arrancan a
// la vez podrian elegir el mismo: conviene encenderlos de a uno, o corregir en el portal.
// parametros: ninguno. retorna: nada; si no logra conectar, se reintenta despues.
static void asignar_nombre() {
  static bool ocupados[NUMERO_KIT_MAXIMO + 1];
  memset(ocupados, 0, sizeof(ocupados));
  char id_cliente[RED_TAM_NOMBRE_AP + 8];
  snprintf(id_cliente, sizeof(id_cliente), "%s-nuevo", red.nombre_ap);
  if (!mqtt.connect(id_cliente)) {
    Serial.printf("nombre: sin conexion al broker, estado=%d\n", mqtt.state());
    return;
  }
  mqtt.setCallback([](char* topico, uint8_t*, unsigned int) {
    anotar_kit_ocupado(topico, ocupados);
  });
  mqtt.subscribe("andesgrow/+/estado");
  uint32_t inicio = millis();
  while (millis() - inicio < ESPERA_RETENIDOS_MS) {
    mqtt.loop();
    delay(10);
  }
  mqtt.disconnect();
  mqtt.setCallback(al_recibir_orden);

  for (int numero = 1; numero <= NUMERO_KIT_MAXIMO; numero++) {
    if (ocupados[numero]) {
      continue;
    }
    char id_kit[RED_TAM_KIT];
    snprintf(id_kit, sizeof(id_kit), "KIT_%03d", numero);
    if (red_guardar_kit(red, id_kit)) {
      armar_topicos();
      Serial.printf("nombre: asignado %s\n", red.id_kit);
    }
    return;
  }
  Serial.println("nombre: no quedan nombres libres");
}

// mantiene la sesion con el broker mqtt del fog.
// parametros: ninguno (usa host y puerto del broker y el nombre del kit).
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
  if (red.id_kit[0] == '\0') {
    // un kit nuevo primero se pone nombre; la sesion normal se abre en el intento siguiente.
    asignar_nombre();
    return false;
  }
  char id_cliente[RED_TAM_KIT + 12];
  snprintf(id_cliente, sizeof(id_cliente), "andesgrow-%s", red.id_kit);
  if (!mqtt.connect(id_cliente, topico_estado, 1, true, "offline")) {
    Serial.printf("mqtt: sin conexion, estado=%d\n", mqtt.state());
    return false;
  }
  mqtt.publish(topico_estado, "online", true);
  mqtt.subscribe(topico_orden, 1);
  Serial.printf("mqtt: conectado a %s:%d\n", red.mqtt_host, MQTT_PUERTO);
  return true;
}

// prepara el ds18b20 y el hx710b para el modo real.
// parametros: ninguno (usa los pines de config.h).
// retorna: nada; efecto secundario: deja pedida la primera conversion de temperatura.
static void iniciar_sensores() {
  analogReadResolution(12);
  if (TIENE_DS18B20 != 0) {
    sonda_suelo.begin();
    // en modo automatico se usa la sonda solo si responde en el bus onewire.
    tiene_ds18b20 = TIENE_DS18B20 == 1 || sonda_suelo.getDeviceCount() > 0;
    // la conversion tarda unos 750 ms; se pide sin esperar y se recoge en el ciclo siguiente.
    sonda_suelo.setWaitForConversion(false);
    sonda_suelo.requestTemperatures();
  }
  tiene_tensiometro = hw.tensiometro;
  if (!tiene_tensiometro) {
    return;
  }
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

// estima la tension de una profundidad sin tensiometro (siempre 40 cm; 20 cm si
// TIENE_TENSIOMETRO vale 0).
// parametros: humedad, humedad volumetrica a esa profundidad en porcentaje.
// retorna: tension en cbar con la curva de retencion del contrato; nan si la humedad es nan.
static float estimar_tension(float humedad) {
  float seco = 1.0f - humedad / 100.0f;
  return 100.0f * seco * seco;
}

static float radiacion_solar(float hora);

// estima la temperatura del suelo cuando el kit no tiene ds18b20 (TIENE_DS18B20 en 0).
// parametros: hora, hora local decimal.
// retorna: grados celsius con el mismo ciclo diario del modo simulado, sin ruido.
static float estimar_temp_suelo(float hora) {
  return 15.0f + 9.0f * radiacion_solar(hora);
}

// estima la temperatura del aire, que el kit no mide.
// parametros: temp_suelo, temperatura del suelo; hora, hora local decimal.
// retorna: temperatura ambiente con el termino diurno del contrato; nan si la del suelo es nan.
static float estimar_temp_ambiente(float temp_suelo, float hora) {
  return temp_suelo + 2.5f * sinf((hora - 7.0f) * PI / 12.0f);
}

// lee los tres sensores del nodo y arma la lectura.
// parametros: ninguno (usa los pines y la calibracion de config.h).
// retorna: struct lectura con humedad, temperatura y tension, mas los campos
// estimados (incluidos los de sensores que el kit no tiene, segun TIENE_* de
// config.h); valores nan si un sensor falla.
Lectura leer_sensores() {
  Lectura lectura;
  lectura.humedad_20cm = leer_humedad(PIN_HL69_20CM, HL69_20CM_ADC_SECO, HL69_20CM_ADC_HUMEDO);
  lectura.humedad_40cm =
      TIENE_HL69_40CM ? leer_humedad(PIN_HL69_40CM, HL69_40CM_ADC_SECO, HL69_40CM_ADC_HUMEDO)
                      : lectura.humedad_20cm;
  float hora = hora_local_decimal();
  lectura.temp_suelo = tiene_ds18b20 ? leer_temperatura_suelo() : estimar_temp_suelo(hora);
  lectura.tension_20cm = tiene_tensiometro ? leer_tension() : estimar_tension(lectura.humedad_20cm);
  lectura.tension_40cm = estimar_tension(lectura.humedad_40cm);
  lectura.temp_ambiente = estimar_temp_ambiente(lectura.temp_suelo, hora);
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
  const char* guion = strrchr(red.id_kit, '_');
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
// anota para la pantalla que una lectura no se pudo enviar y por que.
// parametros: motivo, texto corto (cabe en INTERFAZ_TAM_TEXTO).
static void anotar_fallo(const char* motivo) {
  estado_ui.no_enviadas++;
  snprintf(estado_ui.motivo_fallo, sizeof(estado_ui.motivo_fallo), "%s", motivo);
}

// anota para la pantalla la lectura que acaba de salir.
static void anotar_envio(const Lectura& lectura) {
  estado_ui.enviadas++;
  estado_ui.ultimo_seq = seq_actual;
  estado_ui.ultimo_envio_ms = millis();
  estado_ui.motivo_fallo[0] = '\0';
  estado_ui.esperando_orden = true;
  estado_ui.espera_desde_ms = estado_ui.ultimo_envio_ms;
  estado_ui.hum20 = lectura.humedad_20cm;
  estado_ui.hum40 = lectura.humedad_40cm;
  estado_ui.temp_suelo = lectura.temp_suelo;
  estado_ui.tension20 = lectura.tension_20cm;
  estado_ui.tension40 = lectura.tension_40cm;
  estado_ui.temp_aire = lectura.temp_ambiente;
}

bool publicar_lectura(const Lectura& lectura) {
  if (!lectura_completa(lectura)) {
    Serial.println("lectura descartada: un sensor no respondio");
    anotar_fallo("sensor");
    return false;
  }
  if (!reloj_sincronizado()) {
    anotar_fallo("sin hora");
    return false;
  }
  if (!mqtt.connected()) {
    anotar_fallo(WiFi.status() == WL_CONNECTED ? "sin MQTT" : "sin WiFi");
    return false;
  }
  char timestamp[20];
  formatear_timestamp(timestamp, sizeof(timestamp));
  int64_t ts_envio_ms = ahora_epoca_ms();

  JsonDocument doc;
  doc["id_kit"] = red.id_kit;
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
    anotar_fallo("publicar");
    return false;
  }
  anotar_envio(lectura);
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
  Orden orden = {false, false, false, 0, 0, ""};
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
  snprintf(orden.accion, sizeof(orden.accion), "%s", accion);
  return orden;
}

// calcula y reporta el tiempo de ida y vuelta de una orden (experimento e1).
// parametros: seq_ref, lectura que origino la orden; ts_recepcion_ms, epoca en ms de llegada.
// retorna: el rtt en ms, o -1 si ese seq ya no esta en el buffer. si lo encuentra
// imprime "rtt seq=<n> ms=<n>" por serial y publica la metrica del contrato en el
// topico de metricas (qos 0).
static long reportar_rtt(uint32_t seq_ref, int64_t ts_recepcion_ms) {
  int64_t ts_envio_ms = buscar_envio(seq_ref);
  if (ts_envio_ms < 0) {
    return -1;
  }
  long rtt_ms = static_cast<long>(ts_recepcion_ms - ts_envio_ms);
  Serial.printf("rtt seq=%u ms=%ld\n", static_cast<unsigned>(seq_ref), rtt_ms);

  JsonDocument doc;
  doc["id_kit"] = red.id_kit;
  doc["seq_ref"] = seq_ref;
  doc["rtt_ms"] = rtt_ms;
  doc["ts_envio_ms"] = ts_envio_ms;
  doc["ts_recepcion_ms"] = ts_recepcion_ms;
  char carga[160];
  size_t largo = serializeJson(doc, carga, sizeof(carga));
  mqtt.publish(topico_metricas, reinterpret_cast<const uint8_t*>(carga), largo, false);
  return rtt_ms;
}

// anota para la pantalla la orden recibida y libera el dibujo que esperaba por ella.
static void anotar_orden(const Orden& orden, long rtt_ms) {
  estado_ui.ordenes++;
  snprintf(estado_ui.accion, sizeof(estado_ui.accion), "%s", orden.accion);
  estado_ui.minutos = orden.minutos;
  estado_ui.rtt_ms = rtt_ms;
  estado_ui.esperando_orden = false;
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
  long rtt_ms = reportar_rtt(orden.seq_ref, ts_recepcion_ms);
  aplicar_orden(orden);
  anotar_orden(orden, rtt_ms);
}

// deja la valvula cerrada, avisa al fog que el nodo sale de linea y abre el portal
// de configuracion wifi. no retorna: el portal reinicia el esp32 al terminar.
// parametros: ninguno.
[[noreturn]] static void abrir_portal() {
  fijar_valvula(false);
  if (mqtt.connected()) {
    // una desconexion limpia no dispara el last will, por eso se publica a mano.
    mqtt.publish(topico_estado, "offline", true);
    mqtt.disconnect();
  }
  interfaz_portal(red);
  red_abrir_portal(red);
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
  pinMode(PIN_BOTON_PORTAL, INPUT_PULLUP);
  randomSeed(esp_random());
  hw = hardware_detectar();
  red = red_cargar();
  // con un kit sin nombre los topicos quedan incompletos hasta que asignar_nombre los rearma.
  armar_topicos();
  estado_ui.id_kit = red.id_kit;
  estado_ui.ssid = red.ssid;
  estado_ui.fog_host = red.mqtt_host;
  interfaz_iniciar(hw, red);
  if (!red_configurada(red)) {
    Serial.println("wifi: no hay red configurada; se abre el portal");
    abrir_portal();
  }
  if (!MODO_SIMULADO) {
    iniciar_sensores();
  }
  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  // el servidor local va primero para que el nodo tenga hora aunque no haya internet.
  configTzTime(ZONA_HORARIA, NTP_SERVIDOR_LOCAL, NTP_SERVIDOR);
  // plazo de apertura del socket tcp, en segundos; sin esto el cliente espera 3 s.
  cliente_wifi.setTimeout(MQTT_TIMEOUT_S);
  // pubsubclient guarda el puntero: red es global y vive todo el programa.
  mqtt.setServer(red.mqtt_host, MQTT_PUERTO);
  mqtt.setCallback(al_recibir_orden);
  mqtt.setBufferSize(MQTT_BUFFER_BYTES);
  mqtt.setKeepAlive(MQTT_KEEPALIVE_S);
  mqtt.setSocketTimeout(MQTT_TIMEOUT_S);
  Serial.printf("andesgrow %s modo=%s pantalla=%s tensiometro=%d hl69_40cm=%d ds18b20=%d fog=%s\n",
                red.id_kit[0] != '\0' ? red.id_kit : "(sin nombre)",
                MODO_SIMULADO ? "simulado" : "real", hardware_nombre_pantalla(hw.pantalla),
                tiene_tensiometro, TIENE_HL69_40CM, tiene_ds18b20, red.mqtt_host);
  Serial.printf("portal: mantener BOOT 3 s; red %s\n", red.nombre_ap);
}

// copia a la pantalla el estado que cambia sin eventos: conexion, reloj y valvula.
static void actualizar_estado_ui() {
  estado_ui.mqtt = mqtt.connected();
  estado_ui.reloj = reloj_sincronizado();
  estado_ui.valvula = valvula_abierta;
  uint32_t transcurrido = millis() - riego_inicio_ms;
  estado_ui.riego_resta_ms =
      valvula_abierta && transcurrido < riego_duracion_ms ? riego_duracion_ms - transcurrido : 0;
}

// ciclo principal sin esperas bloqueantes.
// parametros: ninguno.
// retorna: nada; controla la valvula, mantiene wifi y mqtt, atiende ordenes y
// publica una lectura cada PERIODO_PUBLICACION_MS.
void loop() {
  static uint32_t ultima_publicacion_ms = 0;
  uint32_t presionado_ms = 0;
  EventoBoton evento = red_leer_boton(presionado_ms);
  if (evento == EventoBoton::largo) {
    abrir_portal();
  }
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
  actualizar_estado_ui();
  interfaz_atender(estado_ui, evento, presionado_ms);
}
