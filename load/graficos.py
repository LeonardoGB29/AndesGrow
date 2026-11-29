"""graficos de los experimentos e1 a e6 a partir de los csv de resultados.

parametros:
    ninguno (modulo con funciones y una interfaz de linea de comandos).

que hace:
    genera un png por experimento en docs/resultados/ con los csv que existan
    y avisa de los que faltan sin detenerse. usa solo el verde del proyecto
    (#15803D) y tonos de gris.

retorna:
    nada; como script escribe los png y lista en consola lo generado y lo omitido.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Sequence
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt  # noqa: E402 (el backend se fija antes de importar pyplot)
from matplotlib.axes import Axes  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

from comun import DIR_RESULTADOS, leer_csv, percentil  # noqa: E402

VERDE = "#15803D"
GRIS_OSCURO = "#374151"
GRIS_MEDIO = "#9CA3AF"
GRIS_CLARO = "#D1D5DB"
SERIE_COLORES = [VERDE, GRIS_MEDIO, GRIS_OSCURO]

Filas = list[dict[str, str]]


def nueva_figura(titulo: str, columnas: int = 1) -> tuple[Figure, list[Axes]]:
    """crea una figura con el estilo del proyecto.

    parametros:
        titulo: titulo general de la figura.
        columnas: cantidad de paneles en una fila.

    que hace:
        crea los ejes, quita los bordes superior y derecho y pone rejilla gris
        horizontal y textos en gris oscuro.

    retorna:
        tupla (figura, lista de ejes).
    """
    figura, ejes = plt.subplots(1, columnas, figsize=(6.4 * columnas, 4.2), squeeze=False)
    figura.suptitle(titulo, color=GRIS_OSCURO, fontsize=13)
    for eje in ejes[0]:
        eje.spines[["top", "right"]].set_visible(False)
        eje.spines[["left", "bottom"]].set_color(GRIS_MEDIO)
        eje.tick_params(colors=GRIS_OSCURO)
        eje.grid(axis="y", color=GRIS_CLARO, linewidth=0.8)
        eje.set_axisbelow(True)
    return figura, list(ejes[0])


def guardar(figura: Figure, ruta: Path) -> Path:
    """guarda una figura como png y la cierra.

    parametros:
        figura: figura de matplotlib ya dibujada.
        ruta: archivo png de salida.

    que hace:
        ajusta los margenes, escribe el png a 150 dpi y libera la figura.

    retorna:
        la ruta escrita. efecto secundario: crea o reemplaza el png.
    """
    ruta.parent.mkdir(parents=True, exist_ok=True)
    figura.tight_layout()
    figura.savefig(ruta, dpi=150)
    plt.close(figura)
    return ruta


def barras_agrupadas(
    eje: Axes, grupos: Sequence[str], series: dict[str, Sequence[float]], etiqueta_y: str
) -> None:
    """dibuja barras agrupadas con los colores del proyecto.

    parametros:
        eje: eje donde dibujar.
        grupos: etiquetas del eje x, una por grupo.
        series: valores por nombre de serie, con un valor por grupo.
        etiqueta_y: texto del eje y.

    que hace:
        reparte las series dentro de cada grupo, anota el valor sobre cada
        barra y agrega la leyenda si hay mas de una serie.

    retorna:
        nada. efecto secundario: modifica el eje.
    """
    ancho = 0.8 / len(series)
    for indice, (nombre, valores) in enumerate(series.items()):
        posiciones = [x - 0.4 + ancho * (indice + 0.5) for x in range(len(grupos))]
        barras = eje.bar(
            posiciones, valores, ancho * 0.92, label=nombre, color=SERIE_COLORES[indice % 3]
        )
        eje.bar_label(barras, fmt="%.4g", color=GRIS_OSCURO, fontsize=8, padding=2)
    eje.set_xticks(range(len(grupos)), grupos)
    eje.set_ylabel(etiqueta_y, color=GRIS_OSCURO)
    if len(series) > 1:
        eje.legend(frameon=False, labelcolor=GRIS_OSCURO)


def grafico_e1(filas: Filas, salida: Path) -> Path:
    """grafica la latencia de decision por modo (e1).

    parametros:
        filas: filas de e1_latencia.csv (columnas modo y rtt_ms).
        salida: png de salida.

    que hace:
        calcula mediana y p95 por modo y los dibuja como barras agrupadas.

    retorna:
        la ruta del png.
    """
    modos = sorted({fila["modo"] for fila in filas})
    valores = {modo: [float(f["rtt_ms"]) for f in filas if f["modo"] == modo] for modo in modos}
    figura, (eje,) = nueva_figura("E1: latencia de decision, fog frente a nube")
    series = {
        "mediana": [percentil(valores[modo], 50) for modo in modos],
        "p95": [percentil(valores[modo], 95) for modo in modos],
    }
    barras_agrupadas(
        eje, [f"{modo} (n={len(valores[modo])})" for modo in modos], series, "rtt (ms)"
    )
    return guardar(figura, salida)


def grafico_e2(filas: Filas, salida: Path) -> Path:
    """grafica bytes y requests por hora, crudo frente a lotes (e2).

    parametros:
        filas: filas de e2_ancho_banda.csv.
        salida: png de salida.

    que hace:
        dibuja dos paneles (kb por hora y requests por hora) con una barra por
        fuente y modo; los lotes van en verde y el envio crudo en gris.

    retorna:
        la ruta del png.
    """
    etiquetas = [f"{fila['fuente']}\n{fila['modo']}" for fila in filas]
    colores = [VERDE if fila["modo"] == "lotes" else GRIS_MEDIO for fila in filas]
    figura, ejes = nueva_figura("E2: ancho de banda, crudo frente a lotes de 60 s", columnas=2)
    paneles = (
        ("bytes_por_hora", 1 / 1024, "kB por hora"),
        ("requests_por_hora", 1.0, "requests por hora"),
    )
    for eje, (columna, factor, titulo) in zip(ejes, paneles, strict=True):
        barras = eje.bar(etiquetas, [float(f[columna]) * factor for f in filas], color=colores)
        eje.bar_label(barras, fmt="%.4g", color=GRIS_OSCURO, fontsize=8, padding=2)
        eje.set_ylabel(titulo, color=GRIS_OSCURO)
    return guardar(figura, salida)


def grafico_e3(filas: Filas, salida: Path) -> Path:
    """grafica la cola de lotes pendientes durante el corte de internet (e3).

    parametros:
        filas: filas de e3_corte.csv (columnas minuto y lotes_pendientes).
        salida: png de salida.

    que hace:
        dibuja la cantidad de lotes pendientes en el tiempo, que sube durante
        el corte y vuelve a cero al resincronizar.

    retorna:
        la ruta del png.
    """
    minutos = [float(fila["minuto"]) for fila in filas]
    pendientes = [float(fila["lotes_pendientes"]) for fila in filas]
    figura, (eje,) = nueva_figura("E3: cola offline durante un corte de internet")
    eje.plot(minutos, pendientes, color=VERDE, linewidth=2, marker="o", markersize=4)
    eje.fill_between(minutos, pendientes, color=GRIS_CLARO, alpha=0.6)
    eje.set_xlabel("minuto del experimento", color=GRIS_OSCURO)
    eje.set_ylabel("lotes pendientes en la cola", color=GRIS_OSCURO)
    return guardar(figura, salida)


def grafico_e4(filas: Filas, salida: Path) -> Path:
    """grafica latencia y exito por nivel de fogs virtuales (e4).

    parametros:
        filas: filas de e4_simulador.csv.
        salida: png de salida.

    que hace:
        calcula p50, p95 y p99 de la latencia de los envios con respuesta http
        por nivel, y el porcentaje de exito (200 o 409) en un segundo panel.

    retorna:
        la ruta del png.
    """
    niveles = sorted({int(fila["nivel"]) for fila in filas})
    por_nivel = {nivel: [f for f in filas if int(f["nivel"]) == nivel] for nivel in niveles}
    latencias = {
        nivel: [float(f["latencia_ms"]) for f in grupo if f["codigo"].isdigit()]
        for nivel, grupo in por_nivel.items()
    }
    exito = [
        100 * sum(f["codigo"] in ("200", "409") for f in grupo) / len(grupo)
        for grupo in por_nivel.values()
    ]
    figura, ejes = nueva_figura("E4: escalabilidad de la ingesta serverless", columnas=2)
    series = {f"p{p}": [percentil(latencias[n], p) for n in niveles] for p in (50, 95, 99)}
    etiquetas = [f"{nivel} fogs" for nivel in niveles]
    barras_agrupadas(ejes[0], etiquetas, series, "latencia (ms)")
    barras_agrupadas(ejes[1], etiquetas, {"exito": exito}, "envios con 200 o 409 (%)")
    return guardar(figura, salida)


def grafico_e5(filas: Filas, salida: Path) -> Path:
    """grafica el tiempo hasta la alerta al apagar un nodo (e5).

    parametros:
        filas: filas de e5_fallo_nodo.csv (repeticion y segundos_hasta_alerta).
        salida: png de salida.

    que hace:
        dibuja una barra por repeticion y una linea gris con la mediana.

    retorna:
        la ruta del png.
    """
    repeticiones = [fila["repeticion"] for fila in filas]
    segundos = [float(fila["segundos_hasta_alerta"]) for fila in filas]
    figura, (eje,) = nueva_figura("E5: tiempo hasta la alerta por nodo edge caido")
    barras_agrupadas(eje, repeticiones, {"segundos": segundos}, "segundos hasta el correo de SNS")
    mediana = percentil(segundos, 50)
    eje.axhline(mediana, color=GRIS_OSCURO, linestyle="--", linewidth=1)
    eje.set_xlabel(f"repeticion (mediana {mediana:.0f} s)", color=GRIS_OSCURO)
    return guardar(figura, salida)


def grafico_e6(filas: Filas, salida: Path) -> Path:
    """grafica el costo mensual serverless frente a k3s (e6).

    parametros:
        filas: filas de e6_costo.csv.
        salida: png de salida.

    que hace:
        dibuja el costo de cada alternativa por nivel de fogs y anota el punto
        de equilibrio si existe.

    retorna:
        la ruta del png.
    """
    figura, (eje,) = nueva_figura("E6: costo mensual, serverless frente a k3s en EC2")
    series = {
        "serverless": [float(fila["serverless_usd"]) for fila in filas],
        "k3s en EC2": [float(fila["k3s_usd"]) for fila in filas],
    }
    barras_agrupadas(eje, [f"{fila['fogs']} fogs" for fila in filas], series, "USD por mes")
    equilibrio = filas[0].get("equilibrio_fogs", "")
    if equilibrio:
        eje.set_xlabel(f"punto de equilibrio: {float(equilibrio):.0f} fogs", color=GRIS_OSCURO)
    return guardar(figura, salida)


GRAFICOS: list[tuple[str, str, Callable[[Filas, Path], Path]]] = [
    ("e1_latencia.csv", "e1_latencia.png", grafico_e1),
    ("e2_ancho_banda.csv", "e2_ancho_banda.png", grafico_e2),
    ("e3_corte.csv", "e3_corte.png", grafico_e3),
    ("e4_simulador.csv", "e4_escalabilidad.png", grafico_e4),
    ("e5_fallo_nodo.csv", "e5_fallo_nodo.png", grafico_e5),
    ("e6_costo.csv", "e6_costo.png", grafico_e6),
]


def generar_todos(directorio: Path) -> list[Path]:
    """genera los graficos de los experimentos que tengan csv.

    parametros:
        directorio: carpeta con los csv de resultados; ahi se guardan los png.

    que hace:
        recorre los experimentos, grafica los que tienen datos y avisa de los
        csv que faltan o estan vacios.

    retorna:
        lista de png generados. efecto secundario: escribe archivos y consola.
    """
    generados: list[Path] = []
    for nombre_csv, nombre_png, graficar in GRAFICOS:
        origen = directorio / nombre_csv
        filas = leer_csv(origen) if origen.exists() else []
        if not filas:
            print(f"aviso: se omite {nombre_png}, falta o esta vacio {origen}")
            continue
        generados.append(graficar(filas, directorio / nombre_png))
        print(f"generado {generados[-1]}")
    return generados


def main(argumentos: list[str] | None = None) -> int:
    """punto de entrada del script.

    parametros:
        argumentos: lista de argumentos; si es None se usa la linea de comandos.

    que hace:
        genera los png de la carpeta de resultados indicada.

    retorna:
        0 si genero al menos un grafico, 1 si no habia ningun csv.
    """
    parser = argparse.ArgumentParser(description="graficos de los experimentos e1 a e6")
    parser.add_argument("--resultados", type=Path, default=DIR_RESULTADOS, help="carpeta de csv")
    args = parser.parse_args(argumentos)
    return 0 if generar_todos(args.resultados) else 1


if __name__ == "__main__":
    raise SystemExit(main())
