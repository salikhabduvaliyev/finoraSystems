from django.apps import AppConfig
from django.core.signals import request_finished


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'core'
    verbose_name = 'Sayt kontenti'

    def ready(self):
        # Telegram'ga yetib bormagan arizalarni keyingi tashriflarda qayta yuborish
        from .notify import flush_after_response
        request_finished.connect(flush_after_response, dispatch_uid='tg-outbox-flush')
