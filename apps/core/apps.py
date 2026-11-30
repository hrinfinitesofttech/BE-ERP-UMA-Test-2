from django.apps import AppConfig


class CoreConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.core'
    verbose_name = 'Foundation & Admin'

    def ready(self):
        from .safe_update import install
        install()   # updates never change the primary key / never write defaults the caller did not send
        # faster camelCase JSON for the big lists (must be loaded after settings, never from settings.py itself)
        try:
            from erp_backend import fast_render  # noqa: F401
        except ImportError:
            pass
