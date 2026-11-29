/* =====================================================================
   EMATEL · "Subir boletas" en el modal Registrar consumo
   (includes/modal_consumo.html). Tres pasos:
   1) elegir uno o más archivos (PDF o fotos);
   2) la IA los lee (servidor) y aparecen tarjetas editables, una por mes;
   3) "Guardar" envía lo revisado y los mismos archivos para adjuntarlos.
   ===================================================================== */
(() => {
  'use strict';
  const modal = document.getElementById('modalConsumo');
  const panel = modal && modal.querySelector('[data-modo-panel="boletas"]');
  if (!panel) return;

  const $ = (sel) => panel.querySelector(sel);
  const MAX_ARCHIVOS = 12;
  const MAX_BYTES = 10 * 1024 * 1024;
  const TIPOS = /\.(pdf|jpe?g|png|webp)$/i;
  const MESES = [['ene', 'Enero'], ['feb', 'Febrero'], ['mar', 'Marzo'], ['abr', 'Abril'], ['may', 'Mayo'], ['jun', 'Junio'],
    ['jul', 'Julio'], ['ago', 'Agosto'], ['sep', 'Septiembre'], ['oct', 'Octubre'], ['nov', 'Noviembre'], ['dic', 'Diciembre']];
  // Campos editables de cada tarjeta: [campo, etiqueta, tipo, importante]
  const CAMPOS = [
    ['m3_gas', 'Gas (m³)', 'number', true],
    ['m3_water', 'Agua (m³)', 'number', false],
    ['cost', 'Costo ($)', 'number', true],
    ['boleta_numero', 'N° boleta', 'text', false],
    ['periodo_desde', 'Periodo desde', 'date', true],
    ['periodo_hasta', 'Periodo hasta', 'date', false],
    ['fecha_emision', 'Emisión', 'date', false],
  ];

  const entrada = $('[data-bentrada]');
  const zona = $('[data-bzona]');
  const lista = $('[data-blista]');
  const bLeer = $('[data-bleer]');
  const bGuardar = $('[data-bguardar]');
  const bVolver = $('[data-bvolver]');
  let archivos = [];
  let lectura = null;

  const kb = (n) => (n > 1024 * 1024 ? `${(n / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

  function paso(nombre) {
    panel.querySelectorAll('[data-bpaso]').forEach((p) => { p.hidden = p.dataset.bpaso !== nombre; });
    bLeer.hidden = nombre !== 'elegir';
    bGuardar.hidden = nombre !== 'revisar';
    bVolver.hidden = nombre !== 'revisar';
  }

  function error(texto) {
    const caja = $('[data-berror]');
    caja.hidden = !texto;
    caja.querySelector('div').textContent = texto || '';
  }

  /* ------------------------------------------------ 1. Elegir archivos */
  function agregar(nuevos) {
    error('');
    for (const f of nuevos) {
      if (!TIPOS.test(f.name)) { error(`«${f.name}» no es PDF ni imagen (JPG, PNG o WEBP).`); continue; }
      if (f.size > MAX_BYTES) { error(`«${f.name}» pesa más de 10 MB.`); continue; }
      if (archivos.some((a) => a.name === f.name && a.size === f.size)) continue;
      if (archivos.length >= MAX_ARCHIVOS) { error(`Puedes subir hasta ${MAX_ARCHIVOS} archivos a la vez.`); break; }
      archivos.push(f);
    }
    pintarLista();
  }

  function pintarLista() {
    lista.innerHTML = '';
    archivos.forEach((f, i) => {
      const li = document.createElement('li');
      const icono = document.createElement('i');
      icono.className = /\.pdf$/i.test(f.name) ? 'fas fa-file-pdf' : 'fas fa-file-image';
      const nombre = document.createElement('span');
      nombre.className = 'nombre';
      nombre.textContent = f.name;
      const peso = document.createElement('span');
      peso.className = 'muted';
      peso.textContent = kb(f.size);
      const quitar = document.createElement('button');
      quitar.type = 'button';
      quitar.className = 'btn btn-sm btn-icon btn-ghost';
      quitar.setAttribute('aria-label', `Quitar ${f.name}`);
      quitar.innerHTML = '<i class="fas fa-xmark"></i>';
      quitar.addEventListener('click', () => { archivos.splice(i, 1); pintarLista(); });
      li.append(icono, nombre, peso, quitar);
      lista.appendChild(li);
    });
    bLeer.disabled = !archivos.length;
    bLeer.querySelector('span').textContent = archivos.length > 1 ? `Leer ${archivos.length} archivos` : 'Leer boleta';
  }

  entrada.addEventListener('change', () => { agregar(Array.from(entrada.files)); entrada.value = ''; });
  ['dragenter', 'dragover'].forEach((ev) => zona.addEventListener(ev, (e) => { e.preventDefault(); zona.classList.add('is-over'); }));
  ['dragleave', 'drop'].forEach((ev) => zona.addEventListener(ev, () => zona.classList.remove('is-over')));
  zona.addEventListener('drop', (e) => { e.preventDefault(); agregar(Array.from(e.dataTransfer.files)); });

  function formulario(extra = {}) {
    const fd = new FormData();
    archivos.forEach((f) => fd.append('archivo', f));
    fd.append('csrfmiddlewaretoken', window.EMATEL.csrf());
    if (modal.dataset.userId) fd.append('user_id', modal.dataset.userId);
    Object.entries(extra).forEach(([k, v]) => fd.append(k, v));
    return fd;
  }

  async function enviar(url, fd) {
    const r = await fetch(url, { method: 'POST', body: fd, headers: { 'X-CSRFToken': window.EMATEL.csrf() }, credentials: 'same-origin' });
    let datos = null;
    try { datos = await r.json(); } catch (_) { /* sin JSON */ }
    if (!r.ok) throw new Error((datos && datos.error) || `Error del servidor (${r.status}).`);
    return datos;
  }

  /* ------------------------------------------------------ 2. Leer (IA) */
  bLeer.addEventListener('click', async () => {
    error('');
    paso('leyendo');
    try {
      lectura = await enviar(panel.dataset.leerUrl, formulario());
      pintarRevision();
      paso('revisar');
    } catch (e) {
      paso('elegir');
      error(e.message);
    }
  });

  bVolver.addEventListener('click', () => { error(''); paso('elegir'); });

  /* --------------------------------------------------- Revisión editable */
  function campo(tarjeta, fila, [nombre, etiqueta, tipo, importante]) {
    const caja = document.createElement('label');
    caja.className = 'field';
    const texto = document.createElement('span');
    texto.className = 'label';
    texto.textContent = etiqueta;
    const input = document.createElement('input');
    input.className = 'input';
    input.type = tipo;
    input.dataset.campo = nombre;
    if (tipo === 'number') { input.step = 'any'; input.min = '0'; }
    const valor = fila[nombre];
    input.value = valor === null || valor === undefined ? '' : valor;
    const marcar = () => caja.classList.toggle('falta', importante && input.value === '' &&
      !(nombre === 'm3_gas' && tarjeta.querySelector('[data-campo=m3_water]')?.value));
    input.addEventListener('input', marcar);
    caja.append(texto, input);
    setTimeout(marcar);
    return caja;
  }

  function tarjeta(fila, i) {
    const t = document.createElement('article');
    t.className = 'lectura-fila';
    t.dataset.indice = i;

    const cabeza = document.createElement('div');
    cabeza.className = 'lectura-cabeza';
    const mes = document.createElement('select');
    mes.className = 'input';
    mes.dataset.campo = 'month';
    mes.add(new Option('Mes…', ''));
    MESES.forEach(([v, n]) => mes.add(new Option(n, v)));
    mes.value = fila.month || '';
    const anio = document.createElement('input');
    anio.className = 'input anio';
    anio.type = 'number';
    anio.dataset.campo = 'year';
    anio.min = '2000'; anio.max = '2100';
    anio.value = fila.year || '';
    const estado = document.createElement('span');
    estado.className = fila.existe ? 'badge badge-warn' : 'badge badge-ok';
    estado.textContent = fila.month ? (fila.existe ? 'Ya cargado' : 'Nuevo') : 'Elige el mes';
    const cambio = () => { estado.className = 'badge badge-info'; estado.textContent = 'Mes cambiado'; };
    mes.addEventListener('change', cambio);
    anio.addEventListener('change', cambio);
    const quitar = document.createElement('button');
    quitar.type = 'button';
    quitar.className = 'btn btn-sm btn-ghost ml-auto';
    quitar.innerHTML = '<i class="fas fa-trash-can"></i> No guardar';
    quitar.addEventListener('click', () => { t.remove(); actualizarGuardar(); });
    cabeza.append(mes, anio, estado, quitar);

    const origen = document.createElement('p');
    origen.className = 'lectura-origen muted';
    const servicios = (fila.servicios || []).map((s) => ({ gas: 'Gas', agua: 'Agua' }[s] || s)).join(' + ');
    origen.textContent = [fila.empresa, servicios, fila.archivos.map((a) => lectura.archivos[a]).join(', ')]
      .filter(Boolean).join(' · ');

    const grilla = document.createElement('div');
    grilla.className = 'form-grid lectura-campos';
    CAMPOS.forEach((c) => grilla.appendChild(campo(t, fila, c)));

    t.append(cabeza, origen, grilla);
    if (fila.dudas && fila.dudas.length) {
      const dudas = document.createElement('ul');
      dudas.className = 'lectura-dudas';
      fila.dudas.forEach((d) => { const li = document.createElement('li'); li.textContent = d; dudas.appendChild(li); });
      t.appendChild(dudas);
    }
    return t;
  }

  function pintarRevision() {
    const contenedor = $('[data-bfilas]');
    contenedor.innerHTML = '';
    lectura.filas.forEach((f, i) => contenedor.appendChild(tarjeta(f, i)));
    if (!lectura.filas.length) {
      contenedor.innerHTML = '<div class="empty-state"><i class="fas fa-circle-question"></i>No se encontraron boletas en los archivos. Prueba con una foto más nítida o usa la opción Manual.</div>';
    }

    const noLeidos = $('[data-bnoleidos]');
    noLeidos.hidden = !lectura.no_leidos.length;
    noLeidos.querySelector('div').textContent = lectura.no_leidos.length
      ? `No parecen boletas y no se guardarán: ${lectura.no_leidos.join(', ')}.` : '';

    const pregunta = $('[data-bpregunta]');
    pregunta.hidden = !lectura.existentes;
    $('[data-bpregunta-texto]').textContent = lectura.existentes === 1
      ? 'Uno de estos meses ya está cargado. ¿Qué hacemos con él?'
      : `${lectura.existentes} de estos meses ya están cargados. ¿Qué hacemos con ellos?`;
    actualizarGuardar();
  }

  function actualizarGuardar() {
    const n = panel.querySelectorAll('.lectura-fila').length;
    bGuardar.disabled = n === 0;
    bGuardar.querySelector('span').textContent = n === 1 ? 'Guardar 1 mes' : `Guardar ${n} meses`;
  }

  /* --------------------------------------------------------- 3. Guardar */
  function filasRevisadas() {
    return Array.from(panel.querySelectorAll('.lectura-fila')).map((t) => {
      const fila = { ...lectura.filas[Number(t.dataset.indice)] };
      t.querySelectorAll('[data-campo]').forEach((input) => {
        const v = input.value.trim();
        fila[input.dataset.campo] = v === '' ? null : v;
      });
      delete fila.dudas; delete fila.month_label; delete fila.existe; delete fila.servicios; delete fila.empresa;
      return fila;
    });
  }

  bGuardar.addEventListener('click', async () => {
    error('');
    const filas = filasRevisadas();
    const sinMes = filas.findIndex((f) => !f.month || !f.year);
    if (sinMes >= 0) { error('Elige el mes y el año de todas las boletas.'); return; }
    const marcado = panel.querySelector('input[name=modo_boletas]:checked');
    bGuardar.disabled = true;
    const texto = bGuardar.querySelector('span');
    const original = texto.textContent;
    texto.textContent = 'Guardando…';
    try {
      await enviar(panel.dataset.guardarUrl, formulario({
        filas: JSON.stringify(filas),
        modo: marcado ? marcado.value : 'solo_nuevos',
      }));
      location.hash = 'registros';
      location.reload();
    } catch (e) {
      error(e.message);
      texto.textContent = original;
      bGuardar.disabled = false;
    }
  });

  paso('elegir');
})();
