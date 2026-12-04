"""publicador mqtt de fog-control hacia los nodos edge.

parametros:
    ninguno (el broker llega desde la configuracion).

que hace:
    publica en el broker mosquitto local las ordenes que nacen en el control
    plane (riego manual). usa su propio cliente mqtt, separado del de
    fog-inferencia, para que un problema del control plane no toque la entrada de
    lecturas.

retorna:
    nada; define publicadormqtt y el protocolo publicador.
"""

from __future__ import annotations

import logging
from typing import Protocol

import paho.mqtt.client as mqtt

registro = logging.getLogger(__name__)


class Publicador(Protocol):
    """lo que el agente necesita para hablar con los nodos.

    parametros:
        ninguno.

    que hace:
        permite sustituir el broker real por uno falso en las pruebas.

    retorna:
        nada; es un protocolo.
    """

    def publicar(self, topico: str, carga: str) -> bool:
        """publica un mensaje con qos 1.

        parametros:
            topico: topico mqtt.
            carga: cuerpo del mensaje.

        que hace:
            entrega el mensaje al broker.

        retorna:
            true si el broker lo recibio.
        """
        ...


class PublicadorMqtt:
    """cliente mqtt que solo publica.

    parametros:
        host: host del broker.
        puerto: puerto del broker.
        id_cliente: identificador del cliente mqtt.

    que hace:
        mantiene la conexion con el broker en segundo plano y publica con qos 1.

    retorna:
        el publicador detenido; se arranca con iniciar().
    """

    def __init__(self, host: str, puerto: int, id_cliente: str) -> None:
        """prepara el cliente mqtt.

        parametros:
            host: host del broker.
            puerto: puerto del broker.
            id_cliente: identificador del cliente mqtt.

        que hace:
            crea el cliente paho.

        retorna:
            nada.
        """
        self._host, self._puerto = host, puerto
        self._cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=id_cliente)

    def iniciar(self) -> None:
        """conecta al broker en segundo plano.

        parametros:
            ninguno.

        que hace:
            paho reintenta la conexion solo si el broker no esta disponible.

        retorna:
            nada. efecto secundario: crea el hilo de red de paho.
        """
        self._cliente.connect_async(self._host, self._puerto, keepalive=30)
        self._cliente.loop_start()

    def detener(self) -> None:
        """cierra la conexion.

        parametros:
            ninguno.

        que hace:
            desconecta y para el hilo de red.

        retorna:
            nada.
        """
        self._cliente.disconnect()
        self._cliente.loop_stop()

    def publicar(self, topico: str, carga: str) -> bool:
        """publica un mensaje con qos 1 y espera a que el broker lo reciba.

        parametros:
            topico: topico mqtt.
            carga: cuerpo del mensaje.

        que hace:
            si no hay conexion no publica, para que el agente no confirme un
            comando que no salio.

        retorna:
            true si el broker confirmo la publicacion.
        """
        if not self._cliente.is_connected():
            registro.warning("sin conexion al broker: no se publico en %s", topico)
            return False
        info = self._cliente.publish(topico, carga, qos=1)
        try:
            info.wait_for_publish(timeout=5)
        except (ValueError, RuntimeError):
            return False
        return info.is_published()
