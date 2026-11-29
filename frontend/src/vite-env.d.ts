// tipos del entorno de vite para el codigo del navegador.
// parametros: ninguno (typescript lee este archivo de declaraciones).
// que hace: declara las variables de entorno que el frontend puede leer.
// retorna: nada; solo amplia los tipos de import.meta.env.
/// <reference types="vite/client" />

// variables de entorno que vite expone al codigo del navegador.
interface ImportMetaEnv {
  readonly VITE_API_BASE_URL?: string;
}

interface ImportMeta {
  readonly env: ImportMetaEnv;
}
