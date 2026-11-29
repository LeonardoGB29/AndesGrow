"""validacion de los cuerpos que recibe la lambda ingest.

que hace:
    comprueba lotes (seccion 6.1 del contrato) y lecturas (seccion 3) campo por
    campo, con python puro, y devuelve solo los campos del contrato.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

from comun import PATRON_KIT, ErrorSolicitud

ACCIONES = {"regar", "vigilar", "no_regar", "revisar"}
ESTADOS_HIDRICOS = {"critico", "bajo", "vigilancia", "optimo", "revisar"}
MODOS = {"real", "simulado"}
PROMEDIOS = ("hum20_prom", "hum40_prom", "tension20_prom", "temp_prom")
MAX_KITS = 50
# topes que caben holgados en un numero de dynamodb (38 digitos de precision)
MAX_ENTERO = 10**15
MAX_NUMERO = 10**9
DECIMALES_NUMERO = 6
PATRON_FOG = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
PATRON_CONTADOR = re.compile(r"^[0-9]{6,}$")
RANGOS_LECTURA: dict[str, tuple[float, float]] = {
    "VWC_20cm_%": (0, 100),
    "VWC_40cm_%": (0, 100),
    "T_soil_C": (-10, 60),
    "SWT_20cm_cBar": (0, 100),
    "SWT_40cm_cBar": (0, 100),
    "temperatura_ambiente": (-20, 60),
}


def _invalido(mensaje: str) -> ErrorSolicitud:
    """crea el error de validacion.

    parametros:
        mensaje: descripcion del campo que fallo.

    que hace:
        envuelve el mensaje en un error 400.

    retorna:
        la excepcion lista para lanzarse.
    """
    return ErrorSolicitud(400, mensaje)


def _entero(datos: dict[str, Any], campo: str, minimo: int) -> int:
    """valida un campo entero.

    parametros:
        datos: objeto que contiene el campo.
        campo: nombre del campo.
        minimo: valor minimo aceptado.

    que hace:
        rechaza booleanos, decimales, valores menores al minimo y enteros tan
        grandes que dynamodb no podria guardar.

    retorna:
        el entero; lanza ErrorSolicitud 400 si no cumple.
    """
    valor = datos.get(campo)
    if isinstance(valor, bool) or not isinstance(valor, int) or not minimo <= valor <= MAX_ENTERO:
        raise _invalido(f"{campo} debe ser un entero entre {minimo} y {MAX_ENTERO}")
    return valor


def _numero(datos: dict[str, Any], campo: str) -> float:
    """valida un campo numerico finito.

    parametros:
        datos: objeto que contiene el campo.
        campo: nombre del campo.

    que hace:
        rechaza booleanos, textos, nan, infinitos y magnitudes mayores al tope
        (la comparacion tambien descarta nan y no desborda con enteros
        gigantes). redondea los decimales a 6 cifras para que el valor siempre
        quepa en un numero de dynamodb.

    retorna:
        el numero; lanza ErrorSolicitud 400 si no cumple.
    """
    valor = datos.get(campo)
    if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not -MAX_NUMERO <= valor <= MAX_NUMERO:
        raise _invalido(f"{campo} debe ser un numero entre -{MAX_NUMERO} y {MAX_NUMERO}")
    return round(valor, DECIMALES_NUMERO) if isinstance(valor, float) else valor


def _texto(datos: dict[str, Any], campo: str, permitidos: set[str] | None = None) -> str:
    """valida un campo de texto no vacio.

    parametros:
        datos: objeto que contiene el campo.
        campo: nombre del campo.
        permitidos: valores aceptados, o none para aceptar cualquiera.

    que hace:
        exige texto no vacio y, si se indica, que este entre los permitidos.

    retorna:
        el texto; lanza ErrorSolicitud 400 si no cumple.
    """
    valor = datos.get(campo)
    if not isinstance(valor, str) or not valor:
        raise _invalido(f"{campo} debe ser un texto no vacio")
    if permitidos is not None and valor not in permitidos:
        raise _invalido(f"{campo} debe ser uno de: {', '.join(sorted(permitidos))}")
    return valor


def _fecha_iso(datos: dict[str, Any], campo: str) -> str:
    """valida un campo con fecha y hora iso 8601.

    parametros:
        datos: objeto que contiene el campo.
        campo: nombre del campo.

    que hace:
        intenta interpretar el texto como fecha.

    retorna:
        el texto original; lanza ErrorSolicitud 400 si no es una fecha valida.
    """
    valor = _texto(datos, campo)
    try:
        datetime.fromisoformat(valor)
    except ValueError as error:
        raise _invalido(f"{campo} debe ser una fecha iso 8601") from error
    return valor


def _id_kit(datos: dict[str, Any]) -> str:
    """valida el identificador de kit.

    parametros:
        datos: objeto que contiene id_kit.

    que hace:
        exige el formato KIT_ seguido de tres digitos.

    retorna:
        el id_kit; lanza ErrorSolicitud 400 si no cumple.
    """
    valor = datos.get("id_kit")
    if not isinstance(valor, str) or not PATRON_KIT.fullmatch(valor):
        raise _invalido("id_kit debe tener el formato KIT_000")
    return valor


def _id_fog(datos: dict[str, Any]) -> str:
    """valida el identificador del nodo fog.

    parametros:
        datos: objeto que contiene fog_id.

    que hace:
        exige un texto corto sin espacios (letras, digitos, punto, guion y guion bajo).

    retorna:
        el fog_id; lanza ErrorSolicitud 400 si no cumple.
    """
    valor = datos.get("fog_id")
    if not isinstance(valor, str) or not PATRON_FOG.fullmatch(valor):
        raise _invalido("fog_id debe ser un texto corto sin espacios")
    return valor


def _id_lote(datos: dict[str, Any], fog_id: str) -> str:
    """valida el identificador del lote.

    parametros:
        datos: objeto que contiene lote_id.
        fog_id: identificador ya validado del fog.

    que hace:
        exige la forma {fog_id}-{contador} con el contador de al menos 6 digitos.

    retorna:
        el lote_id; lanza ErrorSolicitud 400 si no cumple.
    """
    valor = _texto(datos, "lote_id")
    prefijo = f"{fog_id}-"
    if not valor.startswith(prefijo) or not PATRON_CONTADOR.fullmatch(valor[len(prefijo) :]):
        raise _invalido("lote_id debe ser fog_id, un guion y un contador de 6 digitos")
    return valor


def _promedio(kit: dict[str, Any], campo: str) -> float | None:
    """valida un promedio que puede ser nulo.

    parametros:
        kit: resumen del kit dentro del lote.
        campo: nombre del promedio.

    que hace:
        acepta null (kit sin lecturas) o un numero finito.

    retorna:
        el numero o none; lanza ErrorSolicitud 400 si es de otro tipo.
    """
    if kit.get(campo) is None:
        return None
    return _numero(kit, campo)


def validar_kit(kit: Any) -> dict[str, Any]:
    """valida el resumen de un kit dentro de un lote.

    parametros:
        kit: elemento de la lista kits tal como llego.

    que hace:
        comprueba cada campo de la tabla 6.1 y descarta los que no son del contrato.

    retorna:
        dict con los campos validados; lanza ErrorSolicitud 400 si algo falla.
    """
    if not isinstance(kit, dict):
        raise _invalido("cada elemento de kits debe ser un objeto")
    if not isinstance(kit.get("online"), bool):
        raise _invalido("online debe ser booleano")
    limpio: dict[str, Any] = {
        "id_kit": _id_kit(kit),
        "n_lecturas": _entero(kit, "n_lecturas", 0),
        "accion": _texto(kit, "accion", ACCIONES),
        "minutos": _entero(kit, "minutos", 0),
        "estado_hidrico": _texto(kit, "estado_hidrico", ESTADOS_HIDRICOS),
        "online": kit["online"],
    }
    limpio.update({campo: _promedio(kit, campo) for campo in PROMEDIOS})
    return limpio


def _validar_kits(datos: dict[str, Any]) -> list[dict[str, Any]]:
    """valida la lista de kits de un lote.

    parametros:
        datos: cuerpo del lote.

    que hace:
        exige de 1 a 50 kits validos y sin id_kit repetido.

    retorna:
        lista de kits validados; lanza ErrorSolicitud 400 si algo falla.
    """
    kits = datos.get("kits")
    if not isinstance(kits, list) or not 1 <= len(kits) <= MAX_KITS:
        raise _invalido(f"kits debe ser una lista de 1 a {MAX_KITS} elementos")
    validados = [validar_kit(kit) for kit in kits]
    if len({kit["id_kit"] for kit in validados}) != len(validados):
        raise _invalido("kits no puede repetir un id_kit")
    return validados


def validar_lote(datos: dict[str, Any]) -> dict[str, Any]:
    """valida un lote completo segun la seccion 6.1 del contrato.

    parametros:
        datos: cuerpo json de POST /lotes.

    que hace:
        comprueba identificadores, ventana, fecha, kits y bytes equivalentes.

    retorna:
        dict con los campos del contrato; lanza ErrorSolicitud 400 si algo falla.
    """
    fog_id = _id_fog(datos)
    return {
        "lote_id": _id_lote(datos, fog_id),
        "fog_id": fog_id,
        "ventana_s": _entero(datos, "ventana_s", 1),
        "creado": _fecha_iso(datos, "creado"),
        "kits": _validar_kits(datos),
        "bytes_crudos_equivalentes": _entero(datos, "bytes_crudos_equivalentes", 0),
    }


def _medida(datos: dict[str, Any], campo: str) -> float:
    """valida una medida de sensor dentro de su rango fisico.

    parametros:
        datos: lectura recibida.
        campo: nombre de la medida.

    que hace:
        exige un numero dentro del rango de la seccion 3 del contrato.

    retorna:
        el valor; lanza ErrorSolicitud 400 si esta fuera de rango.
    """
    minimo, maximo = RANGOS_LECTURA[campo]
    valor = _numero(datos, campo)
    if not minimo <= valor <= maximo:
        raise _invalido(f"{campo} debe estar entre {minimo} y {maximo}")
    return valor


def validar_lectura(datos: dict[str, Any], con_fog: bool = False) -> dict[str, Any]:
    """valida una lectura segun la seccion 3 del contrato.

    parametros:
        datos: cuerpo json de POST /lecturas o POST /decidir.
        con_fog: si es verdadero exige ademas el campo fog_id.

    que hace:
        comprueba identificador, secuencia, tiempos, medidas en rango y modo.

    retorna:
        dict con los campos del contrato; lanza ErrorSolicitud 400 si algo falla.
    """
    lectura: dict[str, Any] = {
        "id_kit": _id_kit(datos),
        "seq": _entero(datos, "seq", 0),
        "ts_envio_ms": _entero(datos, "ts_envio_ms", 1),
        "timestamp": _fecha_iso(datos, "timestamp"),
        "modo": _texto(datos, "modo", MODOS),
    }
    lectura.update({campo: _medida(datos, campo) for campo in RANGOS_LECTURA})
    if con_fog:
        lectura["fog_id"] = _id_fog(datos)
    return lectura
