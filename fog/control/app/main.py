"""bucle principal de fog-control (control plane del fog).

parametros:
    ninguno (se configura con las variables de fog/.env.example).

que hace:
    repite la consulta al control plane de la nube: con long polling de hasta 10 s
    el fog se entera de un comando casi al instante sin abrir puertos. si la nube
    no responde aplica backoff exponencial con tope; si API_URL esta vacio no hace
    nada (el fog trabaja solo). toca un archivo de latido para el healthcheck.

retorna:
    nada; define ejecutar y main, el punto de entrada del contenedor.
"""

from __future__ import annotations

import logging
import signal
import threading
from types import FrameType

import httpx

from comun.almacen import Almacen

from .agente import Agente
from .cliente_control import ClienteControl
from .config import Config, cargar
from .modelo_remoto import ModeloRemoto
from .publicador_mqtt import PublicadorMqtt

PAUSA_SIN_NUBE_S = 30.0
PAUSA_ENTRE_CONSULTAS_S = 0.5

registro = logging.getLogger(__name__)


def espera_tras_fallo(config: Config, fallos: int) -> float:
    """calcula la espera del backoff para los fallos seguidos.

    parametros:
        config: configuracion de fog-control.
        fallos: consultas fallidas seguidas.

    que hace:
        duplica la espera base por cada fallo, sin pasar del tope.

    retorna:
        segundos a esperar antes de volver a consultar.
    """
    if fallos <= 0:
        return PAUSA_ENTRE_CONSULTAS_S
    return min(config.backoff_tope_s, config.backoff_base_s * 2 ** (fallos - 1))


def ejecutar(config: Config, parar: threading.Event) -> None:
    """corre el bucle de fog-control hasta que se pida parar.

    parametros:
        config: configuracion de fog-control.
        parar: evento que detiene el bucle.

    que hace:
        abre el almacen, el publicador mqtt y el cliente http, y repite paso()
        del agente; un error en una vuelta se registra y no detiene el servicio.

    retorna:
        nada.
    """
    almacen = Almacen(config.db_path)
    publicador = PublicadorMqtt(config.mqtt_host, config.mqtt_port, f"fog-control-{config.fog_id}")
    publicador.iniciar()
    with httpx.Client(timeout=config.http_timeout_s) as http:
        agente = Agente(
            config,
            almacen,
            ClienteControl(config.api_url, config.api_key, config.fog_id, http),
            ModeloRemoto(config.api_url, config.model_path, almacen, http),
            publicador,
        )
        fallos = 0
        while not parar.is_set():
            if not config.api_url:
                config.latido_path.touch()
                parar.wait(PAUSA_SIN_NUBE_S)
                continue
            try:
                fallos = 0 if agente.paso() else fallos + 1
            except Exception:
                registro.exception("error en una vuelta de fog-control")
                fallos += 1
            config.latido_path.touch()
            parar.wait(espera_tras_fallo(config, fallos))
    publicador.detener()
    almacen.cerrar()


def main() -> None:
    """punto de entrada de fog-control.

    parametros:
        ninguno (lee la configuracion del entorno).

    que hace:
        configura el log, atiende sigterm y sigint para salir limpio y lanza
        el bucle.

    retorna:
        nada.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    config = cargar()
    parar = threading.Event()

    def detener(_senal: int, _marco: FrameType | None) -> None:
        """marca el fin del bucle al recibir una senal.

        parametros:
            _senal: numero de la senal recibida (no se usa).
            _marco: marco de ejecucion interrumpido (no se usa).

        que hace:
            activa el evento de parada.

        retorna:
            nada.
        """
        parar.set()

    signal.signal(signal.SIGTERM, detener)
    signal.signal(signal.SIGINT, detener)
    registro.info("fog-control %s, nube %s", config.fog_id, config.api_url or "sin configurar")
    ejecutar(config, parar)


if __name__ == "__main__":
    main()
