# accounts/forms.py
"""Formularios del panel EMATEL."""

from __future__ import annotations

import re

from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.utils import timezone

from . import months
from .models import ConfiguracionAvisos, GasConsumption, Profile, User, sumar_meses

CLASE_CAMPO = "input"


def _aplicar_clase(formulario: forms.BaseForm) -> None:
    """Pone la clase visual comun en todos los widgets del formulario."""
    for campo in formulario.fields.values():
        css = campo.widget.attrs.get("class", "")
        if CLASE_CAMPO not in css.split():
            campo.widget.attrs["class"] = f"{css} {CLASE_CAMPO}".strip()


# =============================================================================
# Cuentas
# =============================================================================
class LoginForm(forms.Form):
    username = forms.CharField(label="Usuario")
    password = forms.CharField(label="Contraseña", widget=forms.PasswordInput)


class AdminCreateUserForm(UserCreationForm):
    """Alta de usuario desde el panel."""

    role = forms.ChoiceField(
        choices=User.Roles.choices,
        label="Rol",
        initial=User.Roles.USER,
    )

    class Meta(UserCreationForm.Meta):
        model = User
        fields = ("username", "email", "role")  # password1/2 los añade la clase base
        labels = {"username": "Usuario", "email": "Email"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _aplicar_clase(self)
        # Los textos de ayuda largos de Django se reemplazan por el mensaje
        # corto que ya muestra la plantilla.
        for campo in self.fields.values():
            campo.help_text = ""
        self.fields["password2"].label = "Repetir contraseña"


class AdminEditUserForm(forms.ModelForm):
    """Edicion de cuenta desde el modal del panel.

    Valida unicidad de usuario y formato de email, cosa que la version
    anterior no hacia porque leia el POST en crudo.
    """

    class Meta:
        model = User
        fields = ("username", "email", "role", "is_active")
        labels = {
            "username": "Usuario",
            "email": "Email",
            "role": "Rol",
            "is_active": "Estado",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["email"].required = False
        _aplicar_clase(self)


# =============================================================================
# Perfil del cliente
# =============================================================================
class _BaseProfileForm(forms.ModelForm):
    """Comportamiento compartido: validacion del link de Wecon."""

    def clean_link(self) -> str:
        url = (self.cleaned_data.get("link") or "").strip()
        if not url:
            return ""
        # URLField ya valida el formato. Aqui cerramos la puerta a esquemas
        # peligrosos como javascript: en un enlace que se abre con _blank.
        if not url.lower().startswith(("http://", "https://")):
            raise forms.ValidationError("El link debe empezar con http:// o https://")
        return url


class ProfileForm(_BaseProfileForm):
    """Perfil completo, usado en el alta de usuario."""

    class Meta:
        model = Profile
        fields = (
            "location", "external_id", "manager_name", "phone", "address", "link",
            "fecha_puesta_marcha", "recordatorios_activos",
            "last_maintenance", "next_maintenance", "maintenance_interval_months",
        )
        labels = {
            "location": "Ubicación",
            "external_id": "ID externo",
            "manager_name": "Encargado",
            "phone": "Teléfono",
            "address": "Dirección",
            "link": "Link del equipo (Wecon)",
            "fecha_puesta_marcha": "Puesta en marcha de la caldera",
            "last_maintenance": "Última mantención",
            "next_maintenance": "Próxima mantención",
            "maintenance_interval_months": "Intervalo (meses)",
        }
        widgets = {
            "phone": forms.TextInput(attrs={"placeholder": "+56 9 1234 5678"}),
            "address": forms.TextInput(attrs={"placeholder": "Bellavista 165"}),
            "link": forms.URLInput(attrs={
                "placeholder": "https://servidor-wecon/...",
                "spellcheck": "false",
            }),
            "fecha_puesta_marcha": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
            "last_maintenance": forms.DateInput(attrs={"type": "date"}),
            "next_maintenance": forms.DateInput(attrs={"type": "date"}),
            "maintenance_interval_months": forms.NumberInput(
                attrs={"min": 1, "max": 60, "step": 1}
            ),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _aplicar_clase(self)

    def clean(self):
        datos = super().clean()
        ultima = datos.get("last_maintenance")
        proxima = datos.get("next_maintenance")
        intervalo = datos.get("maintenance_interval_months") or 12

        if ultima and proxima and proxima < ultima:
            self.add_error(
                "next_maintenance",
                "La próxima mantención no puede ser anterior a la última.",
            )

        if ultima and not proxima:
            datos["next_maintenance"] = sumar_meses(ultima, intervalo)

        return datos


class ProfilePanelForm(_BaseProfileForm):
    """Subconjunto editable desde el modal del panel, incluido el link.

    Este es el formulario que faltaba: antes el link solo se podia tocar desde
    el admin de Django porque el modal no lo incluia.
    """

    class Meta:
        model = Profile
        fields = (
            "location", "external_id", "manager_name", "phone", "address", "link",
            "fecha_puesta_marcha", "recordatorios_activos",
        )
        labels = {
            "location": "Ubicación",
            "external_id": "ID externo",
            "manager_name": "Encargado",
            "phone": "Teléfono",
            "address": "Dirección",
            "link": "Link del equipo (Wecon)",
            "fecha_puesta_marcha": "Puesta en marcha de la caldera",
            "recordatorios_activos": "Recordatorios por correo",
        }
        widgets = {
            "phone": forms.TextInput(attrs={"placeholder": "+56 9 1234 5678"}),
            "link": forms.URLInput(attrs={
                "placeholder": "https://servidor-wecon/...",
                "spellcheck": "false",
            }),
            "fecha_puesta_marcha": forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _aplicar_clase(self)


class PreferenciasReporteForm(forms.ModelForm):
    """Preferencias de reporte, guardadas por AJAX desde el panel de usuario.

    Antes la vista hacia setattr() directo sobre el perfil con lo que llegara
    en el JSON, sin validar que la frecuencia o el formato fueran valores
    aceptados ni que el email tuviera formato correcto.
    """

    class Meta:
        model = Profile
        fields = ("report_frequency", "report_format", "report_email", "recordatorios_activos")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in self.fields.values():
            campo.required = False


# =============================================================================
# Consumo
# =============================================================================
# Datos de la boleta del proveedor: opcionales, van en una sección plegable.
CAMPOS_BOLETA = (
    "boleta_numero", "fecha_emision", "periodo_desde", "periodo_hasta",
    "gas_bruto", "descuento", "iva",
    "lectura_anterior", "lectura_actual", "factor", "dias", "archivo_fuente",
)


class GasConsumptionForm(forms.ModelForm):
    """Alta de consumo por parte del propio usuario.

    El cliente también registra el costo: las boletas son suyas y la
    comparativa de gastos es parte de lo que necesita ver.
    """

    month_choice = forms.ChoiceField(choices=months.CHOICES, label="Mes")
    day = forms.IntegerField(label="Día", min_value=1, max_value=31, required=False)

    class Meta:
        model = GasConsumption
        fields = ["year", "month_choice", "day", "m3_water", "m3_gas", "cost", *CAMPOS_BOLETA]
        labels = {
            "m3_water": "M³ agua",
            "m3_gas": "M³ gas",
            "cost": "Costo total (CLP)",
            "dias": "Días facturados",
        }
        _fecha = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
        _pesos = {"step": "1", "min": "0"}
        widgets = {
            "year": forms.NumberInput(attrs={"min": 2000, "max": 2100}),
            "m3_water": forms.NumberInput(attrs={"step": "0.01", "min": "0"}),
            "m3_gas": forms.NumberInput(attrs={"step": "0.01", "min": "0"}),
            "cost": forms.NumberInput(attrs=_pesos),
            "boleta_numero": forms.TextInput(attrs={"inputmode": "numeric"}),
            "fecha_emision": _fecha,
            "periodo_desde": _fecha,
            "periodo_hasta": _fecha,
            "gas_bruto": forms.NumberInput(attrs=_pesos),
            "descuento": forms.NumberInput(attrs=_pesos),
            "iva": forms.NumberInput(attrs=_pesos),
            "lectura_anterior": forms.NumberInput(attrs={"step": "any", "min": "0"}),
            "lectura_actual": forms.NumberInput(attrs={"step": "any", "min": "0"}),
            "factor": forms.NumberInput(attrs={"step": "any", "min": "0"}),
            "dias": forms.NumberInput(attrs={"step": "1", "min": "1", "max": "62"}),
            "archivo_fuente": forms.TextInput(attrs={"placeholder": "METROGAS MAYO 2025.pdf"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Por defecto se propone el mes en curso, que es lo que se suele cargar.
        hoy = timezone.localdate()
        self.fields["year"].initial = hoy.year
        self.fields["month_choice"].initial = months.CHOICES[hoy.month - 1][0]
        _aplicar_clase(self)

    def campos_boleta(self):
        return [self[nombre] for nombre in CAMPOS_BOLETA]

    @property
    def errores_en_boleta(self) -> bool:
        return any(nombre in self.errors for nombre in CAMPOS_BOLETA)

    def clean_year(self) -> int:
        anio = self.cleaned_data["year"]
        if not 2000 <= anio <= 2100:
            raise forms.ValidationError("El año debe estar entre 2000 y 2100.")
        return anio

    def clean(self):
        datos = super().clean()
        if all(datos.get(c) in (None, "") for c in ("m3_water", "m3_gas", "cost")):
            raise forms.ValidationError(
                "Ingresa al menos el consumo de agua, el de gas o el costo."
            )
        desde, hasta = datos.get("periodo_desde"), datos.get("periodo_hasta")
        if desde and hasta and hasta < desde:
            self.add_error("periodo_hasta", "El periodo no puede terminar antes de empezar.")
        return datos

    def campos_consumo(self) -> dict:
        """Lo que se pasa a services.registrar_consumo (sin usuario, año ni mes)."""
        limpio = self.cleaned_data
        return {c: limpio.get(c) for c in ("day", "m3_water", "m3_gas", "cost", *CAMPOS_BOLETA)}


class AdminGasConsumptionForm(GasConsumptionForm):
    """Igual que el anterior, pero el admin elige el usuario."""

    user = forms.ModelChoiceField(
        queryset=User.objects.order_by("username"),
        label="Usuario",
        required=True,
    )

    class Meta(GasConsumptionForm.Meta):
        fields = ["user"] + GasConsumptionForm.Meta.fields

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        _aplicar_clase(self)


class NotificacionesForm(forms.ModelForm):
    """Pestaña "Notificaciones" de la ficha: correo de reportes, frecuencia,
    formato y recordatorios de carga del cliente."""

    class Meta:
        model = Profile
        fields = ("report_email", "report_frequency", "report_format", "recordatorios_activos")
        labels = {
            "report_email": "Correo para reportes y avisos",
            "report_frequency": "Reporte automático",
            "report_format": "Formato del reporte",
            "recordatorios_activos": "Recordarle cuando no cargue el consumo a tiempo",
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["report_email"].required = False
        for nombre, campo in self.fields.items():
            if nombre != "recordatorios_activos":
                css = campo.widget.attrs.get("class", "")
                campo.widget.attrs["class"] = f"{css} {CLASE_CAMPO}".strip()


class ConfiguracionAvisosForm(forms.ModelForm):
    """Página Configuración del administrador."""

    class Meta:
        model = ConfiguracionAvisos
        fields = (
            "correos_admin", "recordatorio_gracia", "recordatorio_espacio", "recordatorio_maximo",
            "recordatorio_escalar", "reportes_activos", "dia_envio_reportes",
        )
        widgets = {
            "correos_admin": forms.Textarea(attrs={"rows": 3, "placeholder": "jefe@ematel.cl\nsoporte@ematel.cl"}),
            "recordatorio_gracia": forms.NumberInput(attrs={"min": 0, "max": 30}),
            "recordatorio_espacio": forms.NumberInput(attrs={"min": 1, "max": 30}),
            "recordatorio_maximo": forms.NumberInput(attrs={"min": 0, "max": 10}),
            "recordatorio_escalar": forms.NumberInput(attrs={"min": 1, "max": 90}),
            "dia_envio_reportes": forms.NumberInput(attrs={"min": 1, "max": 28}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre, campo in self.fields.items():
            if nombre != "reportes_activos":
                css = campo.widget.attrs.get("class", "")
                campo.widget.attrs["class"] = f"{css} {CLASE_CAMPO}".strip()

    def clean_correos_admin(self) -> str:
        from django.core.validators import validate_email

        texto = self.cleaned_data.get("correos_admin") or ""
        correos = [c for c in re.split(r"[\s,;]+", texto) if c]
        malos = []
        for c in correos:
            try:
                validate_email(c)
            except forms.ValidationError:
                malos.append(c)
        if malos:
            raise forms.ValidationError(f"Correo no válido: {', '.join(malos)}")
        return "\n".join(correos)

    def clean_dia_envio_reportes(self) -> int:
        dia = self.cleaned_data["dia_envio_reportes"]
        if not 1 <= dia <= 28:
            raise forms.ValidationError("Elige un día entre 1 y 28 (existe en todos los meses).")
        return dia

    def clean(self):
        datos = super().clean()
        gracia, escalar = datos.get("recordatorio_gracia"), datos.get("recordatorio_escalar")
        if gracia is not None and escalar is not None and escalar < gracia:
            self.add_error("recordatorio_escalar", "El aviso al administrador debe ir después del primer recordatorio.")
        return datos
