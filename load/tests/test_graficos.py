"""tests de la generacion de graficos.

parametros:
    ninguno (modulo de tests de pytest).

que hace:
    verifica que se genera un png por cada csv presente y que los faltantes se
    omiten con aviso.

retorna:
    nada.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from comun import escribir_csv
from graficos import generar_todos

PNG = b"\x89PNG"


def test_genera_solo_los_graficos_con_datos(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """comprueba la generacion parcial de graficos.

    parametros:
        tmp_path: carpeta temporal de pytest.
        capsys: captura de la salida estandar.

    que hace:
        deja solo los csv de e1 y e5, espera sus dos png validos y un aviso
        por cada uno de los otros cuatro experimentos.

    retorna:
        nada.
    """
    pares = [("fog", 50), ("fog", 70), ("nube", 400)]
    latencias = [{"modo": modo, "rtt_ms": rtt} for modo, rtt in pares]
    escribir_csv(tmp_path / "e1_latencia.csv", ["modo", "rtt_ms"], latencias)
    alertas = [{"repeticion": i, "segundos_hasta_alerta": 60 + 10 * i} for i in (1, 2, 3)]
    escribir_csv(tmp_path / "e5_fallo_nodo.csv", ["repeticion", "segundos_hasta_alerta"], alertas)
    generados = generar_todos(tmp_path)
    assert [ruta.name for ruta in generados] == ["e1_latencia.png", "e5_fallo_nodo.png"]
    for ruta in generados:
        assert ruta.read_bytes().startswith(PNG)
    assert capsys.readouterr().out.count("aviso: se omite") == 4
