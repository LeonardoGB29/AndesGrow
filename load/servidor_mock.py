"""servidor http local minimo que imita POST /lotes de la nube.

parametros:
    ninguno (modulo de clases y funciones).

que hace:
    levanta en un puerto libre un servidor de la libreria estandar que responde
    como la lambda de ingesta: 200 la primera vez que ve un lote_id, 409 si se
    repite, 400 si el lote no cumple el contrato y 401 si la clave no coincide.
    sirve para probar el simulador sin aws.

retorna:
    nada; el simulador y los tests usan iniciar_mock y detener_mock.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mensajes import serializar, validar_lote


class ServidorMock(ThreadingHTTPServer):
    """servidor con la memoria de los lotes ya recibidos.

    parametros:
        direccion: tupla (host, puerto); puerto 0 pide uno libre al sistema.
        api_key: clave esperada en x-api-key; cadena vacia desactiva la validacion.

    que hace:
        atiende cada conexion en un hilo y guarda los lote_id vistos para
        responder 409 a los repetidos.

    retorna:
        una instancia lista para serve_forever.
    """

    daemon_threads = True
    # cola de conexiones pendientes amplia para soportar cientos de fogs virtuales
    request_queue_size = 1024

    def __init__(self, direccion: tuple[str, int], api_key: str) -> None:
        """crea el servidor y su estado compartido.

        parametros:
            direccion: tupla (host, puerto).
            api_key: clave esperada en x-api-key.

        que hace:
            inicializa el conjunto de lotes vistos y el candado que lo protege.

        retorna:
            nada. efecto secundario: abre el socket de escucha.
        """
        super().__init__(direccion, ManejadorLotes)
        self.api_key = api_key
        self.lotes_vistos: set[str] = set()
        self.candado = threading.Lock()

    def registrar(self, lote_id: str) -> bool:
        """anota un lote_id y avisa si ya existia.

        parametros:
            lote_id: identificador del lote recibido.

        que hace:
            consulta y actualiza el conjunto de lotes bajo candado.

        retorna:
            true si el lote es nuevo, false si es un duplicado.
        """
        with self.candado:
            if lote_id in self.lotes_vistos:
                return False
            self.lotes_vistos.add(lote_id)
            return True


class ManejadorLotes(BaseHTTPRequestHandler):
    """atiende las peticiones http del servidor de prueba.

    parametros:
        los que entrega http.server por cada conexion.

    que hace:
        procesa POST /lotes con las respuestas de la seccion 6.1 del contrato y
        responde 404 al resto.

    retorna:
        nada; escribe la respuesta en el socket.
    """

    protocol_version = "HTTP/1.1"
    server: ServidorMock

    def do_POST(self) -> None:  # noqa: N802 (nombre impuesto por http.server)
        """responde a una peticion post.

        parametros:
            ninguno (usa la peticion en curso).

        que hace:
            lee el cuerpo, decide el codigo con evaluar y envia la respuesta json.

        retorna:
            nada. efecto secundario: escribe en el socket.
        """
        largo = int(self.headers.get("Content-Length", "0"))
        cuerpo = self.rfile.read(largo)
        codigo, respuesta = self.evaluar(cuerpo)
        datos = serializar(respuesta)
        self.send_response(codigo)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(datos)))
        self.end_headers()
        self.wfile.write(datos)

    def evaluar(self, cuerpo: bytes) -> tuple[int, dict[str, object]]:
        """decide la respuesta para un cuerpo recibido.

        parametros:
            cuerpo: bytes del cuerpo de la peticion.

        que hace:
            verifica ruta, clave, json y contrato, y registra el lote_id.

        retorna:
            tupla (codigo http, cuerpo de respuesta).
        """
        if self.path.rstrip("/") != "/lotes":
            return 404, {"error": "ruta inexistente"}
        if self.server.api_key and self.headers.get("x-api-key") != self.server.api_key:
            return 401, {"error": "x-api-key ausente o incorrecta"}
        try:
            lote = json.loads(cuerpo)
        except ValueError:
            return 400, {"error": "cuerpo json invalido"}
        errores = validar_lote(lote)
        if errores:
            return 400, {"error": "; ".join(errores)}
        nuevo = self.server.registrar(lote["lote_id"])
        return (200 if nuevo else 409), {
            "ok": True,
            "lote_id": lote["lote_id"],
            "duplicado": not nuevo,
        }

    def log_message(self, formato: str, *args: object) -> None:
        """silencia el registro por peticion de http.server.

        parametros:
            formato: plantilla del mensaje.
            args: valores de la plantilla.

        que hace:
            no escribe nada, para no inundar la consola durante la carga.

        retorna:
            nada.
        """


def iniciar_mock(api_key: str = "") -> tuple[ServidorMock, str]:
    """levanta el servidor de prueba en un puerto libre.

    parametros:
        api_key: clave esperada en x-api-key; vacia para no validar.

    que hace:
        crea el servidor en 127.0.0.1 con puerto asignado por el sistema y lo
        atiende en un hilo en segundo plano.

    retorna:
        tupla (servidor, url base). efecto secundario: abre un puerto local.
    """
    servidor = ServidorMock(("127.0.0.1", 0), api_key)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    return servidor, f"http://127.0.0.1:{servidor.server_address[1]}"


def detener_mock(servidor: ServidorMock) -> None:
    """detiene el servidor de prueba.

    parametros:
        servidor: instancia devuelta por iniciar_mock.

    que hace:
        corta el bucle de atencion y cierra el socket.

    retorna:
        nada. efecto secundario: libera el puerto.
    """
    servidor.shutdown()
    servidor.server_close()
