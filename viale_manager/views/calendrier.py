import unicodedata
from datetime import date, timedelta

from django.contrib.auth.mixins import PermissionRequiredMixin
from django.http import JsonResponse
from django.shortcuts import render
from django.views import View

from viale_manager.models import Sejours


def _get_sejours(start_str, end_str):
    if not start_str or not end_str:
        return Sejours.objects.none()
    return (
        Sejours.objects
        .select_related('visitor', 'reservation')
        .pour_periode(start_str[:10], end_str[:10])
        .order_by('arrival_date', 'visitor__nom')
    )


def _cle_nom(sejour):
    """Clé de tri par nom puis prénom, sans tenir compte des accents ni de la casse."""
    def normaliser(texte):
        decompose = unicodedata.normalize('NFKD', texte.strip())
        return ''.join(c for c in decompose if not unicodedata.combining(c)).casefold()

    return normaliser(sejour.visitor.nom), normaliser(sejour.visitor.prenom), sejour.arrival_date, sejour.pk


def _trier_par_nom(sejours):
    """Trie par nom en gardant ensemble les séjours d'une même réservation.

    Une réservation se place d'après le premier nom, par ordre alphabétique, de ses séjours.
    """
    sejours = sorted(sejours, key=_cle_nom)
    premiers = {}
    for rang, sejour in enumerate(sejours):
        premiers.setdefault(sejour.reservation_id, rang)
    return sorted(sejours, key=lambda s: premiers[s.reservation_id])


class _SejoursPermissionMixin(PermissionRequiredMixin):
    permission_required = 'viale_manager.view_sejours'
    raise_exception = True


class CalendrierView(_SejoursPermissionMixin, View):
    admin_site = None

    def get(self, request):
        context = {
            **self.admin_site.each_context(request),
            'title': 'Calendrier des séjours',
        }
        return render(request, 'viale_manager/admin/calendrier.html', context)


class CalendrierResourcesView(_SejoursPermissionMixin, View):
    def get(self, request):
        qs = _get_sejours(request.GET.get('start', ''), request.GET.get('end', ''))
        qs = qs.select_related(None).select_related('visitor')
        resources = [
            {'id': str(s.id), 'title': str(s.visitor), 'ordre': ordre}
            for ordre, s in enumerate(_trier_par_nom(qs))
        ]
        return JsonResponse(resources, safe=False)


class CalendrierEventsView(_SejoursPermissionMixin, View):
    def get(self, request):
        qs = _get_sejours(request.GET.get('start', ''), request.GET.get('end', ''))
        events = []
        for s in qs:
            color = s.reservation.color
            events.append({
                'id': str(s.id),
                'resourceId': str(s.id),
                'title': str(s.visitor),
                'start': s.arrival_date.isoformat(),
                'end': ((s.departure_date + timedelta(days=1)) if s.departure_date else date(date.today().year + 1, 1, 1)).isoformat(),
                'backgroundColor': color,
                'borderColor': color,
                'textColor': '#1a1a1a',
            })
        return JsonResponse(events, safe=False)
