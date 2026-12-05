"""agente del control plane del fog.

parametros:
    ninguno (la configuracion llega desde config.py).

que hace:
    en cada vuelta consulta a la nube, aplica la configuracion deseada y los
    comandos pendientes, y confirma lo aplicado informando su estado.

    configuracion (nivel): si la version de la nube difiere de la guardada, se
    valida y se escribe en sqlite (comun.config_remota); fog-inferencia y
    fog-sync la aplican en caliente. un fog que estuvo apagado converge con la
    primera consulta, sin depender de que sus comandos sigan en la cola.

    comandos (evento): se aplican una sola vez aunque la nube los entregue de
    nuevo (se recuerda el id de los ultimos 100). solo se confirman los que se
    aplicaron: uno que falla (por ejemplo, riego manual sin conexion al broker)
    reaparece en la cola a los 60 s.

    nada de esto toca el camino de lecturas y decisiones: si este servicio o la
    nube caen, el data plane sigue con la ultima configuracion guardada.

retorna:
    nada; define agente.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Any, Protocol

from comun import config_remota
from comun.almacen import Almacen
from comun.tiempo import ahora_ms

from .cliente_control import ClienteControl
from .config import Config
from .modelo_remoto import AJUSTE_VERSION as AJUSTE_MODELO
from .publicador_mqtt import Publicador

registro = logging.getLogger(__name__)

AJUSTE_APLICADOS = "comandos_aplicados"
MAX_APLICADOS = 100
MINUTOS_MAX = 60
TIPO_CONFIG, TIPO_MODELO, TIPO_RIEGO = "config", "modelo", "riego_manual"


class RevisorModelo(Protocol):
    """lo que el agente necesita del gestor del modelo.

    parametros:
        ninguno.

    que hace:
        permite sustituir la descarga real por una falsa en las pruebas.

    retorna:
        nada; es un protocolo.
    """

    def revisar(self) -> bool:
        """consulta la nube y descarga el modelo si cambio.

        parametros:
            ninguno.

        que hace:
            compara la version vigente con la instalada.

        retorna:
            true si se instalo un modelo nuevo.
        """
        ...


class Agente:
    """aplica en el fog lo que decide la nube.

    parametros:
        config: configuracion de fog-control.
        almacen: base sqlite compartida con el data plane.
        cliente: cliente del control plane de la nube.
        modelo: gestor de la descarga del modelo.
        publicador: salida mqtt hacia los nodos.
        reloj: funcion que da el tiempo monotono en segundos (inyectable en pruebas).

    que hace:
        ejecuta una vuelta del control plane cada vez que se llama a paso().

    retorna:
        el agente listo para ejecutar.
    """

    def __init__(
        self,
        config: Config,
        almacen: Almacen,
        cliente: ClienteControl,
        modelo: RevisorModelo,
        publicador: Publicador,
        reloj: Callable[[], float] = time.monotonic,
    ) -> None:
        """guarda las dependencias.

        parametros:
            config: configuracion de fog-control.
            almacen: base sqlite compartida.
            cliente: cliente de la nube.
            modelo: gestor del modelo.
            publicador: salida mqtt.
            reloj: reloj monotono.

        que hace:
            deja programada la primera consulta del modelo y la primera confirmacion.

        retorna:
            nada.
        """
        self._config = config
        self._almacen = almacen
        self._cliente = cliente
        self._modelo = modelo
        self._publicador = publicador
        self._reloj = reloj
        self._proximo_modelo = reloj()
        self._ultima_confirmacion: float | None = None
        self._version_rechazada: int | None = None

    def paso(self) -> bool:
        """ejecuta una vuelta del control plane.

        parametros:
            ninguno.

        que hace:
            consulta a la nube (con long polling), aplica configuracion y
            comandos, revisa el modelo cuando toca y confirma.

        retorna:
            true si la nube respondio; false si hay que aplicar backoff.
        """
        respuesta = self._cliente.consultar(self._config.espera_s)
        if respuesta is None:
            return False
        self._aplicar_config(respuesta.get("config"))
        recibos = self._aplicar_comandos(respuesta["comandos"])
        self._revisar_modelo()
        self._confirmar(recibos)
        return True

    def _aplicar_config(self, remota: object) -> None:
        """guarda la configuracion deseada si su version cambio.

        parametros:
            remota: campo config de la respuesta (con version) o none.

        que hace:
            ignora una configuracion igual a la guardada o invalida; una
            invalida se avisa una sola vez por version.

        retorna:
            nada. efecto secundario: escribe en la tabla ajustes.
        """
        if not isinstance(remota, dict):
            return
        version = remota.get("version")
        if isinstance(version, bool) or not isinstance(version, int):
            return
        if version == config_remota.version_guardada(self._almacen):
            return
        config = config_remota.validar({k: v for k, v in remota.items() if k != "version"})
        if config is None:
            if self._version_rechazada != version:
                registro.error("configuracion %s de la nube invalida; se ignora", version)
                self._version_rechazada = version
            return
        config_remota.guardar(self._almacen, version, config)
        self._almacen.incrementar("control_config_aplicadas")
        registro.info("configuracion %s aplicada: %s", version, config)

    def _aplicados(self) -> list[str]:
        """lee los ids de los ultimos comandos aplicados.

        parametros:
            ninguno.

        que hace:
            decodifica el ajuste comandos_aplicados.

        retorna:
            lista de ids, del mas viejo al mas nuevo.
        """
        try:
            ids = json.loads(self._almacen.ajuste(AJUSTE_APLICADOS) or "[]")
        except ValueError:
            return []
        return [i for i in ids if isinstance(i, str)] if isinstance(ids, list) else []

    def _aplicar_comandos(self, comandos: list[Any]) -> list[str]:
        """aplica los comandos pendientes.

        parametros:
            comandos: lista de comandos de la respuesta, cada uno con su recibo.

        que hace:
            salta los ya aplicados, ejecuta el resto en orden de creacion y
            recuerda los ids aplicados.

        retorna:
            recibos de los comandos que se pueden confirmar.
        """
        aplicados = self._aplicados()
        recibos: list[str] = []
        validos = [c for c in comandos if isinstance(c, dict) and isinstance(c.get("recibo"), str)]
        for comando in sorted(validos, key=lambda c: str(c.get("creado", ""))):
            if comando.get("id") not in aplicados:
                if not self._ejecutar(comando):
                    continue
                aplicados.append(str(comando.get("id")))
            recibos.append(comando["recibo"])
        self._almacen.fijar_ajuste(AJUSTE_APLICADOS, json.dumps(aplicados[-MAX_APLICADOS:]))
        return recibos

    def _ejecutar(self, comando: dict[str, Any]) -> bool:
        """ejecuta un comando.

        parametros:
            comando: comando con tipo y sus datos.

        que hace:
            config no necesita accion (la configuracion se aplica por nivel);
            modelo adelanta la consulta de version; riego_manual publica una
            orden en el broker local. un comando desconocido o mal formado se
            descarta para que no vuelva a la cola.

        retorna:
            false si debe reintentarse (el broker no recibio la orden); true si
            quedo aplicado o descartado.
        """
        tipo = comando.get("tipo")
        if tipo == TIPO_CONFIG:
            return True
        if tipo == TIPO_MODELO:
            self._modelo.revisar()
            self._almacen.incrementar("control_comandos_modelo")
            return True
        if tipo == TIPO_RIEGO:
            return self._riego_manual(comando)
        registro.warning("comando desconocido %r: se descarta", tipo)
        return True

    def _riego_manual(self, comando: dict[str, Any]) -> bool:
        """publica una orden de riego manual para un kit de esta parcela.

        parametros:
            comando: comando riego_manual con id_kit y minutos.

        que hace:
            valida el kit y la duracion y publica la orden del contrato (seccion
            4) con seq_ref 0. el nodo ignora las ordenes automaticas mientras
            dura el riego, asi que la orden manual no se pisa.

        retorna:
            false si el broker no recibio la orden; true si salio o se descarto.
        """
        id_kit, minutos = comando.get("id_kit"), comando.get("minutos")
        valido = (
            id_kit in self._config.kits
            and isinstance(minutos, int)
            and not isinstance(minutos, bool)
            and 1 <= minutos <= MINUTOS_MAX
        )
        if not valido:
            registro.warning("riego manual descartado, kit o minutos invalidos: %s", comando)
            return True
        orden = {
            "id_kit": id_kit,
            "accion": "regar",
            "minutos": minutos,
            "estado_hidrico": "bajo",
            "seq_ref": 0,
            "ts_decision_ms": ahora_ms(),
        }
        if not self._publicador.publicar(f"andesgrow/{id_kit}/orden", json.dumps(orden)):
            return False
        self._almacen.incrementar("ordenes_manuales")
        registro.info("riego manual publicado: %s %s min", id_kit, minutos)
        return True

    def _revisar_modelo(self) -> None:
        """consulta la version del modelo cuando toca.

        parametros:
            ninguno.

        que hace:
            llama a la nube una vez por INTERVALO_MODELO_S.

        retorna:
            nada.
        """
        if self._reloj() < self._proximo_modelo:
            return
        self._proximo_modelo = self._reloj() + self._config.intervalo_modelo_s
        self._modelo.revisar()

    def _confirmar(self, recibos: list[str]) -> None:
        """confirma los comandos aplicados e informa el estado del fog.

        parametros:
            recibos: recibos de los comandos aplicados.

        que hace:
            confirma cuando hay comandos o cuando pasaron CONTROL_LATIDO_S desde
            la ultima confirmacion, que tambien sirve de latido ante la nube.

        retorna:
            nada. efecto secundario: llama a la nube.
        """
        ahora = self._reloj()
        toca_latido = (
            self._ultima_confirmacion is None
            or ahora - self._ultima_confirmacion >= self._config.latido_s
        )
        if not recibos and not toca_latido:
            return
        estado = {
            "config_version": config_remota.version_guardada(self._almacen),
            "modelo_version": self._almacen.ajuste(AJUSTE_MODELO),
        }
        if self._cliente.confirmar(recibos, estado):
            self._ultima_confirmacion = ahora
