"""pruebas del simulador de kits.

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    comprueba que las lecturas simuladas cumplen el contrato y que la precarga
    deja al modelo decidir desde la primera lectura.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import random
from datetime import datetime

import pytest
from sklearn.ensemble import RandomForestRegressor

from inferencia.app.decision import MotorDecision
from inferencia.app.schemas import Lectura
from inferencia.app.simulador import generar_lectura, precargar_historial

KITS = ("KIT_001", "KIT_002", "KIT_003")


@pytest.mark.parametrize("hora", [0, 6, 9, 12, 15, 18, 23])
def test_lecturas_simuladas_cumplen_el_contrato(hora: int) -> None:
    """las lecturas simuladas de los tres kits son validas a cualquier hora.

    parametros:
        hora: hora del dia que se simula.

    que hace:
        genera una lectura por kit y la valida con el esquema del contrato.

    retorna:
        nada.
    """
    instante = datetime(2026, 12, 1, hora, 30, 0)
    for id_kit in KITS:
        cruda = generar_lectura(id_kit, instante, 5, 1764370000123, random.Random(1))
        lectura = Lectura.model_validate(cruda)
        assert (lectura.id_kit, lectura.modo, lectura.seq) == (id_kit, "simulado", 5)


def test_ciclo_diario_y_diferencias_por_kit() -> None:
    """el suelo se seca al mediodia y cada kit tiene su propio nivel.

    parametros:
        ninguno.

    que hace:
        compara la humedad de madrugada y de mediodia, y entre kits.

    retorna:
        nada.
    """

    def humedad(id_kit: str, hora: int) -> float:
        """da la humedad simulada a 20 cm de un kit a una hora.

        parametros:
            id_kit: kit simulado.
            hora: hora del dia.

        que hace:
            genera la lectura con una semilla fija.

        retorna:
            la humedad a 20 cm.
        """
        instante = datetime(2026, 12, 1, hora, 0, 0)
        return generar_lectura(id_kit, instante, 0, 1, random.Random(7))["VWC_20cm_%"]

    assert humedad("KIT_001", 12) < humedad("KIT_001", 3) - 10
    assert humedad("KIT_002", 12) < humedad("KIT_001", 12) < humedad("KIT_003", 12)


def test_precarga_permite_decidir_desde_la_primera_lectura(
    modelo_pequeno: RandomForestRegressor,
) -> None:
    """tras la precarga la primera lectura real ya se decide con el modelo.

    parametros:
        modelo_pequeno: bosque pequeno que reemplaza al modelo real.

    que hace:
        precarga 60 minutos por kit y decide con una lectura del instante actual.

    retorna:
        nada.
    """
    ahora = datetime(2026, 12, 1, 12, 0, 0)
    motor = MotorDecision("palta")
    precargar_historial(motor, KITS, ahora)
    for id_kit in KITS:
        cruda = generar_lectura(id_kit, ahora, 1, 1764370000123, random.Random(3))
        decision = motor.decidir(Lectura.model_validate(cruda))
        assert not decision.mensaje.startswith("recopilando")
        assert "humedad cambia" in decision.mensaje
