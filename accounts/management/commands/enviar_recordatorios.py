"""Envía los recordatorios de carga de consumo. Se ejecuta una vez al día.

    python manage.py enviar_recordatorios              envía
    python manage.py enviar_recordatorios --simular    solo muestra qué enviaría
    python manage.py enviar_recordatorios --fecha 2026-12-15 --simular
"""

import datetime

from django.core.management.base import BaseCommand, CommandError

from accounts import recordatorios


class Command(BaseCommand):
    help = "Envía recordatorios a clientes que no han cargado su consumo y avisa a los administradores."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true", help="No envía ni registra nada.")
        parser.add_argument("--fecha", help="Fecha a usar como 'hoy' (AAAA-MM-DD), para pruebas.")

    def handle(self, *args, simular=False, fecha=None, **options):
        try:
            hoy = datetime.date.fromisoformat(fecha) if fecha else None
        except ValueError:
            raise CommandError("La fecha debe ser AAAA-MM-DD.") from None

        r = recordatorios.ejecutar(hoy, enviar=not simular)
        verbo = "Se enviaría" if simular else "Enviado"
        for p in r.clientes:
            self.stdout.write(f"{verbo} al cliente {p.user.username}: {p.etiqueta} (esperado {p.esperado:%d/%m/%Y}, base {p.base})")
        if r.admin:
            nombres = ", ".join(p.user.username for p in r.admin)
            self.stdout.write(f"{verbo} aviso a administradores: {nombres}")
        if not r.clientes and not r.admin:
            self.stdout.write("Nada pendiente.")
