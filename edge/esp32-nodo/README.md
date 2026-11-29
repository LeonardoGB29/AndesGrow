# Nodo edge de AndesGrow (ESP32)

Firmware de los tres nodos de la parcela. Cada 10 s lee la humedad del suelo a
20 y 40 cm, la temperatura del suelo y la tensión, publica la lectura por MQTT
al fog (Raspberry Pi) y obedece la orden de riego que recibe, encendiendo el LED
o relé que representa la válvula. Los mensajes y tópicos están definidos en
[`docs/contrato.md`](../../docs/contrato.md).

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

Edita `include/config.h` (no se versiona) con la red WiFi, la IP de la Raspberry
Pi (`MQTT_HOST`) y el identificador del nodo (`ID_KIT`: `KIT_001`, `KIT_002` o
`KIT_003`). Si `config.h` no existe, el proyecto compila con los valores del
ejemplo, lo que sirve para comprobar el build pero no para conectarse.

Otros valores útiles:

| Constante | Uso |
|---|---|
| `PERIODO_PUBLICACION_MS` | periodo de publicación, 10 s por defecto |
| `MS_POR_MINUTO_RIEGO` | escala del riego: 1000 en la demo (1 minuto = 1 segundo), 60000 en campo |
| `NIVEL_VALVULA_ABIERTA` | `HIGH` para el LED; `LOW` si el relé se activa con nivel bajo |
| `MODO_SIMULADO` | 0 lee los sensores, 1 genera las lecturas; lo usa el entorno `nodo` |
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
