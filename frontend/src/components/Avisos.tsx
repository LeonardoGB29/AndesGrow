// avisos de la interfaz: sin conexion, fog sin sincronizar, error, lista vacia y etiqueta de demostracion.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: reune los mensajes de estado que comparten todas las vistas.
// retorna: exporta AvisoSinConexion, AvisoFogSinSincronizar, EstadoError, EstadoVacio y EtiquetaDemo.

import { CloudOff, FlaskConical, History, Inbox, RotateCw, TriangleAlert } from "lucide-react";

import { fechaHoraLima, horaLima } from "@/lib/formato";

interface PropsAvisoSinConexion {
  actualizado: number;
}

// aviso de que la nube no responde y la pantalla conserva los ultimos datos.
// parametros: actualizado (instante en ms de los ultimos datos recibidos).
// retorna: una franja ambar plana con el mensaje y la hora de los datos mostrados.
export function AvisoSinConexion({ actualizado }: PropsAvisoSinConexion) {
  return (
    <div
      role="status"
      className="mb-4 flex items-center gap-3 rounded-2xl bg-ambar px-4 py-3 text-sm font-medium text-blanco shadow-vidrio"
    >
      <CloudOff aria-hidden="true" className="h-5 w-5 shrink-0" />
      <p>
        Sin conexión con la nube. Se muestran los últimos datos recibidos a las{" "}
        {horaLima(actualizado)} y se reintenta cada 10 s.
      </p>
    </div>
  );
}

interface PropsAvisoFogSinSincronizar {
  desde: number;
}

// aviso de que la nube responde pero el fog dejo de subir lotes (corte de internet en la parcela).
// parametros: desde (instante en ms del ultimo lote que recibio la nube).
// retorna: una franja ambar plana que advierte que la decision mostrada puede estar desactualizada.
export function AvisoFogSinSincronizar({ desde }: PropsAvisoFogSinSincronizar) {
  return (
    <div
      role="status"
      className="mb-4 flex items-center gap-3 rounded-2xl bg-ambar px-4 py-3 text-sm font-medium text-blanco shadow-vidrio"
    >
      <History aria-hidden="true" className="h-5 w-5 shrink-0" />
      <p>
        El fog no sincroniza desde el {fechaHoraLima(desde)}. La decisión mostrada puede estar
        desactualizada; el riego se sigue decidiendo en la parcela.
      </p>
    </div>
  );
}

interface PropsEstadoError {
  titulo?: string;
  detalle: string;
  alReintentar?: () => void;
}

// tarjeta de error para cuando una consulta falla y no hay datos previos.
// parametros: titulo (encabezado opcional), detalle (explicacion) y alReintentar (accion del boton, opcional).
// retorna: una tarjeta de vidrio con icono rojo, el mensaje y el boton de reintento si corresponde.
export function EstadoError({
  titulo = "No se pudo cargar la información",
  detalle,
  alReintentar,
}: PropsEstadoError) {
  return (
    <div role="alert" className="vidrio mx-auto max-w-xl p-8 text-center">
      <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-rojo text-blanco">
        <TriangleAlert aria-hidden="true" className="h-7 w-7" />
      </span>
      <h2 className="mt-4 text-xl font-bold text-texto">{titulo}</h2>
      <p className="mt-2 text-texto-suave">{detalle}</p>
      {alReintentar && (
        <button
          type="button"
          onClick={alReintentar}
          className="mt-6 inline-flex cursor-pointer items-center gap-2 rounded-full bg-verde px-5 py-2.5 font-semibold text-blanco shadow-vidrio transition duration-200 hover:-translate-y-0.5 hover:opacity-90 active:translate-y-0"
        >
          <RotateCw aria-hidden="true" className="h-4 w-4" />
          Reintentar
        </button>
      )}
    </div>
  );
}

interface PropsEstadoVacio {
  titulo: string;
  detalle: string;
}

// tarjeta para listas sin elementos.
// parametros: titulo (encabezado) y detalle (explicacion).
// retorna: una tarjeta de vidrio con un icono neutro y el mensaje.
export function EstadoVacio({ titulo, detalle }: PropsEstadoVacio) {
  return (
    <div className="vidrio p-8 text-center">
      <span className="mx-auto flex h-14 w-14 items-center justify-center rounded-full bg-verde-claro text-verde-oscuro">
        <Inbox aria-hidden="true" className="h-7 w-7" />
      </span>
      <h2 className="mt-4 text-lg font-bold text-texto">{titulo}</h2>
      <p className="mt-1 text-texto-suave">{detalle}</p>
    </div>
  );
}

// etiqueta discreta que avisa que la pantalla usa datos de demostracion.
// parametros: ninguno.
// retorna: una pastilla pequena con el texto "datos de demostracion".
export function EtiquetaDemo() {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full bg-verde-claro px-3 py-1 text-xs font-medium whitespace-nowrap text-verde-oscuro">
      <FlaskConical aria-hidden="true" className="h-3.5 w-3.5" />
      datos de demostración
    </span>
  );
}
