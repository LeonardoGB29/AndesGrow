# Contrato de datos de AndesGrow

Este documento es la fuente única de verdad para los mensajes que cruzan entre
capas. Si un campo cambia, se cambia primero aquí y luego en el código.

```
EDGE (ESP32)  --MQTT-->  FOG (Raspberry Pi)  --HTTPS-->  CLOUD (API Gateway + Lambda + SNS/SQS)  <--HTTPS--  FRONTEND
                         data plane:    lecturas, decisiones y lotes (fog -> nube)
                         control plane: configuración y comandos (nube -> fog)
```

## 1. Convenciones

| Tema | Regla |
|---|---|
| Identificador de kit | `KIT_001`, `KIT_002`, `KIT_003` (expresión regular `^KIT_[0-9]{3}$`) |
| Identificador de fog | texto corto sin espacios, por ejemplo `pi-01` |
| `timestamp`, `creado` | ISO 8601 con segundos, hora local de Lima, sin zona (`2026-12-01T10:15:00`) |
| Campos `*_ms` | milisegundos desde época Unix (UTC) |
| Campos `recibido`, `actualizado`, `ts` (nube) | ISO 8601 en UTC con sufijo `Z` |
| Números | decimales con punto; el fog redondea los promedios a 2 decimales |
| Codificación | JSON en UTF-8, sin campos nulos salvo donde se indica |

Los nombres de las medidas son los mismos de `data/dataset_suelo.csv`, de modo
que una fila del dataset es una lectura válida sin transformar nada.

## 2. Tópicos MQTT (edge y fog)

| Tópico | Publica | QoS | Retenido | Contenido |
|---|---|---|---|---|
| `andesgrow/{id_kit}/lectura` | ESP32, cada 10 s | 1 | no | JSON de lectura (sección 3) |
| `andesgrow/{id_kit}/orden` | fog-inferencia, una por lectura aceptada; fog-control, una por comando `riego_manual` | 1 | no | JSON de orden (sección 4) |
| `andesgrow/{id_kit}/estado` | ESP32 | 1 | sí | texto plano `online` al conectar; `offline` como last will |
| `andesgrow/{id_kit}/metricas` | ESP32, una por orden recibida | 0 | no | JSON de métrica de latencia (sección 5) |

El broker es Mosquitto en la Raspberry Pi, puerto 1883, sin TLS dentro de la red
local de la parcela.

Nota sobre QoS en el ESP32: la librería `PubSubClient` solo publica en QoS 0,
así que la lectura y el `online` salen del nodo en QoS 0 aunque la tabla pida
QoS 1. El nodo sí se suscribe a `orden` con QoS 1, y el fog publica las órdenes
en QoS 1. Una lectura perdida en el WiFi local se compensa con la siguiente, que
llega 10 s después; cambiar a QoS 1 en el nodo exige otra librería MQTT.

## 3. Lectura (ESP32 a fog)

```json
{"id_kit":"KIT_001","seq":1532,"ts_envio_ms":1764370000123,"timestamp":"2026-12-01T10:15:00",
 "VWC_20cm_%":31.4,"VWC_40cm_%":38.2,"T_soil_C":18.2,"SWT_20cm_cBar":42.0,"SWT_40cm_cBar":30.1,
 "temperatura_ambiente":21.5,"modo":"real"}
```

| Campo | Tipo | Rango válido | Origen en el nodo |
|---|---|---|---|
| `id_kit` | texto | `^KIT_[0-9]{3}$` | `config.h` |
| `seq` | entero | mayor o igual a 0, incremental por nodo | contador en RAM |
| `ts_envio_ms` | entero | mayor que 0 | reloj NTP |
| `timestamp` | texto ISO | fecha válida | reloj NTP, hora de Lima |
| `VWC_20cm_%` | número | 0 a 100 | HL-69 a 20 cm (ADC calibrado) |
| `VWC_40cm_%` | número | 0 a 100 | HL-69 a 40 cm (ADC calibrado) |
| `T_soil_C` | número | -10 a 60 | DS18B20 |
| `SWT_20cm_cBar` | número | 0 a 100 | tensiómetro con MPS20N0040D + HX710B |
| `SWT_40cm_cBar` | número | 0 a 100 | estimado en el nodo (ver nota) |
| `temperatura_ambiente` | número | -20 a 60 | estimada en el nodo (ver nota) |
| `modo` | texto | `real` o `simulado` | `MODO_SIMULADO` en `config.h` |

Notas:

- El kit tiene un solo tensiómetro (20 cm) y no tiene sensor de aire. Para no
  inventar hardware, el nodo estima `SWT_40cm_cBar` con la misma curva de
  retención que usa el modelo (`100 * (1 - VWC_40 / 100)^2`) y
  `temperatura_ambiente` a partir de `T_soil_C` con el término diurno que usa
  `load/sintetico.py` (`T_soil + 2.5 * sin((hora - 7) * pi / 12)`).
- El fog valida con Pydantic. Una lectura con un campo faltante, de tipo
  incorrecto o fuera de rango se descarta completa, se cuenta como descartada y
  no genera orden.
- Si un sensor falla, el nodo no publica esa lectura (no se envían `NaN`).

## 4. Orden (fog a ESP32)

```json
{"id_kit":"KIT_001","accion":"regar","minutos":12,"estado_hidrico":"bajo","seq_ref":1532,"ts_decision_ms":1764370000180}
```

| Campo | Tipo | Valores |
|---|---|---|
| `id_kit` | texto | el kit destinatario |
| `accion` | texto | `regar`, `vigilar`, `no_regar`, `revisar` |
| `minutos` | entero | minutos de riego recomendados; 0 si la acción no es `regar` |
| `estado_hidrico` | texto | `critico`, `bajo`, `vigilancia`, `optimo`, `revisar` |
| `seq_ref` | entero | `seq` de la lectura que originó la decisión |
| `ts_decision_ms` | entero | instante en que el fog decidió |

Relación entre estado y acción (función `_estado_riego` del fog):

| Condición | `estado_hidrico` | `accion` |
|---|---|---|
| minutos > 0 y humedad a 20 cm menor que umbral - 10 | `critico` | `regar` |
| minutos > 0 | `bajo` | `regar` |
| minutos = 0 y humedad a 20 cm menor que umbral + 8 | `vigilancia` | `vigilar` |
| minutos = 0 y humedad suficiente | `optimo` | `no_regar` |
| kit sin lecturas en 3 ciclos o last will `offline` | `revisar` | `revisar` |

El modelo necesita 10 lecturas que cubran al menos 48 minutos. Mientras se
junta ese historial el fog igual publica una orden con `minutos` 0 (acción
`vigilar` o `no_regar` según el umbral del cultivo).

El ESP32 enciende el LED o relé durante `minutos` solo cuando `accion` es
`regar`. En la demo un minuto real equivale a un segundo (configurable).

## 5. Métrica de latencia (ESP32 a fog, experimento E1)

```json
{"id_kit":"KIT_001","seq_ref":1532,"rtt_ms":57,"ts_envio_ms":1764370000123,"ts_recepcion_ms":1764370000180}
```

`rtt_ms` es `ts_recepcion_ms - ts_envio_ms`, medido con el mismo reloj del nodo.
El nodo también lo imprime por serial con el formato `rtt seq=1532 ms=57`.

## 6. API de la nube

Base: el output `api_url` de Terraform (API Gateway HTTP API). Todas las
respuestas son JSON. Las rutas del fog (`POST /lotes`, `POST /lecturas`,
`POST /decidir` y las de `GET`/`POST /control/{fog_id}`) exigen el header
`x-api-key` con la clave del fog. Las rutas de administración del control plane
(sección 8) exigen `x-api-key` con la clave **admin**, distinta de la del fog.
Las `GET` de datos son públicas para el frontend y tienen CORS habilitado.

| Método y ruta | Lambda | Uso |
|---|---|---|
| `POST /lotes` | ingest | el fog sube un lote por ventana |
| `POST /lecturas` | ingest | solo experimento E2: el fog sube una lectura cruda |
| `POST /decidir` | ingest | solo experimento E1: la nube decide en lugar del fog |
| `GET /estado` | estado | último estado de todos los kits |
| `GET /estado/{id_kit}` | estado | último estado de un kit |
| `GET /historial/{id_kit}?horas=24` | estado | serie temporal de un kit |
| `GET /alertas?horas=24` | estado | alertas emitidas |
| `GET /modelo/version` | estado | versión vigente del modelo y URL de descarga |
| `GET /control/{fog_id}` | control | el fog consulta su configuración y comandos (sección 8) |
| `POST /control/{fog_id}/ack` | control | el fog confirma comandos e informa su estado (sección 8) |
| `PUT /control/{fog_id}/config` | control | admin: fija la configuración deseada de un fog (sección 8) |
| `POST /control/comandos` | control | admin: envía un comando a un fog o a todos (sección 8) |
| `GET /control/fogs` | control | admin: estado y último latido de cada fog (sección 8) |

Errores: cuerpo `{"error":"mensaje en minusculas"}` con código 400 (cuerpo
inválido), 401 (falta o no coincide `x-api-key`), 404 (kit o ruta inexistente)
o 500.

### 6.1 Lote (`POST /lotes`)

```json
{"lote_id":"pi-01-000123","fog_id":"pi-01","ventana_s":60,"creado":"2026-12-01T10:16:00",
 "kits":[{"id_kit":"KIT_001","n_lecturas":6,"hum20_prom":31.1,"hum40_prom":38.0,"tension20_prom":41.7,
          "temp_prom":21.3,"accion":"regar","minutos":12,"estado_hidrico":"bajo","online":true}],
 "bytes_crudos_equivalentes":5820}
```

| Campo | Tipo | Regla |
|---|---|---|
| `lote_id` | texto | `{fog_id}-{contador}` con el contador en 6 dígitos; único |
| `fog_id` | texto | no vacío |
| `ventana_s` | entero | mayor que 0 |
| `creado` | texto ISO | cierre de la ventana |
| `kits` | lista | de 1 a 50 elementos |
| `kits[].id_kit` | texto | identificador del kit |
| `kits[].n_lecturas` | entero | lecturas válidas de la ventana; 0 si el kit está caído |
| `kits[].hum20_prom` | número o `null` | promedio de `VWC_20cm_%`; `null` si `n_lecturas` es 0 |
| `kits[].hum40_prom` | número o `null` | promedio de `VWC_40cm_%` |
| `kits[].tension20_prom` | número o `null` | promedio de `SWT_20cm_cBar` |
| `kits[].temp_prom` | número o `null` | promedio de `temperatura_ambiente` |
| `kits[].accion` | texto | última acción de la ventana (sección 4) |
| `kits[].minutos` | entero | minutos de la última decisión |
| `kits[].estado_hidrico` | texto | último estado de la ventana |
| `kits[].online` | booleano | `false` si el fog marcó el kit como caído |
| `bytes_crudos_equivalentes` | entero | suma de bytes JSON de las lecturas crudas de la ventana |

Respuestas:

| Código | Cuerpo | Significado para el fog |
|---|---|---|
| 200 | `{"ok":true,"lote_id":"pi-01-000123","duplicado":false}` | **aceptado** (registrado y publicado para su procesamiento); se marca enviado |
| 409 | `{"ok":true,"lote_id":"pi-01-000123","duplicado":true}` | ya había sido aceptado y publicado; se marca enviado |
| 400 | `{"error":"..."}` | lote inválido; no se reintenta, se marca rechazado |
| 401 | `{"error":"..."}` | clave incorrecta; se reintenta con backoff |
| 5xx o sin respuesta | | se reintenta con backoff exponencial |

El fog nunca borra un lote sin haber recibido 200 o 409.

Desde que la nube está desacoplada con SNS y SQS, el 200 significa "aceptado",
no "ya visible en `GET /estado`": persistencia, proyección de estado y alertas
se procesan de forma asíncrona (normalmente en segundos). Si la nube falla
entre registrar el lote y publicarlo, responde 5xx; el reintento del fog con el
mismo `lote_id` lo vuelve a publicar y solo entonces responde 200, así que no
se pierde ni se duplica ningún lote. Un 409 solo se responde cuando el lote ya
fue publicado.

### 6.2 Lectura cruda (`POST /lecturas`, solo E2)

Cuerpo: la lectura de la sección 3 más `"fog_id"`. Respuesta 200 `{"ok":true}`.
Se usa con `MODO_EXPERIMENTO=crudo` para comparar bytes y requests contra los
lotes.

### 6.3 Decisión en la nube (`POST /decidir`, solo E1)

Cuerpo: la lectura de la sección 3. Respuesta 200: una orden de la sección 4.
La Lambda no carga scikit-learn; decide con el balance hídrico FAO-56 en Python
puro. Sirve para medir la latencia de ida y vuelta, no para regar en producción.

### 6.4 Estado (`GET /estado`, `GET /estado/{id_kit}`)

```json
{"kits":[{"id_kit":"KIT_001","fog_id":"pi-01","lote_id":"pi-01-000123","accion":"regar","minutos":12,
          "estado_hidrico":"bajo","online":true,"n_lecturas":6,"hum20_prom":31.1,"hum40_prom":38.0,
          "tension20_prom":41.7,"temp_prom":21.3,"ultima_lectura":"2026-12-01T10:16:00",
          "actualizado":"2026-12-01T15:16:02Z"}],
 "ultimo_lote":{"lote_id":"pi-01-000123","fog_id":"pi-01","recibido":"2026-12-01T15:16:02Z"},
 "servidor_ts":"2026-12-01T15:16:09Z"}
```

- `kits` viene ordenado por `id_kit`. `ultimo_lote` es `null` si aún no llegó ninguno.
- `ultima_lectura` es el `creado` del último lote en que el kit tuvo lecturas.
- `GET /estado/{id_kit}` devuelve solo el objeto del kit, o 404.
- Las medidas pueden ser `null` si el kit nunca reportó lecturas.

### 6.5 Historial (`GET /historial/{id_kit}?horas=24`)

```json
{"id_kit":"KIT_001","horas":24,
 "puntos":[{"ts":"2026-12-01T15:16:02Z","hum20_prom":31.1,"hum40_prom":38.0,"tension20_prom":41.7,
            "temp_prom":21.3,"accion":"regar","minutos":12,"estado_hidrico":"bajo","online":true}]}
```

`horas` acepta de 1 a 168 (por defecto 24). `puntos` viene en orden ascendente
de `ts`, un punto por lote. Un kit sin datos devuelve `puntos` vacío, no 404.

### 6.6 Alertas (`GET /alertas?horas=24`)

```json
{"alertas":[{"id_kit":"KIT_002","ts":"2026-12-01T15:20:03Z","tipo":"kit_caido",
             "estado_hidrico":"revisar","mensaje":"KIT_002 sin lecturas, revisar sensor"}]}
```

`tipo` es `kit_caido` (`online` falso) o `estres_hidrico` (`estado_hidrico`
`critico`). Orden descendente por `ts`. La nube no repite la alerta del mismo
kit y tipo en 10 minutos; cada alerta listada corresponde a un correo de SNS.

### 6.7 Versión del modelo (`GET /modelo/version`)

```json
{"version":"3HL4kqtJlcpXroDTDmJ.rCnpVNvYo_z8","url":"https://...s3.amazonaws.com/modelos/riego_temporal_rf.pkl?...",
 "tamano_bytes":18400312,"actualizado":"2026-11-30T22:10:00Z"}
```

El modelo vive en `s3://{bucket_datos}/modelos/riego_temporal_rf.pkl` con
versionado activado; `version` es el `VersionId` de S3 y `url` una URL
prefirmada válida por 15 minutos. Si no hay modelo, `version` y `url` son
`null` y el fog conserva el que tiene.

## 7. Almacenamiento en la nube

| Recurso | Clave | Contenido |
|---|---|---|
| DynamoDB `lotes` | pk `lote_id` | lote recibido, `recibido` y `publicado` (`false` hasta que se publica en SNS); escritura condicional para idempotencia |
| DynamoDB `estado_kits` | pk `id_kit` | último estado del kit (sección 6.4) y marcas de la última alerta por tipo (`alerta_{tipo}` y `alerta_{tipo}_lote`); el ítem `id_kit = "_ULTIMO_LOTE"` guarda el último lote recibido |
| DynamoDB `series` | pk `id_kit`, sk `ts` | un punto por lote y kit (sección 6.5), atributo `ttl` a 30 días. Las alertas usan pk `ALERTAS` y sk `{ts}#{id_kit}`; las lecturas crudas de E2 usan pk `CRUDO#{id_kit}` |
| S3 datos | `lotes/fecha=YYYY-MM-DD/{lote_id}.json` | lote crudo tal como llegó |
| S3 datos | `reportes/{YYYY-MM-DD}.json` | resumen de 24 h por kit |
| S3 datos | `modelos/riego_temporal_rf.pkl` | modelo versionado |
| DynamoDB `fogs` | pk `fog_id` | configuración deseada (`config`, `config_version`), último estado informado (`estado`) y `ultimo_latido` |
| SNS `telemetria` | atributos `tipo` y `fog_id` | cada lote aceptado: `{"lote":{...},"marcas":{...},"crudo":"..."}` (entrega cruda a las colas) |
| SQS `persistencia`, `proyeccion`, `notificador` | una por consumidor, con DLQ | copia del mensaje de `telemetria`; los consumidores son idempotentes (entrega al menos una vez, sin orden) |
| SNS `control` | atributos `fog_id` y `tipo` | comandos hacia los fogs |
| SQS `control-{fog_id}` | una por fog, con DLQ, retención de 14 días | comandos pendientes de ese fog (y de `*`); filtro `{"fog_id":[fog,"*"]}` |

Los atributos de alerta en `estado_kits` incluyen también `alerta_{tipo}_publicada`
(el `lote_id` cuya alerta ya se emitió), que evita repetir el correo si SQS
entrega dos veces el mismo mensaje.

## 8. Control plane (nube a fog)

El fog solo inicia conexiones hacia la nube (HTTPS con `x-api-key`); no necesita
credenciales de AWS ni puertos abiertos. Hay dos mecanismos:

- **Configuración deseada (por nivel):** el estado que debe tener el fog. Se
  entrega en cada consulta, con una `version` que sube en cada cambio; el fog
  aplica la que tenga una versión distinta de la suya.
- **Comandos (por evento):** acciones puntuales (`riego_manual`, `modelo`) que
  viajan por SNS → SQS y se entregan al menos una vez; el fog descarta los que
  ya aplicó por su `id`.

### 8.1 Configuración

```json
{"cultivo":"vid","cultivos_kit":{"KIT_002":"citrico"},"ventana_s":30}
```

| Campo | Tipo | Regla | Efecto en el fog |
|---|---|---|---|
| `cultivo` | texto | `palta`, `vid` o `citrico` | cultivo por defecto del motor de decisión |
| `cultivos_kit` | objeto | clave `^KIT_[0-9]{3}$`, valor un cultivo válido | cultivo por kit (reemplaza al anterior) |
| `ventana_s` | entero | de 10 a 3600 | segundos de cada ventana de agregación |

Al menos un campo, y ningún otro. Lo que la configuración no trae vuelve al
valor de las variables de entorno del fog (`CULTIVO`, `CULTIVOS_KIT`,
`VENTANA_S`). El fog valida de nuevo lo que recibe: una configuración inválida
se ignora y queda en el log. La aplica `fog-control` guardándola en SQLite;
`fog-inferencia` y `fog-sync` la leen sin reiniciarse.

### 8.2 Consulta del fog (`GET /control/{fog_id}?espera_s=10`)

`espera_s` (0 a 10, por defecto 0) es el tiempo que la nube puede retener la
respuesta esperando comandos (long polling).

```json
{"fog_id":"pi-01",
 "config":{"version":3,"cultivo":"vid","ventana_s":30},
 "comandos":[{"recibo":"AQEB...","id":"6f1c...","tipo":"riego_manual","fog_id":"pi-01",
              "id_kit":"KIT_001","minutos":12,"creado":"2026-12-01T15:16:02Z"}],
 "servidor_ts":"2026-12-01T15:16:09Z"}
```

- `config` es `null` si nadie fijó una configuración.
- Cada comando lleva su `recibo` (para confirmarlo) y su `id` (para no aplicarlo
  dos veces). Un comando entregado queda invisible 60 s: si no se confirma,
  reaparece.
- `404` si el `fog_id` no está declarado en `fog_ids` de Terraform.

### 8.3 Comandos

| `tipo` | Campos propios | Efecto en el fog |
|---|---|---|
| `config` | `version` | aviso de que hay configuración nueva; no necesita acción (la configuración se aplica por nivel) |
| `modelo` | ninguno | consulta de inmediato `GET /modelo/version` y descarga si cambió; la nube lo envía a todos (`fog_id` `*`) cuando se sube un `.pkl` a `modelos/` |
| `riego_manual` | `id_kit`, `minutos` (1 a 60) | publica en `andesgrow/{id_kit}/orden` una orden `regar` (sección 4) con `seq_ref` 0; solo para kits de `KITS` |

Un comando de un tipo desconocido o con campos inválidos se confirma sin
aplicarse, para que no vuelva a la cola.

### 8.4 Confirmación (`POST /control/{fog_id}/ack`)

```json
{"recibos":["AQEB..."],"estado":{"config_version":3,"modelo_version":"3HL4kqtJlcpXroDTDmJ"}}
```

`recibos`: hasta 10 (puede ir vacía). `estado.config_version`: entero mayor o
igual a 0. Respuesta 200 `{"ok":true,"borrados":1}`. La nube borra esos
comandos de la cola y guarda `estado` y `ultimo_latido`; el fog confirma
también sin comandos cada `CONTROL_LATIDO_S` segundos, como latido.

### 8.5 Administración (clave admin)

| Ruta | Cuerpo | Respuesta |
|---|---|---|
| `PUT /control/{fog_id}/config` | configuración (8.1) | `{"ok":true,"fog_id":"pi-01","config_version":4}`; publica un comando `config` |
| `POST /control/comandos` | `{"fog_id":"pi-01" o "*","tipo":"riego_manual","id_kit":"KIT_001","minutos":12}` o `{"fog_id":"*","tipo":"modelo"}` | `{"ok":true,"comando":{...}}`; `riego_manual` exige un fog concreto |
| `GET /control/fogs` | | `{"fogs":[{"fog_id","config_version","config","estado","ultimo_latido"}]}` |

Con la clave del fog, estas rutas responden 401.
