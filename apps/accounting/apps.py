from django.apps import AppConfig


class AccountingConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'apps.accounting'
    verbose_name = 'Accounting & Finance'

    def ready(self):
        from django.db.models.signals import post_migrate
        from . import signals
        signals.connect()
        post_migrate.connect(_seed_finance_masters, sender=self)


def _seed_finance_masters(sender, **kwargs):
    """After every migrate: make sure the default TDS sections, HSN codes and compliance register exist (idempotent)."""
    try:
        from .finance_views import seed_finance
        seed_finance()
    except Exception:  # first migrate: tables may not exist yet
        pass
