// punto de entrada de la spa: monta react con el cliente de consultas y el enrutador.
// parametros: ninguno (vite carga este archivo desde index.html).
// que hace: crea el cliente de consultas y monta la aplicacion con el enrutador en el elemento #raiz.
// retorna: nada; el efecto es dejar la aplicacion montada en la pagina.

import "@fontsource-variable/inter";
import "./styles.css";

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

import { enrutador } from "@/router";

// networkMode "always" hace que una consulta sin internet falle en vez de quedar en pausa,
// asi la interfaz puede avisar "sin conexion con la nube" y conservar los ultimos datos
const clienteConsultas = new QueryClient({
  defaultOptions: {
    queries: { networkMode: "always", staleTime: 5_000, retryDelay: 1_000 },
  },
});

const raiz = document.getElementById("raiz");
if (raiz === null) throw new Error("falta el elemento #raiz en index.html");

createRoot(raiz).render(
  <StrictMode>
    <QueryClientProvider client={clienteConsultas}>
      <RouterProvider router={enrutador} />
    </QueryClientProvider>
  </StrictMode>,
);
