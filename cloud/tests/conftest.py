"""fixtures compartidas por las pruebas de las lambdas.

que hace:
    levanta con moto las tablas, el bucket y el tema que usan los handlers,
    fija las variables de entorno y ofrece un reloj controlable. ninguna prueba
    toca aws real.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import boto3
import pytest
from moto import mock_aws

import comun

REGION = "us-east-1"
API_KEY = "clave-de-prueba-0123456789"
ENTORNO = {
    "AWS_DEFAULT_REGION": REGION,
    "AWS_ACCESS_KEY_ID": "prueba",
    "AWS_SECRET_ACCESS_KEY": "prueba",
    "AWS_SESSION_TOKEN": "prueba",
    "TABLA_LOTES": "prueba-lotes",
    "TABLA_ESTADO": "prueba-estado-kits",
    "TABLA_SERIES": "prueba-series",
    "BUCKET_DATOS": "prueba-datos",
    "API_KEY": API_KEY,
    "CULTIVO": "palta",
    "ET0_MM_DIA": "5.2",
    "HORA_RESUMEN_LOCAL": "7",
}

FabricaEvento = Callable[..., dict[str, Any]]


@dataclass
class Reloj:
    """reloj falso que reemplaza a comun.ahora.

    parametros:
        instante: momento actual simulado, en utc.

    que hace:
        permite fijar y avanzar el tiempo que ven los handlers.

    retorna:
        nada; es un contenedor de estado para las pruebas.
    """

    instante: datetime

    def avanzar(self, **delta: float) -> None:
        """adelanta el reloj.

        parametros:
            delta: argumentos de timedelta (minutes, hours, seconds, etc.).

        que hace:
            suma el intervalo al instante simulado.

        retorna:
            nada.
        """
        self.instante += timedelta(**delta)


@dataclass
class Nube:
    """acceso directo a los recursos simulados.

    parametros:
        lotes: tabla dynamodb de lotes.
        estado: tabla dynamodb de estado de kits.
        series: tabla dynamodb de series.
        s3: cliente de s3.
        bucket: nombre del bucket de datos.
        sqs: cliente de sqs.
        cola_url: cola suscrita al tema de alertas.

    que hace:
        agrupa lo que las pruebas inspeccionan despues de invocar un handler.

    retorna:
        nada; es un contenedor de recursos para las pruebas.
    """

    lotes: Any
    estado: Any
    series: Any
    s3: Any
    bucket: str
    sqs: Any
    cola_url: str

    def correos(self) -> list[dict[str, Any]]:
        """lee los mensajes publicados en el tema de alertas.

        parametros:
            ninguno.

        que hace:
            vacia la cola suscrita al tema y decodifica cada notificacion.

        retorna:
            lista de notificaciones sns (con Subject y Message) aun no leidas.
        """
        notificaciones: list[dict[str, Any]] = []
        while True:
            lote = self.sqs.receive_message(QueueUrl=self.cola_url, MaxNumberOfMessages=10)
            mensajes = lote.get("Messages", [])
            if not mensajes:
                return notificaciones
            for mensaje in mensajes:
                notificaciones.append(json.loads(mensaje["Body"]))
                self.sqs.delete_message(QueueUrl=self.cola_url, ReceiptHandle=mensaje["ReceiptHandle"])

    def objetos(self, prefijo: str) -> list[str]:
        """lista las claves del bucket de datos bajo un prefijo.

        parametros:
            prefijo: prefijo de las claves.

        que hace:
            consulta s3 simulado.

        retorna:
            lista de claves.
        """
        respuesta = self.s3.list_objects_v2(Bucket=self.bucket, Prefix=prefijo)
        return [objeto["Key"] for objeto in respuesta.get("Contents", [])]


def _crear_tabla(dynamo: Any, nombre: str, claves: list[tuple[str, str]]) -> Any:
    """crea una tabla dynamodb on-demand en moto.

    parametros:
        dynamo: recurso dynamodb de boto3.
        nombre: nombre de la tabla.
        claves: pares (atributo, tipo de clave HASH o RANGE).

    que hace:
        declara las claves como texto y crea la tabla.

    retorna:
        objeto table.
    """
    return dynamo.create_table(
        TableName=nombre,
        KeySchema=[{"AttributeName": atributo, "KeyType": tipo} for atributo, tipo in claves],
        AttributeDefinitions=[{"AttributeName": atributo, "AttributeType": "S"} for atributo, _ in claves],
        BillingMode="PAY_PER_REQUEST",
    )


def _crear_tema_con_cola(monkeypatch: pytest.MonkeyPatch) -> tuple[Any, str]:
    """crea el tema de alertas y una cola que recibe lo publicado.

    parametros:
        monkeypatch: fixture de pytest para definir TOPIC_ALERTAS.

    que hace:
        crea tema y cola en moto, suscribe la cola y exporta el arn del tema.

    retorna:
        tupla (cliente sqs, url de la cola).
    """
    sns = boto3.client("sns")
    sqs = boto3.client("sqs")
    tema = sns.create_topic(Name="prueba-alertas")["TopicArn"]
    cola_url = sqs.create_queue(QueueName="prueba-correos")["QueueUrl"]
    cola_arn = sqs.get_queue_attributes(QueueUrl=cola_url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    sns.subscribe(TopicArn=tema, Protocol="sqs", Endpoint=cola_arn)
    monkeypatch.setenv("TOPIC_ALERTAS", tema)
    return sqs, cola_url


@pytest.fixture
def nube(monkeypatch: pytest.MonkeyPatch) -> Iterator[Nube]:
    """levanta la nube simulada para una prueba.

    parametros:
        monkeypatch: fixture de pytest para las variables de entorno.

    que hace:
        fija el entorno, activa moto y crea tablas, bucket versionado y tema.

    retorna:
        objeto nube con los recursos; al terminar apaga moto y limpia caches.
    """
    for variable, valor in ENTORNO.items():
        monkeypatch.setenv(variable, valor)
    with mock_aws():
        comun.limpiar_cache()
        dynamo = boto3.resource("dynamodb")
        s3 = boto3.client("s3")
        s3.create_bucket(Bucket=ENTORNO["BUCKET_DATOS"])
        s3.put_bucket_versioning(Bucket=ENTORNO["BUCKET_DATOS"], VersioningConfiguration={"Status": "Enabled"})
        sqs, cola_url = _crear_tema_con_cola(monkeypatch)
        yield Nube(
            lotes=_crear_tabla(dynamo, ENTORNO["TABLA_LOTES"], [("lote_id", "HASH")]),
            estado=_crear_tabla(dynamo, ENTORNO["TABLA_ESTADO"], [("id_kit", "HASH")]),
            series=_crear_tabla(dynamo, ENTORNO["TABLA_SERIES"], [("id_kit", "HASH"), ("ts", "RANGE")]),
            s3=s3,
            bucket=ENTORNO["BUCKET_DATOS"],
            sqs=sqs,
            cola_url=cola_url,
        )
    comun.limpiar_cache()


@pytest.fixture
def reloj(monkeypatch: pytest.MonkeyPatch) -> Reloj:
    """reemplaza el reloj de las lambdas por uno controlable.

    parametros:
        monkeypatch: fixture de pytest para parchear comun.ahora.

    que hace:
        fija la hora en 2026-12-01 15:16:02 utc (10:16 en lima).

    retorna:
        el reloj falso.
    """
    falso = Reloj(datetime(2026, 12, 1, 15, 16, 2, tzinfo=UTC))
    monkeypatch.setattr(comun, "ahora", lambda: falso.instante)
    return falso


@pytest.fixture
def evento() -> FabricaEvento:
    """fabrica eventos de http api con payload v2.

    parametros:
        ninguno.

    que hace:
        entrega una funcion que arma el evento a partir de la ruta y los datos.

    retorna:
        funcion (ruta, cuerpo, clave, ruta_params, consulta) -> evento.
    """

    def _armar(
        ruta: str,
        cuerpo: Any = None,
        clave: str | None = API_KEY,
        ruta_params: dict[str, str] | None = None,
        consulta: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """arma un evento de api gateway.

        parametros:
            ruta: routeKey, por ejemplo "POST /lotes".
            cuerpo: objeto a serializar como json, texto crudo o none.
            clave: valor de x-api-key, o none para omitir el header.
            ruta_params: parametros de la ruta.
            consulta: parametros de la consulta.

        que hace:
            construye el dict minimo que leen los handlers.

        retorna:
            evento con payload v2.
        """
        cabeceras = {"content-type": "application/json"}
        if clave is not None:
            cabeceras["x-api-key"] = clave
        return {
            "version": "2.0",
            "routeKey": ruta,
            "headers": cabeceras,
            "pathParameters": ruta_params,
            "queryStringParameters": consulta,
            "body": cuerpo if isinstance(cuerpo, str) or cuerpo is None else json.dumps(cuerpo),
            "isBase64Encoded": False,
        }

    return _armar
