"""alertas por sns de la lambda ingest.

que hace:
    detecta kits caidos y estres hidrico en un lote, evita repetir la alerta del
    mismo kit y tipo en 10 minutos y registra cada alerta emitida en la tabla
    series con pk ALERTAS para que el frontend las liste.
"""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any

from botocore.exceptions import ClientError

import comun

TIPO_KIT_CAIDO = "kit_caido"
TIPO_ESTRES = "estres_hidrico"
MINUTOS_DEDUPLICACION = 10


def tipos_de_alerta(kit: dict[str, Any]) -> list[str]:
    """determina que alertas corresponden a un kit.

    parametros:
        kit: resumen validado del kit dentro del lote.

    que hace:
        marca kit_caido si online es falso; si el kit esta en linea y su estado
        es critico marca estres_hidrico. un kit caido no genera alerta de estres
        porque su ultimo estado ya no es confiable.

    retorna:
        lista de tipos de alerta; vacia si el kit esta bien.
    """
    if not kit["online"]:
        return [TIPO_KIT_CAIDO]
    if kit["estado_hidrico"] == "critico":
        return [TIPO_ESTRES]
    return []


def mensaje_alerta(kit: dict[str, Any], tipo: str) -> str:
    """redacta el texto de una alerta.

    parametros:
        kit: resumen validado del kit.
        tipo: kit_caido o estres_hidrico.

    que hace:
        arma una frase corta y accionable para el agricultor.

    retorna:
        mensaje de la alerta.
    """
    if tipo == TIPO_KIT_CAIDO:
        return f"{kit['id_kit']} sin lecturas, revisar sensor"
    return f"{kit['id_kit']} en estres hidrico critico, regar {kit['minutos']} min"


def reclamar_alerta(id_kit: str, tipo: str, recibido: str, lote_id: str) -> bool:
    """reserva el derecho a emitir una alerta de un kit y tipo.

    parametros:
        id_kit: kit afectado.
        tipo: tipo de alerta.
        recibido: marca de tiempo iso utc del lote que origina la alerta.
        lote_id: lote que origina la alerta.

    que hace:
        escribe la marca de ultima alerta y el lote que la reclamo en
        estado_kits con una condicion atomica: solo si no existe, si ya pasaron
        10 minutos o si la reclamo este mismo lote y todavia no quedo publicada
        (reintento tras un fallo parcial). si el mismo mensaje de sqs se entrega
        dos veces despues de publicarse, la segunda entrega ya no reclama. otro
        lote del mismo segundo queda deduplicado.

    retorna:
        verdadero si la alerta debe emitirse, falso si esta deduplicada.
        efecto secundario: actualiza alerta_{tipo} y alerta_{tipo}_lote del kit.
    """
    limite = comun.iso_utc(comun.desde_iso_utc(recibido) - timedelta(minutes=MINUTOS_DEDUPLICACION))
    try:
        comun.tabla("TABLA_ESTADO").update_item(
            Key={"id_kit": id_kit},
            UpdateExpression="SET #marca = :recibido, #lote = :lote_id",
            ConditionExpression=(
                "attribute_not_exists(#marca) OR #marca <= :limite OR "
                "(#lote = :lote_id AND (attribute_not_exists(#publicada) OR #publicada <> :lote_id))"
            ),
            ExpressionAttributeNames={
                "#marca": f"alerta_{tipo}",
                "#lote": f"alerta_{tipo}_lote",
                "#publicada": f"alerta_{tipo}_publicada",
            },
            ExpressionAttributeValues={":recibido": recibido, ":limite": limite, ":lote_id": lote_id},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def emitir_alerta(kit: dict[str, Any], tipo: str, marcas: dict[str, str], lote_id: str) -> dict[str, Any]:
    """registra una alerta y la envia por sns.

    parametros:
        kit: resumen validado del kit.
        tipo: tipo de alerta.
        marcas: marcas de tiempo del lote (recibido y ts_serie).
        lote_id: lote que origina la alerta.

    que hace:
        guarda la alerta en series (pk ALERTAS, sk {ts}#{id_kit}), publica el
        correo y anota en el kit que ese lote ya la publico; el registro se
        puede repetir sin duplicarse. el ts de la clave lleva milisegundos para
        que dos alertas del mismo kit emitidas en el mismo segundo (de tipos
        distintos) no se pisen.

    retorna:
        la alerta con la forma de la seccion 6.6 del contrato.
        efecto secundario: escribe en dynamodb y publica en sns.
    """
    recibido = marcas["recibido"]
    alerta = {
        "id_kit": kit["id_kit"],
        "ts": recibido,
        "tipo": tipo,
        "estado_hidrico": kit["estado_hidrico"],
        "mensaje": mensaje_alerta(kit, tipo),
    }
    comun.tabla("TABLA_SERIES").put_item(
        Item={
            "id_kit": comun.PK_ALERTAS,
            "ts": f"{marcas['ts_serie']}#{kit['id_kit']}",
            "kit": kit["id_kit"],
            "ts_alerta": recibido,
            "tipo": tipo,
            "estado_hidrico": kit["estado_hidrico"],
            "mensaje": alerta["mensaje"],
            "ttl": comun.ttl_desde(comun.desde_iso_utc(recibido)),
        }
    )
    comun.cliente("sns").publish(
        TopicArn=os.environ["TOPIC_ALERTAS"],
        Subject=f"AndesGrow alerta: {kit['id_kit']} {tipo}",
        Message=f"{alerta['mensaje']}\nestado hidrico: {kit['estado_hidrico']}\nrecibido: {recibido}",
    )
    comun.tabla("TABLA_ESTADO").update_item(
        Key={"id_kit": kit["id_kit"]},
        UpdateExpression="SET #publicada = :lote_id",
        ExpressionAttributeNames={"#publicada": f"alerta_{tipo}_publicada"},
        ExpressionAttributeValues={":lote_id": lote_id},
    )
    return alerta


def procesar_alertas(lote: dict[str, Any], marcas: dict[str, str]) -> list[dict[str, Any]]:
    """emite las alertas que correspondan a los kits de un lote.

    parametros:
        lote: lote validado.
        marcas: marcas de tiempo del lote (recibido y ts_serie).

    que hace:
        por cada kit y tipo de alerta aplica la deduplicacion y emite la alerta.

    retorna:
        lista de alertas emitidas.
        efecto secundario: escribe en dynamodb y publica en sns.
    """
    emitidas: list[dict[str, Any]] = []
    for kit in lote["kits"]:
        for tipo in tipos_de_alerta(kit):
            if reclamar_alerta(kit["id_kit"], tipo, marcas["recibido"], lote["lote_id"]):
                emitidas.append(emitir_alerta(kit, tipo, marcas, lote["lote_id"]))
    return emitidas
