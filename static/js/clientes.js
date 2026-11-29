/* =====================================================================
   EMATEL · modal para editar un cliente
   Se usa en el listado (admin/clientes.html) y en la ficha (admin/cliente.html).
   Botones: <button class="js-editar" data-id="ID">, con las fichas en
   {{ fichas|json_script:"fichas-usuarios" }}.
   ===================================================================== */
(() => {
  'use strict';
  const { csrf, leerJSON, abrirModal } = window.EMATEL;
  const fichas = leerJSON('fichas-usuarios') || {};

  /* --------------------------- Modal de edición ------------------------ */
  const modalEditar = document.getElementById('modalEditar');
  const form = document.getElementById('formEditar');
  const boton = document.getElementById('btnGuardarEdicion');
  const errorGeneral = document.getElementById('e-error');
  const CAMPOS = ['username', 'email', 'role', 'location', 'external_id', 'manager_name', 'phone', 'address', 'link', 'fecha_puesta_marcha'];
  let urlEdicion = null;

  function limpiarErrores() {
    form.querySelectorAll('[data-error]').forEach((e) => (e.textContent = ''));
    form.querySelectorAll('.field').forEach((f) => f.classList.remove('has-error'));
    errorGeneral.classList.add('hidden');
  }

  function mostrarEdicion(f, foco = 'username') {
    limpiarErrores();
    urlEdicion = f.edit_url;
    CAMPOS.forEach((c) => (form.elements[c].value = f[c] || ''));
    form.elements.is_active.value = f.is_active ? 'True' : '';
    form.elements.recordatorios_activos.value = f.recordatorios_activos === false ? '' : 'True';
    abrirModal(modalEditar);
    setTimeout(() => form.elements[foco].focus(), 50);
  }

  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    limpiarErrores();

    const datos = new FormData(form);
    // Vacío = inactivo: el BooleanField de Django interpreta la ausencia como False.
    if (!datos.get('is_active')) datos.delete('is_active');
    if (!datos.get('recordatorios_activos')) datos.delete('recordatorios_activos');

    boton.disabled = true;
    const original = boton.innerHTML;
    boton.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Guardando…';

    try {
      const res = await fetch(urlEdicion, { method: 'POST', body: datos, headers: { 'X-CSRFToken': csrf() } });
      const payload = await res.json().catch(() => ({}));
      if (res.ok && payload.ok) { location.reload(); return; }

      const errores = payload.errores || {};
      let enCampo = false;
      Object.entries(errores).forEach(([campo, mensajes]) => {
        const destino = form.querySelector(`[data-error="${campo}"]`);
        if (!destino) return;
        destino.textContent = mensajes.join(' ');
        destino.closest('.field').classList.add('has-error');
        enCampo = true;
      });
      if (!enCampo) {
        errorGeneral.querySelector('div').textContent =
          Object.values(errores).flat().join(' ') || 'No se pudo guardar. Revisa los datos.';
        errorGeneral.classList.remove('hidden');
      }
    } catch {
      errorGeneral.querySelector('div').textContent = 'Error de conexión. Intenta de nuevo.';
      errorGeneral.classList.remove('hidden');
    } finally {
      boton.disabled = false;
      boton.innerHTML = original;
    }
  });

  /* ------------------------------ Botones ------------------------------ */
  document.querySelectorAll('.js-editar').forEach((b) => b.addEventListener('click', () => mostrarEdicion(fichas[b.dataset.id], b.dataset.foco)));
})();
