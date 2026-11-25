/* =====================================================================
   EMATEL · gráficos de agua y gas con selector de dos años
   (includes/consumo_grafico.html). Lo usan la ficha del cliente del
   admin y "Mi consumo". Requiere graficos.js y el bloque
   {{ series|json_script:"series-consumo" }}.
   Si está dentro de una pestaña, se dibuja cuando esa pestaña se muestra.
   ===================================================================== */
(() => {
  'use strict';
  const G = window.EMATEL_GRAFICOS;
  const series = window.EMATEL.leerJSON('series-consumo') || {};
  const anios = Object.keys(series).map(Number).sort((a, b) => b - a);
  const lienzo = document.getElementById('graficoAgua');
  if (!G || !anios.length || !lienzo) return;

  const panel = lienzo.closest('[data-panel]');
  let listo = false;

  function iniciar() {
    if (listo || (panel && panel.hidden)) return;
    listo = true;

    const selA = document.getElementById('anioA');
    const selB = document.getElementById('anioB');
    anios.forEach((a) => { selA.add(new Option(a, a)); selB.add(new Option(a, a)); });
    selA.value = anios[0];
    selB.value = anios[1] ?? anios[0];

    const gAgua = new Chart(lienzo, { type: 'bar', data: { labels: G.MESES, datasets: [] }, options: G.opciones() });
    const gGas = new Chart(document.getElementById('graficoGas'), { type: 'line', data: { labels: G.MESES, datasets: [] }, options: G.opciones() });
    const totalAgua = document.getElementById('totalAgua');
    const totalGas = document.getElementById('totalGas');

    function actualizar() {
      const a = Number(selA.value), b = Number(selB.value);
      const A = series[a], B = series[b];

      gAgua.data.datasets = [G.barras(`Agua ${a}`, A.water, G.colores.water, true)];
      gGas.data.datasets = [G.linea(`Gas ${a}`, A.gas, G.colores.gas, true)];
      if (a !== b) {
        gAgua.data.datasets.push(G.barras(`Agua ${b}`, B.water, G.colores.water, false));
        gGas.data.datasets.push(G.linea(`Gas ${b}`, B.gas, G.colores.gas, false));
      }
      gAgua.update();
      gGas.update();

      totalAgua.textContent = `${G.numero.format(G.suma(A.water))} m³ en ${a}`;
      totalGas.textContent = `${G.numero.format(G.suma(A.gas))} m³ en ${a}`;
    }

    selA.addEventListener('change', actualizar);
    selB.addEventListener('change', actualizar);
    document.getElementById('intercambiarAnios').addEventListener('click', () => {
      [selA.value, selB.value] = [selB.value, selA.value];
      actualizar();
    });
    actualizar();
  }

  iniciar();
  document.addEventListener('pestana:mostrada', () => iniciar());
})();
