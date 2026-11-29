"""pruebas de validacion de lecturas contra el contrato (seccion 3).

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    valida lecturas correctas, fuera de rango, con campos faltantes y con tipos
    o timestamps de formato incorrecto.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from pydantic import ValidationError

from inferencia.app.schemas import Lectura, RecomendacionRequest

from .conftest import LECTURA_BASE

Fabrica = Callable[..., dict[str, Any]]


def test_lectura_del_contrato_es_valida(crear_lectura: Fabrica) -> None:
    """acepta la lectura de ejemplo del contrato.

    parametros:
        crear_lectura: fabrica de lecturas validas.

    que hace:
        valida la lectura y revisa que conserve los nombres del contrato.

    retorna:
        nada.
    """
    lectura = Lectura.model_validate_json(json.dumps(crear_lectura()))
    assert lectura.hum20 == 31.4
    assert lectura.contrato() == LECTURA_BASE


def test_lectura_acepta_enteros_en_medidas(crear_lectura: Fabrica) -> None:
    """acepta medidas enteras, como las serializa el esp32 cuando no hay decimales.

    parametros:
        crear_lectura: fabrica de lecturas validas.

    que hace:
        envia 42 en lugar de 42.0 en la tension.

    retorna:
        nada.
    """
    cuerpo = json.dumps(crear_lectura(**{"SWT_20cm_cBar": 42}))
    assert Lectura.model_validate_json(cuerpo).tension20 == 42.0


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("VWC_20cm_%", -0.1),
        ("VWC_20cm_%", 100.1),
        ("VWC_40cm_%", 120),
        ("T_soil_C", -10.5),
        ("T_soil_C", 61),
        ("SWT_20cm_cBar", -1),
        ("SWT_40cm_cBar", 100.5),
        ("temperatura_ambiente", -21),
        ("temperatura_ambiente", 60.1),
        ("seq", -1),
        ("ts_envio_ms", 0),
    ],
)
def test_lectura_fuera_de_rango_se_rechaza(
    crear_lectura: Fabrica, campo: str, valor: float
) -> None:
    """rechaza cualquier valor fuera del rango del contrato.

    parametros:
        crear_lectura: fabrica de lecturas validas.
        campo: campo que se saca de rango.
        valor: valor invalido.

    que hace:
        valida una lectura con un solo campo fuera de rango.

    retorna:
        nada.
    """
    with pytest.raises(ValidationError):
        Lectura.model_validate_json(json.dumps(crear_lectura(**{campo: valor})))


@pytest.mark.parametrize("campo", sorted(LECTURA_BASE))
def test_lectura_con_campo_faltante_se_rechaza(crear_lectura: Fabrica, campo: str) -> None:
    """rechaza una lectura a la que le falta cualquier campo.

    parametros:
        crear_lectura: fabrica de lecturas validas.
        campo: campo que se elimina.

    que hace:
        quita un campo obligatorio y valida.

    retorna:
        nada.
    """
    lectura = crear_lectura()
    del lectura[campo]
    with pytest.raises(ValidationError):
        Lectura.model_validate_json(json.dumps(lectura))


@pytest.mark.parametrize(
    ("campo", "valor"),
    [
        ("VWC_20cm_%", "31.4"),
        ("seq", 15.5),
        ("seq", "1532"),
        ("id_kit", "kit_1"),
        ("id_kit", "KIT_0001"),
        ("timestamp", "ayer a las diez"),
        ("timestamp", "2026-11-28T23:59:59Z"),
        ("timestamp", "2026-12-01T10:15:00-05:00"),
        ("timestamp", "2026-12-01"),
        ("timestamp", "2026-12-01T10:15"),
        ("timestamp", "2026-02-30T10:15:00"),
        ("modo", "prueba"),
        ("T_soil_C", None),
    ],
)
def test_lectura_con_tipo_o_formato_incorrecto_se_rechaza(
    crear_lectura: Fabrica,
    campo: str,
    valor: Any,  # noqa: ANN401
) -> None:
    """rechaza tipos incorrectos y formatos invalidos.

    parametros:
        crear_lectura: fabrica de lecturas validas.
        campo: campo que se altera.
        valor: valor de tipo o formato incorrecto.

    que hace:
        valida en modo estricto: no convierte textos a numeros ni acepta nulos.

    retorna:
        nada.
    """
    with pytest.raises(ValidationError):
        Lectura.model_validate_json(json.dumps(crear_lectura(**{campo: valor})))


def test_lectura_con_nan_o_json_roto_se_rechaza() -> None:
    """rechaza cuerpos que no son json valido, incluido nan.

    parametros:
        ninguno.

    que hace:
        valida un cuerpo con nan y otro truncado.

    retorna:
        nada.
    """
    con_nan = json.dumps(LECTURA_BASE).replace("31.4", "NaN")
    for cuerpo in (con_nan, '{"id_kit": "KIT_001"', "offline"):
        with pytest.raises(ValidationError):
            Lectura.model_validate_json(cuerpo)


def test_timestamp_del_dataset_con_espacio_se_acepta(crear_lectura: Fabrica) -> None:
    """acepta el timestamp con espacio, como viene en dataset_suelo.csv.

    parametros:
        crear_lectura: fabrica de lecturas validas.

    que hace:
        valida una lectura con la fecha y la hora separadas por un espacio.

    retorna:
        nada.
    """
    lectura = Lectura.model_validate_json(
        json.dumps(crear_lectura(timestamp="2026-06-17 22:48:00"))
    )
    assert lectura.timestamp == "2026-06-17 22:48:00"


@pytest.mark.parametrize("timestamp", ["2026-11-28T23:59:59Z", "2026-12-01", "manana"])
def test_recomendacion_valida_el_timestamp(timestamp: str) -> None:
    """post /recomendacion rechaza timestamps con zona, sin hora o ilegibles.

    parametros:
        timestamp: texto invalido para el campo timestamp.

    que hace:
        valida la peticion http con la misma regla que las lecturas mqtt.

    retorna:
        nada.
    """
    with pytest.raises(ValidationError):
        RecomendacionRequest.model_validate({"id_kit": "KIT_001", "timestamp": timestamp})
    valida = RecomendacionRequest.model_validate({"timestamp": "2026-12-01T10:15:00"})
    assert valida.timestamp == "2026-12-01T10:15:00"
    assert RecomendacionRequest.model_validate({}).timestamp is None
