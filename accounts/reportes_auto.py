# accounts/reportes_auto.py
"""Envío de reportes de consumo por correo: automático (según la frecuencia
de cada cliente) o a pedido desde la ficha.

* Mensual: el día ``dia_envio_reportes`` de cada mes se envía el reporte con
  el mes recién cerrado.
* Trimestral: igual, pero solo en enero, abril, julio y octubre, con el
  trimestre recién cerrado.

Cada envío queda en ``ReporteEnviado``; por eso un periodo no se envía dos
veces aunque la tarea corra varias veces al día. Si la tarea no corrió el día
indicado (servidor apagado), se envía al día siguiente que corra dentro del
mismo mes.

Lo ejecuta una vez al día ``python manage.py tareas_diarias``.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from django.core.mail import EmailMessage
from django.utils import timezone

from . import months, reports
from .models import ConfiguracionAvisos, Profile, ReporteEnviado, User


@dataclass
class Periodo:
    clave: str        # "2026-11" o "2026-T4"
    anio: int
    etiqueta: str     # "noviembre 2026" o "julio a septiembre 2026"


def periodo_a_enviar(frecuencia: str, hoy: datetime.date, dia_envio: int) -> Periodo | None:
    """El periodo recién cerrado que corresponde enviar hoy, o None."""
    if frecuencia not in (Profile.FrecuenciaReporte.MENSUAL, Profile.FrecuenciaReporte.TRIMESTRAL):
        return None
    if hoy.day < max(1, dia_envio):
        return None
    cierre = hoy.replace(day=1) - datetime.timedelta(days=1)   # último día del mes anterior
    if frecuencia == Profile.FrecuenciaReporte.MENSUAL:
        return Periodo(f"{cierre.year}-{cierre.month:02d}", cierre.year,
                       f"{months.NOMBRES[cierre.month - 1].lower()} {cierre.year}")
    if hoy.month not in (1, 4, 7, 10):
        return None
    t = (cierre.month - 1) // 3 + 1
    inicio = months.NOMBRES[(t - 1) * 3].lower()
    fin = months.NOMBRES[t * 3 - 1].lower()
    return Periodo(f"{cierre.year}-T{t}", cierre.year, f"{inicio} a {fin} {cierre.year}")


def proximo_envio(frecuencia: str, hoy: datetime.date, dia_envio: int) -> datetime.date | None:
    """Fecha del próximo envío automático (para mostrar en la ficha)."""
    if frecuencia not in (Profile.FrecuenciaReporte.MENSUAL, Profile.FrecuenciaReporte.TRIMESTRAL):
        return None
    fecha = hoy.replace(day=1)
    for _ in range(13):
        candidata = fecha.replace(day=min(max(1, dia_envio), 28))
        if candidata >= hoy and (
            frecuencia == Profile.FrecuenciaReporte.MENSUAL or candidata.month in (1, 4, 7, 10)
        ):
            return candidata
        fecha = (fecha + datetime.timedelta(days=32)).replace(day=1)
    return None


def destino_de(user) -> str:
    perfil = getattr(user, "profile", None)
    return ((perfil.report_email if perfil else "") or user.email or "").strip()


def enviar(user, *, anio: int, destino: str, formato: str, asunto: str, cuerpo: str,
           tipo: str, periodo: str = "") -> ReporteEnviado:
    """Arma el reporte del año, lo envía y deja registro (también si falla)."""
    registro = ReporteEnviado(user=user, periodo=periodo, tipo=tipo, destino=destino, formato=formato)
    try:
        contenido, mime, nombre = reports.construir(user, anio, formato)
        correo = EmailMessage(subject=asunto, body=cuerpo, to=[destino])
        correo.attach(nombre, contenido, mime)
        correo.send(fail_silently=False)
    except Exception as exc:  # SMTP, reportlab, etc.: se registra y se sigue con el resto
        registro.ok = False
        registro.error = str(exc)[:300]
    registro.save()
    return registro


def enviar_manual(user, anio: int | None = None) -> ReporteEnviado:
    """Botón "Enviar reporte ahora" de la ficha: año en curso, formato del cliente."""
    perfil = getattr(user, "profile", None)
    anio = anio or timezone.localdate().year
    destino = destino_de(user)
    if not destino:
        raise ValueError("El cliente no tiene correo para reportes.")
    nombre = user.first_name or user.username
    return enviar(
        user, anio=anio, destino=destino, formato=(perfil.report_format if perfil else "pdf"),
        asunto=f"Reporte de consumo {anio} · {user.username}",
        cuerpo=f"Hola {nombre}:\n\nAdjuntamos tu reporte de consumo {anio}.\n\nEMATEL · Monitoreo de calderas",
        tipo=ReporteEnviado.Tipo.MANUAL,
    )


@dataclass
class Pendiente:
    user: User
    periodo: Periodo
    destino: str


def ejecutar(hoy: datetime.date | None = None, *, enviar_correos: bool = True) -> list[Pendiente]:
    """Envía los reportes automáticos que tocan hoy. Con ``enviar_correos=False``
    solo informa qué se enviaría."""
    hoy = hoy or timezone.localdate()
    config = ConfiguracionAvisos.actual()
    if not config.reportes_activos:
        return []

    pendientes = []
    clientes = (
        User.objects.filter(is_active=True, profile__isnull=False)
        .exclude(profile__report_frequency=Profile.FrecuenciaReporte.NUNCA)
        .select_related("profile")
    )
    for user in clientes:
        periodo = periodo_a_enviar(user.profile.report_frequency, hoy, config.dia_envio_reportes)
        destino = destino_de(user)
        if periodo is None or not destino:
            continue
        if ReporteEnviado.objects.filter(user=user, periodo=periodo.clave, ok=True).exists():
            continue
        pendientes.append(Pendiente(user, periodo, destino))

    if enviar_correos:
        for p in pendientes:
            nombre = p.user.first_name or p.user.username
            enviar(
                p.user, anio=p.periodo.anio, destino=p.destino, formato=p.user.profile.report_format,
                asunto=f"Reporte de consumo · {p.periodo.etiqueta}",
                cuerpo=(
                    f"Hola {nombre}:\n\nAdjuntamos tu reporte de consumo {p.periodo.anio}, "
                    f"actualizado con {p.periodo.etiqueta}.\n\n"
                    "Recibes este correo porque tienes activado el envío automático de reportes. "
                    "Puedes cambiarlo en «Mi sitio y reportes».\n\nEMATEL · Monitoreo de calderas"
                ),
                tipo=ReporteEnviado.Tipo.AUTOMATICO, periodo=p.periodo.clave,
            )
    return pendientes
