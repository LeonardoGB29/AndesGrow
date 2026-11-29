// numero con animacion corta al cambiar de valor.
// parametros: ninguno (modulo; el componente documenta los suyos).
// que hace: interpola entre el valor anterior y el nuevo, salvo que se pida menos movimiento.
// retorna: exporta el componente NumeroAnimado.

import { useEffect, useRef, useState } from "react";

interface PropsNumeroAnimado {
  valor: number | null;
  decimales?: number;
}

const DURACION_MS = 450;

// indica si la persona pidio reducir el movimiento en su sistema.
// parametros: ninguno.
// retorna: verdadero si prefers-reduced-motion esta activo.
function prefiereMenosMovimiento(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

// curva de salida suave para la animacion del numero.
// parametros: avance (progreso lineal de 0 a 1).
// retorna: progreso suavizado de 0 a 1.
function suavizar(avance: number): number {
  return 1 - (1 - avance) ** 3;
}

// numero que cambia con una animacion corta cuando llega un valor nuevo.
// parametros: valor (numero a mostrar o null si no hay dato) y decimales (por defecto 1).
// retorna: el numero formateado, o "sin dato" si el valor es null.
// efectos: usa requestAnimationFrame durante 450 ms; no anima si se pidio menos movimiento.
export function NumeroAnimado({ valor, decimales = 1 }: PropsNumeroAnimado) {
  const [mostrado, setMostrado] = useState(valor);
  const previo = useRef(valor);

  useEffect(() => {
    const desde = previo.current;
    previo.current = valor;
    if (valor === null || desde === null || desde === valor || prefiereMenosMovimiento()) {
      setMostrado(valor);
      return;
    }
    const inicio = performance.now();
    let cuadro = 0;
    // avanza un cuadro de la animacion.
    // parametros: instante (marca de tiempo del cuadro en ms).
    // retorna: nada; actualiza el numero mostrado y pide el siguiente cuadro si falta.
    const avanzar = (instante: number): void => {
      const avance = Math.min(1, (instante - inicio) / DURACION_MS);
      setMostrado(desde + (valor - desde) * suavizar(avance));
      if (avance < 1) cuadro = requestAnimationFrame(avanzar);
    };
    cuadro = requestAnimationFrame(avanzar);
    return () => cancelAnimationFrame(cuadro);
  }, [valor]);

  if (mostrado === null) return <span className="text-base font-semibold">sin dato</span>;
  return <span className="tabular-nums">{mostrado.toFixed(decimales)}</span>;
}
