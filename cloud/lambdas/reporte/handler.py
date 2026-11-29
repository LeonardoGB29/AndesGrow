"""lambda reporte de andesgrow.

que hace:
    la invoca eventbridge cada hora. resume las ultimas 24 horas de cada kit
    (promedios, minutos de riego recomendados y tiempo offline estimado), guarda
    el resumen en s3 como reportes/{YYYY-MM-DD}.json y envia un correo por sns
    una sola vez al dia, a partir de la hora local configurada.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

import comun

HORAS_REPORTE = 24
ITEM_ULTIMO_REPORTE = "_ULTIMO_REPORTE"
HORA_RESUMEN_POR_DEFECTO = 7
PROMEDIOS = ("hum20_prom", "hum40_prom", "tension20_prom", "temp_prom")

Punto = dict[str, Any]


def promedio(puntos: list[Punto], campo: str) -> float | None:
    """promedia un campo de los puntos de un kit.

    parametros:
        puntos: puntos de la serie del kit.
        campo: nombre de la medida.

    que hace:
        ignora los puntos sin medida (kit caido) y redondea a 2 decimales.

    retorna:
        el promedio, o none si ningun punto tiene la medida.
    """
    valores = [punto[campo] for punto in puntos if punto.get(campo) is not None]
    return round(sum(valores) / len(valores), 2) if valores else None


def minutos_recomendados(puntos: list[Punto]) -> int:
    """estima los minutos de riego recomendados en el periodo.

    parametros:
        puntos: puntos de la serie del kit en orden ascendente.

    que hace:
        agrupa los puntos consecutivos con accion regar en episodios y suma el
        maximo de minutos de cada episodio, porque dentro de un episodio cada
        lote repite la misma recomendacion.

    retorna:
        minutos de riego recomendados en total.
    """
    total = 0
    maximo_episodio = 0
    for punto in puntos:
        if punto.get("accion") == "regar":
            maximo_episodio = max(maximo_episodio, punto.get("minutos", 0))
            continue
        total += maximo_episodio
        maximo_episodio = 0
    return total + maximo_episodio


def minutos_offline(puntos: list[Punto]) -> float:
    """estima el tiempo que el kit estuvo fuera de linea.

    parametros:
        puntos: puntos de la serie del kit.

    que hace:
        suma la ventana de cada lote en que el kit llego con online en falso.

    retorna:
        minutos offline estimados, con un decimal.
    """
    segundos = sum(punto.get("ventana_s", 0) for punto in puntos if not punto.get("online", True))
    return round(segundos / 60, 1)


def resumir_kit(id_kit: str, puntos: list[Punto]) -> dict[str, Any]:
    """arma el resumen de 24 horas de un kit.

    parametros:
        id_kit: identificador del kit.
        puntos: puntos de la serie del kit en orden ascendente.

    que hace:
        calcula promedios, minutos de riego, tiempo offline y el ultimo estado.

    retorna:
        dict con el resumen del kit.
    """
    resumen: dict[str, Any] = {"id_kit": id_kit, "lotes": len(puntos)}
    resumen.update({campo: promedio(puntos, campo) for campo in PROMEDIOS})
    resumen["minutos_riego_recomendados"] = minutos_recomendados(puntos)
    resumen["minutos_offline_estimados"] = minutos_offline(puntos)
    resumen["ultimo_estado_hidrico"] = puntos[-1].get("estado_hidrico") if puntos else None
    return resumen


def ids_de_kits() -> list[str]:
    """lista los kits conocidos por la nube.

    parametros:
        ninguno.

    que hace:
        recorre estado_kits completo y descarta los items internos.

    retorna:
        lista ordenada de id_kit.
    """
    items = comun.escanear_todo(comun.tabla("TABLA_ESTADO"), ProjectionExpression="id_kit")
    return sorted(item["id_kit"] for item in items if not item["id_kit"].startswith("_"))


def puntos_de_kit(id_kit: str, desde: datetime) -> list[Punto]:
    """lee la serie de un kit desde un instante.

    parametros:
        id_kit: identificador del kit.
        desde: inicio de la ventana en utc.

    que hace:
        consulta la tabla series siguiendo todas las paginas.

    retorna:
        puntos en orden ascendente, con numeros de python.
    """
    condicion = Key("id_kit").eq(id_kit) & Key("ts").gte(comun.iso_utc(desde, milisegundos=True))
    items = comun.consultar_todo(comun.tabla("TABLA_SERIES"), KeyConditionExpression=condicion)
    return comun.desde_decimal(items)


def armar_reporte(instante: datetime) -> dict[str, Any]:
    """arma el reporte de las ultimas 24 horas.

    parametros:
        instante: momento de la ejecucion en utc.

    que hace:
        resume cada kit conocido con sus puntos de la ventana.

    retorna:
        dict con fecha (de lima), generado, horas y kits.
    """
    desde = instante - timedelta(hours=HORAS_REPORTE)
    return {
        "fecha": comun.fecha_lima(instante),
        "generado": comun.iso_utc(instante),
        "horas": HORAS_REPORTE,
        "kits": [resumir_kit(id_kit, puntos_de_kit(id_kit, desde)) for id_kit in ids_de_kits()],
    }


def guardar_reporte(reporte: dict[str, Any]) -> str:
    """guarda el reporte en s3.

    parametros:
        reporte: reporte armado.

    que hace:
        escribe reportes/{fecha}.json; cada ejecucion del dia lo reemplaza con
        la version mas reciente.

    retorna:
        la clave del objeto. efecto secundario: escribe en s3.
    """
    clave = f"reportes/{reporte['fecha']}.json"
    comun.cliente("s3").put_object(
        Bucket=os.environ["BUCKET_DATOS"],
        Key=clave,
        Body=json.dumps(reporte, ensure_ascii=False, indent=2).encode("utf-8"),
        ContentType="application/json",
    )
    return clave


def texto_resumen(reporte: dict[str, Any]) -> str:
    """redacta el correo del resumen diario.

    parametros:
        reporte: reporte armado.

    que hace:
        escribe una linea por kit con sus cifras principales.

    retorna:
        texto plano del mensaje.
    """
    lineas = [f"resumen de las ultimas {reporte['horas']} horas ({reporte['fecha']})", ""]
    for kit in reporte["kits"]:
        lineas.append(
            f"{kit['id_kit']}: humedad 20 cm {kit['hum20_prom']} %, tension {kit['tension20_prom']} cbar, "
            f"temperatura {kit['temp_prom']} c, riego recomendado {kit['minutos_riego_recomendados']} min, "
            f"offline {kit['minutos_offline_estimados']} min, estado {kit['ultimo_estado_hidrico']}"
        )
    if not reporte["kits"]:
        lineas.append("sin kits registrados")
    return "\n".join(lineas)


def reclamar_envio(fecha: str, instante: datetime) -> bool:
    """reserva el envio del resumen de una fecha.

    parametros:
        fecha: fecha local del reporte.
        instante: momento de la ejecucion en utc.

    que hace:
        escribe la marca _ULTIMO_REPORTE en estado_kits solo si aun no hay una
        marca de esa fecha o posterior (condicion atomica).

    retorna:
        verdadero si esta ejecucion debe enviar el resumen.
        efecto secundario: actualiza la marca persistida.
    """
    try:
        comun.tabla("TABLA_ESTADO").update_item(
            Key={"id_kit": ITEM_ULTIMO_REPORTE},
            UpdateExpression="SET #fecha = :fecha, enviado = :enviado",
            ConditionExpression="attribute_not_exists(#fecha) OR #fecha < :fecha",
            ExpressionAttributeNames={"#fecha": "fecha"},
            ExpressionAttributeValues={":fecha": fecha, ":enviado": comun.iso_utc(instante)},
        )
    except ClientError as error:
        if error.response["Error"]["Code"] == "ConditionalCheckFailedException":
            return False
        raise
    return True


def liberar_envio(fecha: str) -> None:
    """deshace la reserva de envio cuando sns falla.

    parametros:
        fecha: fecha local del reporte reservado.

    que hace:
        borra la marca si sigue siendo de esa fecha, para que la siguiente
        ejecucion vuelva a intentar el envio.

    retorna:
        nada. efecto secundario: borra la marca persistida.
    """
    comun.tabla("TABLA_ESTADO").delete_item(
        Key={"id_kit": ITEM_ULTIMO_REPORTE},
        ConditionExpression="#fecha = :fecha",
        ExpressionAttributeNames={"#fecha": "fecha"},
        ExpressionAttributeValues={":fecha": fecha},
    )


def enviar_resumen_diario(reporte: dict[str, Any], instante: datetime) -> bool:
    """envia el resumen por sns si aun no se envio hoy.

    parametros:
        reporte: reporte armado.
        instante: momento de la ejecucion en utc.

    que hace:
        espera a la hora local configurada (HORA_RESUMEN_LOCAL), reserva el
        envio del dia y publica el correo; si sns falla libera la reserva.

    retorna:
        verdadero si se envio el correo en esta ejecucion.
        efecto secundario: publica en sns y actualiza la marca persistida.
    """
    hora_envio = int(os.environ.get("HORA_RESUMEN_LOCAL", HORA_RESUMEN_POR_DEFECTO))
    if instante.astimezone(comun.ZONA_LIMA).hour < hora_envio:
        return False
    if not reclamar_envio(reporte["fecha"], instante):
        return False
    try:
        comun.cliente("sns").publish(
            TopicArn=os.environ["TOPIC_ALERTAS"],
            Subject=f"AndesGrow resumen diario {reporte['fecha']}",
            Message=texto_resumen(reporte),
        )
    except Exception:
        liberar_envio(reporte["fecha"])
        raise
    return True


def lambda_handler(evento: comun.Evento, contexto: object) -> dict[str, Any]:
    """punto de entrada de la lambda reporte.

    parametros:
        evento: evento programado de eventbridge (no se usa).
        contexto: contexto de ejecucion de lambda (no se usa).

    que hace:
        arma el reporte de 24 horas, lo guarda en s3 y envia el resumen diario
        si corresponde.

    retorna:
        dict con la fecha, la clave en s3, la cantidad de kits y si se envio el correo.
    """
    instante = comun.ahora()
    reporte = armar_reporte(instante)
    clave = guardar_reporte(reporte)
    enviado = enviar_resumen_diario(reporte, instante)
    return {"fecha": reporte["fecha"], "clave": clave, "kits": len(reporte["kits"]), "resumen_enviado": enviado}
