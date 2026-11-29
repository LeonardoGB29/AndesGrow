"""tests del modelo de costo.

parametros:
    ninguno (modulo de tests de pytest).

que hace:
    verifica las sumas de costo con valores calculados a mano, el punto de
    equilibrio y la lectura de niveles desde un csv del simulador.

retorna:
    nada.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from comun import escribir_csv, leer_csv
from costo import (
    COLUMNAS_CSV,
    ESCRITURAS_POR_LOTE,
    K3S,
    SERVERLESS,
    Supuestos,
    comparar,
    costo_k3s,
    costo_serverless,
    imprimir_equilibrio,
    lotes_por_mes,
    main,
    niveles_desde_csv,
    punto_equilibrio,
)

SIN_FRONTEND = Supuestos(consultas_frontend_mes=0)


def test_lotes_por_mes() -> None:
    """comprueba el conteo mensual de lotes.

    parametros:
        ninguno.

    que hace:
        un fog con lotes cada 60 s envia 43800 lotes en 730 horas.

    retorna:
        nada.
    """
    assert lotes_por_mes(1, 60) == 43800
    assert lotes_por_mes(100, 60) == 4_380_000


def test_costo_serverless_de_un_millon_de_lotes() -> None:
    """comprueba el costo serverless con numeros hechos a mano.

    parametros:
        ninguno.

    que hace:
        para un millon de lotes sin frontend espera: lambda 0.20 + 120000 s *
        0.25 gb * 0.0000166667, api gateway 1.00, dynamodb 9 escrituras por
        lote (las de la lambda ingest con 3 kits) a 0.625 por millon mas
        almacenamiento, y s3 5.00 de put mas almacenamiento.

    retorna:
        nada.
    """
    assert ESCRITURAS_POR_LOTE == 9
    costo = costo_serverless(1_000_000, SIN_FRONTEND)
    assert costo["lambda_usd"] == pytest.approx(0.20 + 120_000 * 0.25 * 0.0000166667)
    assert costo["api_gateway_usd"] == pytest.approx(1.00)
    assert costo["dynamodb_usd"] == pytest.approx(9 * 0.625 + 1.7 * 0.25)
    assert costo["s3_usd"] == pytest.approx(5.00 + 0.7 * 0.023)
    partes = ("lambda_usd", "api_gateway_usd", "dynamodb_usd", "s3_usd")
    assert costo["serverless_usd"] == pytest.approx(sum(costo[parte] for parte in partes))


def test_costo_k3s_fijo() -> None:
    """comprueba el costo fijo del cluster k3s.

    parametros:
        ninguno.

    que hace:
        sin trafico espera 3 t3.medium por 730 horas, el balanceador por 730
        horas y 60 gb de ebs gp3.

    retorna:
        nada.
    """
    costo = costo_k3s(0, Supuestos())
    assert costo["ec2_usd"] == pytest.approx(3 * 0.0416 * 730)
    assert costo["clb_usd"] == pytest.approx(0.025 * 730)
    assert costo["ebs_usd"] == pytest.approx(60 * 0.08)
    assert costo["k3s_usd"] == pytest.approx(91.104 + 18.25 + 4.8)


def test_punto_de_equilibrio_iguala_los_costos() -> None:
    """comprueba que en el punto de equilibrio los dos costos coinciden.

    parametros:
        ninguno.

    que hace:
        evalua los dos costos en el cruce y revisa quien es mas barato a cada lado.

    retorna:
        nada.
    """
    supuestos = Supuestos()
    equilibrio = punto_equilibrio(60, supuestos)
    assert equilibrio.fogs is not None
    assert equilibrio.fogs > 0
    assert (equilibrio.barato_al_inicio, equilibrio.barato_al_final) == (SERVERLESS, K3S)
    lotes = lotes_por_mes(1, 60) * equilibrio.fogs
    serverless = costo_serverless(lotes, supuestos)["serverless_usd"]
    assert serverless == pytest.approx(costo_k3s(lotes, supuestos)["k3s_usd"])
    assert comparar(max(1, int(equilibrio.fogs / 2)), 60, supuestos)["mas_barato"] == "serverless"
    assert comparar(int(equilibrio.fogs * 2), 60, supuestos)["mas_barato"] == "k3s"


def test_niveles_e_intervalo_desde_csv_del_simulador(tmp_path: Path) -> None:
    """comprueba la lectura de niveles e intervalo desde un csv de e4.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        escribe un csv con dos niveles y envios cada 60 s y espera esos niveles
        y ese intervalo; luego corre main y revisa el csv de costo.

    retorna:
        nada.
    """
    filas = [
        {
            "timestamp": f"2026-12-01T15:{minuto:02d}:00.000+00:00",
            "nivel": nivel,
            "fog": f"sim-x-{nivel}-0000",
            "lote_id": f"sim-x-{nivel}-0000-{minuto + 1:06d}",
            "codigo": "200",
            "latencia_ms": 50.0,
        }
        for nivel in (100, 500)
        for minuto in range(3)
    ]
    origen = escribir_csv(tmp_path / "e4.csv", list(filas[0]), filas)
    assert niveles_desde_csv(origen) == ([100, 500], 60.0)
    salida = tmp_path / "e6.csv"
    assert main(["--csv", str(origen), "--salida", str(salida)]) == 0
    costos = leer_csv(salida)
    assert list(costos[0]) == COLUMNAS_CSV
    assert [fila["fogs"] for fila in costos] == ["100", "500"]
    assert float(costos[0]["serverless_usd"]) < float(costos[1]["serverless_usd"])


def test_sin_cruce_se_informa_quien_es_mas_barato(capsys: pytest.CaptureFixture[str]) -> None:
    """comprueba los dos casos sin punto de equilibrio.

    parametros:
        capsys: fixture de pytest que captura la consola.

    que hace:
        con un frontend muy consultado el costo fijo serverless supera al de
        k3s y k3s es mas barato siempre; con una carga por fog casi nula el
        cruce existe pero muy lejos. revisa el resultado, la fila de
        comparacion y el mensaje impreso.

    retorna:
        nada.
    """
    caro = Supuestos(consultas_frontend_mes=10**9)
    equilibrio = punto_equilibrio(60, caro)
    assert (equilibrio.fogs, equilibrio.barato_al_inicio, equilibrio.barato_al_final) == (
        None,
        K3S,
        K3S,
    )
    fila = comparar(100, 60, caro)
    assert (fila["mas_barato"], fila["equilibrio_fogs"]) == (K3S, "")
    imprimir_equilibrio(equilibrio)
    assert "k3s es mas barato siempre" in capsys.readouterr().out
    normal = punto_equilibrio(60, Supuestos())
    imprimir_equilibrio(normal)
    salida = capsys.readouterr().out
    assert "por debajo conviene serverless, por encima k3s" in salida
