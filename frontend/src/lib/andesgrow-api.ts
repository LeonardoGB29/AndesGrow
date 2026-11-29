// cliente tipado de la api de la nube de andesgrow (docs/contrato.md, secciones 6.4 a 6.6).
// parametros: ninguno (modulo; lee VITE_API_BASE_URL del entorno de vite).
// que hace: declara los tipos del contrato y pide /estado, /historial y /alertas; si
//   VITE_API_BASE_URL no esta definida, todas las funciones responden con datos de demostracion.
// retorna: exporta los tipos, la clase ErrorApi, la marca usaDatosDemo y las funciones obtener.

import { alertasDemo, estadoDemo, estadoKitDemo, historialDemo } from "@/lib/mocks";

export type Accion = "regar" | "vigilar" | "no_regar" | "revisar";

export type EstadoHidrico = "critico" | "bajo" | "vigilancia" | "optimo" | "revisar";

export type TipoAlerta = "kit_caido" | "estres_hidrico";

// ultimo estado conocido de un kit (contrato 6.4).
export interface EstadoKit {
  id_kit: string;
  fog_id: string;
  lote_id: string;
  accion: Accion;
  minutos: number;
  estado_hidrico: EstadoHidrico;
  online: boolean;
  n_lecturas: number;
  hum20_prom: number | null;
  hum40_prom: number | null;
  tension20_prom: number | null;
  temp_prom: number | null;
  ultima_lectura: string | null;
  actualizado: string;
}

// ultimo lote que recibio la nube (contrato 6.4).
export interface UltimoLote {
  lote_id: string;
  fog_id: string;
  recibido: string;
}

// respuesta completa de GET /estado.
export interface RespuestaEstado {
  kits: EstadoKit[];
  ultimo_lote: UltimoLote | null;
  servidor_ts: string;
}

// un punto de la serie temporal de un kit, uno por lote (contrato 6.5).
export interface PuntoHistorial {
  ts: string;
  hum20_prom: number | null;
  hum40_prom: number | null;
  tension20_prom: number | null;
  temp_prom: number | null;
  accion: Accion;
  minutos: number;
  estado_hidrico: EstadoHidrico;
  online: boolean;
}

// respuesta de GET /historial/{id_kit}.
export interface RespuestaHistorial {
  id_kit: string;
  horas: number;
  puntos: PuntoHistorial[];
}

// una alerta emitida por la nube (contrato 6.6).
export interface Alerta {
  id_kit: string;
  ts: string;
  tipo: TipoAlerta;
  estado_hidrico: EstadoHidrico;
  mensaje: string;
}

// respuesta de GET /alertas.
export interface RespuestaAlertas {
  alertas: Alerta[];
}

// error de la api con el codigo http que devolvio la nube.
// parametros del constructor: codigo (estado http) y mensaje (texto del campo "error").
// retorna: una instancia de error que conserva el codigo para decidir reintentos.
export class ErrorApi extends Error {
  readonly codigo: number;

  constructor(codigo: number, mensaje: string) {
    super(mensaje);
    this.name = "ErrorApi";
    this.codigo = codigo;
  }
}

const TIEMPO_MAXIMO_MS = 8000;

const URL_BASE = (import.meta.env.VITE_API_BASE_URL ?? "").trim().replace(/\/+$/, "");

// indica si el frontend trabaja con datos de demostracion por no tener api configurada.
export const usaDatosDemo = URL_BASE === "";

// extrae el texto del campo "error" de una respuesta fallida.
// parametros: respuesta (respuesta http con estado distinto de 2xx).
// retorna: el mensaje de la api o un texto generico con el codigo http.
async function leerMensajeError(respuesta: Response): Promise<string> {
  try {
    const cuerpo: unknown = await respuesta.json();
    if (typeof cuerpo === "object" && cuerpo !== null && "error" in cuerpo) {
      return String(cuerpo.error);
    }
  } catch {
    // el cuerpo no era json: se usa el mensaje generico
  }
  return `la api respondio ${respuesta.status}`;
}

// hace un GET a la api de la nube y devuelve el json tipado.
// parametros: ruta (camino que empieza con "/", ya con sus parametros de consulta).
// retorna: el cuerpo json como T; lanza ErrorApi si el estado no es 2xx y error de red si no hay conexion.
async function pedirJson<T>(ruta: string): Promise<T> {
  const respuesta = await fetch(`${URL_BASE}${ruta}`, {
    headers: { accept: "application/json" },
    signal: AbortSignal.timeout(TIEMPO_MAXIMO_MS),
  });
  if (!respuesta.ok) {
    throw new ErrorApi(respuesta.status, await leerMensajeError(respuesta));
  }
  return (await respuesta.json()) as T;
}

// pide el ultimo estado de todos los kits a la nube.
// parametros: ninguno (usa VITE_API_BASE_URL).
// retorna: kits ordenados por id_kit, ultimo lote recibido y hora del servidor; lanza error si la api falla.
export async function obtenerEstado(): Promise<RespuestaEstado> {
  if (usaDatosDemo) return estadoDemo(new Date());
  return pedirJson<RespuestaEstado>("/estado");
}

// pide el ultimo estado de un solo kit.
// parametros: idKit (identificador del kit, por ejemplo KIT_001).
// retorna: el estado del kit; lanza ErrorApi con codigo 404 si el kit no existe.
export async function obtenerEstadoKit(idKit: string): Promise<EstadoKit> {
  if (usaDatosDemo) return estadoKitDemo(idKit, new Date());
  return pedirJson<EstadoKit>(`/estado/${encodeURIComponent(idKit)}`);
}

// pide la serie temporal de un kit.
// parametros: idKit (identificador del kit) y horas (ventana hacia atras, de 1 a 168; por defecto 24).
// retorna: los puntos en orden ascendente de ts; lista vacia si el kit no tiene datos.
export async function obtenerHistorial(idKit: string, horas = 24): Promise<RespuestaHistorial> {
  if (usaDatosDemo) return historialDemo(idKit, horas, new Date());
  return pedirJson<RespuestaHistorial>(`/historial/${encodeURIComponent(idKit)}?horas=${horas}`);
}

// pide las alertas emitidas por la nube.
// parametros: horas (ventana hacia atras; por defecto 24).
// retorna: las alertas en orden descendente de ts.
export async function obtenerAlertas(horas = 24): Promise<Alerta[]> {
  if (usaDatosDemo) return alertasDemo(horas, new Date()).alertas;
  const respuesta = await pedirJson<RespuestaAlertas>(`/alertas?horas=${horas}`);
  return respuesta.alertas;
}
