"""entrena el modelo de riego, lo evalua y opcionalmente lo sube a s3.

parametros:
    ninguno (las opciones llegan por la linea de comandos; ver --help).

que hace:
    se ejecuta desde fog/:

        python -m inferencia.scripts.train
        python -m inferencia.scripts.train --subir --bucket <bucket_datos>

    usa el clima real de arequipa (cache local), genera datos con el balance
    hidrico fao-56, entrena el random forest, lo guarda en MODEL_PATH y reporta
    metricas e importancia de variables. con --subir deja el .pkl en
    s3://{bucket}/modelos/riego_temporal_rf.pkl, de donde lo descarga fog-sync.

retorna:
    nada; al ejecutarse escribe el .pkl y, con --subir, lo publica en s3.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from sklearn.metrics import mean_absolute_error, r2_score
from sklearn.model_selection import train_test_split

from inferencia.app.clima import cargar as cargar_clima
from inferencia.app.model import entrenar, generar_datos, importancia, ruta_modelo

CLAVE_S3 = "modelos/riego_temporal_rf.pkl"


def entrenar_y_evaluar() -> Path:
    """entrena el modelo con el 80% de los datos y lo evalua con el resto.

    parametros:
        ninguno (usa MODEL_PATH para guardar el modelo).

    que hace:
        genera los datos sinteticos, entrena, guarda el .pkl e imprime r2, mae
        y la importancia de cada variable.

    retorna:
        la ruta del .pkl guardado. efecto secundario: sobrescribe el modelo.
    """
    clima = cargar_clima()
    et0 = [dia["et0"] for dia in clima]
    print(f"clima: {len(clima)} dias reales | et0 de {min(et0):.1f} a {max(et0):.1f} mm/dia\n")

    X, y = generar_datos()
    X_entreno, X_prueba, y_entreno, y_prueba = train_test_split(
        X, y, test_size=0.2, random_state=42
    )
    modelo = entrenar(X_entreno, y_entreno)

    pred = modelo.predict(X_prueba)
    print(f"r2:  {r2_score(y_prueba, pred):.3f}   (1.0 = perfecto)")
    print(f"mae: {mean_absolute_error(y_prueba, pred):.2f} min de error promedio\n")
    print("importancia de variables:")
    for variable, peso in importancia().items():
        print(f"  {variable:34s} {peso}")
    return ruta_modelo()


def subir_modelo(ruta: Path, bucket: str) -> str:
    """sube el modelo al bucket de datos.

    parametros:
        ruta: archivo .pkl local.
        bucket: nombre del bucket de datos (output bucket_datos de terraform).

    que hace:
        sube el archivo a modelos/riego_temporal_rf.pkl; el versionado del
        bucket genera la version que consulta el fog.

    retorna:
        la uri s3 del objeto. efecto secundario: usa las credenciales de aws
        del entorno y escribe en s3.
    """
    # boto3 solo hace falta al subir: va en requirements-dev.txt, no en la imagen
    import boto3

    boto3.client("s3").upload_file(str(ruta), bucket, CLAVE_S3)
    return f"s3://{bucket}/{CLAVE_S3}"


def main() -> None:
    """punto de entrada del entrenamiento.

    parametros:
        ninguno (lee los argumentos de la linea de comandos).

    que hace:
        entrena y evalua; con --subir publica el modelo en s3.

    retorna:
        nada.
    """
    parser = argparse.ArgumentParser(description="entrena el modelo de riego de andesgrow")
    parser.add_argument("--subir", action="store_true", help="sube el .pkl a s3 al terminar")
    parser.add_argument(
        "--bucket",
        default=os.getenv("BUCKET_DATOS", ""),
        help="bucket de datos; por defecto la variable BUCKET_DATOS",
    )
    args = parser.parse_args()
    if args.subir and not args.bucket:
        parser.error("--subir necesita --bucket o la variable BUCKET_DATOS")
    ruta = entrenar_y_evaluar()
    print(f"\nmodelo guardado en {ruta}")
    if args.subir:
        print(f"modelo subido a {subir_modelo(ruta, args.bucket)}")


if __name__ == "__main__":
    main()
