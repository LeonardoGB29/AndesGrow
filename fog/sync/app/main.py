"""bucle principal de fog-sync.

parametros:
    ninguno (se configura con las variables de fog/.env.example).

que hace:
    en cada vuelta: cierra la ventana si ya paso VENTANA_S (o encola las lecturas
    crudas en MODO_EXPERIMENTO=crudo), intenta vaciar la cola hacia la nube, revisa
    cada hora si hay un modelo nuevo y toca el archivo de latido del healthcheck.
    si API_URL esta vacio sigue encolando sin fallar. las ventanas se programan
    desde el cierre previsto, para que no acumulen deriva.

retorna:
    nada; define sincronizador, ejecutar y main, el punto de entrada del
    contenedor.
"""

from __future__ import annotations

import logging
import signal
import threading
import time
from types import FrameType

import httpx

from comun.almacen import Almacen
from comun.tiempo import ahora_ms, iso_lima

from .cliente_nube import ClienteNube
from .cola import CONTADOR_LOTE, Cola
from .config import Config, cargar
from .lotes import CURSOR_DECISIONES, CURSOR_LECTURAS, cerrar_ventana, encolar_crudas
from .modelo_remoto import ModeloRemoto

PASO_S = 2.0

registro = logging.getLogger(__name__)


class Sincronizador:
    """coordina la cola, el cliente de la nube y la descarga del modelo.

    parametros:
        config: configuracion de fog-sync.
        almacen: base sqlite compartida.
        http: cliente httpx hacia la nube.

    que hace:
        ejecuta una vuelta del bucle cada vez que se llama a paso().

    retorna:
        el sincronizador listo para ejecutar.
    """

    def __init__(self, config: Config, almacen: Almacen, http: httpx.Client) -> None:
        """arma los componentes del bucle.

        parametros:
            config: configuracion de fog-sync.
            almacen: base sqlite compartida.
            http: cliente httpx.

        que hace:
            crea la cola, el cliente de la nube y el gestor del modelo,
            programa el primer cierre de ventana y avisa si el contador de
            lotes empieza de cero con la nube configurada.

        retorna:
            nada.
        """
        self._config = config
        self._almacen = almacen
        self._cola = Cola(almacen)
        self._cliente = ClienteNube(
            config.api_url,
            config.api_key,
            self._cola,
            almacen,
            http,
            backoff_base_s=config.backoff_base_s,
            backoff_tope_s=config.backoff_tope_s,
        )
        self._modelo = ModeloRemoto(config.api_url, config.model_path, almacen, http)
        self._proximo_cierre = time.monotonic() + config.ventana_s
        self._proximo_modelo = time.monotonic()
        self._avisar_contador_nuevo()

    def _avisar_contador_nuevo(self) -> None:
        """avisa cuando el lote_id va a empezar de nuevo desde 000001.

        parametros:
            ninguno.

        que hace:
            si hay nube configurada y la base no tiene contador de lotes (base
            nueva o volumen borrado), recuerda que la nube rechaza con 409 los
            lote_id que ya recibio de este FOG_ID.

        retorna:
            nada. efecto secundario: escribe en el log.
        """
        if self._config.api_url and self._almacen.contador(CONTADOR_LOTE) == 0:
            registro.warning(
                "el contador de lotes de %s empieza en 000001: si la nube ya recibio lotes "
                "de este FOG_ID respondera 409 y esos datos no se guardaran; use otro FOG_ID "
                "o vacie la tabla lotes de la nube",
                self._config.fog_id,
            )

    def _reprogramar_cierre(self) -> None:
        """programa el siguiente cierre de ventana sin acumular deriva.

        parametros:
            ninguno.

        que hace:
            avanza el cierre exactamente VENTANA_S desde el cierre previsto, no
            desde el momento en que se detecto; solo si el bucle se atraso mas
            de una ventana vuelve a anclar en el instante actual, para no
            cerrar varias ventanas seguidas.

        retorna:
            nada.
        """
        ahora = time.monotonic()
        self._proximo_cierre += self._config.ventana_s
        if self._proximo_cierre <= ahora:
            self._proximo_cierre = ahora + self._config.ventana_s

    def espera_hasta_cierre(self) -> float:
        """calcula cuanto puede dormir el bucle sin pasarse del cierre de ventana.

        parametros:
            ninguno.

        que hace:
            en modo lotes limita la pausa normal del bucle al tiempo que falta
            para el proximo cierre, para que la ventana se cierre a su hora y
            no hasta un paso despues.

        retorna:
            segundos de pausa, entre 0 y PASO_S.
        """
        if self._config.modo_experimento == "crudo":
            return PASO_S
        return min(PASO_S, max(0.0, self._proximo_cierre - time.monotonic()))

    def _encolar(self) -> None:
        """pasa lo nuevo de la ventana a la cola.

        parametros:
            ninguno.

        que hace:
            en modo crudo encola cada lectura nueva; en modo lotes cierra la
            ventana cuando se cumple VENTANA_S y purga los datos antiguos. un
            kit sin lecturas en la ventana y callado por mas de CICLO_S *
            CICLOS_CAIDA se reporta caido.

        retorna:
            nada.
        """
        if self._config.modo_experimento == "crudo":
            encolar_crudas(self._almacen, self._cola, self._config.fog_id)
            return
        if time.monotonic() < self._proximo_cierre:
            return
        self._reprogramar_cierre()
        limite_caida_ms = ahora_ms() - int(self._config.ciclo_s * self._config.ciclos_caida * 1000)
        lote_id = cerrar_ventana(
            self._almacen,
            self._cola,
            self._config.fog_id,
            self._config.kits,
            self._config.ventana_s,
            iso_lima(),
            limite_caida_ms,
        )
        registro.info("lote %s encolado, pendientes: %s", lote_id, self._cola.contar())
        self._purgar()

    def _purgar(self) -> None:
        """borra los datos que superan la retencion.

        parametros:
            ninguno.

        que hace:
            elimina lecturas y decisiones ya agregadas y envios confirmados
            con mas de RETENCION_HORAS de antiguedad.

        retorna:
            nada.
        """
        limite_ms = ahora_ms() - int(self._config.retencion_horas * 3_600_000)
        self._almacen.purgar(
            limite_ms,
            self._almacen.contador(CURSOR_LECTURAS),
            self._almacen.contador(CURSOR_DECISIONES),
        )

    def _revisar_modelo(self) -> None:
        """consulta la version del modelo cuando toca.

        parametros:
            ninguno.

        que hace:
            llama a la nube una vez por INTERVALO_MODELO_S.

        retorna:
            nada.
        """
        if time.monotonic() < self._proximo_modelo:
            return
        self._proximo_modelo = time.monotonic() + self._config.intervalo_modelo_s
        self._modelo.revisar()

    def paso(self) -> None:
        """ejecuta una vuelta del bucle.

        parametros:
            ninguno.

        que hace:
            encola lo nuevo, envia los pendientes, revisa el modelo y toca el
            archivo de latido.

        retorna:
            nada. efecto secundario: escribe en sqlite y llama a la nube.
        """
        self._encolar()
        self._cliente.enviar_pendientes()
        self._revisar_modelo()
        self._config.latido_path.touch()


def ejecutar(config: Config, parar: threading.Event) -> None:
    """corre el bucle de fog-sync hasta que se pida parar.

    parametros:
        config: configuracion de fog-sync.
        parar: evento que detiene el bucle.

    que hace:
        abre el almacen y el cliente http y repite paso() cada 2 segundos (o
        antes, si toca cerrar una ventana); un error en una vuelta se registra
        y no detiene el servicio.

    retorna:
        nada.
    """
    almacen = Almacen(config.db_path)
    with httpx.Client(timeout=config.http_timeout_s) as http:
        sincronizador = Sincronizador(config, almacen, http)
        while not parar.is_set():
            try:
                sincronizador.paso()
            except Exception:
                registro.exception("error en una vuelta de fog-sync")
            parar.wait(sincronizador.espera_hasta_cierre())
    almacen.cerrar()


def main() -> None:
    """punto de entrada de fog-sync.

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
    registro.info(
        "fog-sync %s, modo %s, nube %s",
        config.fog_id,
        config.modo_experimento,
        config.api_url or "sin configurar",
    )
    ejecutar(config, parar)


if __name__ == "__main__":
    main()
