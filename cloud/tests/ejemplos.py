"""datos de ejemplo del contrato para las pruebas de las lambdas.

que hace:
    arma lotes, kits y lecturas validos a partir de los ejemplos de
    docs/contrato.md y decodifica las respuestas de los handlers.
"""

from __future__ import annotations

import json
from typing import Any


def kit_ejemplo(id_kit: str = "KIT_001", **cambios: Any) -> dict[str, Any]:
    """arma el resumen de un kit para un lote de prueba.

    parametros:
        id_kit: identificador del kit.
        cambios: campos a reemplazar sobre el ejemplo del contrato.

    que hace:
        parte del kit del contrato (riego de 12 minutos, estado bajo, en linea).

    retorna:
        dict del kit.
    """
    kit = {
        "id_kit": id_kit,
        "n_lecturas": 6,
        "hum20_prom": 31.1,
        "hum40_prom": 38.0,
        "tension20_prom": 41.7,
        "temp_prom": 21.3,
        "accion": "regar",
        "minutos": 12,
        "estado_hidrico": "bajo",
        "online": True,
    }
    return {**kit, **cambios}


def kit_caido(id_kit: str = "KIT_002") -> dict[str, Any]:
    """arma el resumen de un kit caido.

    parametros:
        id_kit: identificador del kit.

    que hace:
        deja las medidas en null, cero lecturas y online en falso.

    retorna:
        dict del kit.
    """
    sin_medidas = dict.fromkeys(("hum20_prom", "hum40_prom", "tension20_prom", "temp_prom"))
    return kit_ejemplo(
        id_kit, n_lecturas=0, accion="revisar", minutos=0, estado_hidrico="revisar", online=False, **sin_medidas
    )


def lote_ejemplo(contador: int = 123, kits: list[dict[str, Any]] | None = None, **cambios: Any) -> dict[str, Any]:
    """arma un lote de prueba.

    parametros:
        contador: numero correlativo del lote.
        kits: kits del lote; por defecto un solo kit del contrato.
        cambios: campos a reemplazar sobre el ejemplo del contrato.

    que hace:
        parte del lote de la seccion 6.1 del contrato.

    retorna:
        dict del lote.
    """
    lote = {
        "lote_id": f"pi-01-{contador:06d}",
        "fog_id": "pi-01",
        "ventana_s": 60,
        "creado": "2026-12-01T10:16:00",
        "kits": kits if kits is not None else [kit_ejemplo()],
        "bytes_crudos_equivalentes": 5820,
    }
    return {**lote, **cambios}


def lectura_ejemplo(**cambios: Any) -> dict[str, Any]:
    """arma una lectura de prueba.

    parametros:
        cambios: campos a reemplazar sobre el ejemplo del contrato.

    que hace:
        parte de la lectura de la seccion 3 del contrato.

    retorna:
        dict de la lectura.
    """
    lectura = {
        "id_kit": "KIT_001",
        "seq": 1532,
        "ts_envio_ms": 1764370000123,
        "timestamp": "2026-12-01T10:15:00",
        "VWC_20cm_%": 31.4,
        "VWC_40cm_%": 38.2,
        "T_soil_C": 18.2,
        "SWT_20cm_cBar": 42.0,
        "SWT_40cm_cBar": 30.1,
        "temperatura_ambiente": 21.5,
        "modo": "real",
    }
    return {**lectura, **cambios}


def cuerpo_de(respuesta: dict[str, Any]) -> dict[str, Any]:
    """decodifica el cuerpo json de una respuesta de handler.

    parametros:
        respuesta: respuesta http devuelta por un handler.

    que hace:
        parsea el campo body.

    retorna:
        dict con el cuerpo.
    """
    return json.loads(respuesta["body"])
