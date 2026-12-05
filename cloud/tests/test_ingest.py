"""pruebas de la lambda ingest (POST /lotes, /lecturas y /decidir).

que hace:
    comprueba el contrato de respuestas, la idempotencia, la validacion, la
    api key y la recuperacion tras un fallo al publicar. los efectos de un lote
    (s3, series, estado y alertas) los producen los consumidores de las colas;
    aqui se ejecutan con nube.procesar() para verificar el recorrido completo.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import pytest
from boto3.dynamodb.conditions import Key
from conftest import FabricaEvento, Nube, Reloj
from ejemplos import cuerpo_de, kit_caido, kit_ejemplo, lectura_ejemplo, lote_ejemplo

import comun
import decision
from ingest import handler as ingest

RECIBIDO = "2026-12-01T15:16:02Z"
TS_SERIE = "2026-12-01T15:16:02.000Z"
RAIZ_CLOUD = Path(__file__).resolve().parents[1]


def puntos_de(nube: Nube, pk: str) -> list[dict[str, Any]]:
    """lee todos los items de una particion de la tabla series.

    parametros:
        nube: recursos simulados.
        pk: valor de la clave de particion (id_kit, ALERTAS o CRUDO#kit).

    que hace:
        consulta la tabla en orden ascendente.

    retorna:
        lista de items con numeros de python.
    """
    items = nube.series.query(KeyConditionExpression=Key("id_kit").eq(pk))["Items"]
    return comun.desde_decimal(items)


def test_lote_feliz_guarda_todo(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un lote valido se guarda en todas partes.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia el lote del contrato, comprueba que ingest solo lo registra y lo
        publica, y luego deja actuar a los consumidores y revisa estado, series y s3.

    retorna:
        nada; falla si algun efecto no coincide con el contrato.
    """
    lote = lote_ejemplo()
    respuesta = ingest.lambda_handler(evento("POST /lotes", lote), None)

    assert respuesta["statusCode"] == 200
    assert cuerpo_de(respuesta) == {"ok": True, "lote_id": "pi-01-000123", "duplicado": False}
    guardado = nube.lotes.get_item(Key={"lote_id": "pi-01-000123"})["Item"]
    assert guardado["recibido"] == RECIBIDO
    assert guardado["publicado"] is True
    assert nube.estado.scan()["Count"] == 0
    assert nube.objetos("lotes/") == []
    assert nube.procesar() == {"persistencia": 0, "proyeccion": 0, "notificador": 0}
    estado = comun.desde_decimal(nube.estado.get_item(Key={"id_kit": "KIT_001"})["Item"])
    assert estado["hum20_prom"] == 31.1
    assert estado["ultima_lectura"] == "2026-12-01T10:16:00"
    assert estado["actualizado"] == RECIBIDO
    ultimo = nube.estado.get_item(Key={"id_kit": "_ULTIMO_LOTE"})["Item"]
    assert ultimo == {"id_kit": "_ULTIMO_LOTE", "lote_id": "pi-01-000123", "fog_id": "pi-01", "recibido": RECIBIDO}
    (punto,) = puntos_de(nube, "KIT_001")
    assert punto["ts"] == TS_SERIE
    assert punto["ttl"] == int(reloj.instante.timestamp()) + 30 * 86400
    assert nube.objetos("lotes/") == ["lotes/fecha=2026-12-01/pi-01-000123.json"]
    crudo = nube.s3.get_object(Bucket=nube.bucket, Key="lotes/fecha=2026-12-01/pi-01-000123.json")["Body"].read()
    assert json.loads(crudo) == lote
    assert nube.correos() == []


def test_lote_duplicado_responde_409_sin_repetir_efectos(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el segundo envio del mismo lote no repite efectos.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia dos veces un lote con un kit critico, con el reloj adelantado
        entre ambos envios.

    retorna:
        nada; falla si el segundo envio no da 409 o cambia algun dato.
    """
    lote = lote_ejemplo(kits=[kit_ejemplo(estado_hidrico="critico")])
    ingest.lambda_handler(evento("POST /lotes", lote), None)
    nube.procesar()
    reloj.avanzar(minutes=30)
    respuesta = ingest.lambda_handler(evento("POST /lotes", lote), None)
    nube.procesar()

    assert respuesta["statusCode"] == 409
    assert cuerpo_de(respuesta) == {"ok": True, "lote_id": "pi-01-000123", "duplicado": True}
    assert len(puntos_de(nube, "KIT_001")) == 1
    assert nube.estado.get_item(Key={"id_kit": "KIT_001"})["Item"]["actualizado"] == RECIBIDO
    versiones = nube.s3.list_object_versions(Bucket=nube.bucket, Prefix="lotes/")["Versions"]
    assert len(versiones) == 1
    assert len(nube.correos()) == 1
    assert len(puntos_de(nube, "ALERTAS")) == 1


@pytest.mark.parametrize("ruta", ["POST /lotes", "POST /lecturas", "POST /decidir"])
@pytest.mark.parametrize("clave", [None, "", "clave-incorrecta"])
def test_api_key_ausente_o_incorrecta(nube: Nube, evento: FabricaEvento, ruta: str, clave: str | None) -> None:
    """sin la clave correcta toda ruta post responde 401.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        ruta: routeKey a probar.
        clave: valor del header x-api-key, o none para omitirlo.

    que hace:
        envia un cuerpo valido con la clave ausente, vacia o equivocada.

    retorna:
        nada; falla si no responde 401 o si se guardo algo.
    """
    cuerpo = lote_ejemplo() if ruta == "POST /lotes" else lectura_ejemplo(fog_id="pi-01")
    respuesta = ingest.lambda_handler(evento(ruta, cuerpo, clave=clave), None)

    assert respuesta["statusCode"] == 401
    assert "error" in cuerpo_de(respuesta)
    assert nube.lotes.scan()["Count"] == 0
    assert nube.series.scan()["Count"] == 0


def test_api_key_sin_configurar_rechaza_todo(
    nube: Nube, evento: FabricaEvento, monkeypatch: pytest.MonkeyPatch
) -> None:
    """si la lambda no tiene API_KEY no acepta ninguna clave.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        monkeypatch: fixture de pytest para vaciar la variable.

    que hace:
        vacia API_KEY y envia un lote con el header tambien vacio.

    retorna:
        nada; falla si no responde 401.
    """
    monkeypatch.setenv("API_KEY", "")
    respuesta = ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(), clave=""), None)

    assert respuesta["statusCode"] == 401


LOTES_INVALIDOS: dict[str, Any] = {
    "sin lote_id": lote_ejemplo(lote_id=None),
    "lote_id ajeno al fog": lote_ejemplo(lote_id="pi-02-000123"),
    "contador corto": lote_ejemplo(lote_id="pi-01-123"),
    "fog_id con espacios": lote_ejemplo(fog_id="pi 01", lote_id="pi 01-000123"),
    "ventana cero": lote_ejemplo(ventana_s=0),
    "ventana booleana": lote_ejemplo(ventana_s=True),
    "creado invalido": lote_ejemplo(creado="ayer"),
    "kits vacio": lote_ejemplo(kits=[]),
    "kits de mas": lote_ejemplo(kits=[kit_ejemplo(f"KIT_{n:03d}") for n in range(51)]),
    "kit repetido": lote_ejemplo(kits=[kit_ejemplo(), kit_ejemplo()]),
    "id_kit invalido": lote_ejemplo(kits=[kit_ejemplo("_ULTIMO_LOTE")]),
    "accion desconocida": lote_ejemplo(kits=[kit_ejemplo(accion="inundar")]),
    "estado desconocido": lote_ejemplo(kits=[kit_ejemplo(estado_hidrico="seco")]),
    "minutos negativos": lote_ejemplo(kits=[kit_ejemplo(minutos=-1)]),
    "promedio de texto": lote_ejemplo(kits=[kit_ejemplo(hum20_prom="31.1")]),
    "online de texto": lote_ejemplo(kits=[kit_ejemplo(online="si")]),
    "bytes negativos": lote_ejemplo(bytes_crudos_equivalentes=-1),
    "promedio entero gigante": lote_ejemplo(kits=[kit_ejemplo(hum20_prom=10**400)]),
    "promedio decimal gigante": lote_ejemplo(kits=[kit_ejemplo(temp_prom=1e300)]),
    # json.dumps de python escribe NaN e Infinity, que json.loads acepta
    "promedio nan": json.dumps(lote_ejemplo(kits=[kit_ejemplo(hum20_prom=float("nan"))])),
    "promedio infinito": json.dumps(lote_ejemplo(kits=[kit_ejemplo(hum20_prom=float("inf"))])),
    "minutos gigantes": lote_ejemplo(kits=[kit_ejemplo(minutos=10**40)]),
    "n_lecturas gigante": lote_ejemplo(kits=[kit_ejemplo(n_lecturas=10**40)]),
    "ventana gigante": lote_ejemplo(ventana_s=10**40),
    "bytes gigantes": lote_ejemplo(bytes_crudos_equivalentes=10**40),
    "cuerpo no json": "{esto no es json",
    "cuerpo lista": [1, 2, 3],
    "cuerpo vacio": None,
}


@pytest.mark.parametrize("cuerpo", LOTES_INVALIDOS.values(), ids=LOTES_INVALIDOS.keys())
def test_lote_invalido_responde_400(nube: Nube, evento: FabricaEvento, cuerpo: Any) -> None:
    """un lote que no cumple la tabla 6.1 se rechaza completo.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        cuerpo: lote invalido o cuerpo que no es un objeto json.

    que hace:
        envia el cuerpo y revisa que no quede ningun rastro.

    retorna:
        nada; falla si no responde 400 con el campo error.
    """
    respuesta = ingest.lambda_handler(evento("POST /lotes", cuerpo), None)

    assert respuesta["statusCode"] == 400
    assert isinstance(cuerpo_de(respuesta)["error"], str)
    assert nube.lotes.scan()["Count"] == 0
    assert nube.estado.scan()["Count"] == 0
    assert nube.objetos("lotes/") == []


def test_promedio_diminuto_se_guarda_redondeado(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un promedio con exponente muy pequeno no rompe la escritura en dynamodb.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia un lote con un promedio de 1e-200 y otro con 15 decimales.

    retorna:
        nada; falla si no responde 200 o si los valores no quedan a 6 decimales.
    """
    kit = kit_ejemplo(hum20_prom=1e-200, hum40_prom=38.123456789012345)
    respuesta = ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(kits=[kit])), None)
    nube.procesar()

    assert respuesta["statusCode"] == 200
    estado = comun.desde_decimal(nube.estado.get_item(Key={"id_kit": "KIT_001"})["Item"])
    assert (estado["hum20_prom"], estado["hum40_prom"]) == (0, 38.123457)


def test_fallo_interno_responde_500_y_deja_la_marca_de_la_alarma(
    nube: Nube,
    reloj: Reloj,
    evento: FabricaEvento,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """un fallo inesperado responde 500 y escribe en el log la frase que vigila la alarma.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.
        monkeypatch: fixture de pytest para hacer fallar la publicacion en sns.
        caplog: fixture de pytest que captura los logs.

    que hace:
        fuerza un error al publicar el lote y compara la frase registrada
        con el patron del filtro de metricas de terraform, porque lambda cuenta
        esa invocacion como exitosa y la alarma depende de ese texto.

    retorna:
        nada; falla si no responde 500 o si el log y el filtro dejan de coincidir.
    """

    def _sns_caido(*_: object) -> None:
        """simula un fallo de sns.

        parametros:
            _: argumentos ignorados.

        que hace:
            lanza un error como lo haria sns sin servicio.

        retorna:
            nada; siempre lanza RuntimeError.
        """
        raise RuntimeError("sns sin servicio")

    monkeypatch.setattr(ingest, "publicar_lote", _sns_caido)
    with caplog.at_level(logging.ERROR, logger="andesgrow"):
        respuesta = ingest.lambda_handler(evento("POST /lotes", lote_ejemplo()), None)

    assert respuesta["statusCode"] == 500
    assert cuerpo_de(respuesta) == {"error": "error interno del servidor"}
    assert comun.MARCA_FALLO in caplog.text
    monitoreo = (RAIZ_CLOUD / "terraform" / "modules" / "monitoring" / "main.tf").read_text(encoding="utf-8")
    assert f'"\\"{comun.MARCA_FALLO}\\""' in monitoreo


def test_alerta_por_estado_critico(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un kit en estado critico genera una alerta de estres hidrico.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia un lote con un kit critico y otro sano.

    retorna:
        nada; falla si no hay exactamente un correo y un registro de alerta.
    """
    kits = [kit_ejemplo(estado_hidrico="critico", minutos=25), kit_ejemplo("KIT_003")]
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(kits=kits)), None)
    nube.procesar()

    (correo,) = nube.correos()
    assert "KIT_001" in correo["Subject"]
    assert "estres hidrico" in correo["Message"]
    (alerta,) = puntos_de(nube, "ALERTAS")
    assert alerta["ts"] == f"{TS_SERIE}#KIT_001"
    assert alerta["tipo"] == "estres_hidrico"
    assert alerta["estado_hidrico"] == "critico"
    assert alerta["mensaje"] == "KIT_001 en estres hidrico critico, regar 25 min"


def test_alerta_por_kit_caido(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un kit con online en falso genera una alerta de kit caido.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia un lote con un kit caido.

    retorna:
        nada; falla si la alerta no tiene la forma del contrato.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(kits=[kit_caido("KIT_002")])), None)
    nube.procesar()

    (correo,) = nube.correos()
    assert correo["Message"].startswith("KIT_002 sin lecturas, revisar sensor")
    (alerta,) = puntos_de(nube, "ALERTAS")
    assert alerta["kit"] == "KIT_002"
    assert alerta["tipo"] == "kit_caido"
    assert alerta["estado_hidrico"] == "revisar"


def test_deduplicacion_de_alertas_10_minutos(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """la alerta del mismo kit y tipo no se repite dentro de 10 minutos.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia lotes con el mismo kit caido en los minutos 0, 5 y 10, y en el
        minuto 5 agrega otro kit critico que si debe alertar.

    retorna:
        nada; falla si la cantidad de correos por momento no es 1, 1 y 1.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1, kits=[kit_caido()])), None)
    nube.procesar()
    assert len(nube.correos()) == 1

    reloj.avanzar(minutes=5)
    kits = [kit_caido(), kit_ejemplo("KIT_001", estado_hidrico="critico")]
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(2, kits=kits)), None)
    nube.procesar()
    (correo,) = nube.correos()
    assert "KIT_001" in correo["Subject"]

    reloj.avanzar(minutes=5)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(3, kits=[kit_caido()])), None)
    nube.procesar()
    (correo,) = nube.correos()
    assert "KIT_002" in correo["Subject"]
    assert len(puntos_de(nube, "ALERTAS")) == 3


def test_lotes_del_mismo_segundo_no_repiten_la_alerta(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """dos lotes distintos recibidos en el mismo segundo emiten una sola alerta.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia dos lotes con el mismo kit caido separados por 200 milisegundos,
        como cuando el fog vacia la cola al resincronizar.

    retorna:
        nada; falla si hay mas de un correo o si correos y registros no coinciden.
    """
    primero = ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1, kits=[kit_caido()])), None)
    reloj.avanzar(milliseconds=200)
    segundo = ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(2, kits=[kit_caido()])), None)
    nube.procesar()

    assert (primero["statusCode"], segundo["statusCode"]) == (200, 200)
    assert len(nube.correos()) == 1
    (alerta,) = puntos_de(nube, "ALERTAS")
    assert alerta["ts"] == f"{TS_SERIE}#KIT_002"
    marca = nube.estado.get_item(Key={"id_kit": "KIT_002"})["Item"]
    assert (marca["alerta_kit_caido"], marca["alerta_kit_caido_lote"]) == (RECIBIDO, "pi-01-000001")


def test_alertas_de_distinto_tipo_en_el_mismo_segundo_se_registran_ambas(
    nube: Nube, reloj: Reloj, evento: FabricaEvento
) -> None:
    """cada correo tiene su registro aunque dos alertas del kit caigan en el mismo segundo.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia en el mismo segundo un lote con el kit caido y otro con el mismo
        kit en linea y en estado critico.

    retorna:
        nada; falla si no hay dos correos y dos registros de alerta.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1, kits=[kit_caido("KIT_001")])), None)
    reloj.avanzar(milliseconds=200)
    critico = kit_ejemplo("KIT_001", estado_hidrico="critico")
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(2, kits=[critico])), None)
    nube.procesar()

    assert len(nube.correos()) == 2
    assert [alerta["tipo"] for alerta in puntos_de(nube, "ALERTAS")] == ["kit_caido", "estres_hidrico"]


def test_kit_caido_no_pisa_ultimas_medidas(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un lote con n_lecturas 0 conserva las ultimas medidas del kit.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia un lote con lecturas y luego otro con el mismo kit caido.

    retorna:
        nada; falla si se pierden las medidas o ultima_lectura, o si no se
        actualiza la decision.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1)), None)
    reloj.avanzar(minutes=1)
    caido = lote_ejemplo(2, kits=[kit_caido("KIT_001")], creado="2026-12-01T10:17:00")
    ingest.lambda_handler(evento("POST /lotes", caido), None)
    nube.procesar()

    estado = comun.desde_decimal(nube.estado.get_item(Key={"id_kit": "KIT_001"})["Item"])
    assert (estado["hum20_prom"], estado["hum40_prom"]) == (31.1, 38.0)
    assert (estado["tension20_prom"], estado["temp_prom"]) == (41.7, 21.3)
    assert estado["ultima_lectura"] == "2026-12-01T10:16:00"
    assert estado["online"] is False
    assert estado["n_lecturas"] == 0
    assert estado["estado_hidrico"] == "revisar"
    assert estado["lote_id"] == "pi-01-000002"
    assert estado["actualizado"] == "2026-12-01T15:17:02Z"


def test_reintento_tras_fallo_al_publicar_no_pierde_ni_duplica(
    nube: Nube, reloj: Reloj, evento: FabricaEvento, monkeypatch: pytest.MonkeyPatch
) -> None:
    """si sns falla despues de registrar el lote, el reintento del fog lo publica.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.
        monkeypatch: fixture de pytest para simular la caida de sns.

    que hace:
        hace fallar la publicacion en el primer intento, reintenta con el reloj
        adelantado y luego envia el lote una tercera vez.

    retorna:
        nada; falla si los codigos no son 500, 200 y 409, si el lote se publica
        mas de una vez o si no conserva las marcas del primer intento.
    """
    lote = lote_ejemplo(kits=[kit_ejemplo(estado_hidrico="critico")])
    original = ingest.publicar_lote

    def _sns_caido(*_: object) -> None:
        """simula un fallo de sns.

        parametros:
            _: argumentos ignorados.

        que hace:
            lanza un error como lo haria sns sin servicio.

        retorna:
            nada; siempre lanza RuntimeError.
        """
        raise RuntimeError("sns sin servicio")

    monkeypatch.setattr(ingest, "publicar_lote", _sns_caido)
    primero = ingest.lambda_handler(evento("POST /lotes", lote), None)
    assert nube.lotes.get_item(Key={"lote_id": "pi-01-000123"})["Item"]["publicado"] is False
    assert nube.procesar() == {"persistencia": 0, "proyeccion": 0, "notificador": 0}
    assert nube.estado.scan()["Count"] == 0

    monkeypatch.setattr(ingest, "publicar_lote", original)
    reloj.avanzar(seconds=30)
    segundo = ingest.lambda_handler(evento("POST /lotes", lote), None)
    tercero = ingest.lambda_handler(evento("POST /lotes", lote), None)
    nube.procesar()

    assert (primero["statusCode"], segundo["statusCode"], tercero["statusCode"]) == (500, 200, 409)
    assert cuerpo_de(primero) == {"error": "error interno del servidor"}
    assert cuerpo_de(segundo)["duplicado"] is False
    (punto,) = puntos_de(nube, "KIT_001")
    assert punto["ts"] == TS_SERIE
    assert len(nube.correos()) == 1
    assert [alerta["ts"] for alerta in puntos_de(nube, "ALERTAS")] == [f"{TS_SERIE}#KIT_001"]


def test_lotes_del_mismo_segundo_conservan_un_punto_cada_uno(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """dos lotes recibidos en el mismo segundo no se pisan en la serie.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia dos lotes separados por 200 milisegundos, como al resincronizar.

    retorna:
        nada; falla si la serie no tiene dos puntos.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1)), None)
    reloj.avanzar(milliseconds=200)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(2)), None)
    nube.procesar()

    assert [punto["lote_id"] for punto in puntos_de(nube, "KIT_001")] == ["pi-01-000001", "pi-01-000002"]


def test_decidir_devuelve_orden_del_contrato(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """POST /decidir responde una orden de la seccion 4.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia la lectura del contrato (humedad 31.4 con umbral de palta 35).

    retorna:
        nada; falla si la orden no coincide con el balance hidrico esperado.
    """
    respuesta = ingest.lambda_handler(evento("POST /decidir", lectura_ejemplo()), None)

    assert respuesta["statusCode"] == 200
    assert cuerpo_de(respuesta) == {
        "id_kit": "KIT_001",
        "accion": "regar",
        "minutos": 38,
        "estado_hidrico": "bajo",
        "seq_ref": 1532,
        "ts_decision_ms": int(reloj.instante.timestamp() * 1000),
    }
    assert nube.series.scan()["Count"] == 0


@pytest.mark.parametrize(
    ("humedad", "estado", "accion"),
    [
        (20.0, "critico", "regar"),
        (30.0, "bajo", "regar"),
        (40.0, "vigilancia", "vigilar"),
        (50.0, "optimo", "no_regar"),
    ],
)
def test_decidir_cubre_los_cuatro_estados(
    nube: Nube, evento: FabricaEvento, humedad: float, estado: str, accion: str
) -> None:
    """la decision en la nube sigue la tabla de estados del contrato.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        humedad: humedad a 20 cm de la lectura.
        estado: estado hidrico esperado.
        accion: accion esperada.

    que hace:
        envia lecturas con distinta humedad para el cultivo palta.

    retorna:
        nada; falla si estado, accion o minutos no corresponden.
    """
    lectura = lectura_ejemplo(**{"VWC_20cm_%": humedad})
    orden = cuerpo_de(ingest.lambda_handler(evento("POST /decidir", lectura), None))

    assert (orden["estado_hidrico"], orden["accion"]) == (estado, accion)
    assert (orden["minutos"] > 0) == (accion == "regar")


def test_minutos_riego_replica_el_balance_del_fog() -> None:
    """el calculo en python puro da lo mismo que la formula del fog.

    parametros:
        ninguno.

    que hace:
        evalua casos calculados a mano con la formula de _minutos: deficit en
        el dia, de madrugada, de noche y sin deficit.

    retorna:
        nada; falla si algun resultado difiere.
    """
    palta = decision.CULTIVOS["palta"]

    assert decision.minutos_riego(20, 10, 5.2, 21.5, palta) == pytest.approx(87.256, abs=1e-3)
    assert decision.minutos_riego(20, 5, 5.2, 18, palta) == pytest.approx(96.2, abs=1e-3)
    assert decision.minutos_riego(20, 20, 5.2, 18, palta) == pytest.approx(68.12, abs=1e-3)
    assert decision.minutos_riego(35, 10, 5.2, 21.5, palta) == 0


def test_lectura_cruda_se_guarda(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """POST /lecturas guarda la lectura cruda del experimento e2.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia la lectura del contrato con fog_id.

    retorna:
        nada; falla si no responde ok o si el item no queda bajo CRUDO#kit.
    """
    respuesta = ingest.lambda_handler(evento("POST /lecturas", lectura_ejemplo(fog_id="pi-01")), None)

    assert respuesta["statusCode"] == 200
    assert cuerpo_de(respuesta) == {"ok": True}
    (item,) = puntos_de(nube, "CRUDO#KIT_001")
    assert item["VWC_20cm_%"] == 31.4
    assert item["seq"] == 1532
    assert item["fog_id"] == "pi-01"
    assert item["ttl"] > reloj.instante.timestamp()


LECTURAS_INVALIDAS: dict[str, dict[str, Any]] = {
    "sin fog_id": lectura_ejemplo(),
    "humedad fuera de rango": lectura_ejemplo(fog_id="pi-01", **{"VWC_20cm_%": 140}),
    "temperatura de texto": lectura_ejemplo(fog_id="pi-01", T_soil_C="fria"),
    "seq negativo": lectura_ejemplo(fog_id="pi-01", seq=-1),
    "seq gigante": lectura_ejemplo(fog_id="pi-01", seq=10**40),
    "ts_envio_ms gigante": lectura_ejemplo(fog_id="pi-01", ts_envio_ms=10**40),
    "humedad entera gigante": lectura_ejemplo(fog_id="pi-01", **{"VWC_20cm_%": 10**400}),
    "modo desconocido": lectura_ejemplo(fog_id="pi-01", modo="demo"),
    "timestamp invalido": lectura_ejemplo(fog_id="pi-01", timestamp="hoy"),
    "kit invalido": lectura_ejemplo(fog_id="pi-01", id_kit="ALERTAS"),
}


@pytest.mark.parametrize("cuerpo", LECTURAS_INVALIDAS.values(), ids=LECTURAS_INVALIDAS.keys())
def test_lectura_invalida_responde_400(nube: Nube, evento: FabricaEvento, cuerpo: dict[str, Any]) -> None:
    """una lectura que no cumple la seccion 3 se rechaza.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        cuerpo: lectura invalida.

    que hace:
        envia la lectura a POST /lecturas.

    retorna:
        nada; falla si no responde 400 o si se guardo algo.
    """
    respuesta = ingest.lambda_handler(evento("POST /lecturas", cuerpo), None)

    assert respuesta["statusCode"] == 400
    assert nube.series.scan()["Count"] == 0


def test_ruta_desconocida_responde_404(nube: Nube, evento: FabricaEvento) -> None:
    """una ruta que la lambda no conoce responde 404.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.

    que hace:
        invoca el handler con un routeKey inexistente.

    retorna:
        nada; falla si no responde 404 con el campo error.
    """
    respuesta = ingest.lambda_handler(evento("POST /otra"), None)

    assert respuesta["statusCode"] == 404
    assert cuerpo_de(respuesta) == {"error": "ruta no encontrada"}
