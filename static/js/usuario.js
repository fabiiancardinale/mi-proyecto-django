/* =====================================================================
   EMATEL · "Mi consumo" del cliente (user_dashboard.html): preferencias
   y envío de reportes. Los gráficos están en graficos_anios.js.
   ===================================================================== */
(() => {
  'use strict';
  const { postJSON } = window.EMATEL;

  /* ------------------------------ Reportes ----------------------------- */
  (() => {
    const caja = document.getElementById('reportes');
    if (!caja) return;

    const frecuencia = document.getElementById('rep-frecuencia');
    const formato = document.getElementById('rep-formato');
    const email = document.getElementById('rep-email');
    const recordatorios = document.getElementById('rep-recordatorios');
    const estado = document.getElementById('rep-estado');
    const descargar = document.getElementById('rep-descargar');
    const enviar = document.getElementById('rep-enviar');
    let temporizador;

    const avisar = (texto, esError) => {
      estado.textContent = texto;
      estado.style.color = esError ? 'var(--danger)' : 'var(--ok)';
      estado.classList.remove('hidden');
      clearTimeout(temporizador);
      temporizador = setTimeout(() => estado.classList.add('hidden'), 3000);
    };

    const actualizarDescarga = () => {
      const url = new URL(descargar.href, location.origin);
      url.searchParams.set('format', formato.value);
      descargar.href = url.pathname + url.search;
    };

    async function guardar() {
      try {
        const r = await postJSON(caja.dataset.urlGuardar, {
          report_frequency: frecuencia.value,
          report_format: formato.value,
          report_email: email.value,
          recordatorios_activos: recordatorios ? recordatorios.checked : undefined,
        });
        avisar(r.ok ? 'Preferencias guardadas' : 'Revisa el email ingresado', !r.ok);
      } catch {
        avisar('No se pudieron guardar las preferencias', true);
      }
    }

    frecuencia.addEventListener('change', guardar);
    formato.addEventListener('change', () => { actualizarDescarga(); guardar(); });
    email.addEventListener('change', guardar);
    if (recordatorios) recordatorios.addEventListener('change', guardar);

    enviar.addEventListener('click', async () => {
      const original = enviar.innerHTML;
      enviar.disabled = true;
      enviar.innerHTML = '<i class="fas fa-spinner fa-spin"></i> Enviando…';
      try {
        const r = await postJSON(caja.dataset.urlEnviar, {
          year: Number(caja.dataset.anio) || new Date().getFullYear(),
          format: formato.value,
          to: email.value,
        });
        avisar(r.ok ? `Reporte enviado a ${email.value}` : `No se pudo enviar: ${r.data.error || 'error'}`, !r.ok);
      } catch {
        avisar('Error de conexión', true);
      } finally {
        enviar.disabled = false;
        enviar.innerHTML = original;
      }
    });
  })();
})();
