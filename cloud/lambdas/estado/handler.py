"""lambda estado de andesgrow.

que hace:
    atiende las rutas GET publicas que consume el frontend y el fog: ultimo
    estado de los kits, historial por kit, alertas emitidas y version vigente
    del modelo. solo lee de dynamodb y s3.
"""

from __future__ import annotations

import os
from datetime import timedelta
from typing import Any

from boto3.dynamodb.conditions import Key
from botocore.exceptions import ClientError

import comun

CAMPOS_KIT = (
    "id_kit",
    "fog_id",
    "lote_id",
    "accion",
    "minutos",
    "estado_hidrico",
    "online",
    "n_lecturas",
    "hum20_prom",
    "hum40_prom",
    "tension20_prom",
    "temp_prom",
    "ultima_lectura",
    "actualizado",
)
CAMPOS_PUNTO = (
    "ts",
    "hum20_prom",
    "hum40_prom",
    "tension20_prom",
    "temp_prom",
    "accion",
    "minutos",
    "estado_hidrico",
    "online",
)
CLAVE_MODELO = "modelos/riego_temporal_rf.pkl"
SEGUNDOS_URL = 900
CODIGOS_SIN_MODELO = {"404", "NoSuchKey", "NotFound"}


def forma_kit(item: dict[str, Any]) -> dict[str, Any]:
    """da al item de un kit la forma de la seccion 6.4 del contrato.

    parametros:
        item: item de la tabla estado_kits.

    que hace:
        conserva solo los campos publicos; los que faltan quedan en null y las
        marcas internas de alertas no se exponen.

    retorna:
        dict con los campos del estado de un kit.
    """
    return {campo: item.get(campo) for campo in CAMPOS_KIT}


def forma_punto(item: dict[str, Any]) -> dict[str, Any]:
    """da a un item de series la forma de la seccion 6.5 del contrato.

    parametros:
        item: item de la tabla series de un kit.

    que hace:
        conserva solo los campos publicos y expone ts con segundos; los
        milisegundos de la clave son un detalle interno para que dos lotes del
        mismo segundo no se pisen.

    retorna:
        dict con los campos de un punto del historial.
    """
    punto = {campo: item.get(campo) for campo in CAMPOS_PUNTO}
    punto["ts"] = comun.iso_utc(comun.desde_iso_utc(item["ts"]))
    return punto


def limite_desde(horas: int) -> str:
    """calcula la marca de tiempo mas antigua a incluir en una consulta.

    parametros:
        horas: tamano de la ventana hacia atras.

    que hace:
        resta las horas al instante actual y usa milisegundos, el mismo formato
        de la clave de orden de la tabla series.

    retorna:
        marca iso utc para comparar con la clave de orden.
    """
    return comun.iso_utc(comun.ahora() - timedelta(hours=horas), milisegundos=True)


def obtener_estado(evento: comun.Evento) -> comun.Respuesta:
    """atiende GET /estado.

    parametros:
        evento: evento con payload v2 (no se usa ningun parametro).

    que hace:
        recorre estado_kits completo, separa los items internos (los que
        empiezan con guion bajo) y ordena los kits por id_kit.

    retorna:
        200 con kits, ultimo_lote (o null) y servidor_ts.
    """
    items = comun.escanear_todo(comun.tabla("TABLA_ESTADO"))
    kits = sorted(
        # sin "actualizado" el item solo lo creo el notificador (marca de alerta) y
        # la proyeccion todavia no aplico el primer lote de ese kit
        (forma_kit(item) for item in items if not item["id_kit"].startswith("_") and "actualizado" in item),
        key=lambda kit: kit["id_kit"],
    )
    ultimo = next((item for item in items if item["id_kit"] == comun.ITEM_ULTIMO_LOTE), None)
    ultimo_lote = None
    if ultimo is not None:
        ultimo_lote = {campo: ultimo.get(campo) for campo in ("lote_id", "fog_id", "recibido")}
    cuerpo = {"kits": kits, "ultimo_lote": ultimo_lote, "servidor_ts": comun.iso_utc(comun.ahora())}
    return comun.respuesta(200, cuerpo)


def obtener_estado_kit(evento: comun.Evento) -> comun.Respuesta:
    """atiende GET /estado/{id_kit}.

    parametros:
        evento: evento con payload v2 y el id_kit en la ruta.

    que hace:
        lee el item del kit en estado_kits.

    retorna:
        200 con el objeto del kit; lanza ErrorSolicitud 404 si no existe.
    """
    id_kit = comun.kit_de_ruta(evento)
    item = comun.tabla("TABLA_ESTADO").get_item(Key={"id_kit": id_kit}).get("Item")
    if item is None or "actualizado" not in item:
        raise comun.ErrorSolicitud(404, "kit no encontrado")
    return comun.respuesta(200, forma_kit(item))


def obtener_historial(evento: comun.Evento) -> comun.Respuesta:
    """atiende GET /historial/{id_kit}?horas=24.

    parametros:
        evento: evento con payload v2, id_kit en la ruta y horas en la consulta.

    que hace:
        consulta la tabla series del kit desde hace n horas, en orden ascendente
        (el de la clave, con milisegundos) y siguiendo todas las paginas.

    retorna:
        200 con id_kit, horas y puntos; puntos vacio si el kit no tiene datos.
    """
    id_kit = comun.kit_de_ruta(evento)
    horas = comun.horas_solicitadas(evento)
    condicion = Key("id_kit").eq(id_kit) & Key("ts").gte(limite_desde(horas))
    items = comun.consultar_todo(comun.tabla("TABLA_SERIES"), KeyConditionExpression=condicion)
    puntos = [forma_punto(item) for item in items]
    return comun.respuesta(200, {"id_kit": id_kit, "horas": horas, "puntos": puntos})


def obtener_alertas(evento: comun.Evento) -> comun.Respuesta:
    """atiende GET /alertas?horas=24.

    parametros:
        evento: evento con payload v2 y horas en la consulta.

    que hace:
        consulta las alertas (pk ALERTAS) desde hace n horas, de la mas reciente
        a la mas antigua.

    retorna:
        200 con la lista alertas en la forma de la seccion 6.6 del contrato.
    """
    horas = comun.horas_solicitadas(evento)
    condicion = Key("id_kit").eq(comun.PK_ALERTAS) & Key("ts").gte(limite_desde(horas))
    items = comun.consultar_todo(comun.tabla("TABLA_SERIES"), KeyConditionExpression=condicion, ScanIndexForward=False)
    alertas = [
        {
            "id_kit": item["kit"],
            "ts": item["ts_alerta"],
            "tipo": item["tipo"],
            "estado_hidrico": item["estado_hidrico"],
            "mensaje": item["mensaje"],
        }
        for item in items
    ]
    return comun.respuesta(200, {"alertas": alertas})


def obtener_version_modelo(evento: comun.Evento) -> comun.Respuesta:
    """atiende GET /modelo/version.

    parametros:
        evento: evento con payload v2 (no se usa ningun parametro).

    que hace:
        consulta la version vigente del modelo con head_object y genera una url
        prefirmada de 15 minutos para esa version exacta.

    retorna:
        200 con version, url, tamano_bytes y actualizado; todos null si aun no
        hay modelo en el bucket.
    """
    s3 = comun.cliente("s3")
    bucket = os.environ["BUCKET_DATOS"]
    try:
        cabecera = s3.head_object(Bucket=bucket, Key=CLAVE_MODELO)
    except ClientError as error:
        if error.response["Error"]["Code"] not in CODIGOS_SIN_MODELO:
            raise
        return comun.respuesta(200, {"version": None, "url": None, "tamano_bytes": None, "actualizado": None})
    parametros = {"Bucket": bucket, "Key": CLAVE_MODELO}
    if cabecera.get("VersionId"):
        parametros["VersionId"] = cabecera["VersionId"]
    cuerpo = {
        # sin versionado no hay VersionId; el etag identifica igual el contenido
        "version": cabecera.get("VersionId") or cabecera["ETag"].strip('"'),
        "url": s3.generate_presigned_url("get_object", Params=parametros, ExpiresIn=SEGUNDOS_URL),
        "tamano_bytes": cabecera["ContentLength"],
        "actualizado": comun.iso_utc(cabecera["LastModified"]),
    }
    return comun.respuesta(200, cuerpo)


RUTAS: dict[str, comun.Manejador] = {
    "GET /estado": obtener_estado,
    "GET /estado/{id_kit}": obtener_estado_kit,
    "GET /historial/{id_kit}": obtener_historial,
    "GET /alertas": obtener_alertas,
    "GET /modelo/version": obtener_version_modelo,
}


def lambda_handler(evento: comun.Evento, contexto: object) -> comun.Respuesta:
    """punto de entrada de la lambda estado.

    parametros:
        evento: evento de api gateway http api (payload v2).
        contexto: contexto de ejecucion de lambda (no se usa).

    que hace:
        enruta por routeKey a la consulta correspondiente.

    retorna:
        respuesta http en json.
    """
    return comun.atender(evento, RUTAS)
