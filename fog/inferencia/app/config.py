"""configuracion de fog-inferencia leida de variables de entorno.

parametros:
    ninguno (se configura con las variables de fog/.env.example).

que hace:
    lee las variables de entorno de fog-inferencia, aplica los valores por
    defecto y las entrega como un objeto inmutable.

retorna:
    nada; define la clase config y la funcion cargar.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from comun.almacen import ruta_predeterminada

KITS_PREDETERMINADOS = "KIT_001,KIT_002,KIT_003"


@dataclass(frozen=True)
class Config:
    """valores de configuracion de fog-inferencia.

    parametros:
        fuente: mqtt (nodos reales) o simulado (simulador interno).
        mqtt_host: host del broker mosquitto.
        mqtt_port: puerto del broker.
        db_path: archivo sqlite compartido con fog-sync.
        cultivo: cultivo por defecto de las parcelas.
        cultivos_kit: cultivo especifico por kit.
        kits: kits que se esperan en la parcela.
        fog_id: identificador de este nodo fog.
        api_url: base de la api de la nube (solo para MODO_DECISION=nube).
        api_key: clave x-api-key de la nube.
        modo_decision: fog (decide el modelo local) o nube (experimento e1).
        ciclo_s: segundos entre lecturas de un kit.
        ciclos_caida: ciclos sin lecturas para considerar caido un kit.
        tolerancia_reloj_s: desfase maximo entre el reloj de un nodo y el del
            fog para usar el timestamp del nodo en el historial.
        http_timeout_s: tiempo maximo de espera de la nube.
        cors: origenes permitidos por cors.

    que hace:
        agrupa la configuracion en un objeto inmutable.

    retorna:
        la configuracion lista para inyectarse en los componentes.
    """

    fuente: str
    mqtt_host: str
    mqtt_port: int
    db_path: str
    cultivo: str
    cultivos_kit: dict[str, str]
    kits: tuple[str, ...]
    fog_id: str
    api_url: str
    api_key: str
    modo_decision: str
    ciclo_s: float
    ciclos_caida: int
    tolerancia_reloj_s: float
    http_timeout_s: float
    cors: tuple[str, ...]


def _lista(texto: str) -> tuple[str, ...]:
    """parte un texto separado por comas.

    parametros:
        texto: valores separados por comas.

    que hace:
        quita espacios y descarta los elementos vacios.

    retorna:
        tupla con los valores limpios.
    """
    return tuple(parte.strip() for parte in texto.split(",") if parte.strip())


def _cultivos_por_kit(texto: str) -> dict[str, str]:
    """interpreta la variable CULTIVOS_KIT.

    parametros:
        texto: pares kit:cultivo separados por comas (KIT_001:palta,KIT_002:vid).

    que hace:
        separa cada par e ignora los que no tienen el formato esperado.

    retorna:
        diccionario id_kit -> cultivo.
    """
    pares = (par.split(":", 1) for par in _lista(texto) if ":" in par)
    return {kit.strip(): cultivo.strip() for kit, cultivo in pares}


def cargar() -> Config:
    """lee la configuracion del entorno.

    parametros:
        ninguno (usa las variables documentadas en fog/.env.example).

    que hace:
        aplica los valores por defecto y convierte los tipos.

    retorna:
        la configuracion de fog-inferencia.
    """
    return Config(
        fuente=os.getenv("FUENTE", "mqtt").strip().lower(),
        mqtt_host=os.getenv("MQTT_HOST", "localhost"),
        mqtt_port=int(os.getenv("MQTT_PORT", "1883")),
        db_path=os.getenv("DB_PATH") or ruta_predeterminada(),
        cultivo=os.getenv("CULTIVO", "palta").strip().lower(),
        cultivos_kit=_cultivos_por_kit(os.getenv("CULTIVOS_KIT", "")),
        kits=_lista(os.getenv("KITS", KITS_PREDETERMINADOS)),
        fog_id=os.getenv("FOG_ID", "pi-01"),
        api_url=os.getenv("API_URL", "").strip().rstrip("/"),
        api_key=os.getenv("API_KEY", ""),
        modo_decision=os.getenv("MODO_DECISION", "fog").strip().lower(),
        ciclo_s=float(os.getenv("CICLO_S", "10")),
        ciclos_caida=int(os.getenv("CICLOS_CAIDA", "3")),
        tolerancia_reloj_s=float(os.getenv("TOLERANCIA_RELOJ_S", "300")),
        http_timeout_s=float(os.getenv("HTTP_TIMEOUT_S", "10")),
        cors=_lista(os.getenv("CORS_ORIGINS", "*")),
    )
