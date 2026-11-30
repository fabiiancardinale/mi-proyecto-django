# accounts/views.py
"""Vistas del panel EMATEL.

Las vistas solo hacen tres cosas: validar la entrada, delegar en la capa de
servicios y armar el contexto de la plantilla. La logica de negocio vive en
``accounts.services``, el manejo de meses en ``accounts.months`` y la
generacion de reportes en ``accounts.reports``.
"""

from __future__ import annotations

import json
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.core.mail import EmailMessage
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Count, Q
from django.db.models.deletion import ProtectedError
from django.http import Http404, HttpRequest, HttpResponse, JsonResponse, QueryDict
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from . import boletas, importar_excel, lector_boletas, months, recordatorios, reportes_auto, reports, services
from .forms import (
    AdminCreateUserForm,
    AdminEditUserForm,
    AdminGasConsumptionForm,
    ConfiguracionAvisosForm,
    GasConsumptionForm,
    LoginForm,
    NotificacionesForm,
    PreferenciasReporteForm,
    ProfileForm,
    ProfilePanelForm,
)
from .models import ConfiguracionAvisos, GasConsumption, Profile, RecordatorioEnviado, ReporteEnviado, User

# =============================================================================
# Permisos por rol
# =============================================================================
def redirect_by_role(user) -> str:
    """Nombre de la ruta a la que corresponde enviar a este usuario."""
    if getattr(user, "is_superuser", False):
        return "admin_dashboard"
    return "admin_dashboard" if user.is_admin() else "user_dashboard"


def role_required(*roles):
    """Restringe una vista a ciertos roles.

    Compara siempre contra los codigos internos ("admin"/"user"), nunca contra
    las etiquetas visibles. Los superusuarios pasan siempre.
    """
    roles_permitidos = {str(r).strip().casefold() for r in roles}

    def decorador(vista):
        @wraps(vista)
        def envoltura(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect("login")
            if getattr(request.user, "is_superuser", False):
                return vista(request, *args, **kwargs)

            rol = (getattr(request.user, "role", "") or "").strip().casefold()
            if rol not in roles_permitidos:
                return redirect(redirect_by_role(request.user))
            return vista(request, *args, **kwargs)

        return envoltura

    return decorador


admin_required = role_required(User.Roles.ADMIN)
user_required = role_required(User.Roles.USER, User.Roles.ADMIN)


# =============================================================================
# Autenticacion
# =============================================================================
def login_view(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect(redirect_by_role(request.user))

    form = LoginForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        usuario = authenticate(
            request,
            username=form.cleaned_data["username"],
            password=form.cleaned_data["password"],
        )
        if usuario is not None:
            login(request, usuario)
            return redirect(redirect_by_role(usuario))
        form.add_error(None, "Credenciales inválidas.")

    return render(request, "login.html", {"form": form})


def home(request: HttpRequest) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect(redirect_by_role(request.user))
    return render(request, "home.html")


def logout_view(request: HttpRequest) -> HttpResponse:
    logout(request)
    return redirect("login")


# =============================================================================
# Panel de administracion
# =============================================================================
def _entero_o_none(valor) -> int | None:
    return int(valor) if valor and str(valor).isdigit() else None


def _filtros_de_usuarios(request: HttpRequest):
    """Aplica busqueda, rol y estado al listado de usuarios."""
    texto = (request.GET.get("q") or "").strip()
    rol = (request.GET.get("role") or "").strip()
    estado = (request.GET.get("status") or "").strip()

    usuarios = User.objects.select_related("profile").order_by("id")
    if texto:
        usuarios = usuarios.filter(
            Q(username__icontains=texto) | Q(email__icontains=texto)
        )
    if rol in dict(User.Roles.choices):
        usuarios = usuarios.filter(role=rol)
    if estado == "activos":
        usuarios = usuarios.filter(is_active=True)
    elif estado == "inactivos":
        usuarios = usuarios.filter(is_active=False)

    return usuarios, texto, rol, estado


def _ficha_usuario(u: User) -> dict:
    """Datos de un usuario para los modales de detalle y edicion.

    Se entregan como JSON (``json_script``) en vez de repetir quince atributos
    ``data-*`` en cada boton de la tabla.
    """
    perfil = getattr(u, "profile", None)
    fecha = lambda f, fmt="%d/%m/%Y": f.strftime(fmt) if f else ""  # noqa: E731
    ultimo = timezone.localtime(u.last_login) if u.last_login else None
    return {
        "id": u.id,
        "username": u.username,
        "email": u.email or "",
        "role": u.role,
        "role_label": u.get_role_display(),
        "is_active": u.is_active,
        "date_joined": fecha(timezone.localtime(u.date_joined), "%d/%m/%Y %H:%M"),
        "last_login": fecha(ultimo, "%d/%m/%Y %H:%M"),
        "location": perfil.location if perfil else "",
        "external_id": perfil.external_id if perfil else "",
        "manager_name": perfil.manager_name if perfil else "",
        "phone": perfil.phone if perfil else "",
        "address": perfil.address if perfil else "",
        "link": perfil.link if perfil else "",
        "last_maintenance": fecha(perfil.last_maintenance) if perfil else "",
        "next_maintenance": fecha(perfil.next_maintenance) if perfil else "",
        "maintenance_interval_months": perfil.maintenance_interval_months if perfil else None,
        "fecha_puesta_marcha": fecha(perfil.fecha_puesta_marcha, "%Y-%m-%d") if perfil else "",
        "recordatorios_activos": perfil.recordatorios_activos if perfil else True,
        "edit_url": reverse("usuario_editar", args=[u.id]),
    }


def _conteo_usuarios() -> dict:
    """Indicadores de la cabecera del panel, en una sola consulta."""
    conteo = User.objects.aggregate(
        total=Count("id"),
        activos=Count("id", filter=Q(is_active=True)),
    )
    conteo["inactivos"] = conteo["total"] - conteo["activos"]
    conteo["sin_link"] = Profile.objects.filter(Q(link="") | Q(link__isnull=True)).count()
    return conteo


@admin_required
def admin_dashboard(request: HttpRequest) -> HttpResponse:
    """Pagina principal del administrador: solo metricas y resumenes."""
    # Enlaces antiguos apuntaban a secciones de esta pagina (?q=..., ?selected_user=...).
    if _entero_o_none(request.GET.get("selected_user")):
        return redirect("usuario_detalle", pk=int(request.GET["selected_user"]))
    if any(request.GET.get(k) for k in ("q", "role", "status", "page")):
        return redirect(f"{reverse('usuarios_lista')}?{request.GET.urlencode()}")

    return render(request, "admin/panel.html", {"r": services.resumen_panel()})


@admin_required
def admin_consumo(request: HttpRequest) -> HttpResponse:
    """La antigua pestaña Consumo: ahora todo vive en la ficha de cada cliente."""
    pk = _entero_o_none(request.GET.get("selected_user"))
    if pk:
        return redirect("usuario_detalle", pk=pk)
    return redirect("usuarios_lista")


def _contexto_lector(form) -> dict:
    """Si "Subir boletas" está disponible y si el modal parte en esa opción
    (no, si vuelve con errores del formulario manual)."""
    activo = bool(settings.ANTHROPIC_API_KEY)
    return {"lector_activo": activo, "inicio_boletas": activo and not form.errors}


@admin_required
def usuario_detalle(request: HttpRequest, pk: int) -> HttpResponse:
    """Ficha del cliente: datos, indicadores, gráficos, alta de consumo y registros."""
    cliente = get_object_or_404(User.objects.select_related("profile"), pk=pk)

    if request.method == "POST":
        datos = request.POST.copy()
        datos["user"] = str(cliente.pk)  # el cliente lo fija la URL, no el formulario
        form = AdminGasConsumptionForm(datos)
        if form.is_valid():
            limpio = form.cleaned_data
            try:
                registro, _ = services.registrar_consumo(
                    user=cliente,
                    year=limpio["year"],
                    month=limpio.get("month_choice"),
                    **form.campos_consumo(),
                )
            except services.MesInvalido as exc:
                messages.error(request, str(exc))
            else:
                messages.success(
                    request, f"Consumo guardado ({registro.month_label} {registro.year})."
                )
                return redirect("usuario_detalle", pk=cliente.pk)
        else:
            messages.error(request, "Revisa los datos del formulario.")
    else:
        form = AdminGasConsumptionForm(initial={"user": cliente.pk})

    hoy = timezone.localdate()
    filas = services.historial(cliente)

    return render(request, "admin/cliente.html", {
        "cliente": cliente,
        "perfil": getattr(cliente, "profile", None),
        "form": form,
        "r": services.resumen_cliente(cliente, hoy),
        "antes_despues": services.antes_despues(cliente),
        **_contexto_lector(form),
        "pendiente": recordatorios.pendiente(cliente),
        **_contexto_notificaciones(cliente),
        "series": services.series_por_anio(cliente),
        "rows": filas,
        "years_in_rows": sorted({f.year for f in filas}, reverse=True),
        "fichas": {cliente.id: _ficha_usuario(cliente)},
        # Si el registro falló, la página vuelve con el modal abierto y sus errores.
        "abrir_registro": request.method == "POST",
    })


@admin_required
def admin_chart_data(request: HttpRequest) -> JsonResponse:
    """Datos de los graficos para un usuario, o globales si no se indica."""
    hoy = timezone.localdate()
    try:
        anio_actual = int(request.GET.get("year_now") or hoy.year)
        anio_previo = int(request.GET.get("year_prev") or anio_actual - 1)
    except ValueError:
        return JsonResponse({"ok": False, "error": "Año inválido."}, status=400)

    return JsonResponse({"chart_data": services.datos_comparativa(
        user_id=_entero_o_none(request.GET.get("user_id")),
        anio_actual=anio_actual,
        anio_previo=anio_previo,
    )})


@admin_required
@require_POST
def admin_add_consumption(request: HttpRequest) -> JsonResponse:
    """Alta de consumo por JSON, para integraciones externas."""
    try:
        datos = json.loads(request.body or "{}")
        usuario = User.objects.get(pk=int(datos["user_id"]))
        anio = int(datos["year"])
    except (KeyError, ValueError, TypeError, json.JSONDecodeError):
        return JsonResponse({"ok": False, "error": "Parámetros inválidos."}, status=400)
    except User.DoesNotExist:
        return JsonResponse({"ok": False, "error": "El usuario no existe."}, status=404)

    try:
        registro, creado = services.registrar_consumo(
            user=usuario,
            year=anio,
            month=datos.get("month"),
            day=datos.get("day"),
            m3_water=datos.get("m3_water"),
            m3_gas=datos.get("m3_gas"),
            cost=datos.get("cost"),
        )
    except services.MesInvalido as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)

    return JsonResponse({"ok": True, "id": registro.id, "creado": creado})


# =============================================================================
# Panel de usuario
# =============================================================================
@user_required
def user_dashboard(request: HttpRequest) -> HttpResponse:
    """Panel del cliente: su consumo, comparativas y reportes."""
    usuario = request.user
    perfil = getattr(usuario, "profile", None)

    if request.method == "POST":
        form = GasConsumptionForm(request.POST)
        if form.is_valid():
            datos = form.cleaned_data
            try:
                services.registrar_consumo(
                    user=usuario,
                    year=datos["year"],
                    month=datos.get("month_choice"),
                    **form.campos_consumo(),
                )
            except services.MesInvalido as exc:
                messages.error(request, str(exc))
            else:
                messages.success(request, "Consumo guardado correctamente.")
                return redirect("user_dashboard")
        else:
            messages.error(request, "Revisa los datos del formulario.")
    else:
        form = GasConsumptionForm()

    filas = services.historial(usuario)

    # Misma estructura que la ficha del cliente que ve el admin.
    return render(request, "user_dashboard.html", {
        "profile": perfil,
        "form": form,
        "r": services.resumen_cliente(usuario),
        "antes_despues": services.antes_despues(usuario),
        **_contexto_lector(form),
        "pendiente": recordatorios.pendiente(usuario),
        "rows": filas,
        "years_in_rows": services.anios_disponibles(usuario),
        "series": services.series_por_anio(usuario),
        # Año del reporte descargable: el más reciente con registros.
        "year_now": filas[0].year if filas else None,
        # Si el registro falló, la página vuelve con el modal abierto y sus errores.
        "abrir_registro": request.method == "POST",
    })


@user_required
@require_POST
def importar_consumo(request: HttpRequest) -> JsonResponse:
    """Carga de Excel desde el modal "Registrar consumo".

    Sin ``confirmar`` devuelve la vista previa; con ``confirmar=1`` guarda
    según ``modo`` (``solo_nuevos`` o ``reemplazar``). El cliente carga su
    propio consumo; el admin indica el cliente con ``user_id``.
    """
    usuario = request.user
    pk = _entero_o_none(request.POST.get("user_id"))
    if pk and request.user.is_admin():
        usuario = get_object_or_404(User, pk=pk)

    confirmar = request.POST.get("confirmar") == "1"
    datos, estado = importar_excel.procesar(
        usuario,
        request.FILES.get("archivo"),
        confirmar=confirmar,
        modo=request.POST.get("modo"),
    )
    if confirmar and estado == 200:
        messages.success(request, importar_excel.mensaje_resultado(datos))
    return JsonResponse(datos, status=estado)


def plantilla_consumo(request: HttpRequest) -> HttpResponse:
    """Plantilla vacía para cargar consumos. No tiene datos, así que es pública
    (la app la abre en el navegador sin sesión)."""
    respuesta = HttpResponse(
        importar_excel.plantilla(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    respuesta["Content-Disposition"] = 'attachment; filename="plantilla_consumos_ematel.xlsx"'
    return respuesta

# =============================================================================
# Boletas adjuntas
# =============================================================================
def _registro_visible(request: HttpRequest, pk: int) -> GasConsumption:
    """El mes pedido, si es del usuario o si quien pide es administrador."""
    registro = get_object_or_404(GasConsumption.objects.select_related("user"), pk=pk)
    if not boletas.puede_ver(request.user, registro):
        raise Http404
    return registro


def _boleta_visible(request: HttpRequest, pk: int):
    boleta = boletas.obtener(pk)
    if not boletas.puede_ver(request.user, boleta.consumo):
        raise Http404
    return boleta


def _volver_a_registros(request: HttpRequest, registro: GasConsumption):
    if request.user.is_admin() and registro.user_id != request.user.id:
        return redirect(reverse("usuario_detalle", args=[registro.user_id]) + "#registros")
    return redirect(reverse("user_dashboard") + "#registros")


@user_required
def ver_boleta(request: HttpRequest, pk: int) -> HttpResponse:
    """Muestra una boleta en el navegador (o la descarga con ?descargar=1)."""
    boleta = _boleta_visible(request, pk)
    return boletas.respuesta(boleta, descargar=request.GET.get("descargar") == "1")


@user_required
@require_POST
def subir_boleta(request: HttpRequest, pk: int) -> HttpResponse:
    """Agrega una o más boletas a un mes desde la tabla de registros."""
    registro = _registro_visible(request, pk)
    try:
        archivos = boletas.validar_varios(request.FILES.getlist("archivo"))
        for archivo in archivos:
            boletas.adjuntar(registro, archivo)
    except boletas.BoletaInvalida as exc:
        messages.error(request, str(exc))
    else:
        n = len(archivos)
        messages.success(
            request,
            f"{'Boleta guardada' if n == 1 else f'{n} boletas guardadas'} en {registro.month_label} {registro.year}.",
        )
    return _volver_a_registros(request, registro)


@user_required
@require_POST
def quitar_boleta(request: HttpRequest, pk: int) -> HttpResponse:
    boleta = _boleta_visible(request, pk)
    registro = boleta.consumo
    boletas.quitar(boleta)
    messages.success(request, f"Se quitó una boleta de {registro.month_label} {registro.year}.")
    return _volver_a_registros(request, registro)


def _usuario_destino(request: HttpRequest) -> User:
    """El propio usuario o, si es admin y lo indica, el cliente de la ficha."""
    pk = _entero_o_none(request.POST.get("user_id"))
    if pk and request.user.is_admin():
        return get_object_or_404(User, pk=pk)
    return request.user


@user_required
@require_POST
def leer_boletas(request: HttpRequest) -> JsonResponse:
    """Paso 1 de "Subir boletas": la IA lee los archivos. No guarda nada."""
    datos, estado = lector_boletas.procesar_lectura(_usuario_destino(request), request.FILES.getlist("archivo"))
    return JsonResponse(datos, status=estado)


@user_required
@require_POST
def guardar_boletas(request: HttpRequest) -> JsonResponse:
    """Paso 2: guarda los meses revisados y adjunta cada archivo a su mes."""
    datos, estado = lector_boletas.procesar_guardado(
        _usuario_destino(request),
        request.FILES.getlist("archivo"),
        request.POST.get("filas"),
        request.POST.get("modo"),
    )
    if estado == 200:
        messages.success(request, datos["mensaje"])
    return JsonResponse(datos, status=estado)


def boleta_firmada(request: HttpRequest, token: str) -> HttpResponse:
    """Enlace temporal que usa la app para abrir la boleta en el navegador."""
    return boletas.respuesta(boletas.desde_enlace(token))

# =============================================================================
# Notificaciones del cliente y configuración general
# =============================================================================
BASE_FECHA_HABITUAL = {
    "historial": "según cuándo carga habitualmente",
    "emision": "estimada con la emisión de sus boletas",
    "defecto": "estimada (aún no hay historial)",
}


def _contexto_notificaciones(cliente: User, form=None) -> dict:
    perfil = getattr(cliente, "profile", None)
    config = ConfiguracionAvisos.actual()
    hoy = timezone.localdate()
    envios = sorted(
        [
            *({"fecha": a.enviado, "tipo": "Recordatorio" if a.tipo == "cliente" else "Aviso al admin",
               "detalle": f"{months.etiqueta(a.month)} {a.year}", "ok": True}
              for a in RecordatorioEnviado.objects.filter(user=cliente)[:15]),
            *({"fecha": r.enviado, "tipo": f"Reporte {r.get_tipo_display().lower()}",
               "detalle": f"{r.destino} · {r.formato.upper()}", "ok": r.ok, "error": r.error}
              for r in ReporteEnviado.objects.filter(user=cliente)[:15]),
        ],
        key=lambda e: e["fecha"], reverse=True,
    )[:15]
    pendiente = recordatorios.pendiente(cliente)
    return {
        "notif_form": form or NotificacionesForm(instance=perfil),
        "config": config,
        "envios": envios,
        "proximo_reporte": reportes_auto.proximo_envio(
            perfil.report_frequency if perfil else "off", hoy, config.dia_envio_reportes
        ) if config.reportes_activos else None,
        "base_fecha": BASE_FECHA_HABITUAL.get(pendiente.base, "") if pendiente else "",
    }


@admin_required
@require_POST
def guardar_notificaciones(request: HttpRequest, pk: int) -> HttpResponse:
    cliente = get_object_or_404(User, pk=pk)
    perfil, _ = Profile.objects.get_or_create(user=cliente)
    form = NotificacionesForm(request.POST, instance=perfil)
    if form.is_valid():
        form.save()
        messages.success(request, "Notificaciones guardadas.")
    else:
        messages.error(request, " ".join(e for lista in form.errors.values() for e in lista))
    return redirect(reverse("usuario_detalle", args=[pk]) + "#notificaciones")


@admin_required
@require_POST
def enviar_reporte_cliente(request: HttpRequest, pk: int) -> HttpResponse:
    """Botón "Enviar reporte ahora" de la pestaña Notificaciones."""
    cliente = get_object_or_404(User.objects.select_related("profile"), pk=pk)
    try:
        envio = reportes_auto.enviar_manual(cliente)
    except ValueError as exc:
        messages.error(request, str(exc))
    else:
        if envio.ok:
            messages.success(request, f"Reporte enviado a {envio.destino}.")
        else:
            messages.error(request, f"No se pudo enviar el reporte: {envio.error}")
    return redirect(reverse("usuario_detalle", args=[pk]) + "#notificaciones")


@admin_required
def configuracion(request: HttpRequest) -> HttpResponse:
    """Ajustes generales de recordatorios, reportes y avisos al administrador."""
    config = ConfiguracionAvisos.actual()
    if request.method == "POST":
        form = ConfiguracionAvisosForm(request.POST, instance=config)
        if form.is_valid():
            form.save()
            messages.success(request, "Configuración guardada.")
            return redirect("configuracion")
        messages.error(request, "Revisa los datos marcados.")
    else:
        form = ConfiguracionAvisosForm(instance=config)

    hoy = timezone.localdate()
    clientes = User.objects.filter(role=User.Roles.USER, is_active=True, is_superuser=False)
    hoy_recordatorios = recordatorios.ejecutar(hoy, enviar=False)
    hoy_reportes = reportes_auto.ejecutar(hoy, enviar_correos=False)
    return render(request, "admin/configuracion.html", {
        "form": form,
        "config": config,
        "conteo": {
            "clientes": clientes.count(),
            "recordatorios": clientes.filter(profile__recordatorios_activos=True).count(),
            "reportes": clientes.exclude(profile__report_frequency=Profile.FrecuenciaReporte.NUNCA).count(),
        },
        "admins_por_defecto": recordatorios._admins(ConfiguracionAvisos(correos_admin="")),
        "hoy": {
            "recordatorios": hoy_recordatorios.clientes,
            "admin": hoy_recordatorios.admin,
            "reportes": hoy_reportes,
        },
        "envios_hoy": len(hoy_recordatorios.clientes) + len(hoy_reportes),
        # Sin SMTP (desarrollo), los correos solo se escriben en el log del servidor.
        "correo_configurado": "smtp" in settings.EMAIL_BACKEND,
    })


# =============================================================================
# Gestion de usuarios
# =============================================================================
@admin_required
def create_user(request: HttpRequest) -> HttpResponse:
    if request.method == "POST":
        uform = AdminCreateUserForm(request.POST)
        pform = ProfileForm(request.POST)

        if uform.is_valid() and pform.is_valid():
            with transaction.atomic():
                usuario = uform.save(commit=False)
                usuario.role = uform.cleaned_data["role"]
                usuario.is_staff = False
                usuario.is_superuser = False
                usuario.save()

                # La señal post_save ya creo el perfil: lo completamos.
                perfil, _ = Profile.objects.get_or_create(user=usuario)
                ProfileForm(request.POST, instance=perfil).save()

            messages.success(request, f"Usuario '{usuario.username}' creado correctamente.")
            return redirect("usuarios_lista")

        messages.error(request, "Revisa los campos, hay errores en el formulario.")
    else:
        uform = AdminCreateUserForm()
        pform = ProfileForm()

    return render(request, "register_user.html", {"uform": uform, "pform": pform})


@admin_required
@require_POST
def editar_usuario(request: HttpRequest, pk: int) -> JsonResponse:
    """Actualiza cuenta y perfil desde el modal del panel.

    Devuelve los errores campo por campo para que el modal los muestre.
    """
    usuario = get_object_or_404(User, pk=pk)
    perfil, _ = Profile.objects.get_or_create(user=usuario)

    uform = AdminEditUserForm(request.POST, instance=usuario)
    pform = ProfilePanelForm(request.POST, instance=perfil)

    if not (uform.is_valid() and pform.is_valid()):
        errores = {
            **{c: [str(e) for e in lista] for c, lista in uform.errors.items()},
            **{c: [str(e) for e in lista] for c, lista in pform.errors.items()},
        }
        return JsonResponse({"ok": False, "errores": errores}, status=400)

    # Un admin no puede dejarse fuera del panel a si mismo.
    if usuario == request.user:
        if not uform.cleaned_data.get("is_active"):
            return JsonResponse(
                {"ok": False, "errores": {"is_active": ["No puedes desactivar tu propia cuenta."]}},
                status=400,
            )
        if uform.cleaned_data.get("role") != User.Roles.ADMIN:
            return JsonResponse(
                {"ok": False, "errores": {"role": ["No puedes quitarte tu propio rol de administrador."]}},
                status=400,
            )

    with transaction.atomic():
        uform.save()
        pform.save()

    messages.success(request, f"Usuario '{usuario.username}' actualizado correctamente.")
    return JsonResponse({"ok": True})


@admin_required
@require_POST
def eliminar_usuario(request: HttpRequest, pk: int) -> HttpResponse:
    usuario = get_object_or_404(User, pk=pk)

    if usuario == request.user:
        messages.error(request, "No puedes eliminar tu propia cuenta.")
        return redirect("usuarios_lista")

    nombre = usuario.username
    try:
        usuario.delete()
        messages.success(request, f"Usuario '{nombre}' eliminado correctamente.")
    except ProtectedError:
        messages.error(
            request,
            "No se puede eliminar: tiene registros asociados "
            "(protegido por integridad referencial).",
        )
    return redirect("usuarios_lista")


@admin_required
def lista_usuarios(request: HttpRequest) -> HttpResponse:
    """Listado de clientes con busqueda, filtros, paginacion y edicion."""
    usuarios, texto, rol, estado = _filtros_de_usuarios(request)
    paginador = Paginator(usuarios, 15)
    pagina = paginador.get_page(request.GET.get("page"))

    # Filtros serializados para que la paginacion no los pierda.
    filtros = QueryDict(mutable=True)
    for clave, valor in (("q", texto), ("role", rol), ("status", estado)):
        if valor:
            filtros[clave] = valor
    filtros_qs = filtros.urlencode()
    if filtros_qs:
        filtros_qs += "&"

    return render(request, "admin/clientes.html", {
        "page_obj": pagina,
        "paginator": paginador,
        "fichas": {u.id: _ficha_usuario(u) for u in pagina},
        "q": texto,
        "role_filter": rol,
        "status_filter": estado,
        "filtros_qs": filtros_qs,
        "conteo": _conteo_usuarios(),
    })


# =============================================================================
# Reportes y preferencias
# =============================================================================
def _anio_pedido(valor) -> int:
    try:
        return int(valor) if valor else timezone.localdate().year
    except (TypeError, ValueError):
        raise Http404("Año inválido")


@user_required
def download_consumption_report(request: HttpRequest) -> HttpResponse:
    anio = _anio_pedido(request.GET.get("year"))
    formato = request.GET.get("format") or request.user.profile.report_format

    try:
        contenido, mime, nombre = reports.construir(request.user, anio, formato)
    except reports.FormatoNoSoportado:
        raise Http404("Formato no soportado")
    except reports.ReportlabNoInstalado as exc:
        return HttpResponse(str(exc), status=503, content_type="text/plain; charset=utf-8")

    respuesta = HttpResponse(contenido, content_type=mime)
    respuesta["Content-Disposition"] = f'attachment; filename="{nombre}"'
    return respuesta


@user_required
@require_POST
def email_consumption_report(request: HttpRequest) -> JsonResponse:
    try:
        datos = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"ok": False, "error": "Petición inválida."}, status=400)

    perfil = request.user.profile
    anio = _anio_pedido(datos.get("year"))
    formato = datos.get("format") or perfil.report_format
    destino = (datos.get("to") or perfil.report_email or request.user.email or "").strip()

    if not destino:
        return JsonResponse(
            {"ok": False, "error": "No hay email de destino configurado."}, status=400
        )

    try:
        contenido, mime, nombre = reports.construir(request.user, anio, formato)
    except reports.FormatoNoSoportado:
        return JsonResponse({"ok": False, "error": "Formato no soportado."}, status=400)
    except reports.ReportlabNoInstalado as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=503)

    correo = EmailMessage(
        subject=f"Reporte de consumo {anio}",
        body=f"Adjunto el reporte de consumo {anio} para {request.user.username}.",
        to=[destino],
    )
    correo.attach(nombre, contenido, mime)

    try:
        correo.send(fail_silently=False)
    except Exception as exc:  # el backend SMTP puede fallar por mil razones
        return JsonResponse(
            {"ok": False, "error": f"No se pudo enviar el correo: {exc}"}, status=502
        )

    return JsonResponse({"ok": True})


@user_required
@require_POST
def save_prefs(request: HttpRequest) -> JsonResponse:
    """Guarda las preferencias de reporte del usuario."""
    try:
        datos = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        return JsonResponse({"ok": False, "error": "Petición inválida."}, status=400)

    perfil = request.user.profile
    datos.setdefault("recordatorios_activos", perfil.recordatorios_activos)
    formulario = PreferenciasReporteForm(datos, instance=perfil)

    if not formulario.is_valid():
        return JsonResponse(
            {"ok": False, "errores": {c: [str(e) for e in l]
                                      for c, l in formulario.errors.items()}},
            status=400,
        )

    formulario.save()
    return JsonResponse({"ok": True})


# =============================================================================
# Errores
# =============================================================================
def custom_404(request: HttpRequest, exception) -> HttpResponse:
    return render(request, "404.html", status=404)
