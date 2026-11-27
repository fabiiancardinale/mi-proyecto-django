"""Envía los correos de aviso de mantención que correspondan hoy.

Uso (el servidor lo corre una vez al día; ver DESPLIEGUE.md)::

    python manage.py enviar_avisos_mantencion
    python manage.py enviar_avisos_mantencion --simular       # muestra, no envía
    python manage.py enviar_avisos_mantencion --fecha 2026-12-01

Se puede correr varias veces el mismo día: no repite avisos ya enviados.
"""

import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts import avisos


class Command(BaseCommand):
    help = "Envía por correo los avisos de mantenciones por vencer o vencidas."

    def add_arguments(self, parser):
        parser.add_argument("--simular", action="store_true",
                            help="Muestra qué se enviaría, sin enviar ni registrar nada.")
        parser.add_argument("--fecha", help="Fecha a usar como 'hoy' (AAAA-MM-DD). Para pruebas.")

    def handle(self, *args, simular=False, fecha=None, **opciones):
        try:
            hoy = datetime.date.fromisoformat(fecha) if fecha else timezone.localdate()
        except ValueError as error:
            raise CommandError("La fecha debe ser AAAA-MM-DD.") from error

        resultado = avisos.ejecutar(hoy, enviar_correos=not simular)
        verbo = "Se enviaría" if simular else "Enviado"
        for perfil, tipo in resultado.enviados:
            self.stdout.write(
                f"{verbo}: {avisos.Tipo(tipo).label} · {perfil.user.username} "
                f"({perfil.next_maintenance:%d/%m/%Y})"
            )
        for perfil in resultado.sin_destino:
            self.stdout.write(self.style.WARNING(f"Sin correo para avisar: {perfil.user.username}"))
        for perfil, error in resultado.errores:
            self.stderr.write(self.style.ERROR(f"Error con {perfil.user.username}: {error}"))

        resumen = (
            f"Avisos: {len(resultado.enviados)}. Sin correo: {len(resultado.sin_destino)}. "
            f"Errores: {len(resultado.errores)}."
        )
        self.stdout.write(self.style.SUCCESS(resumen) if not resultado.errores else self.style.ERROR(resumen))
        if resultado.errores:
            raise CommandError(f"{len(resultado.errores)} aviso(s) no se pudieron enviar; se reintentan mañana.")
