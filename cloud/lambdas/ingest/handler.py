"""lambda ingest de andesgrow.

que hace:
    atiende las rutas POST de la api: /lotes (lote por ventana del fog),
    /lecturas (lectura cruda, experimento e2) y /decidir (decision en la nube,
    experimento e1). todas exigen el header x-api-key.

    /lotes ya no escribe en s3, series ni estado: solo valida el lote, lo
    registra de forma idempotente y lo publica en el tema sns de telemetria, del
    que cuelgan las colas de los consumidores (persistencia, proyeccion y
    notificador). responder 200 significa "aceptado", no "procesado".

    el lote se registra primero con una escritura condicional y queda marcado
    como publicado solo al final. si la lambda falla entre ambos pasos, el
    reintento del fog encuentra el lote sin publicar y lo publica con las mismas
    marcas de tiempo, de modo que nada se pierde ni se duplica.
"""

from __future__ import annotations

import json
import os
from datetime import datetime
from typing import Any

from botocore.exceptions import ClientError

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
    comun.verificar_clave(evento, "API_KEY")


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
        ya existe y esta publicado es un duplicado; si existe sin publicar es un
        reintento tras un fallo parcial y se reutilizan sus marcas de tiempo.

    retorna:
        las marcas de tiempo a usar, o none si el lote es un duplicado.
        efecto secundario: crea el item del lote con publicado en falso.
    """
    marcas = marcas_de(comun.ahora())
    try:
        comun.tabla("TABLA_LOTES").put_item(
            Item=comun.a_decimal({**lote, **marcas, "publicado": False}),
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
        lee el item con lectura consistente y revisa si ya se publico.

    retorna:
        las marcas originales si el lote quedo sin publicar, o none si ya esta publicado.
    """
    item = comun.tabla("TABLA_LOTES").get_item(Key={"lote_id": lote_id}, ConsistentRead=True)["Item"]
    if item["publicado"]:
        return None
    return {"recibido": item["recibido"], "ts_serie": item["ts_serie"]}


def publicar_lote(evento: comun.Evento, lote: dict[str, Any], marcas: Marcas) -> None:
    """publica el lote aceptado en el tema sns de telemetria.

    parametros:
        evento: evento original, de donde sale el cuerpo crudo.
        lote: lote validado.
        marcas: marcas de tiempo del lote.

    que hace:
        envia un mensaje con el lote, sus marcas y el cuerpo tal como llego (que
        persistencia guarda en s3). fog_id y tipo viajan como atributos para
        poder filtrar suscripciones sin abrir el cuerpo.

    retorna:
        nada. efecto secundario: publica en sns.
    """
    mensaje = {"lote": lote, "marcas": marcas, "crudo": comun.texto_cuerpo(evento)}
    comun.cliente("sns").publish(
        TopicArn=os.environ["TOPIC_TELEMETRIA"],
        Message=json.dumps(mensaje, ensure_ascii=False),
        MessageAttributes={
            "tipo": {"DataType": "String", "StringValue": "lote"},
            "fog_id": {"DataType": "String", "StringValue": lote["fog_id"]},
        },
    )


def marcar_publicado(lote_id: str) -> None:
    """marca el lote como publicado en el tema de telemetria.

    parametros:
        lote_id: identificador del lote.

    que hace:
        pone publicado en verdadero; a partir de aqui un reenvio responde 409.

    retorna:
        nada. efecto secundario: actualiza la tabla lotes.
    """
    comun.tabla("TABLA_LOTES").update_item(
        Key={"lote_id": lote_id},
        UpdateExpression="SET publicado = :si",
        ExpressionAttributeValues={":si": True},
    )


def recibir_lote(evento: comun.Evento) -> comun.Respuesta:
    """atiende POST /lotes.

    parametros:
        evento: evento con payload v2 y el lote en el cuerpo.

    que hace:
        valida, registra el lote, lo publica en sns y lo marca como publicado.
        el resto del trabajo (s3, series, estado, alertas) lo hacen los
        consumidores de las colas.

    retorna:
        200 si se acepto, 409 si ya existia; ambas con el cuerpo del contrato.
        efecto secundario: escribe en dynamodb y publica en sns.
    """
    lote = validacion.validar_lote(comun.leer_json(evento))
    marcas = registrar_lote(lote)
    if marcas is None:
        return comun.respuesta(409, {"ok": True, "lote_id": lote["lote_id"], "duplicado": True})
    publicar_lote(evento, lote, marcas)
    marcar_publicado(lote["lote_id"])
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
