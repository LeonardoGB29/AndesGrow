"""configuracion de fog-sync leida de variables de entorno.

parametros:
    ninguno (se configura con las variables de fog/.env.example).

que hace:
    lee las variables de entorno de fog-sync, aplica los valores por defecto y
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
    """valores de configuracion de fog-sync.

    parametros:
        db_path: archivo sqlite compartido con fog-inferencia.
        model_path: ruta donde se deja el modelo descargado.
        fog_id: identificador de este nodo fog.
        kits: kits esperados en la parcela.
        api_url: base de la api de la nube; vacio para trabajar sin nube.
        api_key: clave para el header x-api-key.
        ventana_s: segundos de cada ventana de agregacion.
        ciclo_s: segundos entre lecturas de un kit.
        ciclos_caida: ciclos sin lecturas para reportar caido un kit.
        modo_experimento: lotes (normal) o crudo (experimento e2).
        backoff_base_s: primera espera tras un fallo de envio.
        backoff_tope_s: espera maxima entre reintentos.
        http_timeout_s: tiempo maximo de espera de la nube.
        intervalo_modelo_s: segundos entre consultas de version del modelo.
        retencion_horas: horas que se conservan los datos ya procesados.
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
    ventana_s: int
    ciclo_s: float
    ciclos_caida: int
    modo_experimento: str
    backoff_base_s: float
    backoff_tope_s: float
    http_timeout_s: float
    intervalo_modelo_s: float
    retencion_horas: float
    latido_path: Path


def cargar() -> Config:
    """lee la configuracion del entorno.

    parametros:
        ninguno (usa las variables documentadas en fog/.env.example).

    que hace:
        aplica los valores por defecto y convierte los tipos.

    retorna:
        la configuracion de fog-sync.
    """
    kits = os.getenv("KITS", KITS_PREDETERMINADOS).split(",")
    return Config(
        db_path=os.getenv("DB_PATH") or ruta_predeterminada(),
        model_path=Path(os.getenv("MODEL_PATH", "inferencia/models/riego_temporal_rf.pkl")),
        fog_id=os.getenv("FOG_ID", "pi-01"),
        kits=tuple(kit.strip() for kit in kits if kit.strip()),
        api_url=os.getenv("API_URL", "").strip().rstrip("/"),
        api_key=os.getenv("API_KEY", ""),
        ventana_s=int(os.getenv("VENTANA_S", "60")),
        ciclo_s=float(os.getenv("CICLO_S", "10")),
        ciclos_caida=int(os.getenv("CICLOS_CAIDA", "3")),
        modo_experimento=os.getenv("MODO_EXPERIMENTO", "lotes").strip().lower(),
        backoff_base_s=float(os.getenv("BACKOFF_BASE_S", "2")),
        backoff_tope_s=float(os.getenv("BACKOFF_TOPE_S", "60")),
        http_timeout_s=float(os.getenv("HTTP_TIMEOUT_S", "10")),
        intervalo_modelo_s=float(os.getenv("INTERVALO_MODELO_S", "3600")),
        retencion_horas=float(os.getenv("RETENCION_HORAS", "72")),
        latido_path=Path(
            os.getenv("LATIDO_PATH") or Path(tempfile.gettempdir()) / "fog-sync.latido"
        ),
    )
