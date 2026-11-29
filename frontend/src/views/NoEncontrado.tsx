// vista para rutas que no existen.
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: explica que la direccion no existe y ofrece volver al inicio.
// retorna: exporta la vista NoEncontrado.

import { Link } from "@tanstack/react-router";
import { House } from "lucide-react";

// mensaje de pagina no encontrada con salida al inicio.
// parametros: ninguno.
// retorna: una tarjeta de vidrio con el aviso y un boton que lleva a la vista de inicio.
export function NoEncontrado() {
  return (
    <div className="vidrio mx-auto max-w-xl p-8 text-center">
      <p className="text-6xl font-extrabold text-verde">404</p>
      <h1 className="mt-2 text-xl font-bold text-texto">Esta página no existe</h1>
      <p className="mt-2 text-texto-suave">La dirección no corresponde a ninguna vista de AndesGrow.</p>
      <Link
        to="/"
        className="mt-6 inline-flex items-center gap-2 rounded-full bg-verde px-5 py-2.5 font-semibold text-blanco shadow-vidrio transition duration-200 hover:-translate-y-0.5 hover:opacity-90"
      >
        <House aria-hidden="true" className="h-4 w-4" />
        Ir al inicio
      </Link>
    </div>
  );
}
