"""fixtures compartidas de las pruebas del fog (sin broker, sin red, sin modelo real).

parametros:
    ninguno.

que hace:
    define la lectura de ejemplo del contrato, un reloj falso, un almacen
    sqlite temporal y un bosque pequeno que reemplaza al modelo real.

retorna:
    nada; pytest descubre aqui las fixtures.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from sklearn.ensemble import RandomForestRegressor

from comun.almacen import Almacen
from inferencia.app import model

LECTURA_BASE: dict[str, Any] = {
    "id_kit": "KIT_001",
    "seq": 1532,
    "ts_envio_ms": 1764370000123,
    "timestamp": "2026-12-01T10:15:00",
    "VWC_20cm_%": 31.4,
    "VWC_40cm_%": 38.2,
    "T_soil_C": 18.2,
    "SWT_20cm_cBar": 42.0,
    "SWT_40cm_cBar": 30.1,
    "temperatura_ambiente": 21.5,
    "modo": "real",
}


class RelojFalso:
    """reloj controlado por la prueba.

    parametros:
        inicio: valor inicial del reloj.

    que hace:
        devuelve siempre el mismo instante hasta que la prueba lo avanza.

    retorna:
        un objeto invocable que da el instante actual.
    """

    def __init__(self, inicio: float = 1_000_000.0) -> None:
        """fija el instante inicial.

        parametros:
            inicio: valor inicial del reloj.

        que hace:
            guarda el instante.

        retorna:
            nada.
        """
        self.ahora = inicio

    def __call__(self) -> float:
        """da el instante actual del reloj falso.

        parametros:
            ninguno.

        que hace:
            lee el instante guardado.

        retorna:
            el instante actual.
        """
        return self.ahora

    def avanzar(self, delta: float) -> None:
        """adelanta el reloj.

        parametros:
            delta: cantidad a sumar al instante.

        que hace:
            mueve el instante hacia adelante.

        retorna:
            nada.
        """
        self.ahora += delta


@pytest.fixture
def reloj() -> RelojFalso:
    """entrega un reloj falso en segundos.

    parametros:
        ninguno.

    que hace:
        crea un reloj que solo avanza cuando la prueba lo pide.

    retorna:
        el reloj falso.
    """
    return RelojFalso()


@pytest.fixture
def reloj_ms() -> RelojFalso:
    """entrega un reloj falso en milisegundos.

    parametros:
        ninguno.

    que hace:
        crea un reloj entero para los componentes que trabajan en milisegundos.

    retorna:
        el reloj falso.
    """
    return RelojFalso(1_764_370_000_000)


@pytest.fixture
def almacen(tmp_path: Path) -> Iterator[Almacen]:
    """entrega un almacen sqlite vacio en una carpeta temporal.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        crea la base con el esquema compartido y la cierra al terminar.

    retorna:
        el almacen listo para la prueba.
    """
    base = Almacen(tmp_path / "fog.db")
    yield base
    base.cerrar()


@pytest.fixture
def crear_lectura() -> Callable[..., dict[str, Any]]:
    """entrega una fabrica de lecturas validas del contrato.

    parametros:
        ninguno.

    que hace:
        parte de la lectura de ejemplo del contrato y aplica los cambios pedidos.

    retorna:
        funcion que recibe campos a sobrescribir y devuelve la lectura.
    """

    def fabrica(**cambios: Any) -> dict[str, Any]:  # noqa: ANN401
        """crea una lectura con los cambios indicados.

        parametros:
            cambios: campos del contrato a sobrescribir.

        que hace:
            copia la lectura base y aplica los cambios.

        retorna:
            la lectura como diccionario.
        """
        return {**LECTURA_BASE, **cambios}

    return fabrica


@pytest.fixture
def carga() -> Callable[[dict[str, Any]], bytes]:
    """entrega un serializador de lecturas a bytes json.

    parametros:
        ninguno.

    que hace:
        convierte un diccionario en el cuerpo que llegaria por mqtt.

    retorna:
        funcion que serializa a bytes.
    """
    return lambda lectura: json.dumps(lectura).encode("utf-8")


@pytest.fixture(scope="session")
def bosque_pequeno() -> RandomForestRegressor:
    """entrena una sola vez un bosque pequeno para las pruebas.

    parametros:
        ninguno.

    que hace:
        usa 150 secuencias sinteticas y 8 arboles, sin escribir ningun .pkl.

    retorna:
        el modelo pequeno, compatible con las variables del modelo real.
    """
    X, y = model.generar_datos(150)
    return RandomForestRegressor(n_estimators=8, random_state=42).fit(X, y)


@pytest.fixture
def modelo_pequeno(
    monkeypatch: pytest.MonkeyPatch, bosque_pequeno: RandomForestRegressor
) -> RandomForestRegressor:
    """reemplaza el modelo real por el bosque pequeno.

    parametros:
        monkeypatch: utilidad de pytest para sustituir atributos.
        bosque_pequeno: modelo pequeno ya entrenado.

    que hace:
        hace que get_modelo devuelva el bosque pequeno, sin entrenar 200 arboles.

    retorna:
        el modelo pequeno en uso.
    """
    monkeypatch.setattr(model, "get_modelo", lambda: bosque_pequeno)
    return bosque_pequeno
