"""comparacion de ancho de banda entre envio crudo y lotes (e2).

parametros:
    ninguno (modulo con funciones y una interfaz de linea de comandos).

que hace:
    compara bytes y requests por hora entre MODO_EXPERIMENTO=crudo (una peticion
    por lectura) y lotes (una peticion por ventana) con dos fuentes: los
    contadores reales del fog y una estimacion offline reproducible desde el
    dataset. calcula el porcentaje de ahorro de los lotes.

    contadores del fog (acumulados; los escribe fog-sync en la tabla sqlite
    contadores y los expone fog-inferencia en GET /metricas, seccion contadores):
        sync_bytes_enviados: bytes de los cuerpos json enviados a la nube.
        sync_requests: peticiones http que recibieron respuesta de la nube.
        sync_lotes_enviados: lotes confirmados con 200 o 409.
        sync_reintentos: envios fallidos que se volveran a intentar.
    tambien se aceptan sin el prefijo (bytes_enviados, requests_enviados,
    lotes_enviados, reintentos), en la raiz del json o un nivel adentro.

retorna:
    nada; como script actualiza docs/resultados/e2_ancho_banda.csv.
"""

from __future__ import annotations

import argparse
import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from datetime import timedelta
from pathlib import Path

import httpx

from comun import DIR_RESULTADOS, RUTA_DATASET, imprimir_tabla, leer_csv, reemplazar_filas
from mensajes import (
    PERIODO_LECTURA_S,
    Fila,
    ahora_lima,
    armar_lectura,
    armar_lote,
    bytes_json,
)
from simulador import cargar_series

COLUMNAS_CSV = [
    "fuente",
    "modo",
    "duracion_s",
    "requests",
    "bytes_cuerpo",
    "bytes_sobrecarga",
    "bytes_totales",
    "reintentos",
    "requests_por_hora",
    "bytes_por_hora",
]
COLUMNAS_AHORRO = ["fuente", "ahorro_bytes_pct", "ahorro_requests_pct"]
CONTADORES = ("bytes_enviados", "requests_enviados", "lotes_enviados", "reintentos")
# nombre con que fog-sync guarda cada contador (fog/sync/app/cliente_nube.py)
NOMBRES_FOG = {
    "bytes_enviados": "sync_bytes_enviados",
    "requests_enviados": "sync_requests",
    "lotes_enviados": "sync_lotes_enviados",
    "reintentos": "sync_reintentos",
}
SALIDA_POR_DEFECTO = DIR_RESULTADOS / "e2_ancho_banda.csv"
URL_METRICAS_POR_DEFECTO = "http://localhost:8000/metricas"
FOG_ID_ESTIMACION = "pi-01"
# la lectura final de una medicion larga se reintenta antes de darla por perdida
INTENTOS_LECTURA_FINAL = 5
PAUSA_REINTENTO_S = 5.0
ERRORES_DE_LECTURA = (httpx.HTTPError, sqlite3.Error, OSError, ValueError)

# sobrecarga http por peticion (supuestos documentados en docs/experimentos.md):
# la peticion usa las cabeceras que envia httpx con conexion reutilizada; la
# respuesta de api gateway se aproxima con 180 bytes de cabeceras (linea de
# estado, date, content-type, content-length, connection, apigw-requestid) mas
# el cuerpo json real del contrato. no se cuenta tls ni tcp porque con
# keep-alive el saludo se paga una vez y afecta por igual a los dos modos.
HOST_API_EJEMPLO = "abcdefghij.execute-api.us-east-1.amazonaws.com"
LARGO_API_KEY = 32
CABECERAS_RESPUESTA_BYTES = 180
RESPUESTA_LECTURA = {"ok": True}


def bytes_cabeceras_peticion(ruta: str, largo_cuerpo: int) -> int:
    """mide las cabeceras http de una peticion post del fog.

    parametros:
        ruta: ruta de la api, por ejemplo /lotes.
        largo_cuerpo: bytes del cuerpo json, para la cabecera content-length.

    que hace:
        arma el texto de la linea de peticion y de las cabeceras que envia
        httpx (host, accept, accept-encoding, connection, user-agent,
        content-type, content-length y x-api-key) y cuenta sus bytes.

    retorna:
        bytes de cabeceras de la peticion, incluida la linea en blanco final.
    """
    lineas = [
        f"POST {ruta} HTTP/1.1",
        f"Host: {HOST_API_EJEMPLO}",
        "Accept: */*",
        "Accept-Encoding: gzip, deflate",
        "Connection: keep-alive",
        "User-Agent: python-httpx/0.28.1",
        "Content-Type: application/json",
        f"Content-Length: {largo_cuerpo}",
        f"x-api-key: {'k' * LARGO_API_KEY}",
    ]
    return len("\r\n".join(lineas).encode("ascii")) + 4


def sobrecarga_http(ruta: str, largo_cuerpo: int, respuesta: object) -> int:
    """estima los bytes http que rodean a un cuerpo json.

    parametros:
        ruta: ruta de la api.
        largo_cuerpo: bytes del cuerpo json de la peticion.
        respuesta: cuerpo json que devuelve la api segun el contrato.

    que hace:
        suma las cabeceras de la peticion, las cabeceras aproximadas de la
        respuesta y el cuerpo de la respuesta.

    retorna:
        bytes de sobrecarga de una peticion completa de ida y vuelta.
    """
    return (
        bytes_cabeceras_peticion(ruta, largo_cuerpo)
        + CABECERAS_RESPUESTA_BYTES
        + bytes_json(respuesta)
    )


def fila_resultado(
    fuente: str,
    modo: str,
    duracion_s: float,
    requests: int,
    cuerpo: int,
    sobrecarga: int,
    reintentos: int = 0,
) -> dict[str, object]:
    """arma una fila del csv de ancho de banda.

    parametros:
        fuente: estimado o real.
        modo: crudo o lotes.
        duracion_s: segundos que cubre la medicion.
        requests: peticiones http del periodo.
        cuerpo: bytes de cuerpos json del periodo.
        sobrecarga: bytes http adicionales del periodo (0 si no se conocen).
        reintentos: envios repetidos por fallo en el periodo.

    que hace:
        suma los bytes y normaliza requests y bytes a una hora.

    retorna:
        diccionario con las columnas del csv.
    """
    total = cuerpo + sobrecarga
    por_hora = 3600 / duracion_s if duracion_s > 0 else 0.0
    return {
        "fuente": fuente,
        "modo": modo,
        "duracion_s": round(duracion_s, 1),
        "requests": requests,
        "bytes_cuerpo": cuerpo,
        "bytes_sobrecarga": sobrecarga,
        "bytes_totales": total,
        "reintentos": reintentos,
        "requests_por_hora": round(requests * por_hora, 1),
        "bytes_por_hora": round(total * por_hora, 1),
    }


def estimar_crudo(series: Mapping[str, Sequence[Fila]], minutos: int) -> dict[str, object]:
    """estima el trafico de enviar cada lectura cruda a POST /lecturas.

    parametros:
        series: filas del dataset por id_kit.
        minutos: duracion del periodo a estimar.

    que hace:
        arma cada lectura del contrato (mas fog_id, seccion 6.2) cada 10
        segundos por kit y suma sus bytes json y la sobrecarga http.

    retorna:
        fila del csv para el modo crudo.
    """
    inicio = ahora_lima()
    por_kit = minutos * 60 // PERIODO_LECTURA_S
    cuerpo = sobrecarga = 0
    for id_kit, filas in series.items():
        for seq in range(por_kit):
            instante = inicio + timedelta(seconds=seq * PERIODO_LECTURA_S)
            lectura = armar_lectura(filas[seq % len(filas)], id_kit, seq, instante)
            largo = bytes_json({**lectura, "fog_id": FOG_ID_ESTIMACION})
            cuerpo += largo
            sobrecarga += sobrecarga_http("/lecturas", largo, RESPUESTA_LECTURA)
    return fila_resultado(
        "estimado", "crudo", minutos * 60, por_kit * len(series), cuerpo, sobrecarga
    )


def estimar_lotes(
    series: Mapping[str, Sequence[Fila]], minutos: int, ventana_s: int
) -> dict[str, object]:
    """estima el trafico de enviar un lote por ventana a POST /lotes.

    parametros:
        series: filas del dataset por id_kit.
        minutos: duracion del periodo a estimar.
        ventana_s: segundos que resume cada lote.

    que hace:
        arma un lote del contrato por ventana con las mismas filas que usa el
        modo crudo y suma sus bytes json y la sobrecarga http.

    retorna:
        fila del csv para el modo lotes.
    """
    inicio = ahora_lima()
    por_ventana = ventana_s // PERIODO_LECTURA_S
    cantidad = minutos * 60 // ventana_s
    cuerpo = sobrecarga = 0
    for contador in range(1, cantidad + 1):
        base = (contador - 1) * por_ventana
        ventanas = {
            id_kit: [filas[(base + i) % len(filas)] for i in range(por_ventana)]
            for id_kit, filas in series.items()
        }
        cierre = inicio + timedelta(seconds=contador * ventana_s)
        lote = armar_lote(FOG_ID_ESTIMACION, contador, ventanas, cierre, ventana_s)
        largo = bytes_json(lote)
        respuesta = {"ok": True, "lote_id": lote["lote_id"], "duplicado": False}
        cuerpo += largo
        sobrecarga += sobrecarga_http("/lotes", largo, respuesta)
    return fila_resultado("estimado", "lotes", minutos * 60, cantidad, cuerpo, sobrecarga)


def extraer_contadores(datos: Mapping[str, object]) -> dict[str, int]:
    """busca los contadores del fog en un json de metricas.

    parametros:
        datos: json decodificado del endpoint de metricas o pares de la tabla.

    que hace:
        busca cada contador por su nombre de fog-sync o sin prefijo, primero
        en la raiz y luego en los objetos anidados un nivel (como la seccion
        contadores de GET /metricas).

    retorna:
        diccionario con los nombres sin prefijo; lanza ValueError si faltan
        bytes_enviados o requests_enviados.
    """
    niveles = [datos, *(valor for valor in datos.values() if isinstance(valor, Mapping))]
    contadores: dict[str, int] = {}
    for nombre in CONTADORES:
        for nivel in niveles:
            valor = nivel.get(NOMBRES_FOG[nombre], nivel.get(nombre))
            if valor is not None:
                contadores[nombre] = int(valor)
                break
    faltantes = [nombre for nombre in CONTADORES[:2] if nombre not in contadores]
    if faltantes:
        raise ValueError(f"faltan contadores en las metricas del fog: {', '.join(faltantes)}")
    return contadores


def leer_metricas_http(url: str) -> dict[str, int]:
    """lee los contadores del fog desde su endpoint de metricas.

    parametros:
        url: direccion completa del endpoint, por ejemplo http://pi:8000/metricas.

    que hace:
        hace un get y extrae los contadores del json.

    retorna:
        diccionario de contadores; lanza error si el endpoint no responde 200.
    """
    respuesta = httpx.get(url, timeout=10)
    respuesta.raise_for_status()
    return extraer_contadores(respuesta.json())


def leer_metricas_sqlite(ruta: Path, tabla: str) -> dict[str, int]:
    """lee los contadores del fog desde su tabla sqlite de contadores.

    parametros:
        ruta: archivo sqlite del volumen del fog.
        tabla: nombre de la tabla de contadores.

    que hace:
        abre la base en solo lectura; si la tabla tiene columnas nombre y valor
        las toma como pares, y si no usa la ultima fila con una columna por
        contador.

    retorna:
        diccionario de contadores; lanza ValueError si faltan los obligatorios.
    """
    if not tabla.isidentifier():
        raise ValueError("nombre de tabla invalido")
    with closing(sqlite3.connect(f"file:{ruta.as_posix()}?mode=ro", uri=True)) as conexion:
        conexion.row_factory = sqlite3.Row
        filas = conexion.execute(f"SELECT * FROM {tabla}").fetchall()  # noqa: S608
    if filas and {"nombre", "valor"} <= set(filas[0].keys()):
        return extraer_contadores({fila["nombre"]: fila["valor"] for fila in filas})
    return extraer_contadores(dict(filas[-1]) if filas else {})


def leer_con_reintentos(
    leer: Callable[[], dict[str, int]],
    dormir: Callable[[float], None] = time.sleep,
    intentos: int = INTENTOS_LECTURA_FINAL,
    pausa_s: float = PAUSA_REINTENTO_S,
) -> dict[str, int]:
    """lee los contadores del fog reintentando si la lectura falla.

    parametros:
        leer: funcion que devuelve los contadores acumulados del fog.
        dormir: funcion de espera entre intentos (se reemplaza en los tests).
        intentos: cantidad maxima de lecturas, al menos 1.
        pausa_s: segundos de pausa entre un intento fallido y el siguiente.

    que hace:
        repite la lectura ante errores de red, de sqlite o de formato, avisando
        en consola de cada fallo.

    retorna:
        los contadores de la primera lectura que funciona; lanza el ultimo
        error si fallan todos los intentos.
    """
    for intento in range(1, intentos + 1):
        try:
            return leer()
        except ERRORES_DE_LECTURA as error:
            if intento == intentos:
                raise
            print(f"lectura de contadores fallida ({error}); reintento {intento}/{intentos - 1}")
            dormir(pausa_s)
    raise ValueError("intentos debe ser al menos 1")


def medir_real(
    leer: Callable[[], dict[str, int]],
    modo: str,
    duracion_s: float,
    dormir: Callable[[float], None] = time.sleep,
) -> dict[str, object]:
    """mide el trafico real del fog entre dos lecturas de sus contadores.

    parametros:
        leer: funcion que devuelve los contadores acumulados del fog.
        modo: crudo o lotes, segun MODO_EXPERIMENTO del fog.
        duracion_s: segundos entre la primera y la segunda lectura.
        dormir: funcion de espera (se reemplaza en los tests).

    que hace:
        toma los contadores, espera la duracion y vuelve a tomarlos; la
        diferencia es el trafico del periodo. la lectura final se reintenta
        para no perder la medicion por un fallo puntual, y si la espera se
        interrumpe con ctrl+c se mide igual con el tiempo transcurrido. no hay
        sobrecarga http porque el fog cuenta solo los cuerpos json.

    retorna:
        fila del csv con fuente real; lanza el ultimo error si la lectura
        final falla en todos los intentos.
    """
    antes = leer()
    inicio = time.monotonic()
    interrumpido = False
    try:
        dormir(duracion_s)
    except KeyboardInterrupt:
        interrumpido = True
        print("\nespera interrumpida; se mide con el tiempo transcurrido")
    despues = leer_con_reintentos(leer, dormir)
    real = time.monotonic() - inicio
    transcurrido = real if interrumpido else max(real, duracion_s)
    delta = {nombre: despues.get(nombre, 0) - antes.get(nombre, 0) for nombre in CONTADORES}
    return fila_resultado(
        "real",
        modo,
        transcurrido,
        delta["requests_enviados"],
        delta["bytes_enviados"],
        0,
        delta["reintentos"],
    )


def calcular_ahorro(filas: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    """calcula el ahorro de los lotes frente al envio crudo.

    parametros:
        filas: filas del csv de ancho de banda.

    que hace:
        por cada fuente que tenga los dos modos compara bytes y requests por hora.

    retorna:
        lista con el porcentaje de ahorro de bytes y de requests por fuente.
    """
    por_fuente: dict[str, dict[str, Mapping[str, object]]] = {}
    for fila in filas:
        por_fuente.setdefault(str(fila["fuente"]), {})[str(fila["modo"])] = fila
    ahorros: list[dict[str, object]] = []
    for fuente, modos in sorted(por_fuente.items()):
        if "crudo" not in modos or "lotes" not in modos:
            continue
        ahorro = {"fuente": fuente}
        for clave, columna in (
            ("ahorro_bytes_pct", "bytes_por_hora"),
            ("ahorro_requests_pct", "requests_por_hora"),
        ):
            crudo = float(modos["crudo"][columna])
            lotes = float(modos["lotes"][columna])
            ahorro[clave] = round(100 * (1 - lotes / crudo), 2) if crudo else 0.0
        ahorros.append(ahorro)
    return ahorros


def crear_parser() -> argparse.ArgumentParser:
    """define los argumentos de linea de comandos.

    parametros:
        ninguno.

    que hace:
        registra los subcomandos estimar (offline), real (contadores del fog) y
        resumir (ahorro desde el csv guardado).

    retorna:
        el parser configurado.
    """
    parser = argparse.ArgumentParser(description="ancho de banda crudo frente a lotes (e2)")
    parser.add_argument("--salida", type=Path, default=SALIDA_POR_DEFECTO, help="csv de salida")
    sub = parser.add_subparsers(dest="comando", required=True)
    estimar = sub.add_parser("estimar", help="estimacion offline desde el dataset")
    estimar.add_argument("--minutos", type=int, default=30, help="duracion a estimar")
    estimar.add_argument("--ventana-s", type=int, default=60, help="segundos por lote")
    estimar.add_argument("--dataset", type=Path, default=RUTA_DATASET, help="csv de lecturas")
    real = sub.add_parser("real", help="mide con los contadores reales del fog")
    real.add_argument("--modo", choices=["crudo", "lotes"], required=True, help="modo del fog")
    real.add_argument("--minutos", type=float, default=30.0, help="duracion de la medicion")
    real.add_argument("--url", default=URL_METRICAS_POR_DEFECTO, help="endpoint de metricas")
    real.add_argument("--sqlite", type=Path, help="archivo sqlite del fog (en vez de --url)")
    real.add_argument("--tabla", default="contadores", help="tabla sqlite de contadores")
    sub.add_parser("resumir", help="muestra el ahorro del csv guardado")
    return parser


def main(argumentos: list[str] | None = None) -> int:
    """punto de entrada del script.

    parametros:
        argumentos: lista de argumentos; si es None se usa la linea de comandos.

    que hace:
        ejecuta el subcomando, actualiza el csv (reemplazando las filas de la
        misma fuente y modo) y muestra las filas y el ahorro.

    retorna:
        0 si termino bien, 1 si no hay datos. efecto secundario: escribe el csv.
    """
    args = crear_parser().parse_args(argumentos)
    nuevas: list[dict[str, object]] = []
    if args.comando == "estimar":
        series = cargar_series(args.dataset)
        nuevas = [
            estimar_crudo(series, args.minutos),
            estimar_lotes(series, args.minutos, args.ventana_s),
        ]
    elif args.comando == "real":
        if args.sqlite is not None:
            nuevas = [
                medir_real(
                    lambda: leer_metricas_sqlite(args.sqlite, args.tabla),
                    args.modo,
                    args.minutos * 60,
                )
            ]
        else:
            nuevas = [
                medir_real(lambda: leer_metricas_http(args.url), args.modo, args.minutos * 60)
            ]
    if nuevas:
        reemplazar_filas(args.salida, COLUMNAS_CSV, nuevas, ["fuente", "modo"])
        print(f"csv actualizado en {args.salida}")
    if not args.salida.exists():
        print("no hay datos de ancho de banda para resumir")
        return 1
    filas = leer_csv(args.salida)
    imprimir_tabla(COLUMNAS_CSV, filas)
    imprimir_tabla(COLUMNAS_AHORRO, calcular_ahorro(filas))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
