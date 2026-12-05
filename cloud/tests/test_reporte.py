"""pruebas de la lambda reporte (resumen de 24 horas y correo diario).

que hace:
    carga lotes con la lambda ingest y los consumidores y comprueba el resumen por kit, el
    archivo en s3 y que el correo de sns salga una sola vez al dia.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
from conftest import FabricaEvento, Nube, Reloj
from ejemplos import kit_caido, kit_ejemplo, lote_ejemplo

import comun
from ingest import handler as ingest
from reporte import handler as reporte


def cargar_dia(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """ingresa los lotes de un dia de prueba.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        envia un lote viejo (hace 30 horas, fuera del reporte) y cuatro lotes
        recientes de KIT_001: riego de 10 y 12 minutos, una pausa y riego de 6.
        KIT_002 aparece caido en dos de ellos. deja el reloj en el ultimo lote.

    retorna:
        nada. efecto secundario: escribe en las tablas simuladas.
    """
    reloj.avanzar(hours=-30)
    ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(1, kits=[kit_ejemplo(hum20_prom=90.0)])), None)
    nube.procesar()
    reloj.avanzar(hours=27)
    pausa = {"accion": "vigilar", "minutos": 0, "estado_hidrico": "vigilancia"}
    ventanas: list[list[dict[str, Any]]] = [
        [kit_ejemplo(hum20_prom=30.0, minutos=10), kit_caido("KIT_002")],
        [kit_ejemplo(hum20_prom=32.0, minutos=12), kit_caido("KIT_002")],
        [kit_ejemplo(hum20_prom=36.0, **pausa)],
        [kit_ejemplo(hum20_prom=34.0, minutos=6)],
    ]
    for contador, kits in enumerate(ventanas, start=2):
        reloj.avanzar(hours=1)
        ingest.lambda_handler(evento("POST /lotes", lote_ejemplo(contador, kits=kits)), None)
        nube.procesar()


def leer_reporte(nube: Nube, fecha: str) -> dict[str, Any]:
    """descarga un reporte del bucket simulado.

    parametros:
        nube: recursos simulados.
        fecha: fecha del reporte (yyyy-mm-dd).

    que hace:
        lee reportes/{fecha}.json.

    retorna:
        dict con el reporte.
    """
    objeto = nube.s3.get_object(Bucket=nube.bucket, Key=f"reportes/{fecha}.json")
    return json.loads(objeto["Body"].read())


def test_reporte_resume_24_horas_por_kit(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el reporte resume promedios, riego y tiempo offline de cada kit.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        carga el dia de prueba, ejecuta la lambda y lee el archivo de s3.

    retorna:
        nada; falla si el resumen no coincide con lo calculado a mano.
    """
    cargar_dia(nube, reloj, evento)
    nube.correos()
    resultado = reporte.lambda_handler({}, None)

    assert resultado == {
        "fecha": "2026-12-01",
        "clave": "reportes/2026-12-01.json",
        "kits": 2,
        "resumen_enviado": True,
    }
    guardado = leer_reporte(nube, "2026-12-01")
    assert (guardado["fecha"], guardado["horas"]) == ("2026-12-01", 24)
    kit_1, kit_2 = guardado["kits"]
    assert kit_1 == {
        "id_kit": "KIT_001",
        "lotes": 4,
        "hum20_prom": 33.0,
        "hum40_prom": 38.0,
        "tension20_prom": 41.7,
        "temp_prom": 21.3,
        "minutos_riego_recomendados": 18,
        "minutos_offline_estimados": 0.0,
        "ultimo_estado_hidrico": "bajo",
    }
    assert (kit_2["id_kit"], kit_2["lotes"], kit_2["hum20_prom"]) == ("KIT_002", 2, None)
    assert kit_2["minutos_offline_estimados"] == 2.0
    assert kit_2["ultimo_estado_hidrico"] == "revisar"


def test_resumen_por_sns_una_sola_vez_al_dia(nube: Nube, reloj: Reloj, evento: FabricaEvento) -> None:
    """el correo del resumen sale una vez por dia aunque la lambda corra cada hora.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        evento: fabrica de eventos.

    que hace:
        ejecuta la lambda tres veces el mismo dia y una vez al dia siguiente.

    retorna:
        nada; falla si hay mas de un correo por dia o si s3 no se actualiza.
    """
    cargar_dia(nube, reloj, evento)
    nube.correos()

    enviados = []
    for _ in range(3):
        enviados.append(reporte.lambda_handler({}, None)["resumen_enviado"])
        reloj.avanzar(hours=1)
    (correo,) = nube.correos()
    generado = leer_reporte(nube, "2026-12-01")["generado"]

    reloj.avanzar(hours=24)
    manana = reporte.lambda_handler({}, None)

    assert enviados == [True, False, False]
    assert correo["Subject"] == "AndesGrow resumen diario 2026-12-01"
    assert "KIT_001" in correo["Message"]
    assert "riego recomendado 18 min" in correo["Message"]
    assert generado == "2026-12-01T18:16:02Z"
    assert (manana["fecha"], manana["resumen_enviado"]) == ("2026-12-02", True)
    assert len(nube.correos()) == 1
    assert nube.objetos("reportes/") == ["reportes/2026-12-01.json", "reportes/2026-12-02.json"]


def test_resumen_espera_la_hora_local_configurada(nube: Nube, reloj: Reloj) -> None:
    """antes de la hora configurada se guarda el reporte pero no se envia correo.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.

    que hace:
        ejecuta la lambda a las 06:16 y a las 07:16 de lima.

    retorna:
        nada; falla si el correo sale antes de las 7 o no sale despues.
    """
    reloj.avanzar(hours=-4)
    temprano = reporte.lambda_handler({}, None)
    reloj.avanzar(hours=1)
    a_la_hora = reporte.lambda_handler({}, None)

    assert temprano["resumen_enviado"] is False
    assert a_la_hora["resumen_enviado"] is True
    assert nube.objetos("reportes/") == ["reportes/2026-12-01.json"]
    (correo,) = nube.correos()
    assert "sin kits registrados" in correo["Message"]


def test_fallo_de_sns_libera_el_envio(nube: Nube, reloj: Reloj, monkeypatch: pytest.MonkeyPatch) -> None:
    """si sns falla, la siguiente ejecucion vuelve a intentar el correo.

    parametros:
        nube: recursos simulados.
        reloj: reloj falso.
        monkeypatch: fixture de pytest para simular la caida de sns.

    que hace:
        hace fallar publish en la primera ejecucion y lo restaura para la segunda.

    retorna:
        nada; falla si la marca del dia queda tomada o el correo no sale luego.
    """

    def _sin_servicio(**_: object) -> None:
        """simula un fallo de sns.

        parametros:
            _: argumentos ignorados.

        que hace:
            lanza un error como lo haria sns sin servicio.

        retorna:
            nada; siempre lanza RuntimeError.
        """
        raise RuntimeError("sns sin servicio")

    with monkeypatch.context() as parche:
        parche.setattr(comun.cliente("sns"), "publish", _sin_servicio)
        with pytest.raises(RuntimeError):
            reporte.lambda_handler({}, None)

    assert "Item" not in nube.estado.get_item(Key={"id_kit": "_ULTIMO_REPORTE"})
    assert reporte.lambda_handler({}, None)["resumen_enviado"] is True
    assert len(nube.correos()) == 1


def test_minutos_recomendados_suma_un_maximo_por_episodio() -> None:
    """los minutos de riego se cuentan una vez por episodio continuo.

    parametros:
        ninguno.

    que hace:
        evalua series con dos episodios, sin riego y con riego al final.

    retorna:
        nada; falla si la suma no es el maximo de cada episodio.
    """
    regar = [{"accion": "regar", "minutos": minutos} for minutos in (10, 12, 11)]
    pausa = [{"accion": "vigilar", "minutos": 0}]

    assert reporte.minutos_recomendados(regar + pausa + regar[:1]) == 22
    assert reporte.minutos_recomendados(pausa * 3) == 0
    assert reporte.minutos_recomendados([]) == 0
