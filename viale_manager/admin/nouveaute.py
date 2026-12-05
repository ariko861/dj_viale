from core.admin.nouveaute import NouveauteLectureAdmin
from core.models import Nouveaute
from .site import viale_admin


class NouveauteVialeAdmin(NouveauteLectureAdmin):
    """Lecture seule : les nouveautés se rédigent dans l'admin Gestion ASBL."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


viale_admin.register(Nouveaute, NouveauteVialeAdmin)
