"""almacen sqlite compartido del fog.

parametros:
    ninguno (la ruta de la base llega por DB_PATH a traves de cada servicio).

que hace:
    este modulo es el unico lugar donde se define el esquema de la base que
    comparten fog-inferencia (escribe lecturas, decisiones, estado y metricas) y
    fog-sync (lee la ventana, mantiene la cola y sus contadores). los dos
    contenedores abren el mismo archivo del volumen fog-data, por eso se usa wal y
    busy_timeout.

retorna:
    nada; define la clase almacen, el esquema y ruta_predeterminada.
"""

from __future__ import annotations

import sqlite3
import tempfile
import threading
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

ESPERA_BLOQUEO_MS = 10_000

ESQUEMA = """
CREATE TABLE IF NOT EXISTS lecturas (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    id_kit        TEXT    NOT NULL,
    seq           INTEGER NOT NULL,
    ts_envio_ms   INTEGER NOT NULL,
    timestamp     TEXT    NOT NULL,
    hum20         REAL    NOT NULL,
    hum40         REAL    NOT NULL,
    temp_suelo    REAL    NOT NULL,
    tension20     REAL    NOT NULL,
    tension40     REAL    NOT NULL,
    temp_ambiente REAL    NOT NULL,
    modo          TEXT    NOT NULL,
    cuerpo        TEXT    NOT NULL,
    bytes_json    INTEGER NOT NULL,
    recibido_ms   INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS decisiones (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    id_kit         TEXT    NOT NULL,
    seq_ref        INTEGER,
    accion         TEXT    NOT NULL,
    minutos        INTEGER NOT NULL,
    estado_hidrico TEXT    NOT NULL,
    ts_decision_ms INTEGER NOT NULL,
    origen         TEXT    NOT NULL,
    mensaje        TEXT    NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS decisiones_por_seq ON decisiones (id_kit, seq_ref);
CREATE TABLE IF NOT EXISTS estado_kits (
    id_kit            TEXT PRIMARY KEY,
    online            INTEGER NOT NULL,
    estado_mqtt       TEXT,
    ultima_lectura_ms INTEGER,
    accion            TEXT    NOT NULL,
    minutos           INTEGER NOT NULL,
    estado_hidrico    TEXT    NOT NULL,
    actualizado_ms    INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS metricas_rtt (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    id_kit          TEXT    NOT NULL,
    seq_ref         INTEGER NOT NULL,
    rtt_ms          INTEGER NOT NULL,
    ts_envio_ms     INTEGER NOT NULL,
    ts_recepcion_ms INTEGER NOT NULL,
    modo_decision   TEXT    NOT NULL,
    recibido_ms     INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS cola (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    clave          TEXT    NOT NULL UNIQUE,
    ruta           TEXT    NOT NULL,
    cuerpo         TEXT    NOT NULL,
    estado         TEXT    NOT NULL DEFAULT 'pendiente'
                   CHECK (estado IN ('pendiente', 'enviado', 'rechazado')),
    intentos       INTEGER NOT NULL DEFAULT 0,
    ultimo_codigo  INTEGER,
    creado_ms      INTEGER NOT NULL,
    actualizado_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS cola_por_estado ON cola (estado, id);
CREATE TABLE IF NOT EXISTS contadores (
    nombre TEXT PRIMARY KEY,
    valor  INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS ajustes (
    clave TEXT PRIMARY KEY,
    valor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS resincronizaciones (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    inicio_ms   INTEGER NOT NULL,
    fin_ms      INTEGER NOT NULL,
    duracion_ms INTEGER NOT NULL,
    entregados  INTEGER NOT NULL
);
"""

# nombre del campo en el contrato -> columna de la tabla lecturas
COLUMNAS_MEDIDA = {
    "VWC_20cm_%": "hum20",
    "VWC_40cm_%": "hum40",
    "T_soil_C": "temp_suelo",
    "SWT_20cm_cBar": "tension20",
    "SWT_40cm_cBar": "tension40",
    "temperatura_ambiente": "temp_ambiente",
}


def ruta_predeterminada() -> str:
    """da la ruta de la base cuando DB_PATH no esta definido.

    parametros:
        ninguno.

    que hace:
        usa una carpeta propia dentro de la carpeta temporal del sistema, para
        que al ejecutar sin docker no queden archivos de sqlite en el repo.

    retorna:
        ruta del archivo andesgrow.db.
    """
    return str(Path(tempfile.gettempdir()) / "andesgrow-fog" / "andesgrow.db")


class Almacen:
    """conexion sqlite del fog con el esquema compartido.

    parametros:
        ruta: archivo de la base (DB_PATH); se crea con sus carpetas si falta.

    que hace:
        abre la base en modo wal con busy_timeout, crea las tablas que falten y
        serializa el acceso entre hilos con un candado reentrante.

    retorna:
        el objeto almacen listo para leer y escribir.
    """

    def __init__(self, ruta: str | Path) -> None:
        """abre la base y asegura el esquema.

        parametros:
            ruta: archivo de la base de datos.

        que hace:
            configura wal, busy_timeout y synchronous normal, y ejecuta el esquema.

        retorna:
            nada. efecto secundario: crea el archivo y las tablas si no existen.
        """
        Path(ruta).parent.mkdir(parents=True, exist_ok=True)
        self._candado = threading.RLock()
        self._nivel = 0
        self._con = sqlite3.connect(
            str(ruta),
            timeout=ESPERA_BLOQUEO_MS / 1000,
            isolation_level=None,
            check_same_thread=False,
        )
        self._con.row_factory = sqlite3.Row
        self._con.execute(f"PRAGMA busy_timeout = {ESPERA_BLOQUEO_MS}")
        self._con.execute("PRAGMA journal_mode = WAL")
        self._con.execute("PRAGMA synchronous = NORMAL")
        self._con.executescript(ESQUEMA)

    def cerrar(self) -> None:
        """cierra la conexion.

        parametros:
            ninguno.

        que hace:
            libera el archivo de la base.

        retorna:
            nada.
        """
        with self._candado:
            self._con.close()

    @contextmanager
    def transaccion(self) -> Iterator[sqlite3.Connection]:
        """agrupa varias escrituras en una sola transaccion.

        parametros:
            ninguno.

        que hace:
            toma el candado y abre begin immediate; si ya hay una transaccion
            abierta en este hilo se une a ella. confirma al salir o revierte si
            hubo una excepcion.

        retorna:
            la conexion sqlite para ejecutar sentencias dentro del bloque.
        """
        with self._candado:
            externa = self._nivel == 0
            if externa:
                self._con.execute("BEGIN IMMEDIATE")
            self._nivel += 1
            try:
                yield self._con
            except BaseException:
                self._nivel -= 1
                if externa:
                    self._con.execute("ROLLBACK")
                raise
            else:
                self._nivel -= 1
                if externa:
                    self._con.execute("COMMIT")

    def consultar(self, sql: str, parametros: Sequence[Any] = ()) -> list[sqlite3.Row]:
        """ejecuta una consulta de lectura.

        parametros:
            sql: sentencia select.
            parametros: valores para los marcadores de la sentencia.

        que hace:
            corre la consulta bajo el candado.

        retorna:
            lista de filas (sqlite3.row).
        """
        with self._candado:
            return self._con.execute(sql, parametros).fetchall()

    def ejecutar(self, sql: str, parametros: Sequence[Any] = ()) -> int:
        """ejecuta una sentencia de escritura.

        parametros:
            sql: sentencia insert, update o delete.
            parametros: valores para los marcadores de la sentencia.

        que hace:
            corre la sentencia dentro de una transaccion (propia o la ya abierta).

        retorna:
            el rowid de la ultima fila insertada.
        """
        with self.transaccion() as con:
            return int(con.execute(sql, parametros).lastrowid or 0)

    def incrementar(self, nombre: str, delta: int = 1) -> int:
        """suma a un contador persistente.

        parametros:
            nombre: nombre del contador.
            delta: cantidad a sumar.

        que hace:
            crea el contador en cero si no existe y le suma delta.

        retorna:
            el valor del contador despues de sumar.
        """
        with self.transaccion() as con:
            con.execute(
                "INSERT INTO contadores (nombre, valor) VALUES (?, ?) "
                "ON CONFLICT (nombre) DO UPDATE SET valor = valor + excluded.valor",
                (nombre, delta),
            )
            fila = con.execute(
                "SELECT valor FROM contadores WHERE nombre = ?", (nombre,)
            ).fetchone()
            return int(fila["valor"])

    def fijar_contador(self, nombre: str, valor: int) -> None:
        """escribe el valor de un contador persistente.

        parametros:
            nombre: nombre del contador.
            valor: valor nuevo.

        que hace:
            inserta o reemplaza el contador.

        retorna:
            nada.
        """
        self.ejecutar(
            "INSERT INTO contadores (nombre, valor) VALUES (?, ?) "
            "ON CONFLICT (nombre) DO UPDATE SET valor = excluded.valor",
            (nombre, valor),
        )

    def contador(self, nombre: str) -> int:
        """lee un contador persistente.

        parametros:
            nombre: nombre del contador.

        que hace:
            busca el contador en la tabla contadores.

        retorna:
            su valor, o 0 si todavia no existe.
        """
        filas = self.consultar("SELECT valor FROM contadores WHERE nombre = ?", (nombre,))
        return int(filas[0]["valor"]) if filas else 0

    def contadores(self) -> dict[str, int]:
        """lee todos los contadores.

        parametros:
            ninguno.

        que hace:
            recorre la tabla contadores.

        retorna:
            diccionario nombre -> valor.
        """
        filas = self.consultar("SELECT nombre, valor FROM contadores ORDER BY nombre")
        return {fila["nombre"]: int(fila["valor"]) for fila in filas}

    def ajuste(self, clave: str) -> str | None:
        """lee un ajuste de texto persistente.

        parametros:
            clave: nombre del ajuste (por ejemplo modelo_version).

        que hace:
            busca la clave en la tabla ajustes.

        retorna:
            el texto guardado o none si no existe.
        """
        filas = self.consultar("SELECT valor FROM ajustes WHERE clave = ?", (clave,))
        return str(filas[0]["valor"]) if filas else None

    def fijar_ajuste(self, clave: str, valor: str) -> None:
        """guarda un ajuste de texto persistente.

        parametros:
            clave: nombre del ajuste.
            valor: texto a guardar.

        que hace:
            inserta o reemplaza la clave.

        retorna:
            nada.
        """
        self.ejecutar(
            "INSERT INTO ajustes (clave, valor) VALUES (?, ?) "
            "ON CONFLICT (clave) DO UPDATE SET valor = excluded.valor",
            (clave, valor),
        )

    def guardar_lectura(self, lectura: Mapping[str, Any], cuerpo: str, recibido_ms: int) -> int:
        """guarda una lectura cruda ya validada.

        parametros:
            lectura: lectura con los nombres de campo del contrato.
            cuerpo: json original tal como llego por mqtt.
            recibido_ms: instante de recepcion en el fog.

        que hace:
            inserta la fila con las medidas y el tamano en bytes del json.

        retorna:
            el id autoincremental de la lectura.
        """
        medidas = [float(lectura[campo]) for campo in COLUMNAS_MEDIDA]
        return self.ejecutar(
            "INSERT INTO lecturas (id_kit, seq, ts_envio_ms, timestamp, "
            f"{', '.join(COLUMNAS_MEDIDA.values())}, modo, cuerpo, bytes_json, recibido_ms) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lectura["id_kit"],
                lectura["seq"],
                lectura["ts_envio_ms"],
                lectura["timestamp"],
                *medidas,
                lectura["modo"],
                cuerpo,
                len(cuerpo.encode("utf-8")),
                recibido_ms,
            ),
        )

    def guardar_decision(
        self,
        id_kit: str,
        seq_ref: int | None,
        accion: str,
        minutos: int,
        estado_hidrico: str,
        ts_decision_ms: int,
        origen: str,
        mensaje: str = "",
    ) -> int:
        """registra una decision de riego.

        parametros:
            id_kit: kit al que se refiere la decision.
            seq_ref: seq de la lectura que la origino; none si es por kit caido.
            accion: regar, vigilar, no_regar o revisar.
            minutos: minutos de riego recomendados.
            estado_hidrico: estado hidrico del contrato.
            ts_decision_ms: instante de la decision.
            origen: fog o nube, segun quien decidio.
            mensaje: explicacion corta de la decision.

        que hace:
            inserta la fila en la tabla decisiones.

        retorna:
            el id autoincremental de la decision.
        """
        return self.ejecutar(
            "INSERT INTO decisiones (id_kit, seq_ref, accion, minutos, estado_hidrico, "
            "ts_decision_ms, origen, mensaje) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (id_kit, seq_ref, accion, minutos, estado_hidrico, ts_decision_ms, origen, mensaje),
        )

    def guardar_estado_kit(
        self,
        id_kit: str,
        online: bool,
        estado_mqtt: str | None,
        ultima_lectura_ms: int | None,
        accion: str,
        minutos: int,
        estado_hidrico: str,
        actualizado_ms: int,
    ) -> None:
        """guarda el ultimo estado conocido de un kit.

        parametros:
            id_kit: identificador del kit.
            online: false si el fog lo considera caido.
            estado_mqtt: ultimo texto del topico estado (online, offline o none).
            ultima_lectura_ms: instante de la ultima lectura valida.
            accion: ultima accion decidida.
            minutos: minutos de la ultima decision.
            estado_hidrico: ultimo estado hidrico.
            actualizado_ms: instante de esta actualizacion.

        que hace:
            inserta o reemplaza la fila del kit en estado_kits.

        retorna:
            nada.
        """
        self.ejecutar(
            "INSERT INTO estado_kits (id_kit, online, estado_mqtt, ultima_lectura_ms, accion, "
            "minutos, estado_hidrico, actualizado_ms) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (id_kit) DO UPDATE SET online = excluded.online, "
            "estado_mqtt = excluded.estado_mqtt, ultima_lectura_ms = excluded.ultima_lectura_ms, "
            "accion = excluded.accion, minutos = excluded.minutos, "
            "estado_hidrico = excluded.estado_hidrico, actualizado_ms = excluded.actualizado_ms",
            (
                id_kit,
                int(online),
                estado_mqtt,
                ultima_lectura_ms,
                accion,
                minutos,
                estado_hidrico,
                actualizado_ms,
            ),
        )

    def guardar_metrica_rtt(
        self, metrica: Mapping[str, Any], modo_decision: str, recibido_ms: int
    ) -> int:
        """guarda una metrica de latencia del experimento e1.

        parametros:
            metrica: metrica del contrato (id_kit, seq_ref, rtt_ms y tiempos).
            modo_decision: quien tomo la decision medida: fog, nube o desconocido.
            recibido_ms: instante de recepcion en el fog.

        que hace:
            inserta la fila en metricas_rtt.

        retorna:
            el id autoincremental de la metrica.
        """
        return self.ejecutar(
            "INSERT INTO metricas_rtt (id_kit, seq_ref, rtt_ms, ts_envio_ms, ts_recepcion_ms, "
            "modo_decision, recibido_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                metrica["id_kit"],
                metrica["seq_ref"],
                metrica["rtt_ms"],
                metrica["ts_envio_ms"],
                metrica["ts_recepcion_ms"],
                modo_decision,
                recibido_ms,
            ),
        )

    def origen_decision(self, id_kit: str, seq_ref: int) -> str | None:
        """busca quien tomo la decision de una lectura.

        parametros:
            id_kit: kit de la decision.
            seq_ref: seq de la lectura que la origino.

        que hace:
            toma la decision mas reciente con ese kit y seq (el seq se reinicia
            cuando el nodo se reinicia).

        retorna:
            fog o nube, o none si no hay ninguna decision registrada.
        """
        filas = self.consultar(
            "SELECT origen FROM decisiones WHERE id_kit = ? AND seq_ref = ? "
            "ORDER BY id DESC LIMIT 1",
            (id_kit, seq_ref),
        )
        return str(filas[0]["origen"]) if filas else None

    def lecturas_desde(self, cursor: int) -> list[sqlite3.Row]:
        """lee las lecturas posteriores a un cursor.

        parametros:
            cursor: id de la ultima lectura ya procesada.

        que hace:
            selecciona las lecturas con id mayor, en orden de llegada.

        retorna:
            lista de filas de la tabla lecturas.
        """
        return self.consultar("SELECT * FROM lecturas WHERE id > ? ORDER BY id", (cursor,))

    def lecturas_recibidas_desde(self, desde_ms: int) -> list[sqlite3.Row]:
        """lee las lecturas recibidas a partir de un instante.

        parametros:
            desde_ms: instante de recepcion minimo, en milisegundos unix.

        que hace:
            selecciona las lecturas con recibido_ms mayor o igual, en orden de
            llegada; sirve para reconstruir el historial tras un reinicio.

        retorna:
            lista de filas de la tabla lecturas.
        """
        return self.consultar(
            "SELECT * FROM lecturas WHERE recibido_ms >= ? ORDER BY id", (desde_ms,)
        )

    def decisiones_desde(self, cursor: int) -> list[sqlite3.Row]:
        """lee las decisiones posteriores a un cursor.

        parametros:
            cursor: id de la ultima decision ya procesada.

        que hace:
            selecciona las decisiones con id mayor, en orden.

        retorna:
            lista de filas de la tabla decisiones.
        """
        return self.consultar("SELECT * FROM decisiones WHERE id > ? ORDER BY id", (cursor,))

    def estados_kits(self) -> dict[str, sqlite3.Row]:
        """lee el ultimo estado de todos los kits.

        parametros:
            ninguno.

        que hace:
            recorre la tabla estado_kits.

        retorna:
            diccionario id_kit -> fila de estado.
        """
        filas = self.consultar("SELECT * FROM estado_kits ORDER BY id_kit")
        return {fila["id_kit"]: fila for fila in filas}

    def purgar(self, limite_ms: int, cursor_lecturas: int, cursor_decisiones: int) -> None:
        """borra datos viejos que ya no se necesitan en el fog.

        parametros:
            limite_ms: instante limite; solo se borra lo anterior.
            cursor_lecturas: id hasta el que las lecturas ya fueron agregadas.
            cursor_decisiones: id hasta el que las decisiones ya fueron agregadas.

        que hace:
            elimina lecturas, decisiones y metricas antiguas ya procesadas y los
            elementos de la cola confirmados por la nube. nunca toca pendientes
            ni rechazados.

        retorna:
            nada.
        """
        with self.transaccion() as con:
            con.execute(
                "DELETE FROM lecturas WHERE recibido_ms < ? AND id <= ?",
                (limite_ms, cursor_lecturas),
            )
            con.execute(
                "DELETE FROM decisiones WHERE ts_decision_ms < ? AND id <= ?",
                (limite_ms, cursor_decisiones),
            )
            con.execute("DELETE FROM metricas_rtt WHERE recibido_ms < ?", (limite_ms,))
            con.execute(
                "DELETE FROM cola WHERE estado = 'enviado' AND actualizado_ms < ?", (limite_ms,)
            )
