"""estado de los kits y deteccion de kit caido.

parametros:
    ninguno (el ciclo y los ciclos de caida llegan desde la configuracion).

que hace:
    un kit se considera caido si no llegan lecturas en 3 ciclos de 10 s
    (configurable) o si el broker entrega su last will offline. el kit caido queda
    con estado_hidrico revisar, accion revisar y online false.

retorna:
    nada; define estadokit y monitorkits.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace

from comun.almacen import Almacen
from comun.tiempo import ahora_ms

from .decision import DECISION_REVISAR, Decision
from .schemas import Lectura


@dataclass(frozen=True)
class EstadoKit:
    """ultimo estado conocido de un kit.

    parametros:
        id_kit: identificador del kit.
        online: false si el fog lo considera caido.
        estado_mqtt: ultimo texto recibido en el topico estado.
        ultima_lectura_ms: instante de recepcion de la ultima lectura valida.
        lectura: ultima lectura valida, si hubo alguna desde el arranque.
        decision: ultima decision asociada al kit.

    que hace:
        agrupa lo que el fog sabe del kit para la api local y para el lote.

    retorna:
        el estado inmutable del kit.
    """

    id_kit: str
    online: bool = False
    estado_mqtt: str | None = None
    ultima_lectura_ms: int | None = None
    lectura: Lectura | None = None
    decision: Decision = DECISION_REVISAR


class MonitorKits:
    """lleva el estado de cada kit y detecta los caidos.

    parametros:
        almacen: base sqlite compartida, donde se persiste el estado.
        kits: kits esperados en la parcela.
        ciclo_s: segundos entre lecturas de un kit.
        ciclos_caida: ciclos sin lecturas para declarar caido un kit.
        reloj_ms: funcion que da el instante actual en milisegundos.

    que hace:
        recupera el estado guardado, registra lecturas, decisiones y mensajes
        del topico estado, y marca como caido al kit que deja de reportar.

    retorna:
        el monitor listo para usarse desde varios hilos.
    """

    def __init__(
        self,
        almacen: Almacen,
        kits: Iterable[str],
        ciclo_s: float = 10,
        ciclos_caida: int = 3,
        reloj_ms: Callable[[], int] = ahora_ms,
    ) -> None:
        """crea el monitor y recupera el estado persistido.

        parametros:
            almacen: base sqlite compartida.
            kits: kits esperados.
            ciclo_s: segundos entre lecturas.
            ciclos_caida: ciclos sin lecturas que se toleran.
            reloj_ms: reloj en milisegundos (inyectable en pruebas).

        que hace:
            carga las filas de estado_kits y crea como caidos los kits
            esperados que todavia no tienen fila.

        retorna:
            nada. efecto secundario: escribe en estado_kits.
        """
        self._almacen = almacen
        self._reloj_ms = reloj_ms
        self._limite_ms = int(ciclo_s * ciclos_caida * 1000)
        self._inicio_ms = reloj_ms()
        self._candado = threading.Lock()
        self._kits = {
            id_kit: self._desde_fila(fila) for id_kit, fila in almacen.estados_kits().items()
        }
        for id_kit in kits:
            if id_kit not in self._kits:
                self._kits[id_kit] = EstadoKit(id_kit=id_kit)
                self._persistir(self._kits[id_kit])

    @staticmethod
    def _desde_fila(fila: sqlite3.Row) -> EstadoKit:
        """reconstruye el estado de un kit desde su fila persistida.

        parametros:
            fila: fila de la tabla estado_kits.

        que hace:
            arma la decision y el estado con los valores guardados.

        retorna:
            el estado del kit sin lectura en memoria.
        """
        decision = Decision(
            accion=str(fila["accion"]),
            minutos=int(fila["minutos"]),
            estado_hidrico=str(fila["estado_hidrico"]),
            nivel_alerta="ninguna",
            mensaje="estado recuperado tras reiniciar el fog",
        )
        ultima = fila["ultima_lectura_ms"]
        return EstadoKit(
            id_kit=str(fila["id_kit"]),
            online=bool(fila["online"]),
            estado_mqtt=None if fila["estado_mqtt"] is None else str(fila["estado_mqtt"]),
            ultima_lectura_ms=None if ultima is None else int(ultima),
            decision=decision,
        )

    def _persistir(self, estado: EstadoKit) -> None:
        """guarda el estado de un kit en sqlite.

        parametros:
            estado: estado a guardar.

        que hace:
            inserta o reemplaza la fila del kit en estado_kits.

        retorna:
            nada.
        """
        self._almacen.guardar_estado_kit(
            id_kit=estado.id_kit,
            online=estado.online,
            estado_mqtt=estado.estado_mqtt,
            ultima_lectura_ms=estado.ultima_lectura_ms,
            accion=estado.decision.accion,
            minutos=estado.decision.minutos,
            estado_hidrico=estado.decision.estado_hidrico,
            actualizado_ms=self._reloj_ms(),
        )

    def registrar(self, lectura: Lectura, decision: Decision, recibido_ms: int) -> None:
        """registra una lectura valida y su decision.

        parametros:
            lectura: lectura validada del kit.
            decision: decision tomada para esa lectura.
            recibido_ms: instante de recepcion de la lectura.

        que hace:
            marca el kit como online y actualiza su ultima lectura y decision.

        retorna:
            nada. efecto secundario: escribe en estado_kits.
        """
        with self._candado:
            previo = self._kits.get(lectura.id_kit, EstadoKit(id_kit=lectura.id_kit))
            estado = replace(
                previo,
                online=True,
                estado_mqtt="online" if previo.estado_mqtt == "offline" else previo.estado_mqtt,
                ultima_lectura_ms=recibido_ms,
                lectura=lectura,
                decision=decision,
            )
            self._kits[lectura.id_kit] = estado
            self._persistir(estado)

    def registrar_estado_mqtt(self, id_kit: str, texto: str) -> None:
        """registra un mensaje del topico andesgrow/{id_kit}/estado.

        parametros:
            id_kit: kit al que pertenece el mensaje.
            texto: online u offline (last will).

        que hace:
            guarda el texto; si es offline marca el kit como caido de inmediato.

        retorna:
            nada. efecto secundario: escribe en estado_kits y en decisiones.
        """
        with self._candado:
            previo = self._kits.get(id_kit, EstadoKit(id_kit=id_kit))
            self._kits[id_kit] = replace(previo, estado_mqtt=texto)
            if texto == "offline":
                self._marcar_caido(id_kit)
            else:
                self._persistir(self._kits[id_kit])

    def _marcar_caido(self, id_kit: str) -> None:
        """marca un kit como caido.

        parametros:
            id_kit: kit que dejo de reportar.

        que hace:
            pone online en false con la decision revisar y, si antes estaba
            online, registra esa decision para que el lote la refleje.

        retorna:
            nada. efecto secundario: escribe en estado_kits y en decisiones.
        """
        previo = self._kits[id_kit]
        self._kits[id_kit] = replace(previo, online=False, decision=DECISION_REVISAR)
        with self._almacen.transaccion():
            self._persistir(self._kits[id_kit])
            if previo.online:
                self._almacen.guardar_decision(
                    id_kit=id_kit,
                    seq_ref=None,
                    accion=DECISION_REVISAR.accion,
                    minutos=DECISION_REVISAR.minutos,
                    estado_hidrico=DECISION_REVISAR.estado_hidrico,
                    ts_decision_ms=self._reloj_ms(),
                    origen="fog",
                    mensaje=DECISION_REVISAR.mensaje,
                )

    def revisar(self) -> list[str]:
        """busca kits que dejaron de enviar lecturas.

        parametros:
            ninguno.

        que hace:
            compara la ultima lectura de cada kit online con el limite de
            ciclos; tras un reinicio del fog cuenta desde el arranque para no
            dar falsas alarmas.

        retorna:
            lista de kits que pasaron a caidos en esta revision.
        """
        ahora = self._reloj_ms()
        caidos = []
        with self._candado:
            for id_kit, estado in self._kits.items():
                referencia = max(estado.ultima_lectura_ms or 0, self._inicio_ms)
                if estado.online and ahora - referencia > self._limite_ms:
                    self._marcar_caido(id_kit)
                    caidos.append(id_kit)
        return caidos

    def obtener(self, id_kit: str) -> EstadoKit | None:
        """da el estado de un kit.

        parametros:
            id_kit: identificador del kit.

        que hace:
            busca el kit entre los conocidos.

        retorna:
            el estado del kit o none si nunca se vio ni se esperaba.
        """
        with self._candado:
            return self._kits.get(id_kit)

    def todos(self) -> list[EstadoKit]:
        """da el estado de todos los kits.

        parametros:
            ninguno.

        que hace:
            copia los estados conocidos (esperados y vistos por mqtt).

        retorna:
            lista ordenada por id_kit.
        """
        with self._candado:
            return [self._kits[id_kit] for id_kit in sorted(self._kits)]
