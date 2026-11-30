# accounts/reports.py
"""Generacion de reportes de consumo en CSV y PDF.

Estaba dentro de views.py mezclado con el manejo de peticiones. Ademas el
generador de PDF importaba reportlab dentro de la funcion y, si el paquete no
estaba instalado, el usuario recibia un 500 sin explicacion.
"""

from __future__ import annotations

import csv
import io

from django.utils.text import slugify

from . import months
from .models import GasConsumption

FORMATOS = {
    "csv": "text/csv",
    "pdf": "application/pdf",
}


class FormatoNoSoportado(ValueError):
    """Se pidio un formato distinto de csv o pdf."""


class ReportlabNoInstalado(RuntimeError):
    """Falta la dependencia para generar PDF."""


# ---------------------------------------------------------------------------
def filas_del_anio(user, year: int) -> list[list]:
    """Filas ordenadas cronologicamente: [año, mes, agua, gas, costo]."""
    registros = (
        GasConsumption.objects
        .filter(user=user, year=year)
        .values("year", "month", "m3_water", "m3_gas", "cost")
    )

    filas = [
        [
            r["year"],
            months.etiqueta(r["month"], defecto=r["month"] or "—"),
            float(r["m3_water"] or 0),
            float(r["m3_gas"] or 0),
            float(r["cost"] or 0),
            months.a_indice(r["month"]) or 13,  # clave de orden, se descarta luego
        ]
        for r in registros
    ]
    # Orden cronologico real. Antes se ordenaba por id, asi que el reporte
    # salia en el orden en que se cargaron los datos, no por mes.
    filas.sort(key=lambda f: f[5])
    return [f[:5] for f in filas]


def nombre_archivo(user, year: int, formato: str) -> str:
    return f"reporte-consumo-{slugify(user.username)}-{year}.{formato}"


# ---------------------------------------------------------------------------
def construir_csv(user, year: int) -> bytes:
    buffer = io.StringIO()
    escritor = csv.writer(buffer)
    escritor.writerow(["Usuario", user.username])
    escritor.writerow(["Año", year])
    escritor.writerow([])
    escritor.writerow(["AÑO", "MES", "M3_AGUA", "M3_GAS", "COSTO_CLP"])
    escritor.writerows(filas_del_anio(user, year))
    # BOM para que Excel en Windows respete los acentos.
    return buffer.getvalue().encode("utf-8-sig")


def _num(valor, decimales: int = 0) -> str:
    """Formato chileno: 1.234.567,8"""
    if valor is None:
        return "—"
    texto = f"{float(valor):,.{decimales}f}"
    return texto.replace(",", "§").replace(".", ",").replace("§", ".")


def _pesos(valor) -> str:
    return "—" if valor is None else f"${_num(valor)}"


def _pct(valor) -> str:
    if valor is None:
        return "—"
    signo = "+" if valor > 0 else ("−" if valor < 0 else "")
    return f"{signo}{_num(abs(valor), 1)}%"


def construir_pdf(user, year: int) -> bytes:
    """Reporte del año: indicadores, tabla mensual y, si el cliente tiene fecha
    de puesta en marcha, la comparativa antes/después de la caldera (la misma
    que ve en la web y en la app)."""
    try:
        from reportlab.graphics.charts.barcharts import VerticalBarChart
        from reportlab.graphics.shapes import Drawing, Rect, String
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
        from reportlab.lib.units import cm
        from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    except ImportError as exc:  # pragma: no cover
        raise ReportlabNoInstalado(
            "Para generar reportes en PDF hace falta reportlab. "
            "Instalalo con: pip install -r requirements.txt"
        ) from exc

    from django.utils import timezone

    from .services import antes_despues

    azul = colors.HexColor("#0b6bcb")
    tinta = colors.HexColor("#0f1a2e")
    suave = colors.HexColor("#66748a")
    linea = colors.HexColor("#e3e8ef")
    fondo = colors.HexColor("#f3f5f9")
    naranjo = colors.HexColor("#e2730b")
    gris = colors.HexColor("#c3ccd8")
    verde = colors.HexColor("#0f9d6b")
    rojo = colors.HexColor("#d23b3b")

    base = getSampleStyleSheet()
    s = {
        "marca": ParagraphStyle("marca", parent=base["Normal"], fontSize=9, textColor=azul, fontName="Helvetica-Bold"),
        "titulo": ParagraphStyle("titulo", parent=base["Title"], fontSize=18, alignment=0, textColor=tinta,
                                 spaceAfter=2, leading=22),
        "sub": ParagraphStyle("sub", parent=base["Normal"], fontSize=9.5, textColor=suave, leading=13),
        "h2": ParagraphStyle("h2", parent=base["Heading2"], fontSize=13, textColor=tinta, spaceBefore=14, spaceAfter=6),
        "p": ParagraphStyle("p", parent=base["Normal"], fontSize=9.5, leading=13.5, textColor=tinta, spaceAfter=3),
    }

    perfil = getattr(user, "profile", None)
    nombre = user.first_name or user.username
    sitio = " · ".join(x for x in [
        getattr(perfil, "location", ""), getattr(perfil, "address", ""), getattr(perfil, "external_id", ""),
    ] if x)
    hoy = timezone.localdate()

    def tabla(datos, anchos, extra=(), total=False):
        t = Table(datos, colWidths=[a * cm for a in anchos], repeatRows=1)
        estilo = [
            ("FONT", (0, 0), (-1, 0), "Helvetica-Bold", 8.5),
            ("TEXTCOLOR", (0, 0), (-1, 0), suave),
            ("FONT", (0, 1), (-1, -1), "Helvetica", 9.5),
            ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
            ("LINEBELOW", (0, 0), (-1, 0), 0.8, tinta),
            ("LINEBELOW", (0, 1), (-1, -1), 0.3, linea),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]
        if total:
            estilo += [("FONT", (0, -1), (-1, -1), "Helvetica-Bold", 9.5),
                       ("LINEABOVE", (0, -1), (-1, -1), 0.8, tinta),
                       ("BACKGROUND", (0, -1), (-1, -1), fondo)]
        t.setStyle(TableStyle(estilo + list(extra)))
        return t

    def color_variacion(datos, columna, desde=1, hasta=None):
        """Verde si bajó, rojo si subió (en consumo y costo, bajar es bueno)."""
        filas = datos[desde:hasta]
        extra = []
        for i, fila in enumerate(filas, start=desde):
            if fila[columna].startswith("−"):
                extra.append(("TEXTCOLOR", (columna, i), (columna, i), verde))
            elif fila[columna].startswith("+"):
                extra.append(("TEXTCOLOR", (columna, i), (columna, i), rojo))
        return extra

    # ------------------------------------------------------- datos del año
    registros = {}
    for r in GasConsumption.objects.filter(user=user, year__in=[year, year - 1]):
        registros[(r.year, months.abreviar(r.month))] = r
    filas = sorted((r for (a, _), r in registros.items() if a == year),
                   key=lambda r: months.a_indice(r.month) or 13)

    def total(campo):
        valores = [getattr(r, campo) for r in filas if getattr(r, campo) is not None]
        return float(sum(valores)) if valores else None

    historia = [
        Paragraph("EMATEL · Monitoreo de calderas", s["marca"]),
        Paragraph(f"Reporte de consumo {year}", s["titulo"]),
        Paragraph(f"{nombre}{(' · ' + sitio) if sitio else ''}<br/>Generado el {hoy:%d/%m/%Y}", s["sub"]),
        Spacer(1, 12),
    ]

    indicadores = [
        ("Agua", f"{_num(total('m3_water'), 1)} m³"),
        ("Gas", f"{_num(total('m3_gas'), 1)} m³"),
        ("Costo", _pesos(total("cost"))),
        ("Meses registrados", str(len(filas))),
    ]
    kpis = Table(
        [[Paragraph(f"<font size=8 color='#66748a'>{e}</font><br/><font size=13><b>{v}</b></font>", s["p"])
          for e, v in indicadores]],
        colWidths=[4.25 * cm] * 4,
    )
    kpis.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), fondo),
        ("BOX", (0, 0), (-1, -1), 0.5, linea),
        ("INNERGRID", (0, 0), (-1, -1), 1.5, colors.white),
        ("TOPPADDING", (0, 0), (-1, -1), 8),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
    ]))
    historia.append(kpis)

    historia.append(Paragraph("Consumo mensual", s["h2"]))
    if filas:
        datos = [["Mes", "Agua (m³)", "Gas (m³)", "Costo (CLP)", "Gas vs año ant."]]
        for r in filas:
            previo = registros.get((year - 1, months.abreviar(r.month)))
            var = None
            if previo is not None and previo.m3_gas and r.m3_gas is not None:
                var = float((r.m3_gas - previo.m3_gas) / previo.m3_gas * 100)
            datos.append([
                months.etiqueta(r.month),
                _num(r.m3_water, 2) if r.m3_water is not None else "—",
                _num(r.m3_gas, 2) if r.m3_gas is not None else "—",
                _pesos(r.cost),
                _pct(var),
            ])
        datos.append(["Total", _num(total("m3_water"), 2), _num(total("m3_gas"), 2), _pesos(total("cost")), ""])
        historia.append(tabla(datos, [3.4, 3.2, 3.4, 3.8, 3.2], color_variacion(datos, 4, 1, -1), total=True))
    else:
        historia.append(Paragraph("Sin registros de consumo para este año.", s["p"]))

    # ------------------------------------------- antes y después de la caldera
    ad = antes_despues(user)
    if ad["estado"] != "sin_fecha":
        bloque = [
            Paragraph("Antes y después de la caldera", s["h2"]),
            Paragraph(f"Puesta en marcha: <b>{ad['fecha_texto']}</b>. Cada mes posterior se compara con el "
                      "mismo mes antes de la puesta en marcha.", s["sub"]),
            Spacer(1, 6),
        ]
        if ad["estado"] == "sin_pares":
            bloque.append(Paragraph(ad["texto"][0], s["p"]))
            historia.append(KeepTogether(bloque))
        else:
            resumen = [["", "Antes", "Después", "Variación", "Meses"]]
            for clave, etiqueta in (("gas", "Gas"), ("costo", "Costo"), ("agua", "Agua")):
                m = ad["medidas"].get(clave)
                if not m:
                    continue
                if clave == "costo":
                    antes, despues = _pesos(m["antes"]), _pesos(m["despues"])
                else:
                    antes, despues = f"{_num(m['antes'])} m³", f"{_num(m['despues'])} m³"
                resumen.append([etiqueta, antes, despues, _pct(m["variacion"]), str(m["meses"])])
            bloque.append(tabla(resumen, [3, 4, 4, 3, 2],
                                [("FONT", (0, 1), (0, -1), "Helvetica-Bold", 9.5)] + color_variacion(resumen, 3)))
            bloque.append(Spacer(1, 8))
            bloque += [Paragraph(t, s["p"]) for t in ad["texto"]]
            historia.append(KeepTogether(bloque))

            # Gráfico: gas de cada mes, antes (gris) y después (naranjo)
            pares = ad["pares"]
            dibujo = Drawing(17 * cm, 6.4 * cm)
            grafico = VerticalBarChart()
            grafico.x, grafico.y = 1.5 * cm, 1.0 * cm
            grafico.width, grafico.height = 15.2 * cm, 4.4 * cm
            grafico.data = [[p["gas"][0] or 0 for p in pares], [p["gas"][1] or 0 for p in pares]]
            grafico.categoryAxis.categoryNames = [
                f"{p['mes']} {str(p['anio_antes'])[2:]}-{str(p['anio_despues'])[2:]}" for p in pares
            ]
            for eje in (grafico.categoryAxis, grafico.valueAxis):
                eje.labels.fontSize = 7
                eje.labels.fillColor = suave
                eje.strokeColor = linea
            grafico.valueAxis.valueMin = 0
            grafico.valueAxis.labelTextFormat = lambda v: _num(v)
            grafico.valueAxis.visibleGrid = True
            grafico.valueAxis.gridStrokeColor = linea
            grafico.bars[0].fillColor = gris
            grafico.bars[1].fillColor = naranjo
            grafico.bars.strokeColor = None
            grafico.barSpacing = 1
            grafico.groupSpacing = 6
            dibujo.add(grafico)
            dibujo.add(String(1.5 * cm, 6.0 * cm, "Gas por mes (m³)", fontName="Helvetica-Bold",
                              fontSize=9, fillColor=tinta))
            for x, color, texto in ((12.0 * cm, gris, "Antes"), (14.0 * cm, naranjo, "Después")):
                dibujo.add(Rect(x, 6.0 * cm, 7, 7, fillColor=color, strokeColor=None))
                dibujo.add(String(x + 11, 6.0 * cm, texto, fontName="Helvetica", fontSize=8, fillColor=suave))
            historia += [Spacer(1, 10), dibujo]

            detalle = [["Mes", "Gas antes (m³)", "Gas después (m³)", "Costo antes", "Costo después"]]
            for p in pares:
                detalle.append([
                    f"{p['mes']} {p['anio_antes']} / {p['anio_despues']}",
                    _num(p["gas"][0], 1) if p["gas"][0] is not None else "—",
                    _num(p["gas"][1], 1) if p["gas"][1] is not None else "—",
                    _pesos(p["costo"][0]),
                    _pesos(p["costo"][1]),
                ])
            historia += [Spacer(1, 6), tabla(detalle, [3.6, 3.1, 3.3, 3.5, 3.5])]

    def pie(lienzo, doc):
        lienzo.saveState()
        lienzo.setFont("Helvetica", 7.5)
        lienzo.setFillColor(suave)
        lienzo.drawString(2 * cm, 1.2 * cm, f"EMATEL · Reporte de consumo {year} · {user.username}")
        lienzo.drawRightString(A4[0] - 2 * cm, 1.2 * cm, f"Página {doc.page}")
        lienzo.restoreState()

    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer, pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm, bottomMargin=2 * cm,
        title=f"Reporte de consumo {year} · {user.username}", author="EMATEL",
    )
    doc.build(historia, onFirstPage=pie, onLaterPages=pie)
    return buffer.getvalue()


def construir(user, year: int, formato: str) -> tuple[bytes, str, str]:
    """Devuelve ``(contenido, tipo_mime, nombre_archivo)``."""
    formato = (formato or "pdf").lower()
    if formato not in FORMATOS:
        raise FormatoNoSoportado(formato)

    contenido = construir_csv(user, year) if formato == "csv" else construir_pdf(user, year)
    return contenido, FORMATOS[formato], nombre_archivo(user, year, formato)
