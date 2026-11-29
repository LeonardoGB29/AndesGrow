"""pruebas del armado de lotes (contrato, seccion 6.1).

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    comprueba promedios, ultima decision, kit caido, bytes crudos, cursores y
    el modo crudo del experimento e2.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from comun.almacen import Almacen
from sync.app.cola import Cola
from sync.app.lotes import RUTA_LOTES, cerrar_ventana, encolar_crudas

Fabrica = Callable[..., dict[str, Any]]
KITS = ("KIT_001", "KIT_002", "KIT_003")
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


def _guardar(almacen: Almacen, lectura: dict[str, Any]) -> int:
    """guarda una lectura como lo haria fog-inferencia.

    parametros:
        almacen: base sqlite temporal.
        lectura: lectura del contrato.

    que hace:
        serializa la lectura y la inserta con su tamano en bytes.

    retorna:
        los bytes json de la lectura guardada.
    """
    cuerpo = json.dumps(lectura)
    almacen.guardar_lectura(lectura, cuerpo, recibido_ms=1)
    return len(cuerpo.encode())


def _decidir(almacen: Almacen, id_kit: str, accion: str, minutos: int, estado: str) -> None:
    """registra una decision y el estado online del kit.

    parametros:
        almacen: base sqlite temporal.
        id_kit: kit de la decision.
        accion: accion decidida.
        minutos: minutos de riego.
        estado: estado hidrico.

    que hace:
        inserta la decision y actualiza estado_kits como lo hace el monitor.

    retorna:
        nada.
    """
    almacen.guardar_decision(id_kit, 1, accion, minutos, estado, 1, "fog")
    almacen.guardar_estado_kit(id_kit, True, "online", 1, accion, minutos, estado, 1)


def _ventana_de_ejemplo(almacen: Almacen, crear_lectura: Fabrica) -> int:
    """llena una ventana: kit 1 con tres lecturas, kit 2 con una y kit 3 caido.

    parametros:
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.

    que hace:
        guarda lecturas, decisiones y estados representativos.

    retorna:
        la suma de bytes json de las lecturas guardadas.
    """
    total = 0
    for seq, (hum20, hum40, tension, temp) in enumerate(
        [(30.0, 38.0, 40.0, 21.0), (31.0, 38.5, 42.0, 21.5), (32.5, 39.0, 43.1, 22.0)]
    ):
        lectura = crear_lectura(
            seq=seq,
            **{
                "VWC_20cm_%": hum20,
                "VWC_40cm_%": hum40,
                "SWT_20cm_cBar": tension,
                "temperatura_ambiente": temp,
            },
        )
        total += _guardar(almacen, lectura)
    _decidir(almacen, "KIT_001", "vigilar", 0, "vigilancia")
    _decidir(almacen, "KIT_001", "regar", 12, "bajo")
    total += _guardar(almacen, crear_lectura(id_kit="KIT_002", **{"VWC_20cm_%": 50.0}))
    _decidir(almacen, "KIT_002", "no_regar", 0, "optimo")
    almacen.guardar_estado_kit("KIT_003", False, "offline", None, "revisar", 0, "revisar", 1)
    return total


def test_lote_cumple_el_contrato(almacen: Almacen, crear_lectura: Fabrica) -> None:
    """el lote tiene promedios, ultima decision, kit caido y bytes correctos.

    parametros:
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.

    que hace:
        cierra la ventana de ejemplo y compara el lote encolado campo por campo.

    retorna:
        nada.
    """
    bytes_crudos = _ventana_de_ejemplo(almacen, crear_lectura)
    cola = Cola(almacen)
    lote_id = cerrar_ventana(almacen, cola, "pi-01", KITS, 60, "2026-12-01T10:16:00")
    assert lote_id == "pi-01-000001"
    (elemento,) = cola.pendientes()
    assert (elemento.clave, elemento.ruta) == (lote_id, RUTA_LOTES)
    lote = json.loads(elemento.cuerpo)
    assert set(lote) == {
        "lote_id",
        "fog_id",
        "ventana_s",
        "creado",
        "kits",
        "bytes_crudos_equivalentes",
    }
    assert (lote["lote_id"], lote["fog_id"], lote["ventana_s"]) == (lote_id, "pi-01", 60)
    assert lote["creado"] == "2026-12-01T10:16:00"
    assert lote["bytes_crudos_equivalentes"] == bytes_crudos
    kit1, kit2, kit3 = lote["kits"]
    assert all(set(kit) == CAMPOS_KIT for kit in lote["kits"])
    assert kit1 == {
        "id_kit": "KIT_001",
        "n_lecturas": 3,
        "hum20_prom": 31.17,
        "hum40_prom": 38.5,
        "tension20_prom": 41.7,
        "temp_prom": 21.5,
        "accion": "regar",
        "minutos": 12,
        "estado_hidrico": "bajo",
        "online": True,
    }
    assert (kit2["n_lecturas"], kit2["hum20_prom"], kit2["accion"]) == (1, 50.0, "no_regar")
    assert kit3 == {
        "id_kit": "KIT_003",
        "n_lecturas": 0,
        "hum20_prom": None,
        "hum40_prom": None,
        "tension20_prom": None,
        "temp_prom": None,
        "accion": "revisar",
        "minutos": 0,
        "estado_hidrico": "revisar",
        "online": False,
    }


def test_cada_lectura_entra_en_un_solo_lote(almacen: Almacen, crear_lectura: Fabrica) -> None:
    """los cursores evitan repetir lecturas y el contador de lote es persistente.

    parametros:
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.

    que hace:
        cierra dos ventanas seguidas, la segunda sin lecturas nuevas y con
        una cola nueva, como tras reiniciar fog-sync.

    retorna:
        nada.
    """
    _ventana_de_ejemplo(almacen, crear_lectura)
    cerrar_ventana(almacen, Cola(almacen), "pi-01", KITS, 60, "2026-12-01T10:16:00")
    cola = Cola(almacen)
    segundo_id = cerrar_ventana(almacen, cola, "pi-01", KITS, 60, "2026-12-01T10:17:00")
    assert segundo_id == "pi-01-000002"
    primero, segundo = (json.loads(e.cuerpo) for e in cola.pendientes())
    assert sum(kit["n_lecturas"] for kit in primero["kits"]) == 4
    assert segundo["bytes_crudos_equivalentes"] == 0
    kit1 = segundo["kits"][0]
    # sin lecturas en la ventana pero todavia online: conserva la ultima decision conocida
    assert (kit1["n_lecturas"], kit1["hum20_prom"], kit1["online"]) == (0, None, True)
    assert (kit1["accion"], kit1["minutos"], kit1["estado_hidrico"]) == ("regar", 12, "bajo")
    assert all(re.fullmatch(r"pi-01-\d{6}", lote["lote_id"]) for lote in (primero, segundo))


def test_kit_no_esperado_con_lecturas_se_incluye(almacen: Almacen, crear_lectura: Fabrica) -> None:
    """un kit que reporta sin estar en la lista de esperados entra al lote.

    parametros:
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.

    que hace:
        guarda una lectura de KIT_009 y cierra la ventana con un solo kit esperado.

    retorna:
        nada.
    """
    _guardar(almacen, crear_lectura(id_kit="KIT_009"))
    cola = Cola(almacen)
    cerrar_ventana(almacen, cola, "pi-01", ("KIT_001",), 60, "2026-12-01T10:16:00")
    lote = json.loads(cola.pendientes()[0].cuerpo)
    resumen = {kit["id_kit"]: (kit["n_lecturas"], kit["online"]) for kit in lote["kits"]}
    assert resumen == {"KIT_001": (0, False), "KIT_009": (1, True)}


def test_sin_kits_no_se_arma_lote(almacen: Almacen) -> None:
    """si no hay kits esperados ni lecturas no se encola nada.

    parametros:
        almacen: base sqlite temporal.

    que hace:
        cierra una ventana vacia sin kits configurados.

    retorna:
        nada.
    """
    cola = Cola(almacen)
    assert cerrar_ventana(almacen, cola, "pi-01", (), 60, "2026-12-01T10:16:00") is None
    assert cola.contar() == 0


def test_modo_crudo_encola_cada_lectura(almacen: Almacen, crear_lectura: Fabrica) -> None:
    """en modo crudo cada lectura se encola una vez para post /lecturas.

    parametros:
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.

    que hace:
        guarda dos lecturas, las encola crudas y repite sin lecturas nuevas.

    retorna:
        nada.
    """
    for seq in (1, 2):
        _guardar(almacen, crear_lectura(seq=seq))
    cola = Cola(almacen)
    assert encolar_crudas(almacen, cola, "pi-01") == 2
    assert encolar_crudas(almacen, cola, "pi-01") == 0
    pendientes = cola.pendientes()
    assert [e.ruta for e in pendientes] == ["/lecturas", "/lecturas"]
    cuerpos = [json.loads(e.cuerpo) for e in pendientes]
    assert [c["seq"] for c in cuerpos] == [1, 2]
    assert all(c["fog_id"] == "pi-01" and c["VWC_20cm_%"] == 31.4 for c in cuerpos)


def test_kit_callado_se_reporta_caido_aunque_inferencia_no_lo_marque(
    almacen: Almacen, crear_lectura: Fabrica
) -> None:
    """un kit sin lecturas en la ventana y callado mas alla del limite va con online false.

    parametros:
        almacen: base sqlite temporal.
        crear_lectura: fabrica de lecturas validas.

    que hace:
        deja tres kits marcados online en estado_kits, como si fog-inferencia
        se hubiera detenido: uno callado hace mucho, otro con lectura reciente
        fuera de la ventana y otro con lecturas en la ventana.

    retorna:
        nada.
    """
    almacen.guardar_estado_kit("KIT_001", True, "online", 1_000, "regar", 12, "bajo", 1_000)
    almacen.guardar_estado_kit("KIT_002", True, "online", 9_000, "vigilar", 0, "vigilancia", 9_000)
    almacen.guardar_estado_kit("KIT_003", True, "online", 1_000, "no_regar", 0, "optimo", 1_000)
    _guardar(almacen, crear_lectura(id_kit="KIT_003"))
    cola = Cola(almacen)
    cerrar_ventana(almacen, cola, "pi-01", KITS, 60, "2026-12-01T10:16:00", limite_caida_ms=5_000)
    kit1, kit2, kit3 = json.loads(cola.pendientes()[0].cuerpo)["kits"]
    assert (kit1["n_lecturas"], kit1["online"]) == (0, False)
    assert (kit1["accion"], kit1["minutos"], kit1["estado_hidrico"]) == ("revisar", 0, "revisar")
    assert (kit2["n_lecturas"], kit2["online"], kit2["accion"]) == (0, True, "vigilar")
    assert (kit3["n_lecturas"], kit3["online"], kit3["accion"]) == (1, True, "no_regar")
