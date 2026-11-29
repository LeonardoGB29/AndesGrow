// bloques de espera (skeleton) que se muestran mientras cargan los datos.
// parametros: ninguno (modulo; cada componente documenta los suyos).
// que hace: dibuja bloques de vidrio con pulso que ocupan el lugar del contenido.
// retorna: exporta Esqueleto, EsqueletoVista y EsqueletoTarjetaKit.

import { unirClases } from "@/lib/formato";

interface PropsEsqueleto {
  className?: string;
}

// bloque de espera que ocupa el lugar de un contenido mientras carga.
// parametros: className (clases de tamano y forma del bloque).
// retorna: un rectangulo blanco translucido con un parpadeo suave.
export function Esqueleto({ className }: PropsEsqueleto) {
  return (
    <div
      aria-hidden="true"
      className={unirClases("animate-espera rounded-2xl bg-blanco/55", className)}
    />
  );
}

// bloque de espera mientras se descarga el codigo de una vista diferida.
// parametros: ninguno.
// retorna: un esqueleto del alto aproximado de la vista.
export function EsqueletoVista() {
  return <Esqueleto className="h-96" />;
}

// tarjeta de espera con la silueta de una tarjeta de kit.
// parametros: ninguno.
// retorna: una tarjeta de vidrio con bloques de espera para titulo, decision y medidas.
export function EsqueletoTarjetaKit() {
  return (
    <div className="vidrio p-5" role="status" aria-label="Cargando parcela">
      <Esqueleto className="h-6 w-2/5" />
      <Esqueleto className="mt-4 h-28 w-full" />
      <div className="mt-4 grid grid-cols-2 gap-3">
        <Esqueleto className="h-16" />
        <Esqueleto className="h-16" />
        <Esqueleto className="h-16" />
        <Esqueleto className="h-16" />
      </div>
      <Esqueleto className="mt-4 h-5 w-3/5" />
    </div>
  );
}
