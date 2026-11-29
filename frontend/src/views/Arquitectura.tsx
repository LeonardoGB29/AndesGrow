// vista de arquitectura: diagrama edge, fog y cloud con el estado en vivo de cada capa.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: muestra las tres capas con sus servicios, el ultimo lote y los kits en linea.
// retorna: exporta la vista Arquitectura.

import { ArrowDown, ArrowRight, Cloud, Cpu, Server, type LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

import { AvisoSinConexion, EstadoError } from "@/components/Avisos";
import { EncabezadoVista } from "@/components/EncabezadoVista";
import { Esqueleto } from "@/components/Esqueleto";
import { IndicadorOnline } from "@/components/IndicadorOnline";
import { InsigniaDecision } from "@/components/InsigniaDecision";
import { useAhora, useEstado } from "@/hooks/useAndesGrow";
import { usaDatosDemo, type RespuestaEstado } from "@/lib/andesgrow-api";
import { fechaHoraLima, haceCuanto } from "@/lib/formato";
import { enlaceKit, estaDesactualizado, horaServidor, type Enlace } from "@/lib/frescura";

const SERVICIOS_FOG = [
  "Mosquitto (broker MQTT)",
  "fog-inferencia (Random Forest)",
  "fog-sync (SQLite y cola offline)",
];

const SERVICIOS_NUBE = [
  "API Gateway HTTP",
  "Lambda ingest, estado y reporte",
  "DynamoDB y S3",
  "SNS, EventBridge y CloudWatch",
];

interface PropsCapa {
  icono: LucideIcon;
  nombre: string;
  equipo: string;
  children: ReactNode;
}

// tarjeta de una capa de la arquitectura.
// parametros: icono (icono de lucide), nombre (edge, fog o cloud), equipo (hardware o plataforma) y children (contenido).
// retorna: una tarjeta de vidrio con el encabezado de la capa y su contenido.
function Capa({ icono: Icono, nombre, equipo, children }: PropsCapa) {
  return (
    <section className="vidrio elevable flex flex-col p-5">
      <div className="flex items-center gap-3">
        <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-2xl bg-verde text-blanco">
          <Icono aria-hidden="true" className="h-6 w-6" />
        </span>
        <div>
          <h2 className="text-2xl font-extrabold tracking-tight text-texto xl:text-3xl">{nombre}</h2>
          <p className="text-sm font-medium text-texto-suave">{equipo}</p>
        </div>
      </div>
      <div className="mt-4 flex flex-1 flex-col gap-3">{children}</div>
    </section>
  );
}

interface PropsEnlaceCapas {
  protocolo: string;
  detalle: string;
}

// conector entre dos capas con el protocolo que las une.
// parametros: protocolo (mqtt o https) y detalle (frecuencia del envio).
// retorna: una flecha hacia abajo en celular y hacia la derecha en pantallas grandes, con su etiqueta.
function EnlaceCapas({ protocolo, detalle }: PropsEnlaceCapas) {
  return (
    <div className="flex items-center justify-center gap-2 text-blanco lg:flex-col">
      <ArrowDown aria-hidden="true" className="h-7 w-7 lg:hidden" />
      <ArrowRight aria-hidden="true" className="hidden h-8 w-8 lg:block" />
      <p className="rounded-2xl bg-verde-oscuro/70 px-3 py-1.5 text-center text-xs font-semibold">
        {protocolo}
        <span className="block font-medium text-verde-claro">{detalle}</span>
      </p>
    </div>
  );
}

interface PropsDato {
  etiqueta: string;
  valor: string;
}

// fila con un dato del estado de una capa.
// parametros: etiqueta (nombre del dato) y valor (texto a mostrar).
// retorna: un bloque con la etiqueta arriba y el valor resaltado debajo.
function Dato({ etiqueta, valor }: PropsDato) {
  return (
    <p className="rounded-2xl bg-blanco/60 px-3 py-2">
      <span className="block text-xs font-medium text-texto-suave">{etiqueta}</span>
      <span className="block text-base font-bold text-texto tabular-nums xl:text-lg">{valor}</span>
    </p>
  );
}

interface PropsListaServicios {
  servicios: string[];
}

// lista de los servicios que corren en una capa.
// parametros: servicios (nombres a listar).
// retorna: una lista con un punto verde por servicio.
function ListaServicios({ servicios }: PropsListaServicios) {
  return (
    <ul className="space-y-1.5 text-sm text-texto">
      {servicios.map((servicio) => (
        <li key={servicio} className="flex items-center gap-2">
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-verde-medio" />
          {servicio}
        </li>
      ))}
    </ul>
  );
}

const ETIQUETA_NUBE_ACTIVA = usaDatosDemo ? "Simulada (demostración)" : "API responde";

const ETIQUETAS_FOG: Record<Enlace, string> = {
  activo: "Sincronizando con la nube",
  sin_datos: "Estado desconocido",
  caido: "Sin lotes recientes",
};

// resume el enlace del fog con la nube.
// parametros: estado (ultima respuesta de la nube), servidorAhora (hora estimada del servidor en ms)
//   y nubeResponde (si la ultima consulta tuvo exito).
// retorna: "sin_datos" si la api no responde (no se puede saber), "caido" si el ultimo lote es
//   viejo o nunca llego, o "activo" si llego hace menos de tres ventanas.
function enlaceFog(estado: RespuestaEstado, servidorAhora: number, nubeResponde: boolean): Enlace {
  if (!nubeResponde) return "sin_datos";
  const lote = estado.ultimo_lote;
  if (lote === null || estaDesactualizado(lote.recibido, servidorAhora)) return "caido";
  return "activo";
}

interface PropsDiagrama {
  estado: RespuestaEstado;
  servidorAhora: number;
  nubeResponde: boolean;
}

// diagrama de las tres capas con su estado.
// parametros: estado (ultima respuesta de la nube), servidorAhora (hora estimada del servidor en ms)
//   y nubeResponde (si la ultima consulta tuvo exito).
// retorna: las tarjetas edge, fog y cloud unidas por sus conectores; si la api no responde, el
//   fog queda como "estado desconocido" en vez de aparentar que sigue sincronizando.
function Diagrama({ estado, servidorAhora, nubeResponde }: PropsDiagrama) {
  const lote = estado.ultimo_lote;
  const recibido = lote === null ? Number.NaN : Date.parse(lote.recibido);
  const fog = enlaceFog(estado, servidorAhora, nubeResponde);
  const enLinea = estado.kits.filter((kit) => enlaceKit(kit, servidorAhora) === "activo").length;

  return (
    <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_minmax(0,1fr)] lg:items-stretch">
      <Capa icono={Cpu} nombre="Edge" equipo="3 ESP32 con sensores">
        <Dato etiqueta="Kits en línea" valor={`${enLinea} de ${estado.kits.length}`} />
        <ul className="space-y-2">
          {estado.kits.map((kit) => (
            <li
              key={kit.id_kit}
              className="flex flex-wrap items-center justify-between gap-2 rounded-2xl bg-blanco/60 px-3 py-2"
            >
              <span className="text-sm font-bold text-texto">{kit.id_kit}</span>
              <IndicadorOnline
                enlace={enlaceKit(kit, servidorAhora)}
                etiqueta={kit.online ? undefined : "Caído"}
              />
              <InsigniaDecision accion={kit.accion} minutos={kit.minutos} />
            </li>
          ))}
        </ul>
        <p className="mt-auto text-xs text-texto-suave">
          HL-69 (humedad), DS18B20 (temperatura) y tensiómetro MPS20N0040D con HX710B.
        </p>
      </Capa>

      <EnlaceCapas protocolo="MQTT por WiFi" detalle="lectura cada 10 s" />

      <Capa icono={Server} nombre="Fog" equipo={`Raspberry Pi ${lote?.fog_id ?? ""}`.trim()}>
        <IndicadorOnline enlace={fog} etiqueta={ETIQUETAS_FOG[fog]} />
        <Dato etiqueta="Último lote" valor={lote?.lote_id ?? "ninguno"} />
        <Dato
          etiqueta="Recibido"
          valor={
            lote === null
              ? "sin dato"
              : `${fechaHoraLima(recibido)} (${haceCuanto(recibido, servidorAhora)})`
          }
        />
        <ListaServicios servicios={SERVICIOS_FOG} />
        <p className="mt-auto text-xs text-texto-suave">
          Decide el riego en la parcela y guarda los lotes si se corta internet.
        </p>
      </Capa>

      <EnlaceCapas protocolo="HTTPS" detalle="lote cada 60 s" />

      <Capa icono={Cloud} nombre="Cloud" equipo="AWS serverless">
        <IndicadorOnline
          enlace={nubeResponde ? "activo" : "caido"}
          etiqueta={nubeResponde ? ETIQUETA_NUBE_ACTIVA : "API sin respuesta"}
        />
        <Dato
          etiqueta={nubeResponde ? "Hora del servidor" : "Última respuesta"}
          valor={fechaHoraLima(Date.parse(estado.servidor_ts))}
        />
        <Dato etiqueta="Kits registrados" valor={String(estado.kits.length)} />
        <ListaServicios servicios={SERVICIOS_NUBE} />
        <p className="mt-auto text-xs text-texto-suave">
          Guarda el historial, emite alertas por correo y sirve esta página.
        </p>
      </Capa>
    </div>
  );
}

// vista de arquitectura, pensada para proyectarse en clase.
// parametros: ninguno (consulta la nube cada 10 s).
// retorna: esqueletos en la primera carga, un error si no hay datos, o el diagrama con el estado de cada capa.
export function Arquitectura() {
  const consulta = useEstado();
  const ahora = useAhora();
  const { conexion, datos: estado } = consulta;

  return (
    <>
      <EncabezadoVista
        titulo="Arquitectura"
        descripcion="Del sensor a la nube: tres capas y su estado en vivo"
      />

      {conexion === "sin_conexion" && <AvisoSinConexion actualizado={consulta.actualizado} />}

      {conexion === "error" && (
        <EstadoError
          titulo="Sin conexión con la nube"
          detalle="No se pudo consultar el estado de las capas. Revisa la conexión a internet e intenta de nuevo."
          alReintentar={consulta.reintentar}
        />
      )}

      {conexion === "cargando" && (
        <div className="grid gap-4 lg:grid-cols-3" role="status" aria-label="Cargando arquitectura">
          <Esqueleto className="h-96" />
          <Esqueleto className="h-96" />
          <Esqueleto className="h-96" />
        </div>
      )}

      {estado !== undefined && (
        <Diagrama
          estado={estado}
          servidorAhora={horaServidor(estado.servidor_ts, consulta.actualizado, ahora)}
          nubeResponde={conexion === "al_dia"}
        />
      )}
    </>
  );
}
