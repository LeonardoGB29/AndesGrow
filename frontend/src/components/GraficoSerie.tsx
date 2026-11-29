// grafico de area de una o dos medidas del historial, con colores planos de la paleta.
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: dibuja las series con recharts sobrescribiendo todos sus colores por defecto y
//   reduce los puntos antes de dibujar para aliviar el render en celular.
// retorna: exporta el componente GraficoSerie y el tipo SerieGrafico.

import { useMemo } from "react";
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import type { PuntoHistorial } from "@/lib/andesgrow-api";
import { fechaHoraLima, horaLima } from "@/lib/formato";

type ClaveMedida = "hum20_prom" | "hum40_prom" | "tension20_prom" | "temp_prom";

export interface SerieGrafico {
  clave: ClaveMedida;
  nombre: string;
  color: string;
}

interface PropsGraficoSerie {
  titulo: string;
  unidad: string;
  puntos: PuntoHistorial[];
  series: SerieGrafico[];
}

// recharts dibuja un nodo por punto; con un lote por minuto son 1440 en 24 h
const MAXIMO_PUNTOS_GRAFICO = 288;

const ESTILO_CURSOR = { stroke: "var(--color-verde-medio)", strokeOpacity: 0.6 };

const ESTILO_EJE = { fontSize: 11, fill: "var(--color-texto-suave)" };

const ESTILO_TOOLTIP = {
  backgroundColor: "var(--color-blanco)",
  border: "1px solid var(--color-verde-claro)",
  borderRadius: 14,
  color: "var(--color-texto)",
  fontSize: 12,
};

// reduce el historial a una cantidad de puntos que el celular dibuja sin esfuerzo.
// parametros: puntos (historial en orden ascendente de ts) y maximo (puntos a conservar como mucho).
// retorna: los mismos puntos si ya caben; si no, uno de cada n, conservando siempre el mas reciente.
function reducirPuntos(puntos: PuntoHistorial[], maximo: number): PuntoHistorial[] {
  if (puntos.length <= maximo) return puntos;
  const paso = Math.ceil(puntos.length / maximo);
  const ultimo = puntos.length - 1;
  return puntos.filter((_, indice) => (ultimo - indice) % paso === 0);
}

// grafico de area de las ultimas horas para una medida del suelo.
// parametros: titulo (nombre del grafico), unidad (texto junto a cada valor), puntos (historial del kit)
//   y series (medidas a dibujar con su nombre y color).
// retorna: una tarjeta de vidrio con leyenda y el grafico; los tramos sin lecturas quedan vacios.
export function GraficoSerie({ titulo, unidad, puntos, series }: PropsGraficoSerie) {
  const datos = useMemo(
    () =>
      reducirPuntos(puntos, MAXIMO_PUNTOS_GRAFICO).map((punto) => ({
        ...punto,
        ms: Date.parse(punto.ts),
      })),
    [puntos],
  );

  return (
    <section className="vidrio p-4 md:p-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="text-base font-bold text-texto md:text-lg">
          {titulo} <span className="font-medium text-texto-suave">({unidad})</span>
        </h2>
        <ul className="flex flex-wrap gap-3 text-xs font-medium text-texto-suave">
          {series.map((serie) => (
            <li key={serie.clave} className="inline-flex items-center gap-1.5">
              <span className="h-2.5 w-2.5 rounded-full" style={{ backgroundColor: serie.color }} />
              {serie.nombre}
            </li>
          ))}
        </ul>
      </div>
      <div className="mt-3 h-52 md:h-60">
        <ResponsiveContainer width="100%" height="100%">
          <AreaChart data={datos} margin={{ top: 6, right: 8, left: -14, bottom: 0 }}>
            <CartesianGrid stroke="var(--color-verde-claro)" vertical={false} />
            <XAxis
              dataKey="ms"
              type="number"
              scale="time"
              domain={["dataMin", "dataMax"]}
              tickFormatter={horaLima}
              tick={ESTILO_EJE}
              stroke="var(--color-verde-claro)"
              minTickGap={48}
            />
            <YAxis
              domain={["auto", "auto"]}
              tick={ESTILO_EJE}
              tickFormatter={(valor: number) => valor.toFixed(0)}
              stroke="var(--color-verde-claro)"
              width={48}
            />
            <Tooltip
              contentStyle={ESTILO_TOOLTIP}
              cursor={ESTILO_CURSOR}
              labelFormatter={(ms) => fechaHoraLima(Number(ms))}
              formatter={(valor, nombre) => [`${String(valor)} ${unidad}`, nombre]}
            />
            {series.map((serie) => (
              <Area
                key={serie.clave}
                type="monotone"
                dataKey={serie.clave}
                name={serie.nombre}
                stroke={serie.color}
                strokeWidth={2}
                fill={serie.color}
                fillOpacity={0.16}
                dot={false}
                isAnimationActive={false}
              />
            ))}
          </AreaChart>
        </ResponsiveContainer>
      </div>
    </section>
  );
}
