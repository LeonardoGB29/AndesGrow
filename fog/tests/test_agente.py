"""pruebas del agente del control plane del fog.

parametros:
    ninguno (usa las fixtures de conftest.py).

que hace:
    usa una nube, un broker y un gestor de modelo falsos para comprobar que el
    agente aplica la configuracion por nivel, ejecuta cada comando una sola vez,
    solo confirma lo que aplico y envia el latido con el estado del fog.

retorna:
    nada; define las pruebas que ejecuta pytest.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from comun import config_remota
from comun.almacen import Almacen
from control.app.agente import AJUSTE_APLICADOS, Agente
from control.app.config import Config

from .conftest import RelojFalso


class NubeFalsa:
    """cliente de control que responde lo que la prueba le indique.

    parametros:
        ninguno.

    que hace:
        entrega una respuesta guardada y anota las confirmaciones recibidas.

    retorna:
        el cliente falso.
    """

    def __init__(self) -> None:
        """deja la nube sin configuracion ni comandos.

        parametros:
            ninguno.

        que hace:
            inicializa la respuesta y el registro de confirmaciones.

        retorna:
            nada.
        """
        self.config: dict[str, Any] | None = None
        self.comandos: list[dict[str, Any]] = []
        self.responde = True
        self.confirma = True
        self.consultas: list[int] = []
        self.confirmaciones: list[tuple[list[str], dict[str, Any]]] = []

    def consultar(self, espera_s: int) -> dict[str, Any] | None:
        """simula GET /control/{fog_id}.

        parametros:
            espera_s: segundos de espera pedidos.

        que hace:
            devuelve config y comandos, o none si la nube esta caida.

        retorna:
            el cuerpo de la respuesta o none.
        """
        self.consultas.append(espera_s)
        if not self.responde:
            return None
        return {"fog_id": "pi-01", "config": self.config, "comandos": list(self.comandos)}

    def confirmar(self, recibos: list[str], estado: dict[str, Any]) -> bool:
        """simula POST /control/{fog_id}/ack.

        parametros:
            recibos: recibos confirmados.
            estado: estado informado.

        que hace:
            anota la confirmacion si la nube esta disponible.

        retorna:
            true si la nube acepto.
        """
        if self.confirma:
            self.confirmaciones.append((recibos, estado))
        return self.confirma


class BrokerFalso:
    """publicador mqtt que guarda lo publicado.

    parametros:
        ninguno.

    que hace:
        anota los mensajes y puede simular un broker caido.

    retorna:
        el publicador falso.
    """

    def __init__(self) -> None:
        """deja el broker disponible y vacio.

        parametros:
            ninguno.

        que hace:
            inicializa los mensajes y la disponibilidad.

        retorna:
            nada.
        """
        self.disponible = True
        self.mensajes: list[tuple[str, dict[str, Any]]] = []

    def publicar(self, topico: str, carga: str) -> bool:
        """simula la publicacion con qos 1.

        parametros:
            topico: topico mqtt.
            carga: cuerpo del mensaje.

        que hace:
            guarda el mensaje si el broker esta disponible.

        retorna:
            true si se publico.
        """
        if not self.disponible:
            return False
        self.mensajes.append((topico, json.loads(carga)))
        return True


class ModeloFalso:
    """gestor de modelo que cuenta las consultas.

    parametros:
        ninguno.

    que hace:
        anota cuantas veces se pidio revisar la version.

    retorna:
        el gestor falso.
    """

    def __init__(self) -> None:
        """deja el contador en cero.

        parametros:
            ninguno.

        que hace:
            inicializa el contador.

        retorna:
            nada.
        """
        self.revisiones = 0

    def revisar(self) -> bool:
        """simula la consulta de version.

        parametros:
            ninguno.

        que hace:
            suma una revision.

        retorna:
            false: nunca instala un modelo.
        """
        self.revisiones += 1
        return False


class Entorno:
    """agrupa el agente con sus dobles de prueba.

    parametros:
        agente: agente bajo prueba.
        nube: nube falsa.
        broker: broker falso.
        modelo: gestor de modelo falso.
        almacen: base sqlite temporal.
        reloj: reloj monotono falso.

    que hace:
        da acceso a todo desde una sola fixture.

    retorna:
        el entorno armado.
    """

    def __init__(
        self,
        agente: Agente,
        nube: NubeFalsa,
        broker: BrokerFalso,
        modelo: ModeloFalso,
        almacen: Almacen,
        reloj: RelojFalso,
    ) -> None:
        """guarda las piezas.

        parametros:
            agente: agente bajo prueba.
            nube: nube falsa.
            broker: broker falso.
            modelo: gestor de modelo falso.
            almacen: base sqlite temporal.
            reloj: reloj monotono falso.

        que hace:
            asigna los atributos.

        retorna:
            nada.
        """
        self.agente, self.nube, self.broker = agente, nube, broker
        self.modelo, self.almacen, self.reloj = modelo, almacen, reloj


def _config(tmp_path: Path) -> Config:
    """arma una configuracion de fog-control para las pruebas.

    parametros:
        tmp_path: carpeta temporal de pytest.

    que hace:
        usa latido de 60 s y consulta del modelo cada hora.

    retorna:
        la configuracion.
    """
    return Config(
        db_path=str(tmp_path / "fog.db"),
        model_path=tmp_path / "modelo.pkl",
        fog_id="pi-01",
        kits=("KIT_001", "KIT_002"),
        api_url="https://nube.prueba",
        api_key="clave",
        mqtt_host="localhost",
        mqtt_port=1883,
        espera_s=10,
        http_timeout_s=20,
        latido_s=60,
        intervalo_modelo_s=3600,
        backoff_base_s=2,
        backoff_tope_s=60,
        latido_path=tmp_path / "fog-control.latido",
    )


@pytest.fixture
def entorno(almacen: Almacen, tmp_path: Path) -> Entorno:
    """arma el agente con una nube, un broker y un modelo falsos.

    parametros:
        almacen: base sqlite temporal.
        tmp_path: carpeta temporal de pytest.

    que hace:
        crea los dobles y un reloj monotono falso.

    retorna:
        el entorno.
    """
    nube, broker, modelo, reloj = NubeFalsa(), BrokerFalso(), ModeloFalso(), RelojFalso(0.0)
    agente = Agente(_config(tmp_path), almacen, nube, modelo, broker, reloj)  # type: ignore[arg-type]
    return Entorno(agente, nube, broker, modelo, almacen, reloj)


def _riego(id_comando: str = "c1", id_kit: str = "KIT_001", minutos: int = 12) -> dict[str, Any]:
    """arma un comando de riego manual como lo entrega la nube.

    parametros:
        id_comando: id unico del comando.
        id_kit: kit destinatario.
        minutos: duracion del riego.

    que hace:
        agrega un recibo derivado del id.

    retorna:
        el comando.
    """
    return {
        "recibo": f"recibo-{id_comando}",
        "id": id_comando,
        "tipo": "riego_manual",
        "fog_id": "pi-01",
        "id_kit": id_kit,
        "minutos": minutos,
        "creado": "2026-12-01T15:16:02Z",
    }


def test_aplica_la_configuracion_nueva_y_la_informa(entorno: Entorno) -> None:
    """una version nueva se valida, se guarda y se reporta en el latido.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        entrega la configuracion 2 y consulta una vez.

    retorna:
        nada; falla si no se guarda o si el latido no lleva la version.
    """
    entorno.nube.config = {"version": 2, "cultivo": "vid", "ventana_s": 30}

    assert entorno.agente.paso() is True

    assert config_remota.leer(entorno.almacen) == config_remota.ConfigRemota(
        version=2, cultivo="vid", ventana_s=30
    )
    assert entorno.almacen.contador("control_config_aplicadas") == 1
    ((recibos, estado),) = entorno.nube.confirmaciones
    assert recibos == []
    assert estado == {"config_version": 2, "modelo_version": None}
    assert entorno.nube.consultas == [10]


def test_la_misma_version_no_se_vuelve_a_aplicar(entorno: Entorno) -> None:
    """repetir la consulta con la misma version no reescribe nada.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        consulta dos veces con la configuracion 2.

    retorna:
        nada; falla si el contador de aplicadas pasa de 1.
    """
    entorno.nube.config = {"version": 2, "cultivo": "vid"}
    entorno.agente.paso()
    entorno.agente.paso()

    assert entorno.almacen.contador("control_config_aplicadas") == 1


def test_un_fog_que_estuvo_apagado_converge_sin_comandos(entorno: Entorno) -> None:
    """la configuracion se aplica por nivel: no depende de haber visto el aviso.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        la nube esta en la version 9 y no hay ningun comando en la cola.

    retorna:
        nada; falla si el fog no queda en la version 9.
    """
    entorno.nube.config = {"version": 9, "ventana_s": 120}

    entorno.agente.paso()

    assert config_remota.version_guardada(entorno.almacen) == 9


def test_una_version_distinta_aunque_sea_menor_se_aplica(entorno: Entorno) -> None:
    """si la nube reinicia sus versiones, el fog sigue a la nube y no a su memoria.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        aplica la version 5 y despues la 1.

    retorna:
        nada; falla si el fog se queda en la 5.
    """
    entorno.nube.config = {"version": 5, "cultivo": "vid"}
    entorno.agente.paso()
    entorno.nube.config = {"version": 1, "cultivo": "palta"}
    entorno.agente.paso()

    assert config_remota.leer(entorno.almacen) == config_remota.ConfigRemota(
        version=1, cultivo="palta"
    )


@pytest.mark.parametrize(
    "remota",
    [
        {"version": 3, "cultivo": "maiz"},
        {"version": 3, "ventana_s": 5},
        {"version": 3, "umbral": 1},
        {"version": 3},
        {"version": "3", "cultivo": "vid"},
        {"cultivo": "vid"},
        "texto",
    ],
)
def test_una_configuracion_invalida_no_se_guarda(entorno: Entorno, remota: object) -> None:
    """el fog no confia en lo que recibe: lo invalido se ignora.

    parametros:
        entorno: agente con sus dobles.
        remota: configuracion defectuosa.

    que hace:
        la entrega y consulta una vez.

    retorna:
        nada; falla si se guarda algo.
    """
    entorno.nube.config = remota  # type: ignore[assignment]

    assert entorno.agente.paso() is True

    assert config_remota.version_guardada(entorno.almacen) == 0
    assert config_remota.leer(entorno.almacen) is None


def test_riego_manual_publica_la_orden_y_se_confirma(entorno: Entorno) -> None:
    """un comando de riego manual sale por mqtt y se confirma.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        entrega un riego de 12 minutos para KIT_001.

    retorna:
        nada; falla si la orden no cumple la seccion 4 del contrato o no se confirma.
    """
    entorno.nube.comandos = [_riego()]

    entorno.agente.paso()

    ((topico, orden),) = entorno.broker.mensajes
    assert topico == "andesgrow/KIT_001/orden"
    assert {k: v for k, v in orden.items() if k != "ts_decision_ms"} == {
        "id_kit": "KIT_001",
        "accion": "regar",
        "minutos": 12,
        "estado_hidrico": "bajo",
        "seq_ref": 0,
    }
    assert orden["ts_decision_ms"] > 0
    assert entorno.almacen.contador("ordenes_manuales") == 1
    assert entorno.nube.confirmaciones[0][0] == ["recibo-c1"]


def test_un_comando_repetido_no_riega_dos_veces(entorno: Entorno) -> None:
    """si la nube entrega otra vez un comando ya aplicado, solo se confirma.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        entrega el mismo comando (mismo id, otro recibo) en dos consultas.

    retorna:
        nada; falla si se publica dos veces o si no se confirma el segundo recibo.
    """
    entorno.nube.comandos = [_riego("c1")]
    entorno.agente.paso()
    entorno.nube.comandos = [{**_riego("c1"), "recibo": "recibo-nuevo"}]
    entorno.agente.paso()

    assert len(entorno.broker.mensajes) == 1
    assert entorno.nube.confirmaciones[-1][0] == ["recibo-nuevo"]


def test_si_el_broker_cae_el_comando_no_se_confirma_y_se_reintenta(entorno: Entorno) -> None:
    """un riego que no pudo salir reaparece en la cola y se aplica cuando vuelve el broker.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        entrega el comando con el broker caido y luego con el broker disponible.

    retorna:
        nada; falla si se confirma sin publicar o si no se publica al volver.
    """
    entorno.broker.disponible = False
    entorno.nube.comandos = [_riego()]
    entorno.agente.paso()

    assert entorno.broker.mensajes == []
    assert all(recibos == [] for recibos, _ in entorno.nube.confirmaciones)
    assert json.loads(entorno.almacen.ajuste(AJUSTE_APLICADOS) or "[]") == []

    entorno.broker.disponible = True
    entorno.agente.paso()

    assert len(entorno.broker.mensajes) == 1
    assert entorno.nube.confirmaciones[-1][0] == ["recibo-c1"]


@pytest.mark.parametrize(
    "cambios",
    [
        {"id_kit": "KIT_009"},
        {"id_kit": "ALERTAS"},
        {"minutos": 0},
        {"minutos": 61},
        {"minutos": "12"},
        {"minutos": True},
    ],
)
def test_riego_invalido_se_descarta_y_se_confirma(
    entorno: Entorno, cambios: dict[str, Any]
) -> None:
    """un comando con kit ajeno o duracion fuera de rango no sale, pero tampoco se reintenta.

    parametros:
        entorno: agente con sus dobles.
        cambios: campos invalidos del comando.

    que hace:
        entrega el comando defectuoso.

    retorna:
        nada; falla si se publica algo o si queda sin confirmar.
    """
    entorno.nube.comandos = [{**_riego(), **cambios}]

    entorno.agente.paso()

    assert entorno.broker.mensajes == []
    assert entorno.nube.confirmaciones[0][0] == ["recibo-c1"]


def test_comando_modelo_adelanta_la_consulta_de_version(entorno: Entorno) -> None:
    """el aviso de modelo nuevo dispara la revision sin esperar la hora.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        hace una vuelta (revision inicial) y otra con el comando modelo.

    retorna:
        nada; falla si no hay una segunda revision o si no se confirma.
    """
    entorno.agente.paso()
    assert entorno.modelo.revisiones == 1
    entorno.nube.comandos = [
        {"recibo": "r-modelo", "id": "m1", "tipo": "modelo", "fog_id": "*", "creado": "z"}
    ]

    entorno.agente.paso()

    assert entorno.modelo.revisiones == 2
    assert entorno.nube.confirmaciones[-1][0] == ["r-modelo"]


def test_comandos_config_y_desconocidos_se_confirman_sin_efectos(entorno: Entorno) -> None:
    """el aviso de config no hace nada propio y un tipo desconocido no se queda en la cola.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        entrega un comando config y otro de un tipo que el fog no conoce.

    retorna:
        nada; falla si alguno no se confirma o si publica algo.
    """
    entorno.nube.comandos = [
        {"recibo": "r1", "id": "a", "tipo": "config", "version": 4, "creado": "1"},
        {"recibo": "r2", "id": "b", "tipo": "reiniciar", "creado": "2"},
    ]

    entorno.agente.paso()

    assert entorno.broker.mensajes == []
    assert entorno.nube.confirmaciones[0][0] == ["r1", "r2"]


def test_los_comandos_se_aplican_en_orden_de_creacion(entorno: Entorno) -> None:
    """si la nube los entrega desordenados, el fog respeta el orden en que se crearon.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        entrega dos riegos con las fechas invertidas.

    retorna:
        nada; falla si el orden de salida no es el de creacion.
    """
    nuevo = {**_riego("c2", "KIT_002", 5), "creado": "2026-12-01T15:17:00Z"}
    viejo = {**_riego("c1", "KIT_001", 5), "creado": "2026-12-01T15:16:00Z"}
    entorno.nube.comandos = [nuevo, viejo]

    entorno.agente.paso()

    assert [topico for topico, _ in entorno.broker.mensajes] == [
        "andesgrow/KIT_001/orden",
        "andesgrow/KIT_002/orden",
    ]


def test_el_latido_se_envia_cada_cierto_tiempo(entorno: Entorno) -> None:
    """sin comandos el fog confirma al arrancar y despues solo cada CONTROL_LATIDO_S.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        consulta en los segundos 0, 30 y 61.

    retorna:
        nada; falla si el numero de confirmaciones no es 1, 1 y 2.
    """
    totales = []
    for instante in (0.0, 30.0, 61.0):
        entorno.reloj.ahora = instante
        entorno.agente.paso()
        totales.append(len(entorno.nube.confirmaciones))

    assert totales == [1, 1, 2]


def test_si_la_confirmacion_falla_se_reintenta_en_la_siguiente_vuelta(entorno: Entorno) -> None:
    """un latido que no llego a la nube no cuenta como enviado.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        falla la primera confirmacion y deja que la segunda funcione.

    retorna:
        nada; falla si no se reintenta de inmediato.
    """
    entorno.nube.confirma = False
    entorno.agente.paso()
    entorno.nube.confirma = True
    entorno.agente.paso()

    assert len(entorno.nube.confirmaciones) == 1


def test_sin_respuesta_de_la_nube_el_paso_falla_sin_efectos(entorno: Entorno) -> None:
    """con la nube caida el agente no aplica ni confirma nada y pide backoff.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        consulta con la nube sin responder.

    retorna:
        nada; falla si devuelve true o si deja rastros.
    """
    entorno.nube.responde = False
    entorno.nube.comandos = [_riego()]

    assert entorno.agente.paso() is False

    assert entorno.broker.mensajes == []
    assert entorno.nube.confirmaciones == []
    assert entorno.modelo.revisiones == 0


def test_el_modelo_se_revisa_una_vez_por_intervalo(entorno: Entorno) -> None:
    """la consulta periodica de version respeta INTERVALO_MODELO_S.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        hace vueltas en los segundos 0, 100, 3599 y 3601.

    retorna:
        nada; falla si las revisiones no son 1, 1, 1 y 2.
    """
    revisiones = []
    for instante in (0.0, 100.0, 3599.0, 3601.0):
        entorno.reloj.ahora = instante
        entorno.agente.paso()
        revisiones.append(entorno.modelo.revisiones)

    assert revisiones == [1, 1, 1, 2]


def test_solo_se_recuerdan_los_ultimos_100_comandos(entorno: Entorno) -> None:
    """el registro de ids aplicados no crece sin limite.

    parametros:
        entorno: agente con sus dobles.

    que hace:
        aplica 105 comandos, de 10 en 10.

    retorna:
        nada; falla si quedan mas de 100 ids o si se perdio el mas reciente.
    """
    for numero in range(105):
        entorno.nube.comandos = [_riego(f"c{numero:03d}")]
        entorno.agente.paso()

    ids = json.loads(entorno.almacen.ajuste(AJUSTE_APLICADOS) or "[]")
    assert len(ids) == 100
    assert ids[-1] == "c104"
