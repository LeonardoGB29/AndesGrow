# AndesGrow

Sistema de monitoreo hídrico para parcelas agrícolas del sur del Perú (palta,
vid y cítricos). Sensores en el suelo miden humedad, temperatura y tensión, y un
modelo **Random Forest Regressor** decide cuántos minutos regar y cuándo. El
agricultor recibe una decisión ("regar", "vigilar", "no regar", "revisar
sensor"), no gráficos crudos.

El sistema es **offline-first**: en los valles la conectividad es intermitente,
así que la decisión se toma en la parcela (fog) y la nube recibe lotes cuando
hay internet.

Proyecto de la unidad de **fog computing y serverless** del curso de Cloud
Computing (UNSA). La pregunta que responde: cuánto se gana en latencia, ancho de
banda, tolerancia a fallos y costo al decidir en el fog y usar serverless en la
nube, frente a enviar todo a un backend tradicional (k3s en EC2).

## Arquitectura

```mermaid
flowchart LR
    subgraph EDGE["Edge: 3 x ESP32"]
        S["HL-69, DS18B20,<br/>tensiómetro MPS20N0040D + HX710B"]
        V["LED / relé<br/>(válvula)"]
    end
    subgraph FOG["Fog: Raspberry Pi (Docker)"]
        M["mosquitto"]
        I["fog-inferencia<br/>FastAPI + Random Forest"]
        Y["fog-sync<br/>SQLite + cola offline"]
        C["fog-control<br/>control plane"]
    end
    subgraph CLOUD["Cloud: AWS serverless"]
        G["API Gateway HTTP"]
        L["Lambda ingest / estado / reporte / control"]
        Q["SNS + SQS<br/>persistencia, proyección, notificador"]
        D[("DynamoDB")]
        B[("S3")]
        N["SNS"]
        E["EventBridge"]
        W["CloudWatch"]
    end
    F["Frontend<br/>React en S3"]

    S -- "MQTT lectura cada 10 s" --> M
    M --> I
    I -- "orden de riego" --> M
    M --> V
    I --> Y
    Y -- "HTTPS lote cada 60 s" --> G
    G --> L
    L --> D
    L --> Q
    Q --> D
    Q --> B
    Q --> N
    E --> L
    L -.-> W
    C -- "GET /control (long polling) y ack" --> G
    C -- "orden manual" --> M
    C -. "config en SQLite" .-> I & Y
    B -- "modelo .pkl" --> C
    F -- "GET /estado, /historial" --> G
```

| Capa | Hardware o servicio | Componentes | Responsabilidad |
|---|---|---|---|
| Edge | 3 ESP32 con HL-69, DS18B20 y tensiómetro (MPS20N0040D + HX710B) | firmware PlatformIO (`edge/esp32-nodo`) | medir cada 10 s, publicar por MQTT, accionar el LED o relé según la orden |
| Fog | 1 Raspberry Pi | `mosquitto`, `fog-inferencia`, `fog-sync` (data plane) y `fog-control` (control plane) en Docker Compose | validar lecturas, decidir el riego con el Random Forest, detectar kits caídos, agregar lotes y guardarlos en una cola offline; recibir de la nube configuración y comandos y aplicarlos |
| Cloud | AWS (cuenta propia, us-east-1) | API Gateway HTTP, Lambda (ingest, persistencia, proyección, notificador, estado, reporte, control), SNS + SQS, DynamoDB, S3, EventBridge, CloudWatch | recibir lotes sin duplicados y repartirlos a consumidores desacoplados, guardar estado e historial, alertar por correo, reportes diarios, versionar el modelo, enviar configuración y comandos a los fogs |
| Frontend | sitio estático en S3 | Vite + React + TanStack Router | mostrar la decisión por parcela, gráficos de 24 h, estado de las capas y alertas |

Documentación detallada:

- [`docs/contrato.md`](docs/contrato.md): tópicos MQTT, esquemas JSON y rutas de la API (fuente única de verdad).
- [`docs/arquitectura.md`](docs/arquitectura.md): explicación por capa, flujos, esquema SQLite y variables de entorno.
- [`docs/experimentos.md`](docs/experimentos.md): procedimiento de los experimentos E1 a E6.

## Estructura del repositorio

```
AndesGrow/
├── data/dataset_suelo.csv      lecturas reales del suelo (fuente del simulador)
├── docs/                       contrato, arquitectura, experimentos y resultados
├── edge/esp32-nodo/            firmware del ESP32 (PlatformIO, Arduino)
├── fog/                        docker compose: mosquitto + fog-inferencia + fog-sync + fog-control
├── cloud/                      lambdas, terraform y pruebas con moto
├── load/                       simulador de carga y scripts de experimentos
└── frontend/                   app web glass blanco y verde
```

## Requisitos

| Para | Necesitas |
|---|---|
| Fog | Docker y Docker Compose (en la Raspberry Pi o en tu PC) |
| Edge | PlatformIO (`pip install platformio`) y un cable USB |
| Cloud | Terraform 1.11 o superior, AWS CLI y credenciales de la cuenta de AWS `205930638888` |
| Frontend | Node.js 20 o superior y npm |
| Pruebas y experimentos | Python 3.12 (el modelo usa scikit-learn 1.6, sin wheels para 3.14) |

## Cómo levantar cada capa

### 1. Fog sin hardware

```bash
cd fog
cp .env.example .env        # trae FUENTE=simulado
docker compose up --build
```

Con `FUENTE=simulado`, `fog-inferencia` simula los tres kits (KIT_001 a
KIT_003), publica sus lecturas por MQTT y genera órdenes. Comprobaciones:

```bash
curl http://localhost:8000/salud
curl http://localhost:8000/kits
docker compose exec mosquitto mosquitto_sub -t 'andesgrow/+/orden' -v
```

Para probar una lectura del contrato a mano:

```bash
docker compose exec mosquitto mosquitto_pub -q 1 -t andesgrow/KIT_001/lectura -m '{"id_kit":"KIT_001","seq":1532,"ts_envio_ms":1764370000123,"timestamp":"2026-12-01T10:15:00","VWC_20cm_%":31.4,"VWC_40cm_%":38.2,"T_soil_C":18.2,"SWT_20cm_cBar":42.0,"SWT_40cm_cBar":30.1,"temperatura_ambiente":21.5,"modo":"real"}'
```

Sin `API_URL`, el fog trabaja solo y `fog-sync` acumula los lotes en la cola.
La API local (`/sensores?kit=`, `/recomendacion`, `/modelo`, `/kits`, `/salud`,
`/metricas`) sigue disponible sin internet. Para desarrollar sin Docker, ver
"Desarrollo local del fog" en [`docs/arquitectura.md`](docs/arquitectura.md).

### 2. Edge (ESP32)

```bash
cd edge/esp32-nodo
cp include/config.example.h include/config.h   # wifi, IP de la Pi, ID_KIT, pines, calibración
pio run -t upload                              # entorno por defecto: usa MODO_SIMULADO de config.h
pio run -e real                                # o compilar forzando modo real
pio run -e simulado                            # o modo simulado (nodos sin sensores)
pio device monitor                             # imprime "rtt seq=... ms=..." por cada orden
```

Cada nodo lleva su propio `ID_KIT` (KIT_001, KIT_002 o KIT_003). Con nodos
reales, pon `FUENTE=mqtt` en `fog/.env` y recrea `fog-inferencia` para que el
simulador interno no se mezcle con los ESP32. Cableado y calibración en
[`edge/esp32-nodo/README.md`](edge/esp32-nodo/README.md).

### 3. Cloud (AWS, cuenta propia)

Con las credenciales de la cuenta `205930638888` cargadas en la terminal, y
creados una sola vez el bucket del estado `andesgrow-tfstate-205930638888` y el
parámetro SecureString `/andesgrow/api_key` (pasos en
[`cloud/README.md`](cloud/README.md#despliegue)):

```bash
cd cloud/terraform
cp terraform.tfvars.example terraform.tfvars   # email_alertas, frontend_publico
terraform init
terraform apply
```

Cada Lambda tiene su propio rol IAM de mínimo privilegio y el estado de
Terraform vive en S3. Si la cuenta bloquea el acceso público de S3, usa
`frontend_publico = false` y corre el frontend en local.
Después del `apply`:

1. Confirma la suscripción de SNS desde el correo recibido.
2. Copia los outputs:
   - `api_url` a `API_URL` en `fog/.env` y a `VITE_API_BASE_URL` en `frontend/.env`.
   - el valor de `/andesgrow/api_key` (SSM) a `API_KEY` en `fog/.env`.
3. Recrea el fog: `docker compose up -d --force-recreate`.
4. Sube el modelo para que el fog lo descargue (desde `fog/`, con su entorno de desarrollo):

   ```bash
   python -m inferencia.scripts.train --subir --bucket <bucket_datos>
   ```

Outputs disponibles: `api_url`, `frontend_url`, `bucket_datos`,
`bucket_frontend` y `dashboard_url`. Más detalle en
[`cloud/README.md`](cloud/README.md).

### 4. Frontend

Desarrollo local:

```bash
cd frontend
npm install
cp .env.example .env     # VITE_API_BASE_URL vacío = datos de demostración
npm run dev
```

Sin `VITE_API_BASE_URL` la app usa datos de demostración y lo indica en
pantalla. Despliegue al bucket del frontend:

```bash
npm run build
aws s3 sync dist/ s3://<bucket_frontend> --delete
```

Luego abre el output `frontend_url` (solo con `frontend_publico = true`; con
`false` el frontend se usa en local con `npm run dev`).

### 5. Experimentos

```bash
python -m venv load/.venv
load/.venv/Scripts/python -m pip install -r load/requirements.txt   # Linux o macOS: load/.venv/bin/python

python load/simulador.py --fogs 10 --duracion 30 --intervalo 5 --mock     # prueba sin AWS
python load/simulador.py --fogs 100 500 1000 --duracion 300 --intervalo 60  # E4 contra la nube
python load/medir_latencia.py capturar --modo fog --n 200 --fuente mqtt --broker <ip-de-la-pi>  # E1
python load/medir_latencia.py resumir
python load/medir_ancho_banda.py estimar                                    # E2
python load/costo.py                                                        # E6
python load/graficos.py
```

Los CSV y PNG quedan en `docs/resultados/`. E3 (corte de internet) y E5 (fallo
de un nodo) son manuales. El procedimiento completo de E1 a E6 está en
[`docs/experimentos.md`](docs/experimentos.md). El simulador de E4 usa kits de
prueba (KIT_901 a KIT_903) que aparecen en el estado y en las alertas, así que
conviene correrlo al final de la sesión.

| ID | Qué mide |
|---|---|
| E1 | latencia de decisión fog frente a nube (mediana y p95 de 200 mediciones) |
| E2 | ahorro de ancho de banda: lecturas crudas frente a lotes de 60 s |
| E3 | tolerancia a un corte de internet de 10 min (lotes perdidos, duplicados, resincronización) |
| E4 | escalabilidad serverless con 100, 500 y 1000 fogs virtuales |
| E5 | fallo de un nodo edge: tiempo hasta la alerta SNS |
| E6 | costo mensual serverless frente a k3s en EC2 |

### 6. Al terminar de usar el entorno

```bash
cd cloud/terraform
terraform destroy
```

## Pruebas

| Capa | Comando |
|---|---|
| Fog | `cd fog && py -3.12 -m venv .venv && .venv/Scripts/pip install -r requirements-dev.txt && .venv/Scripts/python -m pytest` |
| Cloud | `cd cloud && .venv/Scripts/python -m pytest` (con `requirements-dev.txt`, usa `moto`, sin AWS real) |
| Load | `cd load && .venv/Scripts/python -m pytest` |
| Terraform | `cd cloud/terraform && terraform fmt -check -recursive && terraform validate` |
| Edge | `cd edge/esp32-nodo && pio run -e real -e simulado` |
| Frontend | `cd frontend && npm run build && npm run lint` |

El linter de Python es `ruff` (`ruff check .` en cada carpeta).

## Créditos

| Recurso | Autor | Licencia |
|---|---|---|
| `frontend/public/img/fondo-campo.svg` (ilustración de campo con surcos, colinas y hojas) | Equipo AndesGrow | obra propia, uso libre dentro del proyecto |
| `frontend/public/img/icono.svg` (hoja) | Equipo AndesGrow | obra propia, uso libre dentro del proyecto |
| Tipografía Inter Variable (`@fontsource-variable/inter`) | Rasmus Andersson | SIL Open Font License 1.1 |
| Iconos Lucide (`lucide-react`) | Colaboradores de Lucide | ISC |
| Clima de Arequipa (ET0 y temperatura, caché en `fog/inferencia/data/`) | Open-Meteo | CC BY 4.0 |

El frontend no usa fotografías de terceros. Para cambiar el fondo por una foto
con licencia libre, ver [`frontend/CREDITOS.md`](frontend/CREDITOS.md).
