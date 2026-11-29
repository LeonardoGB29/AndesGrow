"""estimacion de costo mensual: serverless frente a k3s en ec2 (e6).

parametros:
    ninguno (modulo con funciones y una interfaz de linea de comandos).

que hace:
    con los niveles de e4 (csv del simulador) o con --fogs e --intervalo estima
    los usd por mes de la arquitectura serverless (lambda, api gateway http
    api, dynamodb on-demand y s3) y los compara con un cluster k3s en ec2
    (3 x t3.medium 24/7, un classic load balancer y discos ebs). tambien
    calcula el punto de equilibrio en cantidad de fogs.

retorna:
    nada; como script escribe docs/resultados/e6_costo.csv y una tabla en consola.
"""

from __future__ import annotations

import argparse
import statistics
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from comun import DIR_RESULTADOS, escribir_csv, imprimir_tabla, leer_csv

# ---------------------------------------------------------------------------
# precios de lista en usd, region us-east-1 (norte de virginia), sin capa
# gratuita. son los precios de lista conocidos al escribir el script y no se
# verificaron en linea: antes de citar el resultado hay que revisarlos en
# https://aws.amazon.com/pricing, corregir los que hayan cambiado y anotar la
# fecha de esa revision en la linea siguiente.
# fecha de la ultima revision en la pagina de precios: pendiente
# ---------------------------------------------------------------------------
LAMBDA_USD_POR_MILLON_REQUESTS = 0.20
LAMBDA_USD_POR_GB_SEGUNDO = 0.0000166667  # arquitectura x86
APIGW_HTTP_USD_POR_MILLON = 1.00  # primeros 300 millones de requests al mes
DYNAMODB_USD_POR_MILLON_ESCRITURAS = 0.625  # on-demand, clase estandar
DYNAMODB_USD_POR_MILLON_LECTURAS = 0.125  # on-demand, clase estandar
DYNAMODB_USD_POR_GB_MES = 0.25
S3_USD_POR_GB_MES = 0.023  # s3 standard, primeros 50 tb
S3_USD_POR_MIL_PUT = 0.005
EC2_T3_MEDIUM_USD_POR_HORA = 0.0416  # linux, bajo demanda
CLB_USD_POR_HORA = 0.025
CLB_USD_POR_GB = 0.008
EBS_GP3_USD_POR_GB_MES = 0.08

HORAS_MES = 730
SEGUNDOS_MES = HORAS_MES * 3600

# ---------------------------------------------------------------------------
# supuestos de uso derivados del contrato (docs/contrato.md, secciones 6 y 7)
# ---------------------------------------------------------------------------
KITS_POR_FOG = 3
# escrituras de la lambda ingest por lote (cloud/lambdas/ingest/handler.py):
# put condicional en lotes, 1 punto en series y 1 update en estado_kits por
# kit, el item _ULTIMO_LOTE y el update final que marca el lote como procesado.
# cada alerta emitida agrega 2 escrituras mas (marca en estado_kits e item en
# series); no se cuentan porque la nube emite como mucho una por kit y tipo
# cada 10 minutos. contrastar con ConsumedWriteCapacityUnits medido en e4.
ESCRITURAS_POR_LOTE = 1 + 2 * KITS_POR_FOG + 1 + 1
# por consulta del frontend a /estado: los 3 kits y el item _ULTIMO_LOTE
LECTURAS_POR_CONSULTA = KITS_POR_FOG + 1
# tamano aproximado del json de un lote de 3 kits y de sus items en dynamodb
BYTES_LOTE_S3 = 700
BYTES_LOTE_DYNAMODB = 1700

COLUMNAS_CSV = [
    "fogs",
    "intervalo_s",
    "lotes_mes",
    "lambda_usd",
    "api_gateway_usd",
    "dynamodb_usd",
    "s3_usd",
    "serverless_usd",
    "ec2_usd",
    "clb_usd",
    "ebs_usd",
    "k3s_usd",
    "mas_barato",
    "equilibrio_fogs",
]
COLUMNAS_TABLA = ["fogs", "lotes_mes", "serverless_usd", "k3s_usd", "mas_barato"]
SERVERLESS = "serverless"
K3S = "k3s"
SALIDA_POR_DEFECTO = DIR_RESULTADOS / "e6_costo.csv"
CSV_E4_POR_DEFECTO = DIR_RESULTADOS / "e4_simulador.csv"


@dataclass(frozen=True)
class Supuestos:
    """supuestos ajustables del modelo de costo.

    parametros:
        duracion_ingest_ms: duracion media facturada de la lambda de ingesta.
        duracion_estado_ms: duracion media facturada de la lambda de estado.
        memoria_mb: memoria configurada de las lambdas.
        consultas_frontend_mes: peticiones get del frontend por mes.
        nodos: instancias t3.medium del cluster k3s.
        ebs_gb_por_nodo: tamano del disco gp3 de cada nodo.

    que hace:
        agrupa los valores que dependen del despliegue y no de la lista de precios.

    retorna:
        un registro inmutable.
    """

    duracion_ingest_ms: float = 120.0
    duracion_estado_ms: float = 60.0
    memoria_mb: int = 256
    # un tablero abierto todo el mes consultando cada 10 segundos
    consultas_frontend_mes: int = SEGUNDOS_MES // 10
    nodos: int = 3
    ebs_gb_por_nodo: int = 20


@dataclass(frozen=True)
class Equilibrio:
    """resultado de comparar las dos rectas de costo.

    parametros:
        fogs: cantidad de fogs en la que los costos se igualan, o None si las
            rectas no se cruzan con una cantidad positiva de fogs.
        barato_al_inicio: arquitectura mas barata con pocos fogs (antes del
            cruce, o en todo el rango si no hay cruce).

    que hace:
        distingue los casos sin cruce: serverless siempre mas barato o k3s
        siempre mas barato.

    retorna:
        un registro inmutable.
    """

    fogs: float | None
    barato_al_inicio: str

    @property
    def barato_al_final(self) -> str:
        """indica la arquitectura mas barata con muchos fogs.

        parametros:
            ninguno.

        que hace:
            si hay cruce devuelve la otra arquitectura; si no, la misma del inicio.

        retorna:
            serverless o k3s.
        """
        if self.fogs is None:
            return self.barato_al_inicio
        return K3S if self.barato_al_inicio == SERVERLESS else SERVERLESS


def lotes_por_mes(fogs: int, intervalo_s: float) -> float:
    """calcula cuantos lotes llegan a la nube en un mes.

    parametros:
        fogs: cantidad de nodos fog activos.
        intervalo_s: segundos entre lotes de un mismo fog.

    que hace:
        multiplica los fogs por los lotes que cada uno envia en 730 horas.

    retorna:
        lotes por mes.
    """
    return fogs * SEGUNDOS_MES / intervalo_s


def costo_serverless(lotes_mes: float, supuestos: Supuestos) -> dict[str, float]:
    """estima el costo mensual de la arquitectura serverless.

    parametros:
        lotes_mes: lotes recibidos por mes en POST /lotes.
        supuestos: duraciones, memoria y consultas del frontend.

    que hace:
        suma requests y gb-segundo de lambda, requests de api gateway,
        escrituras, lecturas y almacenamiento de dynamodb, y put y
        almacenamiento de s3, para los lotes y las consultas del frontend.

    retorna:
        diccionario con el costo en usd por servicio y el total.
    """
    consultas = supuestos.consultas_frontend_mes
    requests = lotes_mes + consultas
    gb = supuestos.memoria_mb / 1024
    segundos = (
        lotes_mes * supuestos.duracion_ingest_ms + consultas * supuestos.duracion_estado_ms
    ) / 1000
    costo_lambda = (
        requests / 1e6 * LAMBDA_USD_POR_MILLON_REQUESTS + segundos * gb * LAMBDA_USD_POR_GB_SEGUNDO
    )
    api_gateway = requests / 1e6 * APIGW_HTTP_USD_POR_MILLON
    dynamodb = (
        lotes_mes * ESCRITURAS_POR_LOTE / 1e6 * DYNAMODB_USD_POR_MILLON_ESCRITURAS
        + consultas * LECTURAS_POR_CONSULTA / 1e6 * DYNAMODB_USD_POR_MILLON_LECTURAS
        + lotes_mes * BYTES_LOTE_DYNAMODB / 1e9 * DYNAMODB_USD_POR_GB_MES
    )
    s3 = lotes_mes / 1000 * S3_USD_POR_MIL_PUT + lotes_mes * BYTES_LOTE_S3 / 1e9 * S3_USD_POR_GB_MES
    return {
        "lambda_usd": costo_lambda,
        "api_gateway_usd": api_gateway,
        "dynamodb_usd": dynamodb,
        "s3_usd": s3,
        "serverless_usd": costo_lambda + api_gateway + dynamodb + s3,
    }


def costo_k3s(lotes_mes: float, supuestos: Supuestos) -> dict[str, float]:
    """estima el costo mensual del cluster k3s en ec2.

    parametros:
        lotes_mes: lotes recibidos por mes, para el trafico del balanceador.
        supuestos: cantidad de nodos y tamano de disco.

    que hace:
        suma las instancias t3.medium encendidas todo el mes, el classic load
        balancer (hora y gb procesado) y los discos ebs gp3.

    retorna:
        diccionario con el costo en usd por componente y el total.
    """
    ec2 = supuestos.nodos * EC2_T3_MEDIUM_USD_POR_HORA * HORAS_MES
    clb = CLB_USD_POR_HORA * HORAS_MES + lotes_mes * BYTES_LOTE_S3 / 1e9 * CLB_USD_POR_GB
    ebs = supuestos.nodos * supuestos.ebs_gb_por_nodo * EBS_GP3_USD_POR_GB_MES
    return {"ec2_usd": ec2, "clb_usd": clb, "ebs_usd": ebs, "k3s_usd": ec2 + clb + ebs}


def punto_equilibrio(intervalo_s: float, supuestos: Supuestos) -> Equilibrio:
    """calcula con cuantos fogs el costo serverless iguala al de k3s.

    parametros:
        intervalo_s: segundos entre lotes de un mismo fog.
        supuestos: supuestos del modelo de costo.

    que hace:
        los dos costos son lineales en la cantidad de fogs; evalua cada uno con
        0 y con 1 fog para obtener su parte fija y su pendiente y despeja el
        cruce. si el cruce no cae en una cantidad positiva de fogs, la
        arquitectura con menor costo fijo (o menor pendiente si empatan) es la
        mas barata en todo el rango.

    retorna:
        el equilibrio: fogs del cruce (o None) y quien es mas barato al inicio.
    """
    por_fog = lotes_por_mes(1, intervalo_s)
    fijo_s = costo_serverless(0, supuestos)["serverless_usd"]
    fijo_k = costo_k3s(0, supuestos)["k3s_usd"]
    pendiente_s = costo_serverless(por_fog, supuestos)["serverless_usd"] - fijo_s
    pendiente_k = costo_k3s(por_fog, supuestos)["k3s_usd"] - fijo_k
    if fijo_s != fijo_k:
        barato_al_inicio = SERVERLESS if fijo_s < fijo_k else K3S
    else:
        barato_al_inicio = SERVERLESS if pendiente_s <= pendiente_k else K3S
    if pendiente_s == pendiente_k:
        return Equilibrio(None, barato_al_inicio)
    cruce = (fijo_k - fijo_s) / (pendiente_s - pendiente_k)
    return Equilibrio(cruce if cruce > 0 else None, barato_al_inicio)


def comparar(fogs: int, intervalo_s: float, supuestos: Supuestos) -> dict[str, object]:
    """arma la fila de comparacion de un nivel de fogs.

    parametros:
        fogs: cantidad de nodos fog.
        intervalo_s: segundos entre lotes de un mismo fog.
        supuestos: supuestos del modelo de costo.

    que hace:
        calcula los dos costos, indica cual es mas barato y agrega el punto de
        equilibrio para ese intervalo.

    retorna:
        diccionario con las columnas del csv, con los usd a 2 decimales.
    """
    lotes = lotes_por_mes(fogs, intervalo_s)
    serverless = costo_serverless(lotes, supuestos)
    k3s = costo_k3s(lotes, supuestos)
    equilibrio = punto_equilibrio(intervalo_s, supuestos)
    usd = {clave: round(valor, 2) for clave, valor in {**serverless, **k3s}.items()}
    return {
        "fogs": fogs,
        "intervalo_s": round(intervalo_s, 2),
        "lotes_mes": round(lotes),
        **usd,
        "mas_barato": SERVERLESS if serverless["serverless_usd"] <= k3s["k3s_usd"] else K3S,
        "equilibrio_fogs": "" if equilibrio.fogs is None else round(equilibrio.fogs, 1),
    }


def niveles_desde_csv(ruta: Path) -> tuple[list[int], float | None]:
    """obtiene de un csv del simulador los niveles y el intervalo entre lotes.

    parametros:
        ruta: csv de e4 con las columnas timestamp, nivel y fog.

    que hace:
        lista los niveles ejecutados y estima el intervalo como la mediana de
        la separacion entre envios consecutivos de un mismo fog.

    retorna:
        tupla (niveles ordenados, intervalo en segundos o None si ningun fog
        envio mas de un lote).
    """
    envios: dict[tuple[str, str], list[datetime]] = {}
    for fila in leer_csv(ruta):
        instante = datetime.fromisoformat(fila["timestamp"])
        envios.setdefault((fila["nivel"], fila["fog"]), []).append(instante)
    separaciones = [
        (posterior - anterior).total_seconds()
        for instantes in envios.values()
        for anterior, posterior in zip(sorted(instantes), sorted(instantes)[1:], strict=False)
    ]
    niveles = sorted({int(nivel) for nivel, _ in envios})
    return niveles, (statistics.median(separaciones) if separaciones else None)


def crear_parser() -> argparse.ArgumentParser:
    """define los argumentos de linea de comandos.

    parametros:
        ninguno.

    que hace:
        registra el origen de los niveles (csv de e4 o --fogs), el intervalo y
        los supuestos ajustables.

    retorna:
        el parser configurado.
    """
    base = Supuestos()
    parser = argparse.ArgumentParser(description="costo serverless frente a k3s en ec2 (e6)")
    parser.add_argument("--csv", type=Path, default=CSV_E4_POR_DEFECTO, help="csv de e4")
    parser.add_argument("--fogs", type=int, nargs="+", help="niveles de fogs (ignora --csv)")
    parser.add_argument("--intervalo", type=float, help="segundos entre lotes por fog")
    parser.add_argument("--duracion-ingest-ms", type=float, default=base.duracion_ingest_ms)
    parser.add_argument("--duracion-estado-ms", type=float, default=base.duracion_estado_ms)
    parser.add_argument("--memoria-mb", type=int, default=base.memoria_mb)
    parser.add_argument("--consultas-frontend-mes", type=int, default=base.consultas_frontend_mes)
    parser.add_argument("--salida", type=Path, default=SALIDA_POR_DEFECTO, help="csv de salida")
    return parser


def resolver_niveles(args: argparse.Namespace) -> tuple[list[int], float]:
    """decide los niveles de fogs y el intervalo a usar.

    parametros:
        args: argumentos ya interpretados.

    que hace:
        usa --fogs si se indico; si no, lee el csv de e4. el intervalo sale de
        --intervalo, luego del csv y por ultimo vale 60 segundos.

    retorna:
        tupla (niveles, intervalo en segundos); lanza SystemExit si no hay niveles.
    """
    niveles: list[int] = args.fogs or []
    observado: float | None = None
    if not niveles and args.csv.exists():
        niveles, observado = niveles_desde_csv(args.csv)
    if not niveles:
        raise SystemExit(f"no existe {args.csv}; indica --fogs o corre antes el simulador")
    return niveles, args.intervalo or observado or 60.0


def main(argumentos: list[str] | None = None) -> int:
    """punto de entrada del script.

    parametros:
        argumentos: lista de argumentos; si es None se usa la linea de comandos.

    que hace:
        calcula la comparacion por nivel, guarda el csv y muestra la tabla y el
        punto de equilibrio.

    retorna:
        0 si termino bien. efecto secundario: escribe el csv de --salida.
    """
    args = crear_parser().parse_args(argumentos)
    supuestos = Supuestos(
        duracion_ingest_ms=args.duracion_ingest_ms,
        duracion_estado_ms=args.duracion_estado_ms,
        memoria_mb=args.memoria_mb,
        consultas_frontend_mes=args.consultas_frontend_mes,
    )
    niveles, intervalo = resolver_niveles(args)
    filas = [comparar(fogs, intervalo, supuestos) for fogs in niveles]
    escribir_csv(args.salida, COLUMNAS_CSV, filas)
    print(f"intervalo entre lotes: {intervalo:g} s  (precios us-east-1 sin verificar en linea)")
    imprimir_tabla(COLUMNAS_TABLA, filas)
    imprimir_equilibrio(punto_equilibrio(intervalo, supuestos))
    print(f"csv guardado en {args.salida}")
    return 0


def imprimir_equilibrio(equilibrio: Equilibrio) -> None:
    """muestra el punto de equilibrio en consola.

    parametros:
        equilibrio: resultado de punto_equilibrio.

    que hace:
        explica desde cuantos fogs cambia la arquitectura mas barata, o cual
        lo es en todo el rango si los costos no se cruzan.

    retorna:
        nada. efecto secundario: escribe en la salida estandar.
    """
    if equilibrio.fogs is None:
        print(f"punto de equilibrio: no hay; {equilibrio.barato_al_inicio} es mas barato siempre")
        return
    print(
        f"punto de equilibrio: {equilibrio.fogs:.0f} fogs; por debajo conviene "
        f"{equilibrio.barato_al_inicio}, por encima {equilibrio.barato_al_final} "
        "(el costo de k3s supone que 3 nodos t3.medium soportan esa carga)"
    )


if __name__ == "__main__":
    raise SystemExit(main())
