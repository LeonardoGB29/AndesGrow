"""instala el firmware de andesgrow en un esp32 conectado por usb.

uso (desde edge/esp32-nodo):
    python instalar.py              # detecta el puerto, compila, sube y muestra el arranque
    python instalar.py --puerto COM5
    python instalar.py --solo-monitor

que hace:
    instala platformio con pip si falta, busca el puerto del esp32 (chip cp210x o
    ch340), compila y sube el entorno nodo, y despues lee el puerto serie para
    mostrar que hardware detecto el kit, la red y la clave de su portal y el nombre
    que recibio. no hace falta config.h: sin el, el kit arranca con su portal abierto.

retorna:
    codigo 0 si la subida salio bien; distinto de 0 si fallo.
"""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
import time
from pathlib import Path

CARPETA = Path(__file__).resolve().parent
VELOCIDAD_SERIE = 115200
# chips usb-serie habituales de las placas esp32.
CHIPS_USB = ("CP210", "CH340", "CH910", "USB-SERIAL", "UART")
SEGUNDOS_MONITOR = 90
# lineas del arranque que interesan a quien instala; el resto se omite.
CLAVES_LOG = ("andesgrow ", "portal:", "wifi:", "mqtt:", "nombre:", "hardware:", "rtt ")


def asegurar_platformio() -> None:
    """instala platformio con pip si no esta disponible en este python."""
    if importlib.util.find_spec("platformio") is not None:
        return
    print("instalando platformio (solo la primera vez)...")
    subprocess.run([sys.executable, "-m", "pip", "install", "--user", "platformio"], check=True)


def buscar_puerto() -> str | None:
    """devuelve el puerto del esp32, o None si no hay uno claro.

    retorna:
        el nombre del puerto (COM7, /dev/ttyUSB0...) si hay exactamente una placa
        con un chip usb-serie conocido.
    """
    from serial.tools import list_ports  # viene con platformio

    candidatos = [
        puerto.device
        for puerto in list_ports.comports()
        if any(chip in f"{puerto.description} {puerto.hwid}".upper() for chip in CHIPS_USB)
    ]
    if len(candidatos) == 1:
        return candidatos[0]
    if candidatos:
        print(f"hay varias placas: {', '.join(candidatos)}; elige una con --puerto")
    else:
        print("no se encontro el esp32: revisa el cable usb (de datos) y el driver cp210x o ch340")
    return None


def subir(puerto: str) -> bool:
    """compila y sube el entorno nodo. retorna true si platformio termino bien."""
    print(f"compilando y subiendo a {puerto} (la primera vez tarda varios minutos)...")
    orden = [sys.executable, "-m", "platformio", "run", "-e", "nodo", "-t", "upload",
             "--upload-port", puerto]
    return subprocess.run(orden, cwd=CARPETA).returncode == 0


def monitorear(puerto: str, segundos: int) -> None:
    """reinicia la placa y muestra las lineas utiles del arranque.

    parametros:
        puerto: puerto serie del esp32.
        segundos: tiempo maximo de lectura.
    """
    import serial  # viene con platformio

    print(f"\nleyendo el arranque del kit ({segundos} s; ctrl+c para salir)\n")
    with serial.Serial(puerto, VELOCIDAD_SERIE, timeout=0.5) as conexion:
        # pulso en rts: reinicia el esp32 sin dejarlo en modo de carga (dtr en alto).
        conexion.dtr = False
        conexion.rts = True
        time.sleep(0.1)
        conexion.rts = False
        fin = time.monotonic() + segundos
        while time.monotonic() < fin:
            linea = conexion.readline().decode("utf-8", "replace").strip()
            if linea.startswith(CLAVES_LOG):
                print(f"  {linea}")
            if linea.startswith("rtt "):
                print("\nlisto: el kit envia lecturas al fog y recibe sus ordenes.")
                return
    print("\nsin lecturas aun. si el kit no tiene red, conectate a la red que muestra su")
    print("pantalla (o la linea 'portal:' de arriba) y abre http://192.168.4.1")


def main() -> int:
    """punto de entrada; ver la documentacion del modulo."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--puerto", help="puerto del esp32 (por defecto se detecta)")
    parser.add_argument("--solo-monitor", action="store_true", help="no sube, solo muestra el log")
    parser.add_argument("--segundos", type=int, default=SEGUNDOS_MONITOR)
    args = parser.parse_args()

    asegurar_platformio()
    puerto = args.puerto or buscar_puerto()
    if puerto is None:
        return 1
    if not args.solo_monitor and not subir(puerto):
        print("la subida fallo: prueba otro cable o mantén BOOT al empezar la carga")
        return 2
    try:
        monitorear(puerto, args.segundos)
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
