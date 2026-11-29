// icono y etiqueta de la decision de riego con su color de estado.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: asocia cada accion de riego con su icono y su color plano.
// retorna: exporta IconoAccion e InsigniaDecision.

import { CircleCheck, Droplets, Eye, TriangleAlert, type LucideIcon } from "lucide-react";

import type { Accion } from "@/lib/andesgrow-api";
import { estiloAccion, textoDecision, unirClases } from "@/lib/formato";

const ICONOS_ACCION: Record<Accion, LucideIcon> = {
  regar: Droplets,
  vigilar: Eye,
  no_regar: CircleCheck,
  revisar: TriangleAlert,
};

interface PropsIconoAccion {
  accion: Accion;
  className?: string;
}

// icono que representa una accion de riego.
// parametros: accion (accion de la orden) y className (tamano y color del icono).
// retorna: gotas para regar, ojo para vigilar, visto para no regar y alerta para revisar.
export function IconoAccion({ accion, className }: PropsIconoAccion) {
  const Icono = ICONOS_ACCION[accion];
  return <Icono aria-hidden="true" className={className} />;
}

interface PropsInsigniaDecision {
  accion: Accion;
  minutos: number;
}

// etiqueta compacta con la decision y su color de estado.
// parametros: accion (accion de la orden) y minutos (minutos de riego recomendados).
// retorna: una pastilla de color plano con icono y texto como "Regar 12 min".
export function InsigniaDecision({ accion, minutos }: PropsInsigniaDecision) {
  const estilo = estiloAccion(accion);
  return (
    <span
      className={unirClases(
        "inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-sm font-semibold",
        estilo.fondo,
        estilo.texto,
      )}
    >
      <IconoAccion accion={accion} className="h-4 w-4" />
      {textoDecision(accion, minutos)}
    </span>
  );
}
