"""lambda control de andesgrow: control plane entre la nube y los nodos fog.

que hace:
    separa dos tipos de informacion que viajan hacia el fog.

    configuracion deseada (nivel): vive en la tabla fogs, con una version que
    sube en cada cambio. el fog la recibe siempre en la respuesta de su consulta
    y aplica la version mas nueva; asi un fog que estuvo apagado converge sin
    haber guardado ningun mensaje.

    comandos (evento): riego manual y aviso de modelo nuevo. se publican en el
    tema sns de control con los atributos fog_id y tipo; cada fog tiene su cola
    sqs suscrita con un filtro (su fog_id o "*" para todos).

    el fog no tiene credenciales de aws: consulta y confirma por https con
    x-api-key. las rutas de administracion exigen la clave ADMIN_KEY.

    rutas del fog (API_KEY):
        get  /control/{fog_id}       -> configuracion y comandos pendientes
        post /control/{fog_id}/ack   -> borra comandos y registra el estado del fog
    rutas de administracion (ADMIN_KEY):
        put  /control/{fog_id}/config -> fija la configuracion deseada
        post /control/comandos        -> publica un comando
        get  /control/fogs            -> estado reportado por cada fog

    ademas recibe la notificacion de s3 cuando se sube un modelo a modelos/ y
    avisa a todos los fogs con un comando "modelo".
"""

from __future__ import annotations

import json
import os
import re
import uuid
from typing import Any

import comun

PATRON_FOG = re.compile(r"^[a-z0-9][a-z0-9-]{1,30}$")
CULTIVOS = ("palta", "vid", "citrico")
TODOS = "*"
TIPO_CONFIG = "config"
TIPO_MODELO = "modelo"
TIPO_RIEGO = "riego_manual"
TIPOS_ADMIN = (TIPO_MODELO, TIPO_RIEGO)
VENTANA_MIN_S, VENTANA_MAX_S = 10, 3600
MINUTOS_MAX = 60
ESPERA_MAX_S = 10
VISIBILIDAD_S = 60
MAX_RECIBOS = 10
RUTAS_ADMIN = frozenset({"PUT /control/{fog_id}/config", "POST /control/comandos", "GET /control/fogs"})
CAMPOS_CONFIG = frozenset({"cultivo", "cultivos_kit", "ventana_s"})


def _colas() -> dict[str, str]:
    """lee el mapa fog_id -> url de su cola de control.

    parametros:
        ninguno.

    que hace:
        decodifica la variable COLAS_CONTROL, que escribe terraform.

    retorna:
        diccionario fog_id -> url de la cola.
    """
    return json.loads(os.environ.get("COLAS_CONTROL", "{}"))


def _entero(valor: Any, minimo: int, maximo: int, campo: str) -> int:
    """valida un entero dentro de un rango.

    parametros:
        valor: dato recibido en el cuerpo json.
        minimo: valor minimo permitido.
        maximo: valor maximo permitido.
        campo: nombre del campo, para el mensaje de error.

    que hace:
        rechaza booleanos, decimales y numeros fuera de rango.

    retorna:
        el entero validado; lanza ErrorSolicitud 400 si no cumple.
    """
    if isinstance(valor, bool) or not isinstance(valor, int) or not minimo <= valor <= maximo:
        raise comun.ErrorSolicitud(400, f"{campo} debe ser un entero entre {minimo} y {maximo}")
    return valor


def verificar(evento: comun.Evento) -> None:
    """exige la clave que corresponde a la ruta.

    parametros:
        evento: evento con payload v2.

    que hace:
        las rutas de administracion usan ADMIN_KEY; las del fog usan API_KEY.

    retorna:
        nada; lanza ErrorSolicitud 401 si la clave falta o no coincide.
    """
    administracion = evento.get("routeKey") in RUTAS_ADMIN
    comun.verificar_clave(evento, "ADMIN_KEY" if administracion else "API_KEY")


def fog_de_ruta(evento: comun.Evento) -> str:
    """obtiene y valida el fog_id de la ruta.

    parametros:
        evento: evento con payload v2 y pathParameters.

    que hace:
        exige que el fog tenga cola de control, es decir, que lo declare terraform.

    retorna:
        el fog_id; lanza ErrorSolicitud 404 si no existe.
    """
    fog_id = (evento.get("pathParameters") or {}).get("fog_id", "")
    if not PATRON_FOG.fullmatch(fog_id) or fog_id not in _colas():
        raise comun.ErrorSolicitud(404, "fog no encontrado")
    return fog_id


def publicar_comando(fog_id: str, tipo: str, **datos: Any) -> dict[str, Any]:
    """publica un comando en el tema sns de control.

    parametros:
        fog_id: fog destinatario, o "*" para todos.
        tipo: config, modelo o riego_manual.
        datos: campos propios del comando (id_kit, minutos, version).

    que hace:
        arma el comando con un id unico (el fog lo usa para no aplicarlo dos
        veces) y lo publica con fog_id y tipo como atributos para el filtro de
        las colas.

    retorna:
        el comando publicado.
    """
    comando = {
        "id": str(uuid.uuid4()),
        "tipo": tipo,
        "fog_id": fog_id,
        "creado": comun.iso_utc(comun.ahora()),
        **datos,
    }
    comun.cliente("sns").publish(
        TopicArn=os.environ["TOPIC_CONTROL"],
        Message=json.dumps(comando),
        MessageAttributes={
            "fog_id": {"DataType": "String", "StringValue": fog_id},
            "tipo": {"DataType": "String", "StringValue": tipo},
        },
    )
    return comando


def consultar(evento: comun.Evento) -> comun.Respuesta:
    """atiende GET /control/{fog_id}.

    parametros:
        evento: evento con payload v2; la consulta admite espera_s (0 a 10).

    que hace:
        lee hasta 10 comandos de la cola del fog con long polling y los deja
        ocultos 60 segundos (si el fog no los confirma, vuelven a aparecer); y
        devuelve la configuracion deseada vigente.

    retorna:
        200 con fog_id, config (o null), comandos con su recibo y servidor_ts.
    """
    fog_id = fog_de_ruta(evento)
    texto = (evento.get("queryStringParameters") or {}).get("espera_s", "0")
    espera = _entero(int(texto) if texto.isdecimal() else -1, 0, ESPERA_MAX_S, "espera_s")
    recibidos = comun.cliente("sqs").receive_message(
        QueueUrl=_colas()[fog_id],
        MaxNumberOfMessages=10,
        WaitTimeSeconds=espera,
        VisibilityTimeout=VISIBILIDAD_S,
    )
    comandos = [
        {"recibo": mensaje["ReceiptHandle"], **json.loads(mensaje["Body"])} for mensaje in recibidos.get("Messages", [])
    ]
    item = comun.tabla("TABLA_FOGS").get_item(Key={"fog_id": fog_id}).get("Item", {})
    config = {"version": item["config_version"], **item["config"]} if "config" in item else None
    cuerpo = {"fog_id": fog_id, "config": config, "comandos": comandos, "servidor_ts": comun.iso_utc(comun.ahora())}
    return comun.respuesta(200, cuerpo)


def confirmar(evento: comun.Evento) -> comun.Respuesta:
    """atiende POST /control/{fog_id}/ack.

    parametros:
        evento: evento con payload v2; el cuerpo trae recibos y estado, ambos opcionales.

    que hace:
        borra de la cola los comandos que el fog ya aplico y guarda el estado que
        reporta (version de configuracion y de modelo aplicadas), que tambien
        sirve de latido.

    retorna:
        200 con la cantidad de comandos borrados.
    """
    fog_id = fog_de_ruta(evento)
    cuerpo = comun.leer_json(evento)
    recibos = cuerpo.get("recibos", [])
    if (
        not isinstance(recibos, list)
        or len(recibos) > MAX_RECIBOS
        or not all(isinstance(r, str) and r for r in recibos)
    ):
        raise comun.ErrorSolicitud(400, f"recibos debe ser una lista de hasta {MAX_RECIBOS} textos")
    estado = cuerpo.get("estado", {})
    if not isinstance(estado, dict):
        raise comun.ErrorSolicitud(400, "estado debe ser un objeto")
    reportado = {
        "config_version": _entero(estado.get("config_version", 0), 0, 10**9, "config_version"),
        "modelo_version": str(estado["modelo_version"])[:128] if estado.get("modelo_version") else None,
    }
    borrados = 0
    if recibos:
        entradas = [{"Id": str(indice), "ReceiptHandle": recibo} for indice, recibo in enumerate(recibos)]
        resultado = comun.cliente("sqs").delete_message_batch(QueueUrl=_colas()[fog_id], Entries=entradas)
        borrados = len(resultado.get("Successful", []))
    comun.tabla("TABLA_FOGS").update_item(
        Key={"fog_id": fog_id},
        UpdateExpression="SET estado = :estado, ultimo_latido = :ahora",
        ExpressionAttributeValues={":estado": reportado, ":ahora": comun.iso_utc(comun.ahora())},
    )
    return comun.respuesta(200, {"ok": True, "borrados": borrados})


def validar_config(cuerpo: dict[str, Any]) -> dict[str, Any]:
    """valida la configuracion deseada de un fog.

    parametros:
        cuerpo: objeto json recibido.

    que hace:
        acepta solo cultivo, cultivos_kit y ventana_s, con los rangos del contrato.

    retorna:
        la configuracion validada; lanza ErrorSolicitud 400 si algo no cumple.
    """
    if not cuerpo or set(cuerpo) - CAMPOS_CONFIG:
        raise comun.ErrorSolicitud(400, "la configuracion admite cultivo, cultivos_kit y ventana_s")
    config: dict[str, Any] = {}
    if "cultivo" in cuerpo:
        if cuerpo["cultivo"] not in CULTIVOS:
            raise comun.ErrorSolicitud(400, "cultivo debe ser palta, vid o citrico")
        config["cultivo"] = cuerpo["cultivo"]
    if "cultivos_kit" in cuerpo:
        por_kit = cuerpo["cultivos_kit"]
        valido = isinstance(por_kit, dict) and all(
            comun.PATRON_KIT.fullmatch(kit) and cultivo in CULTIVOS for kit, cultivo in por_kit.items()
        )
        if not valido:
            raise comun.ErrorSolicitud(400, "cultivos_kit debe mapear kits (KIT_001) a palta, vid o citrico")
        config["cultivos_kit"] = por_kit
    if "ventana_s" in cuerpo:
        config["ventana_s"] = _entero(cuerpo["ventana_s"], VENTANA_MIN_S, VENTANA_MAX_S, "ventana_s")
    return config


def fijar_config(evento: comun.Evento) -> comun.Respuesta:
    """atiende PUT /control/{fog_id}/config.

    parametros:
        evento: evento con payload v2 y la configuracion en el cuerpo.

    que hace:
        reemplaza la configuracion deseada del fog, sube su version y publica un
        comando "config" como aviso para que el fog no espere a su proxima consulta.

    retorna:
        200 con la nueva version de configuracion.
    """
    fog_id = fog_de_ruta(evento)
    config = validar_config(comun.leer_json(evento))
    actualizado = comun.tabla("TABLA_FOGS").update_item(
        Key={"fog_id": fog_id},
        UpdateExpression="SET config = :config, config_version = if_not_exists(config_version, :cero) + :uno",
        ExpressionAttributeValues={":config": comun.a_decimal(config), ":cero": 0, ":uno": 1},
        ReturnValues="UPDATED_NEW",
    )
    version = int(actualizado["Attributes"]["config_version"])
    publicar_comando(fog_id, TIPO_CONFIG, version=version)
    return comun.respuesta(200, {"ok": True, "fog_id": fog_id, "config_version": version})


def crear_comando(evento: comun.Evento) -> comun.Respuesta:
    """atiende POST /control/comandos.

    parametros:
        evento: evento con payload v2; el cuerpo trae fog_id, tipo y sus datos.

    que hace:
        valida el comando (riego_manual exige id_kit y minutos de 1 a 60) y lo publica.

    retorna:
        200 con el comando publicado.
    """
    cuerpo = comun.leer_json(evento)
    fog_id, tipo = cuerpo.get("fog_id"), cuerpo.get("tipo")
    if fog_id != TODOS and fog_id not in _colas():
        raise comun.ErrorSolicitud(400, "fog_id desconocido (use * para todos)")
    if tipo not in TIPOS_ADMIN:
        raise comun.ErrorSolicitud(400, "tipo debe ser riego_manual o modelo")
    datos: dict[str, Any] = {}
    if tipo == TIPO_RIEGO:
        if fog_id == TODOS:
            raise comun.ErrorSolicitud(400, "el riego manual necesita un fog concreto")
        id_kit = cuerpo.get("id_kit")
        if not isinstance(id_kit, str) or not comun.PATRON_KIT.fullmatch(id_kit):
            raise comun.ErrorSolicitud(400, "id_kit invalido")
        datos = {"id_kit": id_kit, "minutos": _entero(cuerpo.get("minutos"), 1, MINUTOS_MAX, "minutos")}
    return comun.respuesta(200, {"ok": True, "comando": publicar_comando(fog_id, tipo, **datos)})


def listar_fogs(evento: comun.Evento) -> comun.Respuesta:
    """atiende GET /control/fogs.

    parametros:
        evento: evento con payload v2 (no se usa ningun parametro).

    que hace:
        lista cada fog declarado con su configuracion deseada, lo que reporto
        aplicado y su ultimo latido; un fog sin latido aparece con null.

    retorna:
        200 con la lista fogs.
    """
    items = {item["fog_id"]: item for item in comun.escanear_todo(comun.tabla("TABLA_FOGS"))}
    fogs = []
    for fog_id in sorted(_colas()):
        item = items.get(fog_id, {})
        fogs.append(
            {
                "fog_id": fog_id,
                "config_version": item.get("config_version", 0),
                "config": item.get("config"),
                "estado": item.get("estado"),
                "ultimo_latido": item.get("ultimo_latido"),
            }
        )
    return comun.respuesta(200, {"fogs": fogs})


RUTAS: dict[str, comun.Manejador] = {
    "GET /control/{fog_id}": consultar,
    "POST /control/{fog_id}/ack": confirmar,
    "PUT /control/{fog_id}/config": fijar_config,
    "POST /control/comandos": crear_comando,
    "GET /control/fogs": listar_fogs,
}


def avisar_modelo_nuevo(evento: comun.Evento) -> dict[str, Any]:
    """reacciona a la notificacion de s3 por un modelo nuevo.

    parametros:
        evento: notificacion de s3 con la lista Records.

    que hace:
        publica un comando "modelo" para todos los fogs; el fog igual compara la
        version contra GET /modelo/version, asi que el aviso solo adelanta la consulta.

    retorna:
        resumen con la cantidad de avisos publicados.
    """
    avisos = 0
    for registro_s3 in evento["Records"]:
        if registro_s3["s3"]["object"]["key"].startswith("modelos/"):
            publicar_comando(TODOS, TIPO_MODELO)
            avisos += 1
    return {"avisos": avisos}


def lambda_handler(evento: comun.Evento, contexto: object) -> dict[str, Any]:
    """punto de entrada de la lambda control.

    parametros:
        evento: evento de api gateway (payload v2) o notificacion de s3.
        contexto: contexto de ejecucion de lambda (no se usa).

    que hace:
        distingue la notificacion de s3 de las solicitudes http y las atiende.

    retorna:
        respuesta http en json, o el resumen de avisos si el origen es s3.
    """
    if evento.get("Records") and evento["Records"][0].get("eventSource") == "aws:s3":
        return avisar_modelo_nuevo(evento)
    return comun.atender(evento, RUTAS, previo=verificar)
