// configuracion de vite para la spa de andesgrow.
// parametros: ninguno (vite lee este archivo al arrancar).
// que hace: activa react y tailwind, define el alias "@" hacia src y usa base "/"
//   para que las rutas profundas carguen sus recursos al publicarse en s3.
// retorna: la configuracion que usan los comandos dev, build y preview.
import { fileURLToPath, URL } from "node:url";

import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  base: "/",
  plugins: [react(), tailwindcss()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
});
