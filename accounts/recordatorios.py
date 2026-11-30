# accounts/recordatorios.py
"""Recordatorios por correo cuando un cliente no carga su consumo a tiempo.

Cada cliente tiene su propia "fecha habitual": cuántos días después del
inicio del mes de consumo suele cargarlo (la mediana de sus cargas
anteriores). Si todavía no hay historial suficiente, se estima con la fecha
de emisión de sus boletas y, si tampoco hay, se usa el día 10 del mes
siguiente.

Reglas (se ajustan en Panel → Configuración, ConfiguracionAvisos):

* El primer aviso al cliente sale ``recordatorio_gracia`` días después de la fecha habitual.
* Si sigue pendiente, se repite cada ``recordatorio_espacio`` días, hasta ``recordatorio_maximo`` avisos.
* ``recordatorio_escalar`` días después de la fecha habitual se avisa a los administradores
  (una vez por cliente y mes).

Lo ejecuta una vez al día ``python manage.py enviar_recordatorios``.
"""

from __future__ import annotations

import datetime
import statistics
from dataclasses import dataclass

from django.conf import settings
from django.core.mail import send_mail
from django.db.models import Q
from django.urls import reverse
from django.utils import timezone

from . import months
from .models import ConfiguracionAvisos, GasConsumption, RecordatorioEnviado, User

DIAS_POR_DEFECTO = 40          # ~ día 10 del mes siguiente
MIN_CARGAS = 2                 # cargas con fecha necesarias para usar la mediana
MARGEN_EMISION = 3             # días entre la emisión de la boleta y la carga


@dataclass
class Pendiente:
    user: User
    year: int
    month: str                 # "ene".."dic"
    esperado: datetime.date
    base: str                  # "historial", "emision" o "defecto"

    @property
    def etiqueta(self) -> str:
        return f"{months.etiqueta(self.month)} {self.year}"

    def atraso(self, hoy: datetime.date) -> int:
        return (hoy - self.esperado).days


def _inicio(year: int, month: str) -> datetime.date:
    return datetime.date(year, months.a_indice(month), 1)


def _siguiente(year: int, month: str) -> tuple[int, str]:
    i = months.a_indice(month)
    return (year + 1, "ene") if i == 12 else (year, months.ABREVIATURAS[i])


def dias_habituales(registros) -> tuple[int, str]:
    """Días entre el inicio del mes de consumo y la carga habitual."""
    cargas = [
        (timezone.localtime(r.creado).date() - _inicio(r.year, r.month)).days
        for r in registros if r.creado
    ]
    cargas = [d for d in cargas if 0 <= d <= 120][-6:]
    if len(cargas) >= MIN_CARGAS:
        return round(statistics.median(cargas)), "historial"

    emisiones = [
        (r.fecha_emision - _inicio(r.year, r.month)).days + MARGEN_EMISION
        for r in registros if r.fecha_emision
    ]
    emisiones = [d for d in emisiones if 0 <= d <= 120][-6:]
    if emisiones:
        return round(statistics.median(emisiones)), "emision"
    return DIAS_POR_DEFECTO, "defecto"


def pendiente(user) -> Pendiente | None:
    """El mes que el cliente debería cargar ahora y cuándo se espera.
    None si el cliente nunca ha cargado (no hay de dónde calcular)."""
    registros = sorted(
        (r for r in GasConsumption.objects.filter(user=user) if months.a_indice(r.month)),
        key=lambda r: (r.year, months.a_indice(r.month)),
    )
    if not registros:
        return None
    ultimo = registros[-1]
    year, month = _siguiente(ultimo.year, ultimo.month)
    dias, base = dias_habituales(registros)
    return Pendiente(user, year, month, _inicio(year, month) + datetime.timedelta(days=dias), base)


def _clientes():
    return (
        User.objects.filter(role=User.Roles.USER, is_active=True, is_superuser=False)
        .filter(profile__recordatorios_activos=True)
        .select_related("profile")
    )


def _correo_cliente_de(user) -> str:
    """El correo de reportes y avisos de la ficha; si no hay, el de la cuenta."""
    perfil = getattr(user, "profile", None)
    return ((perfil.report_email if perfil else "") or user.email or "").strip()


def _admins(config: ConfiguracionAvisos):
    if config.lista_correos_admin:
        return config.lista_correos_admin
    return list(
        User.objects.filter(is_active=True)
        .filter(Q(role=User.Roles.ADMIN) | Q(is_superuser=True))
        .exclude(email="")
        .values_list("email", flat=True)
    )


def _url(nombre: str, *args) -> str:
    return settings.SITIO_URL.rstrip("/") + reverse(nombre, args=args)


def _correo_cliente(p: Pendiente) -> tuple[str, str]:
    nombre = p.user.first_name or p.user.username
    asunto = f"Recordatorio: registra tu consumo de {p.etiqueta.lower()}"
    cuerpo = (
        f"Hola {nombre}:\n\n"
        f"Aún no vemos registrado tu consumo de {p.etiqueta.lower()}. "
        f"Normalmente lo cargas cerca del {p.esperado:%d/%m}.\n\n"
        f"Puedes hacerlo aquí, a mano o subiendo tu Excel, y adjuntar la boleta:\n"
        f"{_url('user_dashboard')}\n\n"
        f"Si ya lo registraste, ignora este mensaje.\n\n"
        f"EMATEL · Monitoreo de calderas"
    )
    return asunto, cuerpo


def _correo_admin(lista: list[Pendiente], hoy: datetime.date) -> tuple[str, str]:
    n = len(lista)
    asunto = f"{n} cliente{'s' if n != 1 else ''} con consumo pendiente"
    lineas = [
        f"• {p.user.username}: {p.etiqueta.lower()} (se esperaba el {p.esperado:%d/%m}, "
        f"{p.atraso(hoy)} días de atraso) — {_url('usuario_detalle', p.user.pk)}"
        for p in lista
    ]
    cuerpo = (
        "Estos clientes no han cargado su consumo, aunque ya recibieron recordatorio:\n\n"
        + "\n".join(lineas)
        + "\n\nEMATEL · Monitoreo de calderas"
    )
    return asunto, cuerpo


@dataclass
class Resultado:
    clientes: list[Pendiente]
    admin: list[Pendiente]


def ejecutar(hoy: datetime.date | None = None, *, enviar: bool = True) -> Resultado:
    """Revisa a todos los clientes y envía los avisos que correspondan.
    Con ``enviar=False`` solo informa qué se enviaría (no registra nada)."""
    hoy = hoy or timezone.localdate()
    config = ConfiguracionAvisos.actual()
    a_clientes, a_admin = [], []

    for user in _clientes():
        p = pendiente(user)
        if p is None or p.atraso(hoy) < config.recordatorio_gracia:
            continue
        previos = RecordatorioEnviado.objects.filter(user=user, year=p.year, month=p.month)
        al_cliente = list(previos.filter(tipo=RecordatorioEnviado.Tipo.CLIENTE).order_by("enviado"))

        correo = _correo_cliente_de(user)
        if correo and len(al_cliente) < config.recordatorio_maximo and (
            not al_cliente or (hoy - timezone.localtime(al_cliente[-1].enviado).date()).days >= config.recordatorio_espacio
        ):
            a_clientes.append(p)

        ya_avisado = previos.filter(tipo=RecordatorioEnviado.Tipo.ADMIN).exists()
        if p.atraso(hoy) >= config.recordatorio_escalar and not ya_avisado and (al_cliente or not correo):
            a_admin.append(p)

    # Se registra con la fecha "hoy" usada (sirve para simular con --fecha).
    cuando = timezone.make_aware(datetime.datetime.combine(hoy, timezone.localtime().time()))
    if enviar:
        for p in a_clientes:
            asunto, cuerpo = _correo_cliente(p)
            send_mail(asunto, cuerpo, None, [_correo_cliente_de(p.user)])
            RecordatorioEnviado.objects.create(
                user=p.user, year=p.year, month=p.month, tipo=RecordatorioEnviado.Tipo.CLIENTE, enviado=cuando,
            )
        destinatarios = _admins(config)
        if a_admin and destinatarios:
            asunto, cuerpo = _correo_admin(a_admin, hoy)
            send_mail(asunto, cuerpo, None, destinatarios)
            for p in a_admin:
                RecordatorioEnviado.objects.create(
                    user=p.user, year=p.year, month=p.month, tipo=RecordatorioEnviado.Tipo.ADMIN, enviado=cuando,
                )
    return Resultado(a_clientes, a_admin)
