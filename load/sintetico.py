"""series sinteticas a partir de las lecturas reales del kit con sensores.

parametros:
    ninguno (modulo con funciones y una interfaz de linea de comandos).

que hace:
    expande un csv real corto a una serie de n dias y deriva las series de
    KIT_002 y KIT_003 desde las lecturas reales de KIT_001, para el simulador
    de carga y para los nodos que no tienen sensores.

retorna:
    nada; como script escribe el csv indicado en --salida.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from comun import RUTA_DATASET

COLUMNAS_REALES = ["VWC_20cm_%", "VWC_40cm_%", "T_soil_C", "SWT_20cm_cBar", "SWT_40cm_cBar"]
COLUMNAS_NUMERICAS = [*COLUMNAS_REALES, "temperatura_ambiente"]
COLUMNAS_SALIDA = ["id_kit", "timestamp", *COLUMNAS_NUMERICAS]

# desviacion estandar del ruido que se suma al repetir el patron real
RUIDO_EXPANSION = {
    "VWC_20cm_%": 0.35,
    "VWC_40cm_%": 0.30,
    "T_soil_C": 0.20,
    "SWT_20cm_cBar": 0.25,
    "SWT_40cm_cBar": 0.25,
    "temperatura_ambiente": 0.25,
}

# rangos validos del contrato (seccion 3) para recortar los valores generados
RANGOS = {
    "VWC_20cm_%": (0.0, 100.0),
    "VWC_40cm_%": (0.0, 100.0),
    "T_soil_C": (-10.0, 60.0),
    "SWT_20cm_cBar": (0.0, 100.0),
    "SWT_40cm_cBar": (0.0, 100.0),
    "temperatura_ambiente": (-20.0, 60.0),
}

SEMILLA = 42


@dataclass(frozen=True)
class PerfilKit:
    """describe como se diferencia un kit derivado del kit real.

    parametros:
        desfase_filas: filas que se rota la serie para que no coincida en fase.
        sesgo_humedad: puntos porcentuales que se suman a las dos humedades.
        factor_tension: multiplicador de las dos tensiones del suelo.
        sesgo_temperatura: grados que se suman a las dos temperaturas.
        ruido: desviacion estandar del ruido que se agrega a cada medida.

    que hace:
        agrupa los ajustes que convierten la serie de KIT_001 en la de otra parcela.

    retorna:
        un registro inmutable de configuracion.
    """

    desfase_filas: int
    sesgo_humedad: float
    factor_tension: float
    sesgo_temperatura: float
    ruido: float


# KIT_002 es una parcela mas seca (llega a pedir riego) y KIT_003 una mas humeda
PERFILES_DERIVADOS = {
    "KIT_002": PerfilKit(240, -8.0, 1.6, 1.2, 0.20),
    "KIT_003": PerfilKit(480, 6.0, 0.7, -0.8, 0.20),
}


def leer_csv_real(ruta: Path, fecha_fin: datetime) -> pd.DataFrame:
    """lee las lecturas reales y descarta las que no sirven.

    parametros:
        ruta: csv con la columna timestamp y las cinco medidas reales del suelo.
        fecha_fin: instante maximo aceptado; las filas posteriores se eliminan.

    que hace:
        convierte los timestamps, quita los invalidos y los futuros, ordena por
        tiempo y verifica que esten las columnas de los sensores.

    retorna:
        dataframe ordenado por timestamp; lanza ValueError si falta una columna
        o no queda ninguna fila valida.
    """
    df = pd.read_csv(ruta)
    faltantes = [col for col in ["timestamp", *COLUMNAS_REALES] if col not in df.columns]
    if faltantes:
        raise ValueError(f"faltan columnas requeridas: {', '.join(faltantes)}")
    df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
    df = df.dropna(subset=["timestamp"])
    df = df[df["timestamp"] <= fecha_fin]
    if df.empty:
        raise ValueError("no hay lecturas validas hasta la fecha final indicada")
    return df.sort_values("timestamp").reset_index(drop=True)


def estimar_temperatura_ambiente(df: pd.DataFrame, rng: np.random.Generator) -> pd.Series:
    """estima la temperatura del aire a partir de la del suelo.

    parametros:
        df: lecturas con las columnas timestamp y T_soil_C.
        rng: generador aleatorio para el ruido de la estimacion.

    que hace:
        suma a la temperatura del suelo el termino diurno del contrato,
        2.5 * sin((hora - 7) * pi / 12), mas un ruido normal de 0.4 grados.

    retorna:
        serie con la temperatura ambiente estimada, alineada con df.
    """
    hora = df["timestamp"].dt.hour + df["timestamp"].dt.minute / 60
    diurno = 2.5 * np.sin((hora - 7) * np.pi / 12)
    return df["T_soil_C"] + diurno + rng.normal(0, 0.4, len(df))


def remuestrear(df: pd.DataFrame, frecuencia: str) -> pd.DataFrame:
    """lleva las lecturas a una frecuencia fija interpolando los huecos.

    parametros:
        df: lecturas ordenadas con timestamp y las columnas numericas.
        frecuencia: paso de pandas, por ejemplo 1min.

    que hace:
        indexa por tiempo, crea la rejilla regular e interpola linealmente en
        el tiempo las medidas que faltan.

    retorna:
        dataframe con una fila por paso y las columnas timestamp y numericas.
    """
    por_tiempo = df.set_index("timestamp")[COLUMNAS_NUMERICAS]
    regular = por_tiempo.resample(frecuencia).mean().interpolate(method="time")
    return regular.reset_index()


def recortar_y_redondear(df: pd.DataFrame) -> pd.DataFrame:
    """deja las medidas dentro de los rangos del contrato y con 2 decimales.

    parametros:
        df: dataframe con las columnas numericas de las lecturas.

    que hace:
        recorta cada columna a su rango valido y redondea a 2 decimales.

    retorna:
        una copia del dataframe con los valores ajustados.
    """
    salida = df.copy()
    for columna, (minimo, maximo) in RANGOS.items():
        salida[columna] = salida[columna].clip(minimo, maximo).round(2)
    return salida


def rellenar_hacia_atras(base: pd.DataFrame, filas: int, rng: np.random.Generator) -> pd.DataFrame:
    """genera filas sinteticas repitiendo el patron real con ruido.

    parametros:
        base: lecturas reales a frecuencia fija (solo se usan las numericas).
        filas: cantidad de filas sinteticas que hacen falta.
        rng: generador aleatorio para las variaciones.

    que hace:
        repite el patron real las veces necesarias, se queda con el tramo final
        para que empalme con los datos reales y le suma un ruido pequeno por
        columna para no copiarlo exactamente.

    retorna:
        dataframe de solo columnas numericas con la cantidad de filas pedida.
    """
    patron = base[COLUMNAS_NUMERICAS]
    repeticiones = int(np.ceil(filas / len(patron))) + 1
    relleno = pd.concat([patron] * repeticiones, ignore_index=True).tail(filas)
    relleno = relleno.reset_index(drop=True)
    for columna, desviacion in RUIDO_EXPANSION.items():
        relleno[columna] = relleno[columna] + rng.normal(0, desviacion, filas)
    return relleno


def expandir_serie(
    df_real: pd.DataFrame,
    dias: int,
    fecha_fin: datetime,
    frecuencia: str = "1min",
    id_kit: str = "KIT_001",
    semilla: int = SEMILLA,
) -> pd.DataFrame:
    """expande lecturas reales a una serie continua de n dias.

    parametros:
        df_real: lecturas reales ya filtradas (ver leer_csv_real).
        dias: dias hacia atras desde fecha_fin que debe cubrir la serie.
        fecha_fin: ultimo instante de la serie.
        frecuencia: paso entre filas, por ejemplo 1min.
        id_kit: identificador que se escribe en cada fila.
        semilla: semilla del generador aleatorio, para repetir el resultado.

    que hace:
        estima la temperatura ambiente si el csv no la trae, remuestrea los
        datos reales, arma la rejilla completa y rellena los instantes sin
        dato real con el patron repetido mas ruido.

    retorna:
        dataframe con las columnas del dataset (id_kit, timestamp y medidas).
    """
    rng = np.random.default_rng(semilla)
    df = df_real.copy()
    if "temperatura_ambiente" not in df.columns:
        df["temperatura_ambiente"] = estimar_temperatura_ambiente(df, rng)
    real = remuestrear(df, frecuencia)
    rejilla = pd.date_range(fecha_fin - timedelta(days=dias), fecha_fin, freq=frecuencia)
    completo = pd.DataFrame({"timestamp": rejilla}).merge(real, on="timestamp", how="left")
    sin_dato = completo["VWC_20cm_%"].isna()
    relleno = rellenar_hacia_atras(real, int(sin_dato.sum()), rng)
    completo.loc[sin_dato, COLUMNAS_NUMERICAS] = relleno.to_numpy()
    completo = recortar_y_redondear(completo)
    completo["id_kit"] = id_kit
    return completo[COLUMNAS_SALIDA]


def derivar_kit(
    df_base: pd.DataFrame, id_kit: str, perfil: PerfilKit, semilla: int = SEMILLA
) -> pd.DataFrame:
    """deriva la serie de otro kit a partir de la serie real de KIT_001.

    parametros:
        df_base: serie del kit real con las columnas del dataset.
        id_kit: identificador del kit derivado.
        perfil: ajustes de fase, humedad, tension, temperatura y ruido.
        semilla: semilla del generador aleatorio.

    que hace:
        rota las medidas en el tiempo, aplica los sesgos del perfil, suma ruido
        y recorta a los rangos del contrato; conserva los timestamps originales.

    retorna:
        dataframe con las mismas columnas y filas que df_base para el nuevo kit.
    """
    rng = np.random.default_rng(semilla)
    medidas = np.roll(
        df_base[COLUMNAS_NUMERICAS].to_numpy(dtype=float), perfil.desfase_filas, axis=0
    )
    derivado = pd.DataFrame(medidas, columns=COLUMNAS_NUMERICAS)
    derivado[["VWC_20cm_%", "VWC_40cm_%"]] += perfil.sesgo_humedad
    derivado[["SWT_20cm_cBar", "SWT_40cm_cBar"]] *= perfil.factor_tension
    derivado[["T_soil_C", "temperatura_ambiente"]] += perfil.sesgo_temperatura
    derivado += rng.normal(0, perfil.ruido, derivado.shape)
    derivado = recortar_y_redondear(derivado)
    derivado["timestamp"] = df_base["timestamp"].to_numpy()
    derivado["id_kit"] = id_kit
    return derivado[COLUMNAS_SALIDA]


def cargar_dataset(ruta: Path = RUTA_DATASET) -> pd.DataFrame:
    """carga el dataset de lecturas reales del repo.

    parametros:
        ruta: csv con las columnas del dataset (por defecto data/dataset_suelo.csv).

    que hace:
        lee el csv, convierte el timestamp y ordena por tiempo.

    retorna:
        dataframe con las lecturas de KIT_001.
    """
    df = pd.read_csv(ruta, parse_dates=["timestamp"])
    return df.sort_values("timestamp").reset_index(drop=True)[COLUMNAS_SALIDA]


def series_por_kit(df_kit1: pd.DataFrame, semilla: int = SEMILLA) -> dict[str, pd.DataFrame]:
    """arma las series de los tres kits de una parcela.

    parametros:
        df_kit1: serie real de KIT_001.
        semilla: semilla base; cada kit derivado usa una semilla distinta.

    que hace:
        conserva KIT_001 tal cual y deriva KIT_002 y KIT_003 con sus perfiles.

    retorna:
        diccionario id_kit a dataframe, con KIT_001, KIT_002 y KIT_003.
    """
    series = {"KIT_001": df_kit1.assign(id_kit="KIT_001")[COLUMNAS_SALIDA]}
    for indice, (id_kit, perfil) in enumerate(PERFILES_DERIVADOS.items(), start=1):
        series[id_kit] = derivar_kit(df_kit1, id_kit, perfil, semilla + indice)
    return series


def crear_parser() -> argparse.ArgumentParser:
    """define los argumentos de linea de comandos.

    parametros:
        ninguno.

    que hace:
        registra los subcomandos expandir (csv real a n dias) y derivar
        (series de los tres kits desde el dataset).

    retorna:
        el parser configurado.
    """
    parser = argparse.ArgumentParser(description="genera series sinteticas de suelo")
    sub = parser.add_subparsers(dest="comando", required=True)
    expandir = sub.add_parser("expandir", help="expande un csv real a una serie de n dias")
    expandir.add_argument("--entrada", type=Path, required=True, help="csv con lecturas reales")
    expandir.add_argument("--salida", type=Path, required=True, help="csv expandido")
    expandir.add_argument("--dias", type=int, default=5, help="dias hacia atras a cubrir")
    expandir.add_argument("--frecuencia", default="1min", help="paso entre filas")
    expandir.add_argument("--id-kit", default="KIT_001", help="identificador del kit")
    expandir.add_argument("--semilla", type=int, default=SEMILLA, help="semilla aleatoria")
    derivar = sub.add_parser("derivar", help="deriva KIT_002 y KIT_003 desde el dataset")
    derivar.add_argument("--entrada", type=Path, default=RUTA_DATASET, help="dataset de KIT_001")
    derivar.add_argument("--salida", type=Path, required=True, help="csv con los tres kits")
    derivar.add_argument("--semilla", type=int, default=SEMILLA, help="semilla aleatoria")
    return parser


def main(argumentos: list[str] | None = None) -> int:
    """punto de entrada del script.

    parametros:
        argumentos: lista de argumentos; si es None se usa la linea de comandos.

    que hace:
        ejecuta el subcomando pedido y guarda el csv resultante.

    retorna:
        0 si termino bien. efecto secundario: escribe el csv de --salida.
    """
    args = crear_parser().parse_args(argumentos)
    if args.comando == "expandir":
        fecha_fin = datetime.now().replace(second=0, microsecond=0)
        real = leer_csv_real(args.entrada, fecha_fin)
        salida = expandir_serie(
            real, args.dias, fecha_fin, args.frecuencia, args.id_kit, args.semilla
        )
    else:
        series = series_por_kit(cargar_dataset(args.entrada), args.semilla)
        salida = pd.concat(series.values(), ignore_index=True)
    args.salida.parent.mkdir(parents=True, exist_ok=True)
    salida.to_csv(args.salida, index=False)
    print(f"archivo generado: {args.salida}")
    print(
        f"filas: {len(salida)}  desde {salida['timestamp'].min()} hasta {salida['timestamp'].max()}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
