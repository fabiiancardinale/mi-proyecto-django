# accounts/importar_excel.py
"""Carga de consumos desde un Excel (.xlsx).

Se aceptan dos formatos y se detectan solos, en cualquier hoja del libro:

* **Una fila por boleta** (el de la plantilla y el de la hoja "HISTORICO
  METROGAS"): columnas AÑO, MES y los valores de la boleta. La fila de
  encabezados puede estar más abajo de la primera fila (títulos encima).
* **Una fila por mes con columnas por año** (como la hoja "DATOS"): MES,
  GAS 2025, GAS 2026, COSTO 2025, AGUA 2025...

Los encabezados se reconocen por palabras clave, sin importar mayúsculas,
tildes ni unidades: "GAS (m³s)", "TOTAL ($)", "AGUA CALIENTE 2026",
"N° BOLETA", etc.

El flujo es en dos pasos: :func:`leer` + :func:`previsualizar` no tocan la
base de datos; :func:`aplicar` guarda según el modo elegido:

* ``solo_nuevos``: crea los meses que no existen y deja los existentes tal cual.
* ``reemplazar``: además sobrescribe los meses existentes con lo del Excel.
"""

from __future__ import annotations

import datetime
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction

from . import months
from .models import GasConsumption
from .services import CAMPOS_CONSUMO, registrar_consumo

TAMANO_MAXIMO = 5 * 1024 * 1024  # 5 MB
FILAS_MAXIMAS = 2000
MODOS = ("solo_nuevos", "reemplazar")

# Nombre visible de cada campo (para la vista previa y los errores).
ETIQUETAS = {
    "day": "Día",
    "m3_water": "Agua (m³)",
    "m3_gas": "Gas (m³)",
    "cost": "Costo total ($)",
    "boleta_numero": "N° boleta",
    "fecha_emision": "Fecha de emisión",
    "periodo_desde": "Desde",
    "periodo_hasta": "Hasta",
    "gas_bruto": "Gas bruto ($)",
    "descuento": "Descuento ($)",
    "iva": "IVA incluido ($)",
    "lectura_anterior": "Lectura anterior",
    "lectura_actual": "Lectura actual",
    "factor": "Factor",
    "dias": "Días facturados",
    "archivo_fuente": "Archivo",
}

# Columnas de la plantilla, en orden.
COLUMNAS_PLANTILLA = [
    ("AÑO", None), ("MES", None), ("DÍA", "day"),
    ("AGUA (m³)", "m3_water"), ("GAS (m³)", "m3_gas"), ("TOTAL ($)", "cost"),
    ("N° BOLETA", "boleta_numero"), ("FECHA EMISIÓN", "fecha_emision"),
    ("DESDE", "periodo_desde"), ("HASTA", "periodo_hasta"),
    ("GAS BRUTO ($)", "gas_bruto"), ("DESCUENTO ($)", "descuento"),
    ("IVA INCLUIDO ($)", "iva"),
    ("LECTURA ANTERIOR", "lectura_anterior"), ("LECTURA ACTUAL", "lectura_actual"),
    ("FACTOR", "factor"), ("DÍAS FACTURADOS", "dias"), ("ARCHIVO", "archivo_fuente"),
]


class ErrorImportacion(Exception):
    """El archivo no se puede usar. El mensaje se muestra tal cual."""


@dataclass
class FilaExcel:
    fila: int                 # número de fila en la hoja (como lo ve el usuario)
    year: int
    month: str                # "ene".."dic"
    valores: dict = field(default_factory=dict)


@dataclass
class Lectura:
    hoja: str
    formato: str              # "boletas" o "por_anio"
    campos: list[str]         # campos detectados en el archivo
    filas: list[FilaExcel]
    errores: list[str]


# ---------------------------------------------------------------------------
# Encabezados
# ---------------------------------------------------------------------------
def _normalizar(texto) -> str:
    """'N° BOLETA' -> 'N BOLETA', 'GAS (m³s)' -> 'GAS M3S', 'AÑO' -> 'ANO'."""
    t = unicodedata.normalize("NFKD", str(texto or ""))
    t = "".join(c for c in t if not unicodedata.combining(c)).upper()
    return " ".join(re.sub(r"[^A-Z0-9]+", " ", t).split())


def _campo_de(h: str) -> str | None:
    """Campo al que corresponde un encabezado normalizado (formato boletas)."""
    palabras = h.split()
    if not palabras:
        return None
    if palabras[0] in ("ANO", "ANIO") and len(palabras) <= 2:
        return "year"
    if palabras[0] == "MES":
        return "month"
    if palabras[0] == "DIAS":
        return "dias"
    if h == "DIA":
        return "day"
    if "DESDE" in palabras or h.startswith("INICIO"):
        return "periodo_desde"
    if "HASTA" in palabras or h.startswith("TERMINO") or h.startswith("FIN "):
        return "periodo_hasta"
    if "EMISION" in palabras:
        return "fecha_emision"
    if "BOLETA" in palabras or "FOLIO" in palabras:
        return "boleta_numero"
    if "ARCHIVO" in palabras:
        return "archivo_fuente"
    if "LECTURA" in palabras:
        return "lectura_anterior" if "ANTERIOR" in palabras else "lectura_actual" if "ACTUAL" in palabras else None
    if "FACTOR" in palabras:
        return "factor"
    if "DESCUENTO" in palabras or "DESCUENTOS" in palabras:
        return "descuento"
    if "IVA" in palabras:
        return "iva"
    if "BRUTO" in palabras:
        return "gas_bruto"
    if "DIF" in palabras or "DIFERENCIA" in palabras or "VARIACION" in palabras:
        return None
    if "AGUA" in palabras:
        return "m3_water"
    if "COSTO" in palabras and any(p.startswith("M3") for p in palabras):
        return None  # $/m³ se calcula, no se importa
    if palabras[0] in ("TOTAL", "COSTO", "MONTO") or "PAGAR" in palabras:
        return "cost"
    if "GAS" in palabras:
        return "m3_gas"
    return None


_ANIO = re.compile(r"\b(20\d\d)\b")


def _campo_anio_de(h: str) -> tuple[str, int] | None:
    """'GAS 2025 M3S' -> ('m3_gas', 2025). Para el formato con columnas por año."""
    m = _ANIO.search(h)
    if not m:
        return None
    palabras = h.split()
    if any(p in palabras for p in ("DIF", "DIFERENCIA", "VARIACION")):
        return None
    if "AGUA" in palabras:
        return "m3_water", int(m.group(1))
    if "COSTO" in palabras or "TOTAL" in palabras:
        return "cost", int(m.group(1))
    if "GAS" in palabras:
        return "m3_gas", int(m.group(1))
    return None


# ---------------------------------------------------------------------------
# Valores
# ---------------------------------------------------------------------------
class _ValorInvalido(ValueError):
    pass


def _numero(valor, campo: str) -> Decimal:
    if isinstance(valor, bool):
        raise _ValorInvalido
    if isinstance(valor, (int, float, Decimal)):
        numero = Decimal(str(valor))
    else:
        s = str(valor).strip().replace("$", "").replace(" ", "").replace(" ", "")
        if "," in s:                                   # 14.515,13 -> 14515.13
            s = s.replace(".", "").replace(",", ".")
        elif re.fullmatch(r"-?\d{1,3}(\.\d{3})+", s):  # 15.777.238 -> 15777238
            s = s.replace(".", "")
        try:
            numero = Decimal(s)
        except InvalidOperation:
            raise _ValorInvalido from None
    if not numero.is_finite() or numero < 0:
        raise _ValorInvalido
    modelo = GasConsumption._meta.get_field(campo)
    numero = numero.quantize(Decimal(1).scaleb(-modelo.decimal_places), rounding=ROUND_HALF_UP)
    if numero >= Decimal(10) ** (modelo.max_digits - modelo.decimal_places):
        raise _ValorInvalido
    return numero


def _entero(valor) -> int:
    if isinstance(valor, float) and valor.is_integer():
        return int(valor)
    if isinstance(valor, int) and not isinstance(valor, bool):
        return valor
    texto = str(valor).strip()
    if texto.isdigit():
        return int(texto)
    raise _ValorInvalido


_FORMATOS_FECHA = ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%y", "%d.%m.%Y")


def _fecha(valor) -> datetime.date:
    if isinstance(valor, datetime.datetime):
        return valor.date()
    if isinstance(valor, datetime.date):
        return valor
    if isinstance(valor, (int, float)) and 20000 < valor < 80000:  # número de serie de Excel
        return datetime.date(1899, 12, 30) + datetime.timedelta(days=int(valor))
    texto = str(valor).strip()
    for formato in _FORMATOS_FECHA:
        try:
            return datetime.datetime.strptime(texto, formato).date()
        except ValueError:
            continue
    raise _ValorInvalido


def _texto(valor) -> str:
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)                          # 58201029.0 -> "58201029"
    if isinstance(valor, (datetime.date, datetime.datetime)):
        valor = valor.strftime("%d/%m/%Y")
    return str(valor).strip()[:200]


def _convertir(campo: str, valor):
    tipo = CAMPOS_CONSUMO[campo]
    if tipo == "decimal":
        return _numero(valor, campo)
    if tipo == "entero":
        numero = _entero(valor)
        if campo == "day" and not 1 <= numero <= 31:
            raise _ValorInvalido
        if campo == "dias" and not 1 <= numero <= 400:
            raise _ValorInvalido
        return numero
    if tipo == "fecha":
        return _fecha(valor)
    texto = _texto(valor)
    return texto[:40] if campo == "boleta_numero" else texto


def _vacio(valor) -> bool:
    return valor is None or (isinstance(valor, str) and not valor.strip())


def _anio(valor) -> int | None:
    try:
        anio = _entero(valor)
    except _ValorInvalido:
        return None
    return anio if 2000 <= anio <= 2100 else None


# ---------------------------------------------------------------------------
# Lectura del libro
# ---------------------------------------------------------------------------
def _abrir(archivo):
    import openpyxl  # import local: solo se necesita al importar

    nombre = getattr(archivo, "name", "") or ""
    if nombre and not nombre.lower().endswith((".xlsx", ".xlsm")):
        raise ErrorImportacion(
            "El archivo debe ser un Excel .xlsx. Si es .xls o .csv, ábrelo en "
            "Excel y guárdalo como \"Libro de Excel (.xlsx)\"."
        )
    if getattr(archivo, "size", 0) > TAMANO_MAXIMO:
        raise ErrorImportacion("El archivo pesa más de 5 MB.")
    contenido = archivo.read() if hasattr(archivo, "read") else archivo
    if len(contenido) > TAMANO_MAXIMO:
        raise ErrorImportacion("El archivo pesa más de 5 MB.")
    try:
        return openpyxl.load_workbook(io.BytesIO(contenido), read_only=True, data_only=True)
    except (zipfile.BadZipFile, KeyError, ValueError, OSError):
        raise ErrorImportacion("No se pudo abrir el archivo. ¿Es un Excel .xlsx?") from None
    except Exception as exc:  # openpyxl lanza varias excepciones propias
        if type(exc).__module__.startswith("openpyxl"):
            raise ErrorImportacion("No se pudo abrir el archivo. ¿Es un Excel .xlsx?") from None
        raise


def _filas(hoja):
    for numero, fila in enumerate(hoja.iter_rows(values_only=True), start=1):
        if numero > FILAS_MAXIMAS + 30:
            break
        yield numero, list(fila)


def _leer_boletas(nombre: str, filas: list) -> Lectura | None:
    for i, (numero, fila) in enumerate(filas[:30]):
        columnas = {}
        for c, celda in enumerate(fila):
            campo = _campo_de(_normalizar(celda))
            if campo and campo not in columnas.values():
                columnas[c] = campo
        presentes = set(columnas.values())
        if {"year", "month"} <= presentes and presentes & {"m3_gas", "m3_water", "cost"}:
            return _datos_boletas(nombre, columnas, filas[i + 1:])
    return None


def _datos_boletas(nombre: str, columnas: dict, filas: list) -> Lectura:
    datos, errores, vistos = [], [], {}
    for numero, fila in filas:
        celdas = {campo: fila[c] if c < len(fila) else None for c, campo in columnas.items()}
        if all(_vacio(v) for v in celdas.values()):
            continue
        anio_crudo, mes_crudo = celdas.pop("year"), celdas.pop("month")
        if isinstance(mes_crudo, (datetime.date, datetime.datetime)):
            anio_crudo = anio_crudo or mes_crudo.year
            mes_crudo = mes_crudo.month
        mes = months.abreviar(mes_crudo)
        anio = _anio(anio_crudo)
        if mes is None and _vacio(anio_crudo):
            continue  # filas de totales, notas o separadores
        if mes is None:
            errores.append(f"Fila {numero}: no se reconoce el mes «{mes_crudo}».")
            continue
        if anio is None:
            errores.append(f"Fila {numero}: falta el año o no es válido («{anio_crudo or ''}»).")
            continue

        valores, malos = {}, []
        for campo, valor in celdas.items():
            if _vacio(valor):
                valores[campo] = None
                continue
            try:
                valores[campo] = _convertir(campo, valor)
            except _ValorInvalido:
                malos.append(f"{ETIQUETAS[campo]} «{valor}»")
        if malos:
            errores.append(f"Fila {numero}: valor no válido en {', '.join(malos)}.")
            continue
        if all(v in (None, "") for v in valores.values()):
            continue
        clave = (anio, mes)
        if clave in vistos:
            errores.append(
                f"Fila {numero}: {months.etiqueta(mes)} {anio} está repetido "
                f"(ya aparece en la fila {vistos[clave]}); se usa la primera."
            )
            continue
        vistos[clave] = numero
        datos.append(FilaExcel(fila=numero, year=anio, month=mes, valores=valores))

    campos = [c for c in ETIQUETAS if c in columnas.values()]
    return Lectura(hoja=nombre, formato="boletas", campos=campos, filas=datos, errores=errores)


def _leer_por_anio(nombre: str, filas: list) -> Lectura | None:
    for i, (numero, fila) in enumerate(filas[:30]):
        col_mes, columnas = None, {}
        for c, celda in enumerate(fila):
            h = _normalizar(celda)
            if h.startswith("MES") and col_mes is None:
                col_mes = c
            elif (par := _campo_anio_de(h)) and par not in columnas.values():
                columnas[c] = par
        if col_mes is not None and columnas:
            return _datos_por_anio(nombre, col_mes, columnas, filas[i + 1:])
    return None


def _datos_por_anio(nombre: str, col_mes: int, columnas: dict, filas: list) -> Lectura:
    por_mes: dict[tuple[int, str], FilaExcel] = {}
    errores = []
    for numero, fila in filas:
        mes = months.abreviar(fila[col_mes] if col_mes < len(fila) else None)
        if mes is None:
            continue  # totales, promedios, notas
        for c, (campo, anio) in columnas.items():
            valor = fila[c] if c < len(fila) else None
            if _vacio(valor):
                continue
            try:
                convertido = _convertir(campo, valor)
            except _ValorInvalido:
                errores.append(f"Fila {numero}: valor no válido en {ETIQUETAS[campo]} {anio} «{valor}».")
                continue
            registro = por_mes.setdefault((anio, mes), FilaExcel(fila=numero, year=anio, month=mes))
            registro.valores[campo] = convertido

    # Cada mes lleva todos los campos del archivo (vacío = None) para que el
    # modo reemplazo trate igual a los dos formatos.
    campos = [c for c in ETIQUETAS if c in {campo for campo, _ in columnas.values()}]
    datos = sorted(por_mes.values(), key=lambda f: (f.year, months.a_indice(f.month)))
    for f in datos:
        f.valores = {c: f.valores.get(c) for c in campos}
    return Lectura(hoja=nombre, formato="por_anio", campos=campos, filas=datos, errores=errores)


def leer(archivo) -> Lectura:
    """Lee el libro y elige la hoja con más meses válidos.

    Prefiere el formato de una fila por boleta (tiene todos los datos) y solo
    usa el de columnas por año si ninguna hoja tiene el primero.
    """
    libro = _abrir(archivo)
    try:
        boletas, por_anio, sin_datos = [], [], []
        for hoja in libro.worksheets:
            filas = list(_filas(hoja))
            lectura = _leer_boletas(hoja.title, filas)
            if lectura and lectura.filas:
                boletas.append(lectura)
                continue
            otra = _leer_por_anio(hoja.title, filas)
            if otra and otra.filas:
                por_anio.append(otra)
            elif lectura or otra:
                sin_datos.append(lectura or otra)
    finally:
        libro.close()

    candidatas = boletas or por_anio
    if not candidatas:
        con_errores = [l for l in sin_datos if l.errores]
        if con_errores:
            detalle = " ".join(con_errores[0].errores[:3])
            raise ErrorImportacion(f"Ningún mes se pudo leer en la hoja «{con_errores[0].hoja}». {detalle}")
        if sin_datos:
            raise ErrorImportacion(
                f"La hoja «{sin_datos[0].hoja}» tiene los encabezados, pero ningún mes con datos."
            )
        raise ErrorImportacion(
            "No encontramos datos de consumo. El Excel necesita una fila de "
            "encabezados con AÑO, MES y al menos GAS, AGUA o TOTAL. "
            "Puedes descargar la plantilla para guiarte."
        )
    lectura = max(candidatas, key=lambda l: len(l.filas))
    if len(lectura.filas) > FILAS_MAXIMAS:
        raise ErrorImportacion(f"El archivo tiene más de {FILAS_MAXIMAS} meses.")
    return lectura


# ---------------------------------------------------------------------------
# Vista previa y guardado
# ---------------------------------------------------------------------------
def _existentes(user) -> set[tuple[int, str]]:
    return set(GasConsumption.objects.filter(user=user).values_list("year", "month"))


def _json(valor):
    if isinstance(valor, Decimal):
        return float(valor)
    if isinstance(valor, datetime.date):
        return valor.isoformat()
    return valor


def previsualizar(user, lectura: Lectura) -> dict:
    """Qué se cargaría, sin guardar nada."""
    existentes = _existentes(user)
    filas = []
    for f in sorted(lectura.filas, key=lambda f: (f.year, months.a_indice(f.month))):
        filas.append({
            "fila": f.fila,
            "year": f.year,
            "month": f.month,
            "month_label": months.etiqueta(f.month),
            "existe": (f.year, f.month) in existentes,
            **{c: _json(v) for c, v in f.valores.items()},
        })
    repetidos = sum(1 for f in filas if f["existe"])
    return {
        "hoja": lectura.hoja,
        "formato": lectura.formato,
        "campos": [{"campo": c, "etiqueta": ETIQUETAS[c]} for c in lectura.campos],
        "filas": filas,
        "total": len(filas),
        "nuevos": len(filas) - repetidos,
        "existentes": repetidos,
        "errores": lectura.errores,
    }


def aplicar(user, lectura: Lectura, modo: str) -> dict:
    """Guarda los meses del Excel. Todo o nada: si algo falla no queda a medias."""
    if modo not in MODOS:
        raise ErrorImportacion("Elige si reemplazar los meses existentes o cargar solo los nuevos.")
    existentes = _existentes(user)
    creados = actualizados = omitidos = 0
    with transaction.atomic():
        for f in lectura.filas:
            if (f.year, f.month) in existentes and modo == "solo_nuevos":
                omitidos += 1
                continue
            _, creado = registrar_consumo(
                user=user, year=f.year, month=f.month, reemplazar=True, **f.valores
            )
            if creado:
                creados += 1
            else:
                actualizados += 1
    return {"creados": creados, "actualizados": actualizados, "omitidos": omitidos}


def procesar(user, archivo, *, confirmar: bool, modo: str | None) -> tuple[dict, int]:
    """Punto de entrada común de la web y la API. Devuelve (json, código HTTP)."""
    if archivo is None:
        return {"error": "Selecciona un archivo Excel."}, 400
    try:
        lectura = leer(archivo)
        if not confirmar:
            return previsualizar(user, lectura), 200
        return {"ok": True, **aplicar(user, lectura, modo or "")}, 200
    except ErrorImportacion as exc:
        return {"error": str(exc)}, 400


def mensaje_resultado(resultado: dict) -> str:
    partes = []
    if resultado["creados"]:
        partes.append(f"{resultado['creados']} mes{'es' if resultado['creados'] != 1 else ''} nuevo{'s' if resultado['creados'] != 1 else ''}")
    if resultado["actualizados"]:
        partes.append(f"{resultado['actualizados']} reemplazado{'s' if resultado['actualizados'] != 1 else ''}")
    if resultado["omitidos"]:
        partes.append(f"{resultado['omitidos']} ya cargado{'s' if resultado['omitidos'] != 1 else ''} sin cambios")
    return "Excel cargado: " + (", ".join(partes) if partes else "no había meses para cargar") + "."


# ---------------------------------------------------------------------------
# Plantilla
# ---------------------------------------------------------------------------
def plantilla() -> bytes:
    """Excel vacío con los encabezados que entiende el importador."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    libro = openpyxl.Workbook()
    hoja = libro.active
    hoja.title = "Consumos"
    hoja.append([titulo for titulo, _ in COLUMNAS_PLANTILLA])
    for c, (titulo, _) in enumerate(COLUMNAS_PLANTILLA, start=1):
        celda = hoja.cell(row=1, column=c)
        celda.font = Font(bold=True, color="FFFFFF")
        celda.fill = PatternFill("solid", fgColor="1F4E79")
        celda.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        hoja.column_dimensions[get_column_letter(c)].width = max(11, len(titulo) + 3)
    hoja.freeze_panes = "A2"
    for c in range(8, 11):  # fechas
        for fila in range(2, 200):
            hoja.cell(row=fila, column=c).number_format = "DD/MM/YYYY"

    ayuda = libro.create_sheet("Instrucciones")
    for linea in (
        ["Cómo llenar la plantilla"],
        [],
        ["• Una fila por mes (o por boleta). Solo AÑO y MES son obligatorios, más al menos agua, gas o total."],
        ["• MES puede ir como nombre (Mayo), abreviado (may) o número (5)."],
        ["• Si la boleta cubre dos meses, usa el mes en que empieza el periodo facturado."],
        ["• Los montos van sin puntos ni signo $ (o con formato de número de Excel)."],
        ["• Las fechas como DD/MM/AAAA."],
        ["• Las columnas que no uses se pueden dejar vacías o borrar."],
        ["• Al cargar, la plataforma muestra una vista previa y pregunta qué hacer con los meses que ya existen."],
    ):
        ayuda.append(linea)
    ayuda["A1"].font = Font(bold=True, size=13)
    ayuda.column_dimensions["A"].width = 110

    salida = io.BytesIO()
    libro.save(salida)
    return salida.getvalue()
