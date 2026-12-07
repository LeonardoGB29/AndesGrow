// fondo de la aplicacion: es el unico lugar que referencia la imagen de public/img.
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: pone la imagen de campo y la capa verde plana detras de toda la aplicacion.
// retorna: exporta el componente Fondo.

// fondo fijo de la aplicacion: imagen de campo con una capa verde plana encima.
// parametros: ninguno.
// retorna: dos capas fijas detras del contenido; la imagen se reemplaza en public/img/fondo-campo.svg.
export function Fondo() {
  return (
    <div aria-hidden="true" className="pointer-events-none fixed inset-0 -z-10">
      <div className="absolute inset-0 bg-[url('/img/fondo-campo.svg')] bg-cover bg-center" />
      <div className="absolute inset-0 bg-verde-oscuro/61" />
    </div>
  );
}
