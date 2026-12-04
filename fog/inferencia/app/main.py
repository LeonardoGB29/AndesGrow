"""api local de fog-inferencia (fastapi).

parametros:
    ninguno (se configura con las variables de fog/.env.example).

que hace:
    expone estas rutas para uso en la parcela, sin internet:

        get  /salud         -> healthcheck del contenedor
        get  /kits          -> estado de todos los kits de la parcela
        get  /sensores      -> ultima lectura y decision de un kit (?kit=KIT_001)
        post /recomendacion -> salida del random forest para unas medidas dadas
        get  /modelo        -> importancia de variables y cultivos soportados
        get  /metricas      -> contadores y latencias para los experimentos

    al arrancar carga (o entrena) el modelo, recupera el historial de la ultima
    hora (simulado con FUENTE=simulado, leido de sqlite con FUENTE=mqtt), conecta
    el consumidor mqtt, lanza el simulador si FUENTE=simulado y vigila los kits
    caidos.

retorna:
    nada; define la aplicacion fastapi app que ejecuta uvicorn.
"""

from __future__ import annotations

import logging
import statistics
import threading
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Annotated, Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware

from comun import config_remota
from comun.almacen import COLUMNAS_MEDIDA, Almacen
from comun.tiempo import ahora_ms, hora_lima, iso_lima

from . import model
from .config import Config, cargar
from .decision import DecisorNube, MotorDecision
from .estado import EstadoKit, MonitorKits
from .mqtt_consumer import ConsumidorMqtt, ProcesadorMensajes
from .schemas import (
    KitLocal,
    KitsResponse,
    RecomendacionRequest,
    RecomendacionResponse,
    SensoresResponse,
)
from .simulador import SimuladorKits, precargar_historial

VERSION = "1.0.0"
KIT_HTTP = "KIT_API"
# los historiales de post /recomendacion van aparte de los que alimenta mqtt
PREFIJO_HISTORIAL_HTTP = "http:"

registro = logging.getLogger(__name__)


@dataclass
class Servicio:
    """componentes vivos de fog-inferencia.

    parametros:
        config: configuracion leida del entorno.
        almacen: base sqlite compartida.
        motor: motor de decision con el historial por kit.
        monitor: monitor del estado de los kits.
        consumidor: entrada mqtt.
        simulador: simulador de kits, solo con FUENTE=simulado.
        http: cliente http hacia la nube, solo con MODO_DECISION=nube.

    que hace:
        agrupa los componentes para inyectarlos en los endpoints.

    retorna:
        el servicio armado.
    """

    config: Config
    almacen: Almacen
    motor: MotorDecision
    monitor: MonitorKits
    consumidor: ConsumidorMqtt
    simulador: SimuladorKits | None
    http: httpx.Client | None


def crear_servicio(config: Config) -> Servicio:
    """arma los componentes del servicio.

    parametros:
        config: configuracion de fog-inferencia.

    que hace:
        abre el almacen y conecta motor, monitor, procesador y consumidor; crea
        el decisor de nube y el simulador solo si la configuracion los pide.
        con MODO_DECISION=nube y API_URL vacio avisa y deja la decision en el fog.

    retorna:
        el servicio armado, todavia sin arrancar hilos.
    """
    almacen = Almacen(config.db_path)
    motor = MotorDecision(config.cultivo, config.cultivos_kit)
    monitor = MonitorKits(almacen, config.kits, config.ciclo_s, config.ciclos_caida)
    en_nube = config.modo_decision == "nube" and bool(config.api_url)
    if config.modo_decision == "nube" and not en_nube:
        registro.warning("MODO_DECISION=nube sin API_URL: decide el modelo local del fog")
    http = httpx.Client(timeout=config.http_timeout_s) if en_nube else None
    decisor = DecisorNube(config.api_url, config.api_key, http) if http else None
    procesador = ProcesadorMensajes(
        almacen, motor, monitor, decisor, tolerancia_reloj_s=config.tolerancia_reloj_s
    )
    consumidor = ConsumidorMqtt(
        config.mqtt_host, config.mqtt_port, procesador, almacen, f"fog-inferencia-{config.fog_id}"
    )
    simulador = (
        SimuladorKits(config.mqtt_host, config.mqtt_port, config.kits, config.ciclo_s)
        if config.fuente == "simulado"
        else None
    )
    return Servicio(config, almacen, motor, monitor, consumidor, simulador, http)


def aplicar_config_remota(servicio: Servicio, version: int) -> int:
    """aplica en caliente el cultivo que fijo la nube.

    parametros:
        servicio: servicio con el motor de decision y el almacen.
        version: version de configuracion que ya esta aplicada (0 si ninguna).

    que hace:
        lee la configuracion que dejo fog-control en sqlite; si su version
        cambio, fija el cultivo y el cultivo por kit (lo que ya no venga en la
        configuracion vuelve al valor de las variables de entorno). el camino de
        lecturas nunca espera a la nube: sin configuracion remota no cambia nada.

    retorna:
        la version aplicada despues de esta llamada.
    """
    remota = config_remota.leer(servicio.almacen)
    nueva = remota.version if remota else 0
    if nueva == version:
        return version
    config = servicio.config
    cultivo = remota.cultivo if remota and remota.cultivo else config.cultivo
    por_kit = config.cultivos_kit
    if remota and remota.cultivos_kit is not None:
        por_kit = remota.cultivos_kit
    servicio.motor.fijar_cultivos(cultivo, por_kit)
    registro.info("configuracion %s aplicada: cultivo %s, por kit %s", nueva, cultivo, por_kit)
    return nueva


def _vigilar(servicio: Servicio, parar: threading.Event, version_config: int) -> None:
    """revisa periodicamente si algun kit dejo de reportar y si cambio la configuracion.

    parametros:
        servicio: servicio con el monitor de kits.
        parar: evento que detiene el bucle.
        version_config: version de configuracion remota ya aplicada al arrancar.

    que hace:
        cada medio ciclo llama a monitor.revisar, registra los kits caidos y
        aplica la configuracion remota si cambio.

    retorna:
        nada.
    """
    while not parar.wait(servicio.config.ciclo_s / 2):
        for id_kit in servicio.monitor.revisar():
            registro.warning("kit caido: %s", id_kit)
        try:
            version_config = aplicar_config_remota(servicio, version_config)
        except Exception:
            registro.exception("no se pudo aplicar la configuracion remota")


def restaurar_historial(motor: MotorDecision, almacen: Almacen, ahora: int) -> dict[str, int]:
    """reconstruye el historial de los kits con las lecturas guardadas en sqlite.

    parametros:
        motor: motor de decision cuyo historial se reconstruye.
        almacen: base sqlite con la tabla lecturas.
        ahora: instante actual en milisegundos unix.

    que hace:
        lee las lecturas recibidas en los ultimos 60 minutos y las anota con su
        hora de recepcion en el fog (hora de lima), para que un reinicio de
        fog-inferencia no deje al modelo 48 minutos juntando historial.

    retorna:
        diccionario id_kit -> lecturas restauradas. efecto secundario: modifica
        el historial en memoria del motor.
    """
    desde_ms = ahora - model.HISTORIAL_MINUTOS * 60_000
    por_kit: dict[str, list[tuple[str, dict[str, float]]]] = {}
    for fila in almacen.lecturas_recibidas_desde(desde_ms):
        medidas = {campo: float(fila[columna]) for campo, columna in COLUMNAS_MEDIDA.items()}
        por_kit.setdefault(fila["id_kit"], []).append((iso_lima(fila["recibido_ms"]), medidas))
    return {id_kit: motor.restaurar(id_kit, filas) for id_kit, filas in por_kit.items()}


def _detener(servicio: Servicio) -> None:
    """detiene los componentes del servicio.

    parametros:
        servicio: servicio en ejecucion.

    que hace:
        para el simulador y el consumidor y cierra el cliente http y la base.

    retorna:
        nada.
    """
    if servicio.simulador is not None:
        servicio.simulador.detener()
    servicio.consumidor.detener()
    if servicio.http is not None:
        servicio.http.close()
    servicio.almacen.cerrar()


@asynccontextmanager
async def ciclo_de_vida(aplicacion: FastAPI) -> AsyncIterator[None]:
    """arranca y detiene el servicio junto con la aplicacion.

    parametros:
        aplicacion: aplicacion fastapi que guarda el servicio en su estado.

    que hace:
        carga o entrena el modelo, precarga el historial simulado o restaura
        el guardado en sqlite segun la fuente, y lanza el consumidor mqtt, el
        simulador y el vigilante de kits.

    retorna:
        nada. efecto secundario: crea hilos, conexiones mqtt y el archivo sqlite.
    """
    servicio = crear_servicio(aplicacion.state.config)
    aplicacion.state.servicio = servicio
    model.get_modelo()
    if servicio.simulador is not None:
        precargar_historial(servicio.motor, servicio.config.kits, hora_lima())
    else:
        restauradas = restaurar_historial(servicio.motor, servicio.almacen, ahora_ms())
        registro.info("historial restaurado de sqlite: %s", restauradas or "sin lecturas")
    version_config = aplicar_config_remota(servicio, 0)
    servicio.consumidor.iniciar()
    if servicio.simulador is not None:
        servicio.simulador.iniciar()
    parar = threading.Event()
    threading.Thread(
        target=_vigilar, args=(servicio, parar, version_config), name="vigilante", daemon=True
    ).start()
    yield
    parar.set()
    _detener(servicio)


def crear_app() -> FastAPI:
    """crea la aplicacion fastapi.

    parametros:
        ninguno (lee la configuracion del entorno).

    que hace:
        configura cors con CORS_ORIGINS y asocia el ciclo de vida del servicio.

    retorna:
        la aplicacion lista para uvicorn.
    """
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    config = cargar()
    aplicacion = FastAPI(title="AndesGrow fog-inferencia", version=VERSION, lifespan=ciclo_de_vida)
    aplicacion.state.config = config
    aplicacion.add_middleware(
        CORSMiddleware,
        allow_origins=list(config.cors),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return aplicacion


app = crear_app()


def obtener_servicio(request: Request) -> Servicio:
    """entrega el servicio a los endpoints.

    parametros:
        request: peticion en curso.

    que hace:
        lee el servicio guardado en el estado de la aplicacion.

    retorna:
        el servicio en ejecucion.
    """
    return request.app.state.servicio


ServicioDep = Annotated[Servicio, Depends(obtener_servicio)]


def _kit_local(estado: EstadoKit, cultivo: str) -> KitLocal:
    """convierte el estado interno de un kit en su respuesta http.

    parametros:
        estado: estado del kit en el monitor.
        cultivo: cultivo configurado para el kit.

    que hace:
        copia la decision y, si hay lectura en memoria, sus medidas.

    retorna:
        el elemento de la respuesta de /kits.
    """
    lectura = estado.lectura
    return KitLocal(
        id_kit=estado.id_kit,
        cultivo=cultivo,
        online=estado.online,
        estado_mqtt=estado.estado_mqtt,
        accion=estado.decision.accion,
        minutos=estado.decision.minutos,
        estado_hidrico=estado.decision.estado_hidrico,
        mensaje=estado.decision.mensaje,
        seq=lectura.seq if lectura else None,
        ultima_lectura=lectura.timestamp if lectura else None,
        ultima_lectura_ms=estado.ultima_lectura_ms,
        hum20=lectura.hum20 if lectura else None,
        hum40=lectura.hum40 if lectura else None,
        tension20=lectura.tension20 if lectura else None,
        temp_suelo=lectura.temp_suelo if lectura else None,
        temp_ambiente=lectura.temp_ambiente if lectura else None,
    )


def _resumen_rtt(servicio: Servicio) -> dict[str, dict[str, float]]:
    """resume las latencias del experimento e1 por modo de decision.

    parametros:
        servicio: servicio con el almacen.

    que hace:
        agrupa los rtt guardados por modo y calcula cantidad, mediana y p95.

    retorna:
        diccionario modo -> {n, mediana_ms, p95_ms}.
    """
    filas = servicio.almacen.consultar(
        "SELECT modo_decision, rtt_ms FROM metricas_rtt ORDER BY rtt_ms"
    )
    por_modo: dict[str, list[int]] = {}
    for fila in filas:
        por_modo.setdefault(fila["modo_decision"], []).append(int(fila["rtt_ms"]))
    return {
        modo: {
            "n": len(valores),
            "mediana_ms": statistics.median(valores),
            "p95_ms": valores[min(len(valores) - 1, int(0.95 * len(valores)))],
        }
        for modo, valores in por_modo.items()
    }


@app.get("/salud")
def salud(servicio: ServicioDep) -> dict[str, Any]:
    """responde el healthcheck del contenedor.

    parametros:
        servicio: servicio en ejecucion.

    que hace:
        informa la version, la fuente de datos, quien decide de verdad (nube
        solo si hay api configurada) y si hay conexion con el broker.

    retorna:
        diccionario con ok en true y datos basicos del servicio.
    """
    return {
        "ok": True,
        "servicio": "fog-inferencia",
        "version": VERSION,
        "fog_id": servicio.config.fog_id,
        "fuente": servicio.config.fuente,
        "modo_decision": "nube" if servicio.http is not None else "fog",
        "mqtt_conectado": servicio.consumidor.conectado,
    }


@app.get("/modelo")
def modelo() -> dict[str, Any]:
    """describe el modelo vigente.

    parametros:
        ninguno.

    que hace:
        consulta la importancia de variables, los cultivos y el archivo cargado.

    retorna:
        diccionario con importancia, cultivos y ruta del modelo.
    """
    return {
        "importancia": model.importancia(),
        "cultivos": model.cultivos,
        "ruta": str(model.ruta_modelo()),
    }


@app.get("/kits", response_model=KitsResponse)
def kits(servicio: ServicioDep) -> KitsResponse:
    """da el estado de todos los kits de la parcela.

    parametros:
        servicio: servicio en ejecucion.

    que hace:
        recorre el monitor y arma la respuesta con la ultima decision de cada kit.

    retorna:
        fog_id, lista de kits ordenada y hora del fog.
    """
    return KitsResponse(
        fog_id=servicio.config.fog_id,
        kits=[
            _kit_local(estado, servicio.motor.cultivo_de(estado.id_kit))
            for estado in servicio.monitor.todos()
        ],
        servidor_ts=iso_lima(),
    )


@app.get("/sensores", response_model=SensoresResponse)
def sensores(
    servicio: ServicioDep, kit: Annotated[str | None, Query(pattern=r"^KIT_[0-9]{3}$")] = None
) -> SensoresResponse:
    """da la ultima lectura de un kit junto con su decision.

    parametros:
        servicio: servicio en ejecucion.
        kit: identificador del kit; por defecto el primero configurado.

    que hace:
        busca el estado del kit en el monitor y lo expresa con la forma que
        usaba el backend anterior.

    retorna:
        la lectura y la decision; responde 404 si el kit no tiene lecturas.
    """
    id_kit = kit or servicio.config.kits[0]
    estado = servicio.monitor.obtener(id_kit)
    if estado is None or estado.lectura is None:
        raise HTTPException(status_code=404, detail=f"el kit {id_kit} no tiene lecturas")
    lectura, decision = estado.lectura, estado.decision
    momento = datetime.fromisoformat(lectura.timestamp)
    return SensoresResponse(
        id_kit=id_kit,
        online=estado.online,
        timestamp=lectura.timestamp,
        fecha=momento.date().isoformat(),
        hora_dia=momento.hour,
        dia=momento.timetuple().tm_yday,
        temperatura_c=lectura.temp_ambiente,
        temperatura_suelo_c=lectura.temp_suelo,
        humedad_20cm_pct=lectura.hum20,
        humedad_20cm_estado=decision.estado_hidrico,
        humedad_20cm_modo=lectura.modo,
        humedad_40cm_pct=lectura.hum40,
        humedad_40cm_estado=decision.estado_hidrico,
        humedad_40cm_modo=lectura.modo,
        swt_20cm_cbar=lectura.tension20,
        swt_40cm_cbar=lectura.tension40,
        accion=decision.accion,
        alerta=decision.mensaje,
        nivel_alerta=decision.nivel_alerta,
        estado_hidrico=decision.estado_hidrico,
        minutos_faltantes=decision.minutos if decision.minutos > 0 else None,
        fecha_estimada=decision.momento_optimo,
    )


def _medidas_peticion(req: RecomendacionRequest, estado: EstadoKit | None) -> dict[str, float]:
    """completa las medidas de una peticion de recomendacion.

    parametros:
        req: peticion recibida por http.
        estado: estado del kit de referencia, para rellenar lo que falte.

    que hace:
        usa lo que mande el cliente y toma el resto de la ultima lectura del kit.

    retorna:
        las seis medidas con los nombres del contrato; lanza 422 si falta
        alguna y el kit no tiene lecturas.
    """
    base = estado.lectura.contrato() if estado and estado.lectura else {}
    enviadas = req.model_dump(by_alias=True)
    medidas = {
        sensor: enviadas[sensor] if enviadas[sensor] is not None else base.get(sensor)
        for sensor in model.SENSORES
    }
    faltantes = [sensor for sensor, valor in medidas.items() if valor is None]
    if faltantes:
        raise HTTPException(status_code=422, detail=f"faltan medidas: {', '.join(faltantes)}")
    return medidas


@app.post("/recomendacion", response_model=RecomendacionResponse)
def recomendacion(req: RecomendacionRequest, servicio: ServicioDep) -> RecomendacionResponse:
    """calcula la recomendacion de riego para unas medidas dadas.

    parametros:
        req: cultivo, kit, timestamp y medidas (las que falten se completan).
        servicio: servicio en ejecucion.

    que hace:
        usa la misma funcion recomendar que la entrada mqtt. la lectura se
        acumula en un historial http propio del kit indicado (KIT_API si no se
        indica), separado del que alimentan las lecturas mqtt, para que una
        consulta con fechas arbitrarias no altere las ordenes del kit real.

    retorna:
        minutos de riego, momento optimo, umbral, mensaje y confianza; 422 si
        el timestamp no cumple el contrato.
    """
    referencia = servicio.monitor.obtener(req.id_kit or servicio.config.kits[0])
    medidas = _medidas_peticion(req, referencia)
    rec = servicio.motor.recomendar(
        req.cultivo,
        f"{PREFIJO_HISTORIAL_HTTP}{req.id_kit or KIT_HTTP}",
        req.timestamp or iso_lima(),
        medidas,
    )
    return RecomendacionResponse(
        cultivo=req.cultivo,
        minutos_riego=rec["minutos_riego"],
        momento_optimo=rec["momento_optimo"],
        humedad_actual_pct=medidas["VWC_20cm_%"],
        tension_cbar=medidas["SWT_20cm_cBar"],
        umbral_objetivo_pct=rec["umbral_objetivo_pct"],
        mensaje=rec["mensaje"],
        confianza=rec["confianza"],
    )


@app.get("/metricas")
def metricas(servicio: ServicioDep) -> dict[str, Any]:
    """expone las metricas locales para los experimentos.

    parametros:
        servicio: servicio en ejecucion.

    que hace:
        lee de sqlite los contadores de inferencia, de fog-sync y de fog-control,
        el estado de la cola, las latencias de e1, las ultimas resincronizaciones
        y la version de configuracion que fijo la nube.

    retorna:
        diccionario con contadores, cola, rtt, resincronizaciones y config_version.
    """
    cola = servicio.almacen.consultar("SELECT estado, COUNT(*) AS n FROM cola GROUP BY estado")
    resincronizaciones = servicio.almacen.consultar(
        "SELECT inicio_ms, fin_ms, duracion_ms, entregados FROM resincronizaciones "
        "ORDER BY id DESC LIMIT 10"
    )
    return {
        "fog_id": servicio.config.fog_id,
        "contadores": servicio.almacen.contadores(),
        "cola": {fila["estado"]: int(fila["n"]) for fila in cola},
        "rtt": _resumen_rtt(servicio),
        "resincronizaciones": [dict(fila) for fila in resincronizaciones],
        "config_version": config_remota.version_guardada(servicio.almacen),
    }
