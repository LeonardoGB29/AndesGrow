"""tests del armado y la validacion de mensajes del contrato.

parametros:
    ninguno (modulo de tests de pytest).

que hace:
    verifica que los lotes armados desde el dataset cumplen la seccion 6.1 del
    contrato y que la tabla de estados de la seccion 4 se aplica bien.

retorna:
    nada.
"""

from __future__ import annotations

import copy
from datetime import datetime

import pytest

from mensajes import (
    SENSORES,
    armar_lectura,
    armar_lote,
    bytes_json,
    estado_riego,
    lecturas_de_ventana,
    minutos_riego,
    resumir_kit,
    validar_lote,
)
from simulador import Series

CIERRE = datetime(2026, 12, 1, 10, 16, 0)
CAMPOS_LOTE = {"lote_id", "fog_id", "ventana_s", "creado", "kits", "bytes_crudos_equivalentes"}
CAMPOS_KIT = {
    "id_kit",
    "n_lecturas",
    "hum20_prom",
    "hum40_prom",
    "tension20_prom",
    "temp_prom",
    "accion",
    "minutos",
    "estado_hidrico",
    "online",
}
CAMPOS_LECTURA = {"id_kit", "seq", "ts_envio_ms", "timestamp", "modo", *SENSORES}


def lote_de_prueba(series: Series) -> dict[str, object]:
    """arma un lote con las primeras seis filas de cada kit.

    parametros:
        series: filas del dataset por id_kit.

    que hace:
        usa armar_lote con el fog pi-01 y el contador 123 del ejemplo del contrato.

    retorna:
        el lote armado.
    """
    ventanas = {id_kit: filas[:6] for id_kit, filas in series.items()}
    return armar_lote("pi-01", 123, ventanas, CIERRE)


def test_lote_cumple_el_contrato(series: Series) -> None:
    """comprueba los campos y valores de un lote armado desde el dataset.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        revisa el conjunto exacto de campos, el formato de lote_id y creado,
        los tres kits y que el validador no reporte errores.

    retorna:
        nada.
    """
    lote = lote_de_prueba(series)
    assert set(lote) == CAMPOS_LOTE
    assert lote["lote_id"] == "pi-01-000123"
    assert lote["creado"] == "2026-12-01T10:16:00"
    assert lote["ventana_s"] == 60
    kits = lote["kits"]
    assert isinstance(kits, list)
    assert [kit["id_kit"] for kit in kits] == ["KIT_001", "KIT_002", "KIT_003"]
    for kit in kits:
        assert set(kit) == CAMPOS_KIT
        assert kit["n_lecturas"] == 6
        assert kit["online"] is True
    assert validar_lote(lote) == []


def test_bytes_crudos_suman_las_lecturas_de_la_ventana(series: Series) -> None:
    """comprueba que bytes_crudos_equivalentes sale de las lecturas crudas.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        recalcula la suma de bytes json de las 18 lecturas de la ventana y la
        compara con el campo del lote.

    retorna:
        nada.
    """
    lote = lote_de_prueba(series)
    esperado = sum(
        bytes_json(lectura)
        for id_kit, filas in series.items()
        for lectura in lecturas_de_ventana(id_kit, filas[:6], 123 * 6, CIERRE)
    )
    assert lote["bytes_crudos_equivalentes"] == esperado
    assert esperado > bytes_json(lote)


def test_lectura_usa_los_campos_del_contrato(series: Series) -> None:
    """comprueba los campos de una lectura armada desde una fila.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        revisa el conjunto de campos, el timestamp sin zona y que las medidas
        se copian sin transformar.

    retorna:
        nada.
    """
    fila = series["KIT_001"][0]
    lectura = armar_lectura(fila, "KIT_001", 7, CIERRE)
    assert set(lectura) == CAMPOS_LECTURA
    assert lectura["timestamp"] == "2026-12-01T10:16:00"
    assert lectura["seq"] == 7
    assert lectura["VWC_20cm_%"] == fila["VWC_20cm_%"]


@pytest.mark.parametrize(
    ("humedad", "minutos", "esperado"),
    [
        (20.0, 12, ("critico", "regar")),
        (30.0, 5, ("bajo", "regar")),
        (40.0, 0, ("vigilancia", "vigilar")),
        (50.0, 0, ("optimo", "no_regar")),
    ],
)
def test_estado_riego_sigue_la_tabla_del_contrato(
    humedad: float, minutos: int, esperado: tuple[str, str]
) -> None:
    """comprueba cada fila de la tabla de estados con umbral 35.

    parametros:
        humedad: humedad a 20 cm del caso.
        minutos: minutos recomendados del caso.
        esperado: tupla (estado_hidrico, accion) esperada.

    que hace:
        llama a estado_riego y compara con la tabla de la seccion 4.

    retorna:
        nada.
    """
    assert estado_riego(humedad, 35.0, minutos) == esperado


def test_minutos_son_cero_sobre_el_umbral_y_crecen_con_el_deficit() -> None:
    """comprueba la forma de la estimacion de minutos de riego.

    parametros:
        ninguno.

    que hace:
        verifica que no se riega con humedad suficiente y que a mas deficit
        corresponden mas minutos.

    retorna:
        nada.
    """
    assert minutos_riego(36.0, 35.0) == 0
    assert 0 < minutos_riego(33.0, 35.0) < minutos_riego(25.0, 35.0)


def test_kit_sin_lecturas_se_marca_caido() -> None:
    """comprueba el resumen de un kit sin lecturas en la ventana.

    parametros:
        ninguno.

    que hace:
        verifica promedios nulos, accion y estado revisar y online falso, y que
        un lote con ese kit sigue siendo valido.

    retorna:
        nada.
    """
    kit = resumir_kit("KIT_002", [])
    assert kit["n_lecturas"] == 0
    assert kit["hum20_prom"] is None
    assert (kit["accion"], kit["estado_hidrico"], kit["online"]) == ("revisar", "revisar", False)
    lote = armar_lote("pi-01", 1, {"KIT_002": []}, CIERRE)
    assert validar_lote(lote) == []


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("lote_id", "pi-01-12"),
        ("lote_id", "otro-000123"),
        ("fog_id", ""),
        ("ventana_s", 0),
        ("creado", "ayer"),
        ("kits", []),
        ("bytes_crudos_equivalentes", "muchos"),
    ],
)
def test_validador_rechaza_lotes_invalidos(series: Series, campo: str, valor: object) -> None:
    """comprueba que el validador detecta cada campo fuera de contrato.

    parametros:
        series: fixture con las filas de los tres kits.
        campo: campo del lote que se altera.
        valor: valor invalido que se le asigna.

    que hace:
        altera un lote valido y espera al menos un error.

    retorna:
        nada.
    """
    lote = copy.deepcopy(lote_de_prueba(series))
    lote[campo] = valor
    assert validar_lote(lote)


def test_validador_rechaza_kit_invalido(series: Series) -> None:
    """comprueba que el validador revisa cada elemento de kits.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        pone una accion inexistente y un promedio nulo con lecturas y espera
        un error por cada problema.

    retorna:
        nada.
    """
    lote = copy.deepcopy(lote_de_prueba(series))
    kits = lote["kits"]
    assert isinstance(kits, list)
    kits[0]["accion"] = "inundar"
    kits[1]["hum20_prom"] = None
    assert len(validar_lote(lote)) == 2
