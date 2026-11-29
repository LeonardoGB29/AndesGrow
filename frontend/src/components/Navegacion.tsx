// navegacion de la aplicacion: barra superior en pantallas grandes y barra inferior en celular.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: ofrece los enlaces a las cuatro vistas y resalta la activa.
// retorna: exporta BarraSuperior y BarraInferior.

import { Link, linkOptions, useRouterState } from "@tanstack/react-router";
import { Bell, ChartLine, House, Network, Sprout } from "lucide-react";

import { EtiquetaDemo } from "@/components/Avisos";
import { usaDatosDemo } from "@/lib/andesgrow-api";
import { IDS_KITS, unirClases } from "@/lib/formato";

const ENLACES = [
  { prefijo: "/", etiqueta: "Inicio", icono: House, destino: linkOptions({ to: "/" }) },
  {
    prefijo: "/parcela",
    etiqueta: "Parcela",
    icono: ChartLine,
    destino: linkOptions({ to: "/parcela/$idKit", params: { idKit: IDS_KITS[0] } }),
  },
  {
    prefijo: "/arquitectura",
    etiqueta: "Arquitectura",
    icono: Network,
    destino: linkOptions({ to: "/arquitectura" }),
  },
  { prefijo: "/alertas", etiqueta: "Alertas", icono: Bell, destino: linkOptions({ to: "/alertas" }) },
];

// indica si un enlace corresponde a la ruta que se esta viendo.
// parametros: prefijo (inicio de la ruta del enlace) y ruta (ruta actual del navegador).
// retorna: verdadero si la ruta actual pertenece a esa seccion.
function estaActivo(prefijo: string, ruta: string): boolean {
  return prefijo === "/" ? ruta === "/" : ruta.startsWith(prefijo);
}

// lee la ruta actual del enrutador.
// parametros: ninguno.
// retorna: el camino de la url, por ejemplo "/parcela/KIT_001".
function useRutaActual(): string {
  return useRouterState({ select: (estado) => estado.location.pathname });
}

// barra superior con la marca y, desde pantallas medianas, los enlaces de las vistas.
// parametros: ninguno.
// retorna: un encabezado de vidrio fijo arriba; en celular solo muestra la marca y la etiqueta de demo.
export function BarraSuperior() {
  const ruta = useRutaActual();
  return (
    <header className="sticky top-0 z-30 px-3 pt-3 md:px-8 md:pt-5">
      <div className="vidrio-barra mx-auto flex max-w-7xl items-center justify-between gap-3 rounded-full px-4 py-2.5 md:px-6">
        <Link to="/" className="flex items-center gap-2 transition-opacity duration-200 hover:opacity-80">
          <span className="flex h-9 w-9 items-center justify-center rounded-full bg-verde text-blanco">
            <Sprout aria-hidden="true" className="h-5 w-5" />
          </span>
          <span className="text-lg font-extrabold tracking-tight text-verde-oscuro">AndesGrow</span>
        </Link>

        <nav aria-label="Vistas" className="hidden items-center gap-1 md:flex">
          {ENLACES.map(({ prefijo, etiqueta, icono: Icono, destino }) => (
            <Link
              key={prefijo}
              {...destino}
              className={unirClases(
                "inline-flex items-center gap-2 rounded-full px-4 py-2 text-sm font-semibold transition duration-200",
                estaActivo(prefijo, ruta)
                  ? "bg-verde text-blanco shadow-vidrio"
                  : "text-texto-suave hover:-translate-y-0.5 hover:bg-verde-claro hover:text-verde-oscuro",
              )}
            >
              <Icono aria-hidden="true" className="h-4 w-4" />
              {etiqueta}
            </Link>
          ))}
        </nav>

        {usaDatosDemo && <EtiquetaDemo />}
      </div>
    </header>
  );
}

// barra inferior de navegacion para celular.
// parametros: ninguno.
// retorna: una barra de vidrio fija abajo con las cuatro vistas; se oculta desde pantallas medianas.
export function BarraInferior() {
  const ruta = useRutaActual();
  return (
    <nav
      aria-label="Vistas"
      className="vidrio-barra fixed inset-x-3 bottom-3 z-30 grid grid-cols-4 rounded-3xl p-1.5 md:hidden"
    >
      {ENLACES.map(({ prefijo, etiqueta, icono: Icono, destino }) => (
        <Link
          key={prefijo}
          {...destino}
          className={unirClases(
            "flex flex-col items-center gap-0.5 rounded-2xl py-2 text-[11px] font-semibold transition duration-200 active:scale-95",
            estaActivo(prefijo, ruta) ? "bg-verde text-blanco" : "text-texto-suave",
          )}
        >
          <Icono aria-hidden="true" className="h-5 w-5" />
          {etiqueta}
        </Link>
      ))}
    </nav>
  );
}
