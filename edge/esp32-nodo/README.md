# Nodo edge de AndesGrow (ESP32)

Firmware de los tres nodos de la parcela. Cada 10 s lee la humedad del suelo a
20 y 40 cm, la temperatura del suelo y la tensión, publica la lectura por MQTT
al fog (Raspberry Pi) y obedece la orden de riego que recibe, encendiendo el LED
o relé que representa la válvula. Los mensajes y tópicos están definidos en
[`docs/contrato.md`](../../docs/contrato.md).

## Instalar un kit nuevo (sin configurar nada)

El mismo firmware sirve para todos los kits: detecta la pantalla y los sensores y
se pone nombre solo. Con el fog ya corriendo en la red:

1. Conecta el ESP32 por USB a una computadora con Python 3.
2. Desde `edge/esp32-nodo` ejecuta:
   ```bash
   python instalar.py
   ```
   Instala PlatformIO si falta, encuentra el puerto, compila, sube el firmware y
   muestra el arranque del kit. La primera compilación tarda varios minutos.
3. El kit arranca sin red y abre su portal. Su pantalla (y el instalador) muestra
   la red **`AndesGrow-XXXX`** y su **clave**: conéctate con el celular, abre
   `http://192.168.4.1`, elige la red WiFi, escribe la **IP del fog** y deja el
   **nombre del kit vacío** para que se asigne solo. Guarda.
4. El kit reinicia, se conecta y toma el primer nombre libre (`KIT_001`,
   `KIT_002`...), que aparece en la cabecera de la pantalla. Desde ahí envía una
   lectura cada 10 s.

Detalles:

- **Nombre.** El kit lee del broker los estados retenidos (`andesgrow/+/estado`)
  de los kits que ya existen y toma el primer número libre; queda guardado en la
  NVS. Para cambiarlo, escribe otro en el portal (`KIT_` y tres dígitos); para
  que vuelva a elegirse solo, déjalo vacío. Si dos kits nuevos arrancan a la vez
  podrían elegir el mismo: enciéndelos de a uno.
- **Hardware.** Al arrancar busca una OLED por I2C (SDA 25, SCL 33); si no hay,
  usa la LCD. También detecta el DS18B20 y el tensiómetro; lo que falte se estima
  como indica el contrato. El HL-69 de 40 cm no se puede detectar (es analógico):
  si el kit no lo tiene, pon `TIENE_HL69_40CM 0` en `config.h`.
- **Clave del portal.** Sin `AP_CLAVE` en `config.h`, cada kit genera la suya la
  primera vez y la guarda.
- **Fog.** El fog acepta kits que no estén en `KITS` de `fog/.env`, pero conviene
  agregarlos ahí para que avise cuando uno deja de reportar.

## Cableado

| Componente | Señal | Pin del ESP32 | Notas |
|---|---|---|---|
| HL-69 a 20 cm | salida analógica (AO) | GPIO 34 | ADC1; alimentar a 3.3 V |
| HL-69 a 40 cm | salida analógica (AO) | GPIO 35 | ADC1; alimentar a 3.3 V |
| DS18B20 | datos (OneWire) | GPIO 4 | resistencia de 4.7 kΩ entre datos y 3.3 V |
| HX710B del tensiómetro | DOUT | GPIO 16 | el MPS20N0040D va soldado al módulo HX710B |
| HX710B del tensiómetro | SCK | GPIO 17 | alimentar a 3.3 V |
| LED o relé (válvula) | entrada de control | GPIO 2 | el GPIO 2 es el LED integrado de la placa |

Todos los componentes comparten GND con el ESP32. Los HL-69 deben ir en pines
del ADC1 (GPIO 32 a 39) porque el ADC2 no funciona con el WiFi encendido. Los
pines se cambian en `include/config.h`.

## Configuración

```bash
cp include/config.example.h include/config.h
```

`config.h` es opcional: sin él, el firmware usa los valores del ejemplo, que
dejan todo en automático (red y fog desde el portal, nombre asignado por el
broker, pantalla y sensores detectados). Edita `include/config.h` (no se
versiona) solo para fijar algo: la red WiFi, la IP del fog (`MQTT_HOST`), el
nombre (`ID_KIT`, por ejemplo `KIT_002`), los sensores o la calibración. Lo
guardado desde el portal tiene prioridad sobre `config.h`.

Otros valores útiles:

| Constante | Uso |
|---|---|
| `PERIODO_PUBLICACION_MS` | periodo de publicación, 10 s por defecto |
| `MS_POR_MINUTO_RIEGO` | escala del riego: 1000 en la demo (1 minuto = 1 segundo), 60000 en campo |
| `NIVEL_VALVULA_ABIERTA` | `HIGH` para el LED; `LOW` si el relé se activa con nivel bajo |
| `MODO_SIMULADO` | 0 lee los sensores, 1 genera las lecturas; lo usa el entorno `nodo` |
| `TIENE_TENSIOMETRO` | `SENSOR_AUTO` lo busca al arrancar; 1 lee el HX710B; 0 estima `SWT_20cm_cBar` desde la humedad a 20 cm con la curva de retención del contrato |
| `TIENE_HL69_40CM` | 1 lee el HL-69 de 40 cm; 0 usa la humedad a 20 cm como `VWC_40cm_%` |
| `TIENE_DS18B20` | `SENSOR_AUTO` lo busca al arrancar; 1 lee el DS18B20; 0 estima `T_soil_C` con el ciclo diario del modo simulado |
| `AP_CLAVE` | clave WPA2 de la red del portal (8 caracteres o más); vacía, cada kit genera la suya |

## Cambiar la red WiFi sin recompilar (portal)

Manteniendo presionado el botón **BOOT** durante 3 s (`BOTON_PORTAL_MS`), el
nodo publica `offline`, cierra la válvula y crea la red **`AndesGrow-{ID_KIT}`**
(o `AndesGrow-XXXX` con el final de la MAC si aún no tiene nombre). La red y su
clave se ven en la pantalla. Al conectarse a ella con el celular o la laptop se
abre la página de configuración (si no, entrar a `http://192.168.4.1`), donde se
elige la red WiFi de la parcela y se escriben la IP del fog y el nombre del kit.
Al guardar, el nodo reinicia y usa esos datos, que quedan en la NVS y tienen
prioridad sobre `WIFI_SSID`, `WIFI_CLAVE`, `MQTT_HOST` e `ID_KIT` de `config.h`. Si no se guarda nada, el portal se
cierra a los `PORTAL_TIMEOUT_S` segundos y el nodo reinicia con la red anterior.
Si `config.h` no tiene red, el portal se abre solo al arrancar.

## Pantalla

Con `PANTALLA_AUTO` (el valor del ejemplo) el kit busca una OLED por I2C y, si no
hay, usa la LCD. `PANTALLA` en `config.h` también puede fijarla. La misma
interfaz funciona en las dos que usa el equipo:

| Valor | Pantalla | Cableado |
|---|---|---|
| `PANTALLA_LCD_SSD1283A` | LCD 1.6" SPI, 130x130 a color | SDA 23, SCK 18, CS 5, A0 16, RST 17; VCC y LED a 3V3 |
| `PANTALLA_OLED_SH1106` | OLED 1.3" I2C, 128x64 | SDA 25, SCL 33, VCC a 3V3 (bus I2C propio) |
| `PANTALLA_OLED_SSD1306` | igual, para módulos con controlador SSD1306 | igual |
| `PANTALLA_NINGUNA` | sin pantalla | |

En automático la OLED se trata como SH1106 (el módulo JMD1.3A del equipo). Si su
imagen sale corrida 2 píxeles o con ruido en un borde, el módulo lleva SSD1306:
pon `OLED_SSD1306 1` en `config.h`. La LCD usa por defecto los GPIO 16 y 17 del
tensiómetro; si el kit tiene ambos, se usa el tensiómetro y la pantalla queda
apagada hasta mover uno con `PIN_LCD_*` o `PIN_HX710B_*`.

La pantalla es una sola, con el nombre del kit en la cabecera, las barras de
señal WiFi y una `M` que indica la sesión con el broker. Debajo muestra:

- la red WiFi, la IP asignada y la señal en dBm;
- cada cuánto se envían las lecturas y hace cuánto salió la última (o el motivo
  si no salen: `sin WiFi`, `sin MQTT`, `sin hora`, `sensor`);
- la respuesta del fog: el tiempo de ida y vuelta de la última orden.

Al mantener **BOOT** aparece una barra; a los 3 s se abre el portal y la pantalla
muestra la red del portal, su clave y la dirección
`192.168.4.1`, para configurar el nodo sin buscar la clave en otra parte.

Para no sumar latencia, la pantalla no se dibuja entre que sale una lectura y
llega su orden (o pasan `PANTALLA_ESPERA_ORDEN_MS`). Fuera de eso se redibuja al
cambiar algo o cada segundo: unos 10 ms en la LCD y como máximo unos 25 ms en la
OLED, que solo envía las franjas que cambiaron.

| Constante | Uso |
|---|---|
| `NTP_SERVIDOR_LOCAL` | servidor NTP de la red local, que se consulta primero; por defecto la IP de la Raspberry Pi |
| `NTP_SERVIDOR` | servidor NTP de internet, de respaldo; por defecto `pool.ntp.org` |
| `ZONA_HORARIA` | hora de Lima (UTC-5) |

El nodo necesita sincronizar su reloj por NTP antes de publicar, porque cada
lectura lleva `ts_envio_ms` y `timestamp`. Mientras no lo consiga, no publica.
Para que funcione sin internet, la Raspberry Pi debe servir hora en la red local
(por ejemplo con `chrony`) y `NTP_SERVIDOR_LOCAL` debe apuntar a ella; de lo
contrario, un nodo que arranca sin internet queda sin publicar hasta que vuelva
la conexión.

## Calibración

**HL-69.** El valor crudo del ADC baja cuando el suelo está más húmedo.

1. Con la sonda limpia y al aire, anota el valor del ADC: es `HL69_*_ADC_SECO`.
2. Con la sonda sumergida en agua hasta la marca, anota el valor: es `HL69_*_ADC_HUMEDO`.
3. Repite para la sonda de 40 cm. El firmware interpola entre ambos puntos y
   limita el resultado al rango de 0 a 100 %.

**Tensiómetro (MPS20N0040D + HX710B).** La conversión es
`cBar = (crudo - TENSIOMETRO_OFFSET) * TENSIOMETRO_FACTOR`.

1. Con el tensiómetro abierto a la atmósfera, anota el valor crudo del HX710B:
   es `TENSIOMETRO_OFFSET`.
2. Aplica una succión conocida (por ejemplo, una columna de agua de 1 m equivale
   a 9.8 cBar) y anota el valor crudo.
3. `TENSIOMETRO_FACTOR = cBar conocidos / (crudo - offset)`. Si la lectura baja
   al aumentar la succión, el factor es negativo.

Los valores del ejemplo son solo un punto de partida: cada sonda y cada sensor
de presión necesita su propia calibración.

El kit no tiene tensiómetro a 40 cm ni sensor de aire. Como indica el contrato,
el nodo estima `SWT_40cm_cBar` a partir de la humedad a 40 cm y
`temperatura_ambiente` a partir de la temperatura del suelo y la hora.

## Compilar y subir

Requiere [PlatformIO Core](https://docs.platformio.org/en/latest/core/installation/index.html)
(`pip install platformio` en un entorno virtual). Hay tres entornos que compilan
el mismo código:

| Entorno | Lecturas | Uso |
|---|---|---|
| `nodo` (por defecto) | según `MODO_SIMULADO` de `config.h` | uso normal: el modo se elige en la configuración |
| `real` | sensores conectados | fuerza el modo real sin editar archivos |
| `simulado` | generadas con un ciclo diario | fuerza el modo simulado (por ejemplo, nodos B y C sin sensores) |

```bash
pio run                          # compila el entorno nodo
pio run -t upload                # sube el entorno nodo (un solo firmware)
pio run -e real -e simulado      # compila los dos modos
pio run -e real -t upload        # sube el firmware con sensores reales
pio run -e simulado -t upload    # sube el firmware simulado
pio device monitor               # consola serial a 115200 baudios
```

En modo simulado el campo `modo` de la lectura vale `simulado` y cada kit
desfasa su ciclo diario media hora respecto al anterior.

Antes de encender los nodos, el fog debe correr con `FUENTE=mqtt` en
`fog/.env`. Con `FUENTE=simulado` (el valor de `.env.example`) el fog publica
sus propias lecturas de `KIT_001` a `KIT_003`, que se mezclarían con las de los
ESP32 y ocultarían la caída de un nodo.

## Comportamiento

- **WiFi y MQTT.** Si se cae la red o el broker, el nodo reintenta solo (cada
  10 s y 5 s). Al conectar publica `online` retenido en
  `andesgrow/{id_kit}/estado`; si se desconecta sin avisar, el broker publica
  `offline` (last will). Con el broker apagado, cada reintento bloquea el ciclo
  como máximo 4 s (dos veces `MQTT_TIMEOUT_S`); la válvula se revisa antes de
  reconectar, pero su cierre puede retrasarse ese tiempo.
- **Calidad de servicio.** La librería PubSubClient solo publica en QoS 0, así
  que las lecturas y el `online` retenido salen en QoS 0 aunque el contrato
  indique QoS 1. Cada lectura lleva `seq`, de modo que el fog puede detectar
  huecos. El last will `offline` y la suscripción a la orden sí usan QoS 1.
- **Sensor con falla.** La lectura no se publica si el DS18B20 no responde o si
  el HX710B no entrega dato a tiempo o entrega un valor imposible (línea de datos
  suelta o fija, o conversor saturado). El HL-69 es analógico y no permite
  detectar una sonda desconectada: su lectura se publica igual.
- **Orden de riego.** Con `accion` igual a `regar` y la válvula cerrada, la
  válvula se abre durante `minutos` (según `MS_POR_MINUTO_RIEGO`). Como el fog
  envía una orden por lectura, mientras hay un riego en curso las órdenes
  `regar`, `vigilar` y `no_regar` se ignoran y el riego termina por tiempo; solo
  `revisar` lo corta antes.
- **Latencia (experimento E1).** Por cada orden el nodo imprime
  `rtt seq=<n> ms=<n>` por serial y publica la métrica en
  `andesgrow/{id_kit}/metricas`.
