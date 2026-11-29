// datos de demostracion deterministas para usar el frontend sin api de la nube.
// parametros: ninguno (modulo de funciones puras).
// que hace: simula las respuestas del contrato con un kit en cada estado: KIT_001 pide regar,
//   KIT_002 se vigila y KIT_003 esta caido. los valores dependen solo del reloj (no hay azar),
//   asi dos pantallas muestran lo mismo.
// retorna: exporta estadoDemo, estadoKitDemo, historialDemo y alertasDemo.

import {
  ErrorApi,
  type Accion,
  type Alerta,
  type EstadoHidrico,
  type EstadoKit,
  type PuntoHistorial,
  type RespuestaAlertas,
  type RespuestaEstado,
  type RespuestaHistorial,
  type UltimoLote,
} from "@/lib/andesgrow-api";

const MS_MINUTO = 60_000;
const MINUTOS_HORA = 60;
const DESFASE_LIMA_MS = 5 * MINUTOS_HORA * MS_MINUTO;
const FOG_ID = "pi-01";
const IDS_DEMO = ["KIT_001", "KIT_002", "KIT_003"] as const;

// minutos transcurridos desde el ultimo riego de KIT_001 y desde la caida de KIT_003
const MINUTOS_DESDE_RIEGO = 1140;
const MINUTOS_KIT_CAIDO = 95;
const MAXIMO_PUNTOS = 288;

type IdDemo = (typeof IDS_DEMO)[number];

interface Decision {
  accion: Accion;
  minutos: number;
  estado_hidrico: EstadoHidrico;
}

// redondea a dos decimales, como hace el fog con los promedios.
// parametros: valor (numero a redondear).
// retorna: el numero con dos decimales como maximo.
function redondear(valor: number): number {
  return Math.round(valor * 100) / 100;
}

// alinea un instante al inicio de su minuto, porque el fog cierra un lote cada 60 s.
// parametros: ahora (instante de referencia).
// retorna: milisegundos de epoca del minuto en curso.
function minutoBase(ahora: Date): number {
  return Math.floor(ahora.getTime() / MS_MINUTO) * MS_MINUTO;
}

// formatea un instante en utc con sufijo z y sin milisegundos.
// parametros: ms (milisegundos de epoca).
// retorna: texto iso como 2026-12-01T15:16:02Z.
function isoUtc(ms: number): string {
  return `${new Date(ms).toISOString().slice(0, 19)}Z`;
}

// formatea un instante en hora local de lima, sin zona, como el campo "creado" del lote.
// parametros: ms (milisegundos de epoca).
// retorna: texto iso como 2026-12-01T10:16:00.
function isoLima(ms: number): string {
  return new Date(ms - DESFASE_LIMA_MS).toISOString().slice(0, 19);
}

// arma el identificador del lote que cierra en un minuto dado.
// parametros: ms (milisegundos de epoca del cierre de la ventana).
// retorna: lote_id con el formato {fog_id}-{contador de 6 digitos}.
function idLote(ms: number): string {
  const contador = Math.floor(ms / MS_MINUTO) % 1_000_000;
  return `${FOG_ID}-${String(contador).padStart(6, "0")}`;
}

// indica si un texto es uno de los kits de demostracion.
// parametros: idKit (identificador a comprobar).
// retorna: verdadero si es KIT_001, KIT_002 o KIT_003.
function esKitDemo(idKit: string): idKit is IdDemo {
  return (IDS_DEMO as readonly string[]).includes(idKit);
}

// tendencia de la humedad a 20 cm de un kit, sin la ondulacion de corto plazo.
// parametros: idKit (kit de demostracion) y minutosAtras (antiguedad del punto en minutos).
// retorna: porcentaje de humedad volumetrica a 20 cm.
function tendenciaHumedad(idKit: IdDemo, minutosAtras: number): number {
  if (idKit === "KIT_001") {
    // antes del ultimo riego el suelo estaba seco; despues se seca de 38 a 27 %
    return minutosAtras > MINUTOS_DESDE_RIEGO
      ? 21 + ((minutosAtras - MINUTOS_DESDE_RIEGO) / 300) * 3
      : 27 + (11 * minutosAtras) / MINUTOS_DESDE_RIEGO;
  }
  if (idKit === "KIT_002") return 36.5 + (6 * minutosAtras) / 1440;
  return 41 + (3 * minutosAtras) / 1440;
}

// decide la accion de un kit a partir de su humedad, imitando la tabla del contrato (seccion 4).
// parametros: idKit (kit de demostracion) y minutosAtras (antiguedad del punto en minutos).
// retorna: accion, minutos de riego y estado hidrico del punto.
function decidir(idKit: IdDemo, minutosAtras: number): Decision {
  if (idKit === "KIT_003" && minutosAtras < MINUTOS_KIT_CAIDO) {
    return { accion: "revisar", minutos: 0, estado_hidrico: "revisar" };
  }
  const humedad = tendenciaHumedad(idKit, minutosAtras);
  if (humedad < 25) return { accion: "regar", minutos: 18, estado_hidrico: "critico" };
  if (humedad < 28.5) return { accion: "regar", minutos: 12, estado_hidrico: "bajo" };
  if (humedad < 30) return { accion: "regar", minutos: 8, estado_hidrico: "bajo" };
  if (humedad < 39) return { accion: "vigilar", minutos: 0, estado_hidrico: "vigilancia" };
  return { accion: "no_regar", minutos: 0, estado_hidrico: "optimo" };
}

// calcula las cuatro medidas promedio de un kit en un minuto dado.
// parametros: idKit (kit de demostracion), ms (instante del punto) y minutosAtras (antiguedad en minutos).
// retorna: humedad a 20 y 40 cm, tension a 20 cm y temperatura, con dos decimales.
function medidas(
  idKit: IdDemo,
  ms: number,
  minutosAtras: number,
): Pick<PuntoHistorial, "hum20_prom" | "hum40_prom" | "tension20_prom" | "temp_prom"> {
  const minutoAbsoluto = ms / MS_MINUTO;
  const fase = IDS_DEMO.indexOf(idKit);
  // ondulacion lenta mas un ruido pequeno, para que las lecturas no sean una recta
  const ondulacion =
    0.3 * Math.sin(minutoAbsoluto / 50 + fase) + 0.06 * Math.sin(minutoAbsoluto / 2 + fase);
  const humedad20 = tendenciaHumedad(idKit, minutosAtras) + ondulacion;
  const humedad40 = humedad20 + 6.5 + 0.25 * Math.sin(minutoAbsoluto / 70 + fase);
  // misma curva de retencion que usa el nodo para estimar la tension
  const tension = 100 * (1 - humedad20 / 100) ** 2;
  const horaLima = ((ms - DESFASE_LIMA_MS) / (MINUTOS_HORA * MS_MINUTO)) % 24;
  const temperatura = 17 + fase * 0.6 + 6 * Math.sin(((horaLima - 9) * Math.PI) / 12);
  return {
    hum20_prom: redondear(humedad20),
    hum40_prom: redondear(humedad40),
    tension20_prom: redondear(tension),
    temp_prom: redondear(temperatura),
  };
}

// arma un punto del historial de un kit.
// parametros: idKit (kit de demostracion), base (minuto actual en ms) y minutosAtras (antiguedad del punto).
// retorna: el punto con medidas nulas si el kit estaba caido en ese minuto.
function puntoDemo(idKit: IdDemo, base: number, minutosAtras: number): PuntoHistorial {
  const ms = base - minutosAtras * MS_MINUTO;
  const decision = decidir(idKit, minutosAtras);
  if (decision.accion === "revisar") {
    return {
      ts: isoUtc(ms),
      hum20_prom: null,
      hum40_prom: null,
      tension20_prom: null,
      temp_prom: null,
      ...decision,
      online: false,
    };
  }
  return { ts: isoUtc(ms), ...medidas(idKit, ms, minutosAtras), ...decision, online: true };
}

// arma el ultimo estado de un kit de demostracion.
// parametros: idKit (kit de demostracion) y base (minuto actual en ms).
// retorna: el estado con las ultimas medidas conocidas; si el kit esta caido conserva las previas a la caida.
function estadoDeKit(idKit: IdDemo, base: number): EstadoKit {
  const decision = decidir(idKit, 0);
  const caido = decision.accion === "revisar";
  const minutosUltimaLectura = caido ? MINUTOS_KIT_CAIDO : 0;
  const msLectura = base - minutosUltimaLectura * MS_MINUTO;
  return {
    id_kit: idKit,
    fog_id: FOG_ID,
    lote_id: idLote(base),
    ...decision,
    online: !caido,
    n_lecturas: caido ? 0 : 6,
    ...medidas(idKit, msLectura, minutosUltimaLectura),
    ultima_lectura: isoLima(msLectura),
    actualizado: isoUtc(base + 2000),
  };
}

// simula la respuesta de GET /estado.
// parametros: ahora (instante de la consulta).
// retorna: los tres kits, el ultimo lote y la hora del servidor.
export function estadoDemo(ahora: Date): RespuestaEstado {
  const base = minutoBase(ahora);
  const ultimoLote: UltimoLote = {
    lote_id: idLote(base),
    fog_id: FOG_ID,
    recibido: isoUtc(base + 2000),
  };
  return {
    kits: IDS_DEMO.map((idKit) => estadoDeKit(idKit, base)),
    ultimo_lote: ultimoLote,
    servidor_ts: isoUtc(ahora.getTime()),
  };
}

// simula la respuesta de GET /estado/{id_kit}.
// parametros: idKit (identificador pedido) y ahora (instante de la consulta).
// retorna: el estado del kit; lanza ErrorApi 404 si no es un kit de demostracion.
export function estadoKitDemo(idKit: string, ahora: Date): EstadoKit {
  if (!esKitDemo(idKit)) throw new ErrorApi(404, "kit no encontrado");
  return estadoDeKit(idKit, minutoBase(ahora));
}

// simula la respuesta de GET /historial/{id_kit}.
// parametros: idKit (identificador pedido), horas (ventana hacia atras) y ahora (instante de la consulta).
// retorna: hasta 288 puntos en orden ascendente; lista vacia si el kit no existe.
export function historialDemo(idKit: string, horas: number, ahora: Date): RespuestaHistorial {
  if (!esKitDemo(idKit)) return { id_kit: idKit, horas, puntos: [] };
  const base = minutoBase(ahora);
  const minutosTotales = horas * MINUTOS_HORA;
  const paso = Math.max(1, Math.ceil(minutosTotales / MAXIMO_PUNTOS));
  const puntos: PuntoHistorial[] = [];
  for (let minutosAtras = minutosTotales; minutosAtras >= 0; minutosAtras -= paso) {
    puntos.push(puntoDemo(idKit, base, minutosAtras));
  }
  return { id_kit: idKit, horas, puntos };
}

// simula la respuesta de GET /alertas.
// parametros: horas (ventana hacia atras) y ahora (instante de la consulta).
// retorna: las alertas de la ventana en orden descendente de ts.
export function alertasDemo(horas: number, ahora: Date): RespuestaAlertas {
  const base = minutoBase(ahora);
  const candidatas: Array<Alerta & { minutosAtras: number }> = [
    {
      minutosAtras: MINUTOS_KIT_CAIDO - 3,
      id_kit: "KIT_003",
      ts: "",
      tipo: "kit_caido",
      estado_hidrico: "revisar",
      mensaje: "KIT_003 sin lecturas, revisar sensor",
    },
    {
      minutosAtras: 1425,
      id_kit: "KIT_001",
      ts: "",
      tipo: "estres_hidrico",
      estado_hidrico: "critico",
      mensaje: "KIT_001 en estres hidrico critico, regar 18 min",
    },
    {
      minutosAtras: 2 * 1440 + 310,
      id_kit: "KIT_002",
      ts: "",
      tipo: "kit_caido",
      estado_hidrico: "revisar",
      mensaje: "KIT_002 sin lecturas, revisar sensor",
    },
    {
      minutosAtras: 4 * 1440 + 95,
      id_kit: "KIT_001",
      ts: "",
      tipo: "estres_hidrico",
      estado_hidrico: "critico",
      mensaje: "KIT_001 en estres hidrico critico, regar 21 min",
    },
  ];
  const alertas = candidatas
    .filter((candidata) => candidata.minutosAtras <= horas * MINUTOS_HORA)
    .map(({ minutosAtras, ...alerta }) => ({
      ...alerta,
      ts: isoUtc(base - minutosAtras * MS_MINUTO + 3000),
    }));
  return { alertas };
}
