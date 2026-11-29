# Carga y experimentos

Herramientas para generar carga contra la nube y medir los experimentos E1 a E6.
El procedimiento completo de cada experimento está en
[`docs/experimentos.md`](../docs/experimentos.md); los mensajes que se envían
siguen [`docs/contrato.md`](../docs/contrato.md).

## Preparación

Requiere Python 3.12 o superior. Desde la raíz del repo:

```bash
python -m venv load/.venv
load/.venv/Scripts/python -m pip install -r load/requirements.txt   # Windows
# load/.venv/bin/python -m pip install -r load/requirements.txt     # Linux o macOS
cp load/.env.example load/.env    # completar ANDESGROW_API_URL y ANDESGROW_API_KEY
```

En los comandos de abajo `python` es el intérprete de ese entorno virtual.

## Scripts

| Script | Experimento | Qué hace | Salida en `docs/resultados/` |
|---|---|---|---|
| `simulador.py` | E4 | N fogs virtuales envían lotes a `POST /lotes` | `e4_simulador.csv` |
| `medir_latencia.py` | E1 | Captura los RTT del ESP32 por serial o MQTT | `e1_latencia.csv` |
| `medir_ancho_banda.py` | E2 | Compara envío crudo y lotes (real y estimado) | `e2_ancho_banda.csv` |
| `costo.py` | E6 | Estima USD al mes: serverless frente a k3s en EC2 | `e6_costo.csv` |
| `graficos.py` | todos | Un PNG por experimento con los CSV que existan | `e*.png` |
| `sintetico.py` | apoyo | Expande un CSV real o deriva KIT_002 y KIT_003 | el `--salida` indicado |

Módulos de apoyo: `mensajes.py` (arma y valida lecturas y lotes del contrato),
`servidor_mock.py` (imitación local de `POST /lotes`) y `comun.py` (rutas,
percentiles y CSV).

## Uso rápido

```bash
# prueba sin AWS: servidor local que responde 200 o 409
python load/simulador.py --fogs 10 --duracion 30 --intervalo 5 --mock

# E4 contra la nube: tres niveles de 5 minutos, un lote por fog cada 60 s
python load/simulador.py --fogs 100 500 1000 --duracion 300 --intervalo 60

# E1: 200 mediciones por modo y resumen
python load/medir_latencia.py capturar --modo fog --n 200 --fuente mqtt --broker <ip-de-la-pi>
python load/medir_latencia.py resumir

# E2: estimación offline y medición real de 30 minutos
python load/medir_ancho_banda.py estimar
python load/medir_ancho_banda.py real --modo lotes --minutos 30 --url http://<ip-de-la-pi>:8000/metricas

# E6 y gráficos
python load/costo.py
python load/graficos.py
```

El simulador reparte el arranque de los fogs dentro de un intervalo
(`--escalonado`), limita las conexiones simultáneas (`--max-conexiones`, 200 por
defecto) y usa un prefijo aleatorio por corrida en cada `fog_id`
(`sim-{corrida}-{nivel}-{índice}`), de modo que los `lote_id` no chocan con los
de corridas anteriores. Cada corrida reemplaza el CSV de `--salida`; se guarda
al terminar cada nivel y también si la corrida se interrumpe con Ctrl+C.

Los lotes llevan identificadores de kit de prueba (`KIT_901` a `KIT_903`, se
cambian con `--kits`) para no escribir sobre los kits de la parcela real en la
nube. Aun así una corrida contra AWS deja esos kits en `GET /estado` y puede
enviar correos de alerta `estres_hidrico`; ver E4 en `docs/experimentos.md`.

Los kits KIT_002 y KIT_003 se derivan de las lecturas reales de KIT_001 con
`sintetico.py` (desfase, sesgo de humedad y ruido). La acción y los minutos de
cada lote se calculan con el déficit hídrico frente al umbral de la palta y la
tabla de estados del contrato; no se usa el Random Forest para no depender de
scikit-learn en la máquina de carga.

## Calidad

```bash
cd load
.venv/Scripts/ruff check .
.venv/Scripts/python -m pytest
```
