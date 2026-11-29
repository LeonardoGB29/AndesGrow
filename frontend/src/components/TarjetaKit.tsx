// tarjeta de una parcela para la vista de inicio: decision grande, medidas y conexion.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: reune las piezas que muestran el estado de un kit y que tambien usa la vista de parcela.
// retorna: exporta Medida, RejillaMedidas, UltimaLectura y TarjetaKit.

import { Link } from "@tanstack/react-router";
import { ChevronRight, Clock, Droplet, Gauge, Thermometer, type LucideIcon } from "lucide-react";

import { IconoAccion } from "@/components/InsigniaDecision";
import { IndicadorOnline } from "@/components/IndicadorOnline";
import { NumeroAnimado } from "@/components/NumeroAnimado";
import type { EstadoKit } from "@/lib/andesgrow-api";
import { enlaceKit } from "@/lib/frescura";
import {
  estiloAccion,
  haceCuanto,
  horaLima,
  instanteLima,
  nombreParcela,
  textoDecision,
  textoEstadoHidrico,
  unirClases,
} from "@/lib/formato";

interface PropsMedida {
  icono: LucideIcon;
  etiqueta: string;
  valor: number | null;
  unidad: string;
}

// celda con una medida del suelo.
// parametros: icono (icono de lucide), etiqueta (nombre de la medida), valor (numero o null) y unidad.
// retorna: un bloque con el nombre y el numero animado seguido de su unidad.
export function Medida({ icono: Icono, etiqueta, valor, unidad }: PropsMedida) {
  return (
    <div className="rounded-2xl bg-blanco/60 px-3 py-2.5">
      <p className="flex items-center gap-1.5 text-xs font-medium text-texto-suave">
        <Icono aria-hidden="true" className="h-3.5 w-3.5 text-verde" />
        {etiqueta}
      </p>
      <p className="mt-0.5 text-xl font-bold text-texto xl:text-2xl">
        <NumeroAnimado valor={valor} />
        {valor !== null && <span className="ml-1 text-sm font-medium text-texto-suave">{unidad}</span>}
      </p>
    </div>
  );
}

interface PropsRejillaMedidas {
  kit: EstadoKit;
  className?: string;
}

// rejilla con las cuatro medidas de un kit.
// parametros: kit (estado del kit) y className (clases de la rejilla).
// retorna: humedad a 20 y 40 cm, tension a 20 cm y temperatura.
export function RejillaMedidas({ kit, className }: PropsRejillaMedidas) {
  return (
    <div className={unirClases("grid grid-cols-2 gap-3", className)}>
      <Medida icono={Droplet} etiqueta="Humedad 20 cm" valor={kit.hum20_prom} unidad="%" />
      <Medida icono={Droplet} etiqueta="Humedad 40 cm" valor={kit.hum40_prom} unidad="%" />
      <Medida icono={Gauge} etiqueta="Tensión 20 cm" valor={kit.tension20_prom} unidad="cBar" />
      <Medida icono={Thermometer} etiqueta="Temperatura" valor={kit.temp_prom} unidad="°C" />
    </div>
  );
}

interface PropsUltimaLectura {
  kit: EstadoKit;
  ahora: number;
}

// linea con la hora de la ultima lectura de un kit.
// parametros: kit (estado del kit) y ahora (instante actual en ms).
// retorna: texto como "Última lectura 10:16 (hace 2 min)" o un aviso si el kit nunca reporto.
export function UltimaLectura({ kit, ahora }: PropsUltimaLectura) {
  const instante = kit.ultima_lectura === null ? Number.NaN : instanteLima(kit.ultima_lectura);
  return (
    <span className="inline-flex items-center gap-1.5 text-sm text-texto-suave">
      <Clock aria-hidden="true" className="h-4 w-4" />
      {Number.isFinite(instante)
        ? `Última lectura ${horaLima(instante)} (${haceCuanto(instante, ahora)})`
        : "Sin lecturas todavía"}
    </span>
  );
}

interface PropsTarjetaKit {
  kit: EstadoKit;
  ahora: number;
  servidorAhora: number;
}

// tarjeta de vidrio de una parcela; toda la tarjeta lleva al detalle del kit.
// parametros: kit (estado del kit), ahora (instante actual en ms, para el texto "hace x min") y
//   servidorAhora (hora estimada del servidor en ms, para saber si el estado es viejo).
// retorna: un enlace con la decision en grande, el estado hidrico, las medidas y la conexion;
//   si el fog dejo de subir lotes el indicador dice "sin datos recientes" en vez de "en linea".
export function TarjetaKit({ kit, ahora, servidorAhora }: PropsTarjetaKit) {
  const estilo = estiloAccion(kit.accion);
  return (
    <Link
      to="/parcela/$idKit"
      params={{ idKit: kit.id_kit }}
      className="vidrio elevable group block p-5"
      aria-label={`${nombreParcela(kit.id_kit)}: ${textoDecision(kit.accion, kit.minutos)}`}
    >
      <div className="flex items-center justify-between gap-3">
        <div>
          <h2 className="text-lg font-bold text-texto xl:text-xl">{nombreParcela(kit.id_kit)}</h2>
          <p className="text-xs font-medium tracking-wide text-texto-suave">{kit.id_kit}</p>
        </div>
        <IndicadorOnline enlace={enlaceKit(kit, servidorAhora)} />
      </div>

      <div className={unirClases("mt-4 rounded-3xl p-5", estilo.fondo, estilo.texto)}>
        <p className="flex items-center gap-2 text-sm font-medium opacity-90">
          <IconoAccion accion={kit.accion} className="h-5 w-5" />
          Decisión de riego
        </p>
        <p className="mt-1 text-4xl font-extrabold tracking-tight xl:text-5xl">
          {textoDecision(kit.accion, kit.minutos)}
        </p>
        <p className="mt-1 text-sm font-medium opacity-90">
          {textoEstadoHidrico(kit.estado_hidrico)}
        </p>
      </div>

      <RejillaMedidas kit={kit} className="mt-4" />

      <div className="mt-4 flex items-center justify-between gap-2">
        <UltimaLectura kit={kit} ahora={ahora} />
        <span className="inline-flex items-center text-sm font-semibold text-verde transition-transform duration-200 group-hover:translate-x-1">
          Ver
          <ChevronRight aria-hidden="true" className="h-4 w-4" />
        </span>
      </div>
    </Link>
  );
}
