/* =====================================================================
   EMATEL · gráficos "Antes y después de la caldera"
   (includes/antes_despues.html). Cada barra gris es el mes antes de la
   puesta en marcha y la de color el mismo mes después.
   Requiere graficos.js y {{ antes_despues|json_script:"antes-despues" }}.
   ===================================================================== */
(() => {
  'use strict';
  const G = window.EMATEL_GRAFICOS;
  const datos = window.EMATEL.leerJSON('antes-despues');
  const lienzoGas = document.getElementById('graficoAdGas');
  if (!G || !datos || datos.estado !== 'ok' || !lienzoGas) return;

  const panel = lienzoGas.closest('[data-panel]');
  let listo = false;

  // "Jun 25→26" para que se vea qué años se comparan.
  const etiquetas = datos.pares.map((p) => `${p.mes} ${String(p.anio_antes).slice(2)}→${String(p.anio_despues).slice(2)}`);

  function grafico(lienzo, medida, color, unidad) {
    const opciones = G.opciones(unidad);
    // Chart.js ubica las barras según "order": "Antes" a la izquierda.
    const antes = { ...G.barras('Antes', datos.pares.map((p) => p[medida][0]), color, false), order: 1 };
    const despues = { ...G.barras('Después', datos.pares.map((p) => p[medida][1]), color, true), order: 2 };
    opciones.scales.x.ticks.autoSkip = false;
    new Chart(lienzo, {
      type: 'bar',
      data: {
        labels: etiquetas,
        datasets: [antes, despues],
      },
      options: opciones,
    });
  }

  function iniciar() {
    if (listo || (panel && panel.hidden)) return;
    listo = true;
    grafico(lienzoGas, 'gas', G.colores.gas, 'm³');
    const lienzoCosto = document.getElementById('graficoAdCosto');
    if (lienzoCosto) grafico(lienzoCosto, 'costo', G.colores.cost, '$');
  }

  iniciar();
  document.addEventListener('pestana:mostrada', () => iniciar());
})();
