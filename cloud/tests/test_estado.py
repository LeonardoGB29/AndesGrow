"""pruebas de la lambda estado (rutas GET del frontend y del fog).

que hace:
    carga datos con la lambda ingest y los consumidores y comprueba las formas de respuesta de
    estado, historial, alertas y version del modelo, incluidos orden, filtros
    por horas, paginacion y errores.
"""

from __future__ import annotations

import pytest
from boto3.dynamodb.conditions import Key
from conftest import FabricaEvento, Nube, Reloj
from ejemplos import cuerpo_de, kit_caido, kit_ejemplo, lote_ejemplo

import comun
from estado import handler as estado
from ingest import handler as ingest

CLAVE_MODELO = "modelos/riego_temporal_rf.pkl"


def test_estado_sin_datos(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """sin lotes recibidos el estado viene vacio.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        consulta GET /estado con las tablas vacias.

    retorna:
        nada; falla si kits no es vacio o ultimo_lote no es null.
    """
    respuesta = estado.lambda_handler(evento("GET /estado"), None)

    assert respuesta["statusCode"] == 200
    assert cuerpo_de(respuesta) == {"kits": [], "ultimo_lote": None, "servidor_ts": "2026-12-01T15:16:02Z"}


def test_estado_lista_kits_ordenados(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """GET /estado devuelve los kits ordenados y con la forma del contrato.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        ingresa un lote con tres kits desordenados (uno caido que genera marca
        de alerta) y consulta el estado 7 segundos despues.

    retorna:
        nada; falla si el orden, los campos o ultimo_lote no coinciden.
    """
    kits = [kit_ejemplo("KIT_003"), kit_ejemplo("KIT_001"), kit_caido("KIT_002")]
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(kits=kits)), None)
    nube.procesar()
    reloj.avanzar(seconds=7)
    cuerpo = cuerpo_de(estado.lambda_handler(evento("GET /estado"), None))

    assert [kit["id_kit"] for kit in cuerpo["kits"]] == ["KIT_001", "KIT_002", "KIT_003"]
    assert cuerpo["kits"][0] == {
        "id_kit": "KIT_001",
        "fog_id": "pi-01",
        "lote_id": "pi-01-000123",
        "accion": "regar",
        "minutos": 12,
        "estado_hidrico": "bajo",
        "online": True,
        "n_lecturas": 6,
        "hum20_prom": 31.1,
        "hum40_prom": 38.0,
        "tension20_prom": 41.7,
        "temp_prom": 21.3,
        "ultima_lectura": "2026-12-01T10:16:00",
        "actualizado": "2026-12-01T15:16:02Z",
    }
    caido = cuerpo["kits"][1]
    assert set(caido) == set(cuerpo["kits"][0])
    assert (caido["hum20_prom"], caido["ultima_lectura"], caido["online"]) == (None, None, False)
    assert cuerpo["ultimo_lote"] == {"lote_id": "pi-01-000123", "fog_id": "pi-01", "recibido": "2026-12-01T15:16:02Z"}
    assert cuerpo["servidor_ts"] == "2026-12-01T15:16:09Z"


def test_estado_por_kit_y_404(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """GET /estado/{id_kit} devuelve el kit o 404.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        consulta un kit existente, uno inexistente y la clave interna _ULTIMO_LOTE.

    retorna:
        nada; falla si los codigos no son 200, 404 y 404.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo()), None)
    nube.procesar()

    existente = estado.lambda_handler(evento("GET /estado/{id_kit}", ruta_params={"id_kit": "KIT_001"}), None)
    ausente = estado.lambda_handler(evento("GET /estado/{id_kit}", ruta_params={"id_kit": "KIT_009"}), None)
    interno = estado.lambda_handler(evento("GET /estado/{id_kit}", ruta_params={"id_kit": "_ULTIMO_LOTE"}), None)

    assert existente["statusCode"] == 200
    assert cuerpo_de(existente)["id_kit"] == "KIT_001"
    assert cuerpo_de(existente)["minutos"] == 12
    assert ausente["statusCode"] == 404
    assert cuerpo_de(ausente) == {"error": "kit no encontrado"}
    assert interno["statusCode"] == 404


def cargar_historial(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """ingresa tres lotes del mismo kit en distintos momentos.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia lotes hace 30 horas, hace 2 horas y ahora, con minutos 5, 8 y 12;
        deja el reloj en el instante del ultimo.

    retorna:
        nada. efecto secundario: escribe en las tablas simuladas.
    """
    reloj.avanzar(hours=-30)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1, kits=[kit_ejemplo(minutos=5)])), None)
    nube.procesar()
    reloj.avanzar(hours=28)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(2, kits=[kit_ejemplo(minutos=8)])), None)
    nube.procesar()
    reloj.avanzar(hours=2)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(3, kits=[kit_ejemplo(minutos=12)])), None)
    nube.procesar()


def test_historial_ordenado_y_filtrado_por_horas(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el historial viene ascendente y respeta el parametro horas.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        consulta el historial sin horas (24), con 1 hora y con 48 horas.

    retorna:
        nada; falla si los puntos devueltos o su forma no coinciden.
    """
    cargar_historial(nube, reloj, evento)
    ruta = {"id_kit": "KIT_001"}

    por_defecto = cuerpo_de(estado.lambda_handler(evento("GET /historial/{id_kit}", ruta_params=ruta), None))
    una_hora = cuerpo_de(
        estado.lambda_handler(evento("GET /historial/{id_kit}", ruta_params=ruta, consulta={"horas": "1"}), None)
    )
    dos_dias = cuerpo_de(
        estado.lambda_handler(evento("GET /historial/{id_kit}", ruta_params=ruta, consulta={"horas": "48"}), None)
    )

    assert (por_defecto["id_kit"], por_defecto["horas"]) == ("KIT_001", 24)
    assert [punto["minutos"] for punto in por_defecto["puntos"]] == [8, 12]
    assert [punto["minutos"] for punto in una_hora["puntos"]] == [12]
    assert [punto["minutos"] for punto in dos_dias["puntos"]] == [5, 8, 12]
    assert dos_dias["puntos"] == sorted(dos_dias["puntos"], key=lambda punto: punto["ts"])
    assert por_defecto["puntos"][-1] == {
        "ts": "2026-12-01T15:16:02Z",
        "hum20_prom": 31.1,
        "hum40_prom": 38.0,
        "tension20_prom": 41.7,
        "temp_prom": 21.3,
        "accion": "regar",
        "minutos": 12,
        "estado_hidrico": "bajo",
        "online": True,
    }


def test_historial_de_kit_sin_datos_es_vacio(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """un kit sin datos devuelve puntos vacio, no 404.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        consulta el historial de un kit que nunca envio lotes.

    retorna:
        nada; falla si no responde 200 con puntos vacio.
    """
    respuesta = estado.lambda_handler(evento("GET /historial/{id_kit}", ruta_params={"id_kit": "KIT_003"}), None)

    assert respuesta["statusCode"] == 200
    assert cuerpo_de(respuesta) == {"id_kit": "KIT_003", "horas": 24, "puntos": []}


@pytest.mark.parametrize("horas", ["0", "169", "abc", "-5", "1.5"])
@pytest.mark.parametrize("ruta", ["GET /historial/{id_kit}", "GET /alertas"])
def test_horas_invalidas_responde_400(nube: Nube, evento: FabricaEvento, ruta: str, horas: str) -> None:
    """horas fuera de 1 a 168 o no numerico responde 400.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        ruta: routeKey a probar.
        horas: valor invalido del parametro.

    que hace:
        consulta la ruta con el parametro invalido.

    retorna:
        nada; falla si no responde 400 con el campo error.
    """
    peticion = evento(ruta, ruta_params={"id_kit": "KIT_001"}, consulta={"horas": horas})
    respuesta = estado.lambda_handler(peticion, None)

    assert respuesta["statusCode"] == 400
    assert "error" in cuerpo_de(respuesta)


def test_historial_no_expone_particiones_internas(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el historial no permite leer la particion de alertas.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        genera una alerta y pide el historial del pseudo kit ALERTAS.

    retorna:
        nada; falla si no responde 404.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(kits=[kit_caido()])), None)
    nube.procesar()
    respuesta = estado.lambda_handler(evento("GET /historial/{id_kit}", ruta_params={"id_kit": "ALERTAS"}), None)

    assert respuesta["statusCode"] == 404


def test_consultas_siguen_todas_las_paginas(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """query y scan recorren todas las paginas de dynamodb.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        guarda cinco lotes y fuerza paginas de un item con Limit.

    retorna:
        nada; falla si alguna pagina se pierde.
    """
    for contador in range(1, 6):
        ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(contador)), None)
        nube.procesar()
        reloj.avanzar(minutes=1)

    puntos = comun.consultar_todo(nube.series, KeyConditionExpression=Key("id_kit").eq("KIT_001"), Limit=1)
    lotes = comun.escanear_todo(nube.lotes, Limit=2)

    assert [punto["lote_id"] for punto in puntos] == [f"pi-01-{contador:06d}" for contador in range(1, 6)]
    assert len(lotes) == 5


def test_historial_expone_ts_con_segundos(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el historial muestra ts con segundos aunque la clave interna lleve milisegundos.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        ingresa dos lotes separados por 200 milisegundos y pide el historial.

    retorna:
        nada; falla si se pierde un punto, cambia el orden o ts no tiene el
        formato de la seccion 6.5 del contrato.
    """
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1, kits=[kit_ejemplo(minutos=5)])), None)
    nube.procesar()
    reloj.avanzar(milliseconds=200)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(2, kits=[kit_ejemplo(minutos=8)])), None)
    nube.procesar()

    ruta = {"id_kit": "KIT_001"}
    puntos = cuerpo_de(estado.lambda_handler(evento("GET /historial/{id_kit}", ruta_params=ruta), None))["puntos"]

    assert [(punto["ts"], punto["minutos"]) for punto in puntos] == [
        ("2026-12-01T15:16:02Z", 5),
        ("2026-12-01T15:16:02Z", 8),
    ]


def test_alertas_descendentes_y_filtradas(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """GET /alertas lista las alertas emitidas, de la mas reciente a la mas antigua.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        genera una alerta hace 30 horas, otra hace 1 hora y otra ahora, y
        consulta con 24 horas (por defecto) y con 48.

    retorna:
        nada; falla si el orden, el filtro o la forma no coinciden.
    """
    reloj.avanzar(hours=-30)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1, kits=[kit_caido("KIT_003")])), None)
    nube.procesar()
    reloj.avanzar(hours=29)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(2, kits=[kit_caido("KIT_002")])), None)
    nube.procesar()
    reloj.avanzar(hours=1)
    critico = kit_ejemplo("KIT_001", estado_hidrico="critico")
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(3, kits=[critico])), None)
    nube.procesar()

    recientes = cuerpo_de(estado.lambda_handler(evento("GET /alertas"), None))["alertas"]
    todas = cuerpo_de(estado.lambda_handler(evento("GET /alertas", consulta={"horas": "48"}), None))["alertas"]

    assert [alerta["id_kit"] for alerta in recientes] == ["KIT_001", "KIT_002"]
    assert [alerta["id_kit"] for alerta in todas] == ["KIT_001", "KIT_002", "KIT_003"]
    assert recientes[1] == {
        "id_kit": "KIT_002",
        "ts": "2026-12-01T14:16:02Z",
        "tipo": "kit_caido",
        "estado_hidrico": "revisar",
        "mensaje": "KIT_002 sin lecturas, revisar sensor",
    }
    assert recientes[0]["tipo"] == "estres_hidrico"
    assert len(nube.correos()) == len(todas)


def test_modelo_version_sin_modelo(nube: Nube, evento: FabricaEvento) -> None:
    """sin modelo en el bucket la version y la url son null.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.

    que hace:
        consulta GET /modelo/version con el bucket vacio.

    retorna:
        nada; falla si no responde 200 con los campos en null.
    """
    respuesta = estado.lambda_handler(evento("GET /modelo/version"), None)

    assert respuesta["statusCode"] == 200
    assert cuerpo_de(respuesta) == {"version": None, "url": None, "tamano_bytes": None, "actualizado": None}


def test_modelo_version_con_modelo(nube: Nube, evento: FabricaEvento) -> None:
    """con modelo devuelve el VersionId y una url prefirmada de 15 minutos.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.

    que hace:
        sube dos versiones del modelo y consulta la ruta despues de cada una.

    retorna:
        nada; falla si la version no sigue al VersionId de s3 o la url no
        apunta a esa version.
    """
    primera = nube.s3.put_object(Bucket=nube.bucket, Key=CLAVE_MODELO, Body=b"modelo-v1")["VersionId"]
    cuerpo_v1 = cuerpo_de(estado.lambda_handler(evento("GET /modelo/version"), None))
    segunda = nube.s3.put_object(Bucket=nube.bucket, Key=CLAVE_MODELO, Body=b"modelo-version-2")["VersionId"]
    cuerpo_v2 = cuerpo_de(estado.lambda_handler(evento("GET /modelo/version"), None))

    assert primera != segunda
    assert (cuerpo_v1["version"], cuerpo_v1["tamano_bytes"]) == (primera, 9)
    assert (cuerpo_v2["version"], cuerpo_v2["tamano_bytes"]) == (segunda, 16)
    assert CLAVE_MODELO in cuerpo_v2["url"]
    assert f"versionId={segunda}" in cuerpo_v2["url"]
    assert "X-Amz-Expires=900" in cuerpo_v2["url"]
    assert cuerpo_v2["actualizado"].endswith("Z")


@pytest.mark.parametrize("ruta", ["GET /nada", "$default"])
def test_ruta_desconocida_responde_404(nube: Nube, evento: FabricaEvento, ruta: str) -> None:
    """una ruta que la lambda no conoce responde 404.

    parametros:
        nube: recursos simulados.
        evento: fabrica de eventos.
        ruta: routeKey inexistente; $default es la ruta comodin de api gateway,
            que entrega a esta lambda cualquier ruta fuera del contrato.

    que hace:
        invoca el handler con un routeKey que no esta en su tabla de rutas.

    retorna:
        nada; falla si no responde 404 con el campo error.
    """
    respuesta = estado.lambda_handler(evento(ruta), None)

    assert respuesta["statusCode"] == 404
    assert cuerpo_de(respuesta) == {"error": "ruta no encontrada"}
