"""tests del simulador contra el servidor de prueba local.

parametros:
    ninguno (modulo de tests de pytest).

que hace:
    corre niveles pequenos del simulador contra el servidor local y revisa
    codigos, identificadores, el csv y el resumen por nivel.

retorna:
    nada.
"""

from __future__ import annotations

import asyncio
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from conftest import API_KEY_PRUEBA

import simulador
from comun import leer_csv
from mensajes import armar_lote, serializar, validar_lote
from servidor_mock import ServidorMock
from simulador import (
    COLUMNAS_CSV,
    KITS_DE_PRUEBA,
    Configuracion,
    FogVirtual,
    Resultado,
    Series,
    ejecutar_nivel,
    main,
    renombrar_kits,
    resumir_nivel,
)

CIERRE = datetime(2026, 12, 1, 10, 16, 0)
CABECERAS = {"x-api-key": API_KEY_PRUEBA}


def configuracion(url: str) -> Configuracion:
    """arma una configuracion corta para los tests.

    parametros:
        url: url base del servidor de prueba.

    que hace:
        fija un nivel de un segundo con lotes cada 0.4 segundos.

    retorna:
        la configuracion.
    """
    return Configuracion(
        api_url=url,
        api_key=API_KEY_PRUEBA,
        intervalo=0.4,
        duracion=1.0,
        ventana_s=60,
        max_conexiones=10,
        timeout_s=5.0,
        escalonado=0.2,
        corrida="test01",
    )


def correr_nivel(nivel: int, series: Series, config: Configuracion) -> list[Resultado]:
    """corre un nivel y devuelve sus envios.

    parametros:
        nivel: cantidad de fogs virtuales.
        series: filas del dataset por id_kit.
        config: configuracion de la corrida.

    que hace:
        crea la lista compartida, ejecuta el nivel y la devuelve llena.

    retorna:
        los resultados de todos los envios del nivel.
    """
    resultados: list[Resultado] = []
    asyncio.run(ejecutar_nivel(nivel, series, config, resultados))
    return resultados


def test_nivel_contra_mock_responde_200(mock: tuple[ServidorMock, str], series: Series) -> None:
    """comprueba un nivel de 5 fogs contra el servidor de prueba.

    parametros:
        mock: fixture con el servidor y su url.
        series: fixture con las filas de los tres kits.

    que hace:
        corre el nivel y espera 3 lotes por fog, todos con 200, con lote_id
        unicos que empiezan con el fog_id y registrados en el servidor.

    retorna:
        nada.
    """
    servidor, url = mock
    resultados = correr_nivel(5, series, configuracion(url))
    assert len(resultados) == 15
    assert {resultado.codigo for resultado in resultados} == {"200"}
    lotes = {resultado.lote_id for resultado in resultados}
    assert len(lotes) == 15
    assert lotes == servidor.lotes_vistos
    for resultado in resultados:
        assert resultado.fog.startswith("sim-test01-5-")
        assert resultado.lote_id.startswith(f"{resultado.fog}-")
        assert resultado.latencia_ms > 0


def test_mock_responde_409_al_lote_repetido(mock: tuple[ServidorMock, str], series: Series) -> None:
    """comprueba la idempotencia del servidor de prueba.

    parametros:
        mock: fixture con el servidor y su url.
        series: fixture con las filas de los tres kits.

    que hace:
        envia dos veces el mismo lote y revisa 200 y luego 409 con el cuerpo
        del contrato.

    retorna:
        nada.
    """
    _, url = mock
    cuerpo = serializar(FogVirtual("pi-99", series, 0, 60).siguiente_lote(CIERRE))
    primera = httpx.post(f"{url}/lotes", content=cuerpo, headers=CABECERAS)
    segunda = httpx.post(f"{url}/lotes", content=cuerpo, headers=CABECERAS)
    assert primera.status_code == 200
    assert primera.json() == {"ok": True, "lote_id": "pi-99-000001", "duplicado": False}
    assert segunda.status_code == 409
    assert segunda.json() == {"ok": True, "lote_id": "pi-99-000001", "duplicado": True}


def test_mock_rechaza_clave_y_cuerpo_invalidos(mock: tuple[ServidorMock, str]) -> None:
    """comprueba los codigos de error del servidor de prueba.

    parametros:
        mock: fixture con el servidor y su url.

    que hace:
        espera 401 sin clave, 400 con json roto o lote incompleto y 404 en
        otra ruta.

    retorna:
        nada.
    """
    _, url = mock
    incompleto = armar_lote("pi-01", 1, {"KIT_001": []}, CIERRE)
    del incompleto["kits"]
    assert httpx.post(f"{url}/lotes", content=b"{}").status_code == 401
    assert httpx.post(f"{url}/lotes", content=b"{", headers=CABECERAS).status_code == 400
    respuesta = httpx.post(f"{url}/lotes", content=serializar(incompleto), headers=CABECERAS)
    assert respuesta.status_code == 400
    assert "error" in respuesta.json()
    assert httpx.post(f"{url}/otra", content=b"{}", headers=CABECERAS).status_code == 404


def test_error_de_red_se_registra_con_su_nombre(series: Series) -> None:
    """comprueba que un destino caido no detiene el simulador.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        apunta a un puerto cerrado y espera que cada envio quede registrado
        con el nombre del error en lugar de un codigo http.

    retorna:
        nada.
    """
    resultados = correr_nivel(2, series, configuracion("http://127.0.0.1:9"))
    assert resultados
    assert all(not resultado.codigo.isdigit() for resultado in resultados)
    assert resumir_nivel(2, resultados)["exito"] == 0


def test_fog_virtual_avanza_contador_y_ventana(series: Series) -> None:
    """comprueba que un fog virtual no repite lotes ni ventanas.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        pide dos lotes seguidos y revisa contadores consecutivos, validez y
        que los promedios cambian porque la ventana avanza.

    retorna:
        nada.
    """
    fog = FogVirtual("pi-07", series, 100, 60)
    primero, segundo = fog.siguiente_lote(CIERRE), fog.siguiente_lote(CIERRE)
    assert (primero["lote_id"], segundo["lote_id"]) == ("pi-07-000001", "pi-07-000002")
    assert validar_lote(primero) == []
    assert validar_lote(segundo) == []
    assert primero["kits"] != segundo["kits"]


def test_resumen_cuenta_exitos_y_percentiles() -> None:
    """comprueba el resumen por nivel con resultados conocidos.

    parametros:
        ninguno.

    que hace:
        mezcla 200, 409, 500 y un error de red y revisa conteos y percentiles
        (el error de red no entra en la latencia).

    retorna:
        nada.
    """
    codigos = [("200", 10.0), ("409", 20.0), ("500", 30.0), ("ConnectError", 999.0)]
    resultados = [
        Resultado("2026-12-01T15:16:00.000+00:00", 4, "f", f"f-{i:06d}", codigo, latencia)
        for i, (codigo, latencia) in enumerate(codigos)
    ]
    resumen = resumir_nivel(4, resultados)
    assert (resumen["requests"], resumen["exito"], resumen["exito_pct"]) == (4, 2, 50.0)
    assert resumen["p50_ms"] == 20.0
    assert resumen["p99_ms"] <= 30.0


def test_main_con_mock_escribe_el_csv(tmp_path: Path) -> None:
    """comprueba la linea de comandos completa en modo mock.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        corre dos niveles cortos con --mock y revisa las columnas del csv, los
        niveles presentes y que todos los codigos son 200.

    retorna:
        nada.
    """
    salida = tmp_path / "e4.csv"
    argumentos = ["--fogs", "2", "4", "--duracion", "1", "--intervalo", "0.5", "--mock"]
    assert main([*argumentos, "--salida", str(salida)]) == 0
    filas = leer_csv(salida)
    assert list(filas[0]) == COLUMNAS_CSV
    assert {fila["nivel"] for fila in filas} == {"2", "4"}
    assert {fila["codigo"] for fila in filas} == {"200"}
    assert len(filas) == (2 + 4) * 2


def test_kits_de_prueba_no_usan_los_de_la_parcela(series: Series) -> None:
    """comprueba que la carga no usa los identificadores de la parcela real.

    parametros:
        series: fixture con las filas de los tres kits.

    que hace:
        renombra las series con los kits de prueba y revisa que el lote sigue
        siendo valido, lleva solo esos identificadores y conserva las medidas.

    retorna:
        nada.
    """
    renombradas = renombrar_kits(series, KITS_DE_PRUEBA)
    lote = FogVirtual("pi-08", renombradas, 0, 60).siguiente_lote(CIERRE)
    original = FogVirtual("pi-08", series, 0, 60).siguiente_lote(CIERRE)
    assert validar_lote(lote) == []
    assert [kit["id_kit"] for kit in lote["kits"]] == list(KITS_DE_PRUEBA)
    assert not set(KITS_DE_PRUEBA) & set(series)
    sin_id = [{c: v for c, v in kit.items() if c != "id_kit"} for kit in lote["kits"]]
    assert sin_id == [{c: v for c, v in kit.items() if c != "id_kit"} for kit in original["kits"]]


@pytest.mark.parametrize(
    "kits",
    [["KIT_901", "KIT_902"], ["KIT_901", "KIT_901", "KIT_903"], ["KIT_901", "KIT_902", "kit3"]],
)
def test_renombrar_kits_rechaza_identificadores_invalidos(series: Series, kits: list[str]) -> None:
    """comprueba la validacion de los identificadores de kit.

    parametros:
        series: fixture con las filas de los tres kits.
        kits: identificadores a probar (faltantes, repetidos o mal formados).

    que hace:
        espera ValueError en los tres casos.

    retorna:
        nada.
    """
    with pytest.raises(ValueError, match="kit"):
        renombrar_kits(series, kits)


@pytest.mark.parametrize(
    "extra",
    [
        ["--fogs", "0"],
        ["--fogs", "5", "5"],
        ["--fogs", "2", "--intervalo", "0"],
        ["--fogs", "2", "--intervalo", "-1"],
        ["--fogs", "2", "--duracion", "0"],
        ["--fogs", "2", "--ventana-s", "0"],
        ["--fogs", "2", "--max-conexiones", "0"],
        ["--fogs", "2", "--timeout", "0"],
        ["--fogs", "2", "--escalonado", "-1"],
        ["--fogs", "2", "--kits", "KIT_901", "KIT_902", "otro"],
    ],
)
def test_main_rechaza_argumentos_que_cuelgan(tmp_path: Path, extra: list[str]) -> None:
    """comprueba que los argumentos invalidos se rechazan antes de correr.

    parametros:
        tmp_path: carpeta temporal de pytest.
        extra: argumentos con un valor invalido.

    que hace:
        espera la salida de error de argparse (codigo 2) y que no se cree el csv.

    retorna:
        nada.
    """
    salida = tmp_path / "e4.csv"
    with pytest.raises(SystemExit) as salida_error:
        main(["--mock", "--salida", str(salida), *extra])
    assert salida_error.value.code == 2
    assert not salida.exists()


def test_main_guarda_los_niveles_terminados_si_se_interrumpe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """comprueba que una interrupcion no pierde los envios ya hechos.

    parametros:
        tmp_path: carpeta temporal de pytest.
        monkeypatch: fixture de pytest para reemplazar funciones.

    que hace:
        hace que el segundo nivel se interrumpa como un ctrl+c y espera el
        codigo 130 y el csv con todos los envios del primer nivel.

    retorna:
        nada.
    """
    original = simulador.ejecutar_nivel

    async def nivel_que_se_interrumpe(
        nivel: int, series: Series, config: Configuracion, resultados: list[Resultado]
    ) -> None:
        """corre el nivel 2 normal e interrumpe cualquier otro.

        parametros:
            nivel: cantidad de fogs virtuales.
            series: filas del dataset por id_kit.
            config: configuracion de la corrida.
            resultados: lista compartida de la corrida.

        que hace:
            delega en la funcion real para el nivel 2 y lanza KeyboardInterrupt
            en los demas.

        retorna:
            nada.
        """
        if nivel != 2:
            raise KeyboardInterrupt
        await original(nivel, series, config, resultados)

    monkeypatch.setattr(simulador, "ejecutar_nivel", nivel_que_se_interrumpe)
    salida = tmp_path / "e4.csv"
    argumentos = ["--fogs", "2", "4", "--duracion", "1", "--intervalo", "0.5", "--mock"]
    assert main([*argumentos, "--salida", str(salida)]) == 130
    filas = leer_csv(salida)
    assert {fila["nivel"] for fila in filas} == {"2"}
    assert len(filas) == 2 * 2
