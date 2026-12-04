"""lambda notificador de andesgrow (consumidor de la cola de telemetria).

que hace:
    evalua cada lote que publico ingest y emite las alertas de kit caido y estres
    hidrico por el tema sns de alertas. la deduplicacion de 10 minutos y el
    registro de cada alerta viven en alertas.py y son idempotentes por lote, asi
    que un mensaje repetido por sqs no duplica correos.
"""

from __future__ import annotations

from typing import Any

import alertas
import comun


def notificar_lote(mensaje: dict[str, Any]) -> None:
    """emite las alertas de un lote publicado por ingest.

    parametros:
        mensaje: cuerpo del mensaje con lote, marcas y crudo.

    que hace:
        delega en alertas.procesar_alertas.

    retorna:
        nada. lanza la excepcion de aws si falla, para que sqs reintente.
    """
    alertas.procesar_alertas(mensaje["lote"], mensaje["marcas"])


def lambda_handler(evento: comun.Evento, contexto: object) -> dict[str, Any]:
    """punto de entrada de la lambda notificador.

    parametros:
        evento: evento de sqs con un lote de mensajes.
        contexto: contexto de ejecucion de lambda (no se usa).

    que hace:
        procesa cada mensaje y reporta los que fallaron.

    retorna:
        respuesta con batchItemFailures.
    """
    return comun.procesar_registros_sqs(evento, notificar_lote)
