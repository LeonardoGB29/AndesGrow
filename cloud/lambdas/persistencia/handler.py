"""lambda persistencia de andesgrow (consumidor de la cola de telemetria).

que hace:
    toma de su cola sqs los lotes que publico ingest y los guarda: el lote
    crudo en s3 y un punto por kit en la tabla series. las dos escrituras usan
    claves derivadas del lote, asi que repetir un mensaje (sqs entrega al menos
    una vez) deja exactamente los mismos datos.
"""

from __future__ import annotations

import os
from typing import Any

import comun


def guardar_crudo(lote_id: str, crudo: str, recibido: str) -> None:
    """guarda en s3 el lote tal como llego al fog.

    parametros:
        lote_id: identificador del lote.
        crudo: cuerpo original de la solicitud.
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
        Body=crudo.encode("utf-8"),
        ContentType="application/json",
    )


def escribir_series(lote: dict[str, Any], marcas: dict[str, str]) -> None:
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


def guardar_lote(mensaje: dict[str, Any]) -> None:
    """persiste un lote publicado por ingest.

    parametros:
        mensaje: cuerpo del mensaje con lote, marcas y crudo.

    que hace:
        guarda el crudo en s3 y los puntos en series.

    retorna:
        nada. lanza la excepcion de aws si una escritura falla, para que sqs
        reintente el mensaje.
    """
    lote, marcas = mensaje["lote"], mensaje["marcas"]
    guardar_crudo(lote["lote_id"], mensaje["crudo"], marcas["recibido"])
    escribir_series(lote, marcas)


def lambda_handler(evento: comun.Evento, contexto: object) -> dict[str, Any]:
    """punto de entrada de la lambda persistencia.

    parametros:
        evento: evento de sqs con un lote de mensajes.
        contexto: contexto de ejecucion de lambda (no se usa).

    que hace:
        procesa cada mensaje y reporta los que fallaron.

    retorna:
        respuesta con batchItemFailures.
    """
    return comun.procesar_registros_sqs(evento, guardar_lote)
