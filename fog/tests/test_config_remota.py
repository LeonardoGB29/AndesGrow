"""pruebas de la configuracion remota (puente del control plane al data plane).

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    comprueba la validacion de lo que llega de la nube, el guardado atomico y la
    lectura tolerante a datos danados.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

from typing import Any

import pytest

from comun import config_remota
from comun.almacen import Almacen


@pytest.mark.parametrize(
    "config",
    [
        {"cultivo": "vid"},
        {"ventana_s": 10},
        {"ventana_s": 3600},
        {"cultivos_kit": {}},
        {"cultivos_kit": {"KIT_002": "citrico"}, "cultivo": "palta", "ventana_s": 30},
    ],
)
def test_validar_acepta_lo_permitido(config: dict[str, Any]) -> None:
    """una configuracion dentro de los rangos se acepta tal cual.

    parametros:
        config: configuracion valida.

    que hace:
        la valida.

    retorna:
        nada; falla si se rechaza o se altera.
    """
    assert config_remota.validar(config) == config


@pytest.mark.parametrize(
    "config",
    [
        None,
        [],
        {},
        {"cultivo": "maiz"},
        {"cultivo": None},
        {"ventana_s": 9},
        {"ventana_s": 3601},
        {"ventana_s": 60.0},
        {"ventana_s": True},
        {"ventana_s": "60"},
        {"cultivos_kit": ["KIT_001"]},
        {"cultivos_kit": {"KIT_1": "vid"}},
        {"cultivos_kit": {"KIT_001": "maiz"}},
        {"cultivo": "vid", "umbral": 30},
    ],
)
def test_validar_rechaza_lo_demas(config: object) -> None:
    """lo que no cumple el contrato se rechaza completo.

    parametros:
        config: configuracion invalida.

    que hace:
        la valida.

    retorna:
        nada; falla si se acepta.
    """
    assert config_remota.validar(config) is None


def test_sin_configuracion_remota_no_hay_nada(almacen: Almacen) -> None:
    """un fog al que la nube nunca le fijo nada lee none y version 0.

    parametros:
        almacen: base sqlite temporal.

    que hace:
        lee sin haber guardado.

    retorna:
        nada; falla si aparece una configuracion.
    """
    assert config_remota.leer(almacen) is None
    assert config_remota.version_guardada(almacen) == 0


def test_guardar_y_leer(almacen: Almacen) -> None:
    """lo guardado se lee igual, con su version.

    parametros:
        almacen: base sqlite temporal.

    que hace:
        guarda una configuracion completa y luego una parcial.

    retorna:
        nada; falla si la lectura no coincide.
    """
    config_remota.guardar(
        almacen, 3, {"cultivo": "vid", "cultivos_kit": {"KIT_002": "palta"}, "ventana_s": 30}
    )
    assert config_remota.leer(almacen) == config_remota.ConfigRemota(
        version=3, cultivo="vid", cultivos_kit={"KIT_002": "palta"}, ventana_s=30
    )

    config_remota.guardar(almacen, 4, {"ventana_s": 120})
    assert config_remota.leer(almacen) == config_remota.ConfigRemota(version=4, ventana_s=120)
    assert config_remota.version_guardada(almacen) == 4


@pytest.mark.parametrize("texto", ["no es json", "[1]", '{"cultivo": "maiz"}'])
def test_configuracion_danada_se_ignora(almacen: Almacen, texto: str) -> None:
    """un ajuste ilegible o fuera de contrato no rompe al data plane.

    parametros:
        almacen: base sqlite temporal.
        texto: contenido danado del ajuste.

    que hace:
        escribe el ajuste a mano y lo lee.

    retorna:
        nada; falla si se lanza una excepcion o se devuelve algo.
    """
    almacen.fijar_ajuste(config_remota.AJUSTE_VERSION, "5")
    almacen.fijar_ajuste(config_remota.AJUSTE_CONFIG, texto)

    assert config_remota.leer(almacen) is None
