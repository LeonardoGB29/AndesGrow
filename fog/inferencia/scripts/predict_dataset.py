"""genera recomendaciones temporales sobre data/dataset_suelo.csv.

parametros:
    ninguno (las opciones llegan por la linea de comandos; ver --help).

que hace:
    recorre el dataset por kit, acumula una hora de historial y pide al modelo
    una recomendacion cada 15 minutos. se ejecuta desde fog/:

        python -m inferencia.scripts.predict_dataset --limite 20

retorna:
    nada; al ejecutarse escribe el csv de recomendaciones.
"""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict, deque
from datetime import datetime
from pathlib import Path

from inferencia.app.model import (
    HISTORIAL_MINUTOS,
    INTERVALO_PREDICCION_MINUTOS,
    predecir_riego,
)

DATOS = Path(__file__).resolve().parents[3] / "data"
ENTRADA_PREDETERMINADA = DATOS / "dataset_suelo.csv"
SALIDA_PREDETERMINADA = DATOS / "predicciones_riego.csv"
EXTRAS = [
    "cultivo",
    "minutos_riego",
    "momento_optimo",
    "umbral_objetivo_pct",
    "mensaje",
    "confianza",
    "ventana_inicio",
    "ventana_fin",
    "lecturas_ventana",
    "tendencia_humedad_pct_h",
]


def _recortar(historial: deque[dict[str, str]], ahora: datetime) -> None:
    """descarta del historial las lecturas con mas de una hora.

    parametros:
        historial: lecturas acumuladas de un kit, en orden.
        ahora: instante de la lectura mas reciente.

    que hace:
        quita por la izquierda las filas fuera de la ventana de 60 minutos.

    retorna:
        nada. efecto secundario: modifica el historial recibido.
    """
    limite_s = HISTORIAL_MINUTOS * 60
    while (
        historial
        and (ahora - datetime.fromisoformat(historial[0]["timestamp"])).total_seconds() > limite_s
    ):
        historial.popleft()


def ejecutar(entrada: Path, salida: Path, cultivo: str, limite: int | None) -> int:
    """emite una prediccion cada 15 minutos usando los 60 minutos anteriores por kit.

    parametros:
        entrada: csv con las lecturas (columnas de dataset_suelo.csv).
        salida: csv donde se escriben las lecturas con su prediccion.
        cultivo: cultivo de la parcela.
        limite: numero maximo de predicciones, o none para todas.

    que hace:
        recorre el dataset acumulando el historial de cada kit y consulta el
        modelo cuando hay historial suficiente y paso el intervalo.

    retorna:
        la cantidad de predicciones escritas. efecto secundario: crea el csv.
    """
    salida.parent.mkdir(parents=True, exist_ok=True)
    historiales: defaultdict[str, deque[dict[str, str]]] = defaultdict(deque)
    ultima_prediccion: dict[str, datetime] = {}
    intervalo_s = INTERVALO_PREDICCION_MINUTOS * 60
    procesadas = 0
    with (
        entrada.open("r", encoding="utf-8-sig", newline="") as origen,
        salida.open("w", encoding="utf-8-sig", newline="") as destino,
    ):
        lector = csv.DictReader(origen)
        escritor = csv.DictWriter(destino, fieldnames=[*(lector.fieldnames or []), *EXTRAS])
        escritor.writeheader()
        for fila in lector:
            kit = fila.get("id_kit") or "KIT_SIN_ID"
            ahora = datetime.fromisoformat(fila["timestamp"])
            historiales[kit].append(fila)
            _recortar(historiales[kit], ahora)

            anterior = ultima_prediccion.get(kit)
            if anterior and (ahora - anterior).total_seconds() < intervalo_s:
                continue
            try:
                prediccion = predecir_riego(cultivo, list(historiales[kit]))
            except ValueError:
                continue

            escritor.writerow({**fila, "cultivo": cultivo, **prediccion})
            ultima_prediccion[kit] = ahora
            procesadas += 1
            if limite is not None and procesadas >= limite:
                break
    return procesadas


def main() -> None:
    """punto de entrada de la prediccion por lotes.

    parametros:
        ninguno (lee los argumentos de la linea de comandos).

    que hace:
        ejecuta las predicciones sobre el dataset e informa el resultado.

    retorna:
        nada.
    """
    parser = argparse.ArgumentParser(description="predice el riego sobre el dataset de suelo")
    parser.add_argument("--entrada", type=Path, default=ENTRADA_PREDETERMINADA)
    parser.add_argument("--salida", type=Path, default=SALIDA_PREDETERMINADA)
    parser.add_argument("--cultivo", choices=("palta", "vid", "citrico"), default="palta")
    parser.add_argument(
        "--limite", type=int, default=None, help="numero maximo de predicciones, no de lecturas"
    )
    args = parser.parse_args()
    total = ejecutar(args.entrada, args.salida, args.cultivo, args.limite)
    print(f"{total} ventanas temporales predichas")
    print(f"resultado: {args.salida.resolve()}")


if __name__ == "__main__":
    main()
