// vista de una parcela: estado del kit, graficos de 24 h y decisiones recientes.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: muestra el detalle de un kit y avisa si no existe o si sus datos son viejos.
// retorna: exporta por defecto la vista Parcela.

import { Link, useParams } from "@tanstack/react-router";

import {
  AvisoFogSinSincronizar,
  AvisoSinConexion,
  EstadoError,
  EstadoVacio,
} from "@/components/Avisos";
import { EncabezadoVista } from "@/components/EncabezadoVista";
import { Esqueleto } from "@/components/Esqueleto";
import { GraficoSerie, type SerieGrafico } from "@/components/GraficoSerie";
import { IndicadorOnline } from "@/components/IndicadorOnline";
import { IconoAccion, InsigniaDecision } from "@/components/InsigniaDecision";
import { RejillaMedidas, UltimaLectura } from "@/components/TarjetaKit";
import {
  esKitDeLaParcela,
  esNoEncontrado,
  useAhora,
  useEstado,
  useEstadoKit,
  useHistorial,
} from "@/hooks/useAndesGrow";
import type { EstadoKit, PuntoHistorial } from "@/lib/andesgrow-api";
import {
  IDS_KITS,
  estiloAccion,
  fechaHoraLima,
  nombreParcela,
  textoDecision,
  textoEstadoHidrico,
  unirClases,
} from "@/lib/formato";
import { enlaceKit, horaServidorDeEstado } from "@/lib/frescura";

const HORAS_HISTORIAL = 24;
const MAXIMO_DECISIONES = 8;

const SERIES_HUMEDAD: SerieGrafico[] = [
  { clave: "hum20_prom", nombre: "20 cm", color: "var(--color-verde)" },
  { clave: "hum40_prom", nombre: "40 cm", color: "var(--color-verde-medio)" },
];

const SERIES_TENSION: SerieGrafico[] = [
  { clave: "tension20_prom", nombre: "20 cm", color: "var(--color-verde-oscuro)" },
];

const SERIES_TEMPERATURA: SerieGrafico[] = [
  { clave: "temp_prom", nombre: "Ambiente", color: "var(--color-verde)" },
];

// extrae del historial los momentos en que la decision cambio.
// parametros: puntos (historial en orden ascendente de ts).
// retorna: hasta 8 puntos, del mas reciente al mas antiguo, cada uno el inicio de una decision distinta.
function decisionesRecientes(puntos: PuntoHistorial[]): PuntoHistorial[] {
  const cambios = puntos.filter((punto, indice) => {
    const anterior = puntos[indice - 1];
    return (
      anterior === undefined ||
      anterior.accion !== punto.accion ||
      anterior.minutos !== punto.minutos
    );
  });
  return cambios.reverse().slice(0, MAXIMO_DECISIONES);
}

interface PropsSelectorKit {
  idActivo: string;
}

// selector para cambiar de parcela sin volver al inicio.
// parametros: idActivo (kit que se esta viendo).
// retorna: una fila de pastillas, una por kit, con la activa resaltada.
function SelectorKit({ idActivo }: PropsSelectorKit) {
  return (
    <nav aria-label="Parcelas" className="vidrio-barra flex gap-1 rounded-full p-1">
      {IDS_KITS.map((idKit) => (
        <Link
          key={idKit}
          to="/parcela/$idKit"
          params={{ idKit }}
          className={unirClases(
            "rounded-full px-3.5 py-1.5 text-sm font-semibold transition duration-200",
            idKit === idActivo
              ? "bg-verde text-blanco"
              : "text-texto-suave hover:bg-verde-claro hover:text-verde-oscuro",
          )}
        >
          {nombreParcela(idKit)}
        </Link>
      ))}
    </nav>
  );
}

interface PropsResumenKit {
  kit: EstadoKit;
  ahora: number;
  servidorAhora: number;
}

// tarjeta con la decision vigente y las medidas actuales del kit.
// parametros: kit (estado del kit), ahora (instante actual en ms) y servidorAhora (hora estimada
//   del servidor en ms, para saber si el estado es viejo).
// retorna: una tarjeta de vidrio con el bloque de decision a la izquierda y las medidas a la derecha.
function ResumenKit({ kit, ahora, servidorAhora }: PropsResumenKit) {
  const estilo = estiloAccion(kit.accion);
  return (
    <section className="vidrio grid gap-4 p-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] md:p-5">
      <div className={unirClases("flex flex-col justify-center rounded-3xl p-5", estilo.fondo, estilo.texto)}>
        <p className="flex items-center gap-2 text-sm font-medium opacity-90">
          <IconoAccion accion={kit.accion} className="h-5 w-5" />
          Decisión de riego
        </p>
        <p className="mt-1 text-4xl font-extrabold tracking-tight xl:text-5xl">
          {textoDecision(kit.accion, kit.minutos)}
        </p>
        <p className="mt-1 text-sm font-medium opacity-90">{textoEstadoHidrico(kit.estado_hidrico)}</p>
      </div>
      <div>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <IndicadorOnline enlace={enlaceKit(kit, servidorAhora)} />
          <UltimaLectura kit={kit} ahora={ahora} />
        </div>
        <RejillaMedidas kit={kit} className="sm:grid-cols-4 md:grid-cols-2 xl:grid-cols-4" />
      </div>
    </section>
  );
}

interface PropsListaDecisiones {
  puntos: PuntoHistorial[];
}

// lista de las decisiones recientes del kit.
// parametros: puntos (historial en orden ascendente de ts).
// retorna: una tarjeta de vidrio con cada cambio de decision, su hora y la humedad de ese momento.
function ListaDecisiones({ puntos }: PropsListaDecisiones) {
  const decisiones = decisionesRecientes(puntos);
  return (
    <section className="vidrio p-4 md:p-5">
      <h2 className="text-base font-bold text-texto md:text-lg">Decisiones recientes</h2>
      <ul className="mt-3 divide-y divide-verde-claro">
        {decisiones.map((punto) => (
          <li key={punto.ts} className="flex flex-wrap items-center justify-between gap-2 py-2.5">
            <div className="flex items-center gap-3">
              <InsigniaDecision accion={punto.accion} minutos={punto.minutos} />
              <span className="text-sm text-texto-suave">
                {textoEstadoHidrico(punto.estado_hidrico)}
                {punto.hum20_prom !== null && `, humedad ${punto.hum20_prom.toFixed(1)} %`}
              </span>
            </div>
            <time dateTime={punto.ts} className="text-sm font-medium text-texto tabular-nums">
              {fechaHoraLima(Date.parse(punto.ts))}
            </time>
          </li>
        ))}
      </ul>
    </section>
  );
}

interface PropsHistorialKit {
  idKit: string;
}

// graficos de 24 h y decisiones de un kit.
// parametros: idKit (identificador del kit).
// retorna: esqueletos en la primera carga, un error con reintento si no hay datos, un mensaje si
//   el kit no tiene lotes, o los tres graficos y la lista; el historial se vuelve a pedir cada 60 s.
function HistorialKit({ idKit }: PropsHistorialKit) {
  const consulta = useHistorial(idKit, HORAS_HISTORIAL);

  if (consulta.conexion === "cargando") {
    return (
      <div className="grid gap-5 lg:grid-cols-2" role="status" aria-label="Cargando historial">
        <Esqueleto className="h-72 lg:col-span-2" />
        <Esqueleto className="h-72" />
        <Esqueleto className="h-72" />
      </div>
    );
  }
  if (consulta.datos === undefined) {
    return (
      <EstadoError
        detalle="No se pudo consultar el historial de esta parcela."
        alReintentar={consulta.reintentar}
      />
    );
  }
  const puntos = consulta.datos.puntos;
  if (puntos.length === 0) {
    return (
      <EstadoVacio
        titulo="Sin historial todavía"
        detalle="Este kit aún no tiene lotes en las últimas 24 horas."
      />
    );
  }
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <div className="lg:col-span-2">
        <GraficoSerie titulo="Humedad del suelo" unidad="%" puntos={puntos} series={SERIES_HUMEDAD} />
      </div>
      <GraficoSerie titulo="Tensión del suelo" unidad="cBar" puntos={puntos} series={SERIES_TENSION} />
      <GraficoSerie titulo="Temperatura" unidad="°C" puntos={puntos} series={SERIES_TEMPERATURA} />
      <div className="lg:col-span-2">
        <ListaDecisiones puntos={puntos} />
      </div>
    </div>
  );
}

// vista de detalle de una parcela, en la ruta /parcela/$idKit.
// parametros: ninguno (lee idKit de la ruta y consulta la nube cada 10 s).
// retorna: el resumen del kit con sus graficos; avisa si el kit no existe, si es un kit de la
//   parcela que aun no envio datos, si la nube no responde o si el fog dejo de subir lotes y la
//   decision puede estar desactualizada.
export default function Parcela() {
  const { idKit } = useParams({ from: "/parcela/$idKit" });
  const consulta = useEstadoKit(idKit);
  const ahora = useAhora();
  // GET /estado/{id_kit} no trae servidor_ts: la hora del servidor sale de GET /estado
  const general = useEstado();
  const { conexion, datos: kit } = consulta;
  const noExiste = esNoEncontrado(consulta.error);
  // la nube responde 404 por un kit de la parcela hasta que el fog sube su primer lote
  const sinDatosAun = noExiste && esKitDeLaParcela(idKit);
  const servidorAhora = horaServidorDeEstado(general.datos, general.actualizado, ahora);
  const kitCallado =
    kit !== undefined && conexion === "al_dia" && enlaceKit(kit, servidorAhora) === "sin_datos";

  return (
    <>
      <EncabezadoVista
        titulo={nombreParcela(idKit)}
        descripcion={`${idKit}, últimas ${HORAS_HISTORIAL} horas`}
      >
        <SelectorKit idActivo={idKit} />
      </EncabezadoVista>

      {conexion === "sin_conexion" && <AvisoSinConexion actualizado={consulta.actualizado} />}

      {kit !== undefined && kitCallado && (
        <AvisoFogSinSincronizar desde={Date.parse(kit.actualizado)} />
      )}

      {conexion === "error" && sinDatosAun && (
        <EstadoError
          titulo="Este kit aún no ha enviado datos"
          detalle={`La nube todavía no recibió ningún lote con ${idKit}. La pantalla se actualiza sola cuando el fog lo reporte.`}
          alReintentar={consulta.reintentar}
        />
      )}

      {conexion === "error" && noExiste && !sinDatosAun && (
        <EstadoError
          titulo="Kit no encontrado"
          detalle={`La nube no tiene registros de ${idKit}. Elige otra parcela en el selector.`}
        />
      )}

      {conexion === "error" && !noExiste && (
        <EstadoError
          titulo="Sin conexión con la nube"
          detalle="No se pudo consultar el estado de esta parcela. Revisa la conexión a internet e intenta de nuevo."
          alReintentar={consulta.reintentar}
        />
      )}

      {conexion === "cargando" && <Esqueleto className="h-48" />}

      {kit !== undefined && <ResumenKit kit={kit} ahora={ahora} servidorAhora={servidorAhora} />}

      {!noExiste && conexion !== "error" && (
        <div className="mt-5">
          <HistorialKit idKit={idKit} />
        </div>
      )}
    </>
  );
}
