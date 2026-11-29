"""pruebas de la cola offline con una nube falsa (transporte httpx simulado).

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    simula caidas de la api, respuestas perdidas, 409, 400 y errores
    reintentables, y verifica 0 lotes perdidos, 0 duplicados, el orden de envio
    y las metricas.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import json
from collections import Counter

import httpx
import pytest

from comun.almacen import Almacen
from sync.app.cliente_nube import ClienteNube
from sync.app.cola import ENVIADO, PENDIENTE, RECHAZADO, Cola
from sync.app.lotes import RUTA_LOTES, cerrar_ventana

from .conftest import RelojFalso

API = "https://nube.prueba"
KITS = ("KIT_001", "KIT_002", "KIT_003")


class NubeFalsa:
    """imita a lambda-ingest detras de api gateway.

    parametros:
        ninguno.

    que hace:
        guarda cada lote una sola vez (idempotencia por lote_id) y permite
        simular caidas, respuestas perdidas, errores y lotes invalidos.

    retorna:
        un manejador para httpx.mocktransport.
    """

    def __init__(self) -> None:
        """deja la nube disponible y vacia.

        parametros:
            ninguno.

        que hace:
            inicializa los registros de peticiones y los modos de fallo.

        retorna:
            nada.
        """
        self.caida = False
        self.perder_respuestas = 0
        self.codigo_forzado: int | None = None
        self.invalidos: set[str] = set()
        self.guardados: list[str] = []
        self.codigos: list[tuple[str, int]] = []
        self.claves: list[str | None] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        """atiende una peticion post /lotes.

        parametros:
            request: peticion enviada por el cliente del fog.

        que hace:
            aplica el modo de fallo activo o responde 200, 409 o 400 segun el contrato.

        retorna:
            la respuesta http; lanza connecterror si la nube esta caida.
        """
        if self.caida:
            raise httpx.ConnectError("sin internet", request=request)
        self.claves.append(request.headers.get("x-api-key"))
        lote_id = json.loads(request.content)["lote_id"]
        if self.codigo_forzado is not None:
            return self._responder(lote_id, self.codigo_forzado, {"error": "fallo forzado"})
        if lote_id in self.invalidos:
            return self._responder(lote_id, 400, {"error": "lote invalido"})
        duplicado = lote_id in self.guardados
        if not duplicado:
            self.guardados.append(lote_id)
        if self.perder_respuestas > 0:
            self.perder_respuestas -= 1
            raise httpx.ReadTimeout("respuesta perdida", request=request)
        cuerpo = {"ok": True, "lote_id": lote_id, "duplicado": duplicado}
        return self._responder(lote_id, 409 if duplicado else 200, cuerpo)

    def _responder(self, lote_id: str, codigo: int, cuerpo: dict[str, object]) -> httpx.Response:
        """arma una respuesta y la anota.

        parametros:
            lote_id: lote al que se responde.
            codigo: codigo http.
            cuerpo: cuerpo json de la respuesta.

        que hace:
            registra el par (lote_id, codigo) para las verificaciones.

        retorna:
            la respuesta http.
        """
        self.codigos.append((lote_id, codigo))
        return httpx.Response(codigo, json=cuerpo)


@pytest.fixture
def nube() -> NubeFalsa:
    """entrega una nube falsa disponible.

    parametros:
        ninguno.

    que hace:
        crea la nube sin lotes guardados.

    retorna:
        la nube falsa.
    """
    return NubeFalsa()


@pytest.fixture
def cola(almacen: Almacen) -> Cola:
    """entrega la cola offline sobre el almacen temporal.

    parametros:
        almacen: base sqlite temporal.

    que hace:
        crea la cola.

    retorna:
        la cola vacia.
    """
    return Cola(almacen)


@pytest.fixture
def cliente(almacen: Almacen, cola: Cola, nube: NubeFalsa, reloj: RelojFalso) -> ClienteNube:
    """entrega el cliente de la nube conectado a la nube falsa.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        nube: nube falsa.
        reloj: reloj falso en segundos.

    que hace:
        arma el cliente con backoff base de 2 s y tope de 60 s.

    retorna:
        el cliente.
    """
    http = httpx.Client(transport=httpx.MockTransport(nube))
    return ClienteNube(API, "clave-de-prueba", cola, almacen, http, reloj, 2, 60)


def _cerrar_ventanas(almacen: Almacen, cola: Cola, cantidad: int) -> list[str]:
    """encola varios lotes seguidos.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cantidad: numero de ventanas a cerrar.

    que hace:
        cierra ventanas sin lecturas (los kits esperados bastan para armar el lote).

    retorna:
        los lote_id generados, en orden.
    """
    creado = "2026-12-01T10:16:00"
    return [str(cerrar_ventana(almacen, cola, "pi-01", KITS, 60, creado)) for _ in range(cantidad)]


def test_caida_de_la_api_no_pierde_ni_duplica(
    almacen: Almacen, cola: Cola, cliente: ClienteNube, nube: NubeFalsa, reloj: RelojFalso
) -> None:
    """con la api caida los lotes se acumulan y al volver llegan todos una vez.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cliente: cliente de la nube.
        nube: nube falsa.
        reloj: reloj falso en segundos.

    que hace:
        envia 2 lotes, corta la nube durante 10 ventanas con reintentos,
        restablece la nube y verifica 0 perdidos, 0 duplicados y el orden.

    retorna:
        nada.
    """
    generados = _cerrar_ventanas(almacen, cola, 2)
    assert cliente.enviar_pendientes() == 2

    nube.caida = True
    for _ in range(10):
        generados += _cerrar_ventanas(almacen, cola, 1)
        reloj.avanzar(60)
        assert cliente.enviar_pendientes() == 0
    assert cola.contar(PENDIENTE) == 10
    assert len(nube.guardados) == 2

    nube.caida = False
    reloj.avanzar(60)
    assert cliente.enviar_pendientes() == 10

    assert nube.guardados == generados
    assert Counter(nube.guardados).most_common(1)[0][1] == 1
    assert (cola.contar(PENDIENTE), cola.contar(ENVIADO), cola.contar(RECHAZADO)) == (0, 12, 0)
    assert set(nube.claves) == {"clave-de-prueba"}
    assert almacen.contador("sync_lotes_enviados") == 12
    assert almacen.contador("sync_requests") == 12
    assert almacen.contador("sync_reintentos") == 10


def test_respuesta_perdida_se_resuelve_con_409(
    almacen: Almacen, cola: Cola, cliente: ClienteNube, nube: NubeFalsa, reloj: RelojFalso
) -> None:
    """si la nube guardo el lote pero la respuesta se perdio, el 409 cuenta como entregado.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cliente: cliente de la nube.
        nube: nube falsa.
        reloj: reloj falso en segundos.

    que hace:
        pierde la primera respuesta, reintenta y revisa que el lote quede
        enviado sin guardarse dos veces.

    retorna:
        nada.
    """
    primero, segundo = _cerrar_ventanas(almacen, cola, 2)
    nube.perder_respuestas = 1
    assert cliente.enviar_pendientes() == 0
    assert cola.contar(PENDIENTE) == 2
    reloj.avanzar(2)
    assert cliente.enviar_pendientes() == 2
    assert nube.codigos == [(primero, 409), (segundo, 200)]
    assert nube.guardados == [primero, segundo]
    assert cola.contar(ENVIADO) == 2
    codigos = almacen.consultar("SELECT ultimo_codigo FROM cola ORDER BY id")
    assert [fila["ultimo_codigo"] for fila in codigos] == [409, 200]
    # el 409 llega tras un reintento: es un duplicado esperado, no una colision
    assert almacen.contador("sync_duplicados") == 1
    assert almacen.contador("sync_colisiones") == 0


def test_lote_invalido_se_rechaza_y_no_bloquea(
    almacen: Almacen, cola: Cola, cliente: ClienteNube, nube: NubeFalsa
) -> None:
    """un 400 marca el lote como rechazado, sin reintentos, y la cola sigue.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cliente: cliente de la nube.
        nube: nube falsa.

    que hace:
        hace que la nube rechace el segundo de tres lotes.

    retorna:
        nada.
    """
    primero, segundo, tercero = _cerrar_ventanas(almacen, cola, 3)
    nube.invalidos.add(segundo)
    assert cliente.enviar_pendientes() == 2
    assert nube.guardados == [primero, tercero]
    assert (cola.contar(PENDIENTE), cola.contar(ENVIADO), cola.contar(RECHAZADO)) == (0, 2, 1)
    assert cliente.enviar_pendientes() == 0
    assert len(nube.codigos) == 3
    assert almacen.contador("sync_rechazados") == 1


@pytest.mark.parametrize("codigo", [401, 500, 503])
def test_errores_reintentables_conservan_el_orden(
    almacen: Almacen,
    cola: Cola,
    cliente: ClienteNube,
    nube: NubeFalsa,
    reloj: RelojFalso,
    codigo: int,
) -> None:
    """401 y 5xx se reintentan y nunca se adelanta un lote posterior.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cliente: cliente de la nube.
        nube: nube falsa.
        reloj: reloj falso en segundos.
        codigo: codigo de error que devuelve la nube.

    que hace:
        fuerza el error, comprueba que solo se intenta el primer lote y que
        nada sale de pendiente, y luego deja pasar los envios.

    retorna:
        nada.
    """
    generados = _cerrar_ventanas(almacen, cola, 3)
    nube.codigo_forzado = codigo
    assert cliente.enviar_pendientes() == 0
    assert nube.codigos == [(generados[0], codigo)]
    assert cola.contar(PENDIENTE) == 3
    nube.codigo_forzado = None
    reloj.avanzar(2)
    assert cliente.enviar_pendientes() == 3
    assert nube.guardados == generados


def test_backoff_exponencial_con_tope(
    almacen: Almacen, cola: Cola, cliente: ClienteNube, nube: NubeFalsa, reloj: RelojFalso
) -> None:
    """la espera entre reintentos se duplica hasta el tope y se reinicia al entregar.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cliente: cliente de la nube.
        nube: nube falsa.
        reloj: reloj falso en segundos.

    que hace:
        acumula fallos seguidos, revisa cada espera y que no se llame a la
        nube antes de tiempo.

    retorna:
        nada.
    """
    _cerrar_ventanas(almacen, cola, 1)
    nube.codigo_forzado = 500
    esperas = []
    for _ in range(7):
        cliente.enviar_pendientes()
        esperas.append(cliente.espera_actual())
        reloj.avanzar(cliente.espera_actual() - 0.5)
        llamadas = len(nube.codigos)
        cliente.enviar_pendientes()
        assert len(nube.codigos) == llamadas
        reloj.avanzar(0.5)
    assert esperas == [2, 4, 8, 16, 32, 60, 60]
    nube.codigo_forzado = None
    assert cliente.enviar_pendientes() == 1
    assert cliente.espera_actual() == 0
    intentos = almacen.consultar("SELECT intentos FROM cola")[0]["intentos"]
    assert intentos == 7


def test_resincronizacion_queda_medida(
    almacen: Almacen, cola: Cola, cliente: ClienteNube, nube: NubeFalsa, reloj: RelojFalso
) -> None:
    """al vaciar la cola tras una caida se registra el tiempo de resincronizacion.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cliente: cliente de la nube.
        nube: nube falsa.
        reloj: reloj falso en segundos.

    que hace:
        acumula 5 lotes con la nube caida y los entrega al volver.

    retorna:
        nada.
    """
    nube.caida = True
    _cerrar_ventanas(almacen, cola, 5)
    cliente.enviar_pendientes()
    assert almacen.consultar("SELECT * FROM resincronizaciones") == []
    nube.caida = False
    reloj.avanzar(2)
    assert cliente.enviar_pendientes() == 5
    (fila,) = almacen.consultar("SELECT * FROM resincronizaciones")
    assert fila["entregados"] == 5
    assert fila["duracion_ms"] >= 0
    assert almacen.contador("sync_bytes_enviados") == sum(
        len(e["cuerpo"].encode()) for e in almacen.consultar("SELECT cuerpo FROM cola")
    )


def test_sin_api_url_sigue_encolando(almacen: Almacen, cola: Cola, nube: NubeFalsa) -> None:
    """con API_URL vacio no se llama a la nube y los lotes quedan pendientes.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        nube: nube falsa.

    que hace:
        crea un cliente sin url, encola lotes e intenta enviar.

    retorna:
        nada.
    """
    http = httpx.Client(transport=httpx.MockTransport(nube))
    cliente = ClienteNube("", "", cola, almacen, http)
    _cerrar_ventanas(almacen, cola, 3)
    assert cliente.enviar_pendientes() == 0
    assert cola.contar(PENDIENTE) == 3
    assert nube.codigos == []


def test_clave_repetida_no_se_duplica_en_la_cola(cola: Cola) -> None:
    """encolar dos veces la misma clave deja un solo elemento.

    parametros:
        cola: cola offline.

    que hace:
        encola el mismo lote_id dos veces.

    retorna:
        nada.
    """
    assert cola.encolar("pi-01-000001", RUTA_LOTES, "{}")
    assert not cola.encolar("pi-01-000001", RUTA_LOTES, "{}")
    assert cola.contar() == 1


def test_409_en_el_primer_envio_se_registra_como_colision(
    almacen: Almacen,
    cola: Cola,
    cliente: ClienteNube,
    nube: NubeFalsa,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """un 409 sin reintento previo delata un lote_id repetido y queda visible.

    parametros:
        almacen: base sqlite temporal.
        cola: cola offline.
        cliente: cliente de la nube.
        nube: nube falsa.
        caplog: captura del log de pytest.

    que hace:
        simula una nube que conserva pi-01-000001 de una base anterior y un
        fog con el contador reiniciado que emite ese mismo lote_id.

    retorna:
        nada.
    """
    nube.guardados.append("pi-01-000001")
    primero, segundo = _cerrar_ventanas(almacen, cola, 2)
    assert primero == "pi-01-000001"
    with caplog.at_level("ERROR", logger="sync.app.cliente_nube"):
        assert cliente.enviar_pendientes() == 2
    assert nube.codigos == [(primero, 409), (segundo, 200)]
    # el contrato manda marcarlo enviado, pero el aviso y los contadores lo delatan
    assert cola.contar(ENVIADO) == 2
    assert almacen.contador("sync_duplicados") == 1
    assert almacen.contador("sync_colisiones") == 1
    assert any("pi-01-000001" in registro.getMessage() for registro in caplog.records)
