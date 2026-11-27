# accounts/models.py
"""Modelos de cuentas, perfiles de cliente y consumo mensual."""

from __future__ import annotations

import calendar
import os
import uuid

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.db import models
from django.utils import timezone

from . import months


def sumar_meses(fecha, cantidad: int):
    """Suma meses a una fecha respetando el fin de mes.

    31/01 + 1 mes = 28/02 (o 29 en bisiesto), no un dia invalido.
    """
    if not fecha:
        return None
    indice = fecha.month - 1 + int(cantidad or 0)
    anio = fecha.year + indice // 12
    mes = indice % 12 + 1
    dia = min(fecha.day, calendar.monthrange(anio, mes)[1])
    return fecha.replace(year=anio, month=mes, day=dia)


# ---------------------------------------------------------------------------
class User(AbstractUser):
    class Roles(models.TextChoices):
        ADMIN = "admin", "Administrador"
        USER = "user", "Usuario"

    role = models.CharField(
        "Rol",
        max_length=32,
        choices=Roles.choices,
        default=Roles.USER,
    )

    def is_admin(self) -> bool:
        return self.role == self.Roles.ADMIN

    def is_user(self) -> bool:
        return self.role in (self.Roles.USER, self.Roles.ADMIN)


# ---------------------------------------------------------------------------
class Profile(models.Model):
    """Datos del sitio del cliente, incluido el link del equipo Wecon."""

    class FrecuenciaReporte(models.TextChoices):
        NUNCA = "off", "Nunca"
        MENSUAL = "m", "Mensual"
        TRIMESTRAL = "q", "Trimestral"

    class FormatoReporte(models.TextChoices):
        PDF = "pdf", "PDF"
        CSV = "csv", "CSV"

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )

    # Datos del sitio
    location = models.CharField("Ubicación", max_length=120, blank=True)
    external_id = models.CharField("ID", max_length=50, blank=True)
    manager_name = models.CharField("Encargado", max_length=120, blank=True)
    phone = models.CharField("Teléfono", max_length=30, blank=True)
    address = models.CharField("Dirección", max_length=200, blank=True)

    # Enlace al panel de monitoreo del equipo (Wecon).
    # Es un dato por cliente, no una constante del sistema: cuando Wecon
    # migra de servidor se actualiza aqui, no en el codigo.
    link = models.URLField("Link del equipo", max_length=500, blank=True)

    # Fecha en que se puso en marcha la caldera de EMATEL. Separa el consumo
    # "antes" del "después" en la comparativa de la ficha.
    fecha_puesta_marcha = models.DateField(
        "Puesta en marcha de la caldera", null=True, blank=True
    )

    # Mantenciones
    last_maintenance = models.DateField("Última mantención", null=True, blank=True)
    next_maintenance = models.DateField("Próxima mantención", null=True, blank=True)
    maintenance_interval_months = models.PositiveSmallIntegerField(
        "Intervalo mantención (meses)", default=12
    )

    # Reportes automaticos
    report_frequency = models.CharField(
        "Frecuencia de reporte", max_length=10,
        choices=FrecuenciaReporte.choices, default=FrecuenciaReporte.NUNCA,
    )
    report_format = models.CharField(
        "Formato de reporte", max_length=4,
        choices=FormatoReporte.choices, default=FormatoReporte.PDF,
    )
    report_email = models.EmailField("Email para reportes", blank=True)

    # Recordatorios por correo cuando el cliente no carga su consumo a tiempo.
    recordatorios_activos = models.BooleanField("Recordatorios por correo", default=True)

    class Meta:
        verbose_name = "Perfil"
        verbose_name_plural = "Perfiles"

    def save(self, *args, **kwargs):
        if self.last_maintenance and not self.next_maintenance:
            self.next_maintenance = sumar_meses(
                self.last_maintenance, self.maintenance_interval_months
            )
        if not self.report_email:
            self.report_email = self.user.email or ""
        super().save(*args, **kwargs)

    @property
    def days_to_next_maintenance(self) -> int | None:
        """Días hasta la próxima mantención. Negativo si está vencida."""
        if not self.next_maintenance:
            return None
        return (self.next_maintenance - timezone.localdate()).days

    @property
    def tiene_link(self) -> bool:
        return bool(self.link)

    def __str__(self) -> str:
        return f"Perfil de {self.user.username}"


# ---------------------------------------------------------------------------
def ruta_boleta(instancia, nombre: str) -> str:
    """boletas/<usuario>/<año>-<mes>-<azar>.<ext>: sin el nombre original,
    que puede traer datos personales o caracteres raros."""
    extension = os.path.splitext(nombre)[1].lower()[:6]
    c = instancia.consumo
    return f"boletas/{c.user_id}/{c.year}-{c.month}-{uuid.uuid4().hex[:10]}{extension}"


# ---------------------------------------------------------------------------
class GasConsumption(models.Model):
    """Consumo de agua y gas de un usuario en un mes concreto.

    ``month`` guarda siempre la abreviatura canonica de tres letras
    ("ene".."dic"). La normalizacion la hace accounts.months.
    """

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="gas_consumptions",
    )
    year = models.PositiveIntegerField("Año")
    month = models.CharField("Mes", max_length=10, choices=months.CHOICES)
    day = models.PositiveSmallIntegerField("Día", null=True, blank=True)

    m3_water = models.DecimalField(
        "M³ agua", max_digits=10, decimal_places=2, null=True, blank=True
    )
    m3_gas = models.DecimalField(
        "M³ gas", max_digits=10, decimal_places=2, null=True, blank=True
    )
    cost = models.DecimalField(
        "Costo", max_digits=12, decimal_places=2, null=True, blank=True
    )

    # Datos de la boleta del proveedor (todos opcionales). El "mes" es el
    # mes de inicio del periodo facturado; desde/hasta guardan el periodo real.
    boleta_numero = models.CharField("N° boleta", max_length=40, blank=True)
    periodo_desde = models.DateField("Periodo desde", null=True, blank=True)
    periodo_hasta = models.DateField("Periodo hasta", null=True, blank=True)
    fecha_emision = models.DateField("Fecha de emisión", null=True, blank=True)
    gas_bruto = models.DecimalField(
        "Gas bruto ($)", max_digits=12, decimal_places=2, null=True, blank=True
    )
    descuento = models.DecimalField(
        "Descuento ($)", max_digits=12, decimal_places=2, null=True, blank=True
    )
    iva = models.DecimalField(
        "IVA incluido ($)", max_digits=12, decimal_places=2, null=True, blank=True
    )
    lectura_anterior = models.DecimalField(
        "Lectura anterior", max_digits=12, decimal_places=2, null=True, blank=True
    )
    lectura_actual = models.DecimalField(
        "Lectura actual", max_digits=12, decimal_places=2, null=True, blank=True
    )
    factor = models.DecimalField(
        "Factor de corrección", max_digits=9, decimal_places=6, null=True, blank=True
    )
    dias = models.PositiveSmallIntegerField("Días facturados", null=True, blank=True)
    archivo_fuente = models.CharField("Archivo de la boleta", max_length=200, blank=True)

    # Cuándo se cargó el mes por primera vez: con esto se calcula la fecha
    # habitual de carga de cada cliente para los recordatorios.
    creado = models.DateTimeField("Cargado el", null=True, blank=True, editable=False)
    actualizado = models.DateTimeField("Actualizado el", auto_now=True, null=True)

    class Meta:
        verbose_name = "Consumo"
        verbose_name_plural = "Consumos"
        ordering = ["-year", "id"]
        constraints = [
            # Un registro por usuario y mes. Cierra la condicion de carrera
            # del patron filter().first() + create() que habia antes.
            models.UniqueConstraint(
                fields=["user", "year", "month"],
                name="consumo_unico_por_usuario_y_mes",
            )
        ]
        indexes = [
            models.Index(fields=["user", "year"], name="consumo_usuario_anio_idx"),
        ]

    @property
    def month_label(self) -> str:
        return months.etiqueta(self.month, defecto=self.month or "—")

    @property
    def costo_m3(self):
        """Precio pagado por m³ de gas, si hay costo y gas."""
        if self.cost is None or not self.m3_gas:
            return None
        return self.cost / self.m3_gas

    def __str__(self) -> str:
        dia = f"-{self.day:02d}" if self.day else ""
        return f"{self.user.username} · {self.month}{dia} {self.year}"


# ---------------------------------------------------------------------------
class ArchivoBoleta(models.Model):
    """Boleta de un mes (PDF o foto) guardada como respaldo. Un mes puede
    tener varias: páginas, frente y reverso, o boletas de gas y agua.
    No es pública: se sirve por una vista que revisa permisos."""

    consumo = models.ForeignKey(GasConsumption, on_delete=models.CASCADE, related_name="archivos")
    archivo = models.FileField("Archivo", upload_to=ruta_boleta, max_length=255)
    subido = models.DateTimeField("Subido", default=timezone.now)

    class Meta:
        verbose_name = "Boleta adjunta"
        verbose_name_plural = "Boletas adjuntas"
        ordering = ["subido", "id"]

    def __str__(self) -> str:
        return f"Boleta {self.pk} de {self.consumo}"


# ---------------------------------------------------------------------------
class RecordatorioEnviado(models.Model):
    """Registro de cada aviso enviado, para no repetirlos ni saturar."""

    class Tipo(models.TextChoices):
        CLIENTE = "cliente", "Al cliente"
        ADMIN = "admin", "Al administrador"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="recordatorios"
    )
    year = models.PositiveIntegerField("Año")
    month = models.CharField("Mes", max_length=10, choices=months.CHOICES)
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    enviado = models.DateTimeField(default=timezone.now)

    class Meta:
        verbose_name = "Recordatorio enviado"
        verbose_name_plural = "Recordatorios enviados"
        ordering = ["-enviado"]
        indexes = [models.Index(fields=["user", "year", "month"], name="recordatorio_mes_idx")]

    def __str__(self) -> str:
        return f"{self.user.username} · {self.month} {self.year} · {self.tipo}"


# ---------------------------------------------------------------------------
class ConfiguracionAvisos(models.Model):
    """Ajustes generales de correos y alertas (una sola fila, pk=1).
    Se editan en Panel → Configuración."""

    correos_admin = models.TextField(
        "Correos que reciben los avisos de administrador", blank=True,
        help_text="Uno por línea o separados por coma. Vacío = todos los administradores con correo.",
    )
    recordatorio_gracia = models.PositiveSmallIntegerField(
        "Días de espera antes del primer recordatorio", default=2
    )
    recordatorio_espacio = models.PositiveSmallIntegerField(
        "Días entre un recordatorio y el siguiente", default=4
    )
    recordatorio_maximo = models.PositiveSmallIntegerField(
        "Máximo de recordatorios al cliente por mes", default=2
    )
    recordatorio_escalar = models.PositiveSmallIntegerField(
        "Días de atraso para avisar al administrador", default=7
    )
    reportes_activos = models.BooleanField("Enviar reportes automáticos", default=True)
    dia_envio_reportes = models.PositiveSmallIntegerField(
        "Día del mes en que se envían los reportes", default=5,
        help_text="Da tiempo a que lleguen y se carguen las boletas del mes que se reporta.",
    )

    class Meta:
        verbose_name = "Configuración de avisos"
        verbose_name_plural = "Configuración de avisos"

    def __str__(self) -> str:
        return "Configuración de avisos"

    @classmethod
    def actual(cls) -> "ConfiguracionAvisos":
        config, _ = cls.objects.get_or_create(pk=1)
        return config

    @property
    def lista_correos_admin(self) -> list[str]:
        import re
        return [c for c in re.split(r"[\s,;]+", self.correos_admin or "") if c]


# ---------------------------------------------------------------------------
class ReporteEnviado(models.Model):
    """Cada reporte de consumo enviado por correo (automático o a mano)."""

    class Tipo(models.TextChoices):
        AUTOMATICO = "auto", "Automático"
        MANUAL = "manual", "Manual"

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="reportes_enviados"
    )
    periodo = models.CharField("Periodo", max_length=20, blank=True)  # "2026-11" o "2026-T4"
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    destino = models.EmailField("Enviado a")
    formato = models.CharField(max_length=4)
    enviado = models.DateTimeField(default=timezone.now)
    ok = models.BooleanField(default=True)
    error = models.CharField(max_length=300, blank=True)

    class Meta:
        verbose_name = "Reporte enviado"
        verbose_name_plural = "Reportes enviados"
        ordering = ["-enviado"]
        indexes = [models.Index(fields=["user", "periodo"], name="reporte_periodo_idx")]

    def __str__(self) -> str:
        return f"{self.user.username} · {self.periodo or 'manual'} · {self.destino}"

class AvisoMantencion(models.Model):
    """Registro de cada correo de aviso de mantención enviado.

    Sirve para no repetir avisos: cada tipo se envía una vez por fecha de
    mantención (el de vencida, una vez por semana). Al registrar una nueva
    mantención cambia la fecha y empieza un ciclo nuevo.
    """

    class Tipo(models.TextChoices):
        TREINTA_DIAS = "30d", "Faltan 30 días"
        SIETE_DIAS = "7d", "Faltan 7 días"
        VENCIDA = "vencida", "Mantención vencida"

    profile = models.ForeignKey(
        Profile, on_delete=models.CASCADE, related_name="avisos", verbose_name="Cliente"
    )
    tipo = models.CharField("Tipo", max_length=10, choices=Tipo.choices)
    fecha_mantencion = models.DateField("Fecha de la mantención")
    dia = models.DateField("Día del aviso", default=timezone.localdate)
    enviado_en = models.DateTimeField("Enviado", default=timezone.now)
    destinatarios = models.TextField("Destinatarios", blank=True)

    class Meta:
        ordering = ["-dia", "-enviado_en"]
        verbose_name = "Aviso de mantención"
        verbose_name_plural = "Avisos de mantención"
        indexes = [models.Index(fields=["profile", "fecha_mantencion"])]

    def __str__(self) -> str:
        return f"{self.profile.user.username} · {self.get_tipo_display()} · {self.fecha_mantencion:%d/%m/%Y}"
