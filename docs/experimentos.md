# Experimentos E1 a E6

Este documento describe cómo ejecutar cada experimento, qué archivo deja en
`docs/resultados/` y cómo leer el resultado. Los scripts están en `load/` y los
mensajes siguen `docs/contrato.md`.

| ID | Qué mide | Cómo | Script |
|---|---|---|---|
| E1 | Latencia de decisión, fog frente a nube | 200 mediciones por modo, mediana y p95 | `medir_latencia.py` |
| E2 | Ahorro de ancho de banda | Crudo frente a lotes de 60 s, 30 min con 3 kits | `medir_ancho_banda.py` |
| E3 | Tolerancia a corte de internet | Cortar 10 min; lotes perdidos, duplicados y tiempo de resincronización | manual, métricas de fog-sync |
| E4 | Escalabilidad serverless | 100, 500 y 1000 fogs virtuales, 5 min por nivel, métricas de CloudWatch | `simulador.py` |
| E5 | Fallo de nodo edge | Apagar un ESP32; tiempo hasta la alerta de SNS | manual, correo de SNS |
| E6 | Costo | Serverless frente a k3s en EC2 con los datos de E4 | `costo.py` |

## Preparación común

1. **Entorno de los scripts** (en la laptop, desde la raíz del repo):

   ```bash
   python -m venv load/.venv
   load/.venv/Scripts/python -m pip install -r load/requirements.txt
   cp load/.env.example load/.env
   ```

   En `load/.env` van `ANDESGROW_API_URL` (output `api_url` de Terraform, sin
   `/lotes`) y `ANDESGROW_API_KEY` (el parámetro `/andesgrow/api_key` de SSM que lee Terraform). En los
   comandos de este documento `python` es `load/.venv/Scripts/python` (en Linux
   o macOS, `load/.venv/bin/python`).

2. **Nube** desplegada con `terraform apply` y la suscripción de correo de SNS
   confirmada (hace falta para E5). Anotar los outputs `api_url` y
   `dashboard_url`.

3. **Fog** en la Raspberry Pi con `docker compose up -d` y su `.env` apuntando a
   la nube (`API_URL`, `API_KEY`). La API local del fog queda en
   `http://<ip-de-la-pi>:8000` y el broker MQTT en el puerto 1883.

   Para los experimentos con hardware (E1, E2, E3 y E5) el `.env` debe llevar
   **`FUENTE=mqtt`**. El valor de `.env.example` es `FUENTE=simulado`, que
   arranca el simulador interno de `KIT_001` a `KIT_003`: sus lecturas se
   mezclarían con las de los ESP32 reales (órdenes con un `seq_ref` ajeno en
   E1, lecturas y bytes duplicados en E2 y E3) y un nodo apagado nunca se
   vería caído en E5, porque el simulador sigue publicando por él. Después de
   cambiarlo:

   ```bash
   cd fog && docker compose up -d --force-recreate fog-inferencia
   ```

   `GET http://<ip-de-la-pi>:8000/salud` debe responder `"fuente":"mqtt"`.

4. **Edge**: los tres ESP32 encendidos y publicando (para E1, E2, E3 y E5).
   E4 y E6 no necesitan hardware.

5. **Sesión de Learner Lab**: dura unas horas y al cerrarse detiene los
   recursos. Conviene ejecutar E4 y E5 en la misma sesión y exportar las
   capturas de CloudWatch antes de terminarla.

6. **Orden recomendado**: E1, E2, E3 y E5 primero, luego las capturas de
   pantalla del frontend y E4 al final, justo antes de `terraform destroy`.
   E4 deja datos de prueba en la nube y puede enviar correos de alerta (ver
   el paso 4 de E4).

Todo lo que se genera en `docs/resultados/` está ignorado por git, salvo
`.gitkeep`. Al terminar, `python load/graficos.py` produce un PNG por cada
experimento que tenga su CSV y avisa de los que faltan.

## E1. Latencia de decisión: fog frente a nube

**Qué se mide.** El tiempo entre que el ESP32 publica una lectura y recibe la
orden correspondiente (`rtt_ms` del contrato, sección 5). El nodo lo mide con
su propio reloj, lo imprime por serial (`rtt seq=<n> ms=<n>`) y lo publica en
`andesgrow/{id_kit}/metricas`.

**Procedimiento.**

1. Modo fog. En `fog/.env` de la Pi dejar `MODO_DECISION=fog` y aplicar:

   ```bash
   cd fog && docker compose up -d --force-recreate fog-inferencia
   ```

2. Comprobar que el modelo ya decide y capturar 200 mediciones. El Random
   Forest necesita 10 lecturas que cubran 48 minutos por kit; mientras tanto la
   orden sale con 0 minutos sin ejecutar el modelo y la latencia medida no lo
   incluiría. Al recrear el contenedor el fog restaura de SQLite la última hora
   de lecturas, así que basta con que los ESP32 lleven al menos 50 minutos
   publicando contra este fog con `FUENTE=mqtt`. En el primer arranque (o tras
   `docker compose down -v`) hay que esperar esos 50 minutos. La comprobación
   es que `GET http://<ip-de-la-pi>:8000/kits` ya no muestre en `mensaje` el
   texto `recopilando historial temporal` en ningún kit.

   Por MQTT (los tres kits aportan, unos 11 minutos):

   ```bash
   python load/medir_latencia.py capturar --modo fog --n 200 --fuente mqtt --broker <ip-de-la-pi>
   ```

   O por serial, con un ESP32 conectado por USB a la laptop (un solo kit, unos
   33 minutos; cerrar antes el monitor serial de PlatformIO):

   ```bash
   python load/medir_latencia.py capturar --modo fog --n 200 --fuente serial --puerto-serial COM3 --id-kit KIT_001
   ```

   En las dos fuentes la captura termina sola si pasan `--espera` segundos (60
   por defecto) sin una medición nueva, y también se puede cortar con Ctrl+C.
   En ambos casos se guarda lo capturado hasta ese momento; la columna `n` del
   resumen indica cuántas mediciones quedaron.

3. Modo nube. Cambiar a `MODO_DECISION=nube` en `fog/.env` (requiere `API_URL`
   y `API_KEY`; el fog reenvía cada lectura a `POST /decidir` y publica la orden
   que responde la Lambda), recrear el contenedor como en el paso 1 y repetir
   la captura con la etiqueta `--modo nube`.

   En modo nube el fog sigue anotando el historial local, de modo que al
   volver al modo fog el modelo decide desde la primera lectura.

4. Volver a `MODO_DECISION=fog` y recrear el contenedor.

5. Resumen (también sirve para CSV guardados en otra ruta, pasándolos como
   argumentos):

   ```bash
   python load/medir_latencia.py resumir
   ```

**Resultado.** `docs/resultados/e1_latencia.csv` con las columnas `timestamp`,
`modo`, `fuente`, `id_kit`, `seq`, `rtt_ms`. Repetir la captura de un modo
reemplaza las filas de ese modo y conserva las del otro. El gráfico es
`e1_latencia.png`.

**Cómo leerlo.** La tabla muestra mediana y p95 por modo. Se espera que el modo
fog quede en decenas de milisegundos (red local y modelo en la Pi) y que el
modo nube sume la ida y vuelta a internet y la ejecución de la Lambda; el p95
del modo nube refleja además los arranques en frío. La diferencia entre medianas
es la ganancia de latencia por decidir en el fog. Como comprobación cruzada,
`GET http://<ip-de-la-pi>:8000/metricas` incluye una sección `rtt` con el mismo
resumen calculado por el fog.

## E2. Ahorro de ancho de banda: crudo frente a lotes

**Qué se mide.** Bytes y peticiones por hora que el fog envía a la nube en dos
modos de fog-sync: `MODO_EXPERIMENTO=crudo` (una petición `POST /lecturas` por
lectura, cada 10 s por kit) y `MODO_EXPERIMENTO=lotes` (una petición
`POST /lotes` cada 60 s).

**Parte A: estimación offline (reproducible, sin hardware).**

```bash
python load/medir_ancho_banda.py estimar --minutos 30
```

Arma con el dataset las 540 lecturas (3 kits, 30 min, una cada 10 s) y los 30
lotes equivalentes, y mide los bytes JSON reales de cada mensaje del contrato.
A cada petición le suma una sobrecarga HTTP documentada en el script:

- cabeceras de la petición tal como las envía httpx (línea de petición, `Host`
  de API Gateway, `Accept`, `Accept-Encoding`, `Connection`, `User-Agent`,
  `Content-Type`, `Content-Length` y `x-api-key` de 32 caracteres);
- 180 bytes de cabeceras de respuesta de API Gateway, valor aproximado;
- el cuerpo JSON de la respuesta del contrato.

No incluye TLS ni TCP: con conexión reutilizada el saludo se paga una vez y
pesa igual en los dos modos.

**Parte B: medición real con los contadores del fog.**

1. En `fog/.env` poner `MODO_EXPERIMENTO=crudo` y aplicar:

   ```bash
   cd fog && docker compose up -d --force-recreate fog-sync
   ```

2. Medir 30 minutos. El script lee los contadores al inicio y al final y guarda
   la diferencia. Si la lectura final falla (por ejemplo, un timeout puntual)
   la reintenta hasta 5 veces con 5 s de pausa antes de abandonar; si la espera
   se corta con Ctrl+C mide igual con el tiempo transcurrido:

   ```bash
   python load/medir_ancho_banda.py real --modo crudo --minutos 30 --url http://<ip-de-la-pi>:8000/metricas
   ```

3. Volver a `MODO_EXPERIMENTO=lotes`, recrear `fog-sync` y repetir con
   `--modo lotes`.

Los contadores salen de la sección `contadores` de `GET /metricas`
(`sync_bytes_enviados`, `sync_requests`, `sync_lotes_enviados`,
`sync_reintentos`). También se pueden leer directamente del archivo SQLite del
fog con `--sqlite <ruta-al-db> --tabla contadores`, si se tiene acceso al
volumen. La medición real cuenta solo los bytes de los cuerpos JSON, que es lo
que registra fog-sync; la sobrecarga HTTP aparece solo en la estimación.

**Resultado.** `docs/resultados/e2_ancho_banda.csv` con una fila por fuente
(`estimado` o `real`) y modo (`crudo` o `lotes`): `duracion_s`, `requests`,
`bytes_cuerpo`, `bytes_sobrecarga`, `bytes_totales`, `reintentos`,
`requests_por_hora` y `bytes_por_hora`. El gráfico es `e2_ancho_banda.png`.

**Cómo leerlo.** Al final el script imprime el ahorro por fuente
(`python load/medir_ancho_banda.py resumir` lo vuelve a mostrar):
`ahorro_bytes_pct` y `ahorro_requests_pct` son `100 * (1 - lotes / crudo)`.
El ahorro de peticiones es fijo por diseño (de 18 a 1 por minuto, 94,4 %); el
de bytes depende del tamaño de los mensajes. Un valor de `reintentos` distinto
de cero en la medición real indica que hubo fallos de red durante la ventana y
conviene repetirla.

## E3. Tolerancia a un corte de internet (manual)

**Qué se mide.** Con la nube inalcanzable durante 10 minutos: cuántos lotes se
pierden, cuántos llegan duplicados y cuánto tarda fog-sync en vaciar la cola al
volver la conexión.

**Procedimiento.**

1. Con el sistema estable, anotar el último lote recibido por la nube
   (`ultimo_lote.lote_id` de `GET {api_url}/estado`) y el estado de la cola del
   fog (`cola` en `GET http://<ip-de-la-pi>:8000/metricas`; `pendiente` debe
   ser 0 o no aparecer).

2. Registrar la cola una vez por minuto durante todo el experimento (unos 25
   minutos). Desde la laptop, en la red local de la Pi:

   ```bash
   echo "minuto,lotes_pendientes" > docs/resultados/e3_corte.csv
   for m in $(seq 0 25); do
     n=$(curl -s http://<ip-de-la-pi>:8000/metricas | python -c "import sys, json; print(json.load(sys.stdin)['cola'].get('pendiente', 0))")
     echo "$m,$n" >> docs/resultados/e3_corte.csv
     sleep 60
   done
   ```

3. En el minuto 5 cortar la salida a internet de la Pi sin tocar la red local
   (por ejemplo, desconectar el cable WAN del router; los ESP32 deben seguir
   publicando por WiFi). Anotar la hora.

4. Comprobar que el riego sigue funcionando: las órdenes continúan llegando a
   los ESP32 y `lotes_pendientes` crece en 1 por minuto.

5. En el minuto 15 restablecer la conexión y anotar la hora.

6. Cuando la cola vuelva a 0, leer en `GET /metricas` del fog:
   - `resincronizaciones[0]`: `duracion_ms` (tiempo de resincronización) y
     `entregados` (lotes enviados al recuperar la conexión);
   - `contadores.sync_reintentos`: reintentos acumulados durante el corte;
   - `cola`: no debe quedar ningún `pendiente` ni `rechazado`.

7. Verificar en la nube. Los `lote_id` del fog son correlativos
   (`{fog_id}-{contador}`), así que entre el lote anotado en el paso 1 y el
   `ultimo_lote` actual no debe faltar ningún número:

   ```bash
   aws dynamodb scan --table-name andesgrow-lotes \
     --filter-expression "fog_id = :f" --expression-attribute-values '{":f":{"S":"pi-01"}}' \
     --projection-expression "lote_id" --query "Items[].lote_id.S" --output text | tr '\t' '\n' | sort | tail -30
   ```

   (El nombre de la tabla es `{proyecto}-lotes`; `andesgrow` es el valor por
   defecto de la variable `proyecto`.)

**Resultado.** `docs/resultados/e3_corte.csv` (`minuto`, `lotes_pendientes`) y
el gráfico `e3_corte.png`. Anotar aparte en el informe: lotes perdidos, lotes
duplicados y tiempo de resincronización.

**Cómo leerlo.**

- Lotes perdidos: números de `lote_id` que faltan en la tabla. Debe ser 0.
- Lotes duplicados: la tabla no puede tener dos ítems con el mismo `lote_id`
  porque la escritura es condicional; un reenvío se responde con 409 y el fog lo
  da por entregado. Debe ser 0.
- Tiempo de resincronización: `duracion_ms` de la última resincronización, es
  decir, desde el primer envío exitoso tras el corte hasta que la cola queda
  vacía.
- El gráfico debe mostrar una rampa de unos 10 lotes durante el corte y una
  caída a 0 al reconectar.

## E4. Escalabilidad de la ingesta serverless

**Qué se mide.** Latencia y tasa de éxito de `POST /lotes` con 100, 500 y 1000
fogs virtuales, y el comportamiento de Lambda, API Gateway y DynamoDB en
CloudWatch.

**Prueba previa sin AWS** (servidor local que responde 200, o 409 si el
`lote_id` se repite):

```bash
python load/simulador.py --fogs 10 --duracion 30 --intervalo 5 --mock
```

**Procedimiento.**

1. Abrir el dashboard de CloudWatch (output `dashboard_url`) y anotar la hora
   de inicio.

2. Ejecutar los tres niveles, 5 minutos cada uno, con un lote por fog cada 60 s:

   ```bash
   python load/simulador.py --fogs 100 500 1000 --duracion 300 --intervalo 60
   ```

   Cada fog virtual arma lotes del contrato con tres kits, a partir de las
   lecturas reales de KIT_001 y de las series derivadas para KIT_002 y KIT_003.
   En los lotes esos kits se envían con identificadores de prueba (`KIT_901`,
   `KIT_902` y `KIT_903`; se cambian con `--kits`) para no escribir sobre los
   ítems de los kits de la parcela real. Cada fog arranca escalonado dentro del
   primer intervalo y usa un `fog_id` propio con el prefijo de la corrida
   (`sim-{corrida}-{nivel}-{índice}`), por lo que los `lote_id` no chocan con
   corridas anteriores. Opciones útiles: `--max-conexiones` (200 por defecto),
   `--timeout`, `--escalonado` y `--salida`.

   El CSV se guarda al terminar cada nivel y también si la corrida se corta con
   Ctrl+C o falla, de modo que los niveles ya terminados no se pierden. Los
   niveles de `--fogs` no pueden repetirse, y `--intervalo`, `--duracion`,
   `--ventana-s`, `--max-conexiones` y `--timeout` deben ser mayores que 0.

3. Al terminar, anotar la hora de fin y capturar del dashboard (rango: toda la
   corrida, periodo de 1 minuto) estas métricas:

   | Servicio | Métrica | Estadística | Para qué |
   |---|---|---|---|
   | Lambda (ingest) | `Invocations` | suma | debe seguir los escalones de 100, 500 y 1000 por minuto |
   | Lambda (ingest) | `Duration` | p50 y p95 | tiempo de proceso por lote |
   | Lambda (ingest) | `ConcurrentExecutions` | máximo | concurrencia alcanzada en cada nivel |
   | Lambda (ingest) | `Throttles` | suma | debe ser 0; si no, se alcanzó el límite de concurrencia de la cuenta |
   | Lambda (ingest) | `Errors` | suma | debe ser 0 |
   | API Gateway | `Count` | suma | peticiones recibidas; comparar con `requests` del simulador |
   | API Gateway | `Latency` | p50 y p95 | latencia vista por el servicio |
   | API Gateway | `IntegrationLatency` | p95 | parte de la latencia que corresponde a la Lambda |
   | API Gateway | `4xx` y `5xx` | suma | errores de cliente y de servidor |
   | DynamoDB (tablas `lotes`, `estado-kits`, `series`) | `ConsumedWriteCapacityUnits` | suma | escrituras por lote, entrada del modelo de costo |
   | DynamoDB | `WriteThrottleEvents` | suma | debe ser 0 en modo on-demand |

   Guardar las capturas en `docs/resultados/` (por ejemplo
   `e4_cloudwatch_lambda.png`). Las métricas de DynamoDB no están en el
   dashboard del proyecto; se consultan en la consola de CloudWatch, espacio de
   nombres `AWS/DynamoDB`.

4. Efectos de la corrida en la nube. Los lotes quedan en DynamoDB y S3 con
   `fog_id` que empieza por `sim-` y con los kits de prueba, así que el
   historial y el último estado de KIT_001 a KIT_003 no se tocan. Aun así la
   corrida deja rastros que conviene conocer:

   - `GET /estado` pasa a devolver también `KIT_901` a `KIT_903`, y
     `ultimo_lote` muestra un lote `sim-` hasta que llega el siguiente lote del
     fog real (menos de 60 s después de terminar).
   - La tabla `series` recibe los puntos de los kits de prueba (TTL de 30 días)
     y el reporte de 24 h incluye esos tres kits.
   - Los datos simulados tienen ventanas en estado `critico`, por lo que la
     Lambda de ingesta publica alertas `estres_hidrico` de los kits de prueba:
     como mucho un correo por kit cada 10 minutos (hasta unos 6 correos en una
     corrida de 15 minutos), que también aparecen en `GET /alertas`.

   Por eso E4 va al final de la sesión, después de E1, E2, E3 y E5 y de las
   capturas del frontend; `terraform destroy` elimina todo. No usar
   `--kits KIT_001 KIT_002 KIT_003` contra la nube real: mezclaría miles de
   puntos simulados en el historial y el reporte de la parcela.

**Resultado.** `docs/resultados/e4_simulador.csv` con una fila por envío:
`timestamp` (UTC), `nivel`, `fog`, `lote_id`, `codigo` (código HTTP o nombre del
error de red, por ejemplo `ConnectTimeout`) y `latencia_ms`. El gráfico es
`e4_escalabilidad.png`.

**Cómo leerlo.** El simulador imprime por nivel `requests`, `exito` (respuestas
200 o 409), `exito_pct`, `p50_ms`, `p95_ms` y `p99_ms`. La latencia es la que ve
el cliente desde la laptop, así que incluye la red; `Duration` e
`IntegrationLatency` de CloudWatch aíslan la parte de la nube. La ingesta escala
bien si el porcentaje de éxito se mantiene en 100 y el p95 no crece de forma
apreciable entre 100 y 1000 fogs. Códigos 429 o 5xx junto con `Throttles`
mayores que 0 indican el límite de concurrencia del Learner Lab, no un fallo
del diseño; hay que reportarlo como tal.

## E5. Fallo de un nodo edge (manual)

**Qué se mide.** El tiempo entre que se apaga un ESP32 y llega el correo de
alerta de SNS.

**Cadena de detección.** El fog marca el kit como caído cuando recibe el last
will `offline` o cuando pasan 3 ciclos sin lecturas (`CICLOS_CAIDA` por
`CICLO_S`, 30 s por defecto). El siguiente lote (hasta 60 s después) lleva
`online=false` y `estado_hidrico="revisar"`; la Lambda de ingesta publica la
alerta `kit_caido` en SNS y SNS envía el correo.

**Procedimiento.**

1. Confirmar que el fog corre con `FUENTE=mqtt` (ver "Preparación común"), que
   los tres kits están en línea (`GET {api_url}/estado`) y que la suscripción
   de correo de SNS está confirmada.

2. Desconectar la alimentación de un ESP32 y anotar la hora exacta (T0), con un
   reloj sincronizado por internet.

3. Anotar la hora de llegada del correo de SNS (T1), tomada de la cabecera del
   mensaje. Como referencia más precisa del lado de la nube, `GET
   {api_url}/alertas?horas=1` devuelve el `ts` (UTC) en que se emitió la alerta
   `kit_caido`.

4. Volver a encender el nodo y comprobar que el kit regresa a `online=true`.

5. Repetir 3 veces. La nube no repite la alerta del mismo kit y tipo en 10
   minutos, así que cada repetición debe usar un kit distinto o esperar más de
   10 minutos.

6. Guardar las mediciones:

   ```bash
   printf "repeticion,segundos_hasta_alerta\n1,74\n2,58\n3,91\n" > docs/resultados/e5_fallo_nodo.csv
   ```

   (Los números del ejemplo son solo de formato; van los segundos medidos
   `T1 - T0`.)

**Resultado.** `docs/resultados/e5_fallo_nodo.csv` (`repeticion`,
`segundos_hasta_alerta`) y el gráfico `e5_fallo_nodo.png`, que marca la mediana.

**Cómo leerlo.** Al cortar la alimentación no hay desconexión limpia: el
broker publica el last will recién cuando vence 1,5 veces el keepalive del nodo
(`MQTT_KEEPALIVE_S = 15`, unos 22 s). El fog marca el kit como caído con lo que
ocurra primero, ese last will o los 30 s sin lecturas, y la alerta sale con el
cierre de la siguiente ventana (hasta 60 s más). El tiempo esperado está
entonces entre unos 22 s y unos 90 s, más la entrega del correo. Si la
diferencia entre el `ts` de `/alertas` y T1 es grande, la demora es del correo
y no del sistema.

## E6. Costo: serverless frente a k3s en EC2

**Qué se estima.** USD al mes de la arquitectura serverless (Lambda, API
Gateway HTTP API, DynamoDB on-demand y S3) frente a un clúster k3s en EC2 como
el del proyecto anterior (3 x t3.medium encendidas 24/7, un Classic Load
Balancer y discos EBS).

**Procedimiento.**

1. Con el CSV de E4 ya generado (toma los niveles de fogs y el intervalo entre
   lotes observados en la corrida):

   ```bash
   python load/costo.py
   ```

2. O con parámetros, sin depender de E4:

   ```bash
   python load/costo.py --fogs 100 500 1000 --intervalo 60
   ```

3. Ajustar los supuestos con los valores medidos en E4: `--duracion-ingest-ms`
   (p50 de `Duration` de la Lambda de ingesta), `--memoria-mb` (memoria
   configurada en Terraform), `--duracion-estado-ms` y
   `--consultas-frontend-mes` (por defecto, un tablero abierto todo el mes
   consultando cada 10 s).

**Supuestos del modelo.** Están como constantes al inicio de `load/costo.py`:

- Precios de lista de us-east-1, sin capa gratuita. Son los valores conocidos
  al escribir el script y no se verificaron en línea: **deben revisarse en la
  página de precios de AWS** antes de citarlos en el informe, y la fecha de esa
  revisión se anota en la cabecera de `load/costo.py` (hoy dice `pendiente`).
- Por cada lote: 1 invocación de Lambda, 1 petición de API Gateway, 9 escrituras
  en DynamoDB (el `put` condicional en `lotes`, 1 en `estado_kits` y 1 en
  `series` por cada uno de los 3 kits, el ítem `_ULTIMO_LOTE` y la
  actualización final que marca el lote como procesado) y 1 `PUT` en S3. Cada
  alerta emitida agrega 2 escrituras que el modelo no cuenta (como mucho una
  alerta por kit y tipo cada 10 minutos). Conviene contrastar las 9 escrituras
  con `ConsumedWriteCapacityUnits` medido en E4 dividido entre los lotes
  aceptados.
- Mes de 730 horas. No se incluyen SNS, CloudWatch ni transferencia de datos de
  salida, que son marginales a esta escala.
- El costo de k3s es casi fijo; no modela si 3 nodos t3.medium soportan la
  carga de cada nivel.

**Resultado.** `docs/resultados/e6_costo.csv` con una fila por nivel de fogs:
`lotes_mes`, el costo por servicio (`lambda_usd`, `api_gateway_usd`,
`dynamodb_usd`, `s3_usd`, `serverless_usd`, `ec2_usd`, `clb_usd`, `ebs_usd`,
`k3s_usd`), `mas_barato` y `equilibrio_fogs`. El gráfico es `e6_costo.png`.

**Cómo leerlo.** El costo serverless crece en proporción a los lotes; el de k3s
se paga aunque no haya tráfico. El punto de equilibrio que imprime el script es
la cantidad de fogs a partir de la cual el clúster fijo sale más barato. Para
una parcela real (1 fog) o un piloto de decenas de fogs, serverless cuesta una
fracción del clúster; con cientos de fogs enviando cada 60 s la relación se
invierte, y ahí la decisión depende también de la operación del clúster y de su
capacidad real. Si los costos no se cruzan (por ejemplo, con un valor muy alto
de `--consultas-frontend-mes`), el script indica cuál de las dos arquitecturas
es más barata en todo el rango y la columna `equilibrio_fogs` queda vacía.

## Gráficos

```bash
python load/graficos.py
```

| CSV de entrada | PNG generado |
|---|---|
| `e1_latencia.csv` | `e1_latencia.png` |
| `e2_ancho_banda.csv` | `e2_ancho_banda.png` |
| `e3_corte.csv` | `e3_corte.png` |
| `e4_simulador.csv` | `e4_escalabilidad.png` |
| `e5_fallo_nodo.csv` | `e5_fallo_nodo.png` |
| `e6_costo.csv` | `e6_costo.png` |

Los gráficos usan el verde del proyecto (`#15803D`) y tonos de gris. Si falta
un CSV, el script lo avisa y continúa con los demás.
