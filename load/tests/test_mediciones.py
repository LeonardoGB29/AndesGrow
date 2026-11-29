"""tests de las mediciones de latencia (e1) y ancho de banda (e2).

parametros:
    ninguno (modulo de tests de pytest).

que hace:
    verifica el parseo de los rtt del nodo, el resumen por modo, la estimacion
    offline de ancho de banda y la lectura de los contadores del fog.

retorna:
    nada.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from medir_ancho_banda import (
    calcular_ahorro,
    estimar_crudo,
    estimar_lotes,
    extraer_contadores,
    leer_con_reintentos,
    leer_metricas_sqlite,
    medir_real,
)
from medir_latencia import (
    capturar_serial,
    interpretar_linea_serial,
    interpretar_metrica_mqtt,
    resumir,
)
from simulador import Series


def test_linea_serial_del_contrato() -> None:
    """comprueba el parseo de la linea rtt del monitor serial.

    parametros:
        ninguno.

    que hace:
        acepta el formato del contrato aunque venga con prefijo y descarta
        otras lineas.

    retorna:
        nada.
    """
    assert interpretar_linea_serial("rtt seq=1532 ms=57") == (1532, 57)
    assert interpretar_linea_serial("[orden] rtt seq=8 ms=120 ok") == (8, 120)
    assert interpretar_linea_serial("wifi conectado") is None


def test_metrica_mqtt_del_contrato() -> None:
    """comprueba el parseo del json del topico de metricas.

    parametros:
        ninguno.

    que hace:
        usa el ejemplo de la seccion 5 del contrato y descarta mensajes rotos.

    retorna:
        nada.
    """
    carga = (
        b'{"id_kit":"KIT_001","seq_ref":1532,"rtt_ms":57,'
        b'"ts_envio_ms":1764370000123,"ts_recepcion_ms":1764370000180}'
    )
    assert interpretar_metrica_mqtt(carga) == ("KIT_001", 1532, 57)
    assert interpretar_metrica_mqtt(b"offline") is None
    assert interpretar_metrica_mqtt(b'{"id_kit":"KIT_001"}') is None


def test_captura_serial_se_detiene_en_n_y_resume_por_modo() -> None:
    """comprueba la captura desde lineas y el resumen por modo.

    parametros:
        ninguno.

    que hace:
        captura 3 mediciones de un flujo con ruido para fog y otras para nube
        y revisa cantidad, mediana y p95 de cada modo.

    retorna:
        nada.
    """
    flujo_fog = [
        "boot",
        "rtt seq=1 ms=40",
        "rtt seq=2 ms=60",
        "x",
        "rtt seq=3 ms=50",
        "rtt seq=4 ms=9",
    ]
    fog = capturar_serial(iter(flujo_fog), "fog", 3, "KIT_001")
    nube = capturar_serial(iter(["rtt seq=1 ms=300", "rtt seq=2 ms=500"]), "nube", 5, "KIT_001")
    assert [medicion["rtt_ms"] for medicion in fog] == [40, 60, 50]
    filas = [{clave: str(valor) for clave, valor in m.items()} for m in [*fog, *nube]]
    resumen = {fila["modo"]: fila for fila in resumir(filas)}
    assert (resumen["fog"]["n"], resumen["fog"]["mediana_ms"]) == (3, 50.0)
    assert resumen["nube"]["mediana_ms"] == 400.0
    assert resumen["nube"]["p95_ms"] == pytest.approx(490.0)


def test_estimacion_offline_de_30_minutos(series: Series) -> None:
    """comprueba la estimacion de ancho de banda del experimento e2.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        con 3 kits y 30 minutos espera 540 peticiones crudas frente a 30
        lotes, menos bytes en lotes y un ahorro de requests del 94.44 por ciento.

    retorna:
        nada.
    """
    crudo = estimar_crudo(series, 30)
    lotes = estimar_lotes(series, 30, 60)
    assert (crudo["requests"], lotes["requests"]) == (540, 30)
    assert crudo["requests_por_hora"] == 1080.0
    assert crudo["bytes_totales"] == crudo["bytes_cuerpo"] + crudo["bytes_sobrecarga"]
    assert lotes["bytes_totales"] < crudo["bytes_totales"]
    (ahorro,) = calcular_ahorro([crudo, lotes])
    assert ahorro["ahorro_requests_pct"] == 94.44
    assert 50 < ahorro["ahorro_bytes_pct"] < 100


def test_contadores_en_raiz_o_anidados() -> None:
    """comprueba la busqueda de contadores en el json de metricas.

    parametros:
        ninguno.

    que hace:
        acepta los contadores en la raiz o dentro de una seccion, con o sin
        el prefijo de fog-sync, y falla si faltan los obligatorios.

    retorna:
        nada.
    """
    plano = {"bytes_enviados": 10, "requests_enviados": 2, "lotes_enviados": 2, "reintentos": 0}
    assert extraer_contadores(plano) == plano
    assert extraer_contadores({"ok": True, "sync": plano}) == plano
    del_fog = {"sync_bytes_enviados": 10, "sync_requests": 2, "sync_reintentos": 0, "sync_x": 9}
    esperado = {"bytes_enviados": 10, "requests_enviados": 2, "reintentos": 0}
    assert extraer_contadores({"fog_id": "pi-01", "contadores": del_fog, "cola": {}}) == esperado
    with pytest.raises(ValueError, match="requests_enviados"):
        extraer_contadores({"bytes_enviados": 10})


def test_contadores_desde_sqlite(tmp_path: Path) -> None:
    """comprueba la lectura de contadores desde las dos formas de tabla.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        crea la tabla contadores de fog-sync (pares nombre y valor) y otra con una columna por
        contador y espera los mismos contadores de ambas.

    retorna:
        nada.
    """
    ruta = tmp_path / "fog.sqlite"
    conexion = sqlite3.connect(ruta)
    conexion.execute("CREATE TABLE contadores (nombre TEXT PRIMARY KEY, valor INTEGER NOT NULL)")
    conexion.executemany(
        "INSERT INTO contadores VALUES (?, ?)",
        [("sync_bytes_enviados", 900), ("sync_requests", 3), ("sync_reintentos", 1)],
    )
    conexion.execute("CREATE TABLE por_columna (bytes_enviados INT, requests_enviados INT)")
    conexion.executemany("INSERT INTO por_columna VALUES (?, ?)", [(100, 1), (900, 3)])
    conexion.commit()
    conexion.close()
    esperado = {"bytes_enviados": 900, "requests_enviados": 3}
    assert leer_metricas_sqlite(ruta, "contadores") == {**esperado, "reintentos": 1}
    assert leer_metricas_sqlite(ruta, "por_columna") == esperado


def test_medicion_real_usa_la_diferencia_de_contadores() -> None:
    """comprueba que la medicion real resta los contadores acumulados.

    parametros:
        ninguno.

    que hace:
        simula dos lecturas de contadores separadas por 1800 s sin esperar de
        verdad y revisa requests, bytes y la normalizacion por hora.

    retorna:
        nada.
    """
    antes = {"bytes_enviados": 1000, "requests_enviados": 10, "lotes_enviados": 10, "reintentos": 1}
    despues = {
        "bytes_enviados": 19000,
        "requests_enviados": 40,
        "lotes_enviados": 40,
        "reintentos": 3,
    }
    lecturas = iter([antes, despues])
    fila = medir_real(lambda: next(lecturas), "lotes", 1800, dormir=lambda _segundos: None)
    assert (fila["fuente"], fila["modo"]) == ("real", "lotes")
    assert (fila["requests"], fila["bytes_totales"], fila["reintentos"]) == (30, 18000, 2)
    assert fila["requests_por_hora"] == 60.0
    assert fila["bytes_por_hora"] == 36000.0


def test_captura_serial_corta_si_el_nodo_deja_de_medir() -> None:
    """comprueba el limite de espera de la captura por serial.

    parametros:
        ninguno.

    que hace:
        entrega dos mediciones y luego lineas vacias sin fin con un reloj que
        avanza 10 s por consulta; espera que la captura corte sola y conserve
        las dos mediciones.

    retorna:
        nada.
    """

    def flujo() -> Iterator[str]:
        """imita un nodo que deja de imprimir mediciones.

        parametros:
            ninguno.

        que hace:
            entrega dos lineas rtt y despues lineas vacias sin fin.

        retorna:
            iterador de lineas.
        """
        yield "rtt seq=1 ms=40"
        yield "rtt seq=2 ms=42"
        while True:
            yield ""

    instantes = iter(range(0, 10_000, 10))
    capturadas = capturar_serial(flujo(), "fog", 200, "KIT_001", 60.0, lambda: next(instantes))
    assert [medicion["seq"] for medicion in capturadas] == [1, 2]


def test_captura_serial_conserva_lo_capturado_al_interrumpir() -> None:
    """comprueba que ctrl+c no descarta las mediciones ya capturadas.

    parametros:
        ninguno.

    que hace:
        usa un flujo que lanza KeyboardInterrupt tras una medicion y espera
        recibir esa medicion en lugar de la excepcion.

    retorna:
        nada.
    """

    def flujo() -> Iterator[str]:
        """imita una captura que el usuario interrumpe.

        parametros:
            ninguno.

        que hace:
            entrega una linea rtt y luego lanza KeyboardInterrupt.

        retorna:
            iterador de lineas.
        """
        yield "rtt seq=7 ms=55"
        raise KeyboardInterrupt

    capturadas = capturar_serial(flujo(), "nube", 200, "KIT_001")
    assert [medicion["rtt_ms"] for medicion in capturadas] == [55]


def test_lectura_final_se_reintenta_antes_de_fallar() -> None:
    """comprueba los reintentos de la lectura final de contadores.

    parametros:
        ninguno.

    que hace:
        una lectura que falla dos veces y luego responde debe devolver los
        contadores tras dos pausas; una que falla siempre debe lanzar el error
        despues de agotar los intentos.

    retorna:
        nada.
    """
    contadores = {"bytes_enviados": 5, "requests_enviados": 1}
    respuestas: list[object] = [httpx.ConnectTimeout("sin respuesta"), OSError("red"), contadores]
    pausas: list[float] = []

    def leer() -> dict[str, int]:
        """entrega la siguiente respuesta preparada.

        parametros:
            ninguno.

        que hace:
            lanza la respuesta si es un error o la devuelve si son contadores.

        retorna:
            los contadores preparados.
        """
        respuesta = respuestas.pop(0)
        if isinstance(respuesta, Exception):
            raise respuesta
        return contadores

    assert leer_con_reintentos(leer, pausas.append, intentos=5, pausa_s=2.0) == contadores
    assert pausas == [2.0, 2.0]
    respuestas.extend(httpx.ConnectError("caido") for _ in range(3))
    with pytest.raises(httpx.ConnectError):
        leer_con_reintentos(leer, pausas.append, intentos=3, pausa_s=2.0)
    assert respuestas == []


def test_medicion_real_sobrevive_a_un_fallo_de_la_lectura_final() -> None:
    """comprueba que un fallo puntual al final no pierde la medicion.

    parametros:
        ninguno.

    que hace:
        la segunda lectura falla una vez y luego responde; la fila debe salir
        con la diferencia de contadores.

    retorna:
        nada.
    """
    antes = {"bytes_enviados": 100, "requests_enviados": 1}
    despues = {"bytes_enviados": 700, "requests_enviados": 4}
    respuestas: list[object] = [antes, httpx.ReadTimeout("lento"), despues]

    def leer() -> dict[str, int]:
        """entrega la siguiente respuesta preparada.

        parametros:
            ninguno.

        que hace:
            lanza la respuesta si es un error o la devuelve si son contadores.

        retorna:
            los contadores de ese momento.
        """
        respuesta = respuestas.pop(0)
        if isinstance(respuesta, Exception):
            raise respuesta
        return respuesta  # type: ignore[return-value]

    fila = medir_real(leer, "crudo", 1800, dormir=lambda _segundos: None)
    assert (fila["requests"], fila["bytes_totales"]) == (3, 600)
