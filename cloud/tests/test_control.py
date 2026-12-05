"""pruebas de la lambda control (control plane nube -> fog).

que hace:
    comprueba la autenticacion por ruta (clave del fog y clave de administrador),
    la configuracion deseada con version, el reparto de comandos por fog con el
    filtro de sns, la confirmacion que borra comandos y registra el latido, y el
    aviso de modelo nuevo que dispara la notificacion de s3.
"""

from __future__ import annotations

import json
import time
from typing import Any

import pytest
from conftest import ADMIN_KEY, API_KEY, FabricaEvento, Nube, Reloj
from ejemplos import cuerpo_de

from control import handler as control

RUTA_CONSULTA = "GET /control/{fog_id}"
RUTA_ACK = "POST /control/{fog_id}/ack"
RUTA_CONFIG = "PUT /control/{fog_id}/config"
RUTA_COMANDOS = "POST /control/comandos"
RUTA_FOGS = "GET /control/fogs"


def llamar(
    evento: FabricaEvento,
    ruta: str,
    cuerpo: Any = None,
    fog: str | None = "pi-01",
    clave: str | None = None,
    **consulta: str,
) -> dict[str, Any]:
    """invoca el handler de control con la clave que corresponde a la ruta.

    parametros:
        evento: fabrica de eventos.
        ruta: routeKey.
        cuerpo: cuerpo json de la solicitud.
        fog: valor del parametro de ruta fog_id, o none si la ruta no lo tiene.
        clave: x-api-key a enviar; por defecto la de administrador en las rutas
            de administracion y la del fog en las demas.
        consulta: parametros de la consulta.

    que hace:
        arma el evento y lo pasa por lambda_handler.

    retorna:
        la respuesta http decodificada como (codigo, cuerpo).
    """
    if clave is None:
        clave = ADMIN_KEY if ruta in control.RUTAS_ADMIN else API_KEY
    params = {"fog_id": fog} if fog is not None else None
    return control.lambda_handler(
        evento(ruta, cuerpo, clave=clave, ruta_params=params, consulta=consulta or None), None
    )


def comandos_de(nube: Nube, fog: str) -> list[dict[str, Any]]:
    """lee los comandos que tiene el fog en su cola sin confirmarlos.

    parametros:
        nube: recursos simulados.
        fog: fog_id.

    que hace:
        recibe los mensajes de la cola de control del fog y los devuelve ya decodificados.

    retorna:
        lista de comandos.
    """
    mensajes = nube.sqs.receive_message(QueueUrl=nube.colas_control[fog], MaxNumberOfMessages=10).get("Messages", [])
    return [json.loads(m["Body"]) for m in mensajes]


@pytest.mark.parametrize(
    ("ruta", "clave"),
    [
        (RUTA_CONSULTA, None),
        (RUTA_CONSULTA, ADMIN_KEY),
        (RUTA_ACK, "otra"),
        (RUTA_CONFIG, API_KEY),
        (RUTA_COMANDOS, API_KEY),
        (RUTA_FOGS, API_KEY),
        (RUTA_FOGS, ""),
    ],
)
def test_cada_ruta_exige_su_clave(nube: Nube, evento: FabricaEvento, ruta: str, clave: str | None) -> None:
    """la clave del fog no sirve en las rutas de administracion y viceversa.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        ruta: routeKey.
        clave: clave equivocada o ausente.

    que hace:
        llama con la clave incorrecta (cuerpo vacio porque la verificacion va antes).

    retorna:
        nada; falla si no responde 401 o si queda algo guardado.
    """
    if clave is None:
        respuesta = control.lambda_handler({**evento(ruta, "{}", ruta_params={"fog_id": "pi-01"}), "headers": {}}, None)
    else:
        respuesta = llamar(evento, ruta, "{}", clave=clave)

    assert respuesta["statusCode"] == 401
    assert nube.fogs.scan()["Count"] == 0


def test_fog_desconocido_responde_404(nube: Nube, evento: FabricaEvento) -> None:
    """un fog sin cola de control no existe para la api.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.

    que hace:
        consulta, confirma y configura un fog que terraform no declaro.

    retorna:
        nada; falla si alguna ruta no responde 404.
    """
    for ruta in (RUTA_CONSULTA, RUTA_ACK, RUTA_CONFIG):
        assert llamar(evento, ruta, "{}", fog="pi-99")["statusCode"] == 404


def test_consulta_sin_nada_pendiente(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un fog nuevo recibe config nula y ningun comando.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        consulta sin esperar.

    retorna:
        nada; falla si el cuerpo no es el del contrato.
    """
    respuesta = llamar(evento, RUTA_CONSULTA)

    assert respuesta["statusCode"] == 200
    assert cuerpo_de(respuesta) == {
        "fog_id": "pi-01",
        "config": None,
        "comandos": [],
        "servidor_ts": "2026-12-01T15:16:02Z",
    }


@pytest.mark.parametrize("espera", ["-1", "11", "abc", "1.5"])
def test_espera_fuera_de_rango_responde_400(nube: Nube, evento: FabricaEvento, espera: str) -> None:
    """espera_s admite enteros de 0 a 10.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        espera: valor invalido.

    que hace:
        consulta con el valor.

    retorna:
        nada; falla si no responde 400.
    """
    assert llamar(evento, RUTA_CONSULTA, espera_s=espera)["statusCode"] == 400


def test_config_con_version_y_aviso(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """fijar la configuracion sube la version, la deja disponible y avisa solo a ese fog.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        fija dos veces la configuracion de pi-01 y consulta desde pi-01 y pi-02.

    retorna:
        nada; falla si las versiones no son 1 y 2, si la consulta no devuelve la
        ultima o si el aviso llega al otro fog.
    """
    primera = llamar(evento, RUTA_CONFIG, {"cultivo": "vid", "ventana_s": 30})
    segunda = llamar(evento, RUTA_CONFIG, {"cultivo": "palta", "cultivos_kit": {"KIT_002": "vid"}, "ventana_s": 60})

    assert cuerpo_de(primera) == {"ok": True, "fog_id": "pi-01", "config_version": 1}
    assert cuerpo_de(segunda)["config_version"] == 2
    assert comandos_de(nube, "pi-02") == []
    consulta = cuerpo_de(llamar(evento, RUTA_CONSULTA))
    assert consulta["config"] == {"version": 2, "cultivo": "palta", "cultivos_kit": {"KIT_002": "vid"}, "ventana_s": 60}
    assert sorted((c["tipo"], c["version"]) for c in consulta["comandos"]) == [("config", 1), ("config", 2)]


@pytest.mark.parametrize(
    "cuerpo",
    [
        {},
        {"cultivo": "maiz"},
        {"ventana_s": 5},
        {"ventana_s": 3601},
        {"ventana_s": 60.5},
        {"ventana_s": True},
        {"cultivos_kit": {"KIT_1": "vid"}},
        {"cultivos_kit": {"KIT_001": "maiz"}},
        {"cultivos_kit": ["KIT_001"]},
        {"cultivo": "vid", "umbral": 30},
        "no es json",
        [1],
    ],
)
def test_config_invalida_responde_400(nube: Nube, evento: FabricaEvento, cuerpo: Any) -> None:
    """una configuracion fuera de lo permitido se rechaza sin tocar la tabla ni publicar.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        cuerpo: configuracion invalida.

    que hace:
        la envia a PUT /control/{fog_id}/config.

    retorna:
        nada; falla si no responde 400 o si queda algo guardado o publicado.
    """
    respuesta = llamar(evento, RUTA_CONFIG, cuerpo)

    assert respuesta["statusCode"] == 400
    assert nube.fogs.scan()["Count"] == 0
    assert comandos_de(nube, "pi-01") == []


def test_riego_manual_llega_solo_al_fog_indicado(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un comando de riego manual se entrega al fog destinatario y no a los demas.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        publica el comando para pi-02, lo consulta y comprueba que pi-01 no lo ve.

    retorna:
        nada; falla si el comando no llega completo o si llega al fog equivocado.
    """
    respuesta = llamar(
        evento, RUTA_COMANDOS, {"fog_id": "pi-02", "tipo": "riego_manual", "id_kit": "KIT_003", "minutos": 15}
    )

    assert respuesta["statusCode"] == 200
    publicado = cuerpo_de(respuesta)["comando"]
    assert comandos_de(nube, "pi-01") == []
    (recibido,) = cuerpo_de(llamar(evento, RUTA_CONSULTA, fog="pi-02"))["comandos"]
    assert {k: v for k, v in recibido.items() if k != "recibo"} == publicado
    assert (publicado["tipo"], publicado["id_kit"], publicado["minutos"]) == ("riego_manual", "KIT_003", 15)
    assert publicado["creado"] == "2026-12-01T15:16:02Z"


def test_comando_a_todos_llega_a_cada_fog(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el comodin * entrega el comando a todas las colas.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        publica un comando modelo con fog_id *.

    retorna:
        nada; falla si algun fog no lo recibe.
    """
    llamar(evento, RUTA_COMANDOS, {"fog_id": "*", "tipo": "modelo"})

    assert [c["tipo"] for c in comandos_de(nube, "pi-01")] == ["modelo"]
    assert [c["tipo"] for c in comandos_de(nube, "pi-02")] == ["modelo"]


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"fog_id": "pi-99", "tipo": "modelo"},
        {"fog_id": "pi-01", "tipo": "reiniciar"},
        {"fog_id": "pi-01", "tipo": "config"},
        {"fog_id": "*", "tipo": "riego_manual", "id_kit": "KIT_001", "minutos": 5},
        {"fog_id": "pi-01", "tipo": "riego_manual", "id_kit": "KIT_001"},
        {"fog_id": "pi-01", "tipo": "riego_manual", "id_kit": "KIT_001", "minutos": 0},
        {"fog_id": "pi-01", "tipo": "riego_manual", "id_kit": "KIT_001", "minutos": 61},
        {"fog_id": "pi-01", "tipo": "riego_manual", "id_kit": "ALERTAS", "minutos": 5},
        {"tipo": "modelo"},
    ],
)
def test_comando_invalido_responde_400(nube: Nube, evento: FabricaEvento, cuerpo: dict[str, Any]) -> None:
    """un comando mal formado no se publica.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        cuerpo: comando invalido.

    que hace:
        lo envia a POST /control/comandos.

    retorna:
        nada; falla si no responde 400 o si llega algo a las colas.
    """
    assert llamar(evento, RUTA_COMANDOS, cuerpo)["statusCode"] == 400
    assert comandos_de(nube, "pi-01") == []
    assert comandos_de(nube, "pi-02") == []


def test_confirmar_borra_comandos_y_registra_el_latido(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el ack borra los comandos aplicados y deja el estado que reporta el fog.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        publica un comando, lo consulta, lo confirma con estado y lista los fogs.

    retorna:
        nada; falla si el comando sigue en la cola, si el estado no se guarda o
        si el listado no refleja el latido.
    """
    llamar(evento, RUTA_COMANDOS, {"fog_id": "pi-01", "tipo": "modelo"})
    (comando,) = cuerpo_de(llamar(evento, RUTA_CONSULTA))["comandos"]

    ack = llamar(
        evento, RUTA_ACK, {"recibos": [comando["recibo"]], "estado": {"config_version": 3, "modelo_version": "v7"}}
    )

    assert cuerpo_de(ack) == {"ok": True, "borrados": 1}
    reloj.avanzar(minutes=2)
    assert cuerpo_de(llamar(evento, RUTA_CONSULTA))["comandos"] == []
    fogs = {fog["fog_id"]: fog for fog in cuerpo_de(llamar(evento, RUTA_FOGS, fog=None))["fogs"]}
    assert fogs["pi-01"]["estado"] == {"config_version": 3, "modelo_version": "v7"}
    assert fogs["pi-01"]["ultimo_latido"] == "2026-12-01T15:16:02Z"
    assert fogs["pi-02"]["ultimo_latido"] is None


@pytest.mark.parametrize(
    "cuerpo",
    [
        {"recibos": "r1"},
        {"recibos": [1]},
        {"recibos": [""]},
        {"recibos": ["r"] * 11},
        {"estado": "ok"},
        {"estado": {"config_version": -1}},
        {"estado": {"config_version": "3"}},
    ],
)
def test_confirmacion_invalida_responde_400(nube: Nube, evento: FabricaEvento, cuerpo: dict[str, Any]) -> None:
    """el ack valida recibos y estado antes de tocar la cola o la tabla.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        cuerpo: confirmacion invalida.

    que hace:
        la envia a POST /control/{fog_id}/ack.

    retorna:
        nada; falla si no responde 400 o si guarda algo.
    """
    assert llamar(evento, RUTA_ACK, cuerpo)["statusCode"] == 400
    assert nube.fogs.scan()["Count"] == 0


def test_un_comando_sin_confirmar_reaparece(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el fog puede caerse a mitad de un comando: sin ack el comando no se pierde.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        consulta el comando, no lo confirma y fuerza que venza su visibilidad.

    retorna:
        nada; falla si el comando no vuelve con el mismo id.
    """
    llamar(evento, RUTA_COMANDOS, {"fog_id": "pi-01", "tipo": "modelo"})
    (primero,) = cuerpo_de(llamar(evento, RUTA_CONSULTA))["comandos"]
    url = nube.colas_control["pi-01"]
    nube.sqs.change_message_visibility(QueueUrl=url, ReceiptHandle=primero["recibo"], VisibilityTimeout=0)

    # moto tarda un instante en devolver el mensaje tras vencer su visibilidad
    comandos: list[dict[str, Any]] = []
    for _ in range(20):
        comandos = cuerpo_de(llamar(evento, RUTA_CONSULTA))["comandos"]
        if comandos:
            break
        time.sleep(0.1)

    assert [c["id"] for c in comandos] == [primero["id"]]


def evento_s3(clave: str) -> dict[str, Any]:
    """arma la notificacion de s3 por un objeto nuevo.

    parametros:
        clave: clave del objeto creado.

    que hace:
        deja solo los campos que lee la lambda.

    retorna:
        evento de s3.
    """
    return {"Records": [{"eventSource": "aws:s3", "eventName": "ObjectCreated:Put", "s3": {"object": {"key": clave}}}]}


def test_modelo_nuevo_en_s3_avisa_a_todos_los_fogs(nube: Nube, reloj: Reloj) -> None:
    """subir un modelo a modelos/ publica un comando modelo para todos los fogs.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.

    que hace:
        entrega la notificacion de s3 de un modelo y de un objeto ajeno.

    retorna:
        nada; falla si no hay un aviso por fog o si el objeto ajeno genera uno.
    """
    assert control.lambda_handler(evento_s3("modelos/riego_temporal_rf.pkl"), None) == {"avisos": 1}
    assert control.lambda_handler(evento_s3("lotes/fecha=2026-12-01/x.json"), None) == {"avisos": 0}

    for fog in ("pi-01", "pi-02"):
        (comando,) = comandos_de(nube, fog)
        assert (comando["tipo"], comando["fog_id"]) == ("modelo", "*")
