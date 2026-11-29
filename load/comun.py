"""utilidades compartidas por las herramientas de carga y experimentos.

parametros:
    ninguno (modulo de funciones).

que hace:
    define las rutas del repo, carga el archivo .env local, calcula percentiles
    y lee o escribe los csv de resultados.

retorna:
    nada; las funciones se importan desde los demas scripts de load/.
"""

from __future__ import annotations

import csv
import math
import os
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

RAIZ_REPO = Path(__file__).resolve().parent.parent
RUTA_DATASET = RAIZ_REPO / "data" / "dataset_suelo.csv"
DIR_RESULTADOS = RAIZ_REPO / "docs" / "resultados"
RUTA_ENV = Path(__file__).resolve().parent / ".env"


def cargar_env(ruta: Path = RUTA_ENV) -> None:
    """carga variables de un archivo .env sin pisar las que ya existen.

    parametros:
        ruta: archivo con lineas CLAVE=valor; se ignora si no existe.

    que hace:
        lee cada linea que no sea comentario y la registra en el entorno del
        proceso solo si la variable aun no esta definida.

    retorna:
        nada. efecto secundario: modifica os.environ.
    """
    if not ruta.exists():
        return
    for linea in ruta.read_text(encoding="utf-8").splitlines():
        limpia = linea.strip()
        if not limpia or limpia.startswith("#") or "=" not in limpia:
            continue
        clave, valor = limpia.split("=", 1)
        os.environ.setdefault(clave.strip(), valor.strip())


def percentil(valores: Sequence[float], p: float) -> float:
    """calcula un percentil con interpolacion lineal.

    parametros:
        valores: muestras numericas, en cualquier orden.
        p: percentil pedido, de 0 a 100.

    que hace:
        ordena las muestras e interpola entre las dos posiciones vecinas, igual
        que el metodo lineal por defecto de numpy.

    retorna:
        el valor del percentil; 0.0 si no hay muestras.
    """
    if not valores:
        return 0.0
    ordenados = sorted(valores)
    posicion = (len(ordenados) - 1) * p / 100
    abajo = math.floor(posicion)
    arriba = math.ceil(posicion)
    peso = posicion - abajo
    return ordenados[abajo] * (1 - peso) + ordenados[arriba] * peso


def escribir_csv(
    ruta: Path, columnas: Sequence[str], filas: Iterable[Mapping[str, object]]
) -> Path:
    """escribe un csv de resultados con cabecera.

    parametros:
        ruta: archivo de salida; se crean las carpetas que falten.
        columnas: nombres de columna en el orden de salida.
        filas: registros con una clave por columna.

    que hace:
        crea la carpeta destino y vuelca las filas reemplazando el archivo.

    retorna:
        la ruta escrita. efecto secundario: crea o reemplaza el archivo.
    """
    ruta.parent.mkdir(parents=True, exist_ok=True)
    with ruta.open("w", newline="", encoding="utf-8") as archivo:
        escritor = csv.DictWriter(archivo, fieldnames=list(columnas))
        escritor.writeheader()
        escritor.writerows(filas)
    return ruta


def leer_csv(ruta: Path) -> list[dict[str, str]]:
    """lee un csv con cabecera a una lista de registros.

    parametros:
        ruta: archivo csv existente.

    que hace:
        abre el archivo en utf-8 y convierte cada fila en un diccionario de texto.

    retorna:
        lista de filas; cada valor llega como texto sin convertir.
    """
    with ruta.open(newline="", encoding="utf-8") as archivo:
        return list(csv.DictReader(archivo))


def reemplazar_filas(
    ruta: Path,
    columnas: Sequence[str],
    nuevas: Sequence[Mapping[str, object]],
    claves: Sequence[str],
) -> Path:
    """actualiza un csv quitando las filas viejas que chocan con las nuevas.

    parametros:
        ruta: csv de resultados; puede no existir todavia.
        columnas: nombres de columna en el orden de salida.
        nuevas: filas recien medidas.
        claves: columnas que identifican una medicion (por ejemplo fuente y modo).

    que hace:
        conserva las filas previas cuya combinacion de claves no aparece en las
        nuevas y agrega las nuevas al final, para repetir una medicion sin
        duplicarla ni perder las de otros modos.

    retorna:
        la ruta escrita. efecto secundario: crea o reemplaza el archivo.
    """
    previas = leer_csv(ruta) if ruta.exists() else []
    repetidas = {tuple(str(fila[clave]) for clave in claves) for fila in nuevas}
    vigentes = [
        fila for fila in previas if tuple(fila.get(clave, "") for clave in claves) not in repetidas
    ]
    return escribir_csv(ruta, columnas, [*vigentes, *nuevas])


def imprimir_tabla(columnas: Sequence[str], filas: Sequence[Mapping[str, object]]) -> None:
    """imprime una tabla de texto alineada en la consola.

    parametros:
        columnas: nombres de columna a mostrar, en orden.
        filas: registros con una clave por columna.

    que hace:
        calcula el ancho de cada columna segun su contenido y escribe la
        cabecera y las filas separadas por dos espacios.

    retorna:
        nada. efecto secundario: escribe en la salida estandar.
    """
    textos = [[str(fila.get(columna, "")) for columna in columnas] for fila in filas]
    anchos = [
        max(len(columna), *(len(texto[i]) for texto in textos)) if textos else len(columna)
        for i, columna in enumerate(columnas)
    ]
    print("  ".join(columna.ljust(ancho) for columna, ancho in zip(columnas, anchos, strict=True)))
    for texto in textos:
        print("  ".join(celda.rjust(ancho) for celda, ancho in zip(texto, anchos, strict=True)))
