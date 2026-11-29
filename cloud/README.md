# Capa cloud de AndesGrow

Parte serverless del proyecto: tres funciones Lambda (Python 3.12, solo `boto3`)
detrás de un API Gateway HTTP API, con DynamoDB, S3, SNS, EventBridge y
CloudWatch, desplegadas con Terraform en la cuenta propia de AWS
`205930638888` (región `us-east-1`). Los mensajes,
rutas y respuestas siguen `docs/contrato.md`.

## Estructura

| Ruta | Contenido |
|---|---|
| `lambdas/comun.py` | utilidades compartidas (respuestas JSON, Decimal, tiempo, paginación, enrutado); Terraform lo copia al zip de cada Lambda |
| `lambdas/ingest/` | `POST /lotes`, `POST /lecturas` (E2) y `POST /decidir` (E1) |
| `lambdas/estado/` | `GET /estado`, `/estado/{id_kit}`, `/historial/{id_kit}`, `/alertas` y `/modelo/version` |
| `lambdas/reporte/` | resumen de 24 horas por kit, invocado cada hora por EventBridge |
| `terraform/` | infraestructura: módulos `api`, `lambdas`, `dynamodb`, `s3`, `sns`, `eventbridge` y `monitoring` |
| `tests/` | pruebas con `pytest` y `moto`; no tocan AWS real |

Las variables de entorno de las Lambdas están documentadas en `.env.example`;
en AWS las define Terraform.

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
`205930638888` (por ejemplo `aws login` o un perfil en `AWS_PROFILE`). El
proveedor rechaza credenciales de otra cuenta (`allowed_account_ids`).

### Preparación (una sola vez por cuenta)

1. Bucket del estado remoto. `backend.tf` guarda el estado en
   `s3://andesgrow-tfstate-205930638888/dev/terraform.tfstate`, cifrado y con
   bloqueo por archivo `.tflock` (`use_lockfile`, sin tabla de DynamoDB).
   Terraform no crea ese bucket:

   ```bash
   aws s3api create-bucket --bucket andesgrow-tfstate-205930638888 --region us-east-1
   aws s3api put-bucket-versioning --bucket andesgrow-tfstate-205930638888 --versioning-configuration Status=Enabled
   aws s3api put-public-access-block --bucket andesgrow-tfstate-205930638888 --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
   ```

2. Clave del fog en SSM. Terraform la lee con `data "aws_ssm_parameter"` desde
   `/andesgrow/api_key` y la pasa a la Lambda ingest como `API_KEY`; ya no va en
   `terraform.tfvars`. Mínimo 16 caracteres:

   ```bash
   aws ssm put-parameter --region us-east-1 --name /andesgrow/api_key --type SecureString \
     --value "$(python -c 'import secrets; print(secrets.token_urlsafe(32))')"
   ```

   El valor queda también en el estado de Terraform (por eso el estado va
   cifrado en un bucket privado). Para rotarla se actualiza el parámetro con
   `--overwrite`, se vuelve a aplicar y se copia el nuevo valor al fog.

### Aplicar

```bash
cd cloud/terraform
cp terraform.tfvars.example terraform.tfvars   # completar email_alertas y frontend_publico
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

Para apagar el entorno y no generar costos: `terraform destroy` (no borra el
bucket del estado ni el parámetro de SSM).

### Roles IAM

Cada Lambda tiene su propio rol, `{proyecto}-lambda-{ingest,estado,reporte}`,
que solo puede asumir `lambda.amazonaws.com`. Lleva la política administrada
`AWSLambdaBasicExecutionRole` (logs) y una política inline con las acciones que
el código de `lambdas/` usa de verdad, limitadas a los ARN de las tablas, a un
prefijo del bucket de datos y al tema SNS:

| Lambda | DynamoDB | S3 (bucket de datos) | SNS |
|---|---|---|---|
| `ingest` | `lotes`: PutItem, GetItem, UpdateItem; `series`: PutItem, BatchWriteItem; `estado_kits`: PutItem, UpdateItem | PutObject en `lotes/*` | Publish |
| `estado` | `estado_kits`: Scan, GetItem; `series`: Query | GetObject y GetObjectVersion en `modelos/*`; ListBucket | — |
| `reporte` | `estado_kits`: Scan, UpdateItem, DeleteItem; `series`: Query | PutObject en `reportes/*` | Publish |

`estado` necesita `s3:ListBucket` porque sin él `head_object` sobre un modelo
inexistente responde 403 en lugar del 404 que la Lambda interpreta como "aún no
hay modelo". Si una Lambda nueva llama a otra API de AWS hay que agregar el
permiso en `terraform/modules/lambdas/main.tf` (`local.permisos`). Además de los
roles, Terraform crea permisos basados en recurso (`aws_lambda_permission`) para
API Gateway y EventBridge.

## Decisiones de implementación

- **Idempotencia de `POST /lotes`.** El lote se registra con un `PutItem`
  condicional (`attribute_not_exists(lote_id)`) y se marca `procesado` solo
  cuando terminaron S3, series, estado y alertas. Si la Lambda falla a la mitad
  responde 500; el reintento del fog encuentra el lote sin procesar y repite los
  pasos con las mismas marcas de tiempo, así que no se pierde ni se duplica
  nada. Un lote ya procesado responde 409.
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
  importación). El dashboard muestra ambas en la misma gráfica.
- **Fechas en S3.** `lotes/fecha=YYYY-MM-DD/` y `reportes/YYYY-MM-DD.json` usan
  la fecha local de Lima.
- **Reporte.** Cada hora se reescribe el reporte del día. El correo de resumen
  sale una vez al día, desde la hora local `HORA_RESUMEN_LOCAL`; la marca se
  guarda en el ítem `_ULTIMO_REPORTE` de `estado_kits`. Los minutos de riego
  recomendados suman el máximo de cada episodio continuo de riego, y el tiempo
  offline suma la ventana de los lotes en que el kit llegó con `online` falso.
- **Atributos internos.** Fuera de lo que lista la sección 7 del contrato, las
  tablas guardan: en `lotes`, `procesado` y `ts_serie`; en `estado_kits`, el
  ítem `_ULTIMO_REPORTE` y los atributos `alerta_{tipo}` y `alerta_{tipo}_lote`;
  en `series`, `lote_id` y `ventana_s` en los puntos y `kit` y `ts_alerta` en
  las alertas. Ninguno sale por la API.
- **Rutas desconocidas.** Además de las 8 rutas del contrato, API Gateway tiene
  la ruta `$default` integrada con la Lambda `estado`, que no la reconoce y
  responde `404 {"error":"ruta no encontrada"}`. Sin ella API Gateway
  respondería con su propio cuerpo `{"message":"Not Found"}`, que no sigue el
  contrato.
- **`POST /decidir`.** Usa el mismo balance hídrico FAO-56 que el fog, sin
  modelo: el cultivo y la evapotranspiración se configuran con `CULTIVO` y
  `ET0_MM_DIA`.
