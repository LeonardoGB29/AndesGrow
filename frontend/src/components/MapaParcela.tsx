// plano esquematico de la parcela con la ubicacion de los tres kits (adaptado del antiguo ParcelMap).
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: dibuja los surcos en svg con colores planos y un marcador por kit.
// retorna: exporta el componente MapaParcela.

import { Link } from "@tanstack/react-router";

import type { EstadoKit } from "@/lib/andesgrow-api";
import { estiloAccion, nombreParcela, textoDecision, unirClases } from "@/lib/formato";
import { enlaceKit } from "@/lib/frescura";

// posicion de cada kit en el plano, en porcentaje del ancho y del alto
const POSICIONES: ReadonlyArray<{ x: number; y: number }> = [
  { x: 20, y: 34 },
  { x: 52, y: 62 },
  { x: 82, y: 36 },
];

const SURCOS = [10, 20, 30, 40, 50];

interface PropsMapaParcela {
  kits: EstadoKit[];
  servidorAhora: number;
}

// plano de la parcela con un marcador por kit, pintado segun su decision.
// parametros: kits (estados de los kits, en el orden de la api) y servidorAhora (hora estimada del
//   servidor en ms, para saber si el estado de un kit es viejo).
// retorna: un plano con surcos dibujados en svg y un enlace por kit hacia su detalle; el marcador
//   solo pulsa si el kit esta en linea y con datos recientes.
export function MapaParcela({ kits, servidorAhora }: PropsMapaParcela) {
  return (
    <div className="relative aspect-[16/9] w-full overflow-hidden rounded-3xl border border-blanco/60 bg-verde-claro md:aspect-[24/9]">
      <svg
        aria-hidden="true"
        className="absolute inset-0 h-full w-full"
        preserveAspectRatio="none"
        viewBox="0 0 100 60"
      >
        {SURCOS.map((altura) => (
          <path
            key={altura}
            d={`M0 ${altura} Q 50 ${altura - 5} 100 ${altura}`}
            fill="none"
            stroke="var(--color-verde-medio)"
            strokeOpacity={0.45}
            strokeWidth={0.5}
          />
        ))}
      </svg>

      {kits.map((kit, indice) => {
        const posicion = POSICIONES[indice % POSICIONES.length] ?? { x: 50, y: 50 };
        const estilo = estiloAccion(kit.accion);
        return (
          <Link
            key={kit.id_kit}
            to="/parcela/$idKit"
            params={{ idKit: kit.id_kit }}
            style={{ left: `${posicion.x}%`, top: `${posicion.y}%` }}
            className="group absolute flex -translate-x-1/2 -translate-y-1/2 flex-col items-center gap-1.5"
          >
            <span className="relative flex h-6 w-6">
              {enlaceKit(kit, servidorAhora) === "activo" && (
                <span
                  className={unirClases("absolute inset-0 animate-pulso rounded-full", estilo.punto)}
                />
              )}
              <span
                className={unirClases(
                  "relative h-6 w-6 rounded-full border-2 border-blanco shadow-vidrio transition-transform duration-200 group-hover:scale-125",
                  estilo.punto,
                )}
              />
            </span>
            <span className="rounded-full bg-blanco/85 px-2.5 py-0.5 text-center text-xs font-semibold text-texto shadow-vidrio">
              {nombreParcela(kit.id_kit)}
              <span className="block text-[11px] font-medium text-texto-suave">
                {textoDecision(kit.accion, kit.minutos)}
              </span>
            </span>
          </Link>
        );
      })}
    </div>
  );
}
