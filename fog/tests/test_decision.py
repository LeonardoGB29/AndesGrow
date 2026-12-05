"""pruebas de la decision de riego: _estado_riego, historial y modelo.

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    cubre la tabla de _estado_riego, el recorte del historial a 60 minutos, las
    fechas defectuosas y la decision con el modelo.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sklearn.ensemble import RandomForestRegressor

from inferencia.app import model
from inferencia.app.decision import MotorDecision, _estado_riego
from inferencia.app.schemas import Lectura

UMBRAL_PALTA = 35.0
INICIO = datetime(2026, 12, 1, 9, 0, 0)


def _medidas(humedad: float) -> dict[str, float]:
    """arma las seis medidas del contrato para una humedad dada.

    parametros:
        humedad: humedad a 20 cm en porcentaje.

    que hace:
        deriva el resto de medidas con valores plausibles.

    retorna:
        diccionario con los nombres del contrato.
    """
    return {
        "VWC_20cm_%": humedad,
        "VWC_40cm_%": humedad + 5,
        "T_soil_C": 18.0,
        "SWT_20cm_cBar": 100 * (1 - humedad / 100) ** 2,
        "SWT_40cm_cBar": 100 * (1 - (humedad + 5) / 100) ** 2,
        "temperatura_ambiente": 20.0,
    }


def _sembrar(motor: MotorDecision, kit: str, humedad: float, minutos: int = 60) -> str:
    """llena el historial de un kit con lecturas cada 5 minutos.

    parametros:
        motor: motor de decision a sembrar.
        kit: kit al que pertenecen las lecturas.
        humedad: humedad constante de las lecturas.
        minutos: cobertura del historial.

    que hace:
        anota lecturas desde el inicio hasta cubrir los minutos pedidos.

    retorna:
        el timestamp iso de la lectura siguiente a la ultima sembrada.
    """
    for paso in range(0, minutos, 5):
        instante = INICIO + timedelta(minutes=paso)
        motor.anotar(kit, instante.isoformat(timespec="seconds"), _medidas(humedad))
    return (INICIO + timedelta(minutes=minutos)).isoformat(timespec="seconds")


@pytest.mark.parametrize(
    ("humedad", "minutos", "esperado"),
    [
        (20.0, 15, ("critico", "alta", "regar")),
        (24.9, 1, ("critico", "alta", "regar")),
        (25.0, 12, ("bajo", "media", "regar")),
        (40.0, 3, ("bajo", "media", "regar")),
        (34.0, 0, ("vigilancia", "baja", "vigilar")),
        (42.9, 0, ("vigilancia", "baja", "vigilar")),
        (43.0, 0, ("optimo", "ninguna", "no_regar")),
        (60.0, 0, ("optimo", "ninguna", "no_regar")),
    ],
)
def test_estado_riego(humedad: float, minutos: int, esperado: tuple[str, str, str]) -> None:
    """traduce minutos y humedad a estado, nivel y accion segun el contrato.

    parametros:
        humedad: humedad a 20 cm.
        minutos: minutos que recomendo el modelo.
        esperado: tupla (estado_hidrico, nivel_alerta, accion) esperada.

    que hace:
        revisa cada rama y sus fronteras con el umbral de la palta (35).

    retorna:
        nada.
    """
    assert _estado_riego(humedad, UMBRAL_PALTA, minutos) == esperado


def test_recomendar_sin_historial_no_riega() -> None:
    """con una sola lectura responde 0 minutos mientras junta historial.

    parametros:
        ninguno.

    que hace:
        pide una recomendacion con el historial vacio; no llega a usar el modelo.

    retorna:
        nada.
    """
    motor = MotorDecision("palta")
    rec = motor.recomendar("palta", "KIT_001", "2026-12-01T10:15:00", _medidas(20.0))
    assert rec["minutos_riego"] == 0
    assert rec["umbral_objetivo_pct"] == UMBRAL_PALTA
    assert rec["mensaje"].startswith("recopilando historial temporal")


def test_historial_se_recorta_a_60_minutos() -> None:
    """descarta las lecturas con mas de una hora de antiguedad.

    parametros:
        ninguno.

    que hace:
        anota dos horas de lecturas cada 5 minutos y revisa lo que queda.

    retorna:
        nada.
    """
    motor = MotorDecision("palta")
    siguiente = _sembrar(motor, "KIT_001", 30.0, minutos=120)
    historial = motor.anotar("KIT_001", siguiente, _medidas(30.0))
    antiguedad = datetime.fromisoformat(siguiente) - datetime.fromisoformat(
        historial[0]["timestamp"]
    )
    assert antiguedad == timedelta(minutes=60)
    assert len(historial) == 13


def test_decidir_con_historial_usa_el_modelo(modelo_pequeno: RandomForestRegressor) -> None:
    """con una hora de historial la decision sale del modelo.

    parametros:
        modelo_pequeno: bosque pequeno que reemplaza al modelo real.

    que hace:
        siembra un suelo seco y otro humedo y decide para cada kit.

    retorna:
        nada.
    """
    motor = MotorDecision("palta")
    decisiones = {}
    for kit, humedad in (("KIT_001", 15.0), ("KIT_002", 65.0)):
        siguiente = _sembrar(motor, kit, humedad)
        lectura = Lectura.model_validate(
            {
                "id_kit": kit,
                "seq": 7,
                "ts_envio_ms": 1,
                "timestamp": siguiente,
                **_medidas(humedad),
                "modo": "simulado",
            }
        )
        decisiones[kit] = motor.decidir(lectura)
    seco, humedo = decisiones["KIT_001"], decisiones["KIT_002"]
    assert (seco.accion, seco.estado_hidrico) == ("regar", "critico")
    assert seco.minutos > 0
    assert seco.mensaje.startswith(f"regar {seco.minutos} min")
    assert (humedo.accion, humedo.minutos, humedo.estado_hidrico) == ("no_regar", 0, "optimo")


def test_cultivo_por_kit() -> None:
    """usa el cultivo especifico del kit y cae al cultivo por defecto.

    parametros:
        ninguno.

    que hace:
        configura un cultivo por kit, uno invalido y consulta cada caso.

    retorna:
        nada.
    """
    motor = MotorDecision("vid", {"KIT_002": "citrico", "KIT_003": "maiz"})
    assert motor.cultivo_de("KIT_001") == "vid"
    assert motor.cultivo_de("KIT_002") == "citrico"
    assert motor.cultivo_de("KIT_003") == "vid"
    assert set(model.cultivos) == {"palta", "vid", "citrico"}


def test_timestamp_con_zona_no_entra_al_historial() -> None:
    """un instante con zona se rechaza antes de tocar el historial.

    parametros:
        ninguno.

    que hace:
        siembra un historial, intenta anotar un instante con zona y comprueba
        que el historial queda igual y sigue aceptando lecturas.

    retorna:
        nada.
    """
    motor = MotorDecision("palta")
    siguiente = _sembrar(motor, "KIT_001", 30.0)
    with pytest.raises(ValueError, match="zona"):
        motor.anotar("KIT_001", "2026-12-01T10:00:00Z", _medidas(30.0))
    historial = motor.anotar("KIT_001", siguiente, _medidas(30.0))
    assert len(historial) == 13
    assert all(not fila["timestamp"].endswith("Z") for fila in historial)


def test_fecha_adelantada_no_bloquea_el_historial(modelo_pequeno: RandomForestRegressor) -> None:
    """una lectura con fecha futura no deja al kit juntando historial para siempre.

    parametros:
        modelo_pequeno: bosque pequeno que reemplaza al modelo real.

    que hace:
        intercala una lectura del ano 2036 y sigue con una hora de lecturas
        normales: la serie se reinicia y el modelo vuelve a decidir.

    retorna:
        nada.
    """
    motor = MotorDecision("palta")
    _sembrar(motor, "KIT_001", 15.0)
    motor.anotar("KIT_001", "2036-01-01T00:00:00", _medidas(15.0))
    reinicio = INICIO + timedelta(minutes=60)
    for paso in range(0, 60, 5):
        instante = (reinicio + timedelta(minutes=paso)).isoformat(timespec="seconds")
        historial = motor.anotar("KIT_001", instante, _medidas(15.0))
    assert all(fila["timestamp"] < "2036" for fila in historial)
    final = (reinicio + timedelta(minutes=60)).isoformat(timespec="seconds")
    rec = motor.recomendar("palta", "KIT_001", final, _medidas(15.0))
    assert not rec["mensaje"].startswith("recopilando")
    assert rec["minutos_riego"] > 0


def test_lectura_atrasada_dentro_de_la_ventana_se_conserva() -> None:
    """una lectura que llega algo desordenada no reinicia el historial.

    parametros:
        ninguno.

    que hace:
        anota una lectura 7 minutos anterior a la mas reciente.

    retorna:
        nada.
    """
    motor = MotorDecision("palta")
    _sembrar(motor, "KIT_001", 30.0)
    atrasada = (INICIO + timedelta(minutes=48)).isoformat(timespec="seconds")
    historial = motor.anotar("KIT_001", atrasada, _medidas(30.0))
    assert len(historial) == 13


def test_fijar_cultivos_cambia_el_cultivo_sin_perder_el_historial() -> None:
    """el control plane puede cambiar el cultivo en caliente.

    parametros:
        ninguno.

    que hace:
        siembra historial, cambia los cultivos y consulta.

    retorna:
        nada; falla si cambia mal el cultivo o se pierde el historial.
    """
    motor = MotorDecision("vid", {"KIT_002": "citrico"})
    _sembrar(motor, "KIT_001", 30.0, minutos=5)
    antes = len(motor._historiales["KIT_001"])  # noqa: SLF001

    motor.fijar_cultivos("palta", {"KIT_003": "citrico", "KIT_009": "maiz"})

    assert motor.cultivo_de("KIT_001") == "palta"
    assert motor.cultivo_de("KIT_002") == "palta"
    assert motor.cultivo_de("KIT_003") == "citrico"
    assert motor.cultivo_de("KIT_009") == "palta"
    assert len(motor._historiales["KIT_001"]) == antes  # noqa: SLF001
