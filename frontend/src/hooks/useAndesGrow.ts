// hooks de react query que consultan la nube y resumen el estado de la conexion.
// parametros: ninguno (modulo; cada hook documenta los suyos).
// que hace: sondea /estado y /alertas cada 10 s y /historial cada 60 s, deja de sondear un kit
//   desconocido que no existe, sigue sondeando un kit de la parcela que aun no reporta y recuerda
//   el ultimo error para que la pantalla de error no parpadee entre sondeos.
// retorna: exporta los hooks de datos, el tipo Consulta y el reloj useAhora.

import { hashKey, useQuery, type QueryKey } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import {
  ErrorApi,
  obtenerAlertas,
  obtenerEstado,
  obtenerEstadoKit,
  obtenerHistorial,
  type Alerta,
  type EstadoKit,
  type RespuestaEstado,
  type RespuestaHistorial,
} from "@/lib/andesgrow-api";
import { IDS_KITS } from "@/lib/formato";

export const INTERVALO_SONDEO_MS = 10_000;

// el historial solo gana un punto por lote (cada 60 s), asi que no se pide mas seguido
export const INTERVALO_HISTORIAL_MS = 60_000;

// situacion de una consulta: sin datos aun, al dia, con datos viejos por corte, o fallida sin datos.
export type Conexion = "cargando" | "al_dia" | "sin_conexion" | "error";

// resultado de una consulta a la nube, ya resumido para las vistas.
export interface Consulta<T> {
  datos: T | undefined;
  conexion: Conexion;
  error: Error | null;
  actualizado: number;
  reintentar: () => void;
}

interface ErrorRecordado {
  clave: string;
  error: Error;
}

// indica si un error significa que el recurso pedido no existe.
// parametros: error (error de la consulta, o null).
// retorna: verdadero solo para un ErrorApi con codigo 404.
export function esNoEncontrado(error: Error | null): boolean {
  return error instanceof ErrorApi && error.codigo === 404;
}

// indica si un identificador es de uno de los kits instalados en la parcela.
// parametros: idKit (identificador a revisar).
// retorna: verdadero para KIT_001 a KIT_003; la nube responde 404 por ellos solo mientras
//   no llega su primer lote.
export function esKitDeLaParcela(idKit: string): boolean {
  return (IDS_KITS as readonly string[]).includes(idKit);
}

// decide si vale la pena reintentar una consulta fallida.
// parametros: intentos (fallos acumulados) y error (el error de la consulta).
// retorna: falso para un 404 (el kit no existe) y verdadero solo en el primer fallo de red o de servidor.
function debeReintentar(intentos: number, error: Error): boolean {
  return !esNoEncontrado(error) && intentos < 1;
}

// resume la situacion de una consulta para elegir que mostrar.
// parametros: hayDatos (si hay una respuesta previa) y error (ultimo error conocido, o null).
// retorna: "cargando" (primera carga), "al_dia", "sin_conexion" (fallo pero conserva datos) o
//   "error" (fallo sin datos, aunque se este reintentando en segundo plano).
function resumirConexion(hayDatos: boolean, error: Error | null): Conexion {
  if (hayDatos) return error === null ? "al_dia" : "sin_conexion";
  return error === null ? "cargando" : "error";
}

// consulta generica con sondeo, que conserva el ultimo error hasta la siguiente respuesta exitosa.
// parametros: clave (clave de cache de react query), pedir (funcion que trae los datos),
//   intervaloMs (cada cuanto se vuelve a pedir) y sondearTras404 (si un 404 puede dejar de serlo).
// retorna: datos, situacion de la conexion, ultimo error, instante de los datos y accion de reintento.
// efectos: mantiene el sondeo mientras el componente esta montado; lo detiene si la api responde
//   404, salvo que sondearTras404 sea verdadero.
function useConsulta<T>(
  clave: QueryKey,
  pedir: () => Promise<T>,
  intervaloMs: number,
  sondearTras404 = false,
): Consulta<T> {
  const consulta = useQuery({
    queryKey: clave,
    queryFn: pedir,
    retry: debeReintentar,
    refetchInterval: (actual) =>
      esNoEncontrado(actual.state.error) && !sondearTras404 ? false : intervaloMs,
  });
  const huella = hashKey(clave);
  const [recordado, setRecordado] = useState<ErrorRecordado | null>(null);

  // sin datos en cache, react query borra el error en cada sondeo y vuelve a "pending";
  // se recuerda aqui para que la vista siga mostrando el error y no los esqueletos
  if (consulta.error !== null) {
    if (recordado?.error !== consulta.error || recordado.clave !== huella) {
      setRecordado({ clave: huella, error: consulta.error });
    }
  } else if (recordado !== null && (consulta.isSuccess || recordado.clave !== huella)) {
    setRecordado(null);
  }

  const error = consulta.error ?? (recordado?.clave === huella ? recordado.error : null);
  const { refetch } = consulta;
  return {
    datos: consulta.data,
    conexion: resumirConexion(consulta.data !== undefined, error),
    error,
    actualizado: consulta.dataUpdatedAt,
    reintentar: () => void refetch(),
  };
}

// consulta el estado de todos los kits con sondeo cada 10 s.
// parametros: ninguno.
// retorna: la consulta con kits, ultimo lote y hora del servidor.
export function useEstado(): Consulta<RespuestaEstado> {
  return useConsulta(["estado"], obtenerEstado, INTERVALO_SONDEO_MS);
}

// consulta el estado de un kit con sondeo cada 10 s.
// parametros: idKit (identificador del kit).
// retorna: la consulta con el estado del kit; ante un 404 deja de sondear si el kit es desconocido
//   y sigue sondeando si es un kit de la parcela, porque aparecera con su primer lote.
export function useEstadoKit(idKit: string): Consulta<EstadoKit> {
  return useConsulta(
    ["estado", idKit],
    () => obtenerEstadoKit(idKit),
    INTERVALO_SONDEO_MS,
    esKitDeLaParcela(idKit),
  );
}

// consulta la serie temporal de un kit con sondeo cada 60 s.
// parametros: idKit (identificador del kit) y horas (ventana hacia atras).
// retorna: la consulta con los puntos del historial.
export function useHistorial(idKit: string, horas: number): Consulta<RespuestaHistorial> {
  return useConsulta(
    ["historial", idKit, horas],
    () => obtenerHistorial(idKit, horas),
    INTERVALO_HISTORIAL_MS,
  );
}

// consulta las alertas emitidas con sondeo cada 10 s.
// parametros: horas (ventana hacia atras).
// retorna: la consulta con la lista de alertas.
export function useAlertas(horas: number): Consulta<Alerta[]> {
  return useConsulta(["alertas", horas], () => obtenerAlertas(horas), INTERVALO_SONDEO_MS);
}

// entrega la hora actual y la refresca cada cierto tiempo para los textos "hace 5 min".
// parametros: intervaloMs (cada cuanto se actualiza; por defecto 10 s).
// retorna: milisegundos de epoca del ultimo refresco.
// efectos: mantiene un temporizador mientras el componente esta montado.
export function useAhora(intervaloMs = INTERVALO_SONDEO_MS): number {
  const [ahora, setAhora] = useState(() => Date.now());
  useEffect(() => {
    const temporizador = window.setInterval(() => setAhora(Date.now()), intervaloMs);
    return () => window.clearInterval(temporizador);
  }, [intervaloMs]);
  return ahora;
}
