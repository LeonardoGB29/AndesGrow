// rutas de la spa con tanstack router: inicio, parcela, arquitectura y alertas.
// parametros: ninguno (modulo).
// que hace: declara el arbol de rutas y carga la vista de parcela bajo demanda.
// retorna: exporta el enrutador que usa main.tsx.

import {
  createRootRoute,
  createRoute,
  createRouter,
  lazyRouteComponent,
} from "@tanstack/react-router";

import { Disposicion } from "@/components/Disposicion";
import { EsqueletoVista } from "@/components/Esqueleto";
import { Alertas } from "@/views/Alertas";
import { Arquitectura } from "@/views/Arquitectura";
import { Inicio } from "@/views/Inicio";
import { NoEncontrado } from "@/views/NoEncontrado";

const rutaRaiz = createRootRoute({
  component: Disposicion,
  notFoundComponent: NoEncontrado,
});

const rutaInicio = createRoute({
  getParentRoute: () => rutaRaiz,
  path: "/",
  component: Inicio,
});

// la vista de parcela se carga aparte porque incluye la libreria de graficos
const rutaParcela = createRoute({
  getParentRoute: () => rutaRaiz,
  path: "/parcela/$idKit",
  component: lazyRouteComponent(() => import("@/views/Parcela")),
  pendingComponent: EsqueletoVista,
});

const rutaArquitectura = createRoute({
  getParentRoute: () => rutaRaiz,
  path: "/arquitectura",
  component: Arquitectura,
});

const rutaAlertas = createRoute({
  getParentRoute: () => rutaRaiz,
  path: "/alertas",
  component: Alertas,
});

const arbolRutas = rutaRaiz.addChildren([rutaInicio, rutaParcela, rutaArquitectura, rutaAlertas]);

// enrutador de la aplicacion; usa el historial del navegador, por eso s3 debe
// devolver index.html en las rutas profundas.
export const enrutador = createRouter({
  routeTree: arbolRutas,
  defaultPreload: "intent",
  scrollRestoration: true,
});

declare module "@tanstack/react-router" {
  interface Register {
    router: typeof enrutador;
  }
}
