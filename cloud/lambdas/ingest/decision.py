"""decision de riego en la nube para el experimento e1.

que hace:
    replica en python puro el balance hidrico fao-56 del fog (funciones
    _minutos y _estado_riego de fog/inferencia/app) para responder POST /decidir
    sin cargar scikit-learn. sirve para medir latencia, no para regar en produccion.
"""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

# mismos parametros de cultivo y de riego que usa el modelo del fog
CULTIVOS: dict[str, dict[str, float]] = {
    "palta": {"umbral": 35, "kc": 0.90, "zr": 0.5},
    "vid": {"umbral": 25, "kc": 0.70, "zr": 1.0},
    "citrico": {"umbral": 30, "kc": 0.65, "zr": 0.9},
}
CULTIVO_POR_DEFECTO = "palta"
ET0_POR_DEFECTO = 5.2
TASA_GOTEO = 10.0
EFICIENCIA_RIEGO = 0.9
AGUA_DISPONIBLE = 0.13
MINUTOS_MINIMOS = 2


def minutos_riego(humedad: float, hora: int, et0: float, temperatura: float, cultivo: dict[str, float]) -> float:
    """calcula los minutos de riego con el balance hidrico fao-56.

    parametros:
        humedad: humedad volumetrica a 20 cm en porcentaje.
        hora: hora local del dia (0 a 23).
        et0: evapotranspiracion de referencia en mm por dia.
        temperatura: temperatura ambiente en grados celsius.
        cultivo: parametros del cultivo (umbral, kc y zr).

    que hace:
        convierte el deficit de humedad respecto al umbral en lamina de agua,
        suma la evapotranspiracion del cultivo que falta en el dia y lo traduce
        a minutos segun la tasa del gotero y la eficiencia de riego.

    retorna:
        minutos de riego como decimal; 0 si no hay deficit.
    """
    deficit = max(0.0, (cultivo["umbral"] - humedad) / 100 * (1000 * AGUA_DISPONIBLE * cultivo["zr"]))
    if not deficit:
        return 0.0
    fraccion = 1.0 if hora <= 6 else 0.1 if hora >= 18 else (18 - hora) / 12
    etc = et0 * cultivo["kc"] * (1 + (temperatura - 18) / 50)
    return (deficit + etc * fraccion) / EFICIENCIA_RIEGO / TASA_GOTEO * 60


def estado_riego(humedad: float, umbral: float, minutos: int) -> tuple[str, str]:
    """traduce los minutos de riego a estado hidrico y accion.

    parametros:
        humedad: humedad volumetrica a 20 cm en porcentaje.
        umbral: humedad objetivo del cultivo en porcentaje.
        minutos: minutos de riego recomendados.

    que hace:
        aplica la tabla de la seccion 4 del contrato: los minutos mandan y la
        severidad se gradua alrededor del umbral.

    retorna:
        tupla (estado_hidrico, accion).
    """
    if minutos > 0:
        if humedad < umbral - 10:
            return "critico", "regar"
        return "bajo", "regar"
    if humedad < umbral + 8:
        return "vigilancia", "vigilar"
    return "optimo", "no_regar"


def parametros_entorno() -> tuple[dict[str, float], float]:
    """lee el cultivo y la evapotranspiracion configurados.

    parametros:
        ninguno (usa las variables de entorno CULTIVO y ET0_MM_DIA).

    que hace:
        toma el cultivo indicado, o palta si no existe, y la et0 diaria.

    retorna:
        tupla (parametros del cultivo, et0 en mm por dia).
    """
    cultivo = CULTIVOS.get(os.environ.get("CULTIVO", CULTIVO_POR_DEFECTO), CULTIVOS[CULTIVO_POR_DEFECTO])
    return cultivo, float(os.environ.get("ET0_MM_DIA", ET0_POR_DEFECTO))


def decidir(lectura: dict[str, Any], ts_decision_ms: int) -> dict[str, Any]:
    """arma la orden de riego para una lectura.

    parametros:
        lectura: lectura validada de la seccion 3 del contrato.
        ts_decision_ms: instante de la decision en milisegundos de epoca unix.

    que hace:
        calcula los minutos con el balance hidrico, descarta riegos menores a
        2 minutos igual que el fog y deriva estado y accion.

    retorna:
        orden con los campos de la seccion 4 del contrato.
    """
    cultivo, et0 = parametros_entorno()
    humedad = lectura["VWC_20cm_%"]
    hora = datetime.fromisoformat(lectura["timestamp"]).hour
    estimado = minutos_riego(humedad, hora, et0, lectura["temperatura_ambiente"], cultivo)
    minutos = round(estimado) if estimado >= MINUTOS_MINIMOS else 0
    estado, accion = estado_riego(humedad, cultivo["umbral"], minutos)
    return {
        "id_kit": lectura["id_kit"],
        "accion": accion,
        "minutos": minutos,
        "estado_hidrico": estado,
        "seq_ref": lectura["seq"],
        "ts_decision_ms": ts_decision_ms,
    }
