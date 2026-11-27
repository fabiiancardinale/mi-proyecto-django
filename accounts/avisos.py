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

# ---------------------------------------------------------------------------
# Notificaciones de la app móvil
# ---------------------------------------------------------------------------
# La app consulta /api/notificaciones/ en segundo plano y muestra en el
# teléfono las que no haya mostrado antes (las reconoce por su "id"). Por eso
# el id cambia cuando debe volver a avisar: otra etapa (30 días → 7 días →
# vencida) o, si está vencida, otra semana.


def etapa(perfil: Profile, hoy: datetime.date) -> str | None:
    """En qué etapa de aviso está la mantención hoy (sin mirar envíos)."""
    if not perfil.next_maintenance:
        return None
    dias = (perfil.next_maintenance - hoy).days
    if dias < 0:
        return Tipo.VENCIDA
    if dias <= 7:
        return Tipo.SIETE_DIAS
    if dias <= 30:
        return Tipo.TREINTA_DIAS
    return None


def _semana(hoy: datetime.date) -> str:
    anio, semana, _ = hoy.isocalendar()
    return f"{anio}w{semana:02d}"


def notificaciones_para(user: User, hoy: datetime.date) -> list[dict]:
    """Lo que la app debe mostrar a este usuario hoy."""
    es_admin = user.is_superuser or user.is_admin()
    if es_admin:
        return _resumen_admin(hoy)

    perfil = getattr(user, "profile", None)
    tipo = etapa(perfil, hoy) if perfil else None
    if tipo is None:
        return []
    fecha = perfil.next_maintenance
    dias = (fecha - hoy).days
    sitio = perfil.location or "su caldera"
    if tipo == Tipo.VENCIDA:
        titulo = "Mantención vencida"
        cuerpo = f"La mantención de {sitio} venció el {fecha:%d/%m/%Y}. Coordínela con EMATEL."
        clave = f"{tipo}-{_semana(hoy)}"
    else:
        titulo = "Mantención hoy" if dias == 0 else f"Mantención en {dias} día{'s' if dias != 1 else ''}"
        cuerpo = f"La próxima mantención de {sitio} es el {fecha:%d/%m/%Y}."
        clave = tipo
    return [{
        "id": f"mant-{perfil.pk}-{fecha.isoformat()}-{clave}",
        "tipo": tipo,
        "titulo": titulo,
        "cuerpo": cuerpo,
        "user_id": user.pk,
    }]


def _resumen_admin(hoy: datetime.date) -> list[dict]:
    """Para administradores: un resumen de vencidas y próximas (≤ 7 días)."""
    vencidas = proximas = 0
    for perfil in perfiles_a_revisar():
        tipo = etapa(perfil, hoy)
        if tipo == Tipo.VENCIDA:
            vencidas += 1
        elif tipo == Tipo.SIETE_DIAS:
            proximas += 1
    if not (vencidas or proximas):
        return []
    partes = []
    if vencidas:
        partes.append(f"{vencidas} vencida{'s' if vencidas != 1 else ''}")
    if proximas:
        partes.append(f"{proximas} en los próximos 7 días")
    return [{
        # Cambia si cambian los números o la semana: así avisa de lo nuevo
        # sin repetir lo mismo todos los días.
        "id": f"admin-{_semana(hoy)}-{vencidas}-{proximas}",
        "tipo": "resumen",
        "titulo": "Mantenciones por atender",
        "cuerpo": "Mantenciones: " + " y ".join(partes) + ".",
        "user_id": None,
    }]
