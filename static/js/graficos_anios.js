/* =====================================================================
   EMATEL · gráficos de agua, gas y costo con selector de dos años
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

    // Línea vertical en la fecha de puesta en marcha de la caldera, cuando
    // uno de los dos años mostrados es el de la instalación.
    const ad = window.EMATEL.leerJSON('antes-despues');
    const inicio = ad && ad.fecha ? new Date(`${ad.fecha}T12:00:00`) : null;
    const marca = {
      id: 'puestaEnMarcha',
      beforeDatasetsDraw(chart) {
        if (!inicio) return;
        const anio = inicio.getFullYear();
        const enA = Number(selA.value) === anio;
        if (!enA && Number(selB.value) !== anio) return;
        const x = chart.scales.x;
        const diasMes = new Date(anio, inicio.getMonth() + 1, 0).getDate();
        const fraccion = (inicio.getDate() - 1) / diasMes;
        const px = x.getPixelForValue(inicio.getMonth()) + (fraccion - 0.5) * (x.width / 12);
        const { top, bottom } = chart.chartArea;
        const ctx = chart.ctx;
        const color = enA ? G.colores.marca : G.colores.prev;
        ctx.save();
        ctx.strokeStyle = color;
        ctx.lineWidth = 1.5;
        ctx.setLineDash([4, 3]);
        ctx.beginPath();
        ctx.moveTo(px, top);
        ctx.lineTo(px, bottom);
        ctx.stroke();
        ctx.setLineDash([]);
        ctx.fillStyle = color;
        ctx.font = `600 11px ${Chart.defaults.font.family}`;
        const texto = `Puesta en marcha${enA ? '' : ` ${anio}`}`;
        const ancho = ctx.measureText(texto).width;
        ctx.textAlign = px + ancho / 2 > chart.chartArea.right ? 'right' : px - ancho / 2 < chart.chartArea.left ? 'left' : 'center';
        ctx.textBaseline = 'top';
        ctx.fillText(texto, px, top - 16);
        ctx.restore();
      },
    };

    // Espacio arriba para la etiqueta de la marca.
    const opciones = (unidad) => ({ ...G.opciones(unidad), layout: { padding: { top: inicio ? 18 : 0 } } });

    const gAgua = new Chart(lienzo, { type: 'bar', data: { labels: G.MESES, datasets: [] }, options: opciones(), plugins: [marca] });
    const gGas = new Chart(document.getElementById('graficoGas'), { type: 'line', data: { labels: G.MESES, datasets: [] }, options: opciones(), plugins: [marca] });
    const lienzoCosto = document.getElementById('graficoCosto');
    const gCosto = lienzoCosto && new Chart(lienzoCosto, { type: 'bar', data: { labels: G.MESES, datasets: [] }, options: opciones('$'), plugins: [marca] });
    const totalAgua = document.getElementById('totalAgua');
    const totalGas = document.getElementById('totalGas');
    const totalCosto = document.getElementById('totalCosto');
    const sinCosto = Array(12).fill(null);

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

      if (gCosto) {
        const cA = A.cost || sinCosto, cB = B.cost || sinCosto;
        gCosto.data.datasets = [G.barras(`Costo ${a}`, cA, G.colores.cost, true)];
        if (a !== b) gCosto.data.datasets.push(G.barras(`Costo ${b}`, cB, G.colores.cost, false));
        gCosto.update();
        totalCosto.textContent = `$${G.pesos.format(G.suma(cA))} en ${a}`;
      }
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
