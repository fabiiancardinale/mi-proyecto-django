# accounts/boletas.py
"""Boletas adjuntas a cada mes (respaldo en PDF o foto). Un mes puede tener
varias (páginas, frente y reverso, gas y agua).

Los archivos no se publican en /media/: solo se entregan por vistas que
revisan que quien pide sea el dueño o un administrador. La app móvil, que
abre la boleta en el navegador del teléfono, recibe un enlace firmado que
caduca a los pocos minutos.
"""

from __future__ import annotations

import os

from django.core import signing
from django.http import FileResponse, Http404

from .models import ArchivoBoleta, GasConsumption

TAMANO_MAXIMO = 10 * 1024 * 1024  # 10 MB: una foto de teléfono pesa 2-5 MB
MAX_POR_ENVIO = 12
MINUTOS_ENLACE = 10
_SAL_ENLACE = "boleta"

# Extensión -> (tipo MIME, prueba de los primeros bytes)
TIPOS = {
    ".pdf": ("application/pdf", lambda b: b.startswith(b"%PDF")),
    ".jpg": ("image/jpeg", lambda b: b.startswith(b"\xff\xd8\xff")),
    ".jpeg": ("image/jpeg", lambda b: b.startswith(b"\xff\xd8\xff")),
    ".png": ("image/png", lambda b: b.startswith(b"\x89PNG")),
    ".webp": ("image/webp", lambda b: b[:4] == b"RIFF" and b[8:12] == b"WEBP"),
    ".heic": ("image/heic", lambda b: b[4:8] == b"ftyp"),
}
ACEPTA = ",".join([*TIPOS, "application/pdf", "image/*"])


class BoletaInvalida(ValueError):
    """El archivo no se puede adjuntar. El mensaje se muestra tal cual."""


def extension(archivo) -> str:
    return os.path.splitext(getattr(archivo, "name", "") or "")[1].lower()


def validar(archivo) -> str:
    """Revisa tamaño, extensión y contenido real. Devuelve la extensión."""
    if archivo is None:
        raise BoletaInvalida("Selecciona el archivo de la boleta.")
    nombre = getattr(archivo, "name", "") or "archivo"
    if archivo.size > TAMANO_MAXIMO:
        raise BoletaInvalida(f"«{nombre}» pesa más de 10 MB.")
    ext = extension(archivo)
    if ext not in TIPOS:
        raise BoletaInvalida(f"«{nombre}» debe ser PDF o imagen (JPG, PNG, WEBP o HEIC).")
    inicio = archivo.read(16)
    archivo.seek(0)
    if not TIPOS[ext][1](inicio):
        raise BoletaInvalida(f"«{nombre}» no parece un PDF o una imagen válida.")
    return ext


def validar_varios(archivos) -> list:
    archivos = [a for a in archivos if a]
    if not archivos:
        raise BoletaInvalida("Selecciona al menos una boleta.")
    if len(archivos) > MAX_POR_ENVIO:
        raise BoletaInvalida(f"Puedes subir hasta {MAX_POR_ENVIO} archivos a la vez.")
    for a in archivos:
        validar(a)
    return archivos


def puede_ver(usuario, consumo: GasConsumption) -> bool:
    return consumo.user_id == usuario.id or usuario.is_superuser or usuario.is_admin()


def adjuntar(consumo: GasConsumption, archivo) -> ArchivoBoleta:
    """Agrega una boleta al mes (no reemplaza las que ya tenga)."""
    validar(archivo)
    archivo.seek(0)
    boleta = ArchivoBoleta(consumo=consumo)
    boleta.archivo.save(archivo.name, archivo, save=True)
    return boleta


def quitar(boleta: ArchivoBoleta) -> None:
    """Borra la boleta; el archivo lo borra la señal post_delete."""
    boleta.delete()


def respuesta(boleta: ArchivoBoleta, *, descargar: bool = False) -> FileResponse:
    """La boleta como respuesta HTTP: en línea (para verla) o como descarga."""
    try:
        archivo = boleta.archivo.open("rb")
    except (FileNotFoundError, ValueError):
        raise Http404("No se encontró el archivo de la boleta.") from None
    c = boleta.consumo
    ext = os.path.splitext(boleta.archivo.name)[1].lower()
    nombre = f"boleta_{c.user.username}_{c.year}_{c.month}_{boleta.pk}{ext}"
    r = FileResponse(
        archivo,
        as_attachment=descargar,
        filename=nombre,
        content_type=TIPOS.get(ext, ("application/octet-stream",))[0],
    )
    r["X-Content-Type-Options"] = "nosniff"
    r["Cache-Control"] = "private, max-age=0"
    return r


def obtener(pk: int) -> ArchivoBoleta:
    try:
        return ArchivoBoleta.objects.select_related("consumo__user").get(pk=pk)
    except ArchivoBoleta.DoesNotExist:
        raise Http404 from None


def enlace_firmado(boleta: ArchivoBoleta) -> str:
    """Token para /boleta/<token>/, válido por MINUTOS_ENLACE minutos."""
    return signing.dumps(boleta.pk, salt=_SAL_ENLACE)


def desde_enlace(token: str) -> ArchivoBoleta:
    try:
        pk = signing.loads(token, salt=_SAL_ENLACE, max_age=MINUTOS_ENLACE * 60)
    except signing.BadSignature:
        raise Http404("El enlace de la boleta caducó o no es válido.") from None
    return obtener(pk)
