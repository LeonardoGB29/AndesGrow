"""pruebas del modelo: recarga en caliente y descarga desde la nube.

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    comprueba la recarga por mtime, el entrenamiento del primer arranque y la
    descarga atomica del modelo desde una nube falsa.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx
import joblib
import pytest
from sklearn.ensemble import RandomForestRegressor

from comun.almacen import Almacen
from control.app.modelo_remoto import ModeloRemoto
from inferencia.app import model

API = "https://nube.prueba"
URL_PKL = "https://bucket.prueba/modelos/riego_temporal_rf.pkl?firma=abc"


@pytest.fixture
def ruta_modelo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """apunta MODEL_PATH a una carpeta temporal y olvida el modelo en memoria.

    parametros:
        tmp_path: carpeta temporal de pytest.
        monkeypatch: utilidad para cambiar el entorno y el estado del modulo.

    que hace:
        aisla la prueba del modelo real del desarrollador.

    retorna:
        la ruta temporal del .pkl.
    """
    ruta = tmp_path / "riego_temporal_rf.pkl"
    monkeypatch.setenv("MODEL_PATH", str(ruta))
    monkeypatch.setattr(model, "_modelo", None)
    monkeypatch.setattr(model, "_marca_cargada", None)
    return ruta


def _instalar(modelo: object, ruta: Path, marca_ns: int) -> None:
    """deja un archivo de modelo con un mtime conocido.

    parametros:
        modelo: objeto a serializar.
        ruta: destino del .pkl.
        marca_ns: mtime a fijar, en nanosegundos.

    que hace:
        escribe el archivo y fija su fecha de modificacion.

    retorna:
        nada.
    """
    joblib.dump(modelo, ruta)
    os.utime(ruta, ns=(marca_ns, marca_ns))


def test_modelo_se_recarga_cuando_cambia_el_archivo(
    ruta_modelo: Path, bosque_pequeno: RandomForestRegressor
) -> None:
    """get_modelo recarga el .pkl cuando cambia su mtime y conserva el anterior si es invalido.

    parametros:
        ruta_modelo: ruta temporal del modelo.
        bosque_pequeno: modelo pequeno ya entrenado.

    que hace:
        instala un modelo, luego otro distinto y por ultimo un archivo
        incompatible, consultando get_modelo en cada paso.

    retorna:
        nada.
    """
    _instalar(bosque_pequeno, ruta_modelo, 1_000_000_000)
    primero = model.get_modelo()
    assert len(primero.estimators_) == 8
    assert model.get_modelo() is primero

    nuevo = RandomForestRegressor(n_estimators=3, random_state=1).fit(*model.generar_datos(40))
    _instalar(nuevo, ruta_modelo, 2_000_000_000)
    recargado = model.get_modelo()
    assert recargado is not primero and len(recargado.estimators_) == 3

    _instalar({"no": "es un modelo"}, ruta_modelo, 3_000_000_000)
    assert model.get_modelo() is recargado


def test_entrenamiento_inicial_no_pisa_un_modelo_descargado(
    ruta_modelo: Path, bosque_pequeno: RandomForestRegressor, monkeypatch: pytest.MonkeyPatch
) -> None:
    """si fog-sync deja un modelo mientras se entrena el primero, se usa el descargado.

    parametros:
        ruta_modelo: ruta temporal del modelo, todavia sin archivo.
        bosque_pequeno: modelo pequeno ya entrenado, que hace de modelo de la nube.
        monkeypatch: utilidad para sustituir el entrenamiento.

    que hace:
        reemplaza el entrenamiento por uno que, antes de terminar, instala en
        MODEL_PATH el modelo de la nube, y pide el modelo vigente.

    retorna:
        nada.
    """
    local = RandomForestRegressor(n_estimators=3, random_state=1).fit(*model.generar_datos(40))

    def entrenar_con_descarga() -> RandomForestRegressor:
        """simula un entrenamiento durante el cual llega el modelo de la nube.

        parametros:
            ninguno.

        que hace:
            instala el modelo de 8 arboles en MODEL_PATH y devuelve el local de 3.

        retorna:
            el modelo local recien entrenado.
        """
        _instalar(bosque_pequeno, ruta_modelo, 5_000_000_000)
        return local

    monkeypatch.setattr(model, "_ajustar", entrenar_con_descarga)
    vigente = model.get_modelo()
    assert len(vigente.estimators_) == 8
    assert len(joblib.load(ruta_modelo).estimators_) == 8
    assert model.get_modelo() is vigente


def test_entrenamiento_inicial_guarda_el_modelo_si_no_hay_otro(
    ruta_modelo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """sin .pkl en el volumen el primer arranque entrena y deja el archivo.

    parametros:
        ruta_modelo: ruta temporal del modelo, todavia sin archivo.
        monkeypatch: utilidad para sustituir el entrenamiento por uno pequeno.

    que hace:
        pide el modelo vigente con un entrenamiento de 3 arboles.

    retorna:
        nada.
    """
    local = RandomForestRegressor(n_estimators=3, random_state=1).fit(*model.generar_datos(40))
    monkeypatch.setattr(model, "_ajustar", lambda: local)
    assert model.get_modelo() is local
    assert len(joblib.load(ruta_modelo).estimators_) == 3
    assert [p.name for p in ruta_modelo.parent.iterdir() if p.suffix == ".tmp"] == []


def _nube_con_modelo(version: str | None, contenido: bytes, tamano: int | None) -> httpx.Client:
    """crea un cliente http cuya nube falsa publica un modelo.

    parametros:
        version: version que informa get /modelo/version (none si no hay modelo).
        contenido: bytes que entrega la url prefirmada.
        tamano: tamano que declara la nube.

    que hace:
        responde la consulta de version y la descarga del archivo.

    retorna:
        cliente httpx con transporte simulado.
    """

    def manejar(request: httpx.Request) -> httpx.Response:
        """atiende las dos peticiones del gestor de modelo.

        parametros:
            request: peticion recibida.

        que hace:
            distingue la consulta de version de la descarga por el host.

        retorna:
            la respuesta http.
        """
        if request.url.host == "nube.prueba":
            url = URL_PKL if version else None
            return httpx.Response(
                200, json={"version": version, "url": url, "tamano_bytes": tamano}
            )
        return httpx.Response(200, content=contenido)

    return httpx.Client(transport=httpx.MockTransport(manejar))


def test_descarga_el_modelo_cuando_cambia_la_version(almacen: Almacen, tmp_path: Path) -> None:
    """descarga y reemplaza el modelo solo cuando la version de la nube cambia.

    parametros:
        almacen: base sqlite temporal.
        tmp_path: carpeta temporal de pytest.

    que hace:
        revisa dos veces la misma version y luego una nueva.

    retorna:
        nada.
    """
    ruta = tmp_path / "datos" / "riego_temporal_rf.pkl"
    remoto = ModeloRemoto(API, ruta, almacen, _nube_con_modelo("v1", b"modelo-uno", 10))
    assert remoto.revisar()
    assert ruta.read_bytes() == b"modelo-uno"
    assert almacen.ajuste("modelo_version") == "v1"
    assert not remoto.revisar()

    remoto = ModeloRemoto(API, ruta, almacen, _nube_con_modelo("v2", b"modelo-dos!", 11))
    assert remoto.revisar()
    assert ruta.read_bytes() == b"modelo-dos!"
    assert sorted(p.name for p in ruta.parent.iterdir()) == ["riego_temporal_rf.pkl"]


def test_descarga_incompleta_conserva_el_modelo_anterior(almacen: Almacen, tmp_path: Path) -> None:
    """si el tamano no coincide o no hay modelo en la nube, el archivo local no cambia.

    parametros:
        almacen: base sqlite temporal.
        tmp_path: carpeta temporal de pytest.

    que hace:
        intenta una descarga truncada y una respuesta sin version.

    retorna:
        nada.
    """
    ruta = tmp_path / "riego_temporal_rf.pkl"
    ruta.write_bytes(b"modelo-vigente")
    truncado = ModeloRemoto(API, ruta, almacen, _nube_con_modelo("v9", b"corto", 999))
    sin_modelo = ModeloRemoto(API, ruta, almacen, _nube_con_modelo(None, b"", None))
    assert not truncado.revisar()
    assert not sin_modelo.revisar()
    assert ruta.read_bytes() == b"modelo-vigente"
    assert almacen.ajuste("modelo_version") is None
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".tmp"] == []
