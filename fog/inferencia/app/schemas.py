"""esquemas pydantic de fog-inferencia.

parametros:
    ninguno.

que hace:
    lectura, orden y metricartt siguen docs/contrato.md (secciones 3, 4 y 5). el
    resto describe las respuestas de la api local del fog.

retorna:
    nada; define los modelos pydantic y validar_timestamp.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

TipoCultivo = Literal["palta", "vid", "citrico"]
Accion = Literal["regar", "vigilar", "no_regar", "revisar"]
EstadoHidrico = Literal["critico", "bajo", "vigilancia", "optimo", "revisar"]
PATRON_KIT = r"^KIT_[0-9]{3}$"
# fecha y hora con segundos y sin zona; el espacio es el separador de dataset_suelo.csv
PATRON_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}")


def validar_timestamp(valor: str) -> str:
    """comprueba que un timestamp tenga el formato del contrato.

    parametros:
        valor: texto recibido en el campo timestamp.

    que hace:
        exige fecha y hora con segundos y sin zona (2026-12-01T10:15:00, o con
        espacio como en dataset_suelo.csv) y que la fecha exista. rechaza los
        textos con zona (sufijo z o desfase) y los que no traen hora, porque
        mezclarlos con fechas sin zona rompe el historial del kit.

    retorna:
        el mismo texto; lanza valueerror si no cumple.
    """
    if not PATRON_TIMESTAMP.fullmatch(valor):
        raise ValueError("el timestamp debe ser YYYY-MM-DDTHH:MM:SS, sin zona")
    datetime.fromisoformat(valor)
    return valor


class Lectura(BaseModel):
    """lectura que publica un nodo en andesgrow/{id_kit}/lectura.

    parametros:
        los campos del contrato; las medidas usan como alias el nombre de
        columna de dataset_suelo.csv (por ejemplo VWC_20cm_%).

    que hace:
        valida tipos en modo estricto y los rangos de cada medida; cualquier
        campo faltante, de tipo incorrecto o fuera de rango invalida la lectura.

    retorna:
        la lectura validada.
    """

    model_config = ConfigDict(
        populate_by_name=True, strict=True, allow_inf_nan=False, extra="ignore"
    )

    id_kit: str = Field(pattern=PATRON_KIT)
    seq: int = Field(ge=0)
    ts_envio_ms: int = Field(gt=0)
    timestamp: str
    hum20: float = Field(alias="VWC_20cm_%", ge=0, le=100)
    hum40: float = Field(alias="VWC_40cm_%", ge=0, le=100)
    temp_suelo: float = Field(alias="T_soil_C", ge=-10, le=60)
    tension20: float = Field(alias="SWT_20cm_cBar", ge=0, le=100)
    tension40: float = Field(alias="SWT_40cm_cBar", ge=0, le=100)
    temp_ambiente: float = Field(alias="temperatura_ambiente", ge=-20, le=60)
    modo: Literal["real", "simulado"]

    @field_validator("timestamp")
    @classmethod
    def _timestamp_iso(cls, valor: str) -> str:
        """comprueba que el timestamp de la lectura cumpla el contrato.

        parametros:
            valor: texto recibido en el campo timestamp.

        que hace:
            aplica validar_timestamp.

        retorna:
            el mismo texto; lanza valueerror si no es una fecha valida sin zona.
        """
        return validar_timestamp(valor)

    def contrato(self) -> dict[str, Any]:
        """serializa la lectura con los nombres del contrato.

        parametros:
            ninguno.

        que hace:
            vuelca el modelo usando los alias de las medidas.

        retorna:
            diccionario listo para json o para el modelo de riego.
        """
        return self.model_dump(by_alias=True)


class Orden(BaseModel):
    """orden que el fog publica en andesgrow/{id_kit}/orden.

    parametros:
        los campos de la seccion 4 del contrato.

    que hace:
        valida la decision antes de publicarla o al recibirla de la nube.

    retorna:
        la orden validada.
    """

    id_kit: str
    accion: Accion
    minutos: int = Field(ge=0)
    estado_hidrico: EstadoHidrico
    seq_ref: int
    ts_decision_ms: int


class MetricaRtt(BaseModel):
    """metrica de latencia que el nodo publica por cada orden recibida.

    parametros:
        los campos de la seccion 5 del contrato.

    que hace:
        valida la metrica del experimento e1 antes de guardarla.

    retorna:
        la metrica validada.
    """

    model_config = ConfigDict(strict=True, extra="ignore")

    id_kit: str = Field(pattern=PATRON_KIT)
    seq_ref: int = Field(ge=0)
    rtt_ms: int
    ts_envio_ms: int = Field(gt=0)
    ts_recepcion_ms: int = Field(gt=0)


class KitLocal(BaseModel):
    """estado de un kit tal como lo ve el fog.

    parametros:
        identificacion, estado de conexion, ultima decision y ultimas medidas.

    que hace:
        describe un elemento de la respuesta de get /kits.

    retorna:
        el estado local del kit.
    """

    id_kit: str
    cultivo: str
    online: bool
    estado_mqtt: str | None = None
    accion: Accion
    minutos: int
    estado_hidrico: EstadoHidrico
    mensaje: str
    seq: int | None = None
    ultima_lectura: str | None = None
    ultima_lectura_ms: int | None = None
    hum20: float | None = None
    hum40: float | None = None
    tension20: float | None = None
    temp_suelo: float | None = None
    temp_ambiente: float | None = None


class KitsResponse(BaseModel):
    """respuesta de get /kits.

    parametros:
        fog_id, lista de kits y hora del fog.

    que hace:
        agrupa el estado de todos los kits de la parcela.

    retorna:
        la respuesta serializable.
    """

    fog_id: str
    kits: list[KitLocal]
    servidor_ts: str


class SensoresResponse(BaseModel):
    """lectura cruda mas decision de un kit, para uso local sin internet.

    parametros:
        medidas de la ultima lectura del kit y la decision derivada del modelo.

    que hace:
        conserva la forma de la respuesta del backend anterior en get /sensores.

    retorna:
        la respuesta serializable.
    """

    id_kit: str
    online: bool
    timestamp: str
    fecha: str
    hora_dia: int
    dia: int

    temperatura_c: float | None = None
    temperatura_suelo_c: float | None = None

    humedad_20cm_pct: float
    humedad_20cm_estado: str
    humedad_20cm_modo: str

    humedad_40cm_pct: float
    humedad_40cm_estado: str
    humedad_40cm_modo: str

    swt_20cm_cbar: float
    swt_40cm_cbar: float

    accion: str
    alerta: str
    nivel_alerta: str
    estado_hidrico: str
    minutos_faltantes: int | None = None
    fecha_estimada: str | None = None


class RecomendacionRequest(BaseModel):
    """una fila de dataset_suelo.csv para pedir una recomendacion por http.

    parametros:
        cultivo, kit, timestamp y las medidas; lo que falte se completa con la
        ultima lectura conocida del kit.

    que hace:
        acepta los nombres de columna del dataset como alias y valida el
        timestamp con la misma regla que las lecturas mqtt.

    retorna:
        la peticion validada.
    """

    model_config = ConfigDict(populate_by_name=True)

    cultivo: TipoCultivo = "palta"
    id_kit: str | None = None
    timestamp: str | None = None
    vwc_20cm_pct: float | None = Field(default=None, alias="VWC_20cm_%")
    vwc_40cm_pct: float | None = Field(default=None, alias="VWC_40cm_%")
    t_soil_c: float | None = Field(default=None, alias="T_soil_C")
    swt_20cm_cbar: float | None = Field(default=None, alias="SWT_20cm_cBar")
    swt_40cm_cbar: float | None = Field(default=None, alias="SWT_40cm_cBar")
    temperatura_ambiente: float | None = None

    @field_validator("timestamp")
    @classmethod
    def _timestamp_iso(cls, valor: str | None) -> str | None:
        """comprueba el timestamp de la peticion, si viene.

        parametros:
            valor: texto recibido en el campo timestamp, o none.

        que hace:
            aplica validar_timestamp cuando el cliente manda un timestamp.

        retorna:
            el mismo valor; lanza valueerror (respuesta 422) si no cumple.
        """
        return valor if valor is None else validar_timestamp(valor)


class RecomendacionResponse(BaseModel):
    """salida del modelo: la instruccion accionable.

    parametros:
        cultivo, minutos de riego, momento, medidas usadas, umbral y mensaje.

    que hace:
        describe la respuesta de post /recomendacion.

    retorna:
        la respuesta serializable.
    """

    cultivo: TipoCultivo
    minutos_riego: int
    momento_optimo: str | None = None
    humedad_actual_pct: float
    tension_cbar: float
    umbral_objetivo_pct: float
    mensaje: str
    confianza: float | None = None
