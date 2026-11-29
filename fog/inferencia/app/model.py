"""modelo temporal de riego: cada inferencia usa una hora de historial.

parametros:
    ninguno (la ruta del .pkl se lee de MODEL_PATH).

que hace:
    el objetivo de entrenamiento sale de un balance hidrico fao-56 y el regresor es
    un random forest. el archivo .pkl vive en MODEL_PATH (volumen fog-data) y se
    recarga en caliente cuando fog-sync deja una version nueva. el
    entrenamiento del primer arranque no pisa un modelo que llegue mientras tanto.

retorna:
    nada; define preparar_historial, generar_datos, entrenar, get_modelo,
    importancia y predecir_riego.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.ensemble import RandomForestRegressor

from .clima import cargar as cargar_clima

registro = logging.getLogger(__name__)

cultivos: dict[str, dict[str, Any]] = {
    "palta": {"nombre": "palta", "id": 0, "umbral": 35, "kc": 0.90, "zr": 0.5},
    "vid": {"nombre": "vid", "id": 1, "umbral": 25, "kc": 0.70, "zr": 1.0},
    "citrico": {"nombre": "citrico", "id": 2, "umbral": 30, "kc": 0.65, "zr": 0.9},
}
SENSORES = (
    "VWC_20cm_%",
    "VWC_40cm_%",
    "T_soil_C",
    "SWT_20cm_cBar",
    "SWT_40cm_cBar",
    "temperatura_ambiente",
)
HISTORIAL_MINUTOS, MIN_LECTURAS, INTERVALO_PREDICCION_MINUTOS = 60, 10, 15
COBERTURA_MINIMA_MINUTOS = 48
features = [
    *(f"{s}_actual" for s in SENSORES),
    *(f"{s}_media" for s in SENSORES),
    *(f"{s}_std" for s in SENSORES),
    *(f"{s}_tendencia_h" for s in SENSORES),
    "hora_dia",
    "cultivo_id",
    "duracion_historial_min",
    "numero_lecturas",
]
TASA_GOTEO, EF_RIEGO, AGUA_DISP = 10.0, 0.9, 0.13
ARBOLES = 200
RUTA_PREDETERMINADA = Path(__file__).resolve().parent.parent / "models" / "riego_temporal_rf.pkl"

Historial = Sequence[Mapping[str, Any]]

_candado = threading.Lock()
_modelo: RandomForestRegressor | None = None
_marca_cargada: int | None = None


def ruta_modelo() -> Path:
    """da la ruta del archivo del modelo.

    parametros:
        ninguno (usa la variable de entorno MODEL_PATH).

    que hace:
        lee MODEL_PATH en cada llamada; si falta usa models/riego_temporal_rf.pkl.

    retorna:
        ruta del .pkl del modelo.
    """
    return Path(os.getenv("MODEL_PATH") or RUTA_PREDETERMINADA)


def _fecha(valor: datetime | str) -> datetime:
    """convierte un valor a datetime.

    parametros:
        valor: datetime o texto iso.

    que hace:
        deja pasar los datetime y convierte los textos con fromisoformat.

    retorna:
        el datetime equivalente.
    """
    return valor if isinstance(valor, datetime) else datetime.fromisoformat(str(valor))


def _tension(humedad: float) -> float:
    """estima la tension del suelo a partir de la humedad.

    parametros:
        humedad: humedad volumetrica en porcentaje.

    que hace:
        aplica la curva de retencion simplificada 100 * (1 - h / 100)^2.

    retorna:
        tension en centibares.
    """
    return 100 * (1 - humedad / 100) ** 2


def _minutos(
    humedad: float, hora: int, et0: float, temp: float, cultivo: Mapping[str, Any]
) -> float:
    """calcula los minutos de riego con el balance hidrico fao-56.

    parametros:
        humedad: humedad esperada del suelo en porcentaje.
        hora: hora del dia de la decision.
        et0: evapotranspiracion de referencia del dia en mm.
        temp: temperatura media del dia en grados.
        cultivo: parametros del cultivo (umbral, kc, zr).

    que hace:
        convierte el deficit bajo el umbral en lamina de agua, le suma la
        evapotranspiracion que queda del dia y lo traduce a minutos de goteo.

    retorna:
        minutos de riego; 0 si no hay deficit.
    """
    deficit = max(0.0, (cultivo["umbral"] - humedad) / 100 * (1000 * AGUA_DISP * cultivo["zr"]))
    if not deficit:
        return 0.0
    fraccion = 1.0 if hora <= 6 else 0.1 if hora >= 18 else (18 - hora) / 12
    etc = et0 * cultivo["kc"] * (1 + (temp - 18) / 50)
    return (deficit + etc * fraccion) / EF_RIEGO / TASA_GOTEO * 60


def preparar_historial(historial: Historial, cultivo: str) -> tuple[np.ndarray, dict[str, Any]]:
    """resume nivel, promedio, variabilidad y tendencia de la ultima hora.

    parametros:
        historial: lecturas con timestamp y las seis medidas del contrato.
        cultivo: nombre del cultivo (palta, vid o citrico).

    que hace:
        ordena por tiempo, recorta a los ultimos 60 minutos y calcula para cada
        sensor el valor actual, la media, la desviacion y la pendiente por hora.

    retorna:
        el vector de variables del modelo y un contexto con la ventana usada.
        lanza valueerror si hay menos de 10 lecturas o cubren menos de 48 minutos.
    """
    if len(historial) < MIN_LECTURAS:
        raise ValueError(f"se requieren al menos {MIN_LECTURAS} lecturas")
    filas = sorted(historial, key=lambda f: _fecha(f["timestamp"]))
    fin = _fecha(filas[-1]["timestamp"])
    filas = [
        f for f in filas if _fecha(f["timestamp"]) >= fin - timedelta(minutes=HISTORIAL_MINUTOS)
    ]
    inicio = _fecha(filas[0]["timestamp"])
    t = np.array([(_fecha(f["timestamp"]) - inicio).total_seconds() / 60 for f in filas])
    if len(filas) < MIN_LECTURAS or float(t[-1]) < COBERTURA_MINIMA_MINUTOS:
        raise ValueError("el historial debe tener 10 lecturas y cubrir al menos 48 minutos")
    actual, media, std, tendencia = [], [], [], []
    for sensor in SENSORES:
        v = np.array([float(f[sensor]) for f in filas])
        actual.append(float(v[-1]))
        media.append(float(v.mean()))
        std.append(float(v.std()))
        tendencia.append(float(np.polyfit(t, v, 1)[0] * 60))
    info = cultivos.get(cultivo, cultivos["palta"])
    x = np.array(
        [
            *actual,
            *media,
            *std,
            *tendencia,
            fin.hour + fin.minute / 60,
            info["id"],
            float(t[-1]),
            len(filas),
        ]
    )
    contexto = {
        "inicio": inicio,
        "fin": fin,
        "lecturas": len(filas),
        "humedad": actual[0],
        "tendencia": tendencia[0],
    }
    return x, contexto


def generar_datos(n: int = 4000) -> tuple[np.ndarray, np.ndarray]:
    """genera secuencias sinteticas para entrenar.

    parametros:
        n: numero de secuencias de una hora a generar.

    que hace:
        simula una hora de lecturas cada 5 minutos con clima real de arequipa;
        el objetivo considera la humedad que habra dentro de una hora.

    retorna:
        matriz de variables x y vector objetivo y (minutos de riego).
    """
    rng, clima = np.random.default_rng(42), cargar_clima()
    X, y, base = [], [], datetime(2025, 1, 1)
    for i in range(n):
        nombre = list(cultivos)[rng.integers(3)]
        cultivo, dia = cultivos[nombre], clima[rng.integers(len(clima))]
        hora, humedad = int(rng.integers(24)), rng.uniform(10, 70)
        dh, temp, dt = rng.uniform(-4, 2), dia["temp"] + rng.normal(0, 2), rng.uniform(-1.5, 1.5)
        fin, historial = base + timedelta(days=i % 365, hours=hora), []
        for atras in range(60, -1, -5):
            f, h = -atras / 60, humedad + dh * (-atras / 60)
            ta = temp + dt * f + rng.normal(0, 0.25)
            historial.append(
                {
                    "timestamp": fin - timedelta(minutes=atras),
                    "VWC_20cm_%": np.clip(h + rng.normal(0, 0.7), 5, 80),
                    "VWC_40cm_%": np.clip(h + 5 + dh * 0.35 * f + rng.normal(0, 0.5), 5, 80),
                    "T_soil_C": ta - 1.5 + rng.normal(0, 0.2),
                    "SWT_20cm_cBar": np.clip(_tension(h) + rng.normal(0, 1.5), 0, 95),
                    "SWT_40cm_cBar": np.clip(_tension(h + 5) + rng.normal(0, 1), 0, 95),
                    "temperatura_ambiente": ta,
                }
            )
        X.append(preparar_historial(historial, nombre)[0])
        futura = np.clip(humedad + dh, 5, 80)
        y.append(max(0.0, _minutos(futura, hora, dia["et0"], temp, cultivo) + rng.normal(0, 0.7)))
    return np.array(X), np.array(y)


def _guardar(modelo: RandomForestRegressor, ruta: Path) -> None:
    """guarda el modelo en disco con reemplazo atomico.

    parametros:
        modelo: random forest ya entrenado.
        ruta: destino del archivo .pkl.

    que hace:
        escribe a un temporal en la misma carpeta y lo renombra, para que
        nadie lea un archivo a medio escribir.

    retorna:
        nada. efecto secundario: crea o reemplaza el archivo del modelo.
    """
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(f"{ruta.name}.{os.getpid()}.tmp")
    joblib.dump(modelo, temporal)
    os.replace(temporal, ruta)


def _ajustar(
    X: np.ndarray | None = None, y: np.ndarray | None = None, arboles: int = ARBOLES
) -> RandomForestRegressor:
    """ajusta el random forest sin escribir nada en disco.

    parametros:
        X: matriz de variables; si falta se generan datos sinteticos.
        y: vector objetivo; si falta se generan datos sinteticos.
        arboles: numero de arboles del bosque.

    que hace:
        entrena el regresor con semilla fija.

    retorna:
        el modelo entrenado, todavia solo en memoria.
    """
    X, y = generar_datos() if X is None or y is None else (X, y)
    modelo = RandomForestRegressor(n_estimators=arboles, random_state=42, n_jobs=-1)
    modelo.fit(X, y)
    return modelo


def entrenar(
    X: np.ndarray | None = None, y: np.ndarray | None = None, arboles: int = ARBOLES
) -> RandomForestRegressor:
    """entrena el random forest y lo guarda en MODEL_PATH.

    parametros:
        X: matriz de variables; si falta se generan datos sinteticos.
        y: vector objetivo; si falta se generan datos sinteticos.
        arboles: numero de arboles del bosque.

    que hace:
        ajusta el regresor con semilla fija y escribe el .pkl.

    retorna:
        el modelo entrenado. efecto secundario: sobrescribe el archivo del modelo.
    """
    modelo = _ajustar(X, y, arboles)
    _guardar(modelo, ruta_modelo())
    return modelo


def _marca(ruta: Path) -> int | None:
    """lee la marca de modificacion del archivo del modelo.

    parametros:
        ruta: archivo del modelo.

    que hace:
        consulta el mtime en nanosegundos.

    retorna:
        el mtime, o none si el archivo no existe.
    """
    try:
        return ruta.stat().st_mtime_ns
    except FileNotFoundError:
        return None


def _cargar(ruta: Path) -> RandomForestRegressor | None:
    """carga un modelo del disco y verifica que sea compatible.

    parametros:
        ruta: archivo .pkl a cargar.

    que hace:
        deserializa con joblib y comprueba que espere las mismas variables.

    retorna:
        el modelo, o none si el archivo esta danado o es incompatible.
    """
    try:
        candidato = joblib.load(ruta)
    except Exception:
        registro.exception("no se pudo cargar el modelo de %s", ruta)
        return None
    if getattr(candidato, "n_features_in_", None) != len(features):
        registro.warning("el modelo de %s no tiene las variables esperadas", ruta)
        return None
    return candidato


def _entrenar_si_falta(ruta: Path) -> tuple[RandomForestRegressor, int | None]:
    """entrena el modelo del primer arranque sin pisar uno que llegue mientras tanto.

    parametros:
        ruta: archivo del modelo (MODEL_PATH).

    que hace:
        entrena en memoria y, antes de escribir, vuelve a mirar el disco: si
        durante el entrenamiento fog-sync dejo un modelo valido descargado de
        la nube se usa ese y no se sobrescribe; si no, guarda el entrenado.

    retorna:
        tupla (modelo vigente, mtime del archivo). efecto secundario: puede
        escribir el .pkl.
    """
    entrenado = _ajustar()
    marca = _marca(ruta)
    descargado = _cargar(ruta) if marca is not None else None
    if descargado is not None:
        registro.info("se conserva el modelo que llego a %s durante el entrenamiento", ruta)
        return descargado, marca
    _guardar(entrenado, ruta)
    return entrenado, _marca(ruta)


def get_modelo() -> RandomForestRegressor:
    """entrega el modelo vigente, recargandolo si cambio en disco.

    parametros:
        ninguno (usa MODEL_PATH).

    que hace:
        compara el mtime del archivo con el del modelo en memoria; si cambio lo
        recarga. si el archivo nuevo es invalido conserva el modelo anterior, y
        si no hay ninguno utilizable entrena uno (sin pisar un modelo que
        fog-sync haya descargado mientras se entrenaba).

    retorna:
        el random forest listo para predecir. efecto secundario: puede entrenar
        y escribir el .pkl en el primer arranque.
    """
    global _modelo, _marca_cargada
    with _candado:
        ruta = ruta_modelo()
        marca = _marca(ruta)
        if _modelo is not None and (marca is None or marca == _marca_cargada):
            return _modelo
        candidato = _cargar(ruta) if marca is not None else None
        if candidato is not None:
            registro.info("modelo cargado desde %s", ruta)
            _modelo, _marca_cargada = candidato, marca
        elif _modelo is not None:
            # archivo nuevo invalido: se sigue con el modelo anterior
            _marca_cargada = marca
        else:
            registro.info("entrenando el modelo porque no hay uno utilizable en %s", ruta)
            _modelo, _marca_cargada = _entrenar_si_falta(ruta)
        return _modelo


def importancia() -> dict[str, float]:
    """da el peso de cada variable en el modelo.

    parametros:
        ninguno.

    que hace:
        empareja los nombres de las variables con su importancia en el bosque.

    retorna:
        diccionario variable -> importancia redondeada a 3 decimales.
    """
    pesos = get_modelo().feature_importances_
    return {f: round(float(p), 3) for f, p in zip(features, pesos, strict=True)}


def predecir_riego(cultivo: str, historial: Historial) -> dict[str, Any]:
    """predice los minutos de riego con una ventana temporal.

    parametros:
        cultivo: nombre del cultivo de la parcela.
        historial: lecturas de la ultima hora del kit, nunca un registro aislado.

    que hace:
        resume el historial, consulta el bosque y estima la confianza con la
        dispersion entre arboles. predicciones menores a 2 minutos se toman como 0.

    retorna:
        diccionario con minutos_riego, momento_optimo, umbral, mensaje, confianza
        y los datos de la ventana usada. lanza valueerror si falta historial.
    """
    x, contexto = preparar_historial(historial, cultivo)
    modelo, matriz = get_modelo(), x.reshape(1, -1)
    pred = float(modelo.predict(matriz)[0])
    minutos = int(round(pred)) if pred >= 2 else 0
    arboles = np.array([a.predict(matriz)[0] for a in modelo.estimators_])
    confianza = round(float(np.clip(1 - arboles.std() / max(abs(arboles.mean()), 2), 0, 1)), 2)
    tendencia = contexto["tendencia"]
    mensaje = f"regar {minutos} min" if minutos else "no regar"
    mensaje += f"; humedad cambia {tendencia:+.2f}%/h en la ultima hora"
    info = cultivos.get(cultivo, cultivos["palta"])
    return {
        "minutos_riego": minutos,
        "momento_optimo": contexto["fin"].isoformat(timespec="minutes") if minutos else None,
        "umbral_objetivo_pct": float(info["umbral"]),
        "mensaje": mensaje,
        "confianza": confianza if minutos else None,
        "ventana_inicio": contexto["inicio"].isoformat(timespec="minutes"),
        "ventana_fin": contexto["fin"].isoformat(timespec="minutes"),
        "lecturas_ventana": contexto["lecturas"],
        "tendencia_humedad_pct_h": round(tendencia, 3),
    }
