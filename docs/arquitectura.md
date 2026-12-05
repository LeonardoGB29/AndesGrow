# Arquitectura de AndesGrow

AndesGrow es un sistema de monitoreo hídrico para parcelas del sur del Perú
(palta, vid, cítricos). Está organizado en tres capas más el frontend. La regla
de diseño es que la decisión de riego se toma en la parcela (fog) y la nube
solo recibe resúmenes, de modo que el sistema sigue regando aunque se corte el
internet.

Dos principios ordenan el resto del documento:

- **Data plane y control plane separados en el fog.** El data plane
  (`fog-inferencia` y `fog-sync`) mueve lecturas, decisiones y lotes y nunca
  espera a la nube. El control plane (`fog-control`) recibe de la nube la
  configuración y los comandos, y los aplica sobre el data plane a través de
  SQLite y MQTT. Si el control plane o la nube caen, el data plane sigue con la
  última configuración guardada.
- **Nube desacoplada con SNS y SQS.** `ingest` solo valida, registra el lote y
  publica en un tema SNS; cada consumidor (persistencia, proyección de estado,
  notificador) tiene su propia cola SQS con cola de mensajes fallidos (DLQ) y
  procesa a su ritmo. Lo que va de la nube al fog también viaja por SNS → una
  cola SQS por fog.

Los mensajes y rutas que aparecen aquí están definidos en
[`contrato.md`](contrato.md), que es la fuente única de verdad.

## Diagrama

```mermaid
flowchart LR
    subgraph EDGE["EDGE: 3 x ESP32"]
        K1["KIT_001<br/>HL-69 + DS18B20 + tensiómetro"]
        K2["KIT_002"]
        K3["KIT_003"]
    end

    subgraph FOG["FOG: Raspberry Pi (docker compose)"]
        MQ["mosquitto<br/>puerto 1883"]
        INF["fog-inferencia<br/>FastAPI + Random Forest<br/>puerto 8000"]
        SYNC["fog-sync<br/>cola offline + lotes<br/>(data plane)"]
        CTRL["fog-control<br/>config, comandos y modelo<br/>(control plane)"]
        DB[("volumen fog-data<br/>SQLite + modelo .pkl")]
    end

    subgraph CLOUD["CLOUD: AWS, cuenta propia (serverless)"]
        API["API Gateway HTTP API"]
        LI["lambda ingest"]
        LE["lambda estado"]
        LR["lambda reporte"]
        LC["lambda control"]
        TT["SNS telemetria"]
        QP["SQS persistencia"]
        QY["SQS proyeccion"]
        QN["SQS notificador"]
        LP["lambda persistencia"]
        LY["lambda proyeccion"]
        LN["lambda notificador"]
        TC["SNS control"]
        QF["SQS control-{fog_id}"]
        DDB[("DynamoDB<br/>lotes, estado_kits, series, fogs")]
        S3[("S3 datos<br/>lotes/, reportes/, modelos/")]
        SNS["SNS andesgrow-alertas"]
        EB["EventBridge (cada hora)"]
        CW["CloudWatch<br/>dashboard y alarma"]
    end

    FE["FRONTEND<br/>sitio estático en S3"]

    K1 & K2 & K3 -- "MQTT lectura cada 10 s" --> MQ
    MQ -- "orden de riego" --> K1 & K2 & K3
    MQ <--> INF
    INF --> DB
    SYNC --> DB
    CTRL -- "orden de riego manual" --> MQ
    CTRL -- "config deseada" --> DB
    DB -- "config en caliente" --> INF & SYNC
    SYNC -- "HTTPS POST /lotes cada 60 s" --> API
    CTRL -- "HTTPS GET /control/{fog_id} (long polling) y ack" --> API
    API --> LI
    API --> LE
    API --> LC
    LI --> DDB
    LI --> TT
    TT --> QP & QY & QN
    QP --> LP --> S3
    LP --> DDB
    QY --> LY --> DDB
    QN --> LN --> SNS
    LE --> DDB
    LE -- "URL prefirmada del modelo" --> S3
    S3 -. "modelo .pkl" .-> CTRL
    S3 -. "ObjectCreated modelos/" .-> LC
    LC --> TC --> QF
    LC <--> QF
    LC --> DDB
    EB --> LR
    LR --> DDB
    LR --> S3
    LR --> SNS
    LI & LE & LR -.-> CW
    FE -- "HTTPS GET /estado, /historial, /alertas" --> API
```

## Capa edge: nodos ESP32

Cada parcela tiene un nodo ESP32 (`edge/esp32-nodo/`) con dos sensores de
humedad HL-69 (20 y 40 cm), un sensor de temperatura DS18B20 y un tensiómetro
construido con el sensor de presión MPS20N0040D y el conversor HX710B.

- Publica una lectura cada 10 s en `andesgrow/{id_kit}/lectura` (QoS 1).
- Anuncia `online` (retenido) en `andesgrow/{id_kit}/estado` y deja `offline`
  como last will, para que el fog sepa de inmediato si el nodo se cae.
- Escucha `andesgrow/{id_kit}/orden` y enciende el LED o relé de la válvula
  durante los minutos indicados cuando la acción es `regar`.
- Publica en `andesgrow/{id_kit}/metricas` el tiempo de ida y vuelta de cada
  orden (experimento E1).
- Tiene un modo simulado para los nodos que no tengan sensores conectados.

## Capa fog: Raspberry Pi

La Raspberry Pi corre cuatro contenedores definidos en `fog/docker-compose.yml`,
en la misma red, con `restart: unless-stopped` y healthcheck cada uno. Las
imágenes sirven para `arm64` (Raspberry Pi OS de 64 bits) y `amd64`.

| Servicio | Qué hace |
|---|---|
| `mosquitto` | Broker MQTT en el puerto 1883, con persistencia (mensajes retenidos y QoS 1 pendientes). |
| `fog-inferencia` | Valida cada lectura, decide el riego con el Random Forest, publica la orden y expone la API local en el puerto 8000. |
| `fog-sync` | Agrega las lecturas en lotes por ventana, los guarda en una cola offline y los sube a la nube. |
| `fog-control` | Control plane: consulta a la nube la configuración deseada y los comandos, los aplica y confirma, y descarga el modelo nuevo. |

Los tres servicios propios comparten el volumen `fog-data`, montado en `/data`,
que contiene la base SQLite (`andesgrow.db`) y el modelo
(`riego_temporal_rf.pkl`). `fog-sync` y `fog-control` arrancan cuando
`fog-inferencia` ya está sano (`depends_on` con `service_healthy`), es decir,
cuando terminó de cargar o entrenar el modelo.

### Data plane y control plane

| | Data plane | Control plane |
|---|---|---|
| Servicios | `fog-inferencia`, `fog-sync` | `fog-control` |
| Qué mueve | Lecturas, decisiones, lotes | Configuración deseada, comandos, modelo |
| Dirección | Nodos → fog → nube | Nube → fog → nodos |
| Depende de la nube | No (decide y encola sin internet) | Sí, pero tolera su caída |
| Cómo se hablan | Solo por SQLite y MQTT; ningún servicio llama a otro | |

El control plane tiene dos mecanismos complementarios:

- **Configuración (por nivel).** La nube guarda la configuración deseada de cada
  fog (`cultivo`, `cultivos_kit`, `ventana_s`) en la tabla `fogs` con un número
  de `version`. `fog-control` la recibe en cada consulta; si la versión difiere
  de la que tiene, la valida y la escribe en la tabla `ajustes`
  (`config_version`, `config_deseada`) en una sola transacción. `fog-inferencia`
  (cada medio ciclo) y `fog-sync` (en cada vuelta) la leen y la aplican en
  caliente, sin reiniciarse. Un fog que estuvo apagado converge con su primera
  consulta aunque se haya perdido los avisos.
- **Comandos (por evento).** `riego_manual` y `modelo` viajan por el tema SNS
  `control` hacia una cola SQS por fog (`control-{fog_id}`, retención de 14
  días) con un filtro por `fog_id`. `fog-control` los recibe con
  `GET /control/{fog_id}` (long polling de hasta 10 s, sin abrir puertos en la
  parcela), los aplica una sola vez (recuerda el `id` de los últimos 100) y los
  confirma con `POST /control/{fog_id}/ack`. Un comando que no se pudo aplicar
  (por ejemplo, el broker MQTT caído) no se confirma y la cola lo vuelve a
  entregar a los 60 s.

La confirmación lleva el estado del fog (`config_version`, `modelo_version`) y
sirve de latido: la nube lo guarda en `fogs` (`estado`, `ultimo_latido`) y
`GET /control/fogs` permite ver si cada fog convergió.

El fog solo usa HTTPS con `x-api-key` hacia API Gateway: no tiene credenciales
de AWS ni acepta conexiones entrantes.

### fog-inferencia

| Módulo (`fog/inferencia/app/`) | Responsabilidad |
|---|---|
| `mqtt_consumer.py` | Se suscribe a `andesgrow/+/lectura`, `andesgrow/+/estado` y `andesgrow/+/metricas`. Valida con Pydantic los rangos del contrato, descarta lo inválido, guarda la lectura cruda y la decisión, y publica la orden con QoS 1. Guarda cada métrica de latencia con el origen real de la decisión que midió. |
| `decision.py` | Función de decisión común a la entrada MQTT y a la entrada HTTP: `recomendar()` acumula 60 minutos de historial por kit y `_estado_riego()` traduce los minutos a estado hídrico y acción. El historial solo admite instantes sin zona y se reinicia si la serie retrocede más de una hora. Vive en memoria; al arrancar con `FUENTE=mqtt`, `main.py` lo reconstruye con las lecturas de la última hora guardadas en SQLite, de modo que un reinicio de `fog-inferencia` no deja al modelo 48 minutos juntando historial. |
| `model.py` | Balance hídrico FAO-56 y Random Forest. Carga el `.pkl` desde `MODEL_PATH` y lo recarga en caliente cuando cambia su fecha de modificación. Si no hay modelo, lo entrena en el primer arranque con la caché de clima incluida en la imagen (no necesita internet); si mientras entrena aparece un modelo válido descargado por `fog-control`, usa ese y no lo sobrescribe. |
| `estado.py` | Marca un kit como caído (`estado_hidrico` y `accion` en `revisar`, `online` en `false`) si no llegan lecturas en 3 ciclos de 10 s o si llega su last will `offline`. |
| `simulador.py` | Con `FUENTE=simulado` publica por MQTT las lecturas de `KIT_001` a `KIT_003` con ciclo diario y pequeñas diferencias por kit, y precarga 60 minutos de historial para que el modelo decida desde la primera lectura. |
| `clima.py` | Clima real de Arequipa (Open-Meteo) guardado en `fog/inferencia/data/clima_arequipa.json`. |
| `main.py` | API local y arranque de los componentes. Cada medio ciclo, además de revisar los kits caídos, aplica la configuración remota (`aplicar_config_remota`): cambia el cultivo por defecto y por kit con `MotorDecision.fijar_cultivos`, sin perder el historial. Lo que la nube deja de fijar vuelve al valor de las variables de entorno. |

API local (para uso en la parcela, sin internet):

| Ruta | Uso |
|---|---|
| `GET /salud` | Healthcheck del contenedor. |
| `GET /kits` | Estado de todos los kits: conexión, última decisión y últimas medidas. |
| `GET /sensores?kit=KIT_001` | Última lectura y decisión de un kit. |
| `POST /recomendacion` | Recomendación del modelo para unas medidas dadas. La lectura se acumula en un historial HTTP propio del kit indicado (o de `KIT_API` si no se indica), separado del que alimentan las lecturas MQTT. Un `timestamp` con zona o sin hora responde 422. |
| `GET /modelo` | Importancia de variables y cultivos soportados. |
| `GET /metricas` | Contadores, estado de la cola, latencias de E1, resincronizaciones y `config_version` (la configuración remota aplicada). |

### fog-sync

| Módulo (`fog/sync/app/`) | Responsabilidad |
|---|---|
| `lotes.py` | Cada `VENTANA_S` segundos agrega por kit las lecturas y decisiones nuevas y arma el lote de la sección 6.1 del contrato. Incluye los kits caídos con `n_lecturas` 0, promedios `null` y `online` `false`. Además de lo que marca `fog-inferencia`, da por caído al kit sin lecturas en la ventana cuya última lectura tiene más de `CICLO_S * CICLOS_CAIDA` segundos. |
| `cola.py` | Tabla `cola` con estados `pendiente`, `enviado` y `rechazado`, y contador persistente del `lote_id` (`{fog_id}-{contador de 6 dígitos}`). |
| `cliente_nube.py` | Envía los pendientes en orden a `POST {API_URL}/lotes` con `x-api-key`. Trata 200 y 409 como entregado y 400 como rechazado; el resto se reintenta con backoff exponencial con tope. Cada 409 se registra en el log y se cuenta aparte. |
| `main.py` | Bucle principal y archivo de latido para el healthcheck. Cada ventana se programa desde el cierre previsto de la anterior, de modo que no acumulan deriva. Aplica en caliente la `ventana_s` que fijó la nube (si la quita, vuelve a `VENTANA_S` tras el cierre ya programado). |

Si `API_URL` está vacío, `fog-sync` sigue armando y encolando lotes sin fallar;
los enviará cuando se configure la nube.

### fog-control

| Módulo (`fog/control/app/`) | Responsabilidad |
|---|---|
| `cliente_control.py` | `GET /control/{fog_id}?espera_s=` y `POST /control/{fog_id}/ack` con `x-api-key`. Cualquier fallo (sin red, 401, 404, 5xx, cuerpo raro) devuelve un resultado vacío; un 404 avisa en el log que falta agregar el fog a `fog_ids` de Terraform. |
| `agente.py` | Una vuelta del control plane: aplica la configuración si cambió su versión, ejecuta los comandos en orden de creación, revisa el modelo cuando toca y confirma. Descarta (y confirma) los comandos inválidos o desconocidos para que no vuelvan a la cola. |
| `publicador_mqtt.py` | Cliente MQTT propio, solo de publicación, para las órdenes de riego manual. Es independiente del cliente de `fog-inferencia`: un problema del control plane no toca la entrada de lecturas. |
| `modelo_remoto.py` | Cada `INTERVALO_MODELO_S` (o al recibir un comando `modelo`) consulta `GET /modelo/version`; si la versión cambió, descarga la URL prefirmada a un archivo temporal y reemplaza el modelo de forma atómica. |
| `main.py` | Bucle principal con backoff exponencial ante fallos y archivo de latido para el healthcheck. Con `API_URL` vacío no hace nada. |

Un `riego_manual` publica en `andesgrow/{id_kit}/orden` una orden `regar` con
`seq_ref` 0 y la `estado_hidrico` `bajo`; solo acepta kits de `KITS` y de 1 a
60 minutos. El nodo no abre la válvula si ya está regando, así que una orden
manual no se pisa con las automáticas.

### Contador de lotes y `FOG_ID`

El `lote_id` es `{FOG_ID}-{contador}` y el contador vive solo en la base SQLite
del volumen `fog-data`. Si se borra el volumen (`docker compose down -v`), se
borra la base o se muda el fog a otro equipo con el mismo `FOG_ID`, el contador
vuelve a `000001`. La nube ya tiene esos `lote_id` en la tabla `lotes` de
DynamoDB, responde 409 y, como manda el contrato, el fog marca el lote como
enviado: **los datos nuevos no se guardan en la nube**.

Para evitarlo, al empezar con una base nueva hay que cambiar `FOG_ID` (por
ejemplo de `pi-01` a `pi-02`) o vaciar la tabla `lotes` de la nube. El fog
ayuda a detectarlo de tres maneras:

- Al arrancar con la nube configurada y el contador en cero, `fog-sync` deja un
  aviso en el log.
- Cada 409 suma el contador `sync_duplicados`. Un 409 es normal después de un
  reintento (la nube guardó el lote pero la respuesta se perdió).
- Un 409 en el primer envío de un lote no puede venir de un reintento: se
  registra como error y suma `sync_colisiones`. Si ese contador crece en
  `GET /metricas`, hay un `lote_id` repetido.

### Código compartido y esquema SQLite

El esquema de la base se define en un solo lugar, `fog/comun/almacen.py`, que se
copia a las tres imágenes (igual que `fog/comun/config_remota.py`, el único punto
de contacto entre los dos planos). Como tres contenedores escriben el mismo archivo, la
base se abre en modo WAL (`journal_mode = WAL`) con `busy_timeout` de 10 s y
las escrituras relacionadas van en una sola transacción (`BEGIN IMMEDIATE`).
En modo WAL, SQLite crea junto a `andesgrow.db` los archivos `andesgrow.db-wal`
y `andesgrow.db-shm`; son parte de la base y no deben borrarse con el fog en
marcha.

| Tabla | Escribe | Lee | Contenido |
|---|---|---|---|
| `lecturas` | fog-inferencia | fog-sync | Lectura cruda validada: `id`, `id_kit`, `seq`, `ts_envio_ms`, `timestamp`, `hum20`, `hum40`, `temp_suelo`, `tension20`, `tension40`, `temp_ambiente`, `modo`, `cuerpo` (JSON original), `bytes_json`, `recibido_ms`. |
| `decisiones` | fog-inferencia | fog-sync | Una fila por orden: `id`, `id_kit`, `seq_ref`, `accion`, `minutos`, `estado_hidrico`, `ts_decision_ms`, `origen` (`fog` o `nube`), `mensaje`. También la decisión `revisar` cuando un kit cae. Tiene un índice por `id_kit` y `seq_ref`. |
| `estado_kits` | fog-inferencia | fog-sync | Último estado por kit: `id_kit`, `online`, `estado_mqtt`, `ultima_lectura_ms`, `accion`, `minutos`, `estado_hidrico`, `actualizado_ms`. |
| `metricas_rtt` | fog-inferencia | API local | Latencias del experimento E1: `id_kit`, `seq_ref`, `rtt_ms`, `ts_envio_ms`, `ts_recepcion_ms`, `modo_decision`, `recibido_ms`. `modo_decision` es quién tomó de verdad la decisión medida (`fog` o `nube`, buscado en `decisiones` por `id_kit` y `seq_ref`), o `desconocido` si no hay decisión registrada; así una decisión de respaldo del fog no se cuenta como latencia de nube en E1. |
| `cola` | fog-sync | fog-sync, API local | Envíos a la nube: `id`, `clave` (única, el `lote_id`), `ruta`, `cuerpo`, `estado`, `intentos`, `ultimo_codigo`, `creado_ms`, `actualizado_ms`. |
| `contadores` | todos | todos | Pares `nombre`, `valor` enteros: contador de lote, cursores y métricas. |
| `ajustes` | fog-control | todos | Pares `clave`, `valor` de texto: versión instalada del modelo (`modelo_version`), configuración remota (`config_version`, `config_deseada`) y ids de los últimos comandos aplicados (`comandos_aplicados`). |
| `resincronizaciones` | fog-sync | API local | Una fila por recuperación tras un corte: `inicio_ms`, `fin_ms`, `duracion_ms`, `entregados`. |

Contadores que se usan:

| Nombre | Significado |
|---|---|
| `lote` | Último número usado en el `lote_id`. |
| `cursor_lecturas`, `cursor_decisiones` | `id` de la última lectura y decisión ya agregadas; garantizan que cada lectura entra en un solo lote aunque `fog-sync` se reinicie. |
| `lecturas_aceptadas`, `lecturas_descartadas`, `ordenes_publicadas` | Actividad de `fog-inferencia`. |
| `control_config_aplicadas`, `control_comandos_modelo`, `ordenes_manuales` | Actividad de `fog-control`: configuraciones aplicadas, avisos de modelo atendidos y riegos manuales publicados. |
| `lecturas_reloj_corregido` | Lecturas aceptadas cuyo `timestamp` difería del reloj del fog más de `TOLERANCIA_RELOJ_S` y entraron al historial con la hora del fog. |
| `sync_requests` | Peticiones a la nube que obtuvieron respuesta HTTP. |
| `sync_bytes_enviados` | Bytes de cuerpo de esas peticiones. |
| `sync_lotes_enviados`, `sync_lecturas_enviadas` | Entregas confirmadas con 200 o 409 (lotes, o lecturas crudas en E2). |
| `sync_duplicados` | Respuestas 409 de la nube (también cuentan como entrega). |
| `sync_colisiones` | Respuestas 409 en el primer envío de un elemento: `lote_id` repetido, datos no guardados en la nube. |
| `sync_reintentos` | Envíos fallidos que quedaron para reintento. |
| `sync_rechazados` | Elementos que la nube rechazó con 400. |
| `sync_ultima_resincronizacion_ms` | Duración de la última resincronización. |

`fog-sync` borra las lecturas, decisiones y métricas ya agregadas y los envíos
confirmados que superan `RETENCION_HORAS`. Nunca borra elementos pendientes ni
rechazados.

## Capa cloud: AWS serverless

La nube corre en la cuenta propia de AWS `205930638888` (`us-east-1`) y se
despliega con Terraform (`cloud/terraform/`), con el estado remoto en S3. Cada
Lambda tiene su propio rol IAM de mínimo privilegio. Las claves se leen de SSM:
`/andesgrow/api_key` (rutas del fog) y `/andesgrow/admin_key` (rutas de
administración; se crea a mano antes del primer `plan`). No se usa AWS IoT Core
ni Kubernetes; el fog habla por HTTPS con API Gateway.

### Desacoplamiento con SNS y SQS

```text
POST /lotes -> ingest --(registra lote)--> DynamoDB lotes
                 |
                 +--> SNS telemetria --+--> SQS persistencia --> lambda persistencia --> S3 + series
                                       +--> SQS proyeccion   --> lambda proyeccion   --> estado_kits
                                       +--> SQS notificador  --> lambda notificador  --> SNS alertas
                         (cada cola con su DLQ, maxReceiveCount 5)

PUT config / POST comandos -> lambda control --> DynamoDB fogs (config + version)
                                  |
                                  +--> SNS control --(filtro fog_id)--> SQS control-{fog_id}
                                                                          ^   |
                                          GET /control/{fog_id} (long polling) / ack
```

- `ingest` registra el lote con una escritura condicional (`publicado` en
  `false`), publica en SNS y marca `publicado` en `true`. Si falla entre
  medias, el reintento del fog vuelve a publicar con las mismas marcas; solo
  responde 409 cuando el lote ya fue publicado. **El 200 significa "aceptado"**,
  no "ya visible en `/estado`": la persistencia y la proyección son asíncronas.
- Las colas son estándar (al menos una entrega, sin orden garantizado), con
  entrega cruda, cifrado SSE-SQS, long polling, visibilidad de 180 s (6 veces el
  timeout de la Lambda) y política que solo admite el tema SNS de origen y
  tráfico TLS.
- Las Lambdas consumidoras usan `ReportBatchItemFailures`: solo los mensajes
  que fallan vuelven a la cola y, tras 5 intentos, pasan a la DLQ. Hay una
  alarma de CloudWatch por DLQ.
- Todos los consumidores son idempotentes. `proyeccion` ignora un lote más
  viejo que el ya aplicado (escritura condicional por `actualizado`) y el
  `notificador` marca `alerta_{tipo}_publicada` para no repetir un correo si SQS
  entrega dos veces el mismo mensaje.

| Recurso | Función |
|---|---|
| API Gateway HTTP API | Entrada única. Las rutas del fog exigen `x-api-key`, las de administración `x-api-key` con la clave admin; las `GET` de datos son públicas y tienen CORS. |
| Lambda `ingest` | `POST /lotes` (y `POST /lecturas` y `POST /decidir` para los experimentos E2 y E1). Valida el lote, lo registra de forma idempotente y lo publica en SNS. |
| Lambda `persistencia` | Consume su cola: guarda el lote crudo en S3 y escribe los puntos de `series`. |
| Lambda `proyeccion` | Consume su cola: actualiza `estado_kits` con el último estado de cada kit. |
| Lambda `notificador` | Consume su cola: detecta kit caído y estrés hídrico y publica las alertas en SNS (con la deduplicación de `alertas.py`). |
| Lambda `estado` | `GET /estado`, `GET /estado/{id_kit}`, `GET /historial/{id_kit}`, `GET /alertas` y `GET /modelo/version`. |
| Lambda `reporte` | La dispara EventBridge cada hora; resume las últimas 24 h por kit y envía un resumen diario. |
| Lambda `control` | Control plane de la nube: `GET /control/{fog_id}`, `POST /control/{fog_id}/ack`, y las rutas de administración `PUT /control/{fog_id}/config`, `POST /control/comandos` y `GET /control/fogs`. También reacciona a `ObjectCreated` en `modelos/` publicando un comando `modelo` a todos los fogs. |
| DynamoDB `lotes` | Clave `lote_id`; escritura condicional para ignorar duplicados (responde 409). |
| DynamoDB `estado_kits` | Clave `id_kit`; último estado de cada kit y último lote recibido. |
| DynamoDB `series` | Clave `id_kit` y `ts`; un punto por lote y kit con TTL de 30 días, más las alertas. |
| DynamoDB `fogs` | Clave `fog_id`; configuración deseada con su `config_version`, último estado informado y `ultimo_latido`. |
| S3 datos | `lotes/fecha=YYYY-MM-DD/{lote_id}.json`, `reportes/{YYYY-MM-DD}.json` y `modelos/riego_temporal_rf.pkl` (bucket con versionado). |
| SNS `telemetria` y `control` | Abanico hacia las colas de los consumidores y hacia la cola de cada fog. |
| SNS `andesgrow-alertas` | Correos de kit caído y estrés hídrico. |
| CloudWatch | Dashboard de las Lambdas, API Gateway y colas; filtros de métricas de fallos inesperados por Lambda y alarmas de errores de `ingest` y de mensajes en cada DLQ. |

Cada fog nuevo se declara en la variable `fog_ids` de Terraform, que crea su
cola de control; un fog no declarado recibe 404 en `GET /control/{fog_id}`.

El modelo se entrena fuera del fog con `fog/inferencia/scripts/train.py` y se
sube a `s3://{bucket_datos}/modelos/riego_temporal_rf.pkl` con la opción
`--subir`. La versión que ve el fog es el `VersionId` de S3; al subirlo, la nube
avisa a todos los fogs con un comando `modelo` y cada `fog-control` lo descarga
sin esperar a su consulta horaria.

## Frontend

Es una aplicación React publicada como sitio estático en un bucket de S3. Solo
habla con la API de la nube (`GET /estado`, `GET /estado/{id_kit}`,
`GET /historial/{id_kit}` y `GET /alertas`) y muestra al agricultor la decisión
de cada parcela, no los datos crudos.

## Flujo de una lectura hasta la orden

1. El ESP32 lee sus sensores y publica la lectura en
   `andesgrow/KIT_001/lectura` con su `seq` y `ts_envio_ms`.
2. `fog-inferencia` la recibe de Mosquitto y la valida. Si falta un campo, hay
   un tipo incorrecto, un valor fuera de rango o un `timestamp` que no es una
   fecha y hora válida sin zona (`2026-12-01T10:15:00`; no se aceptan el sufijo
   `Z`, los desfases ni las fechas sin hora), la descarta completa, suma
   `lecturas_descartadas` y no publica orden.
3. La lectura válida se agrega al historial de 60 minutos del kit y se consulta
   el modelo. Mientras no haya 10 lecturas que cubran 48 minutos, la decisión
   es de 0 minutos (`vigilar` o `no_regar` según el umbral del cultivo). Eso
   solo ocurre en el primer arranque o tras más de una hora sin lecturas: en
   un reinicio el historial se restaura desde SQLite. Si el
   `timestamp` del nodo difiere del reloj del fog más de `TOLERANCIA_RELOJ_S`
   (reloj del nodo sin sincronizar, adelantado o atrasado), la lectura se
   acepta y se guarda igual, pero entra al historial con la hora de recepción
   del fog y suma `lecturas_reloj_corregido`. Así una fecha errónea no
   desordena el historial ni deja al kit sin decisiones del modelo.
4. `_estado_riego()` convierte los minutos en `estado_hidrico` y `accion`.
5. La lectura cruda y la decisión se guardan en SQLite en una sola transacción;
   a continuación, en una escritura aparte, se actualiza `estado_kits`.
6. La orden se publica en `andesgrow/KIT_001/orden` con QoS 1 y el `seq_ref`
   de la lectura.
7. El ESP32 abre la válvula si la acción es `regar` y publica su métrica de
   latencia.

Todo este camino ocurre dentro de la red local de la parcela; no depende de
internet. Con `MODO_DECISION=nube` (solo para el experimento E1) el paso 3 se
reemplaza por una llamada a `POST /decidir`; si la nube no responde, decide el
modelo local y la decisión queda registrada con origen `fog`. Ese modo exige
`API_URL`: si está vacío, el fog avisa en el log, decide siempre el modelo
local y `GET /salud` informa `modo_decision` `fog`.

## Flujo de un lote hacia la nube

1. Cada `VENTANA_S` segundos (60 por defecto) `fog-sync` lee las lecturas y
   decisiones posteriores a sus cursores.
2. Agrupa por kit, calcula los promedios redondeados a 2 decimales, toma la
   última decisión de cada kit y suma los bytes JSON de las lecturas crudas
   (`bytes_crudos_equivalentes`).
3. En la misma transacción genera el `lote_id`, guarda el lote en la tabla
   `cola` como `pendiente` y avanza los cursores.
4. El cliente envía los pendientes en orden a `POST /lotes`. La Lambda `ingest`
   registra el lote, lo publica en SNS y responde 200 ("aceptado"); el lote pasa
   a `enviado`.
5. En la nube, SNS reparte el lote a tres colas SQS. Persistencia guarda el
   crudo en S3 y la serie, proyección actualiza `estado_kits` y el notificador
   decide las alertas, cada uno por separado: si uno falla, los otros siguen y
   el mensaje se reintenta hasta 5 veces antes de pasar a su DLQ.

Con `MODO_EXPERIMENTO=crudo` (experimento E2) los pasos 1 a 3 se reemplazan por
encolar cada lectura para `POST /lecturas`.

## Flujo de configuración y comandos hacia el fog

1. Quien administra (con la clave admin) llama a `PUT /control/{fog_id}/config`
   o a `POST /control/comandos`. La Lambda `control` valida el cuerpo, sube la
   `config_version` en DynamoDB (`if_not_exists(config_version, 0) + 1`) y
   publica un comando en el tema SNS `control` con los atributos `fog_id` y
   `tipo`.
2. SNS lo entrega, según el filtro `{"fog_id": [fog, "*"]}`, a la cola de ese
   fog (o a todas con `*`).
3. `fog-control` tiene una consulta abierta con `GET /control/{fog_id}`: la
   Lambda lee la cola con long polling y devuelve la configuración vigente
   (`config` con su `version`) y los comandos pendientes con su `recibo`.
4. El agente guarda la configuración nueva en SQLite, ejecuta los comandos y
   confirma con `POST /control/{fog_id}/ack`: la nube borra los comandos de la
   cola y guarda `config_version`, `modelo_version` y `ultimo_latido`.
5. `fog-inferencia` y `fog-sync` aplican la configuración en su siguiente
   vuelta. Si la nube no está disponible, nada de esto detiene el data plane.

## Flujo offline y resincronización

1. Si se corta el internet, el envío falla (sin respuesta, 401 o 5xx). El lote
   sigue `pendiente`, se suma un reintento y el siguiente intento se programa
   con backoff exponencial: 2 s, 4 s, 8 s y así hasta el tope de 60 s.
2. El fog no se entera del corte para decidir: los nodos siguen recibiendo
   órdenes y `fog-sync` sigue cerrando ventanas y encolando lotes.
3. Para no alterar el orden, el cliente se detiene en el primer fallo y nunca
   adelanta un lote posterior.
4. Cuando la nube vuelve, se envían todos los pendientes en orden. Si un lote
   había llegado antes del corte pero su respuesta se perdió, la nube responde
   409 y el fog lo marca como `enviado`: no se pierde ni se duplica nada.
5. Al vaciarse la cola se registra el tiempo de resincronización (desde la
   primera respuesta correcta hasta el último pendiente entregado) en la tabla
   `resincronizaciones`.

Un lote solo sale de `pendiente` con una respuesta 200 o 409 (entregado) o 400
(rechazado por inválido, se conserva para diagnóstico).

Si lo que falla es un nodo edge, `fog-inferencia` lo marca como caído y el
siguiente lote lleva ese kit con `online` en `false`; la Lambda `notificador`
publica entonces la alerta `kit_caido` en SNS. Si quien falla es
`fog-inferencia` (detenido o colgado), nadie actualiza `estado_kits`; por eso
`fog-sync` comprueba por su cuenta la antigüedad de la última lectura y reporta
igualmente los kits con `online` en `false`.

## Variables de entorno del fog

Se documentan en `fog/.env.example`. `docker compose` las lee del archivo
`fog/.env`. Sin Docker nadie lee ese archivo por sí solo: hay que cargar las
variables en el entorno antes de arrancar los servicios (ver "Desarrollo local
del fog").

| Variable | Servicio | Valor por defecto | Descripción |
|---|---|---|---|
| `FOG_ID` | todos | `pi-01` | Identificador del nodo fog; forma parte del `lote_id`. Hay que cambiarlo si se borra el volumen `fog-data` (ver "Contador de lotes y `FOG_ID`"). |
| `KITS` | todos | `KIT_001,KIT_002,KIT_003` | Kits esperados en la parcela. |
| `API_URL` | todos | vacío | Base de la API de la nube (output `api_url`). Vacío: el fog trabaja sin nube. |
| `API_KEY` | todos | vacío | Clave del header `x-api-key`. |
| `HTTP_TIMEOUT_S` | todos | `10` | Tiempo máximo de espera de la nube. |
| `DB_PATH` | todos | `/data/andesgrow.db` en Docker; sin Docker, la carpeta temporal del sistema | Archivo SQLite compartido. |
| `MODEL_PATH` | fog-inferencia, fog-control | `/data/riego_temporal_rf.pkl` en Docker; sin Docker, `fog/inferencia/models/` | Modelo del Random Forest. |
| `FUENTE` | fog-inferencia | `simulado` en Docker, `mqtt` sin Docker | `mqtt` usa los ESP32 reales; `simulado` activa el simulador de los 3 kits. |
| `MQTT_HOST`, `MQTT_PORT` | fog-inferencia, fog-control | `mosquitto`, `1883` en Docker | Broker MQTT. |
| `CULTIVO` | fog-inferencia | `palta` | Cultivo por defecto: `palta`, `vid` o `citrico` (la nube puede cambiarlo con la configuración remota). |
| `CULTIVOS_KIT` | fog-inferencia | vacío | Cultivo por kit, por ejemplo `KIT_002:vid,KIT_003:citrico`. |
| `CICLO_S` | todos | `10` | Segundos entre lecturas de un kit. |
| `CICLOS_CAIDA` | todos | `3` | Ciclos sin lecturas para declarar caído un kit. |
| `TOLERANCIA_RELOJ_S` | fog-inferencia | `300` | Diferencia máxima entre el `timestamp` de un nodo y el reloj del fog para usar el del nodo en el historial. |
| `MODO_DECISION` | fog-inferencia | `fog` | `fog` decide el modelo local; `nube` usa `POST /decidir` (E1) y exige `API_URL`. |
| `CORS_ORIGINS` | fog-inferencia | `*` | Orígenes permitidos en la API local. |
| `VENTANA_S` | fog-sync | `60` | Segundos de cada ventana de agregación (la nube puede cambiarla con `ventana_s`). |
| `MODO_EXPERIMENTO` | fog-sync | `lotes` | `lotes` es el modo normal; `crudo` envía cada lectura a `POST /lecturas` (E2). |
| `BACKOFF_BASE_S`, `BACKOFF_TOPE_S` | fog-sync | `2`, `60` | Primera espera y espera máxima entre reintentos. |
| `CONTROL_ESPERA_S` | fog-control | `10` | Segundos que la nube retiene la consulta de comandos (long polling, 0 a 10). |
| `CONTROL_LATIDO_S` | fog-control | `60` | Cada cuánto informa su estado a la nube aunque no haya comandos. |
| `INTERVALO_MODELO_S` | fog-control | `3600` | Segundos entre consultas de `GET /modelo/version`. |
| `RETENCION_HORAS` | fog-sync | `72` | Horas que se conservan los datos ya procesados. |
| `LATIDO_PATH` | fog-sync, fog-control | `/tmp/fog-sync.latido` o `/tmp/fog-control.latido` en Docker | Archivo que el bucle toca en cada vuelta para el healthcheck. |
| `BUCKET_DATOS` | `train.py --subir` | vacío | Bucket de datos donde se publica el modelo. |

## Desarrollo local del fog

El entorno se crea con Python 3.12, la misma versión de la imagen Docker:
`scikit-learn==1.6.1` no publica paquetes binarios para versiones más nuevas
(por ejemplo 3.14) y el `.pkl` debe generarse con la misma versión que lo carga.

```bash
cd fog
python3.12 -m venv .venv                           # en Windows: py -3.12 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt      # en Windows: .venv\Scripts\pip
.venv/bin/ruff check .
.venv/bin/pytest
```

Las pruebas no necesitan broker ni red: usan una base SQLite temporal, un
transporte HTTP simulado para la nube y un Random Forest pequeño en lugar del
modelo real.

Para ejecutar los servicios sin Docker hace falta un broker MQTT en
`localhost:1883` y cargar las variables a mano, porque los servicios leen la
configuración del entorno del proceso y no del archivo `.env`:

```bash
cd fog
cp .env.example .env
set -a; . ./.env; set +a                               # bash o Git Bash
.venv/bin/uvicorn inferencia.app.main:app --port 8000  # fog-inferencia
.venv/bin/python -m sync.app.main                      # fog-sync, en otra terminal con las mismas variables
.venv/bin/python -m control.app.main                   # fog-control, en otra terminal con las mismas variables
```

Con `DB_PATH` vacío la base queda en la carpeta temporal del sistema
(`andesgrow-fog/andesgrow.db`), fuera del repositorio.

Los scripts del modelo se ejecutan como módulos desde `fog/`, con el Python
del entorno anterior (en Windows, `.venv\Scripts\python`):

```bash
.venv/bin/python -m inferencia.scripts.train
.venv/bin/python -m inferencia.scripts.train --subir --bucket <bucket_datos>
.venv/bin/python -m inferencia.scripts.predict_dataset --limite 20
```

La opción `--subir` usa `boto3`, que se instala con `requirements-dev.txt` (no
forma parte de la imagen del fog), y las credenciales de AWS de la terminal:
las de la cuenta de AWS (perfil de `~/.aws/config`, `aws login` o variables de
entorno). El
bucket es el output `bucket_datos` de Terraform; también se puede dejar en la
variable `BUCKET_DATOS`.

El archivo `.pkl` solo es compatible entre la misma versión de scikit-learn,
por eso `fog/inferencia/requirements.txt` la fija y el entrenamiento debe
hacerse con ese mismo entorno.
