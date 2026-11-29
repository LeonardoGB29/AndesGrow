"""cliente http de fog-sync hacia la api de la nube.

parametros:
    ninguno (la api, la clave y el backoff llegan desde la configuracion).

que hace:
    envia los elementos pendientes de la cola en orden. segun el contrato: 200 y
    409 cuentan como entregado, 400 como rechazado, y cualquier otro codigo o la
    falta de respuesta se reintenta con backoff exponencial con tope. nunca se
    saca un elemento de pendiente sin una respuesta 200, 409 o 400. cada 409 se
    registra y se cuenta aparte, porque una racha de 409 delata un lote_id repetido.

retorna:
    nada; define clientenube.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable

import httpx

from comun.almacen import Almacen

from .cola import Cola, Elemento
from .lotes import RUTA_LOTES

registro = logging.getLogger(__name__)

ENTREGADO, RECHAZADO, FALLO = "entregado", "rechazado", "fallo"
CODIGOS_ENTREGADO = (200, 409)
CODIGO_DUPLICADO = 409
CODIGO_RECHAZADO = 400


class ClienteNube:
    """envia la cola a la nube con reintentos y lleva las metricas.

    parametros:
        api_url: base de la api; vacio desactiva los envios.
        api_key: clave para el header x-api-key.
        cola: cola offline de la que se toman los pendientes.
        almacen: base sqlite, donde se persisten las metricas.
        http: cliente httpx (en pruebas lleva un transporte falso).
        reloj: funcion que da el tiempo en segundos (inyectable en pruebas).
        backoff_base_s: primera espera tras un fallo.
        backoff_tope_s: espera maxima entre reintentos.

    que hace:
        entrega los pendientes en orden, aplica backoff exponencial ante
        fallos y mide bytes, requests, reintentos y tiempo de resincronizacion.

    retorna:
        el cliente listo para llamar a enviar_pendientes en cada vuelta.
    """

    def __init__(
        self,
        api_url: str,
        api_key: str,
        cola: Cola,
        almacen: Almacen,
        http: httpx.Client,
        reloj: Callable[[], float] = time.time,
        backoff_base_s: float = 2,
        backoff_tope_s: float = 60,
    ) -> None:
        """guarda las dependencias y deja el backoff en cero.

        parametros:
            api_url: base de la api de la nube.
            api_key: clave x-api-key.
            cola: cola offline.
            almacen: base sqlite compartida.
            http: cliente httpx.
            reloj: reloj en segundos.
            backoff_base_s: primera espera tras un fallo.
            backoff_tope_s: espera maxima.

        que hace:
            inicializa el estado de reintentos y de resincronizacion.

        retorna:
            nada.
        """
        self._api_url = api_url.rstrip("/")
        self._headers = {"x-api-key": api_key, "content-type": "application/json"}
        self._cola = cola
        self._almacen = almacen
        self._http = http
        self._reloj = reloj
        self._base_s, self._tope_s = backoff_base_s, backoff_tope_s
        self._fallos_seguidos = 0
        self._proximo_intento = 0.0
        self._inicio_resinc: float | None = None
        self._entregados_resinc = 0

    def espera_actual(self) -> float:
        """calcula la espera del backoff para los fallos acumulados.

        parametros:
            ninguno.

        que hace:
            duplica la espera base por cada fallo seguido, sin pasar del tope.

        retorna:
            segundos a esperar antes del siguiente intento.
        """
        if self._fallos_seguidos == 0:
            return 0.0
        return min(self._tope_s, self._base_s * 2 ** (self._fallos_seguidos - 1))

    def enviar_pendientes(self) -> int:
        """envia a la nube todos los pendientes que se pueda, en orden.

        parametros:
            ninguno.

        que hace:
            si no hay api configurada o el backoff sigue activo no hace nada.
            recorre la cola en orden y se detiene en el primer fallo para no
            alterar el orden; al vaciar la cola cierra la resincronizacion.

        retorna:
            la cantidad de elementos entregados en esta llamada.
        """
        if not self._api_url or self._reloj() < self._proximo_intento:
            return 0
        entregados = 0
        while pendientes := self._cola.pendientes():
            for elemento in pendientes:
                resultado = self._enviar(elemento)
                if resultado == FALLO:
                    return entregados
                entregados += resultado == ENTREGADO
        self._cerrar_resincronizacion()
        return entregados

    def _enviar(self, elemento: Elemento) -> str:
        """envia un elemento y registra el resultado.

        parametros:
            elemento: elemento pendiente de la cola.

        que hace:
            hace el post con x-api-key y clasifica la respuesta segun el contrato.

        retorna:
            entregado, rechazado o fallo.
        """
        cuerpo = elemento.cuerpo.encode("utf-8")
        inicio = self._reloj()
        try:
            respuesta = self._http.post(
                f"{self._api_url}{elemento.ruta}", content=cuerpo, headers=self._headers
            )
        except httpx.HTTPError as error:
            registro.warning("sin respuesta de la nube para %s: %s", elemento.clave, error)
            return self._anotar_fallo(elemento, None)
        self._almacen.incrementar("sync_requests")
        self._almacen.incrementar("sync_bytes_enviados", len(cuerpo))
        if respuesta.status_code in CODIGOS_ENTREGADO:
            return self._anotar_entrega(elemento, respuesta.status_code, inicio)
        if respuesta.status_code == CODIGO_RECHAZADO:
            registro.error("la nube rechazo %s: %s", elemento.clave, respuesta.text[:200])
            self._cola.marcar_rechazado(elemento.id, respuesta.status_code)
            self._almacen.incrementar("sync_rechazados")
            return RECHAZADO
        registro.warning("la nube respondio %s para %s", respuesta.status_code, elemento.clave)
        return self._anotar_fallo(elemento, respuesta.status_code)

    def _anotar_entrega(self, elemento: Elemento, codigo: int, inicio: float) -> str:
        """registra una entrega confirmada por la nube.

        parametros:
            elemento: elemento entregado.
            codigo: 200 o 409.
            inicio: instante en que empezo el request.

        que hace:
            marca el elemento como enviado, actualiza los contadores, reinicia
            el backoff y, si veniamos de fallos, abre la resincronizacion. los
            409 se anotan aparte para que sean visibles.

        retorna:
            la constante entregado.
        """
        if codigo == CODIGO_DUPLICADO:
            self._anotar_duplicado(elemento)
        self._cola.marcar_enviado(elemento.id, codigo)
        es_lote = elemento.ruta == RUTA_LOTES
        self._almacen.incrementar("sync_lotes_enviados" if es_lote else "sync_lecturas_enviadas")
        if self._fallos_seguidos and self._inicio_resinc is None:
            self._inicio_resinc, self._entregados_resinc = inicio, 0
        self._fallos_seguidos, self._proximo_intento = 0, 0.0
        if self._inicio_resinc is not None:
            self._entregados_resinc += 1
        return ENTREGADO

    def _anotar_duplicado(self, elemento: Elemento) -> None:
        """deja constancia de un 409 de la nube.

        parametros:
            elemento: elemento que la nube ya tenia.

        que hace:
            cuenta el duplicado en sync_duplicados. si el elemento nunca se
            habia intentado enviar, el 409 no puede venir de un reintento: la
            nube ya tenia otro lote con ese lote_id (contador reiniciado con
            el mismo FOG_ID) y los datos de este lote no se guardaron; se
            registra como error y se cuenta en sync_colisiones.

        retorna:
            nada. efecto secundario: escribe en el log y en los contadores.
        """
        self._almacen.incrementar("sync_duplicados")
        if elemento.intentos > 0:
            registro.warning("la nube ya tenia %s (409 tras un reintento)", elemento.clave)
            return
        self._almacen.incrementar("sync_colisiones")
        registro.error(
            "la nube respondio 409 a %s en su primer envio: ya existe otro lote con ese "
            "lote_id y estos datos no se guardaron; cambie FOG_ID o vacie la tabla lotes",
            elemento.clave,
        )

    def _anotar_fallo(self, elemento: Elemento, codigo: int | None) -> str:
        """registra un envio fallido y programa el reintento.

        parametros:
            elemento: elemento que no se pudo entregar.
            codigo: codigo http recibido, o none si no hubo respuesta.

        que hace:
            suma el intento, cuenta el reintento y alarga el backoff.

        retorna:
            la constante fallo.
        """
        self._cola.registrar_fallo(elemento.id, codigo)
        self._almacen.incrementar("sync_reintentos")
        self._fallos_seguidos += 1
        self._proximo_intento = self._reloj() + self.espera_actual()
        return FALLO

    def _cerrar_resincronizacion(self) -> None:
        """cierra la resincronizacion cuando la cola queda vacia.

        parametros:
            ninguno.

        que hace:
            guarda cuanto tardo el fog en vaciar la cola desde que la nube
            volvio a responder (experimento e3).

        retorna:
            nada. efecto secundario: inserta en la tabla resincronizaciones.
        """
        if self._inicio_resinc is None:
            return
        fin = self._reloj()
        duracion_ms = int((fin - self._inicio_resinc) * 1000)
        self._almacen.ejecutar(
            "INSERT INTO resincronizaciones (inicio_ms, fin_ms, duracion_ms, entregados) "
            "VALUES (?, ?, ?, ?)",
            (
                int(self._inicio_resinc * 1000),
                int(fin * 1000),
                duracion_ms,
                self._entregados_resinc,
            ),
        )
        self._almacen.fijar_contador("sync_ultima_resincronizacion_ms", duracion_ms)
        self._inicio_resinc = None
