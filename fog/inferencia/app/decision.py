"""decision de riego comun a la entrada http y a la entrada mqtt.

parametros:
    ninguno.

que hace:
    conserva la logica del backend original: recomendar() acumula 60 minutos de
    historial por kit antes de consultar el modelo y _estado_riego() traduce los
    minutos a estado hidrico y accion. el historial solo admite instantes sin
    zona, se reinicia si la serie retrocede mas de una hora y se puede
    reconstruir con restaurar() tras un reinicio del servicio.

retorna:
    nada; define decision, _estado_riego, motordecision y decisornube.
"""

from __future__ import annotations

import logging
import threading
from collections import defaultdict
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import httpx

from . import model
from .schemas import Lectura, Orden

registro = logging.getLogger(__name__)

VENTANA_HISTORIAL = timedelta(minutes=model.HISTORIAL_MINUTOS)


@dataclass(frozen=True)
class Decision:
    """resultado de decidir el riego de un kit.

    parametros:
        accion: regar, vigilar, no_regar o revisar.
        minutos: minutos de riego recomendados (0 si no se riega).
        estado_hidrico: critico, bajo, vigilancia, optimo o revisar.
        nivel_alerta: alta, media, baja o ninguna.
        mensaje: explicacion corta para el agricultor.
        momento_optimo: instante iso recomendado para regar, si aplica.
        umbral_objetivo_pct: umbral de humedad del cultivo.
        confianza: confianza del modelo entre 0 y 1, si aplica.
        origen: fog o nube, segun quien decidio.

    que hace:
        transporta la decision entre el motor, el monitor y la api.

    retorna:
        la decision inmutable.
    """

    accion: str
    minutos: int
    estado_hidrico: str
    nivel_alerta: str
    mensaje: str
    momento_optimo: str | None = None
    umbral_objetivo_pct: float | None = None
    confianza: float | None = None
    origen: str = "fog"


DECISION_REVISAR = Decision(
    accion="revisar",
    minutos=0,
    estado_hidrico="revisar",
    nivel_alerta="alta",
    mensaje="kit sin lecturas, revisar sensor",
)


def _estado_riego(humedad_pct: float, umbral: float, minutos: int) -> tuple[str, str, str]:
    """traduce los minutos del modelo a estado hidrico, nivel de alerta y accion.

    parametros:
        humedad_pct: humedad a 20 cm de la lectura actual.
        umbral: umbral de humedad objetivo del cultivo.
        minutos: minutos de riego que recomendo el modelo.

    que hace:
        los minutos del modelo mandan; la severidad se gradua alrededor del umbral.

    retorna:
        tupla (estado_hidrico, nivel_alerta, accion).
    """
    if minutos > 0:
        if humedad_pct < umbral - 10:
            return "critico", "alta", "regar"
        return "bajo", "media", "regar"
    if humedad_pct < umbral + 8:
        return "vigilancia", "baja", "vigilar"
    return "optimo", "ninguna", "no_regar"


def _instante(timestamp: str) -> datetime:
    """convierte el timestamp de una lectura en datetime sin zona.

    parametros:
        timestamp: instante iso de la lectura.

    que hace:
        interpreta el texto y rechaza los instantes con zona, que no se pueden
        comparar con el resto del historial.

    retorna:
        el datetime sin zona; lanza valueerror si el texto es invalido o trae zona.
    """
    momento = datetime.fromisoformat(timestamp)
    if momento.tzinfo is not None:
        raise ValueError("el timestamp del historial no debe llevar zona")
    return momento


def _medidas(lectura: Lectura) -> dict[str, float]:
    """extrae las seis medidas que usa el modelo.

    parametros:
        lectura: lectura del contrato ya validada.

    que hace:
        toma de la lectura los campos listados en model.SENSORES.

    retorna:
        diccionario nombre del contrato -> valor.
    """
    campos = lectura.contrato()
    return {sensor: campos[sensor] for sensor in model.SENSORES}


class MotorDecision:
    """guarda el historial por kit y decide el riego con el modelo local.

    parametros:
        cultivo: cultivo por defecto de las parcelas.
        cultivos_kit: cultivo especifico por kit, si difiere del defecto.

    que hace:
        mantiene en memoria los ultimos 60 minutos de lecturas de cada kit y
        ofrece la misma decision a la entrada http y a la entrada mqtt.

    retorna:
        el motor listo para recibir lecturas.
    """

    def __init__(self, cultivo: str, cultivos_kit: Mapping[str, str] | None = None) -> None:
        """crea el motor sin historial.

        parametros:
            cultivo: cultivo por defecto.
            cultivos_kit: cultivo por kit (opcional).

        que hace:
            valida los cultivos contra los que conoce el modelo.

        retorna:
            nada.
        """
        self._historiales: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
        self._candado = threading.Lock()
        self.fijar_cultivos(cultivo, cultivos_kit)

    def fijar_cultivos(self, cultivo: str, cultivos_kit: Mapping[str, str] | None = None) -> None:
        """cambia el cultivo por defecto y el de cada kit sin perder el historial.

        parametros:
            cultivo: cultivo por defecto.
            cultivos_kit: cultivo por kit (opcional); reemplaza al anterior.

        que hace:
            valida los cultivos contra los que conoce el modelo (uno desconocido
            cae a palta o se omite). lo usa el arranque y, en caliente, la
            configuracion que fija la nube por fog-control.

        retorna:
            nada. efecto secundario: la proxima decision usa los cultivos nuevos.
        """
        with self._candado:
            self._cultivo = cultivo if cultivo in model.cultivos else "palta"
            self._cultivos_kit = {
                kit: nombre
                for kit, nombre in (cultivos_kit or {}).items()
                if nombre in model.cultivos
            }

    def cultivo_de(self, kit: str) -> str:
        """da el cultivo configurado para un kit.

        parametros:
            kit: identificador del kit.

        que hace:
            busca el cultivo del kit y cae al cultivo por defecto.

        retorna:
            palta, vid o citrico.
        """
        return self._cultivos_kit.get(kit, self._cultivo)

    def anotar(
        self, kit: str, timestamp: str, valores: Mapping[str, float]
    ) -> list[dict[str, Any]]:
        """agrega una lectura al historial del kit.

        parametros:
            kit: identificador del kit.
            timestamp: instante iso de la lectura, sin zona.
            valores: las seis medidas con los nombres del contrato.

        que hace:
            valida el instante antes de tocar el historial, anade la lectura y
            conserva solo los 60 minutos previos al instante mas reciente. si
            la lectura retrocede mas de 60 minutos respecto de lo guardado se
            entiende que la serie se reinicio (reloj corregido o repeticion de
            un dataset) y el historial empieza de nuevo, para que una lectura
            con fecha adelantada no lo deje bloqueado.

        retorna:
            copia del historial vigente del kit; lanza valueerror si el
            timestamp es invalido o trae zona.
        """
        momento = _instante(timestamp)
        with self._candado:
            previas = self._historiales[kit]
            fin = max([momento, *(_instante(fila["timestamp"]) for fila in previas)])
            if fin - momento > VENTANA_HISTORIAL:
                previas, fin = [], momento
            historial = [
                fila
                for fila in [*previas, {"timestamp": timestamp, **valores}]
                if fin - _instante(fila["timestamp"]) <= VENTANA_HISTORIAL
            ]
            self._historiales[kit] = historial
            return list(historial)

    def restaurar(self, kit: str, filas: Iterable[tuple[str, Mapping[str, float]]]) -> int:
        """reconstruye el historial de un kit con lecturas ya guardadas.

        parametros:
            kit: identificador del kit.
            filas: pares (instante iso sin zona, medidas del contrato), en
                orden de llegada.

        que hace:
            anota cada lectura como lo haria la entrada mqtt, sin consultar el
            modelo; las que traen un instante invalido se omiten.

        retorna:
            cantidad de lecturas que quedaron en el historial del kit.
        """
        vigentes = 0
        for timestamp, valores in filas:
            try:
                vigentes = len(self.anotar(kit, timestamp, valores))
            except ValueError:
                registro.warning("lectura guardada de %s con instante invalido: %s", kit, timestamp)
        return vigentes

    def recomendar(
        self, cultivo: str, kit: str, timestamp: str, valores: Mapping[str, float]
    ) -> dict[str, Any]:
        """acumula lecturas por kit y consulta el modelo con una hora de historia.

        parametros:
            cultivo: cultivo de la parcela.
            kit: identificador del kit.
            timestamp: instante iso de la lectura.
            valores: las seis medidas con los nombres del contrato.

        que hace:
            anota la lectura y llama a predecir_riego; mientras falte historial
            responde con 0 minutos y un mensaje que lo explica.

        retorna:
            diccionario con minutos_riego, momento_optimo, umbral_objetivo_pct,
            mensaje y confianza.
        """
        historial = self.anotar(kit, timestamp, valores)
        try:
            return model.predecir_riego(cultivo, historial)
        except ValueError as error:
            return {
                "minutos_riego": 0,
                "momento_optimo": None,
                "umbral_objetivo_pct": float(model.cultivos[cultivo]["umbral"]),
                "mensaje": f"recopilando historial temporal: {error}",
                "confianza": None,
            }

    def decidir(self, lectura: Lectura, instante: str | None = None) -> Decision:
        """decide el riego de un kit a partir de una lectura validada.

        parametros:
            lectura: lectura del contrato ya validada.
            instante: instante iso con el que la lectura entra al historial;
                si es none se usa el timestamp de la lectura.

        que hace:
            pide la recomendacion al modelo y la traduce con _estado_riego.

        retorna:
            la decision del fog para esa lectura.
        """
        medidas = _medidas(lectura)
        rec = self.recomendar(
            self.cultivo_de(lectura.id_kit),
            lectura.id_kit,
            instante or lectura.timestamp,
            medidas,
        )
        minutos = int(rec["minutos_riego"])
        estado, nivel, accion = _estado_riego(lectura.hum20, rec["umbral_objetivo_pct"], minutos)
        return Decision(
            accion=accion,
            minutos=minutos,
            estado_hidrico=estado,
            nivel_alerta=nivel,
            mensaje=rec["mensaje"],
            momento_optimo=rec["momento_optimo"],
            umbral_objetivo_pct=rec["umbral_objetivo_pct"],
            confianza=rec["confianza"],
        )

    def anotar_lectura(self, lectura: Lectura, instante: str | None = None) -> None:
        """agrega una lectura validada al historial sin consultar el modelo.

        parametros:
            lectura: lectura del contrato ya validada.
            instante: instante iso con el que entra al historial; si es none
                se usa el timestamp de la lectura.

        que hace:
            mantiene el historial al dia cuando la decision la toma la nube.

        retorna:
            nada.
        """
        medidas = _medidas(lectura)
        self.anotar(lectura.id_kit, instante or lectura.timestamp, medidas)


class DecisorNube:
    """pide la decision a la nube (post /decidir) para el experimento e1.

    parametros:
        api_url: base de la api de la nube.
        api_key: clave para el header x-api-key.
        http: cliente httpx ya configurado con su timeout.

    que hace:
        envia la lectura a la nube y convierte la orden recibida en decision.

    retorna:
        un objeto invocable que devuelve la decision o none si la nube falla.
    """

    def __init__(self, api_url: str, api_key: str, http: httpx.Client) -> None:
        """guarda los datos de conexion.

        parametros:
            api_url: base de la api de la nube.
            api_key: clave x-api-key.
            http: cliente httpx.

        que hace:
            arma la url de /decidir y los headers.

        retorna:
            nada.
        """
        self._url = f"{api_url}/decidir"
        self._headers = {"x-api-key": api_key}
        self._http = http

    def __call__(self, lectura: Lectura) -> Decision | None:
        """pide a la nube la decision de una lectura.

        parametros:
            lectura: lectura del contrato ya validada.

        que hace:
            hace post /decidir y valida la orden de la respuesta.

        retorna:
            la decision con origen nube, o none si hubo error de red, un codigo
            distinto de 200 o una respuesta invalida.
        """
        try:
            respuesta = self._http.post(self._url, json=lectura.contrato(), headers=self._headers)
            respuesta.raise_for_status()
            orden = Orden.model_validate(respuesta.json())
        except (httpx.HTTPError, ValueError) as error:
            registro.warning("la nube no pudo decidir, decide el fog: %s", error)
            return None
        return Decision(
            accion=orden.accion,
            minutos=orden.minutos,
            estado_hidrico=orden.estado_hidrico,
            nivel_alerta="ninguna",
            mensaje="decision tomada en la nube",
            origen="nube",
        )
