"""pruebas de deteccion de kit caido.

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    comprueba que un kit se marca caido tras 3 ciclos sin lecturas o con el
    last will offline, y que vuelve a online al reportar.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

from comun.almacen import Almacen
from inferencia.app.decision import Decision
from inferencia.app.estado import MonitorKits
from inferencia.app.schemas import Lectura

from .conftest import LECTURA_BASE, RelojFalso

KITS = ("KIT_001", "KIT_002", "KIT_003")
REGAR = Decision("regar", 12, "bajo", "media", "regar 12 min")
CICLO_MS = 10_000


def _monitor(almacen: Almacen, reloj_ms: RelojFalso) -> MonitorKits:
    """crea un monitor con ciclos de 10 s y limite de 3 ciclos.

    parametros:
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        arma el monitor con los tres kits esperados.

    retorna:
        el monitor.
    """
    return MonitorKits(almacen, KITS, ciclo_s=10, ciclos_caida=3, reloj_ms=lambda: int(reloj_ms()))


def _reportar(monitor: MonitorKits, id_kit: str, reloj_ms: RelojFalso) -> None:
    """registra una lectura valida de un kit en el instante actual.

    parametros:
        monitor: monitor de kits.
        id_kit: kit que reporta.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        valida la lectura base para ese kit y la registra con decision regar.

    retorna:
        nada.
    """
    lectura = Lectura.model_validate({**LECTURA_BASE, "id_kit": id_kit})
    monitor.registrar(lectura, REGAR, int(reloj_ms()))


def test_kit_sin_lecturas_arranca_en_revisar(almacen: Almacen, reloj_ms: RelojFalso) -> None:
    """un kit esperado que nunca reporto figura caido con estado revisar.

    parametros:
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        crea el monitor y revisa el estado inicial en memoria y en sqlite.

    retorna:
        nada.
    """
    monitor = _monitor(almacen, reloj_ms)
    estados = monitor.todos()
    assert [e.id_kit for e in estados] == list(KITS)
    assert all(not e.online and e.decision.estado_hidrico == "revisar" for e in estados)
    fila = almacen.estados_kits()["KIT_002"]
    assert (fila["online"], fila["accion"], fila["estado_hidrico"]) == (0, "revisar", "revisar")


def test_kit_cae_tras_tres_ciclos_sin_lecturas(almacen: Almacen, reloj_ms: RelojFalso) -> None:
    """un kit pasa a caido cuando supera 3 ciclos de 10 s sin lecturas.

    parametros:
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        dos kits reportan; uno sigue reportando y el otro calla. se revisa
        justo en el limite y un instante despues.

    retorna:
        nada.
    """
    monitor = _monitor(almacen, reloj_ms)
    _reportar(monitor, "KIT_001", reloj_ms)
    _reportar(monitor, "KIT_002", reloj_ms)
    for _ in range(3):
        reloj_ms.avanzar(CICLO_MS)
        _reportar(monitor, "KIT_001", reloj_ms)
        assert monitor.revisar() == []
    reloj_ms.avanzar(1)
    assert monitor.revisar() == ["KIT_002"]
    assert monitor.revisar() == []
    caido, vivo = monitor.obtener("KIT_002"), monitor.obtener("KIT_001")
    assert caido is not None and vivo is not None
    assert (caido.online, caido.decision.accion, caido.decision.estado_hidrico) == (
        False,
        "revisar",
        "revisar",
    )
    assert vivo.online and vivo.decision.accion == "regar"
    fila = almacen.estados_kits()["KIT_002"]
    assert (fila["online"], fila["accion"], fila["minutos"]) == (0, "revisar", 0)
    decisiones = almacen.decisiones_desde(0)
    assert [(d["id_kit"], d["accion"], d["seq_ref"]) for d in decisiones] == [
        ("KIT_002", "revisar", None)
    ]


def test_last_will_offline_marca_caido_de_inmediato(almacen: Almacen, reloj_ms: RelojFalso) -> None:
    """el last will offline marca el kit como caido sin esperar los 3 ciclos.

    parametros:
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        un kit reporta, llega su last will y luego vuelve a reportar.

    retorna:
        nada.
    """
    monitor = _monitor(almacen, reloj_ms)
    _reportar(monitor, "KIT_003", reloj_ms)
    monitor.registrar_estado_mqtt("KIT_003", "offline")
    caido = monitor.obtener("KIT_003")
    assert caido is not None
    assert (caido.online, caido.estado_mqtt, caido.decision.accion) == (False, "offline", "revisar")
    reloj_ms.avanzar(CICLO_MS)
    _reportar(monitor, "KIT_003", reloj_ms)
    recuperado = monitor.obtener("KIT_003")
    assert recuperado is not None
    assert (recuperado.online, recuperado.estado_mqtt) == (True, "online")
    assert almacen.estados_kits()["KIT_003"]["online"] == 1


def test_reinicio_del_fog_no_da_falsa_alarma(almacen: Almacen, reloj_ms: RelojFalso) -> None:
    """tras reiniciar el fog el plazo de caida cuenta desde el arranque.

    parametros:
        almacen: base sqlite temporal.
        reloj_ms: reloj falso en milisegundos.

    que hace:
        un kit reporta, el fog queda apagado 5 minutos y se crea un monitor
        nuevo sobre la misma base.

    retorna:
        nada.
    """
    _reportar(_monitor(almacen, reloj_ms), "KIT_001", reloj_ms)
    reloj_ms.avanzar(300_000)
    reiniciado = _monitor(almacen, reloj_ms)
    recuperado = reiniciado.obtener("KIT_001")
    assert recuperado is not None and recuperado.online
    assert recuperado.decision.accion == "regar"
    assert reiniciado.revisar() == []
    reloj_ms.avanzar(3 * CICLO_MS + 1)
    assert reiniciado.revisar() == ["KIT_001"]
