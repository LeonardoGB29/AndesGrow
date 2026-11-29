// encabezado comun de las vistas.
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: muestra el titulo de la vista, su descripcion y los controles que reciba.
// retorna: exporta el componente EncabezadoVista.

import type { ReactNode } from "react";

interface PropsEncabezadoVista {
  titulo: string;
  descripcion: string;
  children?: ReactNode;
}

// encabezado comun de las vistas, en blanco sobre el fondo verde.
// parametros: titulo (nombre de la vista), descripcion (linea de apoyo) y children (controles a la derecha).
// retorna: el bloque de titulo con sus controles opcionales.
export function EncabezadoVista({ titulo, descripcion, children }: PropsEncabezadoVista) {
  return (
    <header className="mb-5 flex flex-wrap items-end justify-between gap-3 md:mb-7">
      <div>
        <h1 className="text-2xl font-bold tracking-tight text-blanco md:text-4xl">{titulo}</h1>
        <p className="mt-1 text-sm text-verde-claro md:text-lg">{descripcion}</p>
      </div>
      {children}
    </header>
  );
}
