// vista de alertas: historial de kits caidos y de estres hidrico emitido por la nube.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: lista las alertas de la ventana elegida y enlaza cada una con su parcela.
// retorna: exporta la vista Alertas.

import { Link } from "@tanstack/react-router";
import { Droplets, Unplug } from "lucide-react";
import { useState } from "react";

import { AvisoSinConexion, EstadoError, EstadoVacio } from "@/components/Avisos";
import { EncabezadoVista } from "@/components/EncabezadoVista";
import { Esqueleto } from "@/components/Esqueleto";
import { useAhora, useAlertas } from "@/hooks/useAndesGrow";
import type { Alerta } from "@/lib/andesgrow-api";
import { fechaHoraLima, haceCuanto, nombreParcela, textoTipoAlerta, unirClases } from "@/lib/formato";

const VENTANAS = [
  { horas: 24, etiqueta: "24 h" },
  { horas: 72, etiqueta: "3 días" },
  { horas: 168, etiqueta: "7 días" },
];

interface PropsSelectorVentana {
  horas: number;
  alCambiar: (horas: number) => void;
}

// selector de la ventana de tiempo de las alertas.
// parametros: horas (ventana activa) y alCambiar (funcion que recibe la nueva ventana).
// retorna: una fila de botones con la opcion activa resaltada.
function SelectorVentana({ horas, alCambiar }: PropsSelectorVentana) {
  return (
    <div role="group" aria-label="Ventana de tiempo" className="vidrio-barra flex gap-1 rounded-full p-1">
      {VENTANAS.map((ventana) => (
        <button
          key={ventana.horas}
          type="button"
          aria-pressed={ventana.horas === horas}
          onClick={() => alCambiar(ventana.horas)}
          className={unirClases(
            "cursor-pointer rounded-full px-3.5 py-1.5 text-sm font-semibold transition duration-200",
            ventana.horas === horas
              ? "bg-verde text-blanco"
              : "text-texto-suave hover:bg-verde-claro hover:text-verde-oscuro",
          )}
        >
          {ventana.etiqueta}
        </button>
      ))}
    </div>
  );
}

interface PropsTarjetaAlerta {
  alerta: Alerta;
  ahora: number;
}

// tarjeta de una alerta emitida.
// parametros: alerta (alerta de la nube) y ahora (instante actual en ms).
// retorna: un enlace de vidrio hacia la parcela del kit, con el tipo, el mensaje y la hora.
function TarjetaAlerta({ alerta, ahora }: PropsTarjetaAlerta) {
  const instante = Date.parse(alerta.ts);
  const esCaida = alerta.tipo === "kit_caido";
  const Icono = esCaida ? Unplug : Droplets;
  return (
    <Link
      to="/parcela/$idKit"
      params={{ idKit: alerta.id_kit }}
      className="vidrio elevable flex items-start gap-4 p-4 md:p-5"
    >
      <span
        className={unirClases(
          "flex h-11 w-11 shrink-0 items-center justify-center rounded-2xl text-blanco",
          esCaida ? "bg-rojo" : "bg-ambar",
        )}
      >
        <Icono aria-hidden="true" className="h-5 w-5" />
      </span>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline justify-between gap-x-3">
          <h2 className="text-base font-bold text-texto md:text-lg">
            {textoTipoAlerta(alerta.tipo)} en {nombreParcela(alerta.id_kit)}
          </h2>
          <time dateTime={alerta.ts} className="text-sm font-medium text-texto-suave tabular-nums">
            {fechaHoraLima(instante)} ({haceCuanto(instante, ahora)})
          </time>
        </div>
        <p className="mt-0.5 text-sm text-texto-suave">{alerta.mensaje}</p>
      </div>
    </Link>
  );
}

// vista con el historial de alertas.
// parametros: ninguno (consulta la nube cada 10 s con la ventana elegida).
// retorna: esqueletos en la primera carga, un error si no hay datos, un mensaje si no hubo alertas o la lista.
export function Alertas() {
  const [horas, setHoras] = useState(24);
  const consulta = useAlertas(horas);
  const ahora = useAhora();
  const { conexion, datos: alertas } = consulta;

  return (
    <>
      <EncabezadoVista titulo="Alertas" descripcion="Kits caídos y estrés hídrico avisados por correo">
        <SelectorVentana horas={horas} alCambiar={setHoras} />
      </EncabezadoVista>

      {conexion === "sin_conexion" && <AvisoSinConexion actualizado={consulta.actualizado} />}

      {conexion === "error" && (
        <EstadoError
          titulo="Sin conexión con la nube"
          detalle="No se pudo consultar el historial de alertas. Revisa la conexión a internet e intenta de nuevo."
          alReintentar={consulta.reintentar}
        />
      )}

      {conexion === "cargando" && (
        <div className="space-y-4" role="status" aria-label="Cargando alertas">
          <Esqueleto className="h-24" />
          <Esqueleto className="h-24" />
          <Esqueleto className="h-24" />
        </div>
      )}

      {alertas !== undefined && alertas.length === 0 && (
        <EstadoVacio
          titulo="Sin alertas en este periodo"
          detalle="Ningún kit se cayó ni entró en estrés hídrico crítico."
        />
      )}

      {alertas !== undefined && alertas.length > 0 && (
        <ul className="space-y-4">
          {alertas.map((alerta) => (
            <li key={`${alerta.ts}-${alerta.id_kit}-${alerta.tipo}`}>
              <TarjetaAlerta alerta={alerta} ahora={ahora} />
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
