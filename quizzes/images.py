"""Удаление файлов картинок вместе с вопросами (Django сам файлы с диска не удаляет).

Копия квиза ссылается на те же файлы, поэтому файл удаляется, только когда он больше никому не нужен.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.db.models.signals import post_delete, pre_save
from django.dispatch import receiver
from django.utils import timezone

from .models import Question

logger = logging.getLogger(__name__)


def _delete_if_unused(storage, name):
    if Question.objects.filter(image=name).exists():
        return
    try:
        storage.delete(name)
    except OSError:
        # Файл подберёт ежедневная команда cleanup_images.
        logger.warning('Не удалось удалить файл картинки', exc_info=True)


def _delete_after_commit(name):
    """После фиксации транзакции: если она откатится, картинка останется на месте."""
    if name:
        storage = Question._meta.get_field('image').storage
        transaction.on_commit(lambda: _delete_if_unused(storage, name))


@receiver(post_delete, sender=Question)
def delete_image_with_question(sender, instance, **kwargs):
    _delete_after_commit(instance.image.name)


@receiver(pre_save, sender=Question)
def delete_replaced_image(sender, instance, **kwargs):
    if instance.pk is None:
        return
    old = Question.objects.filter(pk=instance.pk).values_list('image', flat=True).first()
    if old and old != instance.image.name:
        _delete_after_commit(old)


def unused_images(min_age_hours=24):
    """Файлы в questions/, на которые не ссылается ни один вопрос. Свежие не трогаем: их могут сохранять сейчас."""
    field = Question._meta.get_field('image')
    storage, folder = field.storage, field.upload_to.rstrip('/')
    if not storage.exists(folder):
        return []
    used = set(Question.objects.exclude(image='').exclude(image=None).values_list('image', flat=True))
    border = timezone.now() - timedelta(hours=min_age_hours)
    names = (f'{folder}/{file}' for file in storage.listdir(folder)[1])
    return [name for name in names if name not in used and storage.get_modified_time(name) < border]
