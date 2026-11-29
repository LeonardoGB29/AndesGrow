// funciones puras de presentacion: textos de decision, estilos por accion y formato de horas.
// parametros: ninguno (modulo de funciones puras).
// que hace: traduce los valores del contrato a textos, clases de color y horas de lima.
// retorna: exporta las funciones de formato y la lista de kits.

import type { Accion, EstadoHidrico, TipoAlerta } from "@/lib/andesgrow-api";

// kits del proyecto, en el orden en que se muestran.
export const IDS_KITS = ["KIT_001", "KIT_002", "KIT_003"] as const;

const ZONA_LIMA = "America/Lima";
const MS_MINUTO = 60_000;

const FORMATO_HORA = new Intl.DateTimeFormat("es-PE", {
  timeZone: ZONA_LIMA,
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

const FORMATO_FECHA_HORA = new Intl.DateTimeFormat("es-PE", {
  timeZone: ZONA_LIMA,
  day: "2-digit",
  month: "short",
  hour: "2-digit",
  minute: "2-digit",
  hour12: false,
});

// clases de tailwind que pintan una accion con su color de estado.
export interface EstiloAccion {
  fondo: string;
  texto: string;
  punto: string;
}

const ESTILOS_ACCION: Record<Accion, EstiloAccion> = {
  regar: { fondo: "bg-verde", texto: "text-blanco", punto: "bg-verde" },
  vigilar: { fondo: "bg-ambar", texto: "text-blanco", punto: "bg-ambar" },
  no_regar: { fondo: "bg-verde-claro", texto: "text-verde-oscuro", punto: "bg-verde-medio" },
  revisar: { fondo: "bg-rojo", texto: "text-blanco", punto: "bg-rojo" },
};

const TEXTOS_ESTADO: Record<EstadoHidrico, string> = {
  critico: "Estrés hídrico crítico",
  bajo: "Humedad baja",
  vigilancia: "En vigilancia",
  optimo: "Humedad óptima",
  revisar: "Sin lecturas del kit",
};

const TEXTOS_ALERTA: Record<TipoAlerta, string> = {
  kit_caido: "Kit caído",
  estres_hidrico: "Estrés hídrico",
};

// traduce la decision del modelo al texto grande que lee el agricultor.
// parametros: accion (accion de la orden) y minutos (minutos de riego recomendados).
// retorna: "Regar 12 min", "Vigilar", "No regar" o "Revisar sensor".
export function textoDecision(accion: Accion, minutos: number): string {
  if (accion === "regar") return `Regar ${minutos} min`;
  if (accion === "vigilar") return "Vigilar";
  if (accion === "no_regar") return "No regar";
  return "Revisar sensor";
}

// entrega las clases de color de una accion.
// parametros: accion (accion de la orden).
// retorna: clases de fondo, texto y punto segun la paleta de estados.
export function estiloAccion(accion: Accion): EstiloAccion {
  return ESTILOS_ACCION[accion];
}

// describe el estado hidrico en palabras.
// parametros: estado (estado hidrico del contrato).
// retorna: texto corto en espanol para mostrar junto a la decision.
export function textoEstadoHidrico(estado: EstadoHidrico): string {
  return TEXTOS_ESTADO[estado];
}

// nombra el tipo de una alerta.
// parametros: tipo (kit_caido o estres_hidrico).
// retorna: titulo corto de la alerta.
export function textoTipoAlerta(tipo: TipoAlerta): string {
  return TEXTOS_ALERTA[tipo];
}

// da un nombre legible a la parcela de un kit.
// parametros: idKit (identificador como KIT_001).
// retorna: "Parcela 1" para KIT_001; el mismo identificador si no tiene numero.
export function nombreParcela(idKit: string): string {
  const numero = Number(idKit.replace(/\D/g, ""));
  return Number.isFinite(numero) && numero > 0 ? `Parcela ${numero}` : idKit;
}

// convierte la hora local de lima sin zona (campos "creado" y "ultima_lectura") en un instante.
// parametros: isoLima (texto como 2026-12-01T10:16:00).
// retorna: milisegundos de epoca; nan si el texto no es una fecha.
export function instanteLima(isoLima: string): number {
  return Date.parse(`${isoLima}-05:00`);
}

// muestra la hora de lima de un instante.
// parametros: ms (milisegundos de epoca).
// retorna: hora y minutos como 10:16; "sin dato" si el instante no es valido.
export function horaLima(ms: number): string {
  return Number.isFinite(ms) ? FORMATO_HORA.format(ms) : "sin dato";
}

// muestra el dia y la hora de lima de un instante.
// parametros: ms (milisegundos de epoca).
// retorna: texto como "01 dic, 10:16"; "sin dato" si el instante no es valido.
export function fechaHoraLima(ms: number): string {
  if (!Number.isFinite(ms)) return "sin dato";
  const partes = new Map(
    FORMATO_FECHA_HORA.formatToParts(ms).map((parte) => [parte.type, parte.value]),
  );
  const mes = (partes.get("month") ?? "").replace(".", "");
  return `${partes.get("day")} ${mes}, ${partes.get("hour")}:${partes.get("minute")}`;
}

// expresa cuanto tiempo paso desde un instante.
// parametros: ms (instante pasado) y ahora (instante actual, ambos en milisegundos de epoca).
// retorna: "hace un momento", "hace 5 min", "hace 2 h 10 min" o "hace 3 d".
export function haceCuanto(ms: number, ahora: number): string {
  if (!Number.isFinite(ms)) return "sin dato";
  const minutos = Math.max(0, Math.round((ahora - ms) / MS_MINUTO));
  if (minutos < 1) return "hace un momento";
  if (minutos < 60) return `hace ${minutos} min`;
  const horas = Math.floor(minutos / 60);
  if (horas < 24) return `hace ${horas} h ${minutos % 60} min`;
  return `hace ${Math.floor(horas / 24)} d`;
}

// une clases de tailwind descartando las vacias.
// parametros: clases (textos de clase, o valores falsos que se ignoran).
// retorna: una sola cadena de clases separadas por espacio.
export function unirClases(...clases: Array<string | false | null | undefined>): string {
  return clases.filter(Boolean).join(" ");
}
