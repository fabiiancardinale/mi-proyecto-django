"""Tareas que corren una vez al día: recordatorios de carga y reportes
automáticos. Es lo que se programa en el servidor (cron).

    python manage.py tareas_diarias              envía
    python manage.py tareas_diarias --simular    solo muestra qué enviaría
    python manage.py tareas_diarias --fecha 2026-12-05 --simular
"""

import datetime

from django.core.management.base import BaseCommand, CommandError

from accounts import recordatorios, reportes_auto


class Command(BaseCommand):
    help = "Envía recordatorios de carga y reportes automáticos de consumo."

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

        if not (r.clientes or r.admin or reportes):
            self.stdout.write("Nada pendiente.")
