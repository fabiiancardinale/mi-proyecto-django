# accounts/lector_boletas.py
"""Lectura automática de boletas (PDF o fotos) con IA.

Flujo en dos pasos, igual que la carga de Excel:

1. :func:`leer` manda todos los archivos en una sola consulta a Claude, que
   agrupa las páginas de una misma boleta y devuelve los datos con un
   esquema fijo (structured outputs). No se guarda nada.
2. El usuario revisa y corrige la vista previa; :func:`guardar` registra los
   meses y adjunta cada archivo a su mes como respaldo.

La IA puede equivocarse: por eso siempre hay revisión antes de guardar y
cada dato dudoso viene marcado en ``dudas``.
"""

from __future__ import annotations

import base64
import datetime
import io
import logging
from decimal import Decimal

from django.conf import settings
from django.db import transaction

from . import boletas, importar_excel, months
from .models import GasConsumption
from .services import registrar_consumo

log = logging.getLogger(__name__)

LADO_MAXIMO = 1600          # px: suficiente para leer una boleta y liviano
MODOS = importar_excel.MODOS


class LectorNoDisponible(RuntimeError):
    """Falta la clave o la librería del servicio de IA."""


class LecturaFallida(RuntimeError):
    """El servicio respondió, pero no se pudo obtener una lectura."""


# ---------------------------------------------------------------------------
# Consulta a la IA
# ---------------------------------------------------------------------------
def _nulo(tipo: str) -> dict:
    return {"anyOf": [{"type": tipo}, {"type": "null"}]}


_CAMPOS_IA = {
    "archivos": {"type": "array", "items": {"type": "integer"}},
    "servicio": {"type": "string", "enum": ["gas", "agua", "otro"]},
    "empresa": _nulo("string"),
    "numero_boleta": _nulo("string"),
    "periodo_desde": _nulo("string"),
    "periodo_hasta": _nulo("string"),
    "fecha_emision": _nulo("string"),
    "consumo_m3": _nulo("number"),
    "total_periodo": _nulo("number"),
    "monto_bruto": _nulo("number"),
    "descuento": _nulo("number"),
    "iva": _nulo("number"),
    "lectura_anterior": _nulo("number"),
    "lectura_actual": _nulo("number"),
    "factor": _nulo("number"),
    "dias": _nulo("integer"),
    "dudas": {"type": "array", "items": {"type": "string"}},
}

ESQUEMA = {
    "type": "object",
    "properties": {
        "boletas": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": _CAMPOS_IA,
                "required": list(_CAMPOS_IA),
                "additionalProperties": False,
            },
        },
        "archivos_no_boleta": {"type": "array", "items": {"type": "integer"}},
    },
    "required": ["boletas", "archivos_no_boleta"],
    "additionalProperties": False,
}

INSTRUCCIONES = """\
Lees boletas de servicios básicos de Chile (gas: Metrogas, Lipigas, Abastible, \
Gasvalpo, Gasco; agua: Aguas Andinas, Esval, Essbio, Nuevosur, etc.) para \
registrar el consumo mensual de un edificio o empresa.

Recibirás varios archivos numerados (fotos o PDF). Puede haber varias boletas, \
y una misma boleta puede venir en varios archivos (páginas, frente y reverso). \
Agrupa por boleta: en "archivos" pon los números de todos los archivos de esa \
boleta. Si un archivo no es una boleta de servicios, pon su número en \
"archivos_no_boleta".

Para cada boleta:
- servicio: "gas" o "agua" según la empresa y lo que se cobra; "otro" si no es ninguno.
- periodo_desde y periodo_hasta: el periodo de consumo facturado. fecha_emision: \
la fecha de emisión. Todas las fechas en formato AAAA-MM-DD.
- consumo_m3: el consumo facturado del periodo en m³. En gas, si la boleta \
informa m³ corregidos o estándar (m³s), usa ese valor y no la diferencia de \
lecturas sin corregir.
- total_periodo: el monto de este periodo, en pesos. Si el total a pagar incluye \
deuda o saldo anterior, no lo sumes: usa el monto del periodo; si no puedes \
separarlo, usa el total y explícalo en dudas.
- monto_bruto: el cargo por consumo antes de descuentos; descuento: el monto \
descontado (positivo); iva: el IVA incluido. lectura_anterior, lectura_actual, \
factor de corrección y dias facturados, si aparecen.
- Números sin separador de miles y con punto decimal (14515.13). Montos enteros.
- Si un dato importante (periodo, consumo o total) no aparece o no se lee con \
seguridad, pon null y explícalo en dudas. Los datos secundarios que no aparecen \
(bruto, descuento, IVA, lecturas, factor, días) van en null sin comentario.
- dudas: solo problemas reales que la persona debe revisar (datos ilegibles, \
ambiguos o que no cuadran), en español y en frases cortas. No describas lo que \
hiciste bien. Lista vacía si no hay problemas.
- Nunca inventes ni calcules un dato que no esté en la boleta, salvo convertir formatos.
"""


def _cliente():
    if not getattr(settings, "ANTHROPIC_API_KEY", ""):
        raise LectorNoDisponible("La lectura automática no está configurada (falta la clave de la IA).")
    try:
        import anthropic
    except ImportError:
        raise LectorNoDisponible("Falta instalar la librería 'anthropic'.") from None
    return anthropic.Anthropic(api_key=settings.ANTHROPIC_API_KEY, timeout=120, max_retries=2)


def _imagen_jpeg(contenido: bytes) -> bytes:
    """Reduce y normaliza la foto (orientación EXIF incluida) a JPEG."""
    from PIL import Image, ImageOps

    try:
        imagen = Image.open(io.BytesIO(contenido))
        imagen = ImageOps.exif_transpose(imagen).convert("RGB")
    except Exception:
        raise LecturaFallida("No se pudo abrir la imagen. Si es HEIC, envíala como JPG.") from None
    imagen.thumbnail((LADO_MAXIMO, LADO_MAXIMO))
    salida = io.BytesIO()
    imagen.save(salida, "JPEG", quality=85)
    return salida.getvalue()


def _bloques(archivos) -> list[dict]:
    contenido = []
    for i, archivo in enumerate(archivos, start=1):
        archivo.seek(0)
        datos = archivo.read()
        contenido.append({"type": "text", "text": f"Archivo {i}:"})
        if boletas.extension(archivo) == ".pdf":
            contenido.append({
                "type": "document",
                "source": {"type": "base64", "media_type": "application/pdf",
                           "data": base64.standard_b64encode(datos).decode()},
            })
        else:
            contenido.append({
                "type": "image",
                "source": {"type": "base64", "media_type": "image/jpeg",
                           "data": base64.standard_b64encode(_imagen_jpeg(datos)).decode()},
            })
    contenido.append({"type": "text", "text": f"Lee las boletas de estos {len(archivos)} archivos."})
    return contenido


def consultar_ia(archivos) -> tuple[dict, dict]:
    """Devuelve (lectura cruda según ESQUEMA, uso de tokens)."""
    cliente = _cliente()  # primero: avisa claro si falta la clave o la librería
    import anthropic

    try:
        r = cliente.messages.create(
            model=settings.LECTOR_BOLETAS_MODELO,
            max_tokens=8000,
            system=INSTRUCCIONES,
            output_config={"format": {"type": "json_schema", "schema": ESQUEMA}},
            messages=[{"role": "user", "content": _bloques(archivos)}],
        )
    except anthropic.APIConnectionError:
        raise LecturaFallida("No se pudo conectar con el servicio de lectura. Intenta de nuevo.") from None
    except anthropic.RateLimitError:
        raise LecturaFallida("El servicio de lectura está ocupado. Intenta en un minuto.") from None
    except anthropic.APIStatusError as exc:
        log.warning("Lector de boletas: error %s (%s)", exc.status_code, getattr(exc, "request_id", ""))
        raise LecturaFallida("El servicio de lectura respondió con un error. Intenta de nuevo.") from None

    if r.stop_reason == "refusal":
        raise LecturaFallida("El servicio no quiso leer estos archivos.")
    if r.stop_reason == "max_tokens":
        raise LecturaFallida("Son demasiadas boletas para una sola lectura. Súbelas en grupos más chicos.")
    import json

    texto = next((b.text for b in r.content if b.type == "text"), "")
    try:
        datos = json.loads(texto)
    except json.JSONDecodeError:
        raise LecturaFallida("La lectura llegó incompleta. Intenta de nuevo.") from None
    uso = {"modelo": r.model, "entrada": r.usage.input_tokens, "salida": r.usage.output_tokens}
    log.info("Lector de boletas: %s archivos, %s", len(archivos), uso)
    return datos, uso


# ---------------------------------------------------------------------------
# Interpretación: de la lectura de la IA a filas de la vista previa
# ---------------------------------------------------------------------------
# Campo de la IA -> campo del modelo (gas o agua se decide por el servicio)
_A_MODELO = {
    "numero_boleta": "boleta_numero",
    "periodo_desde": "periodo_desde",
    "periodo_hasta": "periodo_hasta",
    "fecha_emision": "fecha_emision",
    "total_periodo": "cost",
    "monto_bruto": "gas_bruto",
    "descuento": "descuento",
    "iva": "iva",
    "lectura_anterior": "lectura_anterior",
    "lectura_actual": "lectura_actual",
    "factor": "factor",
    "dias": "dias",
}
CAMPOS_FILA = (
    "m3_gas", "m3_water", "cost", "boleta_numero", "periodo_desde", "periodo_hasta",
    "fecha_emision", "gas_bruto", "descuento", "iva", "lectura_anterior",
    "lectura_actual", "factor", "dias",
)


def _limpio(campo: str, valor, dudas: list[str]):
    if valor in (None, ""):
        return None
    try:
        return importar_excel._convertir(campo, valor)
    except importar_excel._ValorInvalido:
        dudas.append(f"Se descartó un valor ilegible en {importar_excel.ETIQUETAS[campo].lower()} («{valor}»).")
        return None


def _mes_de(valores: dict) -> tuple[int, str] | None:
    """Mes de consumo = mes en que empieza el periodo facturado. Sin periodo,
    se estima como el mes anterior a la emisión."""
    if valores.get("periodo_desde"):
        d = valores["periodo_desde"]
        return d.year, months.ABREVIATURAS[d.month - 1]
    if valores.get("fecha_emision"):
        d = valores["fecha_emision"].replace(day=1) - datetime.timedelta(days=1)
        return d.year, months.ABREVIATURAS[d.month - 1]
    return None


def _json(v):
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, datetime.date):
        return v.isoformat()
    return v


def _miles(valor) -> str:
    return f"{round(valor):,}".replace(",", ".")


def _combinar(grupo: list[dict]) -> dict:
    """Junta las boletas de un mismo mes en una fila.

    Los datos de la boleta (N°, periodo, montos) salen de la de gas; de la
    de agua se toman los m³ de agua. El costo del mes es el del gas, como en
    el Excel de control; el monto del agua queda como nota.
    """
    if len(grupo) == 1:
        return grupo[0]
    grupo = sorted(grupo, key=lambda f: f["servicios"][0] != "gas")   # gas primero
    base = dict(grupo[0], dudas=[], archivos=set(grupo[0]["archivos"]))
    servicios = {f["servicios"][0] for f in grupo}
    varios = len(servicios) > 1
    for f in grupo:
        s = f["servicios"][0]
        base["archivos"] |= set(f["archivos"])
        base["dudas"] += [f"{s.capitalize()}: {d}" if varios else d for d in f["dudas"]]
        if f is grupo[0]:
            continue
        for campo in CAMPOS_FILA:
            if campo == "cost" and s != base["servicios"][0]:
                if f.get("cost") is not None:
                    base["dudas"].append(
                        f"El monto de la boleta de {s} (${_miles(f['cost'])}) no se suma al costo del mes."
                    )
                continue
            if base.get(campo) is None:
                base[campo] = f.get(campo)
        if s == base["servicios"][0]:
            base["dudas"].append(f"Hay más de una boleta de {s} para este mes: revisa que no sea otro mes.")
    base["archivos"] = sorted(base["archivos"])
    base["servicios"] = sorted(servicios)
    return base


def interpretar(user, lectura: dict, nombres: list[str]) -> dict:
    """Convierte la lectura en filas (una por mes) listas para revisar."""
    n = len(nombres)
    por_mes: dict[tuple, dict] = {}
    sin_mes = []

    for b in lectura.get("boletas", []):
        servicio = b.get("servicio") or "otro"
        dudas = [d for d in b.get("dudas", []) if d]
        indices = sorted({i - 1 for i in b.get("archivos", []) if 1 <= i <= n})
        valores = {}
        for ia, campo in _A_MODELO.items():
            valores[campo] = _limpio(campo, b.get(ia), dudas)
        consumo = "m3_water" if servicio == "agua" else "m3_gas"
        valores[consumo] = _limpio(consumo, b.get("consumo_m3"), dudas)
        if servicio == "otro":
            dudas.append("No parece una boleta de gas ni de agua.")

        fila = {
            "archivos": indices,
            "servicios": [servicio],
            "empresa": b.get("empresa") or "",
            **valores,
            "dudas": dudas,
        }
        mes = _mes_de(valores)
        if mes is None:
            fila["dudas"].append("No se encontró el periodo ni la fecha de emisión: elige el mes.")
            sin_mes.append(fila)
            continue

        por_mes.setdefault(mes, []).append(fila)

    existentes = set(GasConsumption.objects.filter(user=user).values_list("year", "month"))
    filas = []
    for (year, month), grupo in sorted(por_mes.items(), key=lambda x: (x[0][0], months.a_indice(x[0][1]))):
        fila = _combinar(grupo)
        filas.append({"year": year, "month": month, "month_label": months.etiqueta(month),
                      "existe": (year, month) in existentes, **fila})
    for fila in sin_mes:
        filas.append({"year": None, "month": None, "month_label": "", "existe": False, **fila})

    usados = {i for f in filas for i in f["archivos"]}
    no_leidos = [nombres[i] for i in range(n) if i not in usados]
    return {
        "filas": [{k: _json(v) for k, v in f.items()} for f in filas],
        "archivos": nombres,
        "no_leidos": no_leidos,
        "total": len(filas),
        "existentes": sum(1 for f in filas if f["existe"]),
    }


def leer(user, archivos) -> dict:
    """Valida, consulta a la IA e interpreta. No guarda nada."""
    archivos = boletas.validar_varios(archivos)
    lectura, uso = consultar_ia(archivos)
    resultado = interpretar(user, lectura, [a.name for a in archivos])
    resultado["uso"] = uso
    return resultado


# ---------------------------------------------------------------------------
# Guardado de lo revisado
# ---------------------------------------------------------------------------
class DatosInvalidos(ValueError):
    pass


def guardar(user, filas: list[dict], archivos, modo: str) -> dict:
    """Registra los meses revisados y adjunta los archivos a su mes.

    ``filas``: lo que devolvió :func:`leer`, con las correcciones del usuario
    (year, month, campos y ``archivos`` = índices en la lista ``archivos``).
    En modo ``solo_nuevos`` los meses que ya existían no cambian sus datos,
    pero igual se les adjunta la boleta como respaldo.
    """
    if modo not in MODOS:
        raise DatosInvalidos("Elige si reemplazar los meses existentes o cargar solo los nuevos.")
    archivos = boletas.validar_varios(archivos)
    if not isinstance(filas, list) or not filas:
        raise DatosInvalidos("No hay meses para guardar.")

    limpias, vistos = [], set()
    for n, f in enumerate(filas, start=1):
        mes = months.abreviar(f.get("month"))
        try:
            year = int(f.get("year"))
        except (TypeError, ValueError):
            year = None
        if not mes or not year or not 2000 <= year <= 2100:
            raise DatosInvalidos(f"Fila {n}: elige el mes y el año.")
        if (year, mes) in vistos:
            raise DatosInvalidos(f"{months.etiqueta(mes)} {year} está dos veces: combínalos o corrige el mes.")
        vistos.add((year, mes))
        dudas = []
        valores = {c: _limpio(c, f.get(c), dudas) for c in CAMPOS_FILA}
        if dudas:
            raise DatosInvalidos(f"{months.etiqueta(mes)} {year}: {dudas[0]}")
        indices = [i for i in f.get("archivos", []) if isinstance(i, int) and 0 <= i < len(archivos)]
        limpias.append((year, mes, valores, indices))

    existentes = set(GasConsumption.objects.filter(user=user).values_list("year", "month"))
    creados = actualizados = sin_cambios = adjuntos = 0
    with transaction.atomic():
        for year, mes, valores, indices in limpias:
            existe = (year, mes) in existentes
            if existe and modo == "solo_nuevos":
                registro = GasConsumption.objects.get(user=user, year=year, month=mes)
                sin_cambios += 1
            else:
                datos = {k: v for k, v in valores.items() if v is not None}
                if not datos and not existe:
                    raise DatosInvalidos(f"{months.etiqueta(mes)} {year} no tiene ningún dato.")
                registro, creado = registrar_consumo(
                    user=user, year=year, month=mes, reemplazar=False, **datos
                )
                creados += creado
                actualizados += not creado
            for i in indices:
                boletas.adjuntar(registro, archivos[i])
                adjuntos += 1
    return {"creados": creados, "actualizados": actualizados, "sin_cambios": sin_cambios, "boletas": adjuntos}


def mensaje_resultado(r: dict) -> str:
    partes = []
    if r["creados"]:
        partes.append(f"{r['creados']} mes{'es' if r['creados'] != 1 else ''} nuevo{'s' if r['creados'] != 1 else ''}")
    if r["actualizados"]:
        partes.append(f"{r['actualizados']} actualizado{'s' if r['actualizados'] != 1 else ''}")
    if r["sin_cambios"]:
        partes.append(f"{r['sin_cambios']} ya cargado{'s' if r['sin_cambios'] != 1 else ''} (solo se adjuntó la boleta)")
    texto = ", ".join(partes) or "sin cambios en los datos"
    return f"Boletas guardadas: {texto}. {r['boletas']} archivo{'s' if r['boletas'] != 1 else ''} adjunto{'s' if r['boletas'] != 1 else ''}."


# ---------------------------------------------------------------------------
# Entradas comunes de la web y la API: devuelven (json, código HTTP)
# ---------------------------------------------------------------------------
def procesar_lectura(user, archivos) -> tuple[dict, int]:
    try:
        return leer(user, archivos), 200
    except boletas.BoletaInvalida as exc:
        return {"error": str(exc)}, 400
    except LectorNoDisponible as exc:
        return {"error": str(exc)}, 503
    except LecturaFallida as exc:
        return {"error": str(exc)}, 502


def procesar_guardado(user, archivos, filas_json: str, modo: str | None) -> tuple[dict, int]:
    import json

    try:
        filas = json.loads(filas_json or "[]")
    except json.JSONDecodeError:
        return {"error": "Los datos revisados llegaron incompletos."}, 400
    try:
        r = guardar(user, filas, archivos, modo or "")
    except (DatosInvalidos, boletas.BoletaInvalida) as exc:
        return {"error": str(exc)}, 400
    return {"ok": True, **r, "mensaje": mensaje_resultado(r)}, 200
