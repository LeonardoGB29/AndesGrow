"""utilidades de tiempo del fog: milisegundos unix y hora local de lima.

parametros:
    ninguno.

que hace:
    ofrece el reloj en milisegundos unix y la hora local de lima sin zona, que
    es el formato de timestamp y creado del contrato.

retorna:
    nada; define ahora_ms, hora_lima e iso_lima.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

# lima no tiene horario de verano: siempre utc-5, asi no hace falta tzdata en la imagen
ZONA_LIMA = timezone(timedelta(hours=-5))


def ahora_ms() -> int:
    """da el instante actual en milisegundos unix.

    parametros:
        ninguno.

    que hace:
        lee el reloj del sistema.

    retorna:
        milisegundos desde la epoca unix (utc).
    """
    return int(time.time() * 1000)


def hora_lima(ms: int | None = None) -> datetime:
    """convierte un instante a hora local de lima sin zona.

    parametros:
        ms: milisegundos unix; si es none usa el instante actual.

    que hace:
        aplica el desfase fijo utc-5 y descarta la zona, como pide el contrato.

    retorna:
        datetime sin zona, truncado a segundos.
    """
    instante = ahora_ms() if ms is None else ms
    local = datetime.fromtimestamp(instante / 1000, tz=ZONA_LIMA)
    return local.replace(tzinfo=None, microsecond=0)


def iso_lima(ms: int | None = None) -> str:
    """formatea un instante como texto iso en hora de lima.

    parametros:
        ms: milisegundos unix; si es none usa el instante actual.

    que hace:
        usa hora_lima y la serializa con segundos.

    retorna:
        texto como 2026-12-01T10:15:00.
    """
    return hora_lima(ms).isoformat(timespec="seconds")
