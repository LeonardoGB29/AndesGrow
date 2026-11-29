// indicador de conexion con pulso suave.
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: pinta el enlace de un kit o de una capa con un punto de color y un texto.
// retorna: exporta el componente IndicadorOnline.

import type { Enlace } from "@/lib/frescura";
import { unirClases } from "@/lib/formato";

interface PropsIndicadorOnline {
  enlace: Enlace;
  etiqueta?: string;
}

interface EstiloEnlace {
  texto: string;
  punto: string;
  etiqueta: string;
}

const ESTILOS_ENLACE: Record<Enlace, EstiloEnlace> = {
  activo: { texto: "text-verde", punto: "bg-verde-medio", etiqueta: "En línea" },
  sin_datos: { texto: "text-ambar", punto: "bg-ambar", etiqueta: "Sin datos recientes" },
  caido: { texto: "text-rojo", punto: "bg-rojo", etiqueta: "Sin conexión" },
};

// indicador de conexion de un kit o de una capa.
// parametros: enlace ("activo", "sin_datos" o "caido") y etiqueta (texto opcional que reemplaza al
//   texto por defecto de ese enlace).
// retorna: un punto de color con su texto; verde con pulso si esta activo, ambar fijo si los datos
//   son viejos y rojo fijo si esta caido.
export function IndicadorOnline({ enlace, etiqueta }: PropsIndicadorOnline) {
  const estilo = ESTILOS_ENLACE[enlace];
  return (
    <span className={unirClases("inline-flex items-center gap-2 text-sm font-semibold", estilo.texto)}>
      <span className="relative flex h-2.5 w-2.5">
        {enlace === "activo" && (
          <span className={unirClases("absolute inset-0 animate-pulso rounded-full", estilo.punto)} />
        )}
        <span className={unirClases("relative h-2.5 w-2.5 rounded-full", estilo.punto)} />
      </span>
      {etiqueta ?? estilo.etiqueta}
    </span>
  );
}
