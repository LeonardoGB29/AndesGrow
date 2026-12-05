"""pruebas del cliente http del control plane.

parametros:
    ninguno.

que hace:
    usa un transporte httpx falso para comprobar la forma de las solicitudes y
    que cada fallo (sin red, 404, 5xx, cuerpo raro) se traduce en un resultado
    vacio para que el agente aplique backoff.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from control.app.cliente_control import ClienteControl

API = "https://nube.prueba"


def _cliente(
    manejador: Callable[[httpx.Request], httpx.Response],
) -> tuple[ClienteControl, httpx.Client]:
    """arma un cliente cuyo transporte responde con el manejador dado.

    parametros:
        manejador: funcion que recibe la solicitud y devuelve la respuesta.

    que hace:
        crea el cliente httpx con un transporte falso.

    retorna:
        tupla (cliente de control, cliente httpx para cerrarlo).
    """
    http = httpx.Client(transport=httpx.MockTransport(manejador))
    return ClienteControl(API + "/", "clave", "pi-01", http), http


def test_consultar_envia_clave_y_espera() -> None:
    """la consulta usa GET /control/{fog_id} con x-api-key y espera_s.

    parametros:
        ninguno.

    que hace:
        responde un cuerpo valido y revisa la solicitud recibida.

    retorna:
        nada; falla si la solicitud o el resultado no coinciden.
    """
    vistas: list[httpx.Request] = []

    def manejador(solicitud: httpx.Request) -> httpx.Response:
        """guarda la solicitud y responde un cuerpo valido.

        parametros:
            solicitud: solicitud recibida.

        que hace:
            registra la solicitud.

        retorna:
            respuesta 200 con config y comandos.
        """
        vistas.append(solicitud)
        return httpx.Response(200, json={"fog_id": "pi-01", "config": None, "comandos": []})

    cliente, http = _cliente(manejador)
    with http:
        resultado = cliente.consultar(7)

    assert resultado == {"fog_id": "pi-01", "config": None, "comandos": []}
    (solicitud,) = vistas
    assert solicitud.method == "GET"
    assert str(solicitud.url) == f"{API}/control/pi-01?espera_s=7"
    assert solicitud.headers["x-api-key"] == "clave"


@pytest.mark.parametrize(
    "respuesta",
    [
        httpx.Response(404, json={"error": "fog no encontrado"}),
        httpx.Response(401, json={"error": "api key ausente o incorrecta"}),
        httpx.Response(502, text="bad gateway"),
        httpx.Response(200, text="no es json"),
        httpx.Response(200, json=[1, 2]),
        httpx.Response(200, json={"comandos": "no es lista"}),
    ],
)
def test_consultar_devuelve_none_ante_respuestas_malas(respuesta: httpx.Response) -> None:
    """cualquier respuesta que no sea el cuerpo esperado se traduce a none.

    parametros:
        respuesta: respuesta defectuosa de la nube.

    que hace:
        consulta contra un transporte que siempre responde eso.

    retorna:
        nada; falla si se devuelve algo o se lanza una excepcion.
    """
    cliente, http = _cliente(lambda _solicitud: respuesta)
    with http:
        assert cliente.consultar(0) is None


def test_consultar_sin_red_devuelve_none() -> None:
    """un error de red no se propaga.

    parametros:
        ninguno.

    que hace:
        hace que el transporte lance un error de conexion.

    retorna:
        nada; falla si se lanza la excepcion.
    """

    def sin_red(solicitud: httpx.Request) -> httpx.Response:
        """simula la caida de la red.

        parametros:
            solicitud: solicitud recibida.

        que hace:
            lanza un error de conexion.

        retorna:
            nada; siempre lanza.
        """
        raise httpx.ConnectError("sin red", request=solicitud)

    cliente, http = _cliente(sin_red)
    with http:
        assert cliente.consultar(0) is None
        assert cliente.confirmar(["r1"], {"config_version": 1}) is False


def test_404_avisa_que_falta_declarar_el_fog(caplog: pytest.LogCaptureFixture) -> None:
    """un fog no declarado en terraform deja un mensaje accionable.

    parametros:
        caplog: captura del log de pytest.

    que hace:
        responde 404 a la consulta.

    retorna:
        nada; falla si el log no menciona fog_ids.
    """
    cliente, http = _cliente(lambda _solicitud: httpx.Response(404, json={"error": "x"}))
    with http, caplog.at_level("ERROR", logger="control.app.cliente_control"):
        cliente.consultar(0)

    assert "fog_ids" in caplog.text


def test_confirmar_envia_recibos_y_estado() -> None:
    """el ack lleva los recibos y el estado aplicado.

    parametros:
        ninguno.

    que hace:
        responde 200 y revisa el cuerpo enviado.

    retorna:
        nada; falla si la ruta o el cuerpo no coinciden.
    """
    vistas: list[httpx.Request] = []

    def manejador(solicitud: httpx.Request) -> httpx.Response:
        """guarda la solicitud y confirma.

        parametros:
            solicitud: solicitud recibida.

        que hace:
            registra la solicitud.

        retorna:
            respuesta 200.
        """
        vistas.append(solicitud)
        return httpx.Response(200, json={"ok": True, "borrados": 1})

    cliente, http = _cliente(manejador)
    estado = {"config_version": 2, "modelo_version": "v1"}
    with http:
        assert cliente.confirmar(["r1", "r2"], estado) is True

    (solicitud,) = vistas
    assert (solicitud.method, str(solicitud.url)) == ("POST", f"{API}/control/pi-01/ack")
    assert json.loads(solicitud.content) == {"recibos": ["r1", "r2"], "estado": estado}
    assert solicitud.headers["x-api-key"] == "clave"


def test_confirmar_falla_si_la_nube_rechaza() -> None:
    """un ack rechazado se informa como fallo.

    parametros:
        ninguno.

    que hace:
        responde 400 al ack.

    retorna:
        nada; falla si devuelve true.
    """
    cliente, http = _cliente(lambda _solicitud: httpx.Response(400, json={"error": "x"}))
    with http:
        assert cliente.confirmar([], {}) is False
