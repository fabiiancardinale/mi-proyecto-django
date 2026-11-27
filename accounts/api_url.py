"""Rutas de la API REST. Se montan bajo ``/api/`` en ematel_site/urls.py."""

from django.urls import path

from . import api_admin
from .api_views import (
    MeView, boleta, boletas_mes, consumption_series, guardar_boletas, importar_consumo,
    leer_boletas, my_consumption, notificaciones, panel,
)

urlpatterns = [
    path("me/", MeView.as_view(), name="api_me"),
    path("c_series/", consumption_series, name="api_c_series"),
    path("consumption/", my_consumption, name="api_my_consumption"),
    path("consumption/importar/", importar_consumo, name="api_importar_consumo"),
    path("consumption/<int:pk>/boletas/", boletas_mes, name="api_boletas_mes"),
    path("boletas/<int:pk>/", boleta, name="api_boleta"),
    path("consumption/boletas/leer/", leer_boletas, name="api_leer_boletas"),
    path("consumption/boletas/guardar/", guardar_boletas, name="api_guardar_boletas"),
    path("panel/", panel, name="api_panel"),
    path("notificaciones/", notificaciones, name="api_notificaciones"),
    path("admin/resumen/", api_admin.resumen, name="api_admin_resumen"),
    path("clientes/", api_admin.clientes, name="api_clientes"),
    path("clientes/<int:pk>/", api_admin.cliente, name="api_cliente"),
]
