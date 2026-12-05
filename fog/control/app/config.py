"""configuracion de fog-control leida de variables de entorno.

parametros:
    ninguno (se configura con las variables de fog/.env.example).

que hace:
    lee las variables de entorno de fog-control, aplica los valores por defecto y
    las entrega como un objeto inmutable.

retorna:
    nada; define la clase config y la funcion cargar.
"""

from __future__ import annotations

import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from comun.almacen import ruta_predeterminada

KITS_PREDETERMINADOS = "KIT_001,KIT_002,KIT_003"


@dataclass(frozen=True)
class Config:
    """valores de configuracion de fog-control.

    parametros:
        db_path: archivo sqlite compartido con el data plane.
        model_path: ruta donde se deja el modelo descargado.
        fog_id: identificador de este nodo fog (debe estar en fog_ids de terraform).
        kits: kits de la parcela; solo a ellos se les puede mandar riego manual.
        api_url: base de la api de la nube; vacio para trabajar sin nube.
        api_key: clave para el header x-api-key.
        mqtt_host: host del broker mosquitto.
        mqtt_port: puerto del broker.
        espera_s: segundos que la nube retiene la consulta esperando comandos (0 a 10).
        http_timeout_s: tiempo maximo de espera de la nube (mayor que espera_s).
        latido_s: segundos entre confirmaciones que informan el estado a la nube.
        intervalo_modelo_s: segundos entre consultas de version del modelo.
        backoff_base_s: primera espera tras un fallo de consulta.
        backoff_tope_s: espera maxima entre reintentos.
        latido_path: archivo que se toca en cada vuelta para el healthcheck.

    que hace:
        agrupa la configuracion en un objeto inmutable.

    retorna:
        la configuracion lista para inyectarse en los componentes.
    """

    db_path: str
    model_path: Path
    fog_id: str
    kits: tuple[str, ...]
    api_url: str
    api_key: str
    mqtt_host: str
    mqtt_port: int
    espera_s: int
    http_timeout_s: float
    latido_s: float
    intervalo_modelo_s: float
    backoff_base_s: float
    backoff_tope_s: float
    latido_path: Path


def cargar() -> Config:
    """lee la configuracion del entorno.

    parametros:
        ninguno (usa las variables documentadas en fog/.env.example).

    que hace:
        aplica los valores por defecto y convierte los tipos; el timeout http se
        deja siempre por encima de la espera de la consulta.

    retorna:
        la configuracion de fog-control.
    """
    kits = os.getenv("KITS", KITS_PREDETERMINADOS).split(",")
    espera_s = min(10, max(0, int(os.getenv("CONTROL_ESPERA_S", "10"))))
    return Config(
        db_path=os.getenv("DB_PATH") or ruta_predeterminada(),
        model_path=Path(os.getenv("MODEL_PATH", "inferencia/models/riego_temporal_rf.pkl")),
        fog_id=os.getenv("FOG_ID", "pi-01"),
        kits=tuple(kit.strip() for kit in kits if kit.strip()),
        api_url=os.getenv("API_URL", "").strip().rstrip("/"),
        api_key=os.getenv("API_KEY", ""),
        mqtt_host=os.getenv("MQTT_HOST", "localhost"),
        mqtt_port=int(os.getenv("MQTT_PORT", "1883")),
        espera_s=espera_s,
        http_timeout_s=max(float(os.getenv("HTTP_TIMEOUT_S", "10")), espera_s + 10.0),
        latido_s=float(os.getenv("CONTROL_LATIDO_S", "60")),
        intervalo_modelo_s=float(os.getenv("INTERVALO_MODELO_S", "3600")),
        backoff_base_s=float(os.getenv("BACKOFF_BASE_S", "2")),
        backoff_tope_s=float(os.getenv("BACKOFF_TOPE_S", "60")),
        latido_path=Path(
            os.getenv("LATIDO_PATH") or Path(tempfile.gettempdir()) / "fog-control.latido"
        ),
    )
