"""Tareas que corren una vez al día: recordatorios de carga, reportes
automáticos y avisos de mantención. Es lo que se programa en el servidor (cron).

    python manage.py tareas_diarias              envía
    python manage.py tareas_diarias --simular    solo muestra qué enviaría
    python manage.py tareas_diarias --fecha 2026-12-05 --simular
"""

import datetime

from django.core.management.base import BaseCommand, CommandError

from accounts import avisos, recordatorios, reportes_auto


class Command(BaseCommand):
    help = "Envía recordatorios de carga, reportes automáticos y avisos de mantención."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="No envía ni registra nada.")
        parser.add_argument("--fecha", help="Fecha a usar como 'hoy' (AAAA-MM-DD), para pruebas.")

    def handle(self, *args, simular=False, fecha=None, **options):
        try:
            hoy = datetime.date.fromisoformat(fecha) if fecha else None
        except ValueError:
            raise CommandError("La fecha debe ser AAAA-MM-DD.") from None
        verbo = "Se enviaría" if simular else "Enviado"

        r = recordatorios.ejecutar(hoy, enviar=not simular)
        for p in r.clientes:
            self.stdout.write(f"{verbo} recordatorio a {p.user.username}: {p.etiqueta}")
        if r.admin:
            self.stdout.write(f"{verbo} aviso a administradores: {', '.join(p.user.username for p in r.admin)}")

        reportes = reportes_auto.ejecutar(hoy, enviar_correos=not simular)
        for p in reportes:
            self.stdout.write(f"{verbo} reporte a {p.user.username} ({p.destino}): {p.periodo.etiqueta}")

        m = avisos.ejecutar(hoy, enviar_correos=not simular)
        for perfil, tipo in m.enviados:
            self.stdout.write(
                f"{verbo} aviso de mantención a {perfil.user.username}: {avisos.Tipo(tipo).label}"
            )
        for perfil in m.sin_destino:
            self.stdout.write(self.style.WARNING(f"Sin correo para el aviso de mantención: {perfil.user.username}"))
        for perfil, error in m.errores:
            self.stderr.write(self.style.ERROR(f"Error en el aviso de mantención a {perfil.user.username}: {error}"))

        if not (r.clientes or r.admin or reportes or m.enviados or m.sin_destino or m.errores):
            self.stdout.write("Nada pendiente.")
