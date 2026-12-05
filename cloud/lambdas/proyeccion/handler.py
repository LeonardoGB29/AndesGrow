"""lambda proyeccion de andesgrow (consumidor de la cola de telemetria).

que hace:
    mantiene la tabla estado_kits (el ultimo estado de cada kit y el ultimo lote
    recibido) a partir de los lotes que publico ingest. sqs estandar no garantiza
    el orden, asi que cada escritura es condicional a que el lote sea al menos tan
    reciente como el estado guardado: un lote atrasado se descarta sin pisar uno
    mas nuevo, y repetir un mensaje no cambia nada.
"""

from __future__ import annotations

from typing import Any

from botocore.exceptions import ClientError

import comun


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
        campos.update({campo: kit[campo] for campo in comun.PROMEDIOS if kit[campo] is not None})
    return campos


def _es_lote_atrasado(error: ClientError) -> bool:
    """indica si una escritura fallo porque ya hay un estado mas reciente.

    parametros:
        error: error de dynamodb.

    que hace:
        reconoce la condicion fallida de las escrituras de esta lambda.

    retorna:
        verdadero si el lote es mas viejo que el estado guardado.
    """
    return error.response["Error"]["Code"] == "ConditionalCheckFailedException"


def actualizar_estado(lote: dict[str, Any], recibido: str) -> None:
    """actualiza el ultimo estado de cada kit y el ultimo lote recibido.

    parametros:
        lote: lote validado.
        recibido: marca de tiempo iso utc de recepcion.

    que hace:
        hace un UpdateItem por kit, condicionado a que el estado guardado no sea
        mas reciente (sin tocar los atributos que no cambian), y reemplaza el item
        _ULTIMO_LOTE con la misma condicion.

    retorna:
        nada. efecto secundario: escribe en la tabla estado_kits.
    """
    tabla_estado = comun.tabla("TABLA_ESTADO")
    for kit in lote["kits"]:
        campos = comun.a_decimal(campos_de_estado(lote, kit, recibido))
        try:
            tabla_estado.update_item(
                Key={"id_kit": kit["id_kit"]},
                UpdateExpression="SET " + ", ".join(f"#{campo} = :{campo}" for campo in campos),
                ConditionExpression="attribute_not_exists(#actualizado) OR #actualizado <= :actualizado",
                ExpressionAttributeNames={f"#{campo}": campo for campo in campos},
                ExpressionAttributeValues={f":{campo}": valor for campo, valor in campos.items()},
            )
        except ClientError as error:
            if not _es_lote_atrasado(error):
                raise
    try:
        tabla_estado.put_item(
            Item={
                "id_kit": comun.ITEM_ULTIMO_LOTE,
                "lote_id": lote["lote_id"],
                "fog_id": lote["fog_id"],
                "recibido": recibido,
            },
            ConditionExpression="attribute_not_exists(id_kit) OR #recibido <= :recibido",
            ExpressionAttributeNames={"#recibido": "recibido"},
            ExpressionAttributeValues={":recibido": recibido},
        )
    except ClientError as error:
        if not _es_lote_atrasado(error):
            raise


def proyectar_lote(mensaje: dict[str, Any]) -> None:
    """aplica un lote publicado por ingest al estado de los kits.

    parametros:
        mensaje: cuerpo del mensaje con lote, marcas y crudo.

    que hace:
        actualiza estado_kits con el instante de recepcion de ingest.

    retorna:
        nada. lanza la excepcion de aws si falla, para que sqs reintente.
    """
    actualizar_estado(mensaje["lote"], mensaje["marcas"]["recibido"])


def lambda_handler(evento: comun.Evento, contexto: object) -> dict[str, Any]:
    """punto de entrada de la lambda proyeccion.

    parametros:
        evento: evento de sqs con un lote de mensajes.
        contexto: contexto de ejecucion de lambda (no se usa).

    que hace:
        procesa cada mensaje y reporta los que fallaron.

    retorna:
        respuesta con batchItemFailures.
    """
    return comun.procesar_registros_sqs(evento, proyectar_lote)
