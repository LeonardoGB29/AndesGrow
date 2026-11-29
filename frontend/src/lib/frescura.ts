// antiguedad de los datos que sirve la nube, medida con las marcas del contrato (seccion 6.4).
// parametros: ninguno (modulo de funciones puras).
// que hace: detecta cuando el fog dejo de subir lotes aunque la api siga respondiendo el ultimo
//   estado guardado, para no mostrar como vigente una decision vieja.
// retorna: exporta el umbral de antiguedad, el tipo Enlace y las funciones que lo calculan.

import type { EstadoKit, RespuestaEstado } from "@/lib/andesgrow-api";

// un dato se considera reciente si llego hace menos de tres ventanas de 60 s
export const VENTANA_RECIENTE_MS = 180_000;

// situacion de un enlace: con datos al dia, sin datos recientes o caido.
export type Enlace = "activo" | "sin_datos" | "caido";

// estima la hora actual del servidor sin depender del reloj del navegador.
// parametros: servidorTs (campo servidor_ts de la ultima respuesta), recibidoMs (instante local en que
//   llego esa respuesta) y ahora (instante local actual, ambos en milisegundos de epoca).
// retorna: milisegundos de epoca del servidor mas el tiempo local transcurrido desde la respuesta;
//   nan si servidorTs no es una fecha.
export function horaServidor(servidorTs: string, recibidoMs: number, ahora: number): number {
  return Date.parse(servidorTs) + Math.max(0, ahora - recibidoMs);
}

// estima la hora actual del servidor a partir de la respuesta de GET /estado.
// parametros: estado (ultima respuesta, o undefined si aun no hay), recibidoMs (instante local en que
//   llego) y ahora (instante local actual).
// retorna: milisegundos de epoca del servidor; nan si todavia no hay respuesta.
export function horaServidorDeEstado(
  estado: RespuestaEstado | undefined,
  recibidoMs: number,
  ahora: number,
): number {
  return estado === undefined ? Number.NaN : horaServidor(estado.servidor_ts, recibidoMs, ahora);
}

// indica si una marca de tiempo de la nube ya es vieja.
// parametros: marcaIso (campo "actualizado" o "recibido", iso en utc) y servidorAhora (hora estimada
//   del servidor en milisegundos de epoca).
// retorna: verdadero si pasaron mas de tres ventanas; falso si alguna de las dos horas no se conoce.
export function estaDesactualizado(marcaIso: string, servidorAhora: number): boolean {
  return servidorAhora - Date.parse(marcaIso) > VENTANA_RECIENTE_MS;
}

// resume el enlace de un kit combinando lo que informo el fog con la antiguedad del dato.
// parametros: kit (estado del kit) y servidorAhora (hora estimada del servidor en milisegundos de epoca).
// retorna: "caido" si el fog lo marco fuera de linea, "sin_datos" si el estado es viejo, o "activo".
export function enlaceKit(kit: EstadoKit, servidorAhora: number): Enlace {
  if (!kit.online) return "caido";
  return estaDesactualizado(kit.actualizado, servidorAhora) ? "sin_datos" : "activo";
}

// busca desde cuando el fog no sube lotes.
// parametros: estado (respuesta de GET /estado) y servidorAhora (hora estimada del servidor).
// retorna: milisegundos de epoca del ultimo lote si ya es viejo; null si el fog sincroniza o nunca subio.
export function fogSinSincronizarDesde(estado: RespuestaEstado, servidorAhora: number): number | null {
  const lote = estado.ultimo_lote;
  if (lote === null || !estaDesactualizado(lote.recibido, servidorAhora)) return null;
  return Date.parse(lote.recibido);
}
