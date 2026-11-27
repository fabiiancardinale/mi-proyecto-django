# accounts/tests.py
"""Batería de pruebas del panel EMATEL.

Cubre lo que el refactor tocó y, sobre todo, los errores concretos que se
corrigieron: normalización de meses, alta de consumo sin duplicados, permisos
por rol, y el link de Wecon editable desde la interfaz.
"""

import datetime
from decimal import Decimal

from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from . import months, reports, services
from .models import GasConsumption, Profile, User, sumar_meses


class MesesTest(TestCase):
    """accounts.months es la fuente única; antes había cuatro copias."""

    def test_reconoce_formatos_historicos(self):
        casos = {
            "may": "may", "Mayo": "may", "MAYO": "may", "mayo": "may",
            "may-24": "may", "may-2024": "may", "Mayo 2024": "may",
            5: "may", "5": "may", "05": "may",
            "septiembre": "sep", "setiembre": "sep", "sept": "sep",
            "september": "sep", "jan": "ene", "December": "dic",
            "Día": None,
        }
        for entrada, esperado in casos.items():
            with self.subTest(entrada=entrada):
                self.assertEqual(months.abreviar(entrada), esperado)

    def test_valores_no_reconocidos_devuelven_none(self):
        # El código viejo asumía enero en silencio y ensuciaba los datos.
        for basura in (None, "", "   ", "xyz", 0, 13, 99, "mes"):
            with self.subTest(basura=basura):
                self.assertIsNone(months.abreviar(basura))

    def test_indices_y_etiquetas(self):
        self.assertEqual(months.a_indice("ene"), 1)
        self.assertEqual(months.a_indice("dic"), 12)
        self.assertEqual(months.a_posicion("ene"), 0)
        self.assertEqual(months.etiqueta("may"), "Mayo")
        self.assertEqual(months.etiqueta("basura"), "—")

    def test_choices_tiene_doce_meses(self):
        self.assertEqual(len(months.CHOICES), 12)
        self.assertEqual(months.CHOICES[0], ("ene", "Enero"))


class SumarMesesTest(TestCase):
    def test_respeta_fin_de_mes(self):
        import datetime
        self.assertEqual(
            sumar_meses(datetime.date(2025, 1, 31), 1),
            datetime.date(2025, 2, 28),
        )
        self.assertEqual(
            sumar_meses(datetime.date(2024, 1, 31), 1),
            datetime.date(2024, 2, 29),  # bisiesto
        )
        self.assertEqual(
            sumar_meses(datetime.date(2025, 6, 15), 12),
            datetime.date(2026, 6, 15),
        )

    def test_none_devuelve_none(self):
        self.assertIsNone(sumar_meses(None, 12))


class RegistrarConsumoTest(TestCase):
    def setUp(self):
        self.usuario = User.objects.create_user("cliente", password="x")

    def test_crea_y_luego_actualiza_sin_duplicar(self):
        _, creado = services.registrar_consumo(
            user=self.usuario, year=2025, month="Mayo", m3_water=100, m3_gas=50
        )
        self.assertTrue(creado)

        registro, creado = services.registrar_consumo(
            user=self.usuario, year=2025, month="may-25", m3_water=120, m3_gas=60
        )
        self.assertFalse(creado)
        self.assertEqual(GasConsumption.objects.count(), 1)
        self.assertEqual(registro.m3_water, Decimal("120"))

    def test_registrar_gas_despues_no_borra_el_agua(self):
        services.registrar_consumo(user=self.usuario, year=2025, month="may", m3_water=100)
        registro, creado = services.registrar_consumo(
            user=self.usuario, year=2025, month="may", m3_gas=50
        )
        self.assertFalse(creado)
        registro.refresh_from_db()
        self.assertEqual(registro.m3_water, Decimal("100"))
        self.assertEqual(registro.m3_gas, Decimal("50"))

    def test_campos_vacios_del_formulario_no_borran_datos(self):
        # El formulario envía "" en los campos que el usuario deja en blanco.
        services.registrar_consumo(
            user=self.usuario, year=2025, month="may", m3_water=100, cost=5000, day=3
        )
        registro, _ = services.registrar_consumo(
            user=self.usuario, year=2025, month="may",
            m3_water="", m3_gas="40", cost="", day="",
        )
        registro.refresh_from_db()
        self.assertEqual(registro.m3_water, Decimal("100"))
        self.assertEqual(registro.m3_gas, Decimal("40"))
        self.assertEqual(registro.cost, Decimal("5000"))
        self.assertEqual(registro.day, 3)

    def test_un_cero_explicito_si_se_guarda(self):
        services.registrar_consumo(user=self.usuario, year=2025, month="may", m3_water=100)
        registro, _ = services.registrar_consumo(
            user=self.usuario, year=2025, month="may", m3_water=0
        )
        registro.refresh_from_db()
        self.assertEqual(registro.m3_water, Decimal("0"))

    def test_campo_no_informado_queda_vacio_al_crear(self):
        registro, _ = services.registrar_consumo(
            user=self.usuario, year=2025, month="may", m3_gas=50
        )
        registro.refresh_from_db()
        self.assertIsNone(registro.m3_water)
        self.assertIsNone(registro.cost)

    def test_normaliza_el_mes_al_guardar(self):
        registro, _ = services.registrar_consumo(
            user=self.usuario, year=2025, month="SEPTIEMBRE", m3_gas=10
        )
        self.assertEqual(registro.month, "sep")

    def test_guarda_el_dia(self):
        # El formulario recogía 'day' pero la vista nunca lo guardaba.
        registro, _ = services.registrar_consumo(
            user=self.usuario, year=2025, month="ene", day=15, m3_gas=1
        )
        self.assertEqual(registro.day, 15)

    def test_mes_invalido_lanza_error(self):
        with self.assertRaises(services.MesInvalido):
            services.registrar_consumo(user=self.usuario, year=2025, month="xyz")

    def test_acepta_coma_decimal(self):
        registro, _ = services.registrar_consumo(
            user=self.usuario, year=2025, month="ene", m3_water="12,50"
        )
        self.assertEqual(registro.m3_water, Decimal("12.50"))

    def test_restriccion_de_unicidad_en_base_de_datos(self):
        services.registrar_consumo(user=self.usuario, year=2025, month="ene", m3_gas=1)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                GasConsumption.objects.create(
                    user=self.usuario, year=2025, month="ene", m3_gas=2
                )


class SeriesYResumenTest(TestCase):
    def setUp(self):
        self.usuario = User.objects.create_user("cliente", password="x")
        for anio, mes, agua, gas, costo in [
            (2024, "may", 100, 50, 1000),
            (2024, "jun", 110, 55, 1100),
            (2025, "may", 120, 60, 1200),
        ]:
            services.registrar_consumo(
                user=self.usuario, year=anio, month=mes,
                m3_water=agua, m3_gas=gas, cost=costo,
            )

    def test_serie_anual_coloca_los_meses_en_su_posicion(self):
        serie = services.serie_anual(self.usuario.id, 2024)
        self.assertEqual(serie["water"][4], 100.0)  # mayo
        self.assertEqual(serie["water"][5], 110.0)  # junio
        self.assertEqual(serie["water"][0], 0.0)    # enero sin datos
        self.assertEqual(len(serie["water"]), 12)

    def test_datos_comparativa(self):
        datos = services.datos_comparativa(
            user_id=self.usuario.id, anio_actual=2025, anio_previo=2024
        )
        self.assertEqual(datos["years"], {"prev": 2024, "now": 2025})
        self.assertEqual(datos["water"]["prev"][4], 100.0)
        self.assertEqual(datos["water"]["now"][4], 120.0)
        self.assertEqual(len(datos["labels"]), 12)

    def test_comparativa_global_no_falla_sin_datos(self):
        datos = services.datos_comparativa(
            user_id=None, anio_actual=2025, anio_previo=2024
        )
        self.assertEqual(datos["water"]["now"], [0.0] * 12)

    def test_historial_calcula_variacion_interanual(self):
        filas = services.historial(self.usuario)
        mayo_2025 = next(f for f in filas if f.year == 2025 and f.month == "may")
        self.assertEqual(mayo_2025.diff_water, Decimal("20"))
        self.assertAlmostEqual(mayo_2025.pct_water, 20.0)

        # Junio 2024 no tiene año anterior con datos.
        junio_2024 = next(f for f in filas if f.year == 2024 and f.month == "jun")
        self.assertIsNone(junio_2024.diff_water)

    def test_resumen_anual(self):
        resumen = services.resumen_anual(self.usuario, 2024)
        self.assertEqual(resumen["total_water"], Decimal("210"))
        self.assertEqual(resumen["total_cost"], Decimal("2100"))
        self.assertEqual(resumen["water_avg"], Decimal("105"))

    def test_resumen_sin_anio_devuelve_claves_vacias(self):
        resumen = services.resumen_anual(self.usuario, None)
        self.assertIsNone(resumen["total_water"])
        self.assertIn("water_avg", resumen)

    def test_buscar_mes(self):
        registro, comparativa = services.buscar_mes(self.usuario, 2025, "Mayo")
        self.assertEqual(registro.m3_water, Decimal("120"))
        self.assertEqual(comparativa["prev_year"], 2024)
        self.assertEqual(comparativa["water_diff"], Decimal("20"))

    def test_buscar_mes_inexistente(self):
        registro, comparativa = services.buscar_mes(self.usuario, 2025, "Diciembre")
        self.assertIsNone(registro)
        self.assertIsNone(comparativa)

    def test_anios_disponibles_ordenados(self):
        self.assertEqual(services.anios_disponibles(self.usuario), [2025, 2024])


class ReportesTest(TestCase):
    def setUp(self):
        self.usuario = User.objects.create_user("cliente", password="x")
        # Se cargan desordenados a propósito.
        for mes, agua in [("dic", 30), ("ene", 10), ("jun", 20)]:
            services.registrar_consumo(
                user=self.usuario, year=2025, month=mes, m3_water=agua, cost=100
            )

    def test_filas_salen_en_orden_cronologico(self):
        # Antes se ordenaba por id, o sea por orden de carga.
        filas = reports.filas_del_anio(self.usuario, 2025)
        self.assertEqual([f[1] for f in filas], ["Enero", "Junio", "Diciembre"])

    def test_csv_incluye_cabecera_y_datos(self):
        contenido = reports.construir_csv(self.usuario, 2025).decode("utf-8-sig")
        self.assertIn("cliente", contenido)
        self.assertIn("M3_AGUA", contenido)
        self.assertIn("Enero", contenido)

    def test_pdf_es_un_pdf(self):
        contenido = reports.construir_pdf(self.usuario, 2025)
        self.assertTrue(contenido.startswith(b"%PDF"))

    def test_pdf_sin_datos_no_falla(self):
        contenido = reports.construir_pdf(self.usuario, 1999)
        self.assertTrue(contenido.startswith(b"%PDF"))

    def test_formato_no_soportado(self):
        with self.assertRaises(reports.FormatoNoSoportado):
            reports.construir(self.usuario, 2025, "xlsx")


class PermisosPorRolTest(TestCase):
    """El rol se guarda como 'admin'/'user'; nunca como la etiqueta visible."""

    def setUp(self):
        self.admin = User.objects.create_user("jefe", password="x", role="admin")
        self.cliente = User.objects.create_user("cliente", password="x", role="user")

    def test_anonimo_va_al_login(self):
        respuesta = self.client.get(reverse("admin_dashboard"))
        self.assertRedirects(respuesta, reverse("login"), fetch_redirect_response=False)

    def test_cliente_no_entra_al_panel_admin(self):
        self.client.force_login(self.cliente)
        respuesta = self.client.get(reverse("admin_dashboard"))
        self.assertRedirects(respuesta, reverse("user_dashboard"), fetch_redirect_response=False)

    def test_admin_entra_al_panel_admin(self):
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)

    def test_superusuario_pasa_siempre(self):
        raiz = User.objects.create_superuser("raiz", "r@e.cl", "x")
        raiz.role = "user"
        raiz.save()
        self.client.force_login(raiz)
        self.assertEqual(self.client.get(reverse("admin_dashboard")).status_code, 200)

    def test_cliente_no_puede_borrar_usuarios(self):
        self.client.force_login(self.cliente)
        respuesta = self.client.post(
            reverse("usuario_eliminar", args=[self.admin.id])
        )
        self.assertEqual(respuesta.status_code, 302)
        self.assertTrue(User.objects.filter(pk=self.admin.id).exists())


class FiltroDeUsuariosTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("jefe", password="x", role="admin")
        User.objects.create_user("farmacia", "f@e.cl", "x", role="user")
        self.client.force_login(self.admin)

    def _usuarios_en_tabla(self, respuesta):
        cuerpo = respuesta.content.decode().split("<tbody>")[1].split("</tbody>")[0]
        return cuerpo

    def test_filtro_por_rol_funciona(self):
        # Antes comparaba contra "Administrador" y siempre devolvía cero.
        cuerpo = self._usuarios_en_tabla(self.client.get("/usuarios/?role=user"))
        self.assertIn("farmacia", cuerpo)
        self.assertNotIn(">jefe<", cuerpo)

    def test_busqueda_por_texto(self):
        cuerpo = self._usuarios_en_tabla(self.client.get("/usuarios/?q=farma"))
        self.assertIn("farmacia", cuerpo)
        self.assertNotIn(">jefe<", cuerpo)

    def test_filtro_por_estado(self):
        User.objects.filter(username="farmacia").update(is_active=False)
        cuerpo = self._usuarios_en_tabla(self.client.get("/usuarios/?status=inactivos"))
        self.assertIn("farmacia", cuerpo)


class EditarUsuarioTest(TestCase):
    """El bug original: el link solo se podía tocar desde el admin de Django."""

    def setUp(self):
        self.admin = User.objects.create_user("jefe", password="x", role="admin")
        self.cliente = User.objects.create_user("farmacia", "f@e.cl", "x", role="user")
        self.client.force_login(self.admin)
        self.url = reverse("usuario_editar", args=[self.cliente.id])

    def _datos(self, **extra):
        base = {
            "username": "farmacia", "email": "f@e.cl",
            "role": "user", "is_active": "True",
        }
        base.update(extra)
        return base

    def test_actualiza_el_link_desde_la_interfaz(self):
        nuevo = "https://cloud.we-con.com.cn/device/AF-9921"
        respuesta = self.client.post(self.url, self._datos(link=nuevo))
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.json()["ok"])
        self.cliente.profile.refresh_from_db()
        self.assertEqual(self.cliente.profile.link, nuevo)

    def test_rechaza_esquema_peligroso(self):
        respuesta = self.client.post(self.url, self._datos(link="javascript:alert(1)"))
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("link", respuesta.json()["errores"])

    def test_rechaza_username_duplicado(self):
        respuesta = self.client.post(self.url, self._datos(username="jefe"))
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("username", respuesta.json()["errores"])

    def test_rechaza_email_invalido(self):
        respuesta = self.client.post(self.url, self._datos(email="no-es-un-email"))
        self.assertEqual(respuesta.status_code, 400)
        self.assertIn("email", respuesta.json()["errores"])

    def test_admin_no_puede_desactivarse_a_si_mismo(self):
        url = reverse("usuario_editar", args=[self.admin.id])
        respuesta = self.client.post(url, {
            "username": "jefe", "role": "admin", "is_active": "",
        })
        self.assertEqual(respuesta.status_code, 400)

    def test_admin_no_puede_quitarse_su_rol(self):
        url = reverse("usuario_editar", args=[self.admin.id])
        respuesta = self.client.post(url, {
            "username": "jefe", "role": "user", "is_active": "True",
        })
        self.assertEqual(respuesta.status_code, 400)

    def test_actualiza_datos_del_sitio(self):
        self.client.post(self.url, self._datos(
            location="Antofagasta", manager_name="Ana Ruiz", external_id="AF-01"
        ))
        perfil = Profile.objects.get(user=self.cliente)
        self.assertEqual(perfil.location, "Antofagasta")
        self.assertEqual(perfil.manager_name, "Ana Ruiz")


class PanelUsuarioTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("farmacia", "f@e.cl", "x", role="user")
        perfil = self.cliente.profile
        perfil.link = "https://cloud.we-con.com.cn/device/AF-1"
        perfil.save()
        self.client.force_login(self.cliente)

    def test_muestra_el_formulario_de_consumo(self):
        # La vista lo preparaba pero la plantilla nunca lo renderizaba.
        respuesta = self.client.get(reverse("user_dashboard"))
        self.assertContains(respuesta, 'name="month_choice"')
        self.assertContains(respuesta, "Registrar consumo")

    def test_el_usuario_puede_registrar_su_consumo(self):
        self.client.post(reverse("user_dashboard"), {
            "year": "2025", "month_choice": "may",
            "m3_water": "100", "m3_gas": "50",
        })
        self.assertTrue(
            GasConsumption.objects.filter(
                user=self.cliente, year=2025, month="may"
            ).exists()
        )

    def test_el_cliente_no_borra_el_costo_cargado_por_el_admin(self):
        services.registrar_consumo(
            user=self.cliente, year=2025, month="may", m3_water=100, cost=8000
        )
        self.client.post(reverse("user_dashboard"), {
            "year": "2025", "month_choice": "may", "m3_water": "", "m3_gas": "50",
        })
        registro = GasConsumption.objects.get(user=self.cliente, year=2025, month="may")
        self.assertEqual(registro.m3_water, Decimal("100"))
        self.assertEqual(registro.m3_gas, Decimal("50"))
        self.assertEqual(registro.cost, Decimal("8000"))

    def test_rechaza_consumo_sin_agua_ni_gas(self):
        self.client.post(reverse("user_dashboard"), {
            "year": "2025", "month_choice": "may",
        })
        self.assertEqual(GasConsumption.objects.count(), 0)

    def test_rechaza_anio_fuera_de_rango(self):
        self.client.post(reverse("user_dashboard"), {
            "year": "1800", "month_choice": "may", "m3_gas": "10",
        })
        self.assertEqual(GasConsumption.objects.count(), 0)

    def test_muestra_el_link_de_la_caldera(self):
        respuesta = self.client.get(reverse("user_dashboard"))
        self.assertContains(respuesta, "https://cloud.we-con.com.cn/device/AF-1")
        self.assertContains(respuesta, "Ver mi caldera")

    def test_avisa_cuando_no_hay_link(self):
        self.cliente.profile.link = ""
        self.cliente.profile.save()
        respuesta = self.client.get(reverse("user_dashboard"))
        self.assertContains(respuesta, "Aún no hay un link configurado")


class PreferenciasReporteTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("farmacia", "f@e.cl", "x", role="user")
        self.client.force_login(self.cliente)

    def test_guarda_preferencias_validas(self):
        respuesta = self.client.post(
            reverse("save_prefs"),
            data='{"report_frequency":"m","report_format":"csv","report_email":"a@b.cl"}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 200)
        self.cliente.profile.refresh_from_db()
        self.assertEqual(self.cliente.profile.report_frequency, "m")
        self.assertEqual(self.cliente.profile.report_email, "a@b.cl")

    def test_rechaza_valores_invalidos(self):
        # Antes se hacía setattr() directo con lo que llegara en el JSON.
        respuesta = self.client.post(
            reverse("save_prefs"),
            data='{"report_frequency":"cada-rato","report_email":"no-es-email"}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 400)
        self.cliente.profile.refresh_from_db()
        self.assertEqual(self.cliente.profile.report_frequency, "off")


class DescargaReportesTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("farmacia", "f@e.cl", "x", role="user")
        services.registrar_consumo(
            user=self.cliente, year=2025, month="may", m3_water=100, cost=1000
        )
        self.client.force_login(self.cliente)

    def test_descarga_csv(self):
        respuesta = self.client.get(reverse("download_report") + "?year=2025&format=csv")
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(respuesta["Content-Type"], "text/csv")
        self.assertIn("attachment", respuesta["Content-Disposition"])

    def test_descarga_pdf(self):
        respuesta = self.client.get(reverse("download_report") + "?year=2025&format=pdf")
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.content.startswith(b"%PDF"))

    def test_formato_desconocido_da_404(self):
        respuesta = self.client.get(reverse("download_report") + "?year=2025&format=doc")
        self.assertEqual(respuesta.status_code, 404)

    def test_envio_por_correo(self):
        from django.core import mail
        respuesta = self.client.post(
            reverse("email_report"),
            data='{"year":2025,"format":"csv","to":"destino@ematel.cl"}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["destino@ematel.cl"])

    def test_envio_sin_destinatario_falla_con_mensaje(self):
        self.cliente.email = ""
        self.cliente.save()
        self.cliente.profile.report_email = ""
        self.cliente.profile.save()
        respuesta = self.client.post(
            reverse("email_report"), data='{"year":2025}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 400)


class AltaDeConsumoAdminTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("jefe", password="x", role="admin")
        self.cliente = User.objects.create_user("farmacia", password="x", role="user")
        self.client.force_login(self.admin)

    def test_alta_por_formulario(self):
        r = self.client.post(reverse("usuario_detalle", args=[self.cliente.id]), {
            "year": "2025", "month_choice": "jul",
            "m3_water": "99.9", "m3_gas": "55.5", "cost": "300000",
        })
        self.assertRedirects(r, reverse("usuario_detalle", args=[self.cliente.id]))
        registro = GasConsumption.objects.get(user=self.cliente, year=2025, month="jul")
        self.assertEqual(registro.m3_water, Decimal("99.90"))
        self.assertEqual(registro.cost, Decimal("300000"))

    def test_el_cliente_lo_fija_la_url_y_no_el_formulario(self):
        otro = User.objects.create_user("hotel", password="x", role="user")
        self.client.post(reverse("usuario_detalle", args=[self.cliente.id]), {
            "user": otro.id, "year": "2025", "month_choice": "ago", "m3_gas": "10",
        })
        self.assertTrue(GasConsumption.objects.filter(user=self.cliente, month="ago").exists())
        self.assertFalse(GasConsumption.objects.filter(user=otro).exists())

    def test_alta_por_json(self):
        respuesta = self.client.post(
            reverse("admin_add_consumption"),
            data=f'{{"user_id":{self.cliente.id},"year":2025,"month":"Agosto","m3_gas":10}}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta.json()["ok"])
        self.assertTrue(
            GasConsumption.objects.filter(
                user=self.cliente, year=2025, month="ago"
            ).exists()
        )

    def test_json_con_mes_invalido(self):
        respuesta = self.client.post(
            reverse("admin_add_consumption"),
            data=f'{{"user_id":{self.cliente.id},"year":2025,"month":"xyz"}}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 400)

    def test_json_con_usuario_inexistente(self):
        respuesta = self.client.post(
            reverse("admin_add_consumption"),
            data='{"user_id":99999,"year":2025,"month":"ene"}',
            content_type="application/json",
        )
        self.assertEqual(respuesta.status_code, 404)

    def test_datos_de_graficos(self):
        services.registrar_consumo(
            user=self.cliente, year=2025, month="may", m3_water=100
        )
        respuesta = self.client.get(
            reverse("admin_chart_data")
            + f"?user_id={self.cliente.id}&year_now=2025&year_prev=2024"
        )
        datos = respuesta.json()["chart_data"]
        self.assertEqual(datos["water"]["now"][4], 100.0)


class PerfilTest(TestCase):
    def test_se_crea_perfil_automaticamente(self):
        usuario = User.objects.create_user("nuevo", password="x")
        self.assertTrue(Profile.objects.filter(user=usuario).exists())

    def test_calcula_proxima_mantencion(self):
        import datetime
        usuario = User.objects.create_user("nuevo", password="x")
        perfil = usuario.profile
        perfil.last_maintenance = datetime.date(2025, 1, 31)
        perfil.maintenance_interval_months = 6
        perfil.save()
        self.assertEqual(perfil.next_maintenance, datetime.date(2025, 7, 31))

    def test_hereda_el_email_para_reportes(self):
        usuario = User.objects.create_user("nuevo", "n@e.cl", "x")
        perfil = usuario.profile
        perfil.save()
        self.assertEqual(perfil.report_email, "n@e.cl")


class RutasTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("jefe", password="x", role="admin")

    def test_listado_de_usuarios_es_su_propia_pagina(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("usuarios_lista"))
        self.assertEqual(respuesta.status_code, 200)
        self.assertTemplateUsed(respuesta, "admin/clientes.html")

    def test_home_redirige_segun_rol(self):
        self.client.force_login(self.admin)
        respuesta = self.client.get(reverse("home"))
        self.assertRedirects(respuesta, reverse("admin_dashboard"))

    def test_login_muestra_error_con_credenciales_malas(self):
        respuesta = self.client.post(reverse("login"), {
            "username": "jefe", "password": "incorrecta",
        })
        self.assertEqual(respuesta.status_code, 200)
        self.assertContains(respuesta, "Credenciales inválidas")


class ApiAppMovilTest(TestCase):
    """Endpoints que consume la app Flutter."""

    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "clave-segura-1", role="user")
        self.otro = User.objects.create_user("colegio", "c@e.cl", "clave-segura-2", role="user")
        self.admin = User.objects.create_user("jefe", "j@e.cl", "clave-segura-3", role="admin")
        perfil = self.cliente.profile
        perfil.link = "https://example.com/wecon/1"
        perfil.save()

    def _token(self, usuario, clave):
        r = self.client.post("/api/auth/token/", {"username": usuario, "password": clave},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        return {"HTTP_AUTHORIZATION": f"Bearer {r.json()['access']}"}

    def test_panel_requiere_token(self):
        self.assertEqual(self.client.get("/api/panel/").status_code, 401)

    def test_panel_devuelve_resumen_series_e_historial(self):
        services.registrar_consumo(user=self.cliente, year=2025, month="may", m3_water=100, m3_gas=50, cost=1000)
        services.registrar_consumo(user=self.cliente, year=2026, month="may", m3_water=120, m3_gas=40)
        datos = self.client.get("/api/panel/", **self._token("hotel", "clave-segura-1")).json()
        self.assertEqual(datos["anio"], 2026)
        self.assertEqual(datos["perfil"]["link"], "https://example.com/wecon/1")
        self.assertEqual(datos["series"]["2026"]["water"][4], 120.0)
        self.assertIsNone(datos["series"]["2026"]["water"][0])
        self.assertAlmostEqual(datos["historial"][0]["pct_water"], 20.0)

    def test_registrar_por_api_y_completar_despues(self):
        auth = self._token("hotel", "clave-segura-1")
        r = self.client.post("/api/consumption/", {"year": 2026, "month": "Noviembre", "m3_water": 35},
                             content_type="application/json", **auth)
        self.assertEqual(r.status_code, 201)
        r = self.client.post("/api/consumption/", {"year": 2026, "month": "nov", "m3_gas": "120,5"},
                             content_type="application/json", **auth)
        self.assertEqual(r.status_code, 200)
        registro = GasConsumption.objects.get(user=self.cliente, year=2026, month="nov")
        self.assertEqual(registro.m3_water, Decimal("35"))
        self.assertEqual(registro.m3_gas, Decimal("120.5"))

    def test_registrar_valida_los_datos(self):
        auth = self._token("hotel", "clave-segura-1")
        r = self.client.post("/api/consumption/", {"year": 2026, "month": "xyz", "m3_gas": 1},
                             content_type="application/json", **auth)
        self.assertEqual(r.status_code, 400)
        self.assertIn("month", r.json()["errores"])
        r = self.client.post("/api/consumption/", {"year": 2026, "month": "nov"},
                             content_type="application/json", **auth)
        self.assertEqual(r.status_code, 400)

    def test_cliente_no_puede_ver_ni_escribir_a_otro(self):
        auth = self._token("hotel", "clave-segura-1")
        datos = self.client.get(f"/api/panel/?user_id={self.otro.id}", **auth).json()
        self.assertEqual(datos["usuario"]["username"], "hotel")
        self.client.post("/api/consumption/", {"user_id": self.otro.id, "year": 2026, "month": "nov",
                                               "m3_gas": 9, "cost": 999},
                         content_type="application/json", **auth)
        self.assertFalse(GasConsumption.objects.filter(user=self.otro).exists())
        # El user_id se ignora: el registro (con su costo) queda en su propia cuenta.
        self.assertEqual(GasConsumption.objects.get(user=self.cliente).cost, Decimal("999"))
        self.assertEqual(self.client.get("/api/clientes/", **auth).status_code, 403)

    def test_admin_lista_clientes_y_registra_por_otro(self):
        auth = self._token("jefe", "clave-segura-3")
        nombres = [c["username"] for c in self.client.get("/api/clientes/", **auth).json()]
        self.assertEqual(nombres, ["colegio", "hotel", "jefe"])
        r = self.client.post("/api/consumption/", {"user_id": self.otro.id, "year": 2026, "month": "nov",
                                                   "m3_gas": 9, "cost": 999},
                             content_type="application/json", **auth)
        self.assertEqual(r.status_code, 201)
        self.assertEqual(GasConsumption.objects.get(user=self.otro).cost, Decimal("999"))
        datos = self.client.get(f"/api/panel/?user_id={self.otro.id}", **auth).json()
        self.assertEqual(datos["usuario"]["username"], "colegio")


class ApiAdministracionTest(TestCase):
    """Endpoints de administración de la app móvil."""

    def setUp(self):
        self.admin = User.objects.create_user("jefe", "j@e.cl", "clave-segura-3", role="admin")
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "clave-segura-1", role="user")
        perfil = self.cliente.profile
        perfil.location = "Hotel Central"
        perfil.link = "https://example.com/wecon/1"
        perfil.save()

    def _auth(self, usuario, clave):
        r = self.client.post("/api/auth/token/", {"username": usuario, "password": clave},
                             content_type="application/json")
        return {"HTTP_AUTHORIZATION": f"Bearer {r.json()['access']}"}

    def _patch(self, pk, datos, auth):
        return self.client.patch(f"/api/clientes/{pk}/", datos, content_type="application/json", **auth)

    def test_superusuario_con_rol_usuario_es_admin_en_la_app(self):
        User.objects.create_superuser("root", "r@e.cl", "clave-segura-9")  # role queda "user"
        auth = self._auth("root", "clave-segura-9")
        panel = self.client.get("/api/panel/", **auth).json()
        self.assertTrue(panel["usuario"]["es_admin"])
        self.assertEqual(self.client.get("/api/admin/resumen/", **auth).status_code, 200)

    def test_cliente_no_accede_a_administracion(self):
        auth = self._auth("hotel", "clave-segura-1")
        self.assertFalse(self.client.get("/api/panel/", **auth).json()["usuario"]["es_admin"])
        for url in ("/api/admin/resumen/", "/api/clientes/", f"/api/clientes/{self.admin.id}/"):
            self.assertEqual(self.client.get(url, **auth).status_code, 403)

    def test_resumen_cuenta_sin_link_y_mantenciones(self):
        User.objects.create_superuser("root", "r@e.cl", "clave-segura-9")  # no cuenta como cliente
        colegio = User.objects.create_user("colegio", "c@e.cl", "clave-segura-2")
        p = colegio.profile
        p.next_maintenance = timezone.localdate() - datetime.timedelta(days=3)
        p.save()
        datos = self.client.get("/api/admin/resumen/", **self._auth("jefe", "clave-segura-3")).json()
        self.assertEqual(datos["conteo"]["total"], 4)
        self.assertEqual(datos["conteo"]["sin_link"], 1)
        self.assertEqual(datos["conteo"]["mantencion_vencida"], 1)
        self.assertEqual([c["username"] for c in datos["mantencion"]], ["colegio"])

    def test_crear_cliente_con_perfil(self):
        auth = self._auth("jefe", "clave-segura-3")
        r = self.client.post("/api/clientes/", {
            "username": "nuevo", "email": "n@e.cl", "role": "user",
            "password1": "Una-clave-larga-1", "password2": "Una-clave-larga-1",
            "location": "Planta Norte", "link": "https://example.com/w/9",
            "last_maintenance": "2026-01-10", "maintenance_interval_months": 6,
        }, content_type="application/json", **auth)
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["next_maintenance"], "2026-07-10")
        self.assertTrue(self.client.login(username="nuevo", password="Una-clave-larga-1"))

    def test_crear_cliente_valida(self):
        r = self.client.post("/api/clientes/", {
            "username": "hotel", "role": "user", "password1": "a", "password2": "b",
            "link": "javascript:alert(1)",
        }, content_type="application/json", **self._auth("jefe", "clave-segura-3"))
        self.assertEqual(r.status_code, 400)
        self.assertEqual({"username", "password2", "link"} - set(r.json()["errores"]), set())

    def test_editar_solo_cambia_lo_enviado(self):
        r = self._patch(self.cliente.id, {"link": "https://example.com/wecon/nuevo"},
                        self._auth("jefe", "clave-segura-3"))
        self.assertEqual(r.status_code, 200, r.content)
        self.cliente.refresh_from_db()
        self.assertEqual(self.cliente.profile.link, "https://example.com/wecon/nuevo")
        self.assertEqual(self.cliente.profile.location, "Hotel Central")
        self.assertEqual(self.cliente.email, "h@e.cl")
        self.assertTrue(self.cliente.is_active)

    def test_registrar_mantencion_recalcula_la_proxima(self):
        auth = self._auth("jefe", "clave-segura-3")
        self._patch(self.cliente.id, {"last_maintenance": "2025-01-01", "next_maintenance": "2025-06-01"}, auth)
        r = self._patch(self.cliente.id, {"last_maintenance": "2026-02-15"}, auth)
        self.assertEqual(r.json()["next_maintenance"], "2027-02-15")

    def test_desactivar_y_reactivar(self):
        auth = self._auth("jefe", "clave-segura-3")
        self.assertFalse(self._patch(self.cliente.id, {"is_active": False}, auth).json()["is_active"])
        self.assertTrue(self._patch(self.cliente.id, {"is_active": True}, auth).json()["is_active"])

    def test_admin_no_se_bloquea_a_si_mismo(self):
        auth = self._auth("jefe", "clave-segura-3")
        self.assertEqual(self._patch(self.admin.id, {"is_active": False}, auth).status_code, 400)
        self.assertEqual(self._patch(self.admin.id, {"role": "user"}, auth).status_code, 400)
        self.assertEqual(self.client.delete(f"/api/clientes/{self.admin.id}/", **auth).status_code, 400)

    def test_eliminar_cliente_borra_su_consumo(self):
        services.registrar_consumo(user=self.cliente, year=2026, month="nov", m3_gas=5)
        r = self.client.delete(f"/api/clientes/{self.cliente.id}/", **self._auth("jefe", "clave-segura-3"))
        self.assertEqual(r.status_code, 204)
        self.assertFalse(User.objects.filter(username="hotel").exists())
        self.assertFalse(GasConsumption.objects.exists())


class PaginasAdminSeparadasTest(TestCase):
    """Panel y Clientes en el menú; el consumo vive en la ficha de cada cliente."""

    def setUp(self):
        self.admin = User.objects.create_user("jefe", password="x", role="admin")
        self.cliente = User.objects.create_user("farmacia", "f@e.cl", "x", role="user")
        self.client.force_login(self.admin)

    def _paginas(self):
        return [reverse("admin_dashboard"), reverse("usuarios_lista"), reverse("create_user"),
                reverse("usuario_detalle", args=[self.cliente.id])]

    def test_el_menu_aparece_completo_en_todas_las_paginas(self):
        enlaces = [reverse("admin_dashboard"), reverse("usuarios_lista")]
        for url in self._paginas():
            with self.subTest(pagina=url):
                html = self.client.get(url).content.decode()
                for enlace in enlaces:
                    self.assertIn(f'href="{enlace}"', html)
                self.assertNotIn('<span>Consumo</span>', html)

    def test_marca_como_activa_la_pagina_actual(self):
        activo = f'href="{reverse("usuarios_lista")}" class="nav-item is-active"'
        for url in (reverse("create_user"), reverse("usuario_detalle", args=[self.cliente.id])):
            with self.subTest(pagina=url):
                self.assertIn(activo, self.client.get(url).content.decode())

    def test_el_panel_solo_muestra_resumenes(self):
        respuesta = self.client.get(reverse("admin_dashboard"))
        self.assertTemplateUsed(respuesta, "admin/panel.html")
        self.assertContains(respuesta, 'data-widget="consumo"')
        self.assertNotContains(respuesta, 'id="formEditar"')
        self.assertNotContains(respuesta, 'name="m3_water"')

    def test_enlaces_antiguos_redirigen_a_la_ficha(self):
        ficha = reverse("usuario_detalle", args=[self.cliente.id])
        for url in (reverse("admin_dashboard"), reverse("admin_consumo")):
            with self.subTest(origen=url):
                self.assertRedirects(self.client.get(f"{url}?selected_user={self.cliente.id}"), ficha)
        self.assertRedirects(self.client.get(reverse("admin_consumo")), reverse("usuarios_lista"))
        r = self.client.get(reverse("admin_dashboard") + "?q=farma")
        self.assertRedirects(r, reverse("usuarios_lista") + "?q=farma")

    def test_el_listado_lleva_a_la_ficha(self):
        r = self.client.get(reverse("usuarios_lista"))
        self.assertContains(r, f'href="{reverse("usuario_detalle", args=[self.cliente.id])}"')

    def test_la_ficha_muestra_todo_el_cliente(self):
        Profile.objects.filter(user=self.cliente).update(location="Santiago Centro", phone="+56 9 1111 2222")
        services.registrar_consumo(user=self.cliente, year=2025, month="mar", m3_gas=7, cost=1000)
        r = self.client.get(reverse("usuario_detalle", args=[self.cliente.id]))
        self.assertTemplateUsed(r, "admin/cliente.html")
        for texto in ("farmacia", "Santiago Centro", "+56 9 1111 2222", 'id="graficoGas"',
                      'name="m3_gas"', 'id="formEditar"', "Marzo"):
            self.assertContains(r, texto)
        self.assertContains(r, f'href="{reverse("usuarios_lista")}"')  # volver al listado

    def test_ficha_de_cliente_inexistente_da_404(self):
        self.assertEqual(self.client.get(reverse("usuario_detalle", args=[99999])).status_code, 404)

    def test_crear_cliente_vuelve_al_listado(self):
        r = self.client.post(reverse("create_user"), {
            "username": "hotel", "email": "h@e.cl", "role": "user",
            "password1": "Clave-segura-123", "password2": "Clave-segura-123",
            "maintenance_interval_months": 12,
        })
        self.assertRedirects(r, reverse("usuarios_lista"))

    def test_cliente_no_entra_a_las_paginas_admin(self):
        self.client.force_login(self.cliente)
        for url in (reverse("usuarios_lista"), reverse("usuario_detalle", args=[self.cliente.id])):
            with self.subTest(pagina=url):
                self.assertRedirects(self.client.get(url), reverse("user_dashboard"))


class ResumenPanelTest(TestCase):
    def setUp(self):
        self.hoy = datetime.date(2026, 3, 15)
        self.a = User.objects.create_user("a", password="x", role="user")
        self.b = User.objects.create_user("b", password="x", role="user")
        User.objects.create_user("jefe", password="x", role="admin")

    def test_compara_contra_el_mismo_periodo_del_anio_anterior(self):
        services.registrar_consumo(user=self.a, year=2026, month="feb", m3_gas=120)
        services.registrar_consumo(user=self.a, year=2025, month="feb", m3_gas=100)
        # Diciembre del año anterior queda fuera del periodo ene–mar.
        services.registrar_consumo(user=self.a, year=2025, month="dic", m3_gas=900)
        r = services.resumen_panel(self.hoy)
        self.assertEqual(r["consumo"]["gas"]["actual"], 120.0)
        self.assertEqual(r["consumo"]["gas"]["anterior"], 100.0)
        self.assertEqual(r["consumo"]["gas"]["variacion"], 20.0)
        self.assertIsNone(r["consumo"]["agua"]["variacion"])

    def test_clientes_pendientes_del_mes(self):
        services.registrar_consumo(user=self.a, year=2026, month="mar", m3_gas=1)
        r = services.resumen_panel(self.hoy)
        self.assertEqual(r["clientes"]["total"], 2)
        self.assertEqual(r["clientes"]["admins"], 1)
        self.assertEqual(r["reportados"], 1)
        self.assertEqual([u.username for u in r["sin_registro"]], ["b"])

    def test_ranking_y_sin_link(self):
        services.registrar_consumo(user=self.a, year=2026, month="ene", m3_gas=10)
        services.registrar_consumo(user=self.b, year=2026, month="ene", m3_gas=40)
        Profile.objects.filter(user=self.b).update(link="https://wecon.example/b")
        r = services.resumen_panel(self.hoy)
        self.assertEqual([f["user__username"] for f in r["ranking"]], ["b", "a"])
        self.assertEqual(r["ranking"][0]["pct"], 100)
        self.assertEqual([u.username for u in r["sin_link"]], ["a"])

    def test_mantenciones_vencidas_y_proximas(self):
        Profile.objects.filter(user=self.a).update(next_maintenance=datetime.date(2026, 3, 1))
        Profile.objects.filter(user=self.b).update(next_maintenance=datetime.date(2026, 4, 1))
        r = services.resumen_panel(self.hoy)
        self.assertEqual(r["mantencion_vencidas"], 1)
        self.assertEqual(r["mantencion_proximas"], 1)

    def test_sin_datos_no_falla(self):
        User.objects.all().delete()
        r = services.resumen_panel(self.hoy)
        self.assertEqual(r["reportados"], 0)
        self.assertEqual(r["ranking"], [])


class ResumenClienteTest(TestCase):
    def setUp(self):
        self.hoy = datetime.date(2026, 3, 15)
        self.cliente = User.objects.create_user("hotel", password="x", role="user")

    def test_compara_mismo_periodo_y_ultimo_mes(self):
        services.registrar_consumo(user=self.cliente, year=2026, month="feb", m3_gas=90)
        services.registrar_consumo(user=self.cliente, year=2025, month="feb", m3_gas=100)
        services.registrar_consumo(user=self.cliente, year=2025, month="nov", m3_gas=500)
        r = services.resumen_cliente(self.cliente, self.hoy)
        self.assertEqual(r["consumo"]["gas"]["actual"], 90.0)
        self.assertEqual(r["consumo"]["gas"]["variacion"], -10.0)
        self.assertEqual(r["ultimo"], "Febrero 2026")
        self.assertFalse(r["registrado_mes"])
        self.assertEqual(r["total_registros"], 3)

    def test_sin_registros(self):
        r = services.resumen_cliente(self.cliente, self.hoy)
        self.assertIsNone(r["ultimo"])
        self.assertEqual(r["total_registros"], 0)


class FichaClientePestanasTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("jefe", password="x", role="admin")
        self.cliente = User.objects.create_user("hotel", password="x", role="user")
        self.client.force_login(self.admin)
        self.url = reverse("usuario_detalle", args=[self.cliente.id])

    def test_tiene_las_tres_pestanas_y_el_boton_de_registro(self):
        r = self.client.get(self.url)
        for pestana in ("resumen", "registros", "datos"):
            self.assertContains(r, f'data-pestana="{pestana}"')
            self.assertContains(r, f'data-panel="{pestana}"')
        self.assertContains(r, 'data-abrir-modal="modalConsumo"')
        self.assertNotContains(r, "data-abierto")

    def test_si_el_registro_falla_vuelve_con_el_modal_abierto(self):
        r = self.client.post(self.url, {"year": "2025", "month_choice": "jul"})  # sin agua ni gas
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'id="modalConsumo" class="modal" aria-hidden="true" data-abierto')
        self.assertFalse(GasConsumption.objects.filter(user=self.cliente).exists())


class MiConsumoComoLaFichaTest(TestCase):
    """El cliente ve la misma estructura que la ficha del admin, sin sus opciones."""

    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        self.client.force_login(self.cliente)
        self.url = reverse("user_dashboard")

    def test_misma_estructura_de_pestanas_y_modal(self):
        services.registrar_consumo(user=self.cliente, year=2025, month="mar", m3_gas=7)
        r = self.client.get(self.url)
        for pestana in ("resumen", "registros", "datos"):
            self.assertContains(r, f'data-pestana="{pestana}"')
        self.assertContains(r, 'data-abrir-modal="modalConsumo"')
        self.assertContains(r, 'id="graficoGas"')
        self.assertContains(r, 'id="reportes"')

    def test_sin_opciones_de_administrador(self):
        r = self.client.get(self.url)
        self.assertContains(r, 'name="cost"')          # el cliente también registra sus costos
        self.assertNotContains(r, "data-user-id")      # solo carga Excel en su propia cuenta
        self.assertNotContains(r, "js-editar")
        self.assertNotContains(r, "usuarios/")         # nada de gestión de clientes
        self.assertNotContains(r, 'id="formEditar"')

    def test_si_falla_vuelve_con_el_modal_abierto(self):
        r = self.client.post(self.url, {"year": "2025", "month_choice": "jul"})
        self.assertContains(r, 'id="modalConsumo" class="modal" aria-hidden="true" data-abierto')


# ---------------------------------------------------------------------------
# Datos de la boleta y carga de Excel
# ---------------------------------------------------------------------------
def _excel(filas, titulo_hoja="Hoja1", encima=()):
    """Arma un .xlsx en memoria: filas de título opcionales y luego las filas dadas."""
    import io

    import openpyxl
    from django.core.files.uploadedfile import SimpleUploadedFile

    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = titulo_hoja
    for fila in (*encima, *filas):
        hoja.append(list(fila))
    salida = io.BytesIO()
    libro.save(salida)
    return SimpleUploadedFile(
        "consumos.xlsx", salida.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# Igual que la hoja "HISTORICO METROGAS" del Excel de Martín de Zamora.
ENCABEZADO_METROGAS = (
    "AÑO", "MES CONSUMO", "DESDE", "HASTA", "FECHA EMISIÓN", "N° BOLETA", "GAS (m³s)",
    "TOTAL ($)", "GAS BRUTO ($)", "DESCUENTO ($)", "IVA INCLUIDO ($)", "LECTURA ANTERIOR",
    "LECTURA ACTUAL", "FACTOR", "DÍAS INDICADOS", "COSTO $/m³s", "ARCHIVO FUENTE",
)
MAYO_2025 = (
    2025, "Mayo", datetime.datetime(2025, 5, 17), datetime.datetime(2025, 6, 16),
    datetime.datetime(2025, 6, 23), "58201029", 14515.13, 15777238, 19551880, 3774642,
    2519055, 616024, 623070, 2.060053, 31, 1086.95, "METROGAS MAYO 2025.pdf",
)
JUNIO_2025 = (
    2025, "Junio", datetime.datetime(2025, 6, 17), datetime.datetime(2025, 7, 15),
    datetime.datetime(2025, 7, 22), "58689425", 12937.71, 14231365, 17427095, 3195730,
    2272234, 623070, 629328, 2.067388, 29, 1099.99, "METROGAS JUNIO 2025.pdf",
)


class LecturaExcelTest(TestCase):
    def test_formato_boletas_con_titulos_encima(self):
        from . import importar_excel as ie

        archivo = _excel(
            [ENCABEZADO_METROGAS, MAYO_2025, JUNIO_2025, (None, "TOTAL", None, None, None, None, 27452.84)],
            titulo_hoja="HISTORICO METROGAS",
            encima=[("HISTÓRICO METROGAS | MARTÍN DE ZAMORA 5701",), ("Mes de consumo = mes de inicio",), ()],
        )
        lectura = ie.leer(archivo)
        self.assertEqual(lectura.formato, "boletas")
        self.assertEqual(lectura.errores, [])
        self.assertEqual([(f.year, f.month) for f in lectura.filas], [(2025, "may"), (2025, "jun")])
        mayo = lectura.filas[0].valores
        self.assertEqual(mayo["m3_gas"], Decimal("14515.13"))
        self.assertEqual(mayo["cost"], Decimal("15777238"))
        self.assertEqual(mayo["boleta_numero"], "58201029")
        self.assertEqual(mayo["periodo_desde"], datetime.date(2025, 5, 17))
        self.assertEqual(mayo["fecha_emision"], datetime.date(2025, 6, 23))
        self.assertEqual(mayo["factor"], Decimal("2.060053"))
        self.assertEqual(mayo["dias"], 31)
        self.assertNotIn("m3_water", mayo)          # el archivo no trae agua

    def test_agua_caliente_se_registra_como_agua(self):
        from . import importar_excel as ie

        lectura = ie.leer(_excel([("AÑO", "MES", "AGUA CALIENTE (m³)", "GAS"), (2026, "ene", "35,5", 100)]))
        self.assertEqual(lectura.filas[0].valores["m3_water"], Decimal("35.5"))

    def test_formato_columnas_por_anio(self):
        from . import importar_excel as ie

        lectura = ie.leer(_excel([
            ("MES", "GAS 2025 (m³s)", "GAS 2026 (m³s)", "AGUA CALIENTE 2025", "COSTO 2025 ($)", "DIF. GAS"),
            ("Enero", None, 1873.54, None, None, 5),
            ("Mayo", 14515.13, None, 12, "15.777.238", 5),
            ("TOTAL", 14515.13, 1873.54, None, None, None),
        ]))
        self.assertEqual(lectura.formato, "por_anio")
        filas = {(f.year, f.month): f.valores for f in lectura.filas}
        self.assertEqual(set(filas), {(2026, "ene"), (2025, "may")})
        self.assertEqual(filas[(2025, "may")]["cost"], Decimal("15777238"))
        self.assertEqual(filas[(2025, "may")]["m3_water"], Decimal("12"))
        self.assertIsNone(filas[(2026, "ene")]["m3_water"])

    def test_errores_por_fila_y_meses_repetidos(self):
        from . import importar_excel as ie

        lectura = ie.leer(_excel([
            ("AÑO", "MES", "GAS"),
            (2025, "mayo", 10),
            (2025, "Mayo", 11),
            (2025, "Mayx", 12),
            (2025, "jun", "abc"),
            (None, "jul", 5),
        ]))
        self.assertEqual(len(lectura.filas), 1)
        self.assertEqual(len(lectura.errores), 4)
        self.assertIn("repetido", lectura.errores[0])

    def test_archivo_no_valido(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        from . import importar_excel as ie

        with self.assertRaisesMessage(ie.ErrorImportacion, ".xlsx"):
            ie.leer(SimpleUploadedFile("datos.csv", b"a,b"))
        with self.assertRaisesMessage(ie.ErrorImportacion, "No se pudo abrir"):
            ie.leer(SimpleUploadedFile("datos.xlsx", b"no es un zip"))
        with self.assertRaisesMessage(ie.ErrorImportacion, "No encontramos"):
            ie.leer(_excel([("hola", "mundo")]))

    def test_la_plantilla_se_reconoce(self):
        import io

        from . import importar_excel as ie

        with self.assertRaisesMessage(ie.ErrorImportacion, "ningún mes con datos"):
            ie.leer(io.BytesIO(ie.plantilla()))


class ImportarConsumoWebTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        self.otro = User.objects.create_user("colegio", "c@e.cl", "x", role="user")
        self.admin = User.objects.create_user("jefe", "j@e.cl", "x", role="admin")
        self.url = reverse("importar_consumo")
        # Mayo ya estaba cargado a mano, con agua.
        services.registrar_consumo(user=self.cliente, year=2025, month="may", m3_water=40, m3_gas=1, cost=5)

    def _archivo(self):
        return _excel([ENCABEZADO_METROGAS, MAYO_2025, JUNIO_2025])

    def test_vista_previa_no_guarda_y_cuenta_existentes(self):
        self.client.force_login(self.cliente)
        r = self.client.post(self.url, {"archivo": self._archivo()})
        self.assertEqual(r.status_code, 200)
        datos = r.json()
        self.assertEqual((datos["total"], datos["nuevos"], datos["existentes"]), (2, 1, 1))
        self.assertEqual([f["existe"] for f in datos["filas"]], [True, False])
        self.assertEqual(GasConsumption.objects.filter(user=self.cliente).count(), 1)

    def test_solo_nuevos_no_toca_los_meses_cargados(self):
        self.client.force_login(self.cliente)
        r = self.client.post(self.url, {"archivo": self._archivo(), "confirmar": "1", "modo": "solo_nuevos"})
        self.assertEqual(r.json(), {"ok": True, "creados": 1, "actualizados": 0, "omitidos": 1})
        mayo = GasConsumption.objects.get(user=self.cliente, year=2025, month="may")
        self.assertEqual(mayo.m3_gas, Decimal("1"))
        junio = GasConsumption.objects.get(user=self.cliente, year=2025, month="jun")
        self.assertEqual(junio.boleta_numero, "58689425")
        self.assertEqual(junio.cost, Decimal("14231365"))

    def test_reemplazar_sobrescribe_pero_conserva_columnas_que_no_vienen(self):
        self.client.force_login(self.cliente)
        r = self.client.post(self.url, {"archivo": self._archivo(), "confirmar": "1", "modo": "reemplazar"})
        self.assertEqual(r.json()["actualizados"], 1)
        mayo = GasConsumption.objects.get(user=self.cliente, year=2025, month="may")
        self.assertEqual(mayo.m3_gas, Decimal("14515.13"))
        self.assertEqual(mayo.cost, Decimal("15777238"))
        self.assertEqual(mayo.m3_water, Decimal("40"))   # el Excel no trae agua
        # El resultado se avisa en la siguiente página.
        r = self.client.get(reverse("user_dashboard"))
        self.assertContains(r, "Excel cargado: 1 mes nuevo, 1 reemplazado.")

    def test_confirmar_sin_modo_valido_falla(self):
        self.client.force_login(self.cliente)
        r = self.client.post(self.url, {"archivo": self._archivo(), "confirmar": "1", "modo": "x"})
        self.assertEqual(r.status_code, 400)
        self.assertIn("error", r.json())

    def test_el_cliente_no_puede_cargar_en_otra_cuenta(self):
        self.client.force_login(self.cliente)
        self.client.post(self.url, {"archivo": self._archivo(), "confirmar": "1",
                                    "modo": "solo_nuevos", "user_id": self.otro.pk})
        self.assertFalse(GasConsumption.objects.filter(user=self.otro).exists())

    def test_el_admin_carga_en_la_ficha_del_cliente(self):
        self.client.force_login(self.admin)
        r = self.client.post(self.url, {"archivo": self._archivo(), "confirmar": "1",
                                        "modo": "solo_nuevos", "user_id": self.otro.pk})
        self.assertEqual(r.json()["creados"], 2)
        self.assertEqual(GasConsumption.objects.filter(user=self.otro).count(), 2)
        ficha = self.client.get(reverse("usuario_detalle", args=[self.otro.pk]))
        self.assertContains(ficha, f'data-user-id="{self.otro.pk}"')
        self.assertContains(ficha, "Boleta 58201029")

    def test_requiere_sesion_y_post(self):
        self.assertEqual(self.client.post(self.url).status_code, 302)
        self.client.force_login(self.cliente)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        self.assertEqual(self.client.post(self.url).status_code, 400)

    def test_plantilla_descargable(self):
        r = self.client.get(reverse("plantilla_consumo"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertTrue(r.content.startswith(b"PK"))


class ImportarConsumoApiTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "clave-segura-1", role="user")
        r = self.client.post("/api/auth/token/", {"username": "hotel", "password": "clave-segura-1"},
                             content_type="application/json")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {r.json()['access']}"}

    def test_previa_y_confirmacion(self):
        archivo = _excel([ENCABEZADO_METROGAS, MAYO_2025])
        r = self.client.post("/api/consumption/importar/", {"archivo": archivo}, **self.auth)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["nuevos"], 1)
        self.assertFalse(GasConsumption.objects.exists())

        archivo = _excel([ENCABEZADO_METROGAS, MAYO_2025])
        r = self.client.post("/api/consumption/importar/",
                             {"archivo": archivo, "confirmar": "1", "modo": "solo_nuevos"}, **self.auth)
        self.assertEqual(r.json()["creados"], 1)
        self.assertIn("Excel cargado", r.json()["mensaje"])
        panel = self.client.get("/api/panel/", **self.auth).json()
        self.assertEqual(panel["historial"][0]["boleta_numero"], "58201029")

    def test_sin_archivo(self):
        r = self.client.post("/api/consumption/importar/", {}, **self.auth)
        self.assertEqual(r.status_code, 400)


class DatosBoletaManualTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        self.client.force_login(self.cliente)

    def test_el_cliente_registra_costo_y_datos_de_la_boleta(self):
        r = self.client.post(reverse("user_dashboard"), {
            "year": "2026", "month_choice": "oct", "m3_gas": "120", "cost": "250000",
            "boleta_numero": "66197181", "periodo_desde": "2026-10-16", "periodo_hasta": "2026-11-15",
            "fecha_emision": "2026-11-20", "dias": "31", "factor": "2.02",
        })
        self.assertEqual(r.status_code, 302)
        registro = GasConsumption.objects.get(user=self.cliente)
        self.assertEqual(registro.cost, Decimal("250000"))
        self.assertEqual(registro.boleta_numero, "66197181")
        self.assertEqual(registro.periodo_hasta, datetime.date(2026, 11, 15))
        self.assertEqual(registro.dias, 31)

    def test_periodo_al_reves_es_error_y_abre_la_seccion(self):
        r = self.client.post(reverse("user_dashboard"), {
            "year": "2026", "month_choice": "oct", "m3_gas": "120",
            "periodo_desde": "2026-10-16", "periodo_hasta": "2026-10-01",
        })
        self.assertContains(r, "no puede terminar antes")
        self.assertContains(r, '<details class="mas-datos" open>')
        self.assertFalse(GasConsumption.objects.exists())

    def test_completar_no_borra_los_datos_de_la_boleta(self):
        services.registrar_consumo(user=self.cliente, year=2026, month="oct", m3_gas=1, boleta_numero="123")
        self.client.post(reverse("user_dashboard"), {"year": "2026", "month_choice": "oct", "m3_water": "9"})
        registro = GasConsumption.objects.get(user=self.cliente)
        self.assertEqual(registro.boleta_numero, "123")
        self.assertEqual(registro.m3_water, Decimal("9"))

    def test_api_acepta_datos_de_la_boleta(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        token = str(RefreshToken.for_user(self.cliente).access_token)
        r = self.client.post("/api/consumption/", {
            "year": 2026, "month": "oct", "m3_gas": 120, "cost": 99, "boleta_numero": "77",
            "fecha_emision": "2026-11-20",
        }, content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {token}")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.json()["registro"]["boleta_numero"], "77")
        self.assertEqual(r.json()["registro"]["cost"], "99.00")

    def test_costo_en_el_grafico(self):
        services.registrar_consumo(user=self.cliente, year=2026, month="oct", m3_gas=1, cost=500)
        series = services.series_por_anio(self.cliente)
        self.assertEqual(series[2026]["cost"][9], 500.0)


# ---------------------------------------------------------------------------
# Antes y después de la puesta en marcha
# ---------------------------------------------------------------------------
class AntesDespuesTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        self.perfil = Profile.objects.get(user=self.cliente)

    def _cargar(self, filas):
        for anio, mes, gas, costo in filas:
            services.registrar_consumo(user=self.cliente, year=anio, month=mes, m3_gas=gas, cost=costo)

    def _con_fecha(self, fecha):
        self.perfil.fecha_puesta_marcha = fecha
        self.perfil.save()
        self.cliente.refresh_from_db()

    def test_sin_fecha(self):
        self.assertEqual(services.antes_despues(self.cliente)["estado"], "sin_fecha")

    def test_sin_meses_comparables(self):
        self._cargar([(2026, "jun", 100, 1000)])
        self._con_fecha(datetime.date(2026, 5, 10))
        r = services.antes_despues(self.cliente)
        self.assertEqual(r["estado"], "sin_pares")
        self.assertIn("Todavía no hay meses comparables", r["texto"][0])

    def test_compara_mismo_mes_y_excluye_el_mes_de_la_puesta_en_marcha(self):
        self._cargar([
            (2025, "may", 999, 999),      # mismo mes que la puesta en marcha: no se usa como "antes" de mayo 2026
            (2025, "jun", 200, 200_000),
            (2025, "jul", 100, 100_000),
            (2026, "may", 50, 50_000),    # mes de la puesta en marcha: se excluye
            (2026, "jun", 150, 180_000),
            (2026, "jul", 100, 120_000),
        ])
        self._con_fecha(datetime.date(2026, 5, 10))
        r = services.antes_despues(self.cliente)
        self.assertEqual(r["estado"], "ok")
        self.assertEqual([(p["mes"], p["anio_antes"], p["anio_despues"]) for p in r["pares"]],
                         [("Jun", 2025, 2026), ("Jul", 2025, 2026)])
        gas = r["medidas"]["gas"]
        self.assertEqual((gas["antes"], gas["despues"], gas["meses"]), (300.0, 250.0, 2))
        self.assertAlmostEqual(gas["variacion"], -16.7, places=1)
        self.assertNotIn("agua", r["medidas"])          # no hay datos de agua
        texto = " ".join(r["texto"])
        self.assertIn("16,7% menor", texto)
        self.assertIn("(mayo 2026) no se incluye", texto)
        self.assertNotIn("ahorro atribuido", texto)
        self.assertIn("poco representativa", texto)     # solo 2 meses
        # El precio por m³ subió 44%: se avisa que influye la tarifa.
        self.assertIn("precio pagado por m³ de gas subió", texto)

    def test_usa_el_ultimo_anio_antes_de_la_puesta_en_marcha(self):
        self._cargar([(2024, "mar", 400, None), (2025, "mar", 300, None), (2027, "mar", 150, None)])
        self._con_fecha(datetime.date(2026, 1, 1))
        r = services.antes_despues(self.cliente)
        self.assertEqual([(p["anio_antes"], p["anio_despues"]) for p in r["pares"]], [(2025, 2027)])
        self.assertNotIn("costo", r["medidas"])

    def test_la_ficha_y_mi_consumo_muestran_la_comparativa(self):
        self._cargar([(2025, "jun", 200, 1000), (2026, "jun", 150, 900)])
        self._con_fecha(datetime.date(2026, 5, 10))
        admin = User.objects.create_user("jefe", "j@e.cl", "x", role="admin")
        self.client.force_login(admin)
        r = self.client.get(reverse("usuario_detalle", args=[self.cliente.pk]))
        self.assertContains(r, 'id="antesDespues"')
        self.assertContains(r, "Puesta en marcha el 10/05/2026")
        self.assertContains(r, 'data-foco="fecha_puesta_marcha"')
        self.assertContains(r, 'id="antes-despues"')
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("user_dashboard"))
        self.assertContains(r, "Antes y después de la caldera")
        self.assertNotContains(r, "Cambiar fecha")

    def test_el_cliente_no_ve_la_tarjeta_si_no_hay_fecha(self):
        self.client.force_login(self.cliente)
        self.assertNotContains(self.client.get(reverse("user_dashboard")), 'id="antesDespues"')

    def test_el_admin_guarda_la_fecha_desde_el_modal(self):
        admin = User.objects.create_user("jefe", "j@e.cl", "x", role="admin")
        self.client.force_login(admin)
        r = self.client.post(reverse("usuario_editar", args=[self.cliente.pk]), {
            "username": "hotel", "email": "h@e.cl", "role": "user", "is_active": "True",
            "fecha_puesta_marcha": "2026-05-10",
        })
        self.assertEqual(r.status_code, 200, r.content)
        self.perfil.refresh_from_db()
        self.assertEqual(self.perfil.fecha_puesta_marcha, datetime.date(2026, 5, 10))

    def test_api_panel_y_edicion(self):
        from rest_framework_simplejwt.tokens import RefreshToken

        admin = User.objects.create_user("jefe", "j@e.cl", "x", role="admin")
        auth = {"HTTP_AUTHORIZATION": f"Bearer {RefreshToken.for_user(admin).access_token}"}
        r = self.client.patch(f"/api/clientes/{self.cliente.pk}/", {"fecha_puesta_marcha": "2026-05-10"},
                              content_type="application/json", **auth)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.json()["fecha_puesta_marcha"], "2026-05-10")
        datos = self.client.get(f"/api/panel/?user_id={self.cliente.pk}", **auth).json()
        self.assertEqual(datos["perfil"]["fecha_puesta_marcha"], "2026-05-10")
        self.assertEqual(datos["antes_despues"]["estado"], "sin_pares")
        # Borrarla
        self.client.patch(f"/api/clientes/{self.cliente.pk}/", {"fecha_puesta_marcha": ""},
                          content_type="application/json", **auth)
        self.perfil.refresh_from_db()
        self.assertIsNone(self.perfil.fecha_puesta_marcha)


# ---------------------------------------------------------------------------
# Fase 2: boletas adjuntas y recordatorios
# ---------------------------------------------------------------------------
import shutil
import tempfile

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings

PDF = b"%PDF-1.4\n1 0 obj\n<<>>\nendobj\n%%EOF"
JPG = b"\xff\xd8\xff\xe0" + b"0" * 64


def _pdf(nombre="boleta.pdf", contenido=PDF):
    return SimpleUploadedFile(nombre, contenido, content_type="application/pdf")


class _ConMediaTemporal(TestCase):
    def setUp(self):
        self._media = tempfile.mkdtemp()
        self._ajuste = override_settings(MEDIA_ROOT=self._media)
        self._ajuste.enable()
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "clave-segura-1", role="user")
        self.otro = User.objects.create_user("colegio", "c@e.cl", "x", role="user")
        self.admin = User.objects.create_user("jefe", "j@e.cl", "x", role="admin")
        self.mes, _ = services.registrar_consumo(user=self.cliente, year=2026, month="oct", m3_gas=10)

    def tearDown(self):
        self._ajuste.disable()
        shutil.rmtree(self._media, ignore_errors=True)


class BoletasWebTest(_ConMediaTemporal):
    def _subir(self, *archivos):
        return self.client.post(reverse("subir_boleta", args=[self.mes.pk]), {"archivo": list(archivos)})

    def test_varias_boletas_por_mes_ver_y_quitar(self):
        self.client.force_login(self.cliente)
        r = self._subir(_pdf(), SimpleUploadedFile("reverso.jpg", JPG, content_type="image/jpeg"))
        self.assertRedirects(r, reverse("user_dashboard") + "#registros", fetch_redirect_response=False)
        pdf, jpg = self.mes.archivos.all()
        self.assertTrue(pdf.archivo.name.startswith(f"boletas/{self.cliente.pk}/2026-oct-"))
        self.assertNotIn("boleta.pdf", pdf.archivo.name)          # no se guarda el nombre original

        r = self.client.get(reverse("ver_boleta", args=[pdf.pk]))
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertEqual(b"".join(r.streaming_content), PDF)
        self.assertIn("inline", r["Content-Disposition"])

        nombre, almacen = jpg.archivo.name, jpg.archivo.storage
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(reverse("quitar_boleta", args=[jpg.pk]))
        self.assertEqual(list(self.mes.archivos.all()), [pdf])
        self.assertFalse(almacen.exists(nombre))                   # el archivo también se borra

        ficha = self.client.get(reverse("user_dashboard"))
        self.assertContains(ficha, reverse("ver_boleta", args=[pdf.pk]))

    def test_rechaza_archivos_falsos_o_grandes(self):
        from . import boletas

        self.client.force_login(self.cliente)
        r = self.client.post(reverse("subir_boleta", args=[self.mes.pk]),
                             {"archivo": _pdf("virus.pdf", b"MZ\x90\x00 no es pdf")}, follow=True)
        self.assertContains(r, "no parece un PDF")
        r = self.client.post(reverse("subir_boleta", args=[self.mes.pk]),
                             {"archivo": _pdf("x.exe", PDF)}, follow=True)
        self.assertContains(r, "debe ser PDF o imagen")
        grande = _pdf()
        grande.size = boletas.TAMANO_MAXIMO + 1
        with self.assertRaisesMessage(boletas.BoletaInvalida, "10 MB"):
            boletas.validar(grande)
        self.assertFalse(self.mes.archivos.exists())

    def test_otro_cliente_no_puede_ver_ni_subir(self):
        self.client.force_login(self.cliente)
        self._subir(_pdf())
        boleta = self.mes.archivos.get()
        self.client.force_login(self.otro)
        self.assertEqual(self.client.get(reverse("ver_boleta", args=[boleta.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("quitar_boleta", args=[boleta.pk])).status_code, 404)
        self.assertEqual(self._subir(_pdf()).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("ver_boleta", args=[boleta.pk])).status_code, 302)

    def test_el_admin_la_ve_y_quita_desde_la_ficha(self):
        self.client.force_login(self.cliente)
        self._subir(_pdf())
        boleta = self.mes.archivos.get()
        self.client.force_login(self.admin)
        ficha = self.client.get(reverse("usuario_detalle", args=[self.cliente.pk]))
        self.assertContains(ficha, reverse("ver_boleta", args=[boleta.pk]))
        self.assertEqual(self.client.get(reverse("ver_boleta", args=[boleta.pk])).status_code, 200)
        r = self.client.post(reverse("quitar_boleta", args=[boleta.pk]))
        self.assertRedirects(r, reverse("usuario_detalle", args=[self.cliente.pk]) + "#registros",
                             fetch_redirect_response=False)

    def test_el_formulario_manual_ya_no_adjunta_boletas(self):
        self.client.force_login(self.cliente)
        r = self.client.get(reverse("user_dashboard"))
        self.assertNotContains(r, 'name="boleta"')
        self.assertContains(r, 'id="formConsumo" class="modal-body" novalidate')

    def test_borrar_el_cliente_borra_sus_boletas(self):
        self.client.force_login(self.cliente)
        self._subir(_pdf())
        boleta = self.mes.archivos.get()
        nombre, almacen = boleta.archivo.name, boleta.archivo.storage
        with self.captureOnCommitCallbacks(execute=True):
            self.cliente.delete()
        self.assertFalse(almacen.exists(nombre))


class BoletasApiTest(_ConMediaTemporal):
    def setUp(self):
        super().setUp()
        r = self.client.post("/api/auth/token/", {"username": "hotel", "password": "clave-segura-1"},
                             content_type="application/json")
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {r.json()['access']}"}

    def test_subir_varias_enlace_temporal_y_quitar(self):
        r = self.client.post(f"/api/consumption/{self.mes.pk}/boletas/",
                             {"archivo": [_pdf(), _pdf("p2.pdf")]}, **self.auth)
        self.assertEqual(r.status_code, 201)
        ids = r.json()["boletas"]
        self.assertEqual(len(ids), 2)
        panel = self.client.get("/api/panel/", **self.auth).json()
        self.assertEqual(panel["historial"][0]["boletas"], ids)
        self.assertTrue(panel["historial"][0]["tiene_boleta"])

        enlace = self.client.get(f"/api/boletas/{ids[0]}/", **self.auth).json()["url"]
        self.client.logout()
        r = self.client.get(enlace.replace("http://testserver", ""))   # sin sesión ni token
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), PDF)
        self.assertEqual(self.client.get("/boleta/falso/").status_code, 404)

        self.assertEqual(self.client.delete(f"/api/boletas/{ids[0]}/", **self.auth).status_code, 204)
        self.assertEqual(list(self.mes.archivos.values_list("pk", flat=True)), [ids[1]])

    def test_enlace_caduca(self):
        import time
        import unittest.mock as mock

        from . import boletas

        boleta = boletas.adjuntar(self.mes, _pdf())
        token = boletas.enlace_firmado(boleta)
        with mock.patch("django.core.signing.time.time", return_value=time.time() + 11 * 60):
            self.assertEqual(self.client.get(f"/boleta/{token}/").status_code, 404)

    def test_errores_y_permisos(self):
        r = self.client.post(f"/api/consumption/{self.mes.pk}/boletas/", {"archivo": _pdf("a.pdf", b"hola")}, **self.auth)
        self.assertEqual(r.status_code, 400)
        self.assertIn("archivo", r.json()["errores"])
        ajeno, _ = services.registrar_consumo(user=self.otro, year=2026, month="oct", m3_gas=1)
        r = self.client.post(f"/api/consumption/{ajeno.pk}/boletas/", {"archivo": _pdf()}, **self.auth)
        self.assertEqual(r.status_code, 404)


# Lo que devolvería la IA para: archivo 1 = página 2 de la boleta de gas,
# 2 = foto de la boleta de agua, 3 = página 1 de gas, 4 = una foto cualquiera.
LECTURA_IA = {
    "boletas": [
        {
            "archivos": [3, 1], "servicio": "gas", "empresa": "Gas Ejemplo", "numero_boleta": "66197181",
            "periodo_desde": "2026-09-16", "periodo_hasta": "2026-10-16", "fecha_emision": "2026-10-21",
            "consumo_m3": 4651.26, "total_periodo": 6445906, "monto_bruto": 6445906, "descuento": 0,
            "iva": 1029178, "lectura_anterior": 684883, "lectura_actual": 687185, "factor": 2.020534,
            "dias": 31, "dudas": [],
        },
        {
            "archivos": [2], "servicio": "agua", "empresa": "Sanitaria", "numero_boleta": "88001234",
            "periodo_desde": "2026-09-20", "periodo_hasta": "2026-10-19", "fecha_emision": "2026-10-25",
            "consumo_m3": 182, "total_periodo": 312540, "monto_bruto": None, "descuento": None, "iva": None,
            "lectura_anterior": None, "lectura_actual": None, "factor": None, "dias": None,
            "dudas": ["El total está borroso."],
        },
        {
            "archivos": [], "servicio": "gas", "empresa": None, "numero_boleta": None,
            "periodo_desde": None, "periodo_hasta": None, "fecha_emision": None,
            "consumo_m3": 120, "total_periodo": "abc", "monto_bruto": None, "descuento": None, "iva": None,
            "lectura_anterior": None, "lectura_actual": None, "factor": None, "dias": None, "dudas": [],
        },
    ],
    "archivos_no_boleta": [4],
}


class LectorBoletasTest(_ConMediaTemporal):
    NOMBRES = ["gas_p2.pdf", "agua.jpg", "gas_p1.pdf", "perro.jpg"]

    def _archivos(self):
        return [_pdf(self.NOMBRES[0]), SimpleUploadedFile(self.NOMBRES[1], JPG, content_type="image/jpeg"),
                _pdf(self.NOMBRES[2]), SimpleUploadedFile(self.NOMBRES[3], JPG, content_type="image/jpeg")]

    def _mock_ia(self, lectura=LECTURA_IA):
        import unittest.mock as mock

        return mock.patch("accounts.lector_boletas.consultar_ia",
                          return_value=(lectura, {"modelo": "prueba", "entrada": 1, "salida": 1}))

    def test_interpreta_agrupa_y_combina_gas_con_agua(self):
        from . import lector_boletas

        r = lector_boletas.interpretar(self.cliente, LECTURA_IA, self.NOMBRES)
        sep, sin_mes = r["filas"]
        self.assertEqual((sep["year"], sep["month"], sep["existe"]), (2026, "sep", False))
        self.assertEqual(sep["archivos"], [0, 1, 2])
        self.assertEqual(sep["m3_gas"], 4651.26)
        self.assertEqual(sep["m3_water"], 182.0)
        self.assertEqual(sep["cost"], 6445906.0)                   # el costo es el del gas
        self.assertEqual(sep["boleta_numero"], "66197181")
        self.assertEqual(sep["factor"], 2.020534)
        self.assertIn("Agua: El total está borroso.", sep["dudas"])
        self.assertTrue(any("$312.540" in d and "no se suma" in d for d in sep["dudas"]))
        self.assertIsNone(sin_mes["month"])                       # sin periodo: el usuario elige
        self.assertIsNone(sin_mes["cost"])                        # valor ilegible descartado
        self.assertTrue(any("elige el mes" in d for d in sin_mes["dudas"]))
        self.assertEqual(r["no_leidos"], ["perro.jpg"])

    def test_mes_por_fecha_de_emision_si_no_hay_periodo(self):
        from . import lector_boletas

        lectura = {"boletas": [dict(LECTURA_IA["boletas"][0], periodo_desde=None, archivos=[1])],
                   "archivos_no_boleta": []}
        fila = lector_boletas.interpretar(self.cliente, lectura, ["a.pdf"])["filas"][0]
        self.assertEqual((fila["year"], fila["month"]), (2026, "sep"))       # emisión 21/10 -> septiembre

    def test_leer_y_guardar_por_la_web(self):
        import json

        self.client.force_login(self.cliente)
        with self._mock_ia():
            r = self.client.post(reverse("leer_boletas"), {"archivo": self._archivos()})
        self.assertEqual(r.status_code, 200, r.content)
        filas = r.json()["filas"]
        self.assertFalse(GasConsumption.objects.filter(user=self.cliente, month="sep").exists())  # no guarda

        filas[1].update(year=2026, month="ago", cost="99000")      # el usuario elige el mes y corrige
        filas[0]["m3_gas"] = "4651.3"
        r = self.client.post(reverse("guardar_boletas"), {
            "archivo": self._archivos(), "filas": json.dumps(filas), "modo": "solo_nuevos",
        })
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["creados"], r.json()["boletas"]), (2, 3))
        sep = GasConsumption.objects.get(user=self.cliente, year=2026, month="sep")
        self.assertEqual(sep.m3_gas, Decimal("4651.30"))
        self.assertEqual(sep.m3_water, Decimal("182"))
        self.assertEqual(sep.boleta_numero, "66197181")
        self.assertEqual(sep.archivos.count(), 3)                  # las 2 páginas de gas + la de agua
        ago = GasConsumption.objects.get(user=self.cliente, year=2026, month="ago")
        self.assertEqual(ago.cost, Decimal("99000"))
        self.assertIn("Boletas guardadas", self.client.get(reverse("user_dashboard")).content.decode())

    def test_solo_vacios_conserva_los_datos_pero_adjunta_la_boleta(self):
        import json

        services.registrar_consumo(user=self.cliente, year=2026, month="sep", m3_gas=1, cost=5)
        self.client.force_login(self.cliente)
        with self._mock_ia():
            filas = self.client.post(reverse("leer_boletas"), {"archivo": self._archivos()}).json()["filas"]
        self.assertTrue(filas[0]["existe"])
        r = self.client.post(reverse("guardar_boletas"), {
            "archivo": self._archivos(), "filas": json.dumps(filas[:1]), "modo": "solo_nuevos",
        })
        self.assertEqual(r.json()["sin_cambios"], 1)
        sep = GasConsumption.objects.get(user=self.cliente, year=2026, month="sep")
        self.assertEqual((sep.m3_gas, sep.cost), (Decimal("1"), Decimal("5")))
        self.assertEqual(sep.archivos.count(), 3)

        r = self.client.post(reverse("guardar_boletas"), {
            "archivo": self._archivos(), "filas": json.dumps(filas[:1]), "modo": "reemplazar",
        })
        sep.refresh_from_db()
        self.assertEqual(sep.cost, Decimal("6445906"))

    def test_errores_de_guardado(self):
        import json

        self.client.force_login(self.cliente)
        url = reverse("guardar_boletas")
        sin_mes = [{"year": None, "month": None, "archivos": [0], "m3_gas": 1}]
        r = self.client.post(url, {"archivo": [_pdf()], "filas": json.dumps(sin_mes), "modo": "solo_nuevos"})
        self.assertIn("elige el mes", r.json()["error"])
        repetido = [{"year": 2026, "month": "sep", "archivos": [0], "m3_gas": 1}] * 2
        r = self.client.post(url, {"archivo": [_pdf()], "filas": json.dumps(repetido), "modo": "solo_nuevos"})
        self.assertIn("dos veces", r.json()["error"])
        r = self.client.post(url, {"archivo": [_pdf()], "filas": "{no es json", "modo": "solo_nuevos"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(GasConsumption.objects.filter(user=self.cliente, month="sep").exists())

    def test_sin_clave_no_se_ofrece_ni_se_puede_usar(self):
        self.client.force_login(self.cliente)
        with self.settings(ANTHROPIC_API_KEY=""):
            self.assertNotContains(self.client.get(reverse("user_dashboard")), 'data-modo="boletas"')
            r = self.client.post(reverse("leer_boletas"), {"archivo": [_pdf()]})
        self.assertEqual(r.status_code, 503)
        with self.settings(ANTHROPIC_API_KEY="sk-prueba"):
            pagina = self.client.get(reverse("user_dashboard"))
        self.assertContains(pagina, 'data-modo="boletas"')
        self.assertContains(pagina, 'data-modo-panel="manual" hidden')   # parte en Subir boletas

    def test_sin_la_libreria_avisa_en_vez_de_error_500(self):
        import sys
        import unittest.mock as mock

        self.client.force_login(self.cliente)
        with self.settings(ANTHROPIC_API_KEY="sk-prueba"), mock.patch.dict(sys.modules, {"anthropic": None}):
            r = self.client.post(reverse("leer_boletas"), {"archivo": [_pdf()]})
        self.assertEqual(r.status_code, 503)
        self.assertIn("anthropic", r.json()["error"])

    def test_fallo_del_servicio_se_informa(self):
        import unittest.mock as mock

        from . import lector_boletas

        self.client.force_login(self.cliente)
        with mock.patch("accounts.lector_boletas.consultar_ia",
                        side_effect=lector_boletas.LecturaFallida("El servicio de lectura está ocupado.")):
            r = self.client.post(reverse("leer_boletas"), {"archivo": [_pdf()]})
        self.assertEqual(r.status_code, 502)
        self.assertIn("ocupado", r.json()["error"])

    def test_el_admin_lee_para_un_cliente_por_la_api(self):
        import json

        from rest_framework_simplejwt.tokens import RefreshToken

        auth = {"HTTP_AUTHORIZATION": f"Bearer {RefreshToken.for_user(self.admin).access_token}"}
        with self._mock_ia():
            r = self.client.post("/api/consumption/boletas/leer/",
                                 {"archivo": self._archivos(), "user_id": self.otro.pk}, **auth)
        self.assertEqual(r.status_code, 200)
        filas = r.json()["filas"][:1]
        r = self.client.post("/api/consumption/boletas/guardar/", {
            "archivo": self._archivos(), "filas": json.dumps(filas), "modo": "solo_nuevos", "user_id": self.otro.pk,
        }, **auth)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertIn("mensaje", r.json())
        self.assertTrue(GasConsumption.objects.filter(user=self.otro, year=2026, month="sep").exists())

    def test_consulta_real_arma_bloques_y_reduce_fotos(self):
        """Sin llamar a la IA: revisa lo que se le enviaría."""
        import base64
        import io

        from PIL import Image

        from . import lector_boletas

        foto = io.BytesIO()
        Image.new("RGB", (4000, 3000), "white").save(foto, "JPEG")
        bloques = lector_boletas._bloques([_pdf(), SimpleUploadedFile("f.jpg", foto.getvalue())])
        tipos = [b["type"] for b in bloques]
        self.assertEqual(tipos, ["text", "document", "text", "image", "text"])
        imagen = Image.open(io.BytesIO(base64.b64decode(bloques[3]["source"]["data"])))
        self.assertLessEqual(max(imagen.size), lector_boletas.LADO_MAXIMO)


class RecordatoriosTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        User.objects.create_user("jefe", "jefe@e.cl", "x", role="admin")

    def _cargado(self, year, month, cuando, **extra):
        registro, _ = services.registrar_consumo(user=self.cliente, year=year, month=month, m3_gas=1, **extra)
        GasConsumption.objects.filter(pk=registro.pk).update(
            creado=timezone.make_aware(datetime.datetime.combine(cuando, datetime.time(10)))
        )

    def test_fecha_habitual_por_historial(self):
        from . import recordatorios

        # Carga cerca del día 12 del mes siguiente (42 días tras el inicio de agosto, etc.).
        self._cargado(2026, "ago", datetime.date(2026, 9, 12))
        self._cargado(2026, "sep", datetime.date(2026, 10, 13))
        self._cargado(2026, "oct", datetime.date(2026, 11, 11))
        p = recordatorios.pendiente(self.cliente)
        self.assertEqual((p.year, p.month, p.base), (2026, "nov", "historial"))
        self.assertEqual(p.esperado, datetime.date(2026, 12, 13))

    def test_sin_historial_usa_emision_o_defecto(self):
        from . import recordatorios

        services.registrar_consumo(user=self.cliente, year=2026, month="oct", m3_gas=1,
                                   fecha_emision=datetime.date(2026, 11, 20))
        p = recordatorios.pendiente(self.cliente)
        self.assertEqual(p.base, "emision")
        self.assertEqual(p.esperado, datetime.date(2026, 11, 1) + datetime.timedelta(days=53))
        GasConsumption.objects.update(fecha_emision=None)
        self.assertEqual(recordatorios.pendiente(self.cliente).base, "defecto")

    def test_avisos_limitados_y_escalamiento(self):
        from . import recordatorios

        self._cargado(2026, "ago", datetime.date(2026, 9, 10))
        self._cargado(2026, "sep", datetime.date(2026, 10, 10))
        # Esperado: 1 nov + 40 días = 11/12 (mediana de 40 y 39 → 40).
        esperado = recordatorios.pendiente(self.cliente).esperado
        dia = lambda n: esperado + datetime.timedelta(days=n)  # noqa: E731

        self.assertEqual(recordatorios.ejecutar(dia(1)).clientes, [])          # aún en la gracia
        self.assertEqual(len(recordatorios.ejecutar(dia(2)).clientes), 1)      # 1er aviso
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Recordatorio: registra tu consumo de octubre 2026", mail.outbox[0].subject)
        self.assertIn("/panel/usuario/", mail.outbox[0].body)
        self.assertEqual(recordatorios.ejecutar(dia(3)).clientes, [])          # espera ESPACIO días
        self.assertEqual(len(recordatorios.ejecutar(dia(6)).clientes), 1)      # 2º aviso
        r = recordatorios.ejecutar(dia(7))
        self.assertEqual(r.clientes, [])                                       # tope de 2
        self.assertEqual([p.user for p in r.admin], [self.cliente])            # se avisa al admin
        self.assertEqual(mail.outbox[-1].to, ["jefe@e.cl"])
        self.assertIn("hotel", mail.outbox[-1].body)
        self.assertEqual(recordatorios.ejecutar(dia(30)).admin, [])            # una sola vez
        self.assertEqual(len(mail.outbox), 3)

    def test_cargar_el_mes_detiene_los_avisos_y_respeta_la_preferencia(self):
        from . import recordatorios

        self._cargado(2026, "sep", datetime.date(2026, 10, 10))
        hoy = datetime.date(2026, 12, 20)
        self.assertEqual(len(recordatorios.ejecutar(hoy, enviar=False).clientes), 1)
        self.assertEqual(len(mail.outbox), 0)                                  # simular no envía
        services.registrar_consumo(user=self.cliente, year=2026, month="oct", m3_gas=2)
        self.assertEqual(recordatorios.pendiente(self.cliente).month, "nov")
        Profile.objects.filter(user=self.cliente).update(recordatorios_activos=False)
        self.assertEqual(recordatorios.ejecutar(datetime.date(2027, 3, 1)).clientes, [])

    def test_comando(self):
        from io import StringIO

        from django.core.management import call_command

        self._cargado(2026, "sep", datetime.date(2026, 10, 10))
        salida = StringIO()
        call_command("enviar_recordatorios", "--simular", "--fecha", "2026-12-20", stdout=salida)
        self.assertIn("Se enviaría al cliente hotel: Octubre 2026", salida.getvalue())
        self.assertEqual(len(mail.outbox), 0)

    def test_el_cliente_puede_desactivarlos(self):
        self.client.force_login(self.cliente)
        r = self.client.post(reverse("save_prefs"), {"recordatorios_activos": False},
                             content_type="application/json")
        self.assertEqual(r.json(), {"ok": True})
        self.assertFalse(Profile.objects.get(user=self.cliente).recordatorios_activos)
        # Guardar otras preferencias no los reactiva ni los apaga.
        self.client.post(reverse("save_prefs"), {"report_format": "csv"}, content_type="application/json")
        self.assertFalse(Profile.objects.get(user=self.cliente).recordatorios_activos)

    def test_creado_se_fija_solo_al_crear(self):
        registro, _ = services.registrar_consumo(user=self.cliente, year=2026, month="oct", m3_gas=1)
        primero = registro.creado
        self.assertIsNotNone(primero)
        registro, _ = services.registrar_consumo(user=self.cliente, year=2026, month="oct", m3_water=3)
        self.assertEqual(registro.creado, primero)


# ---------------------------------------------------------------------------
# Notificaciones del cliente, configuración general y reportes automáticos
# ---------------------------------------------------------------------------
class NotificacionesYConfiguracionTest(TestCase):
    def setUp(self):
        self.admin = User.objects.create_user("jefe", "jefe@e.cl", "x", role="admin")
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        self.client.force_login(self.admin)

    def test_pestana_notificaciones_guarda(self):
        r = self.client.get(reverse("usuario_detalle", args=[self.cliente.pk]))
        self.assertContains(r, 'data-pestana="notificaciones"')
        self.assertContains(r, reverse("guardar_notificaciones", args=[self.cliente.pk]))
        r = self.client.post(reverse("guardar_notificaciones", args=[self.cliente.pk]), {
            "report_email": "reportes@hotel.cl", "report_frequency": "q", "report_format": "csv",
        })
        self.assertRedirects(r, reverse("usuario_detalle", args=[self.cliente.pk]) + "#notificaciones",
                             fetch_redirect_response=False)
        p = Profile.objects.get(user=self.cliente)
        self.assertEqual((p.report_email, p.report_frequency, p.report_format), ("reportes@hotel.cl", "q", "csv"))
        self.assertFalse(p.recordatorios_activos)          # casilla sin marcar

    def test_correo_invalido_no_se_guarda(self):
        r = self.client.post(reverse("guardar_notificaciones", args=[self.cliente.pk]), {
            "report_email": "no-es-correo", "report_frequency": "m", "report_format": "pdf",
            "recordatorios_activos": "on",
        }, follow=True)
        self.assertContains(r, "correo")
        self.assertEqual(Profile.objects.get(user=self.cliente).report_frequency, "off")

    def test_enviar_reporte_ahora(self):
        from django.core import mail

        from .models import ReporteEnviado

        services.registrar_consumo(user=self.cliente, year=timezone.localdate().year, month="ene", m3_gas=5)
        r = self.client.post(reverse("enviar_reporte_cliente", args=[self.cliente.pk]), follow=True)
        self.assertContains(r, "Reporte enviado a h@e.cl")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(len(mail.outbox[0].attachments), 1)
        envio = ReporteEnviado.objects.get()
        self.assertEqual((envio.tipo, envio.ok), ("manual", True))
        r = self.client.get(reverse("usuario_detalle", args=[self.cliente.pk]))
        self.assertContains(r, "Reporte manual")

    def test_solo_admin(self):
        self.client.force_login(self.cliente)
        self.assertNotEqual(self.client.get(reverse("configuracion")).status_code, 200)
        self.client.post(reverse("guardar_notificaciones", args=[self.cliente.pk]),
                         {"report_frequency": "m", "report_format": "pdf"})
        self.assertEqual(Profile.objects.get(user=self.cliente).report_frequency, "off")

    def test_configuracion_guarda_y_valida(self):
        from .models import ConfiguracionAvisos

        url = reverse("configuracion")
        self.assertContains(self.client.get(url), "Lo que se enviará hoy")
        datos = {"correos_admin": "a@e.cl, b@e.cl", "recordatorio_gracia": 3, "recordatorio_espacio": 5,
                 "recordatorio_maximo": 1, "recordatorio_escalar": 10, "reportes_activos": "on",
                 "dia_envio_reportes": 3}
        self.assertRedirects(self.client.post(url, datos), url)
        c = ConfiguracionAvisos.actual()
        self.assertEqual(c.lista_correos_admin, ["a@e.cl", "b@e.cl"])
        self.assertEqual((c.recordatorio_gracia, c.dia_envio_reportes), (3, 3))

        r = self.client.post(url, dict(datos, correos_admin="malo", dia_envio_reportes=31, recordatorio_escalar=1))
        self.assertContains(r, "Correo no válido: malo")
        self.assertContains(r, "entre 1 y 28")
        self.assertContains(r, "después del primer recordatorio")

    def test_recordatorios_usan_la_configuracion(self):
        from django.core import mail

        from . import recordatorios
        from .models import ConfiguracionAvisos

        services.registrar_consumo(user=self.cliente, year=2026, month="sep", m3_gas=1)
        esperado = recordatorios.pendiente(self.cliente).esperado
        ConfiguracionAvisos.objects.update_or_create(pk=1, defaults={
            "recordatorio_gracia": 5, "recordatorio_maximo": 1, "recordatorio_escalar": 6,
            "correos_admin": "solo@e.cl",
        })
        dia = lambda n: esperado + datetime.timedelta(days=n)  # noqa: E731
        self.assertEqual(recordatorios.ejecutar(dia(4)).clientes, [])           # gracia de 5
        self.assertEqual(len(recordatorios.ejecutar(dia(5)).clientes), 1)
        r = recordatorios.ejecutar(dia(9))
        self.assertEqual(r.clientes, [])                                         # máximo 1
        self.assertEqual(len(r.admin), 1)
        self.assertEqual(mail.outbox[-1].to, ["solo@e.cl"])


class ReportesAutomaticosTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        Profile.objects.filter(user=self.cliente).update(report_frequency="m", report_email="r@e.cl")
        services.registrar_consumo(user=self.cliente, year=2026, month="nov", m3_gas=10)

    def test_periodos(self):
        from . import reportes_auto as ra

        p = ra.periodo_a_enviar("m", datetime.date(2026, 12, 5), 5)
        self.assertEqual((p.clave, p.anio, p.etiqueta), ("2026-11", 2026, "noviembre 2026"))
        self.assertIsNone(ra.periodo_a_enviar("m", datetime.date(2026, 12, 4), 5))   # aún no es el día
        p = ra.periodo_a_enviar("m", datetime.date(2027, 1, 5), 5)
        self.assertEqual((p.clave, p.anio), ("2026-12", 2026))                      # diciembre del año anterior
        self.assertIsNone(ra.periodo_a_enviar("q", datetime.date(2026, 12, 5), 5))  # trimestral: ene/abr/jul/oct
        p = ra.periodo_a_enviar("q", datetime.date(2027, 1, 6), 5)
        self.assertEqual((p.clave, p.etiqueta), ("2026-T4", "octubre a diciembre 2026"))
        self.assertIsNone(ra.periodo_a_enviar("off", datetime.date(2027, 1, 6), 5))
        self.assertEqual(ra.proximo_envio("m", datetime.date(2026, 11, 30), 5), datetime.date(2026, 12, 5))
        self.assertEqual(ra.proximo_envio("q", datetime.date(2026, 11, 30), 5), datetime.date(2027, 1, 5))

    def test_envia_una_vez_por_periodo(self):
        from django.core import mail

        from . import reportes_auto as ra
        from .models import ConfiguracionAvisos, ReporteEnviado

        self.assertEqual(len(ra.ejecutar(datetime.date(2026, 12, 5))), 1)
        self.assertEqual(mail.outbox[0].to, ["r@e.cl"])
        self.assertIn("noviembre 2026", mail.outbox[0].subject)
        self.assertEqual(ReporteEnviado.objects.get().periodo, "2026-11")
        self.assertEqual(ra.ejecutar(datetime.date(2026, 12, 6)), [])               # ya enviado
        self.assertEqual(len(mail.outbox), 1)
        ConfiguracionAvisos.objects.update_or_create(pk=1, defaults={"reportes_activos": False})
        self.assertEqual(ra.ejecutar(datetime.date(2027, 1, 5)), [])

    def test_si_falla_se_registra_y_se_reintenta(self):
        import unittest.mock as mock

        from . import reportes_auto as ra
        from .models import ReporteEnviado

        with mock.patch("accounts.reportes_auto.EmailMessage.send", side_effect=OSError("SMTP caído")):
            ra.ejecutar(datetime.date(2026, 12, 5))
        fallido = ReporteEnviado.objects.get()
        self.assertFalse(fallido.ok)
        self.assertIn("SMTP caído", fallido.error)
        self.assertEqual(len(ra.ejecutar(datetime.date(2026, 12, 6))), 1)          # se reintenta

    def test_comando_tareas_diarias(self):
        from io import StringIO

        from django.core.management import call_command

        salida = StringIO()
        call_command("tareas_diarias", "--simular", "--fecha", "2026-12-05", stdout=salida)
        self.assertIn("Se enviaría reporte a hotel (r@e.cl): noviembre 2026", salida.getvalue())


class RecordatorioUsaCorreoDeAvisosTest(TestCase):
    def test_el_recordatorio_va_al_correo_de_la_ficha(self):
        from django.core import mail

        from . import recordatorios

        cliente = User.objects.create_user("hotel", "cuenta@e.cl", "x", role="user")
        Profile.objects.filter(user=cliente).update(report_email="avisos@e.cl")
        services.registrar_consumo(user=cliente, year=2026, month="sep", m3_gas=1)
        esperado = recordatorios.pendiente(cliente).esperado
        recordatorios.ejecutar(esperado + datetime.timedelta(days=3))
        self.assertEqual(mail.outbox[0].to, ["avisos@e.cl"])


class ReportePdfAntesDespuesTest(TestCase):
    def setUp(self):
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "x", role="user")
        for anio, gas, costo in ((2025, 200, 1000), (2026, 150, 900)):
            for mes in ("jun", "jul", "ago"):
                services.registrar_consumo(user=self.cliente, year=anio, month=mes, m3_gas=gas, cost=costo)

    @staticmethod
    def _paginas(pdf: bytes) -> int:
        import re
        return len(re.findall(rb"/Type /Page\b", pdf))

    def test_sin_puesta_en_marcha_no_agrega_la_seccion(self):
        from . import reports

        pdf = reports.construir_pdf(self.cliente, 2026)
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertEqual(self._paginas(pdf), 1)

    def test_con_puesta_en_marcha_agrega_comparativa_y_grafico(self):
        import unittest.mock as mock

        from . import reports, services as srv

        Profile.objects.filter(user=self.cliente).update(fecha_puesta_marcha=datetime.date(2026, 5, 10))
        self.cliente.refresh_from_db()
        with mock.patch("accounts.services.antes_despues", wraps=srv.antes_despues) as espia:
            pdf = reports.construir_pdf(self.cliente, 2026)
        espia.assert_called_once()
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreaterEqual(len(pdf), len(reports.construir_pdf(User.objects.create_user("otro", "", "x"), 2026)))

    def test_formatos_chilenos(self):
        from . import reports

        self.assertEqual(reports._num(1234567.85, 1), "1.234.567,9")
        self.assertEqual(reports._pesos(6445906), "$6.445.906")
        self.assertEqual(reports._pct(-25.8), "−25,8%")
        self.assertEqual(reports._pct(None), "—")

class AvisosMantencionTest(TestCase):
    """Correos automáticos de mantención (comando enviar_avisos_mantencion)."""

    HOY = datetime.date(2026, 12, 1)

    def setUp(self):
        from django.core import mail
        self.mail = mail
        self.admin = User.objects.create_user("jefe", "jefe@ematel.cl", "clave-segura-3", role="admin")
        self.cliente = User.objects.create_user("hotel", "hotel@cliente.cl", "clave-segura-1", role="user")
        self.perfil = self.cliente.profile
        self.perfil.location = "Hotel Central"
        self.perfil.save()

    def _fecha(self, dias):
        self.perfil.refresh_from_db()
        self.perfil.next_maintenance = self.HOY + datetime.timedelta(days=dias)
        self.perfil.save()

    def _correr(self, dia=None, **opciones):
        from io import StringIO
        from django.core.management import call_command
        salida = StringIO()
        fecha = (dia or self.HOY).isoformat()
        call_command("enviar_avisos_mantencion", fecha=fecha, stdout=salida, **opciones)
        return salida.getvalue()

    def _avisos(self):
        from .models import AvisoMantencion
        return list(AvisoMantencion.objects.order_by("dia", "enviado_en").values_list("tipo", flat=True))

    def test_aviso_30_dias_al_cliente_con_copia_al_admin(self):
        self._fecha(30)
        self._correr()
        self.assertEqual(len(self.mail.outbox), 1)
        correo = self.mail.outbox[0]
        self.assertEqual(correo.to, ["hotel@cliente.cl"])
        self.assertEqual(correo.cc, ["jefe@ematel.cl"])
        self.assertIn("30 días", correo.subject)
        self.assertIn("Hotel Central", correo.subject)
        self.assertIn("31/12/2026", correo.body)
        self.assertEqual(correo.alternatives[0][1], "text/html")
        self.assertEqual(self._avisos(), ["30d"])

    def test_no_repite_el_mismo_aviso(self):
        self._fecha(20)
        self._correr()
        self._correr()
        self._correr(self.HOY + datetime.timedelta(days=5))
        self.assertEqual(len(self.mail.outbox), 1)

    def test_ciclo_completo_30_7_y_vencida_semanal(self):
        self._fecha(30)
        dias = [0, 1, 23, 24, 31, 33, 38, 45]  # días desde HOY en que corre el comando
        for d in dias:
            self._correr(self.HOY + datetime.timedelta(days=d))
        # 30d el día 0, 7d el día 23, vencida el día 31 y otra vez el día 38 y el 45
        self.assertEqual(self._avisos(), ["30d", "7d", "vencida", "vencida", "vencida"])

    def test_si_el_comando_no_corrio_envia_solo_el_que_corresponde(self):
        self._fecha(3)  # nunca se envió el de 30 días
        self._correr()
        self.assertEqual(self._avisos(), ["7d"])

    def test_nueva_mantencion_empieza_un_ciclo_nuevo(self):
        self._fecha(-2)
        self._correr()
        self.perfil.last_maintenance = self.HOY
        self.perfil.next_maintenance = None  # se recalcula: un año después
        self.perfil.save()
        self._correr()
        self._correr(datetime.date(2027, 11, 15))
        self.assertEqual(self._avisos(), ["vencida", "30d"])

    def test_simular_no_envia_ni_registra(self):
        self._fecha(7)
        salida = self._correr(simular=True)
        self.assertIn("Se enviaría: Faltan 7 días · hotel", salida)
        self.assertEqual(self.mail.outbox, [])
        self.assertEqual(self._avisos(), [])

    def test_ignora_inactivos_admins_lejanos_y_sin_fecha(self):
        self._fecha(60)
        otro = User.objects.create_user("inactivo", "i@c.cl", "clave-segura-4", is_active=False)
        otro.profile.next_maintenance = self.HOY
        otro.profile.save()
        self.admin.profile.next_maintenance = self.HOY
        self.admin.profile.save()
        User.objects.create_user("sinfecha", "s@c.cl", "clave-segura-5")
        self._correr()
        self.assertEqual(self.mail.outbox, [])

    def test_sin_correo_del_cliente_avisa_a_ematel(self):
        self.cliente.email = ""
        self.cliente.save()
        self.perfil.report_email = ""
        self._fecha(5)
        Profile.objects.filter(pk=self.perfil.pk).update(report_email="")
        self._correr()
        self.assertEqual(self.mail.outbox[0].to, ["jefe@ematel.cl"])
        self.assertEqual(self.mail.outbox[0].cc, [])

    def test_copia_a_los_correos_de_configuracion(self):
        from .models import ConfiguracionAvisos
        config = ConfiguracionAvisos.actual()
        config.correos_admin = "tecnicos@ematel.cl"
        config.save()
        self._fecha(5)
        self._correr()
        self.assertEqual(self.mail.outbox[0].cc, ["tecnicos@ematel.cl"])

    def test_tareas_diarias_incluye_los_avisos(self):
        from io import StringIO
        from django.core.management import call_command
        self._fecha(5)
        salida = StringIO()
        call_command("tareas_diarias", fecha=self.HOY.isoformat(), stdout=salida)
        self.assertIn("aviso de mantención a hotel: Faltan 7 días", salida.getvalue())
        self.assertEqual(self._avisos(), ["7d"])

    def test_usa_el_correo_de_reportes_si_existe(self):
        Profile.objects.filter(pk=self.perfil.pk).update(report_email="mantencion@hotel.cl")
        self._fecha(5)
        self._correr()
        self.assertEqual(self.mail.outbox[0].to, ["mantencion@hotel.cl"])

    def test_fecha_invalida(self):
        from django.core.management import call_command
        from django.core.management.base import CommandError
        with self.assertRaises(CommandError):
            call_command("enviar_avisos_mantencion", fecha="01-12-2026")


class ApiNotificacionesTest(TestCase):
    """/api/notificaciones/: avisos que la app muestra en el teléfono."""

    def setUp(self):
        self.admin = User.objects.create_user("jefe", "j@e.cl", "clave-segura-3", role="admin")
        self.cliente = User.objects.create_user("hotel", "h@e.cl", "clave-segura-1", role="user")
        self.hoy = timezone.localdate()

    def _fecha(self, usuario, dias):
        p = usuario.profile
        p.location = "Hotel Central"
        p.next_maintenance = self.hoy + datetime.timedelta(days=dias)
        p.save()

    def _get(self, usuario, clave):
        r = self.client.post("/api/auth/token/", {"username": usuario, "password": clave},
                             content_type="application/json")
        auth = {"HTTP_AUTHORIZATION": f"Bearer {r.json()['access']}"}
        return self.client.get("/api/notificaciones/", **auth).json()["notificaciones"]

    def test_requiere_sesion(self):
        self.assertEqual(self.client.get("/api/notificaciones/").status_code, 401)

    def test_cliente_con_mantencion_en_5_dias(self):
        self._fecha(self.cliente, 5)
        [n] = self._get("hotel", "clave-segura-1")
        self.assertEqual(n["tipo"], "7d")
        self.assertEqual(n["titulo"], "Mantención en 5 días")
        self.assertIn("Hotel Central", n["cuerpo"])
        self.assertTrue(n["id"].endswith("-7d"))

    def test_el_id_cambia_de_etapa_y_no_entre_dias(self):
        self._fecha(self.cliente, 20)
        a = self._get("hotel", "clave-segura-1")[0]["id"]
        self._fecha(self.cliente, 21)
        self.assertNotEqual(a, self._get("hotel", "clave-segura-1")[0]["id"])  # otra fecha
        self._fecha(self.cliente, 20)
        self.assertEqual(a, self._get("hotel", "clave-segura-1")[0]["id"])

    def test_vencida_repite_por_semana(self):
        self._fecha(self.cliente, -3)
        [n] = self._get("hotel", "clave-segura-1")
        self.assertEqual(n["tipo"], "vencida")
        self.assertRegex(n["id"], r"-vencida-\d{4}w\d{2}$")

    def test_sin_aviso_si_falta_mucho(self):
        self._fecha(self.cliente, 60)
        self.assertEqual(self._get("hotel", "clave-segura-1"), [])

    def test_admin_recibe_resumen(self):
        self._fecha(self.cliente, -2)
        otro = User.objects.create_user("colegio", "c@e.cl", "clave-segura-2")
        self._fecha(otro, 4)
        [n] = self._get("jefe", "clave-segura-3")
        self.assertEqual(n["tipo"], "resumen")
        self.assertEqual(n["cuerpo"], "Mantenciones: 1 vencida y 1 en los próximos 7 días.")

    def test_admin_sin_pendientes_no_recibe_nada(self):
        self.assertEqual(self._get("jefe", "clave-segura-3"), [])
