"""clima real para entrenar el modelo (open-meteo).

parametros:
    ninguno (la ubicacion y el ano de la descarga son constantes del modulo).

que hace:
    descarga un ano de et0 (evapotranspiracion de referencia) y temperatura diaria
    de un valle de arequipa y lo guarda en data/clima_arequipa.json. la et0 viene
    ya calculada con el metodo fao-56 penman-monteith. el archivo de cache se
    versiona y se copia a la imagen para que el fog entrene sin internet.

retorna:
    nada; define cargar, que entrega la lista de dias con et0 y temperatura.
"""

from __future__ import annotations

import json
import urllib.request
from pathlib import Path

# la joya, arequipa: valle real con riego por goteo
LAT, LON = -16.58, -71.92

ruta_cache = Path(__file__).resolve().parent.parent / "data" / "clima_arequipa.json"


def descargar(start: str = "2023-01-01", end: str = "2023-12-31") -> list[dict[str, float]]:
    """descarga el clima diario de open-meteo y actualiza la cache.

    parametros:
        start: fecha inicial en formato iso.
        end: fecha final en formato iso.

    que hace:
        pide et0 y temperatura media diaria, descarta los dias incompletos y
        escribe el resultado en la cache local.

    retorna:
        lista de dias con las claves et0 y temp. efecto secundario: requiere
        internet y sobrescribe data/clima_arequipa.json.
    """
    url = (
        "https://archive-api.open-meteo.com/v1/archive"
        f"?latitude={LAT}&longitude={LON}"
        f"&start_date={start}&end_date={end}"
        "&daily=et0_fao_evapotranspiration,temperature_2m_mean"
        "&timezone=America/Lima"
    )
    with urllib.request.urlopen(url, timeout=60) as respuesta:
        diario = json.load(respuesta)["daily"]

    dias = [
        {"et0": et0, "temp": temp}
        for et0, temp in zip(
            diario["et0_fao_evapotranspiration"], diario["temperature_2m_mean"], strict=True
        )
        if et0 is not None and temp is not None
    ]
    ruta_cache.parent.mkdir(parents=True, exist_ok=True)
    ruta_cache.write_text(json.dumps(dias), encoding="utf-8")
    return dias


def cargar() -> list[dict[str, float]]:
    """carga el clima diario para entrenar.

    parametros:
        ninguno.

    que hace:
        usa la cache local si existe; solo si falta la descarga una vez.

    retorna:
        lista de dias con las claves et0 y temp.
    """
    if ruta_cache.exists():
        return json.loads(ruta_cache.read_text(encoding="utf-8"))
    return descargar()
