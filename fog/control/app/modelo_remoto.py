"""descarga del modelo versionado en la nube.

parametros:
    ninguno (la api y MODEL_PATH llegan desde la configuracion).

que hace:
    cada hora (o al recibir un comando "modelo") fog-control pregunta por
    get /modelo/version; si la version cambio baja
    el .pkl de la url prefirmada a un temporal y lo mueve con reemplazo atomico a
    MODEL_PATH, donde fog-inferencia lo detecta por mtime y lo recarga.

retorna:
    nada; define modeloremoto.
"""

from __future__ import annotations

import logging
import os
import tempfile
from pathlib import Path
from typing import Any

import httpx

from comun.almacen import Almacen

registro = logging.getLogger(__name__)

AJUSTE_VERSION = "modelo_version"


class ModeloRemoto:
    """mantiene el modelo local al dia con el de la nube.

    parametros:
        api_url: base de la api de la nube; vacio desactiva la consulta.
        ruta_modelo: destino del .pkl en el volumen compartido.
        almacen: base sqlite, donde se recuerda la version instalada.
        http: cliente httpx (en pruebas lleva un transporte falso).

    que hace:
        compara la version de la nube con la instalada y descarga la nueva.

    retorna:
        el objeto listo para llamar a revisar periodicamente.
    """

    def __init__(
        self, api_url: str, ruta_modelo: Path, almacen: Almacen, http: httpx.Client
    ) -> None:
        """guarda las dependencias.

        parametros:
            api_url: base de la api de la nube.
            ruta_modelo: destino del modelo.
            almacen: base sqlite compartida.
            http: cliente httpx.

        que hace:
            deja configurada la consulta de version.

        retorna:
            nada.
        """
        self._api_url = api_url.rstrip("/")
        self._ruta = ruta_modelo
        self._almacen = almacen
        self._http = http

    def _consultar_version(self) -> dict[str, Any] | None:
        """pregunta a la nube por la version vigente del modelo.

        parametros:
            ninguno.

        que hace:
            hace get /modelo/version y valida que la respuesta sea un objeto json.

        retorna:
            el cuerpo de la respuesta, o none si la nube no respondio bien.
        """
        try:
            respuesta = self._http.get(f"{self._api_url}/modelo/version")
            respuesta.raise_for_status()
            info = respuesta.json()
        except (httpx.HTTPError, ValueError) as error:
            registro.warning("no se pudo consultar la version del modelo: %s", error)
            return None
        return info if isinstance(info, dict) else None

    def _descargar(self, url: str, tamano: int | None) -> bool:
        """descarga el modelo a un temporal y lo instala de forma atomica.

        parametros:
            url: url prefirmada de s3.
            tamano: tamano esperado en bytes, si la nube lo informo.

        que hace:
            escribe en un temporal de la misma carpeta, verifica el tamano y
            reemplaza el archivo del modelo con os.replace.

        retorna:
            true si el modelo quedo instalado; false si la descarga fallo, en
            cuyo caso se conserva el modelo anterior.
        """
        self._ruta.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporal = tempfile.mkstemp(dir=self._ruta.parent, suffix=".tmp")
        try:
            with os.fdopen(descriptor, "wb") as destino, self._http.stream("GET", url) as origen:
                origen.raise_for_status()
                for bloque in origen.iter_bytes():
                    destino.write(bloque)
            if tamano is not None and os.path.getsize(temporal) != tamano:
                raise ValueError("el tamano descargado no coincide con el informado")
            os.replace(temporal, self._ruta)
        except (httpx.HTTPError, OSError, ValueError) as error:
            registro.warning("no se pudo descargar el modelo: %s", error)
            Path(temporal).unlink(missing_ok=True)
            return False
        return True

    def revisar(self) -> bool:
        """revisa si hay un modelo nuevo y lo instala.

        parametros:
            ninguno.

        que hace:
            consulta la version; si no hay modelo en la nube o es la misma ya
            instalada, conserva el modelo actual. si cambio, lo descarga.

        retorna:
            true si se instalo un modelo nuevo. efecto secundario: reemplaza
            el archivo de MODEL_PATH y guarda la version instalada.
        """
        if not self._api_url:
            return False
        info = self._consultar_version()
        if info is None:
            return False
        version, url = info.get("version"), info.get("url")
        if not version or not url or version == self._almacen.ajuste(AJUSTE_VERSION):
            return False
        if not self._descargar(str(url), info.get("tamano_bytes")):
            return False
        self._almacen.fijar_ajuste(AJUSTE_VERSION, str(version))
        registro.info("modelo actualizado a la version %s", version)
        return True
