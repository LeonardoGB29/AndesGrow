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
from notificador import handler as notificador
from persistencia import handler as persistencia
from proyeccion import handler as proyeccion

REGION = "us-east-1"
API_KEY = "clave-de-prueba-0123456789"
ADMIN_KEY = "clave-admin-de-prueba-0123456789"
FOGS = ("pi-01", "pi-02")
# consumidores de la telemetria, en el orden en que procesar() los invoca
CONSUMIDORES = {
    "persistencia": persistencia.lambda_handler,
    "proyeccion": proyeccion.lambda_handler,
    "notificador": notificador.lambda_handler,
}
ENTORNO = {
    "AWS_DEFAULT_REGION": REGION,
    "AWS_ACCESS_KEY_ID": "prueba",
    "AWS_SECRET_ACCESS_KEY": "prueba",
    "AWS_SESSION_TOKEN": "prueba",
    "TABLA_LOTES": "prueba-lotes",
    "TABLA_ESTADO": "prueba-estado-kits",
    "TABLA_SERIES": "prueba-series",
    "TABLA_FOGS": "prueba-fogs",
    "BUCKET_DATOS": "prueba-datos",
    "API_KEY": API_KEY,
    "ADMIN_KEY": ADMIN_KEY,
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
        fogs: tabla dynamodb de fogs (control plane).
        sqs: cliente de sqs.
        cola_url: cola suscrita al tema de alertas.
        colas_telemetria: consumidor -> url de su cola, suscrita al tema de telemetria.
        colas_control: fog_id -> url de su cola, suscrita al tema de control.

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
    fogs: Any
    sqs: Any
    cola_url: str
    colas_telemetria: dict[str, str]
    colas_control: dict[str, str]

    def procesar(self, consumidores: tuple[str, ...] = tuple(CONSUMIDORES)) -> dict[str, int]:
        """hace de event source mapping: entrega a cada consumidor los mensajes de su cola.

        parametros:
            consumidores: consumidores a ejecutar, en orden.

        que hace:
            lee los mensajes visibles de la cola de cada consumidor, invoca su
            handler con un evento de sqs y borra los que no reporta como fallidos,
            igual que Lambda con ReportBatchItemFailures. los fallidos quedan
            ocultos hasta que venza su visibilidad, como en aws.

        retorna:
            consumidor -> cantidad de mensajes que fallaron en esta pasada.
        """
        fallos: dict[str, int] = {}
        for nombre in consumidores:
            url, fallidos = self.colas_telemetria[nombre], 0
            while mensajes := self.sqs.receive_message(QueueUrl=url, MaxNumberOfMessages=10).get("Messages", []):
                evento = {
                    "Records": [
                        {"messageId": m["MessageId"], "receiptHandle": m["ReceiptHandle"], "body": m["Body"]}
                        for m in mensajes
                    ]
                }
                respuesta = CONSUMIDORES[nombre](evento, None)
                con_fallo = {item["itemIdentifier"] for item in respuesta["batchItemFailures"]}
                fallidos += len(con_fallo)
                for mensaje in mensajes:
                    if mensaje["MessageId"] not in con_fallo:
                        self.sqs.delete_message(QueueUrl=url, ReceiptHandle=mensaje["ReceiptHandle"])
            fallos[nombre] = fallidos
        return fallos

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


def _suscribir_cola(sns: Any, sqs: Any, tema: str, nombre: str, filtro: dict[str, Any] | None = None) -> str:
    """crea una cola sqs y la suscribe a un tema con entrega sin envoltura.

    parametros:
        sns: cliente de sns.
        sqs: cliente de sqs.
        tema: arn del tema.
        nombre: nombre de la cola.
        filtro: politica de filtro sobre atributos del mensaje, si hay.

    que hace:
        activa RawMessageDelivery (el cuerpo es el mensaje publicado, como en terraform).

    retorna:
        la url de la cola.
    """
    url = sqs.create_queue(QueueName=nombre)["QueueUrl"]
    arn = sqs.get_queue_attributes(QueueUrl=url, AttributeNames=["QueueArn"])["Attributes"]["QueueArn"]
    atributos = {"RawMessageDelivery": "true"}
    if filtro is not None:
        atributos["FilterPolicy"] = json.dumps(filtro)
    sns.subscribe(TopicArn=tema, Protocol="sqs", Endpoint=arn, Attributes=atributos)
    return url


def _crear_mensajeria(monkeypatch: pytest.MonkeyPatch) -> tuple[dict[str, str], dict[str, str]]:
    """crea los temas de telemetria y control con sus colas.

    parametros:
        monkeypatch: fixture de pytest para definir las variables de entorno.

    que hace:
        una cola por consumidor de telemetria y una cola por fog en el tema de
        control, filtrada por fog_id (el propio o "*").

    retorna:
        tupla (colas de telemetria, colas de control).
    """
    sns, sqs = boto3.client("sns"), boto3.client("sqs")
    telemetria = sns.create_topic(Name="prueba-telemetria")["TopicArn"]
    control = sns.create_topic(Name="prueba-control")["TopicArn"]
    colas_telemetria = {nombre: _suscribir_cola(sns, sqs, telemetria, f"prueba-{nombre}") for nombre in CONSUMIDORES}
    colas_control = {
        fog: _suscribir_cola(sns, sqs, control, f"prueba-control-{fog}", {"fog_id": [fog, "*"]}) for fog in FOGS
    }
    monkeypatch.setenv("TOPIC_TELEMETRIA", telemetria)
    monkeypatch.setenv("TOPIC_CONTROL", control)
    monkeypatch.setenv("COLAS_CONTROL", json.dumps(colas_control))
    return colas_telemetria, colas_control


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
        fija el entorno, activa moto y crea tablas, bucket versionado, el tema de
        alertas y los temas de telemetria y control con sus colas.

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
        colas_telemetria, colas_control = _crear_mensajeria(monkeypatch)
        yield Nube(
            lotes=_crear_tabla(dynamo, ENTORNO["TABLA_LOTES"], [("lote_id", "HASH")]),
            estado=_crear_tabla(dynamo, ENTORNO["TABLA_ESTADO"], [("id_kit", "HASH")]),
            series=_crear_tabla(dynamo, ENTORNO["TABLA_SERIES"], [("id_kit", "HASH"), ("ts", "RANGE")]),
            s3=s3,
            bucket=ENTORNO["BUCKET_DATOS"],
            fogs=_crear_tabla(dynamo, ENTORNO["TABLA_FOGS"], [("fog_id", "HASH")]),
            sqs=sqs,
            cola_url=cola_url,
            colas_telemetria=colas_telemetria,
            colas_control=colas_control,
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
