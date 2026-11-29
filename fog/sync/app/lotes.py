"""armado de lotes por ventana (contrato, seccion 6.1) y modo crudo de e2.

parametros:
    ninguno.

que hace:
    las lecturas y decisiones se leen de sqlite con cursores persistentes, de modo
    que cada lectura entra en un solo lote aunque fog-sync se reinicie. un kit
    sin lecturas en la ventana y callado mas de CICLO_S * CICLOS_CAIDA se
    reporta caido aunque fog-inferencia no haya llegado a marcarlo.

retorna:
    nada; define resumir_kit, armar_lote, cerrar_ventana y encolar_crudas.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from comun.almacen import Almacen

from .cola import Cola

RUTA_LOTES, RUTA_LECTURAS = "/lotes", "/lecturas"
CURSOR_LECTURAS, CURSOR_DECISIONES = "cursor_lecturas", "cursor_decisiones"
REVISAR = {"accion": "revisar", "minutos": 0, "estado_hidrico": "revisar"}
SIN_DECISION = {"accion": "vigilar", "minutos": 0, "estado_hidrico": "vigilancia"}
# campo del lote -> columna de la tabla lecturas que se promedia
PROMEDIOS = {
    "hum20_prom": "hum20",
    "hum40_prom": "hum40",
    "tension20_prom": "tension20",
    "temp_prom": "temp_ambiente",
}

Fila = Mapping[str, Any]


def _promedio(lecturas: Sequence[Fila], columna: str) -> float | None:
    """promedia una medida de las lecturas de un kit.

    parametros:
        lecturas: lecturas del kit en la ventana.
        columna: columna de la tabla lecturas a promediar.

    que hace:
        calcula la media y la redondea a 2 decimales.

    retorna:
        el promedio, o none si no hay lecturas.
    """
    if not lecturas:
        return None
    return round(sum(float(fila[columna]) for fila in lecturas) / len(lecturas), 2)


def _en_linea(lecturas: Sequence[Fila], estado: Fila | None, limite_caida_ms: int | None) -> bool:
    """decide si un kit cuenta como online en el lote.

    parametros:
        lecturas: lecturas validas del kit en la ventana.
        estado: fila de estado_kits del kit, si existe.
        limite_caida_ms: instante mas antiguo admitido para la ultima lectura
            de un kit sin lecturas en la ventana; none desactiva la comprobacion.

    que hace:
        parte de lo que marco fog-inferencia en estado_kits. ademas, si el kit
        no tuvo lecturas en la ventana y su ultima lectura es anterior al
        limite, lo da por caido aunque estado_kits diga online: cubre el caso
        en que fog-inferencia esta detenido o colgado y no llego a marcarlo.

    retorna:
        true si el kit se reporta online.
    """
    if estado is None:
        return bool(lecturas)
    if not estado["online"]:
        return False
    if lecturas or limite_caida_ms is None:
        return True
    ultima = estado["ultima_lectura_ms"]
    return ultima is not None and int(ultima) >= limite_caida_ms


def resumir_kit(
    id_kit: str,
    lecturas: Sequence[Fila],
    decision: Fila | None,
    estado: Fila | None,
    limite_caida_ms: int | None = None,
) -> dict[str, Any]:
    """resume la ventana de un kit para el lote.

    parametros:
        id_kit: identificador del kit.
        lecturas: lecturas validas del kit en la ventana.
        decision: ultima decision del kit en la ventana, si hubo.
        estado: fila de estado_kits del kit, si existe.
        limite_caida_ms: instante limite de la ultima lectura para seguir
            considerando online a un kit sin lecturas en la ventana.

    que hace:
        calcula los promedios y elige la decision: revisar si el kit esta
        caido, la ultima de la ventana si hubo, o la ultima conocida.

    retorna:
        el elemento de kits del lote, con promedios null si no hubo lecturas.
    """
    online = _en_linea(lecturas, estado, limite_caida_ms)
    ultima = (decision or estado or SIN_DECISION) if online else REVISAR
    return {
        "id_kit": id_kit,
        "n_lecturas": len(lecturas),
        **{campo: _promedio(lecturas, columna) for campo, columna in PROMEDIOS.items()},
        "accion": ultima["accion"],
        "minutos": int(ultima["minutos"]),
        "estado_hidrico": ultima["estado_hidrico"],
        "online": online,
    }


def armar_lote(
    lecturas: Sequence[Fila],
    decisiones: Sequence[Fila],
    estados: Mapping[str, Fila],
    kits: Iterable[str],
    fog_id: str,
    lote_id: str,
    ventana_s: int,
    creado: str,
    limite_caida_ms: int | None = None,
) -> dict[str, Any]:
    """arma el lote de una ventana para enviarlo a la nube.

    parametros:
        lecturas: lecturas validadas de la ventana, de todos los kits.
        decisiones: decisiones registradas en la ventana, en orden.
        estados: ultimo estado conocido por kit (tabla estado_kits).
        kits: kits esperados; se incluyen aunque no tengan lecturas.
        fog_id: identificador del nodo fog que genera el lote.
        lote_id: identificador unico del lote ({fog_id}-{contador}).
        ventana_s: duracion de la ventana en segundos.
        creado: cierre de la ventana, iso en hora de lima.
        limite_caida_ms: instante limite de la ultima lectura para seguir
            considerando online a un kit sin lecturas en la ventana.

    que hace:
        agrupa por id_kit, calcula promedios, toma la ultima decision de cada
        kit y suma los bytes json de las lecturas crudas.

    retorna:
        el lote del contrato, listo para guardarse en la cola.
    """
    por_kit: dict[str, list[Fila]] = {id_kit: [] for id_kit in kits}
    for lectura in lecturas:
        por_kit.setdefault(lectura["id_kit"], []).append(lectura)
    ultima_decision = {decision["id_kit"]: decision for decision in decisiones}
    return {
        "lote_id": lote_id,
        "fog_id": fog_id,
        "ventana_s": ventana_s,
        "creado": creado,
        "kits": [
            resumir_kit(
                id_kit,
                por_kit[id_kit],
                ultima_decision.get(id_kit),
                estados.get(id_kit),
                limite_caida_ms,
            )
            for id_kit in sorted(por_kit)
        ],
        "bytes_crudos_equivalentes": sum(int(lectura["bytes_json"]) for lectura in lecturas),
    }


def _avanzar_cursores(
    almacen: Almacen, lecturas: Sequence[Fila], decisiones: Sequence[Fila]
) -> None:
    """mueve los cursores hasta lo ultimo procesado.

    parametros:
        almacen: base sqlite compartida.
        lecturas: lecturas recien procesadas.
        decisiones: decisiones recien procesadas.

    que hace:
        guarda el id de la ultima lectura y de la ultima decision.

    retorna:
        nada.
    """
    if lecturas:
        almacen.fijar_contador(CURSOR_LECTURAS, int(lecturas[-1]["id"]))
    if decisiones:
        almacen.fijar_contador(CURSOR_DECISIONES, int(decisiones[-1]["id"]))


def cerrar_ventana(
    almacen: Almacen,
    cola: Cola,
    fog_id: str,
    kits: Iterable[str],
    ventana_s: int,
    creado: str,
    limite_caida_ms: int | None = None,
) -> str | None:
    """cierra una ventana: arma el lote y lo deja pendiente en la cola.

    parametros:
        almacen: base sqlite compartida.
        cola: cola offline donde se guarda el lote.
        fog_id: identificador del nodo fog.
        kits: kits esperados en la parcela.
        ventana_s: duracion de la ventana en segundos.
        creado: cierre de la ventana, iso en hora de lima.
        limite_caida_ms: instante (ahora menos CICLO_S * CICLOS_CAIDA) antes
            del cual un kit sin lecturas en la ventana se reporta caido.

    que hace:
        en una sola transaccion lee lo nuevo desde los cursores, arma el lote,
        lo encola y avanza los cursores, para no perder ni repetir lecturas.

    retorna:
        el lote_id encolado, o none si no hay ningun kit que reportar.
    """
    kits = tuple(kits)
    with almacen.transaccion():
        lecturas = [dict(f) for f in almacen.lecturas_desde(almacen.contador(CURSOR_LECTURAS))]
        decisiones = [
            dict(f) for f in almacen.decisiones_desde(almacen.contador(CURSOR_DECISIONES))
        ]
        if not kits and not lecturas:
            return None
        estados = {id_kit: dict(fila) for id_kit, fila in almacen.estados_kits().items()}
        lote_id = cola.siguiente_lote_id(fog_id)
        lote = armar_lote(
            lecturas, decisiones, estados, kits, fog_id, lote_id, ventana_s, creado, limite_caida_ms
        )
        cola.encolar(lote_id, RUTA_LOTES, json.dumps(lote, separators=(",", ":")))
        _avanzar_cursores(almacen, lecturas, decisiones)
    return lote_id


def encolar_crudas(almacen: Almacen, cola: Cola, fog_id: str) -> int:
    """encola cada lectura nueva para post /lecturas (experimento e2).

    parametros:
        almacen: base sqlite compartida.
        cola: cola offline.
        fog_id: identificador del nodo fog, que se agrega a cada lectura.

    que hace:
        toma las lecturas posteriores al cursor, les anade fog_id y las deja
        pendientes una por una; tambien avanza el cursor de decisiones.

    retorna:
        la cantidad de lecturas encoladas.
    """
    with almacen.transaccion():
        lecturas = [dict(f) for f in almacen.lecturas_desde(almacen.contador(CURSOR_LECTURAS))]
        decisiones = [
            dict(f) for f in almacen.decisiones_desde(almacen.contador(CURSOR_DECISIONES))
        ]
        for lectura in lecturas:
            cuerpo = {**json.loads(lectura["cuerpo"]), "fog_id": fog_id}
            clave = f"{fog_id}-cruda-{lectura['id']:08d}"
            cola.encolar(clave, RUTA_LECTURAS, json.dumps(cuerpo, separators=(",", ":")))
        _avanzar_cursores(almacen, lecturas, decisiones)
    return len(lecturas)
