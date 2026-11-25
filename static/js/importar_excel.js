/* =====================================================================
   EMATEL · modal "Registrar consumo": opciones Manual / Cargar Excel
   (includes/modal_consumo.html). La carga de Excel va en dos pasos:
   1) se sube el archivo y el servidor devuelve la vista previa sin guardar;
   2) "Confirmar" lo sube otra vez con el modo elegido y se guarda.
   ===================================================================== */
(() => {
  'use strict';
  const modal = document.getElementById('modalConsumo');
  if (!modal) return;

  const $ = (sel) => modal.querySelector(sel);
  const numero = new Intl.NumberFormat('es-CL', { maximumFractionDigits: 2 });
  const pesos = new Intl.NumberFormat('es-CL', { maximumFractionDigits: 0 });

  /* --------------------------------------------------------- Modos */
  const botonesModo = modal.querySelectorAll('[data-modo]');
  function mostrarModo(modo) {
    botonesModo.forEach((b) => {
      const activo = b.dataset.modo === modo;
      b.classList.toggle('is-active', activo);
      b.setAttribute('aria-selected', activo ? 'true' : 'false');
    });
    modal.querySelectorAll('[data-modo-panel]').forEach((p) => { p.hidden = p.dataset.modoPanel !== modo; });
  }
  botonesModo.forEach((b) => b.addEventListener('click', () => mostrarModo(b.dataset.modo)));

  /* --------------------------------------------------------- Excel */
  const entrada = $('[data-archivo]');
  const zona = $('[data-dropzone]');
  const confirmar = $('[data-confirmar]');
  const textoConfirmar = confirmar.querySelector('span');
  let archivo = null;
  let previa = null;

  function paso(nombre) {
    modal.querySelectorAll('[data-paso]').forEach((p) => { p.hidden = p.dataset.paso !== nombre; });
  }

  function mostrarError(texto) {
    const caja = $('[data-error]');
    caja.hidden = !texto;
    caja.querySelector('div').textContent = texto || '';
  }

  function datosEnvio(extra = {}) {
    const fd = new FormData();
    fd.append('archivo', archivo);
    fd.append('csrfmiddlewaretoken', window.EMATEL.csrf());
    if (modal.dataset.userId) fd.append('user_id', modal.dataset.userId);
    Object.entries(extra).forEach(([k, v]) => fd.append(k, v));
    return fd;
  }

  async function enviar(fd) {
    const r = await fetch(modal.dataset.importarUrl, {
      method: 'POST', body: fd, headers: { 'X-CSRFToken': window.EMATEL.csrf() }, credentials: 'same-origin',
    });
    let datos = null;
    try { datos = await r.json(); } catch (_) { /* respuesta no JSON */ }
    if (!r.ok) throw new Error((datos && datos.error) || `Error del servidor (${r.status}).`);
    return datos;
  }

  function reiniciar() {
    archivo = null;
    previa = null;
    entrada.value = '';
    confirmar.disabled = true;
    textoConfirmar.textContent = 'Confirmar carga';
    mostrarError('');
    paso('elegir');
  }

  async function elegir(file) {
    if (!file) return;
    archivo = file;
    mostrarError('');
    paso('cargando');
    try {
      previa = await enviar(datosEnvio());
      pintarPrevia();
      paso('previa');
    } catch (e) {
      reiniciar();
      mostrarError(e.message);
    }
  }

  const COLUMNAS = [
    ['m3_water', 'Agua (m³)', (v) => numero.format(v)],
    ['m3_gas', 'Gas (m³)', (v) => numero.format(v)],
    ['cost', 'Costo', (v) => `$${pesos.format(v)}`],
    ['boleta_numero', 'N° boleta', (v) => v],
  ];
  const fechaCorta = (iso) => (iso ? iso.split('-').reverse().slice(0, 2).join('/') : '');

  function celda(fila, texto, clase) {
    const td = document.createElement('td');
    if (clase) td.className = clase;
    td.textContent = texto;
    fila.appendChild(td);
    return td;
  }

  function pintarPrevia() {
    const campos = new Set(previa.campos.map((c) => c.campo));
    const columnas = COLUMNAS.filter(([c]) => campos.has(c));
    const conPeriodo = campos.has('periodo_desde') || campos.has('periodo_hasta');

    $('[data-nombre]').textContent = archivo.name;
    $('[data-detalle]').textContent = ` · hoja «${previa.hoja}»`;
    $('[data-conteo]').innerHTML = '';
    [
      ['fa-calendar', `${previa.total} mes${previa.total === 1 ? '' : 'es'} en el archivo`],
      ['fa-circle-plus', `${previa.nuevos} nuevo${previa.nuevos === 1 ? '' : 's'}`],
      ['fa-clock-rotate-left', `${previa.existentes} ya cargado${previa.existentes === 1 ? '' : 's'}`],
    ].forEach(([icono, texto]) => {
      const chip = document.createElement('span');
      chip.className = 'chip';
      chip.innerHTML = `<i class="fas ${icono}"></i>`;
      chip.append(texto);
      $('[data-conteo]').appendChild(chip);
    });

    const avisos = $('[data-avisos]');
    avisos.hidden = !previa.errores.length;
    if (previa.errores.length) {
      const caja = avisos.querySelector('div');
      caja.innerHTML = '';
      const titulo = document.createElement('strong');
      titulo.textContent = `${previa.errores.length} fila${previa.errores.length === 1 ? '' : 's'} no se cargará${previa.errores.length === 1 ? '' : 'n'}:`;
      const lista = document.createElement('ul');
      previa.errores.slice(0, 8).forEach((t) => { const li = document.createElement('li'); li.textContent = t; lista.appendChild(li); });
      if (previa.errores.length > 8) { const li = document.createElement('li'); li.textContent = `y ${previa.errores.length - 8} más…`; lista.appendChild(li); }
      caja.append(titulo, lista);
    }

    const pregunta = $('[data-pregunta]');
    pregunta.hidden = !previa.existentes;
    $('[data-pregunta-texto]').textContent =
      `${previa.existentes} de estos meses ya están cargados. ¿Qué hacemos con ellos?`;
    modal.querySelector('input[name=modo_importar][value=solo_nuevos]').checked = true;

    const cabecera = $('[data-cabecera]');
    cabecera.innerHTML = '';
    const tr = document.createElement('tr');
    ['Mes', ...columnas.map((c) => c[1]), ...(conPeriodo ? ['Periodo'] : [])].forEach((t, i) => {
      const th = document.createElement('th');
      th.textContent = t;
      if (i > 0 && i <= columnas.length && columnas[i - 1][0] !== 'boleta_numero') th.className = 'num';
      tr.appendChild(th);
    });
    cabecera.appendChild(tr);

    const cuerpo = $('[data-cuerpo]');
    cuerpo.innerHTML = '';
    previa.filas.forEach((f) => {
      const fila = document.createElement('tr');
      const mes = celda(fila, `${f.month_label} ${f.year} `, 'strong');
      const estado = document.createElement('span');
      estado.className = f.existe ? 'badge badge-warn' : 'badge badge-ok';
      estado.textContent = f.existe ? 'Ya cargado' : 'Nuevo';
      mes.appendChild(estado);
      columnas.forEach(([c, , formato]) => {
        const v = f[c];
        celda(fila, v === null || v === undefined || v === '' ? '—' : formato(v), c === 'boleta_numero' ? 'muted' : 'num');
      });
      if (conPeriodo) celda(fila, [fechaCorta(f.periodo_desde), fechaCorta(f.periodo_hasta)].filter(Boolean).join(' – ') || '—', 'muted');
      fila.dataset.existe = f.existe ? '1' : '';
      cuerpo.appendChild(fila);
    });
    actualizarConfirmar();
  }

  function modoElegido() {
    const marcado = modal.querySelector('input[name=modo_importar]:checked');
    return marcado ? marcado.value : 'solo_nuevos';
  }

  function actualizarConfirmar() {
    if (!previa) return;
    const reemplazar = modoElegido() === 'reemplazar';
    const n = reemplazar ? previa.total : previa.nuevos;
    confirmar.disabled = n === 0;
    textoConfirmar.textContent = n === 0
      ? 'No hay meses nuevos'
      : `Cargar ${n} mes${n === 1 ? '' : 'es'}`;
    modal.querySelectorAll('[data-cuerpo] tr').forEach((fila) => {
      fila.classList.toggle('is-omitida', !reemplazar && fila.dataset.existe === '1');
    });
  }

  modal.querySelectorAll('input[name=modo_importar]').forEach((r) => r.addEventListener('change', actualizarConfirmar));
  entrada.addEventListener('change', () => elegir(entrada.files[0]));
  $('[data-cambiar]').addEventListener('click', () => { reiniciar(); entrada.click(); });

  ['dragenter', 'dragover'].forEach((ev) => zona.addEventListener(ev, (e) => { e.preventDefault(); zona.classList.add('is-over'); }));
  ['dragleave', 'drop'].forEach((ev) => zona.addEventListener(ev, () => zona.classList.remove('is-over')));
  zona.addEventListener('drop', (e) => { e.preventDefault(); elegir(e.dataTransfer.files[0]); });

  confirmar.addEventListener('click', async () => {
    if (!archivo || !previa) return;
    confirmar.disabled = true;
    textoConfirmar.textContent = 'Guardando…';
    mostrarError('');
    try {
      await enviar(datosEnvio({ confirmar: '1', modo: modoElegido() }));
      // El mensaje de resultado lo deja el servidor para la próxima página.
      location.hash = 'registros';
      location.reload();
    } catch (e) {
      mostrarError(e.message);
      actualizarConfirmar();
    }
  });
})();
