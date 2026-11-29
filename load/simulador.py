"""simulador de carga: n fogs virtuales que envian lotes a POST /lotes (e4).

parametros:
    ninguno (modulo con funciones y una interfaz de linea de comandos).

que hace:
    cada fog virtual arma lotes del contrato desde data/dataset_suelo.csv (tres
    kits por fog) y los envia cada cierto intervalo a la api de la nube o a un
    servidor de prueba local. registra codigo http y latencia de cada envio.
    los kits de los lotes usan por defecto identificadores de prueba (KIT_901
    a KIT_903) para no mezclar la carga con los datos de la parcela real.

retorna:
    nada; como script escribe un csv en docs/resultados/ y un resumen en consola.
    el csv se guarda al terminar cada nivel y tambien si la corrida se interrumpe.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import re
import time
import uuid
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path

import httpx

from comun import (
    DIR_RESULTADOS,
    RUTA_DATASET,
    cargar_env,
    escribir_csv,
    imprimir_tabla,
    percentil,
)
from mensajes import PERIODO_LECTURA_S, SENSORES, Fila, ahora_lima, armar_lote, serializar
from servidor_mock import detener_mock, iniciar_mock
from sintetico import cargar_dataset, series_por_kit

COLUMNAS_CSV = ["timestamp", "nivel", "fog", "lote_id", "codigo", "latencia_ms"]
COLUMNAS_RESUMEN = ["nivel", "requests", "exito", "exito_pct", "p50_ms", "p95_ms", "p99_ms"]
CODIGOS_EXITO = ("200", "409")
SALIDA_POR_DEFECTO = DIR_RESULTADOS / "e4_simulador.csv"
# cada fog arranca en un punto distinto del dataset; primo para repartir bien
SALTO_DATASET = 37
# kits de prueba: cumplen el formato del contrato y no chocan con KIT_001 a KIT_003
KITS_DE_PRUEBA = ("KIT_901", "KIT_902", "KIT_903")
PATRON_KIT = re.compile(r"^KIT_[0-9]{3}$")

Series = dict[str, list[Fila]]


@dataclass(frozen=True)
class Configuracion:
    """parametros de una corrida del simulador.

    parametros:
        api_url: url base de la api, sin la ruta /lotes.
        api_key: valor del header x-api-key.
        intervalo: segundos entre lotes de un mismo fog.
        duracion: segundos que dura cada nivel.
        ventana_s: segundos de lecturas que resume cada lote.
        max_conexiones: limite de conexiones http simultaneas.
        timeout_s: segundos de espera maxima por peticion.
        escalonado: segundos en los que se reparte el arranque de los fogs.
        corrida: prefijo unico de la corrida, parte del fog_id.

    que hace:
        agrupa la configuracion para pasarla entre funciones.

    retorna:
        un registro inmutable.
    """

    api_url: str
    api_key: str
    intervalo: float
    duracion: float
    ventana_s: int
    max_conexiones: int
    timeout_s: float
    escalonado: float
    corrida: str


@dataclass(frozen=True)
class Resultado:
    """resultado de un envio de lote.

    parametros:
        timestamp: instante del envio en utc, formato iso con milisegundos.
        nivel: cantidad de fogs virtuales del nivel en curso.
        fog: fog_id que envio el lote.
        lote_id: identificador del lote enviado.
        codigo: codigo http recibido o nombre del error de red.
        latencia_ms: milisegundos entre el envio y la respuesta o el error.

    que hace:
        representa una fila del csv de salida.

    retorna:
        un registro inmutable.
    """

    timestamp: str
    nivel: int
    fog: str
    lote_id: str
    codigo: str
    latencia_ms: float


class FogVirtual:
    """fog virtual que reproduce el dataset como lotes del contrato.

    parametros:
        fog_id: identificador unico del fog virtual.
        series: filas del dataset por id_kit.
        inicio: fila del dataset desde la que empieza este fog.
        ventana_s: segundos de lecturas que resume cada lote.

    que hace:
        recorre las series de sus tres kits en ventanas consecutivas y lleva el
        contador de lotes propio.

    retorna:
        una instancia con el metodo siguiente_lote.
    """

    def __init__(self, fog_id: str, series: Series, inicio: int, ventana_s: int) -> None:
        """crea el fog virtual.

        parametros:
            fog_id: identificador unico del fog virtual.
            series: filas del dataset por id_kit.
            inicio: fila del dataset desde la que empieza.
            ventana_s: segundos de lecturas que resume cada lote.

        que hace:
            guarda la configuracion y calcula cuantas lecturas entran por ventana.

        retorna:
            nada.
        """
        self.fog_id = fog_id
        self.series = series
        self.posicion = inicio
        self.ventana_s = ventana_s
        self.lecturas_por_ventana = max(1, ventana_s // PERIODO_LECTURA_S)
        self.contador = 0

    def siguiente_lote(self, cierre: datetime) -> dict[str, object]:
        """arma el siguiente lote del fog.

        parametros:
            cierre: hora de cierre de la ventana (hora de lima).

        que hace:
            toma la siguiente ventana de filas de cada kit, dando la vuelta al
            llegar al final del dataset, y arma el lote con un contador nuevo.

        retorna:
            el lote listo para enviar. efecto secundario: avanza contador y posicion.
        """
        self.contador += 1
        ventanas = {
            id_kit: [
                filas[(self.posicion + i) % len(filas)] for i in range(self.lecturas_por_ventana)
            ]
            for id_kit, filas in self.series.items()
        }
        self.posicion += self.lecturas_por_ventana
        return armar_lote(self.fog_id, self.contador, ventanas, cierre, self.ventana_s)


def cargar_series(ruta: Path = RUTA_DATASET) -> Series:
    """carga del dataset las filas de los tres kits.

    parametros:
        ruta: csv con las lecturas reales de KIT_001.

    que hace:
        deriva KIT_002 y KIT_003 con sintetico.series_por_kit y convierte cada
        serie a una lista de diccionarios para armar lotes sin pandas.

    retorna:
        diccionario id_kit a lista de filas con las seis medidas.
    """
    series = series_por_kit(cargar_dataset(ruta))
    return {id_kit: df[list(SENSORES)].to_dict("records") for id_kit, df in series.items()}


def renombrar_kits(series: Series, kits: Sequence[str]) -> Series:
    """cambia los identificadores de kit de las series.

    parametros:
        series: filas del dataset por id_kit (KIT_001 a KIT_003).
        kits: identificadores nuevos, uno por serie y en el mismo orden.

    que hace:
        asigna a cada serie su identificador nuevo para que los lotes de carga
        no escriban sobre los items de los kits de la parcela real en la nube.

    retorna:
        diccionario con las mismas filas bajo los identificadores nuevos; lanza
        ValueError si la cantidad no coincide, hay repetidos o el formato no es
        el del contrato.
    """
    if len(kits) != len(series) or len(set(kits)) != len(kits):
        raise ValueError(f"se necesitan {len(series)} identificadores de kit distintos")
    invalidos = [id_kit for id_kit in kits if not PATRON_KIT.match(id_kit)]
    if invalidos:
        raise ValueError(f"id_kit con formato distinto de KIT_000: {', '.join(invalidos)}")
    return dict(zip(kits, series.values(), strict=True))


def crear_fogs(nivel: int, series: Series, config: Configuracion) -> list[FogVirtual]:
    """crea los fogs virtuales de un nivel.

    parametros:
        nivel: cantidad de fogs del nivel.
        series: filas del dataset por id_kit.
        config: configuracion de la corrida.

    que hace:
        asigna a cada fog un fog_id con el prefijo de la corrida y el nivel, y
        un punto de partida distinto en el dataset.

    retorna:
        lista de fogs virtuales.
    """
    return [
        FogVirtual(
            f"sim-{config.corrida}-{nivel}-{indice:04d}",
            series,
            indice * SALTO_DATASET,
            config.ventana_s,
        )
        for indice in range(nivel)
    ]


async def enviar_lote(
    cliente: httpx.AsyncClient,
    semaforo: asyncio.Semaphore,
    config: Configuracion,
    nivel: int,
    lote: dict[str, object],
) -> Resultado:
    """envia un lote y mide su latencia.

    parametros:
        cliente: cliente http compartido del nivel.
        semaforo: limita los envios simultaneos.
        config: configuracion de la corrida.
        nivel: cantidad de fogs del nivel, para etiquetar el resultado.
        lote: lote del contrato a enviar.

    que hace:
        hace el post a /lotes con x-api-key y cronometra desde que obtiene
        turno hasta la respuesta; un error de red se registra con su nombre.

    retorna:
        el resultado del envio.
    """
    cabeceras = {"content-type": "application/json", "x-api-key": config.api_key}
    async with semaforo:
        enviado = datetime.now(UTC).isoformat(timespec="milliseconds")
        inicio = time.perf_counter()
        try:
            respuesta = await cliente.post(
                f"{config.api_url}/lotes", content=serializar(lote), headers=cabeceras
            )
            codigo = str(respuesta.status_code)
        except httpx.HTTPError as error:
            codigo = type(error).__name__
        latencia = (time.perf_counter() - inicio) * 1000
    return Resultado(
        enviado, nivel, str(lote["fog_id"]), str(lote["lote_id"]), codigo, round(latencia, 2)
    )


async def ciclo_fog(
    fog: FogVirtual,
    cliente: httpx.AsyncClient,
    semaforo: asyncio.Semaphore,
    config: Configuracion,
    nivel: int,
    retraso: float,
    resultados: list[Resultado],
) -> None:
    """ejecuta el ciclo de envios de un fog durante un nivel.

    parametros:
        fog: fog virtual que arma los lotes.
        cliente: cliente http compartido del nivel.
        semaforo: limita los envios simultaneos.
        config: configuracion de la corrida.
        nivel: cantidad de fogs del nivel.
        retraso: segundos de espera inicial para escalonar el arranque.
        resultados: lista compartida de la corrida donde se anota cada envio.

    que hace:
        espera su turno de arranque y envia un lote cada intervalo hasta que se
        cumple la duracion del nivel.

    retorna:
        nada. efecto secundario: agrega cada envio a resultados en cuanto
        termina, de modo que una interrupcion no los pierde.
    """
    reloj = asyncio.get_running_loop().time
    fin = reloj() + config.duracion
    await asyncio.sleep(retraso)
    proximo = reloj()
    while proximo < fin:
        lote = fog.siguiente_lote(ahora_lima())
        resultados.append(await enviar_lote(cliente, semaforo, config, nivel, lote))
        proximo += config.intervalo
        if proximo < fin:
            await asyncio.sleep(max(0.0, proximo - reloj()))


async def ejecutar_nivel(
    nivel: int, series: Series, config: Configuracion, resultados: list[Resultado]
) -> None:
    """corre un nivel de carga completo.

    parametros:
        nivel: cantidad de fogs virtuales.
        series: filas del dataset por id_kit.
        config: configuracion de la corrida.
        resultados: lista compartida de la corrida donde se anota cada envio.

    que hace:
        crea los fogs, reparte su arranque dentro de la ventana de escalonado y
        espera a que todos terminen.

    retorna:
        nada. efecto secundario: agrega a resultados los envios del nivel.
    """
    limites = httpx.Limits(
        max_connections=config.max_conexiones, max_keepalive_connections=config.max_conexiones
    )
    semaforo = asyncio.Semaphore(config.max_conexiones)
    ventana_arranque = min(config.escalonado, config.duracion)
    async with httpx.AsyncClient(limits=limites, timeout=config.timeout_s) as cliente:
        tareas = [
            ciclo_fog(
                fog,
                cliente,
                semaforo,
                config,
                nivel,
                ventana_arranque * indice / nivel,
                resultados,
            )
            for indice, fog in enumerate(crear_fogs(nivel, series, config))
        ]
        await asyncio.gather(*tareas)


def resumir_nivel(nivel: int, resultados: Sequence[Resultado]) -> dict[str, object]:
    """resume los envios de un nivel.

    parametros:
        nivel: cantidad de fogs del nivel.
        resultados: envios del nivel.

    que hace:
        cuenta los envios, los exitosos (200 o 409) y calcula p50, p95 y p99 de
        la latencia de los envios que recibieron respuesta http.

    retorna:
        diccionario con las columnas del resumen por nivel.
    """
    exitos = sum(1 for resultado in resultados if resultado.codigo in CODIGOS_EXITO)
    latencias = [resultado.latencia_ms for resultado in resultados if resultado.codigo.isdigit()]
    total = len(resultados)
    return {
        "nivel": nivel,
        "requests": total,
        "exito": exitos,
        "exito_pct": round(100 * exitos / total, 2) if total else 0.0,
        "p50_ms": round(percentil(latencias, 50), 2),
        "p95_ms": round(percentil(latencias, 95), 2),
        "p99_ms": round(percentil(latencias, 99), 2),
    }


def guardar_resultados(salida: Path, resultados: Sequence[Resultado]) -> Path:
    """guarda en csv los envios acumulados de la corrida.

    parametros:
        salida: ruta del csv.
        resultados: envios registrados hasta el momento.

    que hace:
        ordena los envios por instante y reemplaza el csv completo.

    retorna:
        la ruta escrita. efecto secundario: crea o reemplaza el archivo.
    """
    ordenados = sorted(resultados, key=lambda resultado: resultado.timestamp)
    return escribir_csv(salida, COLUMNAS_CSV, [asdict(resultado) for resultado in ordenados])


async def ejecutar_niveles(
    niveles: Sequence[int],
    series: Series,
    config: Configuracion,
    resultados: list[Resultado],
    salida: Path,
) -> None:
    """corre los niveles de carga uno tras otro.

    parametros:
        niveles: cantidades de fogs virtuales, en el orden a ejecutar.
        series: filas del dataset por id_kit.
        config: configuracion de la corrida.
        resultados: lista compartida de la corrida donde se anota cada envio.
        salida: csv que se actualiza al terminar cada nivel.

    que hace:
        ejecuta cada nivel, muestra su avance en consola y guarda el csv con lo
        acumulado, para que un fallo en un nivel posterior no pierda los
        niveles ya terminados.

    retorna:
        nada. efecto secundario: escribe en consola y en el csv de salida.
    """
    for nivel in niveles:
        print(f"nivel {nivel}: {nivel} fogs durante {config.duracion:g} s ...", flush=True)
        await ejecutar_nivel(nivel, series, config, resultados)
        guardar_resultados(salida, resultados)


def crear_parser() -> argparse.ArgumentParser:
    """define los argumentos de linea de comandos.

    parametros:
        ninguno.

    que hace:
        registra niveles, tiempos, destino, limites y el modo de prueba local;
        la url y la clave toman por defecto las variables de entorno.

    retorna:
        el parser configurado.
    """
    parser = argparse.ArgumentParser(description="simulador de fogs virtuales (experimento e4)")
    parser.add_argument("--fogs", type=int, nargs="+", required=True, help="niveles de fogs")
    parser.add_argument("--intervalo", type=float, default=60.0, help="segundos entre lotes")
    parser.add_argument("--duracion", type=float, default=300.0, help="segundos por nivel")
    parser.add_argument("--api-url", default=os.getenv("ANDESGROW_API_URL", ""), help="url base")
    parser.add_argument("--api-key", default=os.getenv("ANDESGROW_API_KEY", ""), help="x-api-key")
    parser.add_argument("--salida", type=Path, default=SALIDA_POR_DEFECTO, help="csv de salida")
    parser.add_argument("--dataset", type=Path, default=RUTA_DATASET, help="csv de lecturas")
    parser.add_argument(
        "--kits",
        nargs=len(KITS_DE_PRUEBA),
        default=list(KITS_DE_PRUEBA),
        metavar="ID_KIT",
        help="tres id_kit de los lotes (por defecto kits de prueba, no los de la parcela)",
    )
    parser.add_argument("--ventana-s", type=int, default=60, help="segundos que resume un lote")
    parser.add_argument("--max-conexiones", type=int, default=200, help="conexiones simultaneas")
    parser.add_argument("--timeout", type=float, default=30.0, help="segundos por peticion")
    parser.add_argument("--escalonado", type=float, help="segundos para repartir el arranque")
    parser.add_argument(
        "--corrida", default="", help="prefijo de la corrida (por defecto aleatorio)"
    )
    parser.add_argument("--mock", action="store_true", help="usa un servidor local de prueba")
    return parser


def configurar(args: argparse.Namespace, api_url: str) -> Configuracion:
    """convierte los argumentos en la configuracion de la corrida.

    parametros:
        args: argumentos ya interpretados.
        api_url: url base definitiva (la del servidor de prueba si hay --mock).

    que hace:
        completa los valores por defecto: escalonado igual al intervalo y un
        prefijo de corrida aleatorio de 6 caracteres.

    retorna:
        la configuracion inmutable.
    """
    return Configuracion(
        api_url=api_url.rstrip("/"),
        api_key=args.api_key,
        intervalo=args.intervalo,
        duracion=args.duracion,
        ventana_s=args.ventana_s,
        max_conexiones=args.max_conexiones,
        timeout_s=args.timeout,
        escalonado=args.intervalo if args.escalonado is None else args.escalonado,
        corrida=args.corrida or uuid.uuid4().hex[:6],
    )


def validar_argumentos(args: argparse.Namespace) -> str | None:
    """revisa los argumentos numericos antes de correr.

    parametros:
        args: argumentos ya interpretados.

    que hace:
        rechaza los valores que dejarian el simulador colgado o sin sentido:
        niveles menores que 1 o repetidos (el segundo repetiria los lote_id y
        recibiria solo 409), tiempos y limites que no sean mayores que 0 y un
        escalonado negativo.

    retorna:
        el mensaje del primer problema encontrado, o None si todo es valido.
    """
    if any(nivel < 1 for nivel in args.fogs):
        return "cada nivel de --fogs debe ser mayor o igual a 1"
    if len(set(args.fogs)) != len(args.fogs):
        return "los niveles de --fogs no pueden repetirse"
    positivos = {
        "--intervalo": args.intervalo,
        "--duracion": args.duracion,
        "--ventana-s": args.ventana_s,
        "--max-conexiones": args.max_conexiones,
        "--timeout": args.timeout,
    }
    for nombre, valor in positivos.items():
        if not valor > 0:
            return f"{nombre} debe ser mayor que 0"
    if args.escalonado is not None and args.escalonado < 0:
        return "--escalonado no puede ser negativo"
    return None


def imprimir_resumen(niveles: Sequence[int], resultados: Sequence[Resultado]) -> None:
    """muestra en consola el resumen de los niveles que tienen envios.

    parametros:
        niveles: niveles pedidos, en orden.
        resultados: envios registrados en la corrida.

    que hace:
        resume cada nivel con al menos un envio; un nivel que no llego a
        empezar por una interrupcion no aparece.

    retorna:
        nada. efecto secundario: escribe en la salida estandar.
    """
    por_nivel = {nivel: [r for r in resultados if r.nivel == nivel] for nivel in niveles}
    resumen = [resumir_nivel(nivel, envios) for nivel, envios in por_nivel.items() if envios]
    imprimir_tabla(COLUMNAS_RESUMEN, resumen)


def main(argumentos: list[str] | None = None) -> int:
    """punto de entrada del simulador.

    parametros:
        argumentos: lista de argumentos; si es None se usa la linea de comandos.

    que hace:
        valida los argumentos, carga el dataset, levanta el servidor de prueba
        si se pidio, corre los niveles y muestra el resumen por nivel. si la
        corrida se interrumpe (ctrl+c o un error) guarda igual lo enviado.

    retorna:
        0 si termino bien, 130 si se interrumpio con ctrl+c. efecto secundario:
        escribe el csv de --salida.
    """
    cargar_env()
    parser = crear_parser()
    args = parser.parse_args(argumentos)
    if not args.mock and not args.api_url:
        parser.error("indica --api-url (o ANDESGROW_API_URL) o usa --mock")
    problema = validar_argumentos(args)
    if problema is not None:
        parser.error(problema)
    try:
        series = renombrar_kits(cargar_series(args.dataset), args.kits)
    except ValueError as error:
        parser.error(f"--kits: {error}")
    servidor, url = iniciar_mock(args.api_key) if args.mock else (None, args.api_url)
    config = configurar(args, url)
    print(f"destino: {config.api_url}/lotes  corrida: {config.corrida}  kits: {' '.join(series)}")
    resultados: list[Resultado] = []
    codigo_salida = 0
    try:
        asyncio.run(ejecutar_niveles(args.fogs, series, config, resultados, args.salida))
    except KeyboardInterrupt:
        print("\ncorrida interrumpida; se guarda lo enviado hasta ahora")
        codigo_salida = 130
    finally:
        if servidor is not None:
            detener_mock(servidor)
        guardar_resultados(args.salida, resultados)
        print(f"csv guardado en {args.salida} ({len(resultados)} envios)")
    imprimir_resumen(args.fogs, resultados)
    return codigo_salida


if __name__ == "__main__":
    raise SystemExit(main())
