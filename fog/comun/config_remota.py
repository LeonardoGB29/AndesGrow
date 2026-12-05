"""configuracion que la nube le fija al fog (control plane -> data plane).

parametros:
    ninguno.

que hace:
    es el unico punto de contacto entre los dos planos del fog. fog-control
    recibe la configuracion deseada de la nube, la valida y la guarda en la tabla
    ajustes de sqlite; fog-inferencia y fog-sync la leen en cada vuelta y la
    aplican en caliente. asi el data plane nunca espera a la red: si fog-control
    o la nube caen, siguen con la ultima configuracion guardada (o con las
    variables de entorno si nunca llego ninguna).

retorna:
    nada; define configremota, validar, guardar y leer.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

from .almacen import Almacen

AJUSTE_VERSION = "config_version"
AJUSTE_CONFIG = "config_deseada"
CULTIVOS = ("palta", "vid", "citrico")
CAMPOS = frozenset({"cultivo", "cultivos_kit", "ventana_s"})
VENTANA_MIN_S, VENTANA_MAX_S = 10, 3600
PATRON_KIT = re.compile(r"^KIT_[0-9]{3}$")


@dataclass(frozen=True)
class ConfigRemota:
    """configuracion deseada vigente.

    parametros:
        version: version que le asigno la nube; sube con cada cambio.
        cultivo: cultivo por defecto, o none para conservar el de las variables de entorno.
        cultivos_kit: cultivo por kit, o none para conservar el de las variables de entorno.
        ventana_s: segundos por ventana de agregacion, o none para conservar la del entorno.

    que hace:
        agrupa los valores que la nube puede cambiar sin reiniciar el fog.

    retorna:
        la configuracion inmutable.
    """

    version: int
    cultivo: str | None = None
    cultivos_kit: dict[str, str] | None = None
    ventana_s: int | None = None


def validar(config: object) -> dict[str, Any] | None:
    """comprueba una configuracion recibida de la nube.

    parametros:
        config: objeto json recibido (sin el campo version).

    que hace:
        aplica los mismos rangos que la lambda control; el fog no confia en lo
        que recibe aunque la nube ya lo haya validado.

    retorna:
        la configuracion con solo los campos conocidos, o none si algo no cumple.
    """
    if not isinstance(config, dict) or not config or set(config) - CAMPOS:
        return None
    limpia: dict[str, Any] = {}
    if "cultivo" in config:
        if config["cultivo"] not in CULTIVOS:
            return None
        limpia["cultivo"] = config["cultivo"]
    if "cultivos_kit" in config:
        por_kit = config["cultivos_kit"]
        if not isinstance(por_kit, dict) or not all(
            isinstance(kit, str) and PATRON_KIT.fullmatch(kit) and cultivo in CULTIVOS
            for kit, cultivo in por_kit.items()
        ):
            return None
        limpia["cultivos_kit"] = dict(por_kit)
    if "ventana_s" in config:
        ventana = config["ventana_s"]
        if (
            isinstance(ventana, bool)
            or not isinstance(ventana, int)
            or not VENTANA_MIN_S <= ventana <= VENTANA_MAX_S
        ):
            return None
        limpia["ventana_s"] = ventana
    return limpia


def guardar(almacen: Almacen, version: int, config: dict[str, Any]) -> None:
    """guarda la configuracion deseada y su version.

    parametros:
        almacen: base sqlite compartida.
        version: version de la nube.
        config: configuracion ya validada.

    que hace:
        escribe las dos claves en una sola transaccion, para que un lector nunca
        vea la version nueva con la configuracion vieja.

    retorna:
        nada. efecto secundario: escribe en la tabla ajustes.
    """
    with almacen.transaccion():
        almacen.fijar_ajuste(AJUSTE_CONFIG, json.dumps(config, sort_keys=True))
        almacen.fijar_ajuste(AJUSTE_VERSION, str(version))


def version_guardada(almacen: Almacen) -> int:
    """lee la version de configuracion que ya aplico este fog.

    parametros:
        almacen: base sqlite compartida.

    que hace:
        consulta el ajuste config_version.

    retorna:
        la version guardada, o 0 si la nube nunca fijo una configuracion.
    """
    texto = almacen.ajuste(AJUSTE_VERSION)
    return int(texto) if texto and texto.isdecimal() else 0


def leer(almacen: Almacen) -> ConfigRemota | None:
    """lee la configuracion deseada guardada.

    parametros:
        almacen: base sqlite compartida.

    que hace:
        decodifica el ajuste config_deseada; un valor ilegible se ignora.

    retorna:
        la configuracion, o none si la nube nunca fijo una.
    """
    version = version_guardada(almacen)
    texto = almacen.ajuste(AJUSTE_CONFIG)
    if version == 0 or texto is None:
        return None
    try:
        config = validar(json.loads(texto))
    except ValueError:
        return None
    if config is None:
        return None
    return ConfigRemota(
        version=version,
        cultivo=config.get("cultivo"),
        cultivos_kit=config.get("cultivos_kit"),
        ventana_s=config.get("ventana_s"),
    )
