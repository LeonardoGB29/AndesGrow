"""pruebas de los consumidores de la cola de telemetria.

que hace:
    comprueba que persistencia, proyeccion y notificador toleran mensajes
    repetidos y fuera de orden (sqs estandar entrega al menos una vez y sin
    orden), que un fallo de un consumidor no afecta a los otros y que el mensaje
    fallido vuelve a la cola y se completa en el reintento.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from boto3.dynamodb.conditions import Key
from conftest import FabricaEvento, Nube, Reloj
from ejemplos import kit_caido, kit_ejemplo, lote_ejemplo

import alertas
import comun
from ingest import handler as ingest
from notificador import handler as notificador
from persistencia import handler as persistencia
from proyeccion import handler as proyeccion

RECIBIDO = "2026-12-01T15:16:02Z"


def mensaje_de(lote: dict[str, Any], recibido: str = RECIBIDO) -> dict[str, Any]:
    """arma el cuerpo que publica ingest para un lote.

    parametros:
        lote: lote del contrato.
        recibido: instante de recepcion en utc.

    que hace:
        replica el mensaje de publicar_lote con marcas derivadas del instante.

    retorna:
        dict con lote, marcas y crudo.
    """
    ts_serie = recibido.removesuffix("Z") + ".000Z"
    return {"lote": lote, "marcas": {"recibido": recibido, "ts_serie": ts_serie}, "crudo": json.dumps(lote)}


def evento_sqs(*mensajes: dict[str, Any]) -> dict[str, Any]:
    """arma un evento de sqs con los mensajes dados.

    parametros:
        mensajes: cuerpos de los mensajes.

    que hace:
        asigna un messageId correlativo a cada uno.

    retorna:
        evento con la lista Records.
    """
    return {
        "Records": [
            {"messageId": f"m{n}", "receiptHandle": f"r{n}", "body": json.dumps(m)} for n, m in enumerate(mensajes)
        ]
    }


def puntos_de(nube: Nube, pk: str) -> list[dict[str, Any]]:
    """lee los items de una particion de series.

    parametros:
        nube: recursos simulados.
        pk: valor de la clave de particion.

    que hace:
        consulta la tabla en orden ascendente.

    retorna:
        lista de items con numeros de python.
    """
    return comun.desde_decimal(nube.series.query(KeyConditionExpression=Key("id_kit").eq(pk))["Items"])


def test_mensaje_repetido_no_duplica_nada(nube: Nube, reloj: Reloj) -> None:
    """entregar dos veces el mismo mensaje deja los mismos datos.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.

    que hace:
        pasa dos veces el mismo mensaje por los tres consumidores, con un kit critico.

    retorna:
        nada; falla si hay mas de un punto, un objeto de s3, un correo o una alerta.
    """
    evento = evento_sqs(mensaje_de(lote_ejemplo(kits=[kit_ejemplo(estado_hidrico="critico")])))
    for _ in range(2):
        for consumidor in (persistencia, proyeccion, notificador):
            assert consumidor.lambda_handler(evento, None) == {"batchItemFailures": []}

    assert len(puntos_de(nube, "KIT_001")) == 1
    assert nube.objetos("lotes/") == ["lotes/fecha=2026-12-01/pi-01-000123.json"]
    assert len(nube.correos()) == 1
    assert len(puntos_de(nube, "ALERTAS")) == 1


def test_lote_atrasado_no_pisa_el_estado_mas_nuevo(nube: Nube, reloj: Reloj) -> None:
    """un lote que llega despues de uno mas reciente se descarta de la proyeccion.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.

    que hace:
        entrega primero el lote recibido a las 15:17 y despues el de las 15:16.

    retorna:
        nada; falla si el estado o el ultimo lote retroceden.
    """
    nuevo = mensaje_de(lote_ejemplo(2, kits=[kit_ejemplo(hum20_prom=20.0)]), "2026-12-01T15:17:02Z")
    viejo = mensaje_de(lote_ejemplo(1, kits=[kit_ejemplo(hum20_prom=40.0)]), RECIBIDO)

    resultado = proyeccion.lambda_handler(evento_sqs(nuevo, viejo), None)

    assert resultado == {"batchItemFailures": []}
    estado = comun.desde_decimal(nube.estado.get_item(Key={"id_kit": "KIT_001"})["Item"])
    assert (estado["lote_id"], estado["hum20_prom"]) == ("pi-01-000002", 20)
    ultimo = nube.estado.get_item(Key={"id_kit": "_ULTIMO_LOTE"})["Item"]
    assert ultimo["lote_id"] == "pi-01-000002"


def test_el_fallo_de_un_consumidor_no_frena_a_los_otros(
    nube: Nube, reloj: Reloj, evento: FabricaEvento, monkeypatch: pytest.MonkeyPatch
) -> None:
    """si el notificador cae, persistencia y proyeccion igual completan su trabajo.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.
        monkeypatch: fixture de pytest para simular la caida de las alertas.

    que hace:
        envia un lote critico con las alertas caidas, comprueba lo guardado,
        restablece las alertas y vuelve a procesar.

    retorna:
        nada; falla si el mensaje fallido no se reintenta o si se duplica algo.
    """
    original = alertas.procesar_alertas

    def _sns_caido(*_: object) -> None:
        """simula un fallo de la etapa de alertas.

        parametros:
            _: argumentos ignorados.

        que hace:
            lanza un error como lo haria sns sin servicio.

        retorna:
            nada; siempre lanza RuntimeError.
        """
        raise RuntimeError("sns sin servicio")

    monkeypatch.setattr(alertas, "procesar_alertas", _sns_caido)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(kits=[kit_ejemplo(estado_hidrico="critico")])), None)

    assert nube.procesar() == {"persistencia": 0, "proyeccion": 0, "notificador": 1}
    assert len(puntos_de(nube, "KIT_001")) == 1
    assert nube.estado.get_item(Key={"id_kit": "KIT_001"})["Item"]["estado_hidrico"] == "critico"
    assert nube.correos() == []

    # sqs vuelve a entregar el mensaje fallido cuando vence su visibilidad
    monkeypatch.setattr(alertas, "procesar_alertas", original)
    reintento = evento_sqs(mensaje_de(lote_ejemplo(kits=[kit_ejemplo(estado_hidrico="critico")])))
    assert notificador.lambda_handler(reintento, None) == {"batchItemFailures": []}
    assert len(nube.correos()) == 1
    assert len(puntos_de(nube, "ALERTAS")) == 1


def test_un_mensaje_malo_no_arrastra_al_resto_del_lote(nube: Nube, reloj: Reloj) -> None:
    """solo el mensaje con fallo se reporta; los demas del mismo lote de sqs se procesan.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.

    que hace:
        entrega un lote de sqs con un mensaje sin el campo lote entre dos validos.

    retorna:
        nada; falla si no se reporta exactamente ese messageId o si faltan datos.
    """
    bueno_1 = mensaje_de(lote_ejemplo(1, kits=[kit_ejemplo("KIT_001")]))
    bueno_2 = mensaje_de(lote_ejemplo(2, kits=[kit_ejemplo("KIT_002")]), "2026-12-01T15:16:03Z")

    resultado = persistencia.lambda_handler(evento_sqs(bueno_1, {"sin": "lote"}, bueno_2), None)

    assert resultado == {"batchItemFailures": [{"itemIdentifier": "m1"}]}
    assert len(puntos_de(nube, "KIT_001")) == 1
    assert len(puntos_de(nube, "KIT_002")) == 1


def test_kit_caido_en_otro_lote_conserva_medidas_aunque_lleguen_desordenados(nube: Nube, reloj: Reloj) -> None:
    """un lote de kit caido que llega antes que el lote con lecturas no borra las medidas.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.

    que hace:
        entrega primero el lote del kit caido (mas nuevo) y despues el que traia lecturas.

    retorna:
        nada; falla si el kit queda con las medidas del lote viejo o sin online en falso.
    """
    caido = mensaje_de(lote_ejemplo(2, kits=[kit_caido("KIT_001")]), "2026-12-01T15:17:02Z")
    con_lecturas = mensaje_de(lote_ejemplo(1), RECIBIDO)

    proyeccion.lambda_handler(evento_sqs(caido, con_lecturas), None)

    estado = comun.desde_decimal(nube.estado.get_item(Key={"id_kit": "KIT_001"})["Item"])
    assert estado["online"] is False
    assert estado["lote_id"] == "pi-01-000002"
