"""medicion de la latencia de decision que reporta el esp32 (e1).

parametros:
    ninguno (modulo con funciones y una interfaz de linea de comandos).

que hace:
    captura los rtt que el nodo imprime por serial (lineas "rtt seq=<n> ms=<n>")
    o publica en andesgrow/+/metricas, los guarda etiquetados con el modo de
    decision (fog o nube) y reporta mediana y p95 por modo. tambien resume csv
    ya guardados sin capturar nada.

retorna:
    nada; como script escribe docs/resultados/e1_latencia.csv y una tabla en consola.
"""

from __future__ import annotations

import argparse
import json
import queue
import re
import time
from collections.abc import Callable, Iterator, Sequence
from datetime import UTC, datetime
from pathlib import Path

import paho.mqtt.client as mqtt
import serial

from comun import DIR_RESULTADOS, imprimir_tabla, leer_csv, percentil, reemplazar_filas

COLUMNAS_CSV = ["timestamp", "modo", "fuente", "id_kit", "seq", "rtt_ms"]
COLUMNAS_RESUMEN = ["modo", "n", "mediana_ms", "p95_ms", "min_ms", "max_ms"]
SALIDA_POR_DEFECTO = DIR_RESULTADOS / "e1_latencia.csv"
TOPICO_METRICAS = "andesgrow/+/metricas"
PATRON_RTT = re.compile(r"rtt seq=(\d+) ms=(-?\d+)")

Medicion = dict[str, object]


def interpretar_linea_serial(linea: str) -> tuple[int, int] | None:
    """extrae secuencia y rtt de una linea del monitor serial.

    parametros:
        linea: texto recibido del esp32.

    que hace:
        busca el formato del contrato "rtt seq=<n> ms=<n>" en cualquier parte
        de la linea.

    retorna:
        tupla (seq, rtt_ms), o None si la linea no es una medicion.
    """
    coincidencia = PATRON_RTT.search(linea)
    if coincidencia is None:
        return None
    return int(coincidencia.group(1)), int(coincidencia.group(2))


def interpretar_metrica_mqtt(carga: bytes) -> tuple[str, int, int] | None:
    """extrae kit, secuencia y rtt de un mensaje del topico de metricas.

    parametros:
        carga: cuerpo del mensaje mqtt (json de la seccion 5 del contrato).

    que hace:
        decodifica el json y toma id_kit, seq_ref y rtt_ms.

    retorna:
        tupla (id_kit, seq, rtt_ms), o None si el mensaje no es valido.
    """
    try:
        metrica = json.loads(carga)
        return str(metrica["id_kit"]), int(metrica["seq_ref"]), int(metrica["rtt_ms"])
    except (ValueError, KeyError, TypeError):
        return None


def nueva_medicion(modo: str, fuente: str, id_kit: str, seq: int, rtt_ms: int) -> Medicion:
    """arma una fila del csv de latencias.

    parametros:
        modo: etiqueta del experimento, fog o nube.
        fuente: origen de la medicion, serial o mqtt.
        id_kit: kit que midio; vacio si la fuente no lo informa.
        seq: secuencia de la lectura que origino la orden.
        rtt_ms: milisegundos entre el envio de la lectura y la llegada de la orden.

    que hace:
        agrega la hora de captura en utc a los datos de la medicion.

    retorna:
        diccionario con las columnas del csv.
    """
    return {
        "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
        "modo": modo,
        "fuente": fuente,
        "id_kit": id_kit,
        "seq": seq,
        "rtt_ms": rtt_ms,
    }


def lineas_serial(puerto: str, baudios: int) -> Iterator[str]:
    """entrega las lineas que llegan por el puerto serial.

    parametros:
        puerto: nombre del puerto, por ejemplo COM3 o /dev/ttyUSB0.
        baudios: velocidad del monitor serial del nodo.

    que hace:
        abre el puerto y decodifica cada linea ignorando bytes invalidos. si
        pasa un segundo sin datos entrega una linea vacia, para que quien
        itera pueda controlar el tiempo de espera.

    retorna:
        iterador sin fin de lineas de texto (vacias cuando no llega nada).
        efecto secundario: ocupa el puerto mientras se itera.
    """
    with serial.Serial(puerto, baudios, timeout=1) as conexion:
        while True:
            yield conexion.readline().decode("utf-8", errors="ignore").strip()


def capturar_serial(
    lineas: Iterator[str],
    modo: str,
    n: int,
    id_kit: str,
    espera_s: float = 60.0,
    reloj: Callable[[], float] = time.monotonic,
) -> list[Medicion]:
    """captura n mediciones desde lineas del monitor serial.

    parametros:
        lineas: iterador de lineas de texto del nodo.
        modo: etiqueta del experimento, fog o nube.
        n: cantidad de mediciones a juntar.
        id_kit: kit conectado al puerto, para etiquetar las filas.
        espera_s: segundos maximos sin una medicion antes de abandonar.
        reloj: funcion que devuelve segundos crecientes (se reemplaza en los tests).

    que hace:
        descarta las lineas que no son mediciones y se detiene al llegar a n,
        cuando se acaban las lineas, cuando pasa la espera sin mediciones o
        cuando se interrumpe con ctrl+c.

    retorna:
        lista de mediciones capturadas hasta ese momento.
    """
    mediciones: list[Medicion] = []
    ultima = reloj()
    try:
        for linea in lineas:
            dato = interpretar_linea_serial(linea)
            if dato is not None:
                mediciones.append(nueva_medicion(modo, "serial", id_kit, *dato))
                ultima = reloj()
                print(f"\r{len(mediciones)}/{n}", end="", flush=True)
                if len(mediciones) >= n:
                    break
            elif reloj() - ultima > espera_s:
                print(f"\nsin mediciones durante {espera_s:g} s; se guarda lo capturado")
                break
    except KeyboardInterrupt:
        print("\ncaptura interrumpida; se guarda lo capturado")
    print()
    return mediciones


def capturar_mqtt(broker: str, puerto: int, modo: str, n: int, espera_s: float) -> list[Medicion]:
    """captura n mediciones suscrito al topico de metricas.

    parametros:
        broker: host del broker mosquitto del fog.
        puerto: puerto del broker.
        modo: etiqueta del experimento, fog o nube.
        n: cantidad de mediciones a juntar.
        espera_s: segundos maximos sin recibir mensajes antes de abandonar.

    que hace:
        se suscribe a andesgrow/+/metricas, encola los mensajes que llegan y
        los convierte en mediciones hasta juntar n, agotar la espera o recibir
        una interrupcion con ctrl+c.

    retorna:
        lista de mediciones capturadas hasta ese momento. efecto secundario:
        abre una conexion mqtt.
    """
    cola: queue.Queue[bytes] = queue.Queue()
    cliente = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2)
    cliente.on_connect = lambda c, *_: c.subscribe(TOPICO_METRICAS, qos=0)
    cliente.on_message = lambda _c, _u, mensaje: cola.put(mensaje.payload)
    cliente.connect(broker, puerto)
    cliente.loop_start()
    mediciones: list[Medicion] = []
    try:
        while len(mediciones) < n:
            dato = interpretar_metrica_mqtt(cola.get(timeout=espera_s))
            if dato is not None:
                mediciones.append(nueva_medicion(modo, "mqtt", *dato))
                print(f"\r{len(mediciones)}/{n}", end="", flush=True)
    except queue.Empty:
        print(f"\nsin mensajes durante {espera_s:g} s; se guarda lo capturado")
    except KeyboardInterrupt:
        print("\ncaptura interrumpida; se guarda lo capturado")
    finally:
        cliente.loop_stop()
        cliente.disconnect()
    print()
    return mediciones


def resumir(filas: Sequence[dict[str, str]]) -> list[dict[str, object]]:
    """calcula mediana y p95 de la latencia por modo.

    parametros:
        filas: filas del csv de latencias (columnas modo y rtt_ms).

    que hace:
        agrupa por modo y calcula cantidad, mediana, p95, minimo y maximo.

    retorna:
        lista de resumenes, uno por modo, en orden alfabetico.
    """
    por_modo: dict[str, list[float]] = {}
    for fila in filas:
        por_modo.setdefault(fila["modo"], []).append(float(fila["rtt_ms"]))
    return [
        {
            "modo": modo,
            "n": len(valores),
            "mediana_ms": round(percentil(valores, 50), 1),
            "p95_ms": round(percentil(valores, 95), 1),
            "min_ms": min(valores),
            "max_ms": max(valores),
        }
        for modo, valores in sorted(por_modo.items())
    ]


def crear_parser() -> argparse.ArgumentParser:
    """define los argumentos de linea de comandos.

    parametros:
        ninguno.

    que hace:
        registra los subcomandos capturar (serial o mqtt) y resumir (csv guardados).

    retorna:
        el parser configurado.
    """
    parser = argparse.ArgumentParser(description="latencia de decision fog frente a nube (e1)")
    sub = parser.add_subparsers(dest="comando", required=True)
    capturar = sub.add_parser("capturar", help="captura rtt del esp32 y los guarda")
    capturar.add_argument("--modo", choices=["fog", "nube"], required=True, help="etiqueta")
    capturar.add_argument("--fuente", choices=["serial", "mqtt"], default="mqtt", help="origen")
    capturar.add_argument("--n", type=int, default=200, help="mediciones a capturar")
    capturar.add_argument("--puerto-serial", default="COM3", help="puerto del esp32")
    capturar.add_argument("--baudios", type=int, default=115200, help="velocidad serial")
    capturar.add_argument("--id-kit", default="KIT_001", help="kit conectado por serial")
    capturar.add_argument("--broker", default="localhost", help="host del broker mqtt")
    capturar.add_argument("--puerto-mqtt", type=int, default=1883, help="puerto del broker")
    capturar.add_argument("--espera", type=float, default=60.0, help="segundos sin mediciones")
    capturar.add_argument("--salida", type=Path, default=SALIDA_POR_DEFECTO, help="csv de salida")
    resumen = sub.add_parser("resumir", help="resume csv de latencias ya guardados")
    resumen.add_argument("archivos", type=Path, nargs="*", default=[SALIDA_POR_DEFECTO])
    return parser


def main(argumentos: list[str] | None = None) -> int:
    """punto de entrada del script.

    parametros:
        argumentos: lista de argumentos; si es None se usa la linea de comandos.

    que hace:
        captura y guarda las mediciones del modo indicado (reemplazando las
        anteriores de ese modo) o lee los csv indicados, y muestra el resumen.

    retorna:
        0 si termino bien, 1 si no hay mediciones. efecto secundario: al
        capturar escribe el csv de --salida.
    """
    args = crear_parser().parse_args(argumentos)
    if args.comando == "capturar":
        if args.fuente == "serial":
            lineas = lineas_serial(args.puerto_serial, args.baudios)
            mediciones = capturar_serial(lineas, args.modo, args.n, args.id_kit, args.espera)
        else:
            mediciones = capturar_mqtt(
                args.broker, args.puerto_mqtt, args.modo, args.n, args.espera
            )
        if mediciones:
            reemplazar_filas(args.salida, COLUMNAS_CSV, mediciones, ["modo"])
            print(f"csv guardado en {args.salida}")
        archivos = [args.salida]
    else:
        archivos = args.archivos
    filas = [fila for archivo in archivos if archivo.exists() for fila in leer_csv(archivo)]
    if not filas:
        print("no hay mediciones para resumir")
        return 1
    imprimir_tabla(COLUMNAS_RESUMEN, resumir(filas))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
