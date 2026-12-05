import math
from datetime import timedelta

from django.contrib import messages
from django.contrib.auth.mixins import PermissionRequiredMixin
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils.dateformat import format as date_format
from django.utils.http import url_has_allowed_host_and_scheme
from django.views import View

from viale_manager.models import Rooms, Sejours

# Largeur minimale de la frise, pour un séjour sans départ ni occupant daté.
FRISE_MIN_JOURS = 14
# Au-delà, repères mensuels plutôt qu'hebdomadaires ; jamais plus de REPERES_MAX repères.
REPERES_HEBDO_MAX_JOURS = 70
REPERES_MAX = 10
# Pas de repère à moins de cet écart (en %) de la fin, dont le libellé est affiché à droite.
REPERES_MARGE_FIN = 6


def occupants_croises(sejour):
    """Séjours placés en chambre qui partagent au moins une nuit avec ``sejour``.

    Un départ le jour d'une arrivée ne compte pas : la nuit n'est pas partagée.
    """
    qs = (
        Sejours.objects.filter(room__isnull=False)
        .exclude(pk=sejour.pk)
        .filter(Q(departure_date__gt=sejour.arrival_date) | Q(departure_date__isnull=True))
        .select_related('visitor', 'reservation')
        .order_by('arrival_date')
    )
    if sejour.departure_date:
        qs = qs.filter(arrival_date__lt=sejour.departure_date)
    return qs


def libelle(occupant, sejour):
    """Présence de ``occupant`` vue depuis ``sejour`` : « Tout le séjour », « 12/03 → fin de séjour »…"""
    arrive_avant = occupant.arrival_date <= sejour.arrival_date
    part_apres = occupant.departure_date is None or (
        sejour.departure_date is not None and occupant.departure_date >= sejour.departure_date
    )
    debut = 'Début de séjour' if arrive_avant else occupant.arrival_date.strftime('%d/%m')
    fin = 'fin de séjour' if part_apres else occupant.departure_date.strftime('%d/%m')
    if arrive_avant and part_apres:
        return 'Tout le séjour'
    return f'{debut} → {fin}'


def periodes_completes(occupants, lits, debut, fin):
    """Périodes ``(du, au)`` où les ``occupants`` remplissent les ``lits`` entre ``debut`` et ``fin``.

    ``au`` est le jour où un lit se libère ; ``fin`` à ``None`` signifie sans limite.
    """
    bornes = {debut}
    for o in occupants:
        for jour in (o.arrival_date, o.departure_date):
            if jour and jour > debut and (fin is None or jour < fin):
                bornes.add(jour)
    bornes = sorted(bornes)
    periodes = []
    for i, jour in enumerate(bornes):
        presents = sum(
            1 for o in occupants
            if o.arrival_date <= jour and (o.departure_date is None or o.departure_date > jour)
        )
        if presents < lits:
            continue
        suivant = bornes[i + 1] if i + 1 < len(bornes) else fin
        if periodes and periodes[-1][1] == jour:
            periodes[-1] = (periodes[-1][0], suivant)
        else:
            periodes.append((jour, suivant))
    return periodes


def _pourcent(jour, debut, total):
    return round(100 * (jour - debut).days / total, 2)


def _mois_suivant(jour):
    return (jour.replace(day=1) + timedelta(days=32)).replace(day=1)


def reperes_frise(debut, fin):
    """Repères de dates de la frise : chaque semaine sur une courte période, sinon au 1er du mois.

    Les mois sont espacés pour ne pas dépasser ``REPERES_MAX`` repères.
    """
    total = (fin - debut).days
    if total <= REPERES_HEBDO_MAX_JOURS:
        jours = [debut + timedelta(days=j) for j in range(0, total, 7)]
        fmt = 'd/m'
    else:
        mois = []
        jour = debut if debut.day == 1 else _mois_suivant(debut)
        while jour < fin:
            mois.append(jour)
            jour = _mois_suivant(jour)
        pas = max(1, math.ceil(len(mois) / REPERES_MAX))
        jours = mois[::pas]
        fmt = 'N Y'
    return [
        {'jour': j, 'gauche': _pourcent(j, debut, total), 'libelle': date_format(j, fmt)}
        for j in jours
        if _pourcent(j, debut, total) < 100 - REPERES_MARGE_FIN
    ]


def _url_retour(request):
    url = request.POST.get('next') or request.GET.get('next')
    if url and url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
        return url
    return reverse('viale_manager:viale_manager_sejours_changelist')


class PlacementView(PermissionRequiredMixin, View):
    """Choix de la chambre d'un séjour, avec les autres occupants de chaque chambre sur la période."""

    admin_site = None
    permission_required = 'viale_manager.change_sejours'
    raise_exception = True

    def get(self, request, pk):
        sejour = get_object_or_404(Sejours.objects.select_related('visitor', 'room'), pk=pk)
        occupants = list(occupants_croises(sejour))

        # Fenêtre de la frise : le séjour, ou jusqu'au dernier départ connu s'il n'a pas de fin.
        debut = sejour.arrival_date
        fin = sejour.departure_date or max(
            [o.departure_date for o in occupants if o.departure_date]
            + [o.arrival_date + timedelta(days=1) for o in occupants]
            + [debut + timedelta(days=FRISE_MIN_JOURS)]
        )
        total = (fin - debut).days

        par_chambre = {}
        for o in occupants:
            par_chambre.setdefault(o.room_id, []).append(o)

        maisons = {}
        for room in Rooms.objects.select_related('house').order_by('house__name', 'name'):
            liste = par_chambre.get(room.id, [])
            for o in liste:
                o_debut = max(o.arrival_date, debut)
                o_fin = min(o.departure_date or fin, fin)
                o.gauche = _pourcent(o_debut, debut, total)
                o.largeur = max(_pourcent(o_fin, debut, total) - o.gauche, 1)
            nom_maison = room.house.name if room.house else 'Sans maison'
            maisons.setdefault(nom_maison, []).append({
                'room': room,
                'occupants': [{'sejour': o, 'libelle': libelle(o, sejour)} for o in liste],
                'complet': periodes_completes(liste, room.beds, sejour.arrival_date, sejour.departure_date),
                'actuelle': room.id == sejour.room_id,
            })

        reperes = reperes_frise(debut, fin)
        context = {
            **self.admin_site.each_context(request),
            'title': f'Placer {sejour.visitor}',
            'sejour': sejour,
            'maisons': [{'nom': nom, 'chambres': chambres} for nom, chambres in maisons.items()],
            'fin_frise': fin,
            'frise_longue': total > REPERES_HEBDO_MAX_JOURS,
            'reperes': reperes,
            'next': _url_retour(request),
        }
        return render(request, 'viale_manager/admin/placement.html', context)

    def post(self, request, pk):
        sejour = get_object_or_404(Sejours.objects.select_related('visitor', 'room'), pk=pk)
        if 'retirer' in request.POST:
            if sejour.room:
                ancienne, sejour.room = sejour.room, None
                sejour.save(update_fields=['room', 'updated_at'])
                messages.warning(request, f'Séjour de {sejour.visitor} retiré de la chambre {ancienne}.')
            return redirect(_url_retour(request))
        room = get_object_or_404(Rooms, pk=request.POST.get('room'))
        sejour.room = room
        sejour.save(update_fields=['room', 'updated_at'])
        messages.success(request, f'Séjour de {sejour.visitor} placé en chambre {room}.')
        return redirect(_url_retour(request))
