"""Auto-enregistrement : un visiteur avec un compte enregistre lui-même son séjour."""
import uuid
from datetime import timedelta

from constance import config
from django.db import connection, transaction
from django.db.models import Q
from django.utils import timezone

from viale_manager.models import Reservations, Sejours

# Clé du verrou PostgreSQL qui sérialise les auto-enregistrements : deux demandes
# simultanées ne peuvent pas dépasser ensemble la limite de présents.
VERROU_AUTO_ENREGISTREMENT = 7_461_001


class LimiteAtteinte(Exception):
    """La limite de présents serait dépassée ; ``args[0]`` est la première nuit complète."""


def pic_de_presence(arrivee, depart):
    """Plus grand nombre de séjours présents une même nuit entre ``arrivee`` et ``depart``.

    Nuit du jour ``d`` : arrivée <= d < départ. Tous les séjours comptent,
    confirmés ou non : ce sont des personnes présentes.

    :return: ``(maximum, nuit)`` où ``nuit`` est la première nuit qui atteint ce maximum.
    """
    sejours = list(
        Sejours.objects.filter(arrival_date__lt=depart)
        .filter(Q(departure_date__gt=arrivee) | Q(departure_date__isnull=True))
        .values_list('arrival_date', 'departure_date')
    )
    maximum, nuit_max = 0, arrivee
    nuit = arrivee
    while nuit < depart:
        presents = sum(1 for a, d in sejours if a <= nuit and (d is None or d > nuit))
        if presents > maximum:
            maximum, nuit_max = presents, nuit
        nuit += timedelta(days=1)
    return maximum, nuit_max


def enregistrer(visitor, arrivee, depart, profile, remarques):
    """Crée la réservation et le séjour de ``visitor``, sous la limite de présents.

    Le séjour est confirmé d'office, sauf si ``VIALE_AUTO_ENREGISTREMENT_VALIDATION``
    demande la validation de l'accueil.

    :raises LimiteAtteinte: si une nuit de la période compte déjà la limite de présents.
    :return: le séjour créé.
    """
    with transaction.atomic():
        with connection.cursor() as cursor:
            cursor.execute('SELECT pg_advisory_xact_lock(%s)', [VERROU_AUTO_ENREGISTREMENT])
        maximum, nuit = pic_de_presence(arrivee, depart)
        if maximum + 1 > config.VIALE_AUTO_ENREGISTREMENT_MAX_PRESENTS:
            raise LimiteAtteinte(nuit)
        reservation = Reservations.objects.create(
            link_token=uuid.uuid4(), authorize_edition=False, link_sent=False,
            max_days_change=0, max_visitors=1, all_mails_required=False, groupe=False,
            # Sans email sur la fiche, celui du compte reçoit la confirmation.
            contact_email=visitor.email or visitor.user.email or None, contact_phone=visitor.phone,
            remarques_visiteur=remarques or None,
            remarques_accueil=f'Auto-enregistrement de {visitor.prenom} {visitor.nom}',
            confirmed_at=timezone.now(),
        )
        # Seule personne de la réservation, donc son contact : la fiche est confirmée.
        if not visitor.confirmed:
            visitor.confirmed = True
            visitor.save(update_fields=['confirmed', 'updated_at'])
        return Sejours.objects.create(
            reservation=reservation, visitor=visitor, arrival_date=arrivee, departure_date=depart,
            price=profile.price, confirmed=not config.VIALE_AUTO_ENREGISTREMENT_VALIDATION,
            remove_from_stats=False, demande=True,
        )
