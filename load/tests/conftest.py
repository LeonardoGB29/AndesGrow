"""fixtures compartidas por los tests de load/.

parametros:
    ninguno (pytest descubre las fixtures por nombre).

que hace:
    carga una sola vez las series de los tres kits y levanta el servidor de
    prueba local para los tests del simulador.

retorna:
    nada; pytest inyecta las fixtures en los tests que las piden.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from servidor_mock import ServidorMock, detener_mock, iniciar_mock
from simulador import Series, cargar_series

API_KEY_PRUEBA = "clave-de-prueba"


@pytest.fixture(scope="session")
def series() -> Series:
    """entrega las filas del dataset de los tres kits.

    parametros:
        ninguno.

    que hace:
        lee data/dataset_suelo.csv y deriva KIT_002 y KIT_003 una vez por sesion.

    retorna:
        diccionario id_kit a lista de filas.
    """
    return cargar_series()


@pytest.fixture
def mock() -> Iterator[tuple[ServidorMock, str]]:
    """levanta el servidor de prueba mientras dura un test.

    parametros:
        ninguno.

    que hace:
        inicia el servidor en un puerto libre con una clave conocida y lo
        detiene al terminar el test.

    retorna:
        tupla (servidor, url base). efecto secundario: abre un puerto local.
    """
    servidor, url = iniciar_mock(API_KEY_PRUEBA)
    yield servidor, url
    detener_mock(servidor)
