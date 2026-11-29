"""simulador de los kits para probar el fog sin hardware.

parametros:
    ninguno (el broker, los kits y el ciclo llegan desde la configuracion).

que hace:
    con FUENTE=simulado genera lecturas del contrato para KIT_001 a KIT_003 con un
    ciclo diario (el suelo se seca en las horas de sol) y pequenas diferencias por
    kit, y las publica por mqtt al broker para ejercitar el mismo camino que usan
    los esp32 reales.

retorna:
    nada; define generar_lectura, precargar_historial y simuladorkits.
"""

from __future__ import annotations

import json
import logging
import math
import random
import threading
from collections.abc import Iterable
from datetime import datetime, timedelta
from typing import Any

import paho.mqtt.client as mqtt

from comun.tiempo import ahora_ms, hora_lima

from . import model
from .decision import MotorDecision

registro = logging.getLogger(__name__)

# desfase por kit: (humedad en puntos porcentuales, temperatura en grados)
AJUSTES_KIT = {
    "KIT_001": (0.0, 0.0),
    "KIT_002": (-6.0, 1.2),
    "KIT_003": (5.0, -0.8),
}
PASO_PRECARGA_MIN = 5


def _sol(hora: float) -> float:
    """aproxima la radiacion solar relativa del dia.

    parametros:
        hora: hora del dia con decimales (0 a 24).

    que hace:
        usa medio seno entre las 6 y las 18 horas.

    retorna:
        valor entre 0 (noche) y 1 (mediodia).
    """
    if 6 <= hora <= 18:
        return math.sin((hora - 6) / 12 * math.pi)
    return 0.0


def _acotar(valor: float, minimo: float, maximo: float) -> float:
    """limita un valor a un rango y lo redondea.

    parametros:
        valor: numero a limitar.
        minimo: limite inferior.
        maximo: limite superior.

    que hace:
        recorta el valor al rango del contrato y lo deja con 2 decimales.

    retorna:
        el valor acotado.
    """
    return round(min(max(valor, minimo), maximo), 2)


def generar_lectura(
    id_kit: str, instante: datetime, seq: int, ts_envio_ms: int, ruido: random.Random
) -> dict[str, Any]:
    """genera una lectura simulada con el formato del contrato.

    parametros:
        id_kit: kit que se simula.
        instante: hora local de lima de la lectura.
        seq: numero de secuencia de la lectura.
        ts_envio_ms: instante de envio en milisegundos unix.
        ruido: generador aleatorio para el ruido de los sensores.

    que hace:
        calcula las medidas con el ciclo diario, aplica el desfase del kit y un
        ruido pequeno, y acota todo a los rangos validos del contrato.

    retorna:
        diccionario de lectura listo para serializar a json.
    """
    sol = _sol(instante.hour + instante.minute / 60 + instante.second / 3600)
    delta_humedad, delta_temp = AJUSTES_KIT.get(id_kit, (0.0, 0.0))
    return {
        "id_kit": id_kit,
        "seq": seq,
        "ts_envio_ms": ts_envio_ms,
        "timestamp": instante.isoformat(timespec="seconds"),
        "VWC_20cm_%": _acotar(45 - 18 * sol + delta_humedad + ruido.gauss(0, 0.15), 0, 100),
        "VWC_40cm_%": _acotar(52 - 10 * sol + delta_humedad + ruido.gauss(0, 0.1), 0, 100),
        "T_soil_C": _acotar(15 + 9 * sol + delta_temp + ruido.gauss(0, 0.05), -10, 60),
        "SWT_20cm_cBar": _acotar(10 + 50 * sol - delta_humedad + ruido.gauss(0, 0.3), 0, 100),
        "SWT_40cm_cBar": _acotar(8 + 35 * sol - delta_humedad + ruido.gauss(0, 0.2), 0, 100),
        "temperatura_ambiente": _acotar(14 + 12 * sol + delta_temp + ruido.gauss(0, 0.1), -20, 60),
        "modo": "simulado",
    }


def precargar_historial(motor: MotorDecision, kits: Iterable[str], ahora: datetime) -> None:
    """llena el historial de cada kit con la ultima hora simulada.

    parametros:
        motor: motor de decision cuyo historial se precarga.
        kits: kits a precargar.
        ahora: hora local de lima del arranque.

    que hace:
        genera una lectura cada 5 minutos de los 60 minutos previos y la anota
        en el historial, para que el modelo decida desde la primera lectura.

    retorna:
        nada. efecto secundario: modifica el historial en memoria del motor.
    """
    for id_kit in kits:
        ruido = random.Random(id_kit)
        for atras in range(model.HISTORIAL_MINUTOS, 0, -PASO_PRECARGA_MIN):
            instante = ahora - timedelta(minutes=atras)
            lectura = generar_lectura(id_kit, instante, 0, 1, ruido)
            medidas = {sensor: lectura[sensor] for sensor in model.SENSORES}
            motor.anotar(id_kit, lectura["timestamp"], medidas)


class SimuladorKits:
    """publica por mqtt las lecturas simuladas de los kits.

    parametros:
        host: host del broker mosquitto.
        puerto: puerto del broker.
        kits: kits a simular.
        ciclo_s: segundos entre lecturas de cada kit.

    que hace:
        mantiene un cliente mqtt propio y un hilo que publica una lectura por
        kit en cada ciclo, igual que lo harian los esp32.

    retorna:
        el simulador detenido; se arranca con iniciar().
    """

    def __init__(self, host: str, puerto: int, kits: Iterable[str], ciclo_s: float) -> None:
        """prepara el cliente mqtt y el hilo del simulador.

        parametros:
            host: host del broker.
            puerto: puerto del broker.
            kits: kits a simular.
            ciclo_s: segundos entre lecturas.

        que hace:
            crea el cliente, los generadores de ruido y los contadores de seq.

        retorna:
            nada.
        """
        self._host, self._puerto = host, puerto
        self._kits = tuple(kits)
        self._ciclo_s = ciclo_s
        self._seq = dict.fromkeys(self._kits, 0)
        self._ruido = {id_kit: random.Random(f"{id_kit}-vivo") for id_kit in self._kits}
        self._parar = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, name="simulador", daemon=True)
        self._cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="fog-simulador")
        self._cliente.on_connect = self._al_conectar

    def _al_conectar(
        self,
        cliente: mqtt.Client,
        _datos: object,
        _banderas: mqtt.ConnectFlags,
        codigo: mqtt.ReasonCode,
        _propiedades: mqtt.Properties | None,
    ) -> None:
        """anuncia los kits como online al conectar con el broker.

        parametros:
            cliente: cliente mqtt conectado.
            _datos: datos de usuario de paho (no se usan).
            _banderas: banderas de conexion (no se usan).
            codigo: resultado de la conexion.
            _propiedades: propiedades mqtt v5 (no se usan).

        que hace:
            publica online retenido en el topico estado de cada kit simulado.

        retorna:
            nada.
        """
        if codigo.is_failure:
            registro.warning("el simulador no pudo conectar al broker: %s", codigo)
            return
        for id_kit in self._kits:
            cliente.publish(f"andesgrow/{id_kit}/estado", "online", qos=1, retain=True)

    def publicar_ciclo(self) -> None:
        """publica una lectura por cada kit simulado.

        parametros:
            ninguno.

        que hace:
            genera la lectura del instante actual y la publica con qos 1 en
            andesgrow/{id_kit}/lectura.

        retorna:
            nada.
        """
        for id_kit in self._kits:
            self._seq[id_kit] += 1
            lectura = generar_lectura(
                id_kit, hora_lima(), self._seq[id_kit], ahora_ms(), self._ruido[id_kit]
            )
            self._cliente.publish(f"andesgrow/{id_kit}/lectura", json.dumps(lectura), qos=1)

    def _bucle(self) -> None:
        """publica lecturas hasta que se pida detener.

        parametros:
            ninguno.

        que hace:
            repite publicar_ciclo cada ciclo_s segundos.

        retorna:
            nada.
        """
        while not self._parar.wait(self._ciclo_s):
            self.publicar_ciclo()

    def iniciar(self) -> None:
        """arranca el simulador.

        parametros:
            ninguno.

        que hace:
            conecta al broker en segundo plano (reintenta solo) y lanza el hilo.

        retorna:
            nada. efecto secundario: crea hilos y una conexion mqtt.
        """
        self._cliente.connect_async(self._host, self._puerto, keepalive=30)
        self._cliente.loop_start()
        self._hilo.start()

    def detener(self) -> None:
        """detiene el simulador.

        parametros:
            ninguno.

        que hace:
            para el hilo de publicacion y cierra la conexion mqtt.

        retorna:
            nada.
        """
        self._parar.set()
        self._cliente.disconnect()
        self._cliente.loop_stop()
