"""entrada mqtt de fog-inferencia.

parametros:
    ninguno (el broker y la tolerancia de reloj llegan desde la configuracion).

que hace:
    procesadormensajes contiene la logica (validar, guardar, decidir, registrar) y
    no depende del broker; consumidormqtt la conecta a mosquitto: se suscribe a
    andesgrow/+/lectura, andesgrow/+/estado y andesgrow/+/metricas y publica la
    orden en andesgrow/{id_kit}/orden con qos 1. si el reloj de un nodo no
    coincide con el del fog, la lectura entra al historial con la hora del fog.

retorna:
    nada; define procesadormensajes y consumidormqtt.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime

import paho.mqtt.client as mqtt
from pydantic import ValidationError

from comun.almacen import Almacen
from comun.tiempo import ahora_ms, hora_lima

from .decision import Decision, MotorDecision
from .estado import MonitorKits
from .schemas import Lectura, MetricaRtt, Orden

registro = logging.getLogger(__name__)

RAIZ = "andesgrow"
SUSCRIPCIONES = (f"{RAIZ}/+/lectura", f"{RAIZ}/+/estado", f"{RAIZ}/+/metricas")
ESTADOS_MQTT = ("online", "offline")
ORIGEN_DESCONOCIDO = "desconocido"
TOLERANCIA_RELOJ_S = 300.0


class ProcesadorMensajes:
    """procesa los mensajes mqtt de los kits sin depender del broker.

    parametros:
        almacen: base sqlite compartida.
        motor: motor de decision con el historial por kit.
        monitor: monitor del estado de los kits.
        decisor_nube: funcion que pide la decision a la nube; solo con
            MODO_DECISION=nube (experimento e1). si es none decide el fog.
        reloj_ms: reloj en milisegundos (inyectable en pruebas).
        tolerancia_reloj_s: diferencia maxima entre el timestamp del nodo y
            el reloj del fog para usar el timestamp del nodo en el historial.

    que hace:
        valida cada lectura con el contrato, la guarda cruda, decide el riego,
        registra la decision y devuelve la orden a publicar.

    retorna:
        el procesador listo para recibir mensajes.
    """

    def __init__(
        self,
        almacen: Almacen,
        motor: MotorDecision,
        monitor: MonitorKits,
        decisor_nube: Callable[[Lectura], Decision | None] | None = None,
        reloj_ms: Callable[[], int] = ahora_ms,
        tolerancia_reloj_s: float = TOLERANCIA_RELOJ_S,
    ) -> None:
        """guarda las dependencias del procesador.

        parametros:
            almacen: base sqlite compartida.
            motor: motor de decision.
            monitor: monitor de kits.
            decisor_nube: decisor remoto opcional.
            reloj_ms: reloj en milisegundos.
            tolerancia_reloj_s: tolerancia entre el reloj del nodo y el del fog.

        que hace:
            deja el procesador configurado.

        retorna:
            nada.
        """
        self._almacen = almacen
        self._motor = motor
        self._monitor = monitor
        self._decisor_nube = decisor_nube
        self._reloj_ms = reloj_ms
        self._tolerancia_reloj_s = tolerancia_reloj_s

    def _validar(self, id_kit_topico: str, carga: bytes) -> Lectura | None:
        """valida una lectura contra el contrato.

        parametros:
            id_kit_topico: kit indicado en el topico mqtt.
            carga: cuerpo json recibido.

        que hace:
            aplica el esquema pydantic y exige que el id_kit del cuerpo
            coincida con el del topico.

        retorna:
            la lectura validada o none si debe descartarse.
        """
        try:
            lectura = Lectura.model_validate_json(carga)
        except ValidationError as error:
            registro.warning("lectura descartada de %s: %s", id_kit_topico, error.errors()[0])
            return None
        if lectura.id_kit != id_kit_topico:
            registro.warning(
                "lectura descartada: %s publico como %s", id_kit_topico, lectura.id_kit
            )
            return None
        return lectura

    def _instante_historial(self, lectura: Lectura, recibido_ms: int) -> str:
        """elige el instante con el que la lectura entra al historial del kit.

        parametros:
            lectura: lectura validada.
            recibido_ms: instante de recepcion en el fog.

        que hace:
            usa el timestamp del nodo si coincide con el reloj del fog dentro
            de la tolerancia; si el nodo trae el reloj adelantado o atrasado
            usa la hora de recepcion, para que una fecha erronea no desordene
            ni bloquee el historial. la lectura se guarda igual con su
            timestamp original y se cuenta en lecturas_reloj_corregido.

        retorna:
            el instante iso, en hora de lima y sin zona.
        """
        recepcion = hora_lima(recibido_ms)
        desfase_s = abs((datetime.fromisoformat(lectura.timestamp) - recepcion).total_seconds())
        if desfase_s <= self._tolerancia_reloj_s:
            return lectura.timestamp
        registro.warning(
            "reloj de %s desfasado %.0f s (timestamp %s); el historial usa la hora del fog",
            lectura.id_kit,
            desfase_s,
            lectura.timestamp,
        )
        self._almacen.incrementar("lecturas_reloj_corregido")
        return recepcion.isoformat(timespec="seconds")

    def _decidir(self, lectura: Lectura, instante: str) -> Decision:
        """decide el riego en el fog o en la nube segun el modo.

        parametros:
            lectura: lectura validada.
            instante: instante con el que la lectura entra al historial.

        que hace:
            si hay decisor de nube le pide la decision y mantiene el historial
            local al dia; si la nube falla, o no hay decisor, decide el modelo
            local.

        retorna:
            la decision para la lectura.
        """
        if self._decisor_nube is not None:
            decision = self._decisor_nube(lectura)
            if decision is not None:
                self._motor.anotar_lectura(lectura, instante)
                return decision
        return self._motor.decidir(lectura, instante)

    def procesar_lectura(self, id_kit_topico: str, carga: bytes) -> Orden | None:
        """procesa una lectura recibida en andesgrow/{id_kit}/lectura.

        parametros:
            id_kit_topico: kit indicado en el topico.
            carga: cuerpo json de la lectura.

        que hace:
            valida, decide, guarda la lectura cruda y la decision en sqlite y
            actualiza el estado del kit. las lecturas invalidas se cuentan como
            descartadas y no generan orden.

        retorna:
            la orden a publicar, o none si la lectura se descarto.
        """
        recibido_ms = self._reloj_ms()
        lectura = self._validar(id_kit_topico, carga)
        if lectura is None:
            self._almacen.incrementar("lecturas_descartadas")
            return None
        decision = self._decidir(lectura, self._instante_historial(lectura, recibido_ms))
        orden = Orden(
            id_kit=lectura.id_kit,
            accion=decision.accion,
            minutos=decision.minutos,
            estado_hidrico=decision.estado_hidrico,
            seq_ref=lectura.seq,
            ts_decision_ms=self._reloj_ms(),
        )
        with self._almacen.transaccion():
            self._almacen.guardar_lectura(lectura.contrato(), carga.decode("utf-8"), recibido_ms)
            self._almacen.guardar_decision(
                id_kit=orden.id_kit,
                seq_ref=orden.seq_ref,
                accion=orden.accion,
                minutos=orden.minutos,
                estado_hidrico=orden.estado_hidrico,
                ts_decision_ms=orden.ts_decision_ms,
                origen=decision.origen,
                mensaje=decision.mensaje,
            )
            self._almacen.incrementar("lecturas_aceptadas")
        self._monitor.registrar(lectura, decision, recibido_ms)
        return orden

    def procesar_estado(self, id_kit: str, carga: bytes) -> None:
        """procesa un mensaje de andesgrow/{id_kit}/estado.

        parametros:
            id_kit: kit indicado en el topico.
            carga: texto plano online u offline.

        que hace:
            pasa el estado al monitor; ignora cualquier otro texto.

        retorna:
            nada.
        """
        texto = carga.decode("utf-8", errors="replace").strip().lower()
        if texto in ESTADOS_MQTT:
            self._monitor.registrar_estado_mqtt(id_kit, texto)

    def procesar_metrica(self, id_kit: str, carga: bytes) -> bool:
        """procesa una metrica de latencia de andesgrow/{id_kit}/metricas.

        parametros:
            id_kit: kit indicado en el topico.
            carga: cuerpo json de la metrica.

        que hace:
            valida la metrica y la guarda con el origen real de la decision
            que midio (fog o nube), buscado por id_kit y seq_ref; asi una
            decision de respaldo del fog no se cuenta como latencia de nube.

        retorna:
            true si se guardo, false si se descarto por invalida.
        """
        try:
            metrica = MetricaRtt.model_validate_json(carga)
        except ValidationError:
            registro.warning("metrica descartada de %s", id_kit)
            return False
        origen = self._almacen.origen_decision(metrica.id_kit, metrica.seq_ref)
        self._almacen.guardar_metrica_rtt(
            metrica.model_dump(), origen or ORIGEN_DESCONOCIDO, self._reloj_ms()
        )
        return True


class ConsumidorMqtt:
    """conecta el procesador de mensajes con el broker mosquitto.

    parametros:
        host: host del broker.
        puerto: puerto del broker.
        procesador: procesador de mensajes.
        almacen: base sqlite, para contar las ordenes publicadas.
        id_cliente: identificador del cliente mqtt.

    que hace:
        se suscribe a los topicos de los kits, despacha cada mensaje al
        procesador y publica la orden resultante con qos 1.

    retorna:
        el consumidor detenido; se arranca con iniciar().
    """

    def __init__(
        self,
        host: str,
        puerto: int,
        procesador: ProcesadorMensajes,
        almacen: Almacen,
        id_cliente: str,
    ) -> None:
        """prepara el cliente mqtt.

        parametros:
            host: host del broker.
            puerto: puerto del broker.
            procesador: procesador de mensajes.
            almacen: base sqlite compartida.
            id_cliente: identificador del cliente mqtt.

        que hace:
            crea el cliente con sesion persistente y registra los callbacks.

        retorna:
            nada.
        """
        self._host, self._puerto = host, puerto
        self._procesador = procesador
        self._almacen = almacen
        self._cliente = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2, client_id=id_cliente, clean_session=False
        )
        self._cliente.on_connect = self._al_conectar
        self._cliente.on_message = self._al_recibir

    @property
    def conectado(self) -> bool:
        """indica si hay conexion con el broker.

        parametros:
            ninguno.

        que hace:
            consulta el estado del cliente paho.

        retorna:
            true si el cliente esta conectado.
        """
        return self._cliente.is_connected()

    def _al_conectar(
        self,
        cliente: mqtt.Client,
        _datos: object,
        _banderas: mqtt.ConnectFlags,
        codigo: mqtt.ReasonCode,
        _propiedades: mqtt.Properties | None,
    ) -> None:
        """se suscribe a los topicos al conectar o reconectar.

        parametros:
            cliente: cliente mqtt conectado.
            _datos: datos de usuario de paho (no se usan).
            _banderas: banderas de conexion (no se usan).
            codigo: resultado de la conexion.
            _propiedades: propiedades mqtt v5 (no se usan).

        que hace:
            suscribe con qos 1 a lectura, estado y metricas de todos los kits.

        retorna:
            nada.
        """
        if codigo.is_failure:
            registro.warning("no se pudo conectar al broker: %s", codigo)
            return
        registro.info("conectado al broker mqtt %s:%s", self._host, self._puerto)
        cliente.subscribe([(topico, 1) for topico in SUSCRIPCIONES])

    def _al_recibir(self, _cliente: mqtt.Client, _datos: object, mensaje: mqtt.MQTTMessage) -> None:
        """recibe un mensaje del broker y lo despacha.

        parametros:
            _cliente: cliente mqtt (no se usa).
            _datos: datos de usuario de paho (no se usan).
            mensaje: mensaje recibido con su topico y cuerpo.

        que hace:
            llama a despachar y captura cualquier error para que el hilo de
            red de paho no se detenga por un mensaje defectuoso.

        retorna:
            nada.
        """
        try:
            self.despachar(mensaje.topic, mensaje.payload)
        except Exception:
            registro.exception("error al procesar un mensaje de %s", mensaje.topic)

    def despachar(self, topico: str, carga: bytes) -> None:
        """enruta un mensaje segun su topico.

        parametros:
            topico: topico completo, andesgrow/{id_kit}/{tipo}.
            carga: cuerpo del mensaje.

        que hace:
            entrega lecturas, estados y metricas al procesador y publica la
            orden cuando la lectura fue aceptada.

        retorna:
            nada. efecto secundario: publica en andesgrow/{id_kit}/orden.
        """
        partes = topico.split("/")
        if len(partes) != 3 or partes[0] != RAIZ:
            return
        _, id_kit, tipo = partes
        if tipo == "lectura":
            orden = self._procesador.procesar_lectura(id_kit, carga)
            if orden is not None:
                self._cliente.publish(f"{RAIZ}/{id_kit}/orden", orden.model_dump_json(), qos=1)
                self._almacen.incrementar("ordenes_publicadas")
        elif tipo == "estado":
            self._procesador.procesar_estado(id_kit, carga)
        elif tipo == "metricas":
            self._procesador.procesar_metrica(id_kit, carga)

    def iniciar(self) -> None:
        """arranca el consumidor.

        parametros:
            ninguno.

        que hace:
            conecta al broker en segundo plano; paho reintenta la conexion solo.

        retorna:
            nada. efecto secundario: crea el hilo de red de paho.
        """
        self._cliente.connect_async(self._host, self._puerto, keepalive=30)
        self._cliente.loop_start()

    def detener(self) -> None:
        """detiene el consumidor.

        parametros:
            ninguno.

        que hace:
            cierra la conexion y para el hilo de red.

        retorna:
            nada.
        """
        self._cliente.disconnect()
        self._cliente.loop_stop()
