# Capa cloud de AndesGrow

Parte serverless del proyecto: siete funciones Lambda (Python 3.12, solo `boto3`)
detrás de un API Gateway HTTP API, desacopladas con SNS y SQS, con DynamoDB, S3,
EventBridge y CloudWatch, desplegadas con Terraform en la cuenta propia de AWS
`024882962295` (región `us-east-2`). Los mensajes,
rutas y respuestas siguen `docs/contrato.md`.

## Estructura

| Ruta | Contenido |
|---|---|
| `lambdas/comun.py` | utilidades compartidas (respuestas JSON, Decimal, tiempo, paginación, enrutado); Terraform lo copia al zip de cada Lambda |
| `lambdas/ingest/` | `POST /lotes` (registra el lote y lo publica en SNS), `POST /lecturas` (E2) y `POST /decidir` (E1) |
| `lambdas/persistencia/` | consumidor SQS: lote crudo a S3 y puntos de `series` |
| `lambdas/proyeccion/` | consumidor SQS: actualiza `estado_kits` |
| `lambdas/notificador/` | consumidor SQS: detecta alertas y las publica en SNS (`alertas.py`) |
| `lambdas/estado/` | `GET /estado`, `/estado/{id_kit}`, `/historial/{id_kit}`, `/alertas` y `/modelo/version` |
| `lambdas/reporte/` | resumen de 24 horas por kit, invocado cada hora por EventBridge |
| `lambdas/control/` | control plane: `GET /control/{fog_id}`, `POST /control/{fog_id}/ack`, rutas de administración y aviso de modelo nuevo (evento de S3) |
| `terraform/` | infraestructura: módulos `api`, `lambdas`, `dynamodb`, `s3`, `sns`, `mensajeria` (temas SNS y colas SQS), `eventbridge` y `monitoring` |
| `tests/` | pruebas con `pytest` y `moto`; no tocan AWS real |

Las variables de entorno de las Lambdas están documentadas en `.env.example`;
en AWS las define Terraform.

## Flujo de datos

```text
POST /lotes -> ingest -> DynamoDB lotes (publicado=false) -> SNS telemetria -> publicado=true
SNS telemetria -> SQS persistencia | proyeccion | notificador  (cada una con DLQ)
persistencia -> S3 lotes/ + series      proyeccion -> estado_kits      notificador -> SNS alertas

admin -> PUT config / POST comandos -> control -> DynamoDB fogs + SNS control -> SQS control-{fog_id}
fog   -> GET /control/{fog_id} (long polling) -> control lee la cola -> POST .../ack borra los comandos
```

## Pruebas y linter

```bash
cd cloud
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements-dev.txt   # en Linux o macOS: .venv/bin/python
.venv/Scripts/ruff check .
.venv/Scripts/python -m pytest
```

## Despliegue

Requisitos: Terraform 1.11 o superior y AWS CLI con credenciales de la cuenta
`024882962295` (por ejemplo `aws login` o un perfil en `AWS_PROFILE`). El
proveedor rechaza credenciales de otra cuenta (`allowed_account_ids`).

### Preparación (una sola vez por cuenta)

1. Bucket del estado remoto. `backend.tf` guarda el estado en
   `s3://andesgrow-tfstate-024882962295/dev/terraform.tfstate`, cifrado y con
   bloqueo por archivo `.tflock` (`use_lockfile`, sin tabla de DynamoDB).
   Terraform no crea ese bucket:

   ```bash
   aws s3api create-bucket --bucket andesgrow-tfstate-024882962295 --region us-east-2 \
     --create-bucket-configuration LocationConstraint=us-east-2
   aws s3api put-bucket-versioning --bucket andesgrow-tfstate-024882962295 --versioning-configuration Status=Enabled
   aws s3api put-public-access-block --bucket andesgrow-tfstate-024882962295 --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
   ```

2. Claves en SSM. Hay dos y son distintas.

   Clave del fog. Terraform la lee con `data "aws_ssm_parameter"` desde
   `/andesgrow/api_key` y la pasa a la Lambda ingest como `API_KEY`; ya no va en
   `terraform.tfvars`. Mínimo 16 caracteres:

   ```bash
   aws ssm put-parameter --region us-east-2 --name /andesgrow/api_key --type SecureString \
     --value "$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
   ```

   El valor queda también en el estado de Terraform (por eso el estado va
   cifrado en un bucket privado). Para rotarla se actualiza el parámetro con
   `--overwrite`, se vuelve a aplicar y se copia el nuevo valor al fog.

   Clave de administración. Protege las rutas que cambian la configuración y
   mandan comandos a los fogs (`PUT /control/{fog_id}/config`,
   `POST /control/comandos`, `GET /control/fogs`). **No va en el fog**: la usa
   quien administra desde fuera. Terraform la lee desde `/andesgrow/admin_key`
   y `plan` falla si el parámetro no existe, así que hay que crearla antes:

   ```bash
   aws ssm put-parameter --region us-east-2 --name /andesgrow/admin_key --type SecureString \
     --value "$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
   ```

3. Fogs. La variable `fog_ids` de `terraform.tfvars` lista el `FOG_ID` de cada
   Raspberry Pi (por defecto `["pi-01"]`); Terraform crea una cola de control
   (con su DLQ) por cada uno. Un fog que no esté en la lista recibe 404 en
   `GET /control/{fog_id}`. Para sumar un fog se agrega a la lista y se vuelve
   a aplicar.

### Aplicar

```bash
cd cloud/terraform
cp terraform.tfvars.example terraform.tfvars   # completar email_alertas, frontend_publico y fog_ids
terraform init
terraform plan
terraform apply
```

Después del `apply`:

1. Confirmar la suscripción de SNS desde el correo que llega a `email_alertas`.
2. Copiar el output `api_url` a `API_URL` en `fog/.env` y a `VITE_API_BASE_URL`
   en el frontend; la clave de `/andesgrow/api_key` va en `API_KEY` del `.env`
   del fog (`aws ssm get-parameter --name /andesgrow/api_key --with-decryption
   --query Parameter.Value --output text`).
3. Frontend, según `frontend_publico`:
   - `true` (por defecto): publicar con `aws s3 sync dist/ s3://<bucket_frontend>`
     y abrir `frontend_url`. Crea el sitio estático y una política de bucket de
     lectura anónima.
   - `false`: no se crean el sitio estático ni la política pública, el bucket
     queda bloqueado y `frontend_url` es `null`. Es la opción cuando la cuenta
     tiene activado el bloqueo de acceso público de S3 a nivel de cuenta (la
     política pública se rechazaría con `AccessDenied`). El frontend corre en
     local con `npm run dev` apuntando a `api_url`.
4. Subir el modelo a `s3://<bucket_datos>/modelos/riego_temporal_rf.pkl`. Desde
   `fog/`, con su entorno de desarrollo (Python 3.12 y `requirements-dev.txt`,
   que incluye `boto3`) y las credenciales de la cuenta:

   ```bash
   .venv/Scripts/python -m inferencia.scripts.train --subir --bucket <bucket_datos>   # en Linux o macOS: .venv/bin/python
   ```

5. Comprobar el control plane con la clave admin (`aws ssm get-parameter --name
   /andesgrow/admin_key --with-decryption --query Parameter.Value --output text`):

   ```bash
   curl -H "x-api-key: $ADMIN_KEY" "$API_URL/control/fogs"
   curl -X PUT -H "x-api-key: $ADMIN_KEY" -d '{"cultivo":"vid","ventana_s":30}' "$API_URL/control/pi-01/config"
   ```

   El fog aplica la configuración en segundos y `GET /control/fogs` muestra su
   `config_version` y su `ultimo_latido`.

Para apagar el entorno y no generar costos: `terraform destroy` (no borra el
bucket del estado ni el parámetro de SSM).

### Roles IAM

Cada Lambda tiene su propio rol, `{proyecto}-lambda-{ingest,persistencia,proyeccion,notificador,estado,reporte,control}`,
que solo puede asumir `lambda.amazonaws.com`. Lleva la política administrada
`AWSLambdaBasicExecutionRole` (logs) y una política inline con las acciones que
el código de `lambdas/` usa de verdad, limitadas a los ARN de las tablas, a un
prefijo del bucket de datos, a los temas SNS y a la cola de cada consumidor:

| Lambda | DynamoDB | S3 (bucket de datos) | SNS | SQS |
|---|---|---|---|---|
| `ingest` | `lotes`: PutItem, GetItem, UpdateItem; `series`: PutItem | - | Publish en `telemetria` | - |
| `persistencia` | `series`: PutItem, BatchWriteItem | PutObject en `lotes/*` | - | su cola: ReceiveMessage, DeleteMessage, GetQueueAttributes |
| `proyeccion` | `estado_kits`: PutItem, UpdateItem | - | - | su cola |
| `notificador` | `estado_kits`: UpdateItem; `series`: PutItem | - | Publish en `andesgrow-alertas` | su cola |
| `estado` | `estado_kits`: Scan, GetItem; `series`: Query | GetObject y GetObjectVersion en `modelos/*`; ListBucket | - | - |
| `reporte` | `estado_kits`: Scan, UpdateItem, DeleteItem; `series`: Query | PutObject en `reportes/*` | Publish en `andesgrow-alertas` | - |
| `control` | `fogs`: GetItem, UpdateItem, Scan | - | Publish en `control` | colas de control: ReceiveMessage, DeleteMessage |

`estado` necesita `s3:ListBucket` porque sin él `head_object` sobre un modelo
inexistente responde 403 en lugar del 404 que la Lambda interpreta como "aún no
hay modelo". Si una Lambda nueva llama a otra API de AWS hay que agregar el
permiso en `terraform/modules/lambdas/main.tf` (`local.permisos`). Además de los
roles, Terraform crea permisos basados en recurso (`aws_lambda_permission`) para
API Gateway, EventBridge y S3 (el aviso de modelo nuevo), y una política en cada
cola SQS que solo admite publicar a su tema SNS de origen (`aws:SourceArn`) y
rechaza el tráfico sin TLS.

### Mensajería

- **Colas de telemetría** (`persistencia`, `proyeccion`, `notificador`): cada una con
  DLQ (`maxReceiveCount` 5), entrega cruda desde SNS, cifrado SSE-SQS, long
  polling y visibilidad de 180 s (6 veces el timeout de 30 s de las Lambdas).
  Las Lambdas las consumen con `ReportBatchItemFailures`, lotes de 10, ventana
  de 5 s y concurrencia máxima de 10.
- **Colas de control** (`control-{fog_id}`): retención de 14 días y suscripción
  con filtro `{"fog_id":["{fog_id}","*"]}`.
- **Alarmas:** una por DLQ, que salta con cualquier mensaje. El dashboard de
  CloudWatch muestra mensajes visibles y antigüedad de cada cola.
- **Reproceso de una DLQ:** una vez corregida la causa (los logs de la Lambda
  traen la frase `fallo inesperado`), en la consola de SQS abrir la DLQ y usar
  "Iniciar redrive de mensajes" hacia la cola de origen, o por CLI
  `aws sqs start-message-move-task --source-arn <arn de la DLQ>`. Los
  consumidores son idempotentes, así que reprocesar es seguro.

## Decisiones de implementación

- **Idempotencia de `POST /lotes` (dos fases).** El lote se registra con un
  `PutItem` condicional (`attribute_not_exists(lote_id)`) y `publicado` en
  `false`; después se publica en SNS y se marca `publicado` en `true`. Si la
  Lambda falla entre medias responde 500; el reintento del fog encuentra el lote
  sin publicar y lo publica con las mismas marcas de tiempo, así que no se
  pierde ni se duplica nada. Un lote ya publicado responde 409. **El 200
  significa "aceptado"**: persistencia, proyección y alertas son asíncronas.
- **Consumidores idempotentes.** SQS estándar entrega al menos una vez y sin
  orden. `persistencia` sobrescribe el mismo objeto de S3 y las mismas claves de
  `series`; `proyeccion` ignora un lote más viejo que el ya aplicado con una
  escritura condicional sobre `actualizado`; el `notificador` guarda
  `alerta_{tipo}_publicada` (el lote cuya alerta ya salió) para no repetir un
  correo ante una entrega duplicada.
- **Control plane.** La configuración deseada es por nivel (tabla `fogs`, con
  `config_version` que sube con `if_not_exists(config_version, 0) + 1`) y los
  comandos son por evento (SNS → cola por fog). El fog converge con la
  configuración aunque no haya visto el aviso, y los comandos llevan un `id`
  para que el fog no los aplique dos veces. Al subir un `.pkl` a `modelos/`, un
  evento de S3 hace que `control` envíe un comando `modelo` a todos los fogs.
  `GET /control/{fog_id}` hace long polling sobre la cola (hasta 10 s) y deja los
  mensajes invisibles 60 s hasta que el fog los confirme.
- **Dos claves.** `API_KEY` abre las rutas del fog y `ADMIN_KEY` las de
  administración; ambas se comparan en tiempo constante.
- **Alertas.** La deduplicación de 10 minutos por kit y tipo es una escritura
  condicional sobre el atributo `alerta_{tipo}` del kit en `estado_kits`, que
  guarda además el lote que la reclamó (`alerta_{tipo}_lote`). Solo ese mismo
  lote puede repetirla al reintentar tras un fallo parcial; otro lote del mismo
  kit queda deduplicado aunque llegue en el mismo segundo, como ocurre cuando
  el fog vacía la cola al resincronizar. Un kit caído solo genera la alerta
  `kit_caido`.
- **Marcas de tiempo.** Todo lo que expone la API (`recibido`, `actualizado`,
  `servidor_ts` y el `ts` de alertas e historial) va con segundos, como indica
  el contrato. Solo la clave de orden de la tabla `series` lleva milisegundos
  (`2026-12-01T15:16:02.000Z` en los puntos y `{ts}#{id_kit}` en las alertas)
  para que dos lotes recibidos en el mismo segundo conserven un punto y una
  alerta cada uno; `GET /historial` recorta los milisegundos al responder.
- **Validación.** Además de la tabla 6.1, `POST /lotes` exige el formato de kit
  y de fog de la sección 1 del contrato y rechaza un `id_kit` repetido, porque
  las tablas reservan claves internas (`_ULTIMO_LOTE`, `ALERTAS`, `CRUDO#...`)
  y guardan un punto por lote y kit. Los enteros aceptan hasta 10^15 y los
  números hasta 10^9 en valor absoluto, con los decimales redondeados a 6
  cifras: un valor fuera de esos topes responde 400 en vez de fallar al
  escribir en DynamoDB.
- **Errores y alarma.** Un fallo inesperado en ingest o estado responde 500 con
  el cuerpo del contrato, así que Lambda cuenta la invocación como exitosa y su
  métrica `Errors` no sube. Por eso el módulo `monitoring` crea un filtro de
  métricas sobre el log (frase `fallo inesperado`) y la alarma
  `{proyecto}-errores-ingest` suma esa métrica y `Errors` (timeout, memoria,
  importación). El dashboard muestra ambas en la misma gráfica. Las Lambdas
  consumidoras y `control` tienen su propio filtro con la misma frase.
- **Fechas en S3.** `lotes/fecha=YYYY-MM-DD/` y `reportes/YYYY-MM-DD.json` usan
  la fecha local de Lima.
- **Reporte.** Cada hora se reescribe el reporte del día. El correo de resumen
  sale una vez al día, desde la hora local `HORA_RESUMEN_LOCAL`; la marca se
  guarda en el ítem `_ULTIMO_REPORTE` de `estado_kits`. Los minutos de riego
  recomendados suman el máximo de cada episodio continuo de riego, y el tiempo
  offline suma la ventana de los lotes en que el kit llegó con `online` falso.
- **Atributos internos.** Fuera de lo que lista la sección 7 del contrato, las
  tablas guardan: en `lotes`, `publicado` y `ts_serie`; en `estado_kits`, el
  ítem `_ULTIMO_REPORTE` y los atributos `alerta_{tipo}`, `alerta_{tipo}_lote` y
  `alerta_{tipo}_publicada`; en `fogs`, `config`, `config_version`, `estado` y
  `ultimo_latido`;
  en `series`, `lote_id` y `ventana_s` en los puntos y `kit` y `ts_alerta` en
  las alertas. Ninguno sale por la API.
- **Rutas desconocidas.** Además de las 8 rutas del contrato, API Gateway tiene
  la ruta `$default` integrada con la Lambda `estado`, que no la reconoce y
  responde `404 {"error":"ruta no encontrada"}`. Sin ella API Gateway
  respondería con su propio cuerpo `{"message":"Not Found"}`, que no sigue el
  contrato.
- **Rutas de control.** Además de las 8 rutas de datos hay 5 de control (3 de
  administración con la clave admin y 2 del fog); API Gateway las integra con la
  Lambda `control` (timeout de 20 s por el long polling). Ver sección 8 del
  contrato.
- **`POST /decidir`.** Usa el mismo balance hídrico FAO-56 que el fog, sin
  modelo: el cultivo y la evapotranspiración se configuran con `CULTIVO` y
  `ET0_MM_DIA`.
