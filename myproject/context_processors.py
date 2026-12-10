from django.conf import settings


def site(request):
    """Публичный адрес сайта (для абсолютных ссылок в метатегах) и контакты из настроек."""
    return {
        'site_url': settings.PUBLIC_BASE_URL,
        'contact_email': settings.CONTACT_EMAIL,
        'legal_entity': settings.LEGAL_ENTITY,
    }
