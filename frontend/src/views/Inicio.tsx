// vista de inicio: una tarjeta por parcela con la decision de riego y el plano de los kits.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: muestra la decision de cada kit y avisa si la nube o el fog dejaron de responder.
// retorna: exporta la vista Inicio.

import { AvisoFogSinSincronizar, AvisoSinConexion, EstadoError } from "@/components/Avisos";
import { EncabezadoVista } from "@/components/EncabezadoVista";
import { EsqueletoTarjetaKit } from "@/components/Esqueleto";
import { MapaParcela } from "@/components/MapaParcela";
import { TarjetaKit } from "@/components/TarjetaKit";
import { useAhora, useEstado } from "@/hooks/useAndesGrow";
import type { RespuestaEstado } from "@/lib/andesgrow-api";
import { IDS_KITS, horaLima } from "@/lib/formato";
import { enlaceKit, fogSinSincronizarDesde, horaServidorDeEstado } from "@/lib/frescura";

// resume en una linea cuantos kits estan en linea y cuando llego el ultimo lote.
// parametros: estado (respuesta de la nube, o undefined si aun no hay), servidorAhora (hora
//   estimada del servidor en ms, para no contar como en linea un kit con datos viejos) y
//   fallo (si la consulta fallo sin datos previos).
// retorna: texto de apoyo para el encabezado de la vista.
function resumenEstado(
  estado: RespuestaEstado | undefined,
  servidorAhora: number,
  fallo: boolean,
): string {
  if (estado === undefined) {
    return fallo ? "Sin datos de las parcelas" : "Consultando el estado de las parcelas";
  }
  const enLinea = estado.kits.filter((kit) => enlaceKit(kit, servidorAhora) === "activo").length;
  const lote = estado.ultimo_lote;
  const textoLote =
    lote === null ? "aún sin lotes" : `último lote a las ${horaLima(Date.parse(lote.recibido))}`;
  return `${enLinea} de ${estado.kits.length} kits en línea, ${textoLote}`;
}

// vista de inicio con las tarjetas de KIT_001 a KIT_003.
// parametros: ninguno (consulta la nube cada 10 s).
// retorna: esqueletos en la primera carga, un error con reintento si no hay datos, o las tarjetas y
//   el plano; si la nube deja de responder conserva los ultimos datos y muestra un aviso, y si la
//   nube responde pero el fog dejo de subir lotes avisa que la decision puede estar desactualizada.
export function Inicio() {
  const consulta = useEstado();
  const ahora = useAhora();
  const { conexion, datos: estado } = consulta;
  const servidorAhora = horaServidorDeEstado(estado, consulta.actualizado, ahora);
  const fogCalladoDesde =
    estado !== undefined && conexion === "al_dia"
      ? fogSinSincronizarDesde(estado, servidorAhora)
      : null;

  return (
    <>
      <EncabezadoVista
        titulo="Decisión de riego"
        descripcion={resumenEstado(estado, servidorAhora, conexion === "error")}
      />

      {conexion === "sin_conexion" && <AvisoSinConexion actualizado={consulta.actualizado} />}

      {fogCalladoDesde !== null && <AvisoFogSinSincronizar desde={fogCalladoDesde} />}

      {conexion === "error" && (
        <EstadoError
          titulo="Sin conexión con la nube"
          detalle="No se pudo consultar el estado de las parcelas. Revisa la conexión a internet e intenta de nuevo."
          alReintentar={consulta.reintentar}
        />
      )}

      {conexion === "cargando" && (
        <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
          {IDS_KITS.map((idKit) => (
            <EsqueletoTarjetaKit key={idKit} />
          ))}
        </div>
      )}

      {estado !== undefined && (
        <>
          <div className="grid gap-5 md:grid-cols-2 xl:grid-cols-3">
            {estado.kits.map((kit) => (
              <TarjetaKit key={kit.id_kit} kit={kit} ahora={ahora} servidorAhora={servidorAhora} />
            ))}
          </div>

          <section className="vidrio mt-5 p-4 md:p-5">
            <h2 className="text-base font-bold text-texto md:text-lg">Plano de la parcela</h2>
            <p className="mb-3 text-sm text-texto-suave">
              Ubicación esquemática de los kits. Toca un punto para ver su detalle.
            </p>
            <MapaParcela kits={estado.kits} servidorAhora={servidorAhora} />
          </section>
        </>
      )}
    </>
  );
}
