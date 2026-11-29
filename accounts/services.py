# accounts/services.py
"""Logica de negocio del consumo, fuera de las vistas.

El alta de consumo estaba copiada en tres sitios (``admin_dashboard``,
``user_dashboard`` y ``admin_add_consumption``), cada uno con su propia
variante de ``filter(...).first()`` seguido de ``save()`` o ``create()``.
Ademas de ser triple mantenimiento, ese patron tiene una condicion de
carrera: dos envios simultaneos del mismo mes crean dos filas.

Aqui vive una sola implementacion basada en ``update_or_create``, respaldada
por la restriccion de unicidad de la migracion 0013.
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from django.db.models import Avg, Count, Q, Sum
from django.utils import timezone

from . import months
from .models import GasConsumption, User
from monitoring.models import Consumption


class MesInvalido(ValueError):
    """El mes recibido no se pudo interpretar."""


# ---------------------------------------------------------------------------
# Alta y actualizacion de consumo
# ---------------------------------------------------------------------------
def _vacio(valor) -> bool:
    """True si el campo no se completó (None o texto en blanco)."""
    return valor is None or (isinstance(valor, str) and not valor.strip())


def _a_decimal(valor) -> Decimal:
    """Convierte a Decimal tolerando comas decimales. Valores ilegibles = 0."""
    if isinstance(valor, Decimal):
        return valor
    try:
        return Decimal(str(valor).strip().replace(",", "."))
    except (InvalidOperation, ValueError):
        return Decimal("0")


# Campos de un mes que se pueden registrar, con su tipo.
CAMPOS_CONSUMO: dict[str, str] = {
    "day": "entero",
    "m3_water": "decimal",
    "m3_gas": "decimal",
    "cost": "decimal",
    "boleta_numero": "texto",
    "fecha_emision": "fecha",
    "periodo_desde": "fecha",
    "periodo_hasta": "fecha",
    "gas_bruto": "decimal",
    "descuento": "decimal",
    "iva": "decimal",
    "lectura_anterior": "decimal",
    "lectura_actual": "decimal",
    "factor": "decimal",
    "dias": "entero",
    "archivo_fuente": "texto",
}


def _a_fecha(valor) -> datetime.date | None:
    if isinstance(valor, datetime.datetime):
        return valor.date()
    if isinstance(valor, datetime.date):
        return valor
    try:
        return datetime.date.fromisoformat(str(valor).strip()[:10])
    except ValueError:
        return None


def _convertir(tipo: str, valor):
    if tipo == "decimal":
        return _a_decimal(valor)
    if tipo == "entero":
        return int(valor)
    if tipo == "fecha":
        return _a_fecha(valor)
    return str(valor).strip()


def registrar_consumo(
    *,
    user,
    year: int,
    month,
    reemplazar: bool = False,
    **campos,
) -> tuple[GasConsumption, bool]:
    """Crea o actualiza el consumo de un mes.

    Devuelve ``(registro, fue_creado)``. ``campos`` son los de
    :data:`CAMPOS_CONSUMO` (agua, gas, costo, día y datos de la boleta).

    Por defecto solo se escriben los campos que vienen con valor: si el mes ya
    existe y llega únicamente el gas, el agua y el costo guardados se
    conservan. Un ``0`` explícito sí se guarda; un campo vacío o ``None`` no
    toca nada.

    Con ``reemplazar=True`` (carga de Excel en modo reemplazo) cada campo
    recibido se escribe tal cual, aunque venga vacío. Los campos que no se
    reciben se conservan.

    El mes se normaliza siempre a su abreviatura canonica, asi que da igual si
    llega como "Mayo", "may-24" o 5.

    Lanza :class:`MesInvalido` si el mes no se reconoce; antes el codigo
    asumia enero en silencio, lo que ensuciaba los datos sin avisar.
    """
    desconocidos = set(campos) - set(CAMPOS_CONSUMO)
    if desconocidos:
        raise TypeError(f"Campos desconocidos: {', '.join(sorted(desconocidos))}")

    abreviatura = months.abreviar(month)
    if abreviatura is None:
        raise MesInvalido(f"No se reconoce el mes {month!r}.")

    valores = {}
    for campo, valor in campos.items():
        tipo = CAMPOS_CONSUMO[campo]
        if _vacio(valor):
            if reemplazar:
                valores[campo] = "" if tipo == "texto" else None
            continue
        valores[campo] = _convertir(tipo, valor)

    # update_or_create bloquea la fila (select_for_update) y la restriccion
    # de unicidad evita duplicados con envios simultaneos.
    registro, creado = GasConsumption.objects.update_or_create(
        user=user,
        year=int(year),
        month=abreviatura,
        defaults=valores,
        # La fecha de la primera carga alimenta los recordatorios.
        create_defaults={**valores, "creado": timezone.now()},
    )
    return registro, creado


# ---------------------------------------------------------------------------
# Series para graficos
# ---------------------------------------------------------------------------
def serie_anual(user_id: int, year: int) -> dict[str, list[float]]:
    """Consumo de agua y gas de un usuario, en 12 posiciones (enero..diciembre)."""
    agua = [0.0] * 12
    gas = [0.0] * 12

    filas = (
        GasConsumption.objects
        .filter(user_id=user_id, year=year)
        .values("month")
        .annotate(agua=Sum("m3_water"), gas=Sum("m3_gas"))
    )
    for fila in filas:
        posicion = months.a_posicion(fila["month"])
        if posicion is None:
            continue  # dato historico ilegible: se ignora en vez de caer en enero
        agua[posicion] = float(fila["agua"] or 0)
        gas[posicion] = float(fila["gas"] or 0)

    return {"water": agua, "gas": gas}


def _serie_global(year: int) -> dict[str, list[float]]:
    """Consumo agregado de todas las calderas, desde la tabla legacy."""
    agua = [0.0] * 12
    gas = [0.0] * 12

    filas = (
        Consumption.objects
        .filter(date__year=year)
        .values("date__month")
        .annotate(agua=Sum("water_m3"), gas=Sum("gas_m3"))
    )
    for fila in filas:
        posicion = fila["date__month"] - 1
        if 0 <= posicion < 12:
            agua[posicion] = float(fila["agua"] or 0)
            gas[posicion] = float(fila["gas"] or 0)

    return {"water": agua, "gas": gas}


def datos_comparativa(*, user_id: int | None, anio_actual: int, anio_previo: int) -> dict:
    """Arma el payload que consumen los graficos de Chart.js.

    Si ``user_id`` viene, usa el consumo de ese usuario. Si no, el global.
    """
    if user_id:
        previo = serie_anual(user_id, anio_previo)
        actual = serie_anual(user_id, anio_actual)
    else:
        previo = _serie_global(anio_previo)
        actual = _serie_global(anio_actual)

    return {
        "labels": list(months.ETIQUETAS_CORTAS),
        "years": {"prev": anio_previo, "now": anio_actual},
        # Meses del año actual que ya transcurrieron. El grafico corta la
        # serie ahi para no dibujar los meses futuros como consumo cero.
        "hasta_mes": meses_transcurridos(anio_actual),
        "water": {"prev": previo["water"], "now": actual["water"]},
        "gas": {"prev": previo["gas"], "now": actual["gas"]},
    }


def meses_transcurridos(year: int) -> int:
    """Cuantos meses de ``year`` ya empezaron: 12 si es pasado, 0 si es futuro."""
    hoy = timezone.localdate()
    if year < hoy.year:
        return 12
    if year > hoy.year:
        return 0
    return hoy.month


def series_por_anio(user) -> dict[int, dict[str, list[float | None]]]:
    """Todas las series del usuario, agrupadas por año, para el panel.

    A diferencia de :func:`serie_anual`, los meses sin registro van en
    ``None`` para que el grafico muestre un hueco y no un falso cero.
    """
    series: dict[int, dict[str, list[float | None]]] = {}
    filas = GasConsumption.objects.filter(user=user).values_list(
        "year", "month", "m3_water", "m3_gas", "cost"
    )
    for anio, mes, agua, gas, costo in filas:
        posicion = months.a_posicion(mes)
        if posicion is None:
            continue
        serie = series.setdefault(
            anio, {"water": [None] * 12, "gas": [None] * 12, "cost": [None] * 12}
        )
        serie["water"][posicion] = float(agua) if agua is not None else None
        serie["gas"][posicion] = float(gas) if gas is not None else None
        serie["cost"][posicion] = float(costo) if costo is not None else None
    return dict(sorted(series.items(), reverse=True))


# ---------------------------------------------------------------------------
# Historial y totales
# ---------------------------------------------------------------------------
@dataclass
class FilaHistorial:
    """Una fila de la tabla de historial, con su variacion interanual."""
    year: int
    month: str
    month_label: str
    m3_water: Decimal | None
    m3_gas: Decimal | None
    cost: Decimal | None
    diff_water: Decimal | None = None
    pct_water: float | None = None
    diff_gas: Decimal | None = None
    pct_gas: float | None = None
    boleta_numero: str = ""
    periodo_desde: datetime.date | None = None
    periodo_hasta: datetime.date | None = None
    id: int | None = None
    boletas: tuple[int, ...] = ()

    @property
    def tiene_boleta(self) -> bool:
        return bool(self.boletas)


def _variacion(actual, anterior) -> tuple[Decimal | None, float | None]:
    """Diferencia absoluta y porcentual entre dos medidas."""
    if actual is None or anterior is None:
        return None, None
    diferencia = actual - anterior
    if not anterior:  # cubre 0 y Decimal("0"): evita division por cero
        return diferencia, None
    return diferencia, float(diferencia / anterior * 100)


def historial(user) -> list[FilaHistorial]:
    """Registros del usuario, del mas reciente al mas antiguo, con variacion
    contra el mismo mes del año anterior."""
    registros = list(
        GasConsumption.objects.filter(user=user).order_by("-year", "-id").prefetch_related("archivos")
    )

    # Indice (año, mes) -> registro, para buscar el año anterior en O(1).
    indice = {}
    for registro in registros:
        abreviatura = months.abreviar(registro.month)
        if abreviatura:
            indice[(registro.year, abreviatura)] = registro

    filas = []
    for registro in registros:
        abreviatura = months.abreviar(registro.month)
        anterior = indice.get((registro.year - 1, abreviatura)) if abreviatura else None

        diff_agua, pct_agua = _variacion(
            registro.m3_water, anterior.m3_water if anterior else None
        )
        diff_gas, pct_gas = _variacion(
            registro.m3_gas, anterior.m3_gas if anterior else None
        )

        filas.append(FilaHistorial(
            year=registro.year,
            month=abreviatura or registro.month,
            month_label=months.etiqueta(registro.month, defecto=registro.month or "—"),
            m3_water=registro.m3_water,
            m3_gas=registro.m3_gas,
            cost=registro.cost,
            boleta_numero=registro.boleta_numero,
            periodo_desde=registro.periodo_desde,
            periodo_hasta=registro.periodo_hasta,
            id=registro.pk,
            boletas=tuple(a.pk for a in registro.archivos.all()),
            diff_water=diff_agua, pct_water=pct_agua,
            diff_gas=diff_gas, pct_gas=pct_gas,
        ))

    return filas


def resumen_anual(user, year: int | None) -> dict:
    """Totales y promedios de un año. Devuelve claves siempre presentes."""
    vacio = {
        "total_water": None, "total_gas": None, "total_cost": None,
        "water_avg": None, "gas_avg": None,
    }
    if not year:
        return vacio

    consulta = GasConsumption.objects.filter(user=user, year=year)
    return {
        **consulta.aggregate(
            total_water=Sum("m3_water"),
            total_gas=Sum("m3_gas"),
            total_cost=Sum("cost"),
        ),
        **consulta.aggregate(
            water_avg=Avg("m3_water"),
            gas_avg=Avg("m3_gas"),
        ),
    }


def buscar_mes(user, year: int | None, month) -> tuple[GasConsumption | None, dict | None]:
    """Busca el registro de un mes puntual y calcula su variacion interanual.

    Devuelve ``(registro, comparativa)``; ambos pueden ser ``None``.
    """
    abreviatura = months.abreviar(month)
    if not (year and abreviatura):
        return None, None

    actual = GasConsumption.objects.filter(
        user=user, year=year, month=abreviatura
    ).first()
    if actual is None:
        return None, None

    anterior = GasConsumption.objects.filter(
        user=user, year=year - 1, month=abreviatura
    ).first()
    if anterior is None:
        return actual, None

    diff_agua, pct_agua = _variacion(actual.m3_water, anterior.m3_water)
    diff_gas, pct_gas = _variacion(actual.m3_gas, anterior.m3_gas)

    return actual, {
        "prev_year": year - 1,
        "water_diff": diff_agua, "water_pct": pct_agua,
        "gas_diff": diff_gas, "gas_pct": pct_gas,
    }


def anios_disponibles(user) -> list[int]:
    """Años con registros, del mas reciente al mas antiguo.

    El ``order_by()`` vacio es obligatorio: el ``Meta.ordering`` del modelo
    incluye ``id``, y Django añade los campos de ordenamiento al SELECT, con
    lo que el DISTINCT dejaria de agrupar por año y devolveria repetidos.
    """
    return list(
        GasConsumption.objects.filter(user=user)
        .order_by()
        .values_list("year", flat=True)
        .distinct()
        .order_by("-year")
    )


# ---------------------------------------------------------------------------
# Resumen del panel de administracion
# ---------------------------------------------------------------------------
def _variacion_pct(actual: float, anterior: float) -> float | None:
    """Variacion porcentual; None si no hay base para comparar."""
    if not anterior:
        return None
    return round((actual - anterior) / anterior * 100, 1)


def _totales(qs) -> dict[str, float]:
    t = qs.aggregate(agua=Sum("m3_water"), gas=Sum("m3_gas"), costo=Sum("cost"))
    return {k: float(v or 0) for k, v in t.items()}


def serie_clientes(year: int) -> dict[str, list[float | None]]:
    """Consumo sumado de todos los clientes, mes a mes (None = sin registros)."""
    agua: list[float | None] = [None] * 12
    gas: list[float | None] = [None] * 12
    filas = (
        GasConsumption.objects.filter(year=year)
        .order_by()
        .values("month")
        .annotate(agua=Sum("m3_water"), gas=Sum("m3_gas"))
    )
    for fila in filas:
        posicion = months.a_posicion(fila["month"])
        if posicion is None:
            continue
        agua[posicion] = float(fila["agua"]) if fila["agua"] is not None else None
        gas[posicion] = float(fila["gas"]) if fila["gas"] is not None else None
    return {"water": agua, "gas": gas}


def resumen_panel(hoy=None) -> dict:
    """Metricas de la pagina principal del administrador.

    Las comparaciones contra el año anterior usan el mismo periodo
    (enero..mes actual) para no comparar un año a medias con uno completo.
    """
    hoy = hoy or timezone.localdate()
    anio, previo = hoy.year, hoy.year - 1
    meses_periodo = list(months.ABREVIATURAS[: hoy.month])
    mes_actual = months.ABREVIATURAS[hoy.month - 1]

    # ---- Consumo del año vs mismo periodo del año anterior ----
    actual = _totales(GasConsumption.objects.filter(year=anio))
    anterior = _totales(GasConsumption.objects.filter(year=previo, month__in=meses_periodo))
    consumo = {
        clave: {
            "actual": actual[clave],
            "anterior": anterior[clave],
            "variacion": _variacion_pct(actual[clave], anterior[clave]),
        }
        for clave in ("agua", "gas", "costo")
    }

    # ---- Clientes (sin administradores ni superusuarios) ----
    clientes = User.objects.filter(role=User.Roles.USER, is_superuser=False)
    conteo = clientes.aggregate(
        total=Count("id"), activos=Count("id", filter=Q(is_active=True))
    )
    conteo["inactivos"] = conteo["total"] - conteo["activos"]
    conteo["admins"] = User.objects.exclude(pk__in=clientes.values("pk")).count()

    activos = clientes.filter(is_active=True).select_related("profile")
    con_registro = set(
        GasConsumption.objects.filter(year=anio, month=mes_actual)
        .values_list("user_id", flat=True)
    )
    sin_registro = [u for u in activos.order_by("username") if u.pk not in con_registro]

    sin_link = list(
        activos.filter(Q(profile__link="") | Q(profile__link__isnull=True)).order_by("username")
    )

    limite = hoy + datetime.timedelta(days=30)
    mantencion = list(
        activos.filter(profile__next_maintenance__lte=limite)
        .order_by("profile__next_maintenance")
    )
    vencidas = sum(1 for u in mantencion if u.profile.next_maintenance < hoy)

    # ---- Mayores consumos del año ----
    ranking = list(
        GasConsumption.objects.filter(year=anio)
        .order_by()
        .values("user_id", "user__username")
        .annotate(agua=Sum("m3_water"), gas=Sum("m3_gas"), costo=Sum("cost"))
        .order_by("-gas", "-agua")[:5]
    )
    for fila in ranking:
        for k in ("agua", "gas", "costo"):
            fila[k] = float(fila[k] or 0)
    maximo_gas = max((f["gas"] for f in ranking), default=0) or 1
    for fila in ranking:
        fila["pct"] = round(fila["gas"] / maximo_gas * 100)

    ultimos = list(
        GasConsumption.objects.select_related("user").order_by("-id")[:8]
    )

    return {
        "anio": anio,
        "anio_previo": previo,
        "mes_actual": months.NOMBRES[hoy.month - 1],
        "periodo": f"ene–{months.ABREVIATURAS[hoy.month - 1]}",
        "consumo": consumo,
        "clientes": conteo,
        "reportados": len(con_registro & set(activos.values_list("pk", flat=True))),
        "sin_registro": sin_registro,
        "sin_link": sin_link,
        "mantencion": mantencion,
        "mantencion_vencidas": vencidas,
        "mantencion_proximas": len(mantencion) - vencidas,
        "ranking": ranking,
        "ultimos": ultimos,
        "grafico": {
            "labels": list(months.ETIQUETAS_CORTAS),
            "years": {"prev": previo, "now": anio},
            "hasta_mes": hoy.month,
            "actual": serie_clientes(anio),
            "anterior": serie_clientes(previo),
        },
    }


def resumen_cliente(user, hoy=None) -> dict:
    """Indicadores de la ficha de un cliente: año en curso contra el mismo
    periodo del año anterior, último mes registrado y si ya cargó el mes."""
    hoy = hoy or timezone.localdate()
    anio, previo = hoy.year, hoy.year - 1
    meses_periodo = list(months.ABREVIATURAS[: hoy.month])
    mes_actual = months.ABREVIATURAS[hoy.month - 1]

    registros = GasConsumption.objects.filter(user=user)
    actual = _totales(registros.filter(year=anio))
    anterior = _totales(registros.filter(year=previo, month__in=meses_periodo))

    ultimo = None
    for year, mes in registros.order_by().values_list("year", "month"):
        posicion = months.a_posicion(mes)
        if posicion is not None and (ultimo is None or (year, posicion) > ultimo):
            ultimo = (year, posicion)

    return {
        "anio": anio,
        "anio_previo": previo,
        "periodo": f"ene–{mes_actual}",
        "mes_actual": months.NOMBRES[hoy.month - 1],
        "consumo": {
            clave: {
                "actual": actual[clave],
                "anterior": anterior[clave],
                "variacion": _variacion_pct(actual[clave], anterior[clave]),
            }
            for clave in ("agua", "gas", "costo")
        },
        "ultimo": f"{months.NOMBRES[ultimo[1]]} {ultimo[0]}" if ultimo else None,
        "registrado_mes": registros.filter(year=anio, month=mes_actual).exists(),
        "total_registros": registros.count(),
    }


# ---------------------------------------------------------------------------
# Antes y después de la puesta en marcha de la caldera
# ---------------------------------------------------------------------------
_MEDIDAS = (
    # clave, campo del modelo, nombre en el texto, unidad
    ("gas", "m3_gas", "el consumo de gas", "m³"),
    ("costo", "cost", "el costo", "$"),
    ("agua", "m3_water", "el consumo de agua", "m³"),
)


def _fmt(valor: float, unidad: str) -> str:
    """1234567.8 -> "1.234.568" (formato chileno, sin decimales)."""
    texto = f"{round(valor):,}".replace(",", ".")
    return f"${texto}" if unidad == "$" else f"{texto} m³"


def _pct_texto(pct: float) -> str:
    return f"{abs(pct):.1f}".replace(".", ",") + "%"


def antes_despues(user, hoy=None) -> dict:
    """Compara cada mes registrado después de la puesta en marcha con el mismo
    mes del calendario antes de ella (el año más reciente que haya).

    El mes de la puesta en marcha no se usa: mezcla los dos periodos. Solo se
    suman los pares en que ambos meses tienen el dato, para comparar lo mismo.

    Devuelve ``estado``: "sin_fecha", "sin_pares" o "ok", más los pares, los
    totales por medida y un texto interpretado prudente (variación observada,
    no ahorro atribuido).
    """
    perfil = getattr(user, "profile", None)
    inicio = perfil.fecha_puesta_marcha if perfil else None
    if not inicio:
        return {"estado": "sin_fecha", "fecha": None}

    base = {
        "fecha": inicio.isoformat(),
        "fecha_texto": inicio.strftime("%d/%m/%Y"),
        "mes_excluido": f"{months.NOMBRES[inicio.month - 1].lower()} {inicio.year}",
    }
    corte = (inicio.year, inicio.month - 1)

    registros = {}
    for r in GasConsumption.objects.filter(user=user):
        posicion = months.a_posicion(r.month)
        if posicion is not None:
            registros[(r.year, posicion)] = r

    pares = []
    for (anio, pos), despues in sorted(registros.items()):
        if (anio, pos) <= corte:
            continue
        previos = [a for (a, p) in registros if p == pos and (a, p) < corte]
        if not previos:
            continue
        antes = registros[(max(previos), pos)]
        pares.append((antes, despues))

    if not pares:
        return {
            **base, "estado": "sin_pares", "pares": [], "medidas": {},
            "texto": [
                "Todavía no hay meses comparables. Se necesita al menos un mes "
                "registrado después de la puesta en marcha que también esté "
                "registrado en algún año anterior.",
            ],
        }

    medidas = {}
    for clave, campo, _, _ in _MEDIDAS:
        validos = [(getattr(a, campo), getattr(d, campo)) for a, d in pares
                   if getattr(a, campo) is not None and getattr(d, campo) is not None]
        if not validos:
            continue
        total_antes = float(sum(a for a, _ in validos))
        total_despues = float(sum(d for _, d in validos))
        medidas[clave] = {
            "meses": len(validos),
            "antes": total_antes,
            "despues": total_despues,
            "variacion": _variacion_pct(total_despues, total_antes),
        }

    # Precio por m³ de gas: separa el efecto de la tarifa del del consumo.
    precio = None
    con_ambos = [(a, d) for a, d in pares
                 if a.cost is not None and d.cost is not None and a.m3_gas and d.m3_gas]
    if con_ambos:
        p_antes = float(sum(a.cost for a, _ in con_ambos) / sum(a.m3_gas for a, _ in con_ambos))
        p_despues = float(sum(d.cost for _, d in con_ambos) / sum(d.m3_gas for _, d in con_ambos))
        precio = {"antes": p_antes, "despues": p_despues, "variacion": _variacion_pct(p_despues, p_antes)}

    return {
        **base,
        "estado": "ok",
        "pares": [
            {
                "mes": months.ETIQUETAS_CORTAS[months.a_posicion(d.month)],
                "anio_antes": a.year,
                "anio_despues": d.year,
                "gas": [_num_o_none(a.m3_gas), _num_o_none(d.m3_gas)],
                "agua": [_num_o_none(a.m3_water), _num_o_none(d.m3_water)],
                "costo": [_num_o_none(a.cost), _num_o_none(d.cost)],
            }
            for a, d in pares
        ],
        "medidas": medidas,
        "precio_m3": precio,
        "texto": _texto_antes_despues(pares, medidas, precio, base["mes_excluido"]),
    }


def _num_o_none(valor):
    return float(valor) if valor is not None else None


def _texto_antes_despues(pares, medidas, precio, mes_excluido) -> list[str]:
    n = len(pares)
    primero, ultimo = pares[0][1], pares[-1][1]
    rango = (
        f"{months.etiqueta(primero.month).lower()} {primero.year}"
        if n == 1 else
        f"{months.etiqueta(primero.month).lower()} {primero.year} a "
        f"{months.etiqueta(ultimo.month).lower()} {ultimo.year}"
    )
    parrafos = [
        f"Se comparan {n} mes{'es' if n != 1 else ''} posteriores a la puesta en "
        f"marcha ({rango}) con los mismos meses de antes. El mes de la puesta en "
        f"marcha ({mes_excluido}) no se incluye porque mezcla ambos periodos."
    ]

    for clave, _, nombre, unidad in _MEDIDAS:
        m = medidas.get(clave)
        if not m or m["variacion"] is None:
            continue
        v = m["variacion"]
        if abs(v) < 1:
            cambio = "se mantuvo prácticamente igual"
        else:
            cambio = f"fue {_pct_texto(v)} {'menor' if v < 0 else 'mayor'}"
        parrafos.append(
            f"En esos meses, {nombre} {cambio}: {_fmt(m['antes'], unidad)} antes "
            f"y {_fmt(m['despues'], unidad)} después."
        )

    if precio and precio["variacion"] is not None and abs(precio["variacion"]) >= 5:
        sube = precio["variacion"] > 0
        parrafos.append(
            f"El precio pagado por m³ de gas {'subió' if sube else 'bajó'} "
            f"{_pct_texto(precio['variacion'])} ({_fmt(precio['antes'], '$')} → "
            f"{_fmt(precio['despues'], '$')} por m³), así que parte de la diferencia en "
            f"el costo se debe a la tarifa y no solo al consumo."
        )

    if n < 3:
        parrafos.append("Con tan pocos meses comparables la diferencia todavía es poco representativa.")
    return parrafos
