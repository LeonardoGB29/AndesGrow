"""pruebas del bucle de fog-sync.

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    comprueba que las ventanas se cierran sin acumular deriva y que se avisa
    cuando el contador de lotes empieza de cero con la nube configurada.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from comun import config_remota
from comun.almacen import Almacen
from sync.app import main as bucle
from sync.app.cola import Cola
from sync.app.config import Config

from .conftest import RelojFalso


def _config(tmp_path: Path, api_url: str = "") -> Config:
    """arma una configuracion de fog-sync para las pruebas.

    parametros:
        tmp_path: carpeta temporal de pytest.
        api_url: base de la api de la nube; vacio para trabajar sin nube.

    que hace:
        usa ventanas de 60 s y deja el latido en la carpeta temporal.

    retorna:
        la configuracion.
    """
    return Config(
        db_path=str(tmp_path / "fog.db"),
        fog_id="pi-01",
        kits=("KIT_001", "KIT_002", "KIT_003"),
        api_url=api_url,
        api_key="clave-de-prueba",
        ventana_s=60,
        ciclo_s=10,
        ciclos_caida=3,
        modo_experimento="lotes",
        backoff_base_s=2,
        backoff_tope_s=60,
        http_timeout_s=1,
        retencion_horas=72,
        latido_path=tmp_path / "fog-sync.latido",
    )


@pytest.fixture
def monotono(monkeypatch: pytest.MonkeyPatch) -> RelojFalso:
    """reemplaza el reloj monotono del bucle por uno controlado.

    parametros:
        monkeypatch: utilidad para sustituir time.monotonic en el modulo del bucle.

    que hace:
        hace que el sincronizador mida las ventanas con un reloj falso.

    retorna:
        el reloj falso, en segundos.
    """
    reloj = RelojFalso(0.0)
    monkeypatch.setattr(bucle.time, "monotonic", reloj)
    return reloj


def test_las_ventanas_no_acumulan_deriva(
    almacen: Almacen, tmp_path: Path, monotono: RelojFalso
) -> None:
    """cada cierre se programa desde el cierre previsto, no desde que se detecto.

    parametros:
        almacen: base sqlite temporal.
        tmp_path: carpeta temporal de pytest.
        monotono: reloj monotono falso.

    que hace:
        detecta el primer cierre 1.5 s tarde y comprueba que el segundo ocurre
        igual a los 120 s; luego atrasa el bucle varias ventanas y revisa que
        se cierra una sola y se vuelve a anclar.

    retorna:
        nada.
    """
    with httpx.Client() as http:
        sincronizador = bucle.Sincronizador(_config(tmp_path), almacen, http)
        cola = Cola(almacen)
        cierres, esperas = [], []
        for instante in (59.9, 61.5, 119.9, 120.0, 400.0, 401.0, 459.9, 460.0):
            monotono.ahora = instante
            sincronizador.paso()
            cierres.append(cola.contar())
            esperas.append(round(sincronizador.espera_hasta_cierre(), 3))
    assert cierres == [0, 1, 1, 2, 3, 3, 3, 4]
    # la pausa del bucle se acorta para no pasarse del cierre previsto
    assert esperas == [0.1, 2.0, 0.1, 2.0, 2.0, 2.0, 0.1, 2.0]
    assert (tmp_path / "fog-sync.latido").exists()


@pytest.mark.parametrize(
    ("api_url", "lotes_previos", "avisa"),
    [
        ("https://nube.prueba", 0, True),
        ("https://nube.prueba", 7, False),
        ("", 0, False),
    ],
)
def test_aviso_cuando_el_contador_de_lotes_empieza_de_cero(
    almacen: Almacen,
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
    api_url: str,
    lotes_previos: int,
    avisa: bool,
) -> None:
    """con nube configurada y contador en cero se advierte del riesgo de lote_id repetido.

    parametros:
        almacen: base sqlite temporal.
        tmp_path: carpeta temporal de pytest.
        caplog: captura del log de pytest.
        api_url: base de la api configurada.
        lotes_previos: valor del contador de lotes antes de arrancar.
        avisa: si se espera el aviso.

    que hace:
        crea el sincronizador y busca el aviso en el log.

    retorna:
        nada.
    """
    if lotes_previos:
        almacen.fijar_contador("lote", lotes_previos)
    with httpx.Client() as http, caplog.at_level("WARNING", logger="sync.app.main"):
        bucle.Sincronizador(_config(tmp_path, api_url), almacen, http)
    assert any("000001" in registro.getMessage() for registro in caplog.records) == avisa


def test_la_ventana_remota_se_aplica_en_caliente_y_se_revierte(
    almacen: Almacen, tmp_path: Path, monotono: RelojFalso
) -> None:
    """la ventana que fija la nube se usa sin reiniciar y se revierte al quitarla.

    parametros:
        almacen: base sqlite temporal.
        tmp_path: carpeta temporal de pytest.
        monotono: reloj monotono falso.

    que hace:
        guarda una configuracion con ventana de 20 s, avanza el reloj y luego
        guarda otra sin ventana.

    retorna:
        nada; falla si la ventana no cambia a 20 s y vuelve a 60 s tras el cierre previsto.
    """
    with httpx.Client() as http:
        sincronizador = bucle.Sincronizador(_config(tmp_path), almacen, http)
        cola = Cola(almacen)
        config_remota.guardar(almacen, 1, {"ventana_s": 20})
        monotono.ahora = 5.0
        sincronizador.paso()
        monotono.ahora = 25.0
        sincronizador.paso()
        assert cola.contar() == 1

        config_remota.guardar(almacen, 2, {"cultivo": "vid"})
        monotono.ahora = 26.0
        sincronizador.paso()
        monotono.ahora = 45.0
        sincronizador.paso()
        assert cola.contar() == 2
        # el cierre ya programado ocurre; desde ahi la ventana vuelve a ser de 60 s
        monotono.ahora = 104.0
        sincronizador.paso()
        assert cola.contar() == 2
        monotono.ahora = 105.0
        sincronizador.paso()
        assert cola.contar() == 3
