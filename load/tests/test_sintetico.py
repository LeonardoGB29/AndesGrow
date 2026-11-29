"""tests de la generacion de series sinteticas.

parametros:
    ninguno (modulo de tests de pytest).

que hace:
    verifica la derivacion de KIT_002 y KIT_003 y la expansion de un csv real.

retorna:
    nada.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd

from sintetico import (
    COLUMNAS_NUMERICAS,
    COLUMNAS_REALES,
    COLUMNAS_SALIDA,
    RANGOS,
    cargar_dataset,
    expandir_serie,
    leer_csv_real,
    main,
    series_por_kit,
)


def test_series_por_kit_deriva_tres_kits_distintos() -> None:
    """comprueba las series derivadas desde el dataset real.

    parametros:
        ninguno.

    que hace:
        revisa que hay tres kits con las mismas filas y columnas, que KIT_001
        no cambia, que los derivados respetan los rangos del contrato y que
        KIT_002 es mas seco y KIT_003 mas humedo que el real.

    retorna:
        nada.
    """
    real = cargar_dataset()
    series = series_por_kit(real)
    assert list(series) == ["KIT_001", "KIT_002", "KIT_003"]
    pd.testing.assert_frame_equal(series["KIT_001"], real)
    for id_kit, df in series.items():
        assert list(df.columns) == COLUMNAS_SALIDA
        assert len(df) == len(real)
        assert (df["id_kit"] == id_kit).all()
        for columna, (minimo, maximo) in RANGOS.items():
            assert df[columna].between(minimo, maximo).all()
    humedad = {id_kit: df["VWC_20cm_%"].mean() for id_kit, df in series.items()}
    assert humedad["KIT_002"] < humedad["KIT_001"] < humedad["KIT_003"]


def test_series_por_kit_es_reproducible() -> None:
    """comprueba que la misma semilla da las mismas series.

    parametros:
        ninguno.

    que hace:
        deriva dos veces con la semilla por defecto y compara KIT_002.

    retorna:
        nada.
    """
    real = cargar_dataset()
    primera = series_por_kit(real)["KIT_002"]
    segunda = series_por_kit(real)["KIT_002"]
    pd.testing.assert_frame_equal(primera, segunda)


def test_expandir_cubre_los_dias_pedidos(tmp_path: Path) -> None:
    """comprueba la expansion de un csv real corto a dos dias.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        guarda seis horas reales sin temperatura ambiente, las expande a dos
        dias por minuto y revisa cantidad de filas, ausencia de huecos y que
        el tramo real se conserva.

    retorna:
        nada.
    """
    fin = datetime(2026, 6, 20, 12, 0)
    real = cargar_dataset()
    tramo = real[(real["timestamp"] > "2026-06-20 06:00") & (real["timestamp"] <= fin)]
    ruta = tmp_path / "real.csv"
    tramo[["timestamp", *COLUMNAS_REALES]].to_csv(ruta, index=False)
    expandido = expandir_serie(leer_csv_real(ruta, fin), 2, fin)
    assert len(expandido) == 2 * 24 * 60 + 1
    assert list(expandido.columns) == COLUMNAS_SALIDA
    assert not expandido[COLUMNAS_NUMERICAS].isna().any().any()
    assert expandido["timestamp"].iloc[-1] == pd.Timestamp(fin)
    assert expandido["VWC_20cm_%"].iloc[-1] == tramo["VWC_20cm_%"].iloc[-1]


def test_main_derivar_escribe_los_tres_kits(tmp_path: Path) -> None:
    """comprueba el subcomando derivar de la linea de comandos.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        deriva los kits desde el dataset del repo y revisa que el csv tiene el
        triple de filas y los tres identificadores.

    retorna:
        nada.
    """
    salida = tmp_path / "kits.csv"
    assert main(["derivar", "--salida", str(salida)]) == 0
    derivado = pd.read_csv(salida)
    assert len(derivado) == 3 * len(cargar_dataset())
    assert sorted(derivado["id_kit"].unique()) == ["KIT_001", "KIT_002", "KIT_003"]
