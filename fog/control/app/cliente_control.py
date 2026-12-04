"""cliente http del control plane de la nube.

parametros:
    ninguno (la api, la clave y el fog_id llegan desde la configuracion).

que hace:
    consulta GET /control/{fog_id} (configuracion deseada y comandos pendientes) y
    confirma con POST /control/{fog_id}/ack. el fog solo inicia conexiones hacia la
    nube con x-api-key; no necesita credenciales de aws ni puertos abiertos.

retorna:
    nada; define clientecontrol.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

registro = logging.getLogger(__name__)


class ClienteControl:
    """habla con la lambda control de la nube.

    parametros:
        api_url: base de la api de la nube.
        api_key: clave para el header x-api-key.
        fog_id: identificador de este fog.
        http: cliente httpx (en pruebas lleva un transporte falso).

    que hace:
        consulta y confirma; ante cualquier fallo devuelve un resultado vacio y
        deja el detalle en el log, para que el agente aplique su backoff.

    retorna:
        el cliente listo para consultar.
    """

    def __init__(self, api_url: str, api_key: str, fog_id: str, http: httpx.Client) -> None:
        """guarda las dependencias.

        parametros:
            api_url: base de la api de la nube.
            api_key: clave x-api-key.
            fog_id: identificador de este fog.
            http: cliente httpx.

        que hace:
            prepara la ruta y los encabezados.

        retorna:
            nada.
        """
        base = api_url.rstrip("/")
        self._ruta = f"{base}/control/{fog_id}"
        self._headers = {"x-api-key": api_key}
        self._fog_id = fog_id
        self._http = http

    def _avisar(self, respuesta: httpx.Response) -> None:
        """deja en el log una respuesta que no fue 200.

        parametros:
            respuesta: respuesta de la nube.

        que hace:
            distingue el 404 (el fog no esta declarado en terraform) de los demas.

        retorna:
            nada. efecto secundario: escribe en el log.
        """
        if respuesta.status_code == 404:
            registro.error(
                "la nube no conoce el fog %s: agreguelo a fog_ids de terraform y aplique",
                self._fog_id,
            )
        else:
            registro.warning("el control plane respondio %s", respuesta.status_code)

    def consultar(self, espera_s: int) -> dict[str, Any] | None:
        """pide la configuracion deseada y los comandos pendientes.

        parametros:
            espera_s: segundos que la nube puede retener la consulta (long polling).

        que hace:
            hace get /control/{fog_id}?espera_s=n y valida la forma de la respuesta.

        retorna:
            el cuerpo con config y comandos, o none si la nube no respondio bien.
        """
        try:
            respuesta = self._http.get(
                self._ruta, params={"espera_s": espera_s}, headers=self._headers
            )
        except httpx.HTTPError as error:
            registro.warning("sin respuesta del control plane: %s", error)
            return None
        if respuesta.status_code != 200:
            self._avisar(respuesta)
            return None
        try:
            cuerpo = respuesta.json()
        except ValueError:
            registro.warning("el control plane respondio un cuerpo que no es json")
            return None
        if not isinstance(cuerpo, dict) or not isinstance(cuerpo.get("comandos"), list):
            registro.warning("el control plane respondio un cuerpo inesperado")
            return None
        return cuerpo

    def confirmar(self, recibos: list[str], estado: dict[str, Any]) -> bool:
        """confirma comandos aplicados e informa el estado del fog.

        parametros:
            recibos: recibos de los comandos ya aplicados (hasta 10).
            estado: config_version y modelo_version que el fog tiene aplicados.

        que hace:
            hace post /control/{fog_id}/ack; la nube borra los comandos y guarda
            el estado como latido.

        retorna:
            true si la nube lo acepto.
        """
        try:
            respuesta = self._http.post(
                f"{self._ruta}/ack",
                json={"recibos": recibos, "estado": estado},
                headers=self._headers,
            )
        except httpx.HTTPError as error:
            registro.warning("sin respuesta al confirmar comandos: %s", error)
            return False
        if respuesta.status_code != 200:
            self._avisar(respuesta)
            return False
        return True
