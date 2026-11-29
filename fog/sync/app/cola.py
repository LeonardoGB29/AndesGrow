"""cola offline de fog-sync sobre la tabla cola de sqlite.

parametros:
    ninguno.

que hace:
    cada elemento es un cuerpo json listo para enviarse a una ruta de la nube. los
    estados son pendiente, enviado y rechazado; un elemento solo sale de pendiente
    cuando la nube responde 200 o 409 (enviado) o 400 (rechazado).

retorna:
    nada; define elemento y cola.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from comun.almacen import Almacen
from comun.tiempo import ahora_ms

PENDIENTE, ENVIADO, RECHAZADO = "pendiente", "enviado", "rechazado"
CONTADOR_LOTE = "lote"


@dataclass(frozen=True)
class Elemento:
    """elemento pendiente de la cola.

    parametros:
        id: posicion en la cola (orden de envio).
        clave: identificador unico (lote_id o clave de la lectura cruda).
        ruta: ruta de la api de la nube, por ejemplo /lotes.
        cuerpo: json a enviar.
        intentos: envios fallidos acumulados.

    que hace:
        transporta un elemento entre la cola y el cliente de la nube.

    retorna:
        el elemento inmutable.
    """

    id: int
    clave: str
    ruta: str
    cuerpo: str
    intentos: int


class Cola:
    """cola persistente de envios a la nube.

    parametros:
        almacen: base sqlite compartida.
        reloj_ms: reloj en milisegundos (inyectable en pruebas).

    que hace:
        encola cuerpos json, los entrega en orden y registra su resultado. el
        contador del lote_id tambien es persistente.

    retorna:
        la cola lista para usarse.
    """

    def __init__(self, almacen: Almacen, reloj_ms: Callable[[], int] = ahora_ms) -> None:
        """guarda el almacen y el reloj.

        parametros:
            almacen: base sqlite compartida.
            reloj_ms: reloj en milisegundos.

        que hace:
            deja la cola asociada a la tabla cola del almacen.

        retorna:
            nada.
        """
        self._almacen = almacen
        self._reloj_ms = reloj_ms

    def siguiente_lote_id(self, fog_id: str) -> str:
        """genera el siguiente lote_id del contrato.

        parametros:
            fog_id: identificador del nodo fog.

        que hace:
            incrementa el contador persistente y lo formatea con 6 digitos.

        retorna:
            texto como pi-01-000123.
        """
        return f"{fog_id}-{self._almacen.incrementar(CONTADOR_LOTE):06d}"

    def encolar(self, clave: str, ruta: str, cuerpo: str) -> bool:
        """agrega un elemento pendiente a la cola.

        parametros:
            clave: identificador unico del elemento.
            ruta: ruta de la api de la nube.
            cuerpo: json a enviar.

        que hace:
            inserta el elemento; si la clave ya existe no lo duplica.

        retorna:
            true si se inserto, false si la clave ya estaba en la cola.
        """
        ahora = self._reloj_ms()
        with self._almacen.transaccion() as con:
            cursor = con.execute(
                "INSERT OR IGNORE INTO cola (clave, ruta, cuerpo, creado_ms, actualizado_ms) "
                "VALUES (?, ?, ?, ?, ?)",
                (clave, ruta, cuerpo, ahora, ahora),
            )
            return cursor.rowcount == 1

    def pendientes(self, limite: int = 50) -> list[Elemento]:
        """lee los elementos pendientes mas antiguos.

        parametros:
            limite: cantidad maxima a devolver.

        que hace:
            selecciona los pendientes en orden de insercion.

        retorna:
            lista de elementos, el mas antiguo primero.
        """
        filas = self._almacen.consultar(
            "SELECT id, clave, ruta, cuerpo, intentos FROM cola WHERE estado = ? "
            "ORDER BY id LIMIT ?",
            (PENDIENTE, limite),
        )
        return [Elemento(**dict(fila)) for fila in filas]

    def _cerrar(self, id_elemento: int, estado: str, codigo: int) -> None:
        """saca un elemento del estado pendiente.

        parametros:
            id_elemento: id del elemento en la cola.
            estado: enviado o rechazado.
            codigo: codigo http con el que respondio la nube.

        que hace:
            actualiza el estado y el ultimo codigo solo si seguia pendiente.

        retorna:
            nada.
        """
        self._almacen.ejecutar(
            "UPDATE cola SET estado = ?, ultimo_codigo = ?, actualizado_ms = ? "
            "WHERE id = ? AND estado = ?",
            (estado, codigo, self._reloj_ms(), id_elemento, PENDIENTE),
        )

    def marcar_enviado(self, id_elemento: int, codigo: int) -> None:
        """marca un elemento como entregado a la nube.

        parametros:
            id_elemento: id del elemento en la cola.
            codigo: 200 (guardado) o 409 (la nube ya lo tenia).

        que hace:
            pasa el elemento a enviado.

        retorna:
            nada.
        """
        self._cerrar(id_elemento, ENVIADO, codigo)

    def marcar_rechazado(self, id_elemento: int, codigo: int) -> None:
        """marca un elemento como rechazado por invalido.

        parametros:
            id_elemento: id del elemento en la cola.
            codigo: codigo http del rechazo (400).

        que hace:
            pasa el elemento a rechazado para no reintentarlo; no se borra.

        retorna:
            nada.
        """
        self._cerrar(id_elemento, RECHAZADO, codigo)

    def registrar_fallo(self, id_elemento: int, codigo: int | None) -> None:
        """anota un intento fallido de envio.

        parametros:
            id_elemento: id del elemento en la cola.
            codigo: codigo http recibido, o none si no hubo respuesta.

        que hace:
            suma un intento y guarda el codigo; el elemento sigue pendiente.

        retorna:
            nada.
        """
        self._almacen.ejecutar(
            "UPDATE cola SET intentos = intentos + 1, ultimo_codigo = ?, actualizado_ms = ? "
            "WHERE id = ?",
            (codigo, self._reloj_ms(), id_elemento),
        )

    def contar(self, estado: str = PENDIENTE) -> int:
        """cuenta los elementos de la cola en un estado.

        parametros:
            estado: pendiente, enviado o rechazado.

        que hace:
            cuenta las filas de la tabla cola con ese estado.

        retorna:
            la cantidad de elementos.
        """
        filas = self._almacen.consultar(
            "SELECT COUNT(*) AS n FROM cola WHERE estado = ?", (estado,)
        )
        return int(filas[0]["n"])
