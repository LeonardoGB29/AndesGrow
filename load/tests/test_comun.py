"""tests de las utilidades compartidas.

parametros:
    ninguno (modulo de tests de pytest).

que hace:
    verifica el calculo de percentiles y el reemplazo de filas en los csv.

retorna:
    nada.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from comun import leer_csv, percentil, reemplazar_filas


def test_percentil_en_casos_conocidos() -> None:
    """comprueba percentiles calculados a mano.

    parametros:
        ninguno.

    que hace:
        revisa extremos, mediana con interpolacion, una sola muestra y lista vacia.

    retorna:
        nada.
    """
    assert percentil([1, 2, 3, 4], 50) == pytest.approx(2.5)
    assert percentil([4, 1, 3, 2], 0) == 1
    assert percentil([4, 1, 3, 2], 100) == 4
    assert percentil([7.0], 95) == 7.0
    assert percentil([], 50) == 0.0


@pytest.mark.parametrize("p", [50, 95, 99])
def test_percentil_coincide_con_numpy(p: int) -> None:
    """compara el percentil propio con el de numpy.

    parametros:
        p: percentil a comparar.

    que hace:
        genera 500 muestras con semilla fija y compara los dos resultados.

    retorna:
        nada.
    """
    muestras = np.random.default_rng(1).exponential(80, 500).tolist()
    assert percentil(muestras, p) == pytest.approx(float(np.percentile(muestras, p)))


def test_reemplazar_filas_conserva_otros_modos(tmp_path: Path) -> None:
    """comprueba que repetir una medicion no duplica ni borra otras.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        guarda fog y nube, vuelve a guardar fog y espera una fila por modo con
        el valor nuevo de fog.

    retorna:
        nada.
    """
    ruta = tmp_path / "medidas.csv"
    columnas = ["modo", "valor"]
    reemplazar_filas(ruta, columnas, [{"modo": "fog", "valor": 1}], ["modo"])
    reemplazar_filas(ruta, columnas, [{"modo": "nube", "valor": 2}], ["modo"])
    reemplazar_filas(ruta, columnas, [{"modo": "fog", "valor": 3}], ["modo"])
    assert leer_csv(ruta) == [{"modo": "nube", "valor": "2"}, {"modo": "fog", "valor": "3"}]
