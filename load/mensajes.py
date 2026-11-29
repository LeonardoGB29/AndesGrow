"""mensajes del contrato de datos armados desde filas del dataset.

parametros:
    ninguno (modulo de funciones).

que hace:
    construye lecturas (contrato, seccion 3) y lotes (seccion 6.1) a partir de
    filas del dataset, decide accion y estado con la tabla de la seccion 4 y
    valida un lote contra las reglas del contrato. lo usan el simulador, el
    servidor de prueba y la estimacion de ancho de banda.

retorna:
    nada; las funciones se importan desde los demas scripts de load/.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta, timezone

Fila = Mapping[str, float]

SENSORES = (
    "VWC_20cm_%",
    "VWC_40cm_%",
    "T_soil_C",
    "SWT_20cm_cBar",
    "SWT_40cm_cBar",
    "temperatura_ambiente",
)
ACCIONES = ("regar", "vigilar", "no_regar", "revisar")
ESTADOS = ("critico", "bajo", "vigilancia", "optimo", "revisar")
PATRON_KIT = re.compile(r"^KIT_[0-9]{3}$")
PATRON_LOTE = re.compile(r"^.+-[0-9]{6}$")

# lima no tiene horario de verano, por eso basta un desfase fijo de utc-5
ZONA_LIMA = timezone(timedelta(hours=-5))

# periodo de publicacion del esp32 (contrato, seccion 2)
PERIODO_LECTURA_S = 10

# parametros del balance hidrico, los mismos de fog/inferencia/app/model.py para palta
UMBRAL_PALTA_PCT = 35.0
PROFUNDIDAD_RAIZ_M = 0.5
AGUA_DISPONIBLE = 0.13
EFICIENCIA_RIEGO = 0.9
TASA_GOTEO_MM_H = 10.0

CAMPOS_PROMEDIO = ("hum20_prom", "hum40_prom", "tension20_prom", "temp_prom")


def ahora_lima() -> datetime:
    """da la hora actual de lima sin zona, como pide el contrato.

    parametros:
        ninguno.

    que hace:
        toma la hora en utc-5 y le quita la informacion de zona y los microsegundos.

    retorna:
        datetime ingenuo con la hora local de lima.
    """
    return datetime.now(ZONA_LIMA).replace(tzinfo=None, microsecond=0)


def bytes_json(mensaje: object) -> int:
    """mide cuantos bytes ocupa un mensaje serializado en json compacto.

    parametros:
        mensaje: objeto serializable a json.

    que hace:
        serializa sin espacios y en utf-8, igual que lo envian el esp32 y el fog.

    retorna:
        cantidad de bytes del cuerpo json.
    """
    return len(serializar(mensaje))


def serializar(mensaje: object) -> bytes:
    """serializa un mensaje a json compacto en utf-8.

    parametros:
        mensaje: objeto serializable a json.

    que hace:
        usa separadores sin espacios y conserva los caracteres no ascii.

    retorna:
        los bytes del cuerpo json.
    """
    return json.dumps(mensaje, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def minutos_riego(humedad_20: float, umbral: float = UMBRAL_PALTA_PCT) -> int:
    """estima los minutos de riego con el deficit hidrico del suelo.

    parametros:
        humedad_20: humedad volumetrica a 20 cm, en porcentaje.
        umbral: humedad objetivo del cultivo, en porcentaje.

    que hace:
        convierte el deficit respecto al umbral en lamina de agua y luego en
        minutos de goteo. es una version reducida del balance del fog (sin el
        termino de evapotranspiracion ni el random forest), suficiente para
        generar carga coherente sin instalar scikit-learn.

    retorna:
        minutos enteros de riego; 0 si la humedad alcanza el umbral.
    """
    deficit_mm = max(0.0, (umbral - humedad_20) / 100 * 1000 * AGUA_DISPONIBLE * PROFUNDIDAD_RAIZ_M)
    return round(deficit_mm / EFICIENCIA_RIEGO / TASA_GOTEO_MM_H * 60)


def estado_riego(humedad_20: float, umbral: float, minutos: int) -> tuple[str, str]:
    """traduce minutos y humedad a estado hidrico y accion.

    parametros:
        humedad_20: humedad volumetrica a 20 cm, en porcentaje.
        umbral: humedad objetivo del cultivo, en porcentaje.
        minutos: minutos de riego recomendados.

    que hace:
        aplica la tabla de la seccion 4 del contrato (funcion _estado_riego del fog).

    retorna:
        tupla (estado_hidrico, accion).
    """
    if minutos > 0:
        if humedad_20 < umbral - 10:
            return "critico", "regar"
        return "bajo", "regar"
    if humedad_20 < umbral + 8:
        return "vigilancia", "vigilar"
    return "optimo", "no_regar"


def armar_lectura(fila: Fila, id_kit: str, seq: int, instante: datetime) -> dict[str, object]:
    """arma una lectura del contrato a partir de una fila del dataset.

    parametros:
        fila: medidas del dataset con los nombres de columna originales.
        id_kit: identificador del kit que publica.
        seq: numero de secuencia de la lectura.
        instante: hora local de lima en que se publica la lectura.

    que hace:
        copia las medidas sin transformar y agrega seq, ts_envio_ms, timestamp y modo.

    retorna:
        diccionario con los campos de la seccion 3 del contrato.
    """
    lectura: dict[str, object] = {
        "id_kit": id_kit,
        "seq": seq,
        "ts_envio_ms": int(instante.replace(tzinfo=ZONA_LIMA).timestamp() * 1000),
        "timestamp": instante.isoformat(timespec="seconds"),
    }
    lectura.update({sensor: round(float(fila[sensor]), 2) for sensor in SENSORES})
    lectura["modo"] = "simulado"
    return lectura


def lecturas_de_ventana(
    id_kit: str, filas: Sequence[Fila], seq_inicial: int, cierre: datetime
) -> list[dict[str, object]]:
    """arma las lecturas crudas de un kit dentro de una ventana.

    parametros:
        id_kit: identificador del kit.
        filas: filas del dataset que caen en la ventana, en orden.
        seq_inicial: secuencia de la primera lectura.
        cierre: hora de cierre de la ventana (hora de lima).

    que hace:
        reparte las filas hacia atras desde el cierre, una cada 10 segundos.

    retorna:
        lista de lecturas del contrato, de la mas antigua a la mas reciente.
    """
    cantidad = len(filas)
    return [
        armar_lectura(
            fila,
            id_kit,
            seq_inicial + i,
            cierre - timedelta(seconds=PERIODO_LECTURA_S * (cantidad - 1 - i)),
        )
        for i, fila in enumerate(filas)
    ]


def _promedio(filas: Sequence[Fila], sensor: str) -> float:
    """promedia una medida de la ventana.

    parametros:
        filas: filas de la ventana (al menos una).
        sensor: nombre de la columna a promediar.

    que hace:
        calcula la media aritmetica y la redondea a 2 decimales como el fog.

    retorna:
        el promedio redondeado.
    """
    return round(sum(float(fila[sensor]) for fila in filas) / len(filas), 2)


def resumir_kit(
    id_kit: str, filas: Sequence[Fila], umbral: float = UMBRAL_PALTA_PCT
) -> dict[str, object]:
    """resume la ventana de un kit con los campos kits[] del lote.

    parametros:
        id_kit: identificador del kit.
        filas: filas del dataset de la ventana; vacio si el kit esta caido.
        umbral: humedad objetivo del cultivo, en porcentaje.

    que hace:
        promedia las medidas y toma la decision de la ultima lectura; si no hay
        lecturas marca el kit como caido con accion y estado revisar.

    retorna:
        diccionario con los campos de un elemento de kits (contrato, 6.1).
    """
    if not filas:
        return {
            "id_kit": id_kit,
            "n_lecturas": 0,
            **dict.fromkeys(CAMPOS_PROMEDIO),
            "accion": "revisar",
            "minutos": 0,
            "estado_hidrico": "revisar",
            "online": False,
        }
    ultima_humedad = float(filas[-1]["VWC_20cm_%"])
    minutos = minutos_riego(ultima_humedad, umbral)
    estado, accion = estado_riego(ultima_humedad, umbral, minutos)
    return {
        "id_kit": id_kit,
        "n_lecturas": len(filas),
        "hum20_prom": _promedio(filas, "VWC_20cm_%"),
        "hum40_prom": _promedio(filas, "VWC_40cm_%"),
        "tension20_prom": _promedio(filas, "SWT_20cm_cBar"),
        "temp_prom": _promedio(filas, "temperatura_ambiente"),
        "accion": accion,
        "minutos": minutos,
        "estado_hidrico": estado,
        "online": True,
    }


def armar_lote(
    fog_id: str,
    contador: int,
    ventanas: Mapping[str, Sequence[Fila]],
    cierre: datetime,
    ventana_s: int = 60,
    umbral: float = UMBRAL_PALTA_PCT,
) -> dict[str, object]:
    """arma el lote de una ventana para enviarlo a POST /lotes.

    parametros:
        fog_id: identificador del nodo fog que genera el lote.
        contador: numero correlativo para construir el lote_id.
        ventanas: filas del dataset de la ventana, por id_kit.
        cierre: hora de cierre de la ventana (hora de lima).
        ventana_s: duracion de la ventana en segundos.
        umbral: humedad objetivo del cultivo, en porcentaje.

    que hace:
        resume cada kit y suma los bytes json de las lecturas crudas que el
        lote reemplaza.

    retorna:
        diccionario con los campos del lote (contrato, 6.1) y lote_id unico.
    """
    bytes_crudos = sum(
        bytes_json(lectura)
        for id_kit, filas in ventanas.items()
        for lectura in lecturas_de_ventana(id_kit, filas, contador * len(filas), cierre)
    )
    return {
        "lote_id": f"{fog_id}-{contador:06d}",
        "fog_id": fog_id,
        "ventana_s": ventana_s,
        "creado": cierre.isoformat(timespec="seconds"),
        "kits": [resumir_kit(id_kit, filas, umbral) for id_kit, filas in ventanas.items()],
        "bytes_crudos_equivalentes": bytes_crudos,
    }


def _es_entero(valor: object) -> bool:
    """indica si un valor json es un entero y no un booleano.

    parametros:
        valor: valor ya decodificado de json.

    que hace:
        descarta bool, que en python tambien es subclase de int.

    retorna:
        true si es un entero valido.
    """
    return isinstance(valor, int) and not isinstance(valor, bool)


def _errores_kit(kit: object, posicion: int) -> list[str]:
    """valida un elemento de kits contra el contrato.

    parametros:
        kit: elemento decodificado de la lista kits.
        posicion: indice del elemento, para el mensaje de error.

    que hace:
        revisa identificador, conteo, promedios (numero o null segun el
        conteo), accion, minutos, estado y el indicador online.

    retorna:
        lista de errores en texto; vacia si el elemento es valido.
    """
    if not isinstance(kit, dict):
        return [f"kits[{posicion}] no es un objeto"]
    errores: list[str] = []
    if not isinstance(kit.get("id_kit"), str) or not PATRON_KIT.match(kit["id_kit"]):
        errores.append(f"kits[{posicion}].id_kit invalido")
    n_lecturas = kit.get("n_lecturas")
    if not _es_entero(n_lecturas) or n_lecturas < 0:
        errores.append(f"kits[{posicion}].n_lecturas invalido")
    for campo in CAMPOS_PROMEDIO:
        valor = kit.get(campo, "falta")
        es_numero = isinstance(valor, (int, float)) and not isinstance(valor, bool)
        if not (es_numero or (valor is None and n_lecturas == 0)):
            errores.append(f"kits[{posicion}].{campo} invalido")
    if kit.get("accion") not in ACCIONES:
        errores.append(f"kits[{posicion}].accion invalida")
    if not _es_entero(kit.get("minutos")) or kit["minutos"] < 0:
        errores.append(f"kits[{posicion}].minutos invalido")
    if kit.get("estado_hidrico") not in ESTADOS:
        errores.append(f"kits[{posicion}].estado_hidrico invalido")
    if not isinstance(kit.get("online"), bool):
        errores.append(f"kits[{posicion}].online invalido")
    return errores


def _es_fecha_iso(valor: object) -> bool:
    """indica si un valor es un texto de fecha iso 8601 valido.

    parametros:
        valor: valor ya decodificado de json.

    que hace:
        intenta interpretar el texto con datetime.fromisoformat.

    retorna:
        true si es un texto con una fecha valida.
    """
    if not isinstance(valor, str):
        return False
    try:
        datetime.fromisoformat(valor)
    except ValueError:
        return False
    return True


def validar_lote(lote: object) -> list[str]:
    """valida un lote contra las reglas de la seccion 6.1 del contrato.

    parametros:
        lote: cuerpo json ya decodificado.

    que hace:
        revisa tipos y reglas de cada campo del lote y de cada kit, incluido
        que lote_id sea fog_id mas un contador de 6 digitos.

    retorna:
        lista de errores en texto; vacia si el lote es valido.
    """
    if not isinstance(lote, dict):
        return ["el lote no es un objeto"]
    errores: list[str] = []
    fog_id = lote.get("fog_id")
    lote_id = lote.get("lote_id")
    if not isinstance(fog_id, str) or not fog_id:
        errores.append("fog_id vacio o ausente")
    if not isinstance(lote_id, str) or not PATRON_LOTE.match(lote_id):
        errores.append("lote_id invalido")
    elif isinstance(fog_id, str) and lote_id[:-7] != fog_id:
        errores.append("lote_id no empieza con fog_id")
    if not _es_entero(lote.get("ventana_s")) or lote["ventana_s"] <= 0:
        errores.append("ventana_s invalido")
    if not _es_fecha_iso(lote.get("creado")):
        errores.append("creado invalido")
    if (
        not _es_entero(lote.get("bytes_crudos_equivalentes"))
        or lote["bytes_crudos_equivalentes"] < 0
    ):
        errores.append("bytes_crudos_equivalentes invalido")
    kits = lote.get("kits")
    if not isinstance(kits, list) or not 1 <= len(kits) <= 50:
        return [*errores, "kits debe tener de 1 a 50 elementos"]
    for posicion, kit in enumerate(kits):
        errores.extend(_errores_kit(kit, posicion))
    return errores
