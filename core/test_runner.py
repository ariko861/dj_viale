from django.conf import settings
from django.test.runner import DiscoverRunner


class TestRunner(DiscoverRunner):
    """Désactive le MFA obligatoire : la plupart des tests connectent leurs utilisateurs
    par ``force_login`` ; les tests du MFA le réactivent avec ``override_settings``."""

    def setup_test_environment(self, **kwargs):
        super().setup_test_environment(**kwargs)
        settings.MFA_OBLIGATOIRE = False
