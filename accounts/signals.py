"""Señales: perfil automático al crear un usuario y limpieza de boletas."""

from django.conf import settings
from django.db import transaction
from django.db.models.signals import post_delete, post_save
from django.dispatch import receiver

from .models import ArchivoBoleta, Profile


@receiver(post_save, sender=settings.AUTH_USER_MODEL)
def crear_perfil(sender, instance, created, **kwargs):
    if created:
        Profile.objects.get_or_create(user=instance)


@receiver(post_delete, sender=ArchivoBoleta)
def borrar_archivo_boleta(sender, instance, **kwargs):
    """Al borrar una boleta (o su mes, o el cliente) se borra también el
    archivo. Se hace después del commit para no perderlo si algo falla."""
    if instance.archivo:
        nombre, almacen = instance.archivo.name, instance.archivo.storage
        transaction.on_commit(lambda: almacen.delete(nombre))
