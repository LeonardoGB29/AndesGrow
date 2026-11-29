"""pruebas de la entrada mqtt sin broker: de la lectura a la orden.

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    procesa lecturas validas e invalidas, relojes desfasados, el modo nube, las
    metricas de latencia, el despacho por topico y la restauracion del historial
    tras un reinicio.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest
from sklearn.ensemble import RandomForestRegressor

from comun.almacen import Almacen
from comun.tiempo import iso_lima
from inferencia.app.decision import Decision, MotorDecision
from inferencia.app.estado import MonitorKits
from inferencia.app.main import restaurar_historial
from inferencia.app.mqtt_consumer import ConsumidorMqtt, ProcesadorMensajes
from inferencia.app.schemas import Lectura

from .conftest import RelojFalso

Fabrica = Callable[..., dict[str, Any]]
Carga = Callable[[dict[str, Any]], bytes]
KITS = ("KIT_001", "KIT_002", "KIT_003")


@pytest.fixture
def monitor(almacen: Almacen, reloj_ms: RelojFalso) -> MonitorKits:
    """entrega un monitor de kits con reloj falso.

    parametros:
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        crea el monitor con los tres kits esperados.

    retorna:
        el monitor.
    """
    return MonitorKits(almacen, KITS, reloj_ms=lambda: int(reloj_ms()))


@pytest.fixture
def procesador(almacen: Almacen, monitor: MonitorKits, reloj_ms: RelojFalso) -> ProcesadorMensajes:
    """entrega un procesador que decide en el fog.

    parametros:
        almacen: base sqlite temporal.
        monitor: monitor de kits.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        arma el procesador con un motor de decision sin historial.

    retorna:
        el procesador.
    """
    return ProcesadorMensajes(
        almacen, MotorDecision("palta"), monitor, reloj_ms=lambda: int(reloj_ms())
    )


def test_lectura_valida_genera_orden_y_se_guarda(
    procesador: ProcesadorMensajes,
    almacen: Almacen,
    monitor: MonitorKits,
    crear_lectura: Fabrica,
    carga: Carga,
) -> None:
    """una lectura valida produce la orden del contrato y queda registrada.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        monitor: monitor de kits.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.

    que hace:
        procesa la lectura de ejemplo y revisa orden, sqlite y estado del kit.

    retorna:
        nada.
    """
    cuerpo = carga(crear_lectura())
    orden = procesador.procesar_lectura("KIT_001", cuerpo)
    assert orden is not None
    assert set(orden.model_dump()) == {
        "id_kit",
        "accion",
        "minutos",
        "estado_hidrico",
        "seq_ref",
        "ts_decision_ms",
    }
    assert (orden.id_kit, orden.seq_ref) == ("KIT_001", 1532)
    # sin una hora de historial el fog publica 0 minutos: 31.4 < 35 + 8 es vigilancia
    assert (orden.accion, orden.minutos, orden.estado_hidrico) == ("vigilar", 0, "vigilancia")
    lecturas = almacen.lecturas_desde(0)
    assert len(lecturas) == 1
    assert lecturas[0]["cuerpo"] == cuerpo.decode()
    assert lecturas[0]["bytes_json"] == len(cuerpo)
    assert lecturas[0]["hum20"] == 31.4
    decisiones = almacen.decisiones_desde(0)
    assert [(d["seq_ref"], d["accion"], d["origen"]) for d in decisiones] == [
        (1532, "vigilar", "fog")
    ]
    estado = monitor.obtener("KIT_001")
    assert estado is not None and estado.online
    assert almacen.contador("lecturas_aceptadas") == 1


@pytest.mark.parametrize(
    "cambios",
    [{"VWC_20cm_%": 140.0}, {"T_soil_C": "caliente"}, {"id_kit": "KIT_002"}],
)
def test_lectura_invalida_se_descarta_sin_orden(
    procesador: ProcesadorMensajes,
    almacen: Almacen,
    crear_lectura: Fabrica,
    carga: Carga,
    cambios: dict[str, Any],
) -> None:
    """una lectura invalida no genera orden ni se guarda.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.
        cambios: alteracion que invalida la lectura (rango, tipo o kit ajeno al topico).

    que hace:
        procesa la lectura alterada y revisa que solo suba el contador de descartadas.

    retorna:
        nada.
    """
    assert procesador.procesar_lectura("KIT_001", carga(crear_lectura(**cambios))) is None
    assert almacen.lecturas_desde(0) == []
    assert almacen.decisiones_desde(0) == []
    assert almacen.contador("lecturas_descartadas") == 1


def test_lectura_sin_campo_se_descarta(
    procesador: ProcesadorMensajes, almacen: Almacen, crear_lectura: Fabrica, carga: Carga
) -> None:
    """una lectura con un campo faltante se descarta completa.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.

    que hace:
        quita la tension a 20 cm y procesa.

    retorna:
        nada.
    """
    lectura = crear_lectura()
    del lectura["SWT_20cm_cBar"]
    assert procesador.procesar_lectura("KIT_001", carga(lectura)) is None
    assert almacen.contador("lecturas_descartadas") == 1


def test_modo_nube_usa_la_decision_remota_y_cae_al_fog(
    almacen: Almacen, monitor: MonitorKits, crear_lectura: Fabrica, carga: Carga
) -> None:
    """en modo nube usa la decision remota y, si falla, decide el fog.

    parametros:
        almacen: base sqlite temporal.
        monitor: monitor de kits.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.

    que hace:
        usa un decisor falso que responde una vez y luego falla.

    retorna:
        nada.
    """
    respuestas: list[Decision | None] = [
        Decision("regar", 9, "bajo", "ninguna", "decision tomada en la nube", origen="nube"),
        None,
    ]

    def decisor(_lectura: Lectura) -> Decision | None:
        """devuelve la siguiente respuesta preparada.

        parametros:
            _lectura: lectura recibida (no se usa).

        que hace:
            simula a la nube: primero decide y despues falla.

        retorna:
            la decision remota o none.
        """
        return respuestas.pop(0)

    procesador = ProcesadorMensajes(almacen, MotorDecision("palta"), monitor, decisor)
    primera = procesador.procesar_lectura("KIT_001", carga(crear_lectura(seq=1)))
    segunda = procesador.procesar_lectura("KIT_001", carga(crear_lectura(seq=2)))
    assert primera is not None and (primera.accion, primera.minutos) == ("regar", 9)
    assert segunda is not None and (segunda.accion, segunda.minutos) == ("vigilar", 0)
    assert [d["origen"] for d in almacen.decisiones_desde(0)] == ["nube", "fog"]
    # la latencia se etiqueta con quien decidio cada seq, no con el modo configurado
    for seq in (1, 2):
        metrica = {
            "id_kit": "KIT_001",
            "seq_ref": seq,
            "rtt_ms": 100 + seq,
            "ts_envio_ms": 1,
            "ts_recepcion_ms": 2,
        }
        assert procesador.procesar_metrica("KIT_001", json.dumps(metrica).encode())
    filas = almacen.consultar("SELECT seq_ref, modo_decision FROM metricas_rtt ORDER BY id")
    assert [(f["seq_ref"], f["modo_decision"]) for f in filas] == [(1, "nube"), (2, "fog")]


def test_metrica_de_latencia_se_guarda(
    procesador: ProcesadorMensajes, almacen: Almacen, crear_lectura: Fabrica, carga: Carga
) -> None:
    """guarda las metricas rtt validas con el origen de su decision y descarta las invalidas.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.

    que hace:
        procesa la lectura y la metrica de ejemplo del contrato, una metrica de
        un seq que el fog nunca decidio y otra sin rtt.

    retorna:
        nada.
    """
    assert procesador.procesar_lectura("KIT_001", carga(crear_lectura())) is not None
    metrica = {
        "id_kit": "KIT_001",
        "seq_ref": 1532,
        "rtt_ms": 57,
        "ts_envio_ms": 1764370000123,
        "ts_recepcion_ms": 1764370000180,
    }
    assert procesador.procesar_metrica("KIT_001", json.dumps(metrica).encode())
    huerfana = {**metrica, "seq_ref": 9999, "rtt_ms": 61}
    assert procesador.procesar_metrica("KIT_001", json.dumps(huerfana).encode())
    assert not procesador.procesar_metrica("KIT_001", b'{"id_kit": "KIT_001"}')
    filas = almacen.consultar("SELECT rtt_ms, modo_decision FROM metricas_rtt ORDER BY id")
    assert [(f["rtt_ms"], f["modo_decision"]) for f in filas] == [
        (57, "fog"),
        (61, "desconocido"),
    ]


def test_despacho_por_topico_publica_la_orden(
    procesador: ProcesadorMensajes,
    almacen: Almacen,
    monitor: MonitorKits,
    crear_lectura: Fabrica,
    carga: Carga,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """el consumidor enruta por topico y publica la orden con qos 1.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        monitor: monitor de kits.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.
        monkeypatch: utilidad para sustituir la publicacion mqtt.

    que hace:
        despacha una lectura, un last will y un topico ajeno sin conectar al
        broker, capturando lo que se publicaria.

    retorna:
        nada.
    """
    consumidor = ConsumidorMqtt("localhost", 1883, procesador, almacen, "prueba")
    publicados: list[tuple[str, dict[str, Any], int]] = []
    monkeypatch.setattr(
        consumidor._cliente,
        "publish",
        lambda topico, cuerpo, qos=0: publicados.append((topico, json.loads(cuerpo), qos)),
    )
    consumidor.despachar("andesgrow/KIT_001/lectura", carga(crear_lectura()))
    consumidor.despachar("andesgrow/KIT_002/estado", b"offline")
    consumidor.despachar("otro/KIT_001/lectura", carga(crear_lectura()))
    assert len(publicados) == 1
    topico, orden, qos = publicados[0]
    assert (topico, qos, orden["seq_ref"]) == ("andesgrow/KIT_001/orden", 1, 1532)
    assert almacen.contador("ordenes_publicadas") == 1
    caido = monitor.obtener("KIT_002")
    assert caido is not None and caido.estado_mqtt == "offline" and not caido.online


def _hora_de_lecturas(
    procesador: ProcesadorMensajes,
    reloj_ms: RelojFalso,
    crear_lectura: Fabrica,
    carga: Carga,
    intrusa: dict[str, Any],
) -> list[Any]:
    """publica una hora de lecturas secas de KIT_001 con una lectura intrusa en medio.

    parametros:
        procesador: procesador de mensajes.
        reloj_ms: reloj falso en milisegundos, que avanza 5 minutos por lectura.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.
        intrusa: cambios de la lectura defectuosa que se intercala.

    que hace:
        envia 13 lecturas con el timestamp del reloj del fog y, tras la sexta,
        la lectura intrusa.

    retorna:
        las ordenes obtenidas (none donde la lectura se descarto), con la de
        la intrusa en la posicion 6.
    """
    ordenes = []
    for paso in range(13):
        seco = {"VWC_20cm_%": 15.0, "VWC_40cm_%": 20.0, "SWT_20cm_cBar": 72.0}
        lectura = crear_lectura(seq=paso, timestamp=iso_lima(int(reloj_ms())), **seco)
        ordenes.append(procesador.procesar_lectura("KIT_001", carga(lectura)))
        if paso == 5:
            defectuosa = crear_lectura(seq=500, **seco, **intrusa)
            ordenes.append(procesador.procesar_lectura("KIT_001", carga(defectuosa)))
        reloj_ms.avanzar(300_000)
    return ordenes


def test_timestamp_con_zona_se_descarta_y_el_kit_sigue(
    procesador: ProcesadorMensajes,
    almacen: Almacen,
    reloj_ms: RelojFalso,
    crear_lectura: Fabrica,
    carga: Carga,
    modelo_pequeno: RandomForestRegressor,
) -> None:
    """una lectura con zona se descarta y no deja al kit sin ordenes.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.
        modelo_pequeno: bosque pequeno que reemplaza al modelo real.

    que hace:
        intercala una lectura con sufijo z en una hora de lecturas y revisa
        que las siguientes generan orden y que el modelo llega a decidir.

    retorna:
        nada.
    """
    ordenes = _hora_de_lecturas(
        procesador, reloj_ms, crear_lectura, carga, {"timestamp": "2026-11-28T23:59:59Z"}
    )
    assert ordenes[6] is None
    assert all(orden is not None for i, orden in enumerate(ordenes) if i != 6)
    assert almacen.contador("lecturas_descartadas") == 1
    assert (ordenes[-1].accion, ordenes[-1].estado_hidrico) == ("regar", "critico")


def test_reloj_adelantado_del_nodo_no_bloquea_el_historial(
    procesador: ProcesadorMensajes,
    almacen: Almacen,
    reloj_ms: RelojFalso,
    crear_lectura: Fabrica,
    carga: Carga,
    modelo_pequeno: RandomForestRegressor,
) -> None:
    """una lectura con fecha futura se acepta, pero entra al historial con la hora del fog.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.
        modelo_pequeno: bosque pequeno que reemplaza al modelo real.

    que hace:
        intercala una lectura del ano 2036 en una hora de lecturas: se guarda
        con su timestamp original, genera orden y el modelo decide al final.

    retorna:
        nada.
    """
    ordenes = _hora_de_lecturas(
        procesador, reloj_ms, crear_lectura, carga, {"timestamp": "2036-01-01T00:00:00"}
    )
    assert all(orden is not None for orden in ordenes)
    assert almacen.contador("lecturas_reloj_corregido") == 1
    assert almacen.contador("lecturas_descartadas") == 0
    guardadas = [fila["timestamp"] for fila in almacen.lecturas_desde(0)]
    assert "2036-01-01T00:00:00" in guardadas
    assert (ordenes[-1].accion, ordenes[-1].estado_hidrico) == ("regar", "critico")
    ultima = almacen.decisiones_desde(0)[-1]
    assert not ultima["mensaje"].startswith("recopilando")


def test_historial_se_restaura_de_sqlite_tras_un_reinicio(
    procesador: ProcesadorMensajes,
    almacen: Almacen,
    monitor: MonitorKits,
    reloj_ms: RelojFalso,
    crear_lectura: Fabrica,
    carga: Carga,
    modelo_pequeno: RandomForestRegressor,
) -> None:
    """tras reiniciar fog-inferencia el modelo decide desde la primera lectura.

    parametros:
        procesador: procesador de mensajes con el motor original.
        almacen: base sqlite temporal, que sobrevive al reinicio.
        monitor: monitor de kits.
        reloj_ms: reloj falso en milisegundos.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.
        modelo_pequeno: bosque pequeno que reemplaza al modelo real.

    que hace:
        guarda una hora de lecturas, crea un motor nuevo sin historial, lo
        restaura con restaurar_historial y procesa una lectura mas; compara
        con un motor sin restaurar, que sigue juntando historial.

    retorna:
        nada.
    """
    _hora_de_lecturas(procesador, reloj_ms, crear_lectura, carga, {"T_soil_C": 18.3})
    seco = {"VWC_20cm_%": 15.0, "VWC_40cm_%": 20.0, "SWT_20cm_cBar": 72.0}
    nueva = crear_lectura(seq=900, timestamp=iso_lima(int(reloj_ms())), **seco)

    vacio = MotorDecision("palta")
    assert vacio.decidir(Lectura.model_validate(nueva)).mensaje.startswith("recopilando")

    motor = MotorDecision("palta")
    restauradas = restaurar_historial(motor, almacen, int(reloj_ms()))
    assert restauradas == {"KIT_001": 13}
    reiniciado = ProcesadorMensajes(almacen, motor, monitor, reloj_ms=lambda: int(reloj_ms()))
    orden = reiniciado.procesar_lectura("KIT_001", carga(nueva))
    assert orden is not None and (orden.accion, orden.estado_hidrico) == ("regar", "critico")
    assert not almacen.decisiones_desde(0)[-1]["mensaje"].startswith("recopilando")


def test_restaurar_historial_ignora_lecturas_de_mas_de_una_hora(
    procesador: ProcesadorMensajes,
    almacen: Almacen,
    reloj_ms: RelojFalso,
    crear_lectura: Fabrica,
    carga: Carga,
) -> None:
    """las lecturas guardadas hace mas de 60 minutos no vuelven al historial.

    parametros:
        procesador: procesador de mensajes.
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.
        crear_lectura: fabrica de lecturas validas.
        carga: serializador a bytes json.

    que hace:
        guarda una lectura, adelanta el reloj dos horas y restaura.

    retorna:
        nada.
    """
    lectura = crear_lectura(timestamp=iso_lima(int(reloj_ms())))
    assert procesador.procesar_lectura("KIT_001", carga(lectura)) is not None
    reloj_ms.avanzar(2 * 3_600_000)
    assert restaurar_historial(MotorDecision("palta"), almacen, int(reloj_ms())) == {}
