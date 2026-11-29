// disposicion comun de todas las vistas: fondo, navegacion y zona de contenido.
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: envuelve cada vista con el fondo, la navegacion y la transicion de entrada.
// retorna: exporta el componente Disposicion.

import { Outlet, useRouterState } from "@tanstack/react-router";

import { Fondo } from "@/components/Fondo";
import { BarraInferior, BarraSuperior } from "@/components/Navegacion";

// marco de la aplicacion que envuelve a la vista activa.
// parametros: ninguno.
// retorna: fondo, barra superior, la vista con su animacion de entrada y la barra inferior de celular.
export function Disposicion() {
  const ruta = useRouterState({ select: (estado) => estado.location.pathname });
  return (
    <div className="relative min-h-dvh">
      <Fondo />
      <BarraSuperior />
      <main className="mx-auto w-full max-w-7xl px-4 pt-5 pb-28 md:px-8 md:pt-8 md:pb-12">
        {/* la clave cambia con la ruta para repetir la animacion de entrada en cada vista */}
        <div key={ruta} className="animate-entrada">
          <Outlet />
        </div>
      </main>
      <BarraInferior />
    </div>
  );
}
