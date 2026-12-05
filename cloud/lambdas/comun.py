"""utilidades compartidas por las lambdas de andesgrow.

que hace:
    reune lo que usan ingest, estado y reporte: respuestas json de http api,
    conversion entre float y decimal para dynamodb, marcas de tiempo, acceso
    perezoso a tablas y clientes de aws, paginacion y enrutado por routeKey.
    terraform copia este archivo dentro del zip de cada lambda.
"""

from __future__ import annotations

import base64
import hmac
import json
import logging
import os
import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from functools import cache
from typing import Any

import boto3
from botocore.config import Config

Evento = dict[str, Any]
Respuesta = dict[str, Any]
Manejador = Callable[[Evento], Respuesta]

PATRON_KIT = re.compile(r"^KIT_[0-9]{3}$")
ZONA_LIMA = timezone(timedelta(hours=-5))
DIAS_TTL = 30
HORAS_POR_DEFECTO = 24
HORAS_MAXIMAS = 168
PK_ALERTAS = "ALERTAS"
ITEM_ULTIMO_LOTE = "_ULTIMO_LOTE"
PROMEDIOS = ("hum20_prom", "hum40_prom", "tension20_prom", "temp_prom")
# frase del log de un fallo inesperado; el filtro de metricas de terraform
# (modulo monitoring) la busca tal cual para alimentar la alarma
MARCA_FALLO = "fallo inesperado"

registro = logging.getLogger("andesgrow")
registro.setLevel(logging.INFO)


class ErrorSolicitud(Exception):
    """error de una solicitud http que se traduce a una respuesta del contrato.

    parametros:
        codigo: codigo http a devolver (400, 401 o 404).
        mensaje: texto en minusculas que viaja en el campo error.

    que hace:
        permite cortar el flujo de un manejador desde cualquier funcion interna.

    retorna:
        nada; la excepcion la atrapa atender y la convierte en respuesta.
    """

    def __init__(self, codigo: int, mensaje: str) -> None:
        """guarda el codigo y el mensaje del error.

        parametros:
            codigo: codigo http a devolver.
            mensaje: texto del campo error.

        que hace:
            inicializa la excepcion con el mensaje y conserva ambos datos.

        retorna:
            nada.
        """
        super().__init__(mensaje)
        self.codigo = codigo
        self.mensaje = mensaje


def ahora() -> datetime:
    """devuelve el instante actual del servidor.

    parametros:
        ninguno.

    que hace:
        lee el reloj en utc; los tests lo reemplazan para controlar el tiempo.

    retorna:
        datetime con zona utc.
    """
    return datetime.now(UTC)


def iso_utc(instante: datetime, milisegundos: bool = False) -> str:
    """formatea un instante como iso 8601 en utc con sufijo z.

    parametros:
        instante: datetime con zona horaria.
        milisegundos: si es verdadero incluye milisegundos.

    que hace:
        convierte a utc y arma el texto con segundos o milisegundos.

    retorna:
        texto como 2026-12-01T15:16:02Z o 2026-12-01T15:16:02.123Z.
    """
    precision = "milliseconds" if milisegundos else "seconds"
    texto = instante.astimezone(UTC).replace(tzinfo=None).isoformat(timespec=precision)
    return f"{texto}Z"


def desde_iso_utc(texto: str) -> datetime:
    """convierte un texto iso con sufijo z en datetime utc.

    parametros:
        texto: marca de tiempo generada por iso_utc.

    que hace:
        quita el sufijo z, interpreta la fecha y le asigna la zona utc.

    retorna:
        datetime con zona utc.
    """
    return datetime.fromisoformat(texto.removesuffix("Z")).replace(tzinfo=UTC)


def fecha_lima(instante: datetime) -> str:
    """devuelve la fecha local de lima de un instante.

    parametros:
        instante: datetime con zona horaria.

    que hace:
        pasa el instante a la hora de lima (utc-5, sin horario de verano).

    retorna:
        fecha en formato yyyy-mm-dd.
    """
    return instante.astimezone(ZONA_LIMA).date().isoformat()


def ttl_desde(instante: datetime) -> int:
    """calcula el vencimiento de un item de la tabla series.

    parametros:
        instante: momento en que se escribe el item.

    que hace:
        suma los dias de retencion al instante.

    retorna:
        segundos de epoca unix para el atributo ttl.
    """
    return int((instante + timedelta(days=DIAS_TTL)).timestamp())


def a_decimal(valor: Any) -> Any:
    """convierte los float de una estructura a decimal para dynamodb.

    parametros:
        valor: dato json (dict, lista, numero, texto, booleano o none).

    que hace:
        recorre la estructura y reemplaza cada float por su decimal exacto.

    retorna:
        la misma estructura sin ningun float.
    """
    if isinstance(valor, float):
        return Decimal(str(valor))
    if isinstance(valor, dict):
        return {clave: a_decimal(dato) for clave, dato in valor.items()}
    if isinstance(valor, list):
        return [a_decimal(dato) for dato in valor]
    return valor


def desde_decimal(valor: Any) -> Any:
    """convierte los decimal leidos de dynamodb a numeros de json.

    parametros:
        valor: dato leido de dynamodb.

    que hace:
        recorre la estructura; un decimal entero pasa a int y el resto a float.

    retorna:
        la misma estructura lista para json.dumps.
    """
    if isinstance(valor, Decimal):
        return int(valor) if valor == valor.to_integral_value() else float(valor)
    if isinstance(valor, dict):
        return {clave: desde_decimal(dato) for clave, dato in valor.items()}
    if isinstance(valor, list):
        return [desde_decimal(dato) for dato in valor]
    return valor


def respuesta(codigo: int, cuerpo: dict[str, Any]) -> Respuesta:
    """arma una respuesta de http api con cuerpo json.

    parametros:
        codigo: codigo http.
        cuerpo: contenido a serializar; puede traer decimal.

    que hace:
        convierte los decimal y serializa el cuerpo.

    retorna:
        dict con statusCode, headers y body como exige el payload v2.
    """
    return {
        "statusCode": codigo,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(desde_decimal(cuerpo), ensure_ascii=False),
    }


def texto_cuerpo(evento: Evento) -> str:
    """extrae el cuerpo crudo de un evento de http api.

    parametros:
        evento: evento con payload v2.

    que hace:
        decodifica base64 si api gateway lo marco asi.

    retorna:
        el cuerpo como texto; vacio si no hay cuerpo.
        lanza ErrorSolicitud 400 si no se puede decodificar.
    """
    cuerpo = evento.get("body") or ""
    if not evento.get("isBase64Encoded"):
        return cuerpo
    try:
        return base64.b64decode(cuerpo).decode("utf-8")
    except ValueError as error:
        raise ErrorSolicitud(400, "el cuerpo no se puede decodificar") from error


def leer_json(evento: Evento) -> dict[str, Any]:
    """interpreta el cuerpo de la solicitud como objeto json.

    parametros:
        evento: evento con payload v2.

    que hace:
        parsea el cuerpo y exige que sea un objeto.

    retorna:
        dict con el contenido; lanza ErrorSolicitud 400 si no es json valido.
    """
    try:
        datos = json.loads(texto_cuerpo(evento))
    except ValueError as error:
        raise ErrorSolicitud(400, "el cuerpo no es json valido") from error
    if not isinstance(datos, dict):
        raise ErrorSolicitud(400, "el cuerpo debe ser un objeto json")
    return datos


def verificar_clave(evento: Evento, variable: str) -> None:
    """comprueba el header x-api-key contra una clave guardada en el entorno.

    parametros:
        evento: evento con payload v2.
        variable: nombre de la variable de entorno con la clave esperada
            (API_KEY para el fog, ADMIN_KEY para las rutas de administracion).

    que hace:
        compara en tiempo constante la clave recibida con la esperada; si la
        variable esta vacia rechaza todo.

    retorna:
        nada; lanza ErrorSolicitud 401 si la clave falta o no coincide.
    """
    esperada = os.environ.get(variable, "")
    cabeceras = {clave.lower(): valor for clave, valor in (evento.get("headers") or {}).items()}
    recibida = cabeceras.get("x-api-key", "")
    if not esperada or not hmac.compare_digest(recibida.encode(), esperada.encode()):
        raise ErrorSolicitud(401, "api key ausente o incorrecta")


def horas_solicitadas(evento: Evento) -> int:
    """lee el parametro horas de la consulta.

    parametros:
        evento: evento con payload v2.

    que hace:
        usa 24 si no viene y valida que sea un entero entre 1 y 168.

    retorna:
        cantidad de horas; lanza ErrorSolicitud 400 si es invalido.
    """
    texto = (evento.get("queryStringParameters") or {}).get("horas")
    if texto is None:
        return HORAS_POR_DEFECTO
    if not texto.isdecimal() or not 1 <= int(texto) <= HORAS_MAXIMAS:
        raise ErrorSolicitud(400, f"horas debe ser un entero entre 1 y {HORAS_MAXIMAS}")
    return int(texto)


def kit_de_ruta(evento: Evento) -> str:
    """obtiene y valida el id_kit de la ruta.

    parametros:
        evento: evento con payload v2 y pathParameters.

    que hace:
        exige el formato del contrato para no exponer claves internas de las tablas.

    retorna:
        el id_kit; lanza ErrorSolicitud 404 si no tiene formato de kit.
    """
    id_kit = (evento.get("pathParameters") or {}).get("id_kit", "")
    if not PATRON_KIT.fullmatch(id_kit):
        raise ErrorSolicitud(404, "kit no encontrado")
    return id_kit


@cache
def cliente(servicio: str) -> Any:
    """devuelve un cliente de boto3 reutilizable entre invocaciones.

    parametros:
        servicio: nombre del servicio (s3 o sns).

    que hace:
        crea el cliente la primera vez y lo deja en cache; usa firma v4, que es
        la que exigen las url prefirmadas de objetos versionados en s3.

    retorna:
        cliente de boto3.
    """
    configuracion = Config(signature_version="s3v4") if servicio == "s3" else None
    return boto3.client(servicio, config=configuracion)


@cache
def tabla(variable: str) -> Any:
    """devuelve una tabla de dynamodb a partir de una variable de entorno.

    parametros:
        variable: nombre de la variable que guarda el nombre de la tabla.

    que hace:
        crea el recurso la primera vez y lo deja en cache.

    retorna:
        objeto table de boto3.
    """
    return boto3.resource("dynamodb").Table(os.environ[variable])


def limpiar_cache() -> None:
    """olvida los clientes y tablas en cache.

    parametros:
        ninguno.

    que hace:
        vacia las caches; lo usan los tests al cambiar de entorno simulado.

    retorna:
        nada.
    """
    cliente.cache_clear()
    tabla.cache_clear()


def consultar_todo(tabla_dynamo: Any, **argumentos: Any) -> list[dict[str, Any]]:
    """ejecuta un query de dynamodb siguiendo todas las paginas.

    parametros:
        tabla_dynamo: objeto table de boto3.
        argumentos: parametros del query (condicion de clave, orden, etc.).

    que hace:
        repite el query con ExclusiveStartKey hasta agotar LastEvaluatedKey.

    retorna:
        lista con todos los items.
    """
    return _paginar(tabla_dynamo.query, argumentos)


def escanear_todo(tabla_dynamo: Any, **argumentos: Any) -> list[dict[str, Any]]:
    """ejecuta un scan de dynamodb siguiendo todas las paginas.

    parametros:
        tabla_dynamo: objeto table de boto3.
        argumentos: parametros del scan.

    que hace:
        repite el scan con ExclusiveStartKey hasta agotar LastEvaluatedKey.

    retorna:
        lista con todos los items.
    """
    return _paginar(tabla_dynamo.scan, argumentos)


def _paginar(operacion: Callable[..., dict[str, Any]], argumentos: dict[str, Any]) -> list[dict[str, Any]]:
    """recorre las paginas de un query o scan.

    parametros:
        operacion: metodo query o scan de la tabla.
        argumentos: parametros de la operacion.

    que hace:
        acumula los items de cada pagina hasta que no haya mas.

    retorna:
        lista con todos los items.
    """
    items: list[dict[str, Any]] = []
    pagina = operacion(**argumentos)
    items.extend(pagina.get("Items", []))
    while "LastEvaluatedKey" in pagina:
        pagina = operacion(**argumentos, ExclusiveStartKey=pagina["LastEvaluatedKey"])
        items.extend(pagina.get("Items", []))
    return items


def procesar_registros_sqs(evento: Evento, procesar: Callable[[dict[str, Any]], None]) -> dict[str, Any]:
    """aplica una funcion a cada mensaje de un lote de sqs y reporta los que fallan.

    parametros:
        evento: evento de sqs con la lista Records.
        procesar: funcion que recibe el cuerpo json (ya como dict) de un mensaje y
            lanza una excepcion si no pudo procesarlo.

    que hace:
        procesa los mensajes uno por uno; un mensaje con fallo no detiene a los
        demas. con ReportBatchItemFailures solo los fallidos vuelven a la cola y,
        tras maxReceiveCount intentos, pasan a la cola de mensajes fallidos.
        los fallos se registran con MARCA_FALLO para la alarma de terraform.

    retorna:
        respuesta de lambda con batchItemFailures (vacia si todo salio bien).
    """
    fallidos: list[dict[str, str]] = []
    for registro_sqs in evento.get("Records", []):
        try:
            procesar(json.loads(registro_sqs["body"]))
        except Exception:
            registro.exception("%s al procesar el mensaje %s", MARCA_FALLO, registro_sqs.get("messageId"))
            fallidos.append({"itemIdentifier": registro_sqs["messageId"]})
    return {"batchItemFailures": fallidos}


def atender(
    evento: Evento,
    rutas: dict[str, Manejador],
    previo: Callable[[Evento], None] | None = None,
) -> Respuesta:
    """enruta un evento de http api al manejador de su routeKey.

    parametros:
        evento: evento con payload v2.
        rutas: mapa de routeKey (por ejemplo "GET /estado") a manejador.
        previo: verificacion opcional que corre antes del manejador.

    que hace:
        busca la ruta, ejecuta la verificacion y el manejador, y traduce las
        excepciones a los errores del contrato.

    retorna:
        respuesta http; 404 si la ruta no existe y 500 ante un fallo inesperado.
        efecto secundario: registra en cloudwatch los fallos inesperados con la
        frase MARCA_FALLO. como la excepcion no se propaga, lambda cuenta la
        invocacion como exitosa y la alarma se alimenta de ese registro.
    """
    manejador = rutas.get(evento.get("routeKey", ""))
    try:
        if manejador is None:
            raise ErrorSolicitud(404, "ruta no encontrada")
        if previo is not None:
            previo(evento)
        return manejador(evento)
    except ErrorSolicitud as error:
        return respuesta(error.codigo, {"error": error.mensaje})
    except Exception:
        registro.exception("%s en %s", MARCA_FALLO, evento.get("routeKey"))
        return respuesta(500, {"error": "error interno del servidor"})
