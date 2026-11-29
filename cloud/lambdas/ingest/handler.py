"""lambda ingest de andesgrow.

que hace:
    atiende las rutas POST de la api: /lotes (lote por ventana del fog),
    /lecturas (lectura cruda, experimento e2) y /decidir (decision en la nube,
    experimento e1). todas exigen el header x-api-key.

    el lote se registra primero con una escritura condicional y queda marcado
    como procesado solo al final. si la lambda falla a la mitad, el reintento
    del fog encuentra el lote sin procesar y repite los pasos con la misma
    marca de tiempo, de modo que nada se pierde ni se duplica.
"""

from __future__ import annotations

import hmac
import os
from datetime import datetime
from typing import Any

from botocore.exceptions import ClientError

import alertas
import comun
import decision
import validacion

Marcas = dict[str, str]


def verificar_api_key(evento: comun.Evento) -> None:
    """comprueba el header x-api-key de la solicitud.

    parametros:
        evento: evento con payload v2.

    que hace:
        compara en tiempo constante la clave recibida con la variable API_KEY;
        si la variable esta vacia rechaza todo.

    retorna:
        nada; lanza ErrorSolicitud 401 si la clave falta o no coincide.
    """
    esperada = os.environ.get("API_KEY", "")
    cabeceras = {clave.lower(): valor for clave, valor in (evento.get("headers") or {}).items()}
    recibida = cabeceras.get("x-api-key", "")
    if not esperada or not hmac.compare_digest(recibida.encode(), esperada.encode()):
        raise comun.ErrorSolicitud(401, "api key ausente o incorrecta")


def marcas_de(instante: datetime) -> Marcas:
    """genera las marcas de tiempo con que se guarda un lote.

    parametros:
        instante: momento de recepcion en utc.

    que hace:
        formatea el instante con segundos (recibido) y con milisegundos (clave
        de la serie, para que dos lotes del mismo segundo no se pisen).

    retorna:
        dict con recibido y ts_serie.
    """
    return {"recibido": comun.iso_utc(instante), "ts_serie": comun.iso_utc(instante, milisegundos=True)}


def registrar_lote(lote: dict[str, Any]) -> Marcas | None:
    """registra el lote en la tabla lotes de forma idempotente.

    parametros:
        lote: lote validado.

    que hace:
        hace un PutItem condicional a attribute_not_exists(lote_id). si el lote
        ya existe y esta procesado es un duplicado; si existe sin procesar es un
        reintento tras un fallo parcial y se reutilizan sus marcas de tiempo.

    retorna:
        las marcas de tiempo a usar, o none si el lote es un duplicado.
        efecto secundario: crea el item del lote con procesado en falso.
    """
    marcas = marcas_de(comun.ahora())
    try:
        comun.tabla("TABLA_LOTES").put_item(
            Item=comun.a_decimal({**lote, **marcas, "procesado": False}),
            ConditionExpression="attribute_not_exists(lote_id)",
        )
    except ClientError as error:
        if error.response["Error"]["Code"] != "ConditionalCheckFailedException":
            raise
        return marcas_pendientes(lote["lote_id"])
    return marcas


def marcas_pendientes(lote_id: str) -> Marcas | None:
    """busca las marcas de un lote que ya estaba registrado.

    parametros:
        lote_id: identificador del lote.

    que hace:
        lee el item con lectura consistente y revisa si termino de procesarse.

    retorna:
        las marcas originales si el lote quedo a medias, o none si ya esta procesado.
    """
    item = comun.tabla("TABLA_LOTES").get_item(Key={"lote_id": lote_id}, ConsistentRead=True)["Item"]
    if item["procesado"]:
        return None
    return {"recibido": item["recibido"], "ts_serie": item["ts_serie"]}


def guardar_crudo(evento: comun.Evento, lote_id: str, recibido: str) -> None:
    """guarda en s3 el lote tal como llego.

    parametros:
        evento: evento original con el cuerpo crudo.
        lote_id: identificador del lote.
        recibido: marca de tiempo iso utc de recepcion.

    que hace:
        escribe lotes/fecha=YYYY-MM-DD/{lote_id}.json con la fecha de lima.

    retorna:
        nada. efecto secundario: crea o reemplaza el objeto en s3.
    """
    fecha = comun.fecha_lima(comun.desde_iso_utc(recibido))
    comun.cliente("s3").put_object(
        Bucket=os.environ["BUCKET_DATOS"],
        Key=f"lotes/fecha={fecha}/{lote_id}.json",
        Body=comun.texto_cuerpo(evento).encode("utf-8"),
        ContentType="application/json",
    )


def escribir_series(lote: dict[str, Any], marcas: Marcas) -> None:
    """escribe un punto por kit en la tabla series.

    parametros:
        lote: lote validado.
        marcas: marcas de tiempo del lote.

    que hace:
        guarda el resumen de cada kit con pk id_kit, sk ts y ttl a 30 dias.

    retorna:
        nada. efecto secundario: escribe en dynamodb.
    """
    vencimiento = comun.ttl_desde(comun.desde_iso_utc(marcas["recibido"]))
    with comun.tabla("TABLA_SERIES").batch_writer() as escritor:
        for kit in lote["kits"]:
            punto = {
                **kit,
                "ts": marcas["ts_serie"],
                "lote_id": lote["lote_id"],
                "ventana_s": lote["ventana_s"],
                "ttl": vencimiento,
            }
            escritor.put_item(Item=comun.a_decimal(punto))


def campos_de_estado(lote: dict[str, Any], kit: dict[str, Any], recibido: str) -> dict[str, Any]:
    """elige los campos del estado de un kit que deben actualizarse.

    parametros:
        lote: lote validado.
        kit: resumen del kit dentro del lote.
        recibido: marca de tiempo iso utc de recepcion.

    que hace:
        siempre actualiza la decision y la conexion; las medidas y
        ultima_lectura solo cuando el kit tuvo lecturas, para que un kit caido
        conserve sus ultimos valores.

    retorna:
        dict de atributo a valor nuevo.
    """
    campos: dict[str, Any] = {
        "fog_id": lote["fog_id"],
        "lote_id": lote["lote_id"],
        "accion": kit["accion"],
        "minutos": kit["minutos"],
        "estado_hidrico": kit["estado_hidrico"],
        "online": kit["online"],
        "n_lecturas": kit["n_lecturas"],
        "actualizado": recibido,
    }
    if kit["n_lecturas"] > 0:
        campos["ultima_lectura"] = lote["creado"]
        campos.update({campo: kit[campo] for campo in validacion.PROMEDIOS if kit[campo] is not None})
    return campos


def actualizar_estado(lote: dict[str, Any], recibido: str) -> None:
    """actualiza el ultimo estado de cada kit y el ultimo lote recibido.

    parametros:
        lote: lote validado.
        recibido: marca de tiempo iso utc de recepcion.

    que hace:
        hace un UpdateItem por kit (sin tocar los atributos que no cambian) y
        reemplaza el item _ULTIMO_LOTE.

    retorna:
        nada. efecto secundario: escribe en la tabla estado_kits.
    """
    tabla_estado = comun.tabla("TABLA_ESTADO")
    for kit in lote["kits"]:
        campos = comun.a_decimal(campos_de_estado(lote, kit, recibido))
        tabla_estado.update_item(
            Key={"id_kit": kit["id_kit"]},
            UpdateExpression="SET " + ", ".join(f"#{campo} = :{campo}" for campo in campos),
            ExpressionAttributeNames={f"#{campo}": campo for campo in campos},
            ExpressionAttributeValues={f":{campo}": valor for campo, valor in campos.items()},
        )
    tabla_estado.put_item(
        Item={
            "id_kit": comun.ITEM_ULTIMO_LOTE,
            "lote_id": lote["lote_id"],
            "fog_id": lote["fog_id"],
            "recibido": recibido,
        }
    )


def marcar_procesado(lote_id: str) -> None:
    """marca el lote como procesado por completo.

    parametros:
        lote_id: identificador del lote.

    que hace:
        pone procesado en verdadero; a partir de aqui un reenvio responde 409.

    retorna:
        nada. efecto secundario: actualiza la tabla lotes.
    """
    comun.tabla("TABLA_LOTES").update_item(
        Key={"lote_id": lote_id},
        UpdateExpression="SET procesado = :si",
        ExpressionAttributeValues={":si": True},
    )


def recibir_lote(evento: comun.Evento) -> comun.Respuesta:
    """atiende POST /lotes.

    parametros:
        evento: evento con payload v2 y el lote en el cuerpo.

    que hace:
        valida, registra el lote y aplica sus efectos en orden: s3, series,
        estado de kits y alertas; al final lo marca como procesado.

    retorna:
        200 si se guardo, 409 si ya existia; ambas con el cuerpo del contrato.
        efecto secundario: escribe en dynamodb y s3 y puede publicar en sns.
    """
    lote = validacion.validar_lote(comun.leer_json(evento))
    marcas = registrar_lote(lote)
    if marcas is None:
        return comun.respuesta(409, {"ok": True, "lote_id": lote["lote_id"], "duplicado": True})
    guardar_crudo(evento, lote["lote_id"], marcas["recibido"])
    escribir_series(lote, marcas)
    actualizar_estado(lote, marcas["recibido"])
    alertas.procesar_alertas(lote, marcas)
    marcar_procesado(lote["lote_id"])
    return comun.respuesta(200, {"ok": True, "lote_id": lote["lote_id"], "duplicado": False})


def recibir_lectura(evento: comun.Evento) -> comun.Respuesta:
    """atiende POST /lecturas (experimento e2).

    parametros:
        evento: evento con payload v2 y una lectura cruda con fog_id.

    que hace:
        valida la lectura y la guarda en series con pk CRUDO#{id_kit}.

    retorna:
        200 con {"ok": true}. efecto secundario: escribe en dynamodb.
    """
    lectura = validacion.validar_lectura(comun.leer_json(evento), con_fog=True)
    instante = comun.ahora()
    item = {
        **lectura,
        "kit": lectura["id_kit"],
        "id_kit": f"CRUDO#{lectura['id_kit']}",
        "ts": comun.iso_utc(instante, milisegundos=True),
        "ttl": comun.ttl_desde(instante),
    }
    comun.tabla("TABLA_SERIES").put_item(Item=comun.a_decimal(item))
    return comun.respuesta(200, {"ok": True})


def decidir_en_nube(evento: comun.Evento) -> comun.Respuesta:
    """atiende POST /decidir (experimento e1).

    parametros:
        evento: evento con payload v2 y una lectura en el cuerpo.

    que hace:
        valida la lectura y calcula la orden con el balance hidrico fao-56.

    retorna:
        200 con una orden de la seccion 4 del contrato; no guarda nada.
    """
    lectura = validacion.validar_lectura(comun.leer_json(evento))
    ts_decision_ms = int(comun.ahora().timestamp() * 1000)
    return comun.respuesta(200, decision.decidir(lectura, ts_decision_ms))


RUTAS: dict[str, comun.Manejador] = {
    "POST /lotes": recibir_lote,
    "POST /lecturas": recibir_lectura,
    "POST /decidir": decidir_en_nube,
}


def lambda_handler(evento: comun.Evento, contexto: object) -> comun.Respuesta:
    """punto de entrada de la lambda ingest.

    parametros:
        evento: evento de api gateway http api (payload v2).
        contexto: contexto de ejecucion de lambda (no se usa).

    que hace:
        verifica la api key y enruta por routeKey.

    retorna:
        respuesta http en json.
    """
    return comun.atender(evento, RUTAS, previo=verificar_api_key)
