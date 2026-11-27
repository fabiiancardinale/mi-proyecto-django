"""Avisos automáticos por correo de mantenciones por vencer o vencidas.

Los envía ``python manage.py tareas_diarias`` (la tarea diaria que el servidor
corre con cron), junto con los recordatorios de carga y los reportes. También
se pueden enviar solos con ``python manage.py enviar_avisos_mantencion``.

Reglas, para cada cliente activo con próxima mantención:

* Faltan 30 días o menos  → aviso "faltan 30 días" (una vez).
* Faltan 7 días o menos   → aviso "faltan 7 días" (una vez).
* Ya pasó la fecha        → aviso "vencida", repetido cada 7 días hasta que
                             el administrador registre la nueva mantención.

Si el comando no corrió algún día, se recupera solo: al volver a correr envía
el aviso que corresponda a los días que faltan, sin mandar los atrasados.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass

from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.db.models import Q
from django.template.loader import render_to_string
from django.utils import timezone

from .models import AvisoMantencion, ConfiguracionAvisos, Profile, User

Tipo = AvisoMantencion.Tipo

REPETIR_VENCIDA_CADA_DIAS = 7


def aviso_pendiente(perfil: Profile, hoy: datetime.date) -> str | None:
    """El tipo de aviso que corresponde enviar hoy, o None."""
    fecha = perfil.next_maintenance
    if not fecha:
        return None
    dias = (fecha - hoy).days
    enviados = perfil.avisos.filter(fecha_mantencion=fecha)

    if dias < 0:
        ultimo = enviados.filter(tipo=Tipo.VENCIDA).first()  # ordenados del más nuevo
        if ultimo is None:
            return Tipo.VENCIDA
        desde = (hoy - ultimo.dia).days
        return Tipo.VENCIDA if desde >= REPETIR_VENCIDA_CADA_DIAS else None
    if dias <= 7:
        return None if enviados.filter(tipo=Tipo.SIETE_DIAS).exists() else Tipo.SIETE_DIAS
    if dias <= 30:
        ya = enviados.filter(tipo__in=[Tipo.TREINTA_DIAS, Tipo.SIETE_DIAS]).exists()
        return None if ya else Tipo.TREINTA_DIAS
    return None


def correos_copia() -> list[str]:
    """Quién recibe copia: los correos de Panel → Configuración o, si está
    vacío, todos los administradores activos con correo."""
    configurados = ConfiguracionAvisos.actual().lista_correos_admin
    if configurados:
        return configurados
    admins = User.objects.filter(is_active=True).filter(
        Q(role=User.Roles.ADMIN) | Q(is_superuser=True)
    )
    return sorted({u.email for u in admins if u.email})


def perfiles_a_revisar():
    """Clientes activos (no administradores) con próxima mantención."""
    return (
        Profile.objects.select_related("user")
        .filter(
            user__is_active=True,
            user__is_superuser=False,
            user__role=User.Roles.USER,
            next_maintenance__isnull=False,
        )
        .order_by("next_maintenance")
    )


ASUNTOS = {
    Tipo.TREINTA_DIAS: "Mantención de su caldera en {dias} días",
    Tipo.SIETE_DIAS: "Mantención de su caldera en {dias} días",
    Tipo.VENCIDA: "Mantención de su caldera vencida",
}


@dataclass
class Correo:
    asunto: str
    para: list[str]
    copia: list[str]
    texto: str
    html: str


def armar_correo(perfil: Profile, tipo: str, hoy: datetime.date) -> Correo | None:
    """Arma el correo; None si no hay a quién enviarlo."""
    cliente = perfil.report_email or perfil.user.email
    copia = [c for c in correos_copia() if c != cliente]
    para = [cliente] if cliente else []
    if not para:  # sin correo del cliente, el aviso va igual a EMATEL
        para, copia = copia, []
    if not para:
        return None

    dias = (perfil.next_maintenance - hoy).days
    sitio = perfil.location or perfil.user.username
    contexto = {
        "perfil": perfil,
        "nombre": perfil.manager_name or perfil.user.first_name or perfil.user.username,
        "sitio": sitio,
        "tipo": tipo,
        "vencida": tipo == Tipo.VENCIDA,
        "dias": dias,
        "dias_atraso": -dias,
        "fecha": perfil.next_maintenance,
        "url_panel": f"{settings.SITIO_URL.rstrip('/')}/panel/usuario/" if settings.SITIO_URL else "",
    }
    asunto = f"{ASUNTOS[tipo].format(dias=dias)} · {sitio}"
    return Correo(
        asunto=asunto,
        para=para,
        copia=copia,
        texto=render_to_string("emails/aviso_mantencion.txt", contexto),
        html=render_to_string("emails/aviso_mantencion.html", contexto),
    )


def enviar(perfil: Profile, tipo: str, hoy: datetime.date) -> AvisoMantencion | None:
    """Envía el aviso y lo registra. None si no había a quién enviarlo."""
    correo = armar_correo(perfil, tipo, hoy)
    if correo is None:
        return None
    mensaje = EmailMultiAlternatives(
        subject=correo.asunto,
        body=correo.texto,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=correo.para,
        cc=correo.copia,
    )
    mensaje.attach_alternative(correo.html, "text/html")
    mensaje.send()  # si falla, lanza error y no se registra: se reintenta mañana
    return AvisoMantencion.objects.create(
        profile=perfil,
        tipo=tipo,
        fecha_mantencion=perfil.next_maintenance,
        dia=hoy,
        destinatarios=", ".join(correo.para + correo.copia),
    )


@dataclass
class ResultadoAvisos:
    enviados: list[tuple[Profile, str]]
    sin_destino: list[Profile]
    errores: list[tuple[Profile, str]]


def ejecutar(hoy: datetime.date | None = None, *, enviar_correos: bool = True) -> ResultadoAvisos:
    """Revisa todos los clientes y envía los avisos que correspondan hoy.

    Con ``enviar_correos=False`` solo informa qué enviaría (simulación).
    Un cliente con problemas no frena al resto: su error queda en ``errores``
    y el aviso se reintenta al día siguiente.
    """
    hoy = hoy or timezone.localdate()
    resultado = ResultadoAvisos([], [], [])
    for perfil in perfiles_a_revisar():
        tipo = aviso_pendiente(perfil, hoy)
        if tipo is None:
            continue
        if not enviar_correos:
            if armar_correo(perfil, tipo, hoy) is None:
                resultado.sin_destino.append(perfil)
            else:
                resultado.enviados.append((perfil, tipo))
            continue
        try:
            registro = enviar(perfil, tipo, hoy)
        except Exception as error:  # noqa: BLE001
            resultado.errores.append((perfil, str(error)))
            continue
        if registro is None:
            resultado.sin_destino.append(perfil)
        else:
            resultado.enviados.append((perfil, tipo))
    return resultado
