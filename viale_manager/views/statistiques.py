from datetime import date, timedelta

from django.contrib.auth.mixins import PermissionRequiredMixin
from django.core.paginator import Paginator
from django.shortcuts import render
from django.urls import reverse
from django.views import View

from viale_manager.stats import presences_chart, statistiques, tableau_de_bord


def _date_param(request, name, default):
    try:
        return date.fromisoformat(request.GET.get(name, ''))
    except ValueError:
        return default


class _AdminPageView(View):
    admin_site = None

    def render(self, request, template, **context):
        return render(request, template, {**self.admin_site.each_context(request), **context})


class StatistiquesView(PermissionRequiredMixin, _AdminPageView):
    """Nuitées et revenus sur une période (par défaut l'année en cours)."""

    permission_required = 'viale_manager.view_statistiques'
    raise_exception = True

    def get(self, request):
        today = date.today()
        debut = _date_param(request, 'debut', today.replace(month=1, day=1))
        fin = _date_param(request, 'fin', today.replace(month=12, day=31))
        if fin < debut:
            debut, fin = fin, debut
        lignes, totaux = statistiques(debut, fin)
        page = Paginator(lignes, 50).get_page(request.GET.get('page'))
        return self.render(
            request, 'viale_manager/admin/statistiques.html',
            title='Statistiques', debut=debut, fin=fin, totaux=totaux, page=page,
        )


def _periode(debut, fin):
    return f'?debut={debut.isoformat()}&fin={fin.isoformat()}'


class PresencesView(PermissionRequiredMixin, _AdminPageView):
    """Tableau de bord des séjours : qui arrive, reste et part, et les repas (par défaut aujourd'hui)."""

    permission_required = 'viale_manager.view_sejours'
    raise_exception = True

    def get(self, request):
        today = date.today()
        debut = _date_param(request, 'debut', today)
        fin = _date_param(request, 'fin', debut)
        if fin < debut:
            debut, fin = fin, debut
        # Au-delà, la page devient illisible.
        fin = min(fin, debut + timedelta(days=92))
        jours, totaux, demandes = tableau_de_bord(debut, fin)

        duree = fin - debut + timedelta(days=1)
        demain = today + timedelta(days=1)
        raccourcis = [
            (label, _periode(d, f), (d, f) == (debut, fin))
            for label, d, f in [
                ("Aujourd'hui", today, today),
                ('Demain', demain, demain),
                ('7 prochains jours', today, today + timedelta(days=6)),
            ]
        ]
        context = dict(
            title='Présences et repas', debut=debut, fin=fin, jours=jours, totaux=totaux, demandes=demandes,
            raccourcis=raccourcis,
            url_sejours=reverse('viale_manager:viale_manager_sejours_changelist')
            + f'?present_du={debut.isoformat()}&present_au={fin.isoformat()}',
            precedente=_periode(debut - duree, fin - duree), suivante=_periode(debut + duree, fin + duree),
        )
        if len(jours) > 1:
            chiffres = [(j['jour'], len(j['restent']), len(j['arrivent']), len(j['partent'])) for j in jours]
            context['chart_data'], context['chart_options'] = presences_chart(chiffres)
            context['chiffres'] = chiffres
        return self.render(request, 'viale_manager/admin/presences.html', **context)
