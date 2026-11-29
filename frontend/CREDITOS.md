# Créditos del frontend

## Imágenes

| Archivo | Autor | Origen | Licencia |
|---|---|---|---|
| `public/img/fondo-campo.svg` | Equipo AndesGrow | Ilustración propia (campo con surcos, colinas y hojas) | Obra propia del equipo AndesGrow, uso libre dentro del proyecto |
| `public/img/icono.svg` | Equipo AndesGrow | Ilustración propia (hoja) | Obra propia del equipo AndesGrow, uso libre dentro del proyecto |

No se usan fotografías de terceros: el fondo es una ilustración SVG propia
hecha solo con los colores planos de la paleta.

### Cómo reemplazar el fondo por una fotografía

1. Elegir una foto de campo agrícola u hojas con licencia libre (por ejemplo en
   Unsplash o Pexels) y exportarla como JPG optimizado de menos de 400 KB.
2. Guardarla en `public/img/`, por ejemplo como `fondo-campo.jpg`.
3. Cambiar la ruta de la imagen en `src/components/Fondo.tsx`. La capa verde
   plana semitransparente que va encima no necesita cambios.
4. Añadir a la tabla de arriba el autor, la URL de la página de la foto y su
   licencia.

## Tipografía e iconos

| Recurso | Autor | Origen | Licencia |
|---|---|---|---|
| Inter Variable | Rasmus Andersson | paquete `@fontsource-variable/inter` (autoalojada, sin CDN) | SIL Open Font License 1.1 |
| Lucide | Colaboradores de Lucide | paquete `lucide-react` | ISC |
