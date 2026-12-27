"""Comptes visiteurs, sur le parcours de réinitialisation de mot de passe de Django.

Seules changent la sélection des comptes (emails de visiteurs, cf.
:class:`~viale_manager.forms.InscriptionForm`) et la confirmation, qui active
le compte et le lie à une fiche (cf. :class:`~viale_manager.forms.ActivationForm`).
"""
import logging
from datetime import date, timedelta

from constance import config
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy

from viale_manager.auto_enregistrement import LimiteAtteinte, enregistrer
from viale_manager.forms import ActivationForm, AutoEnregistrementForm, ChangementDatesForm, ConnexionForm, InscriptionForm
from viale_manager.mailing import (
    email_de, send_auto_enregistrement, send_changement_dates_demande, send_contact_croise, send_sejour_annule,
)
from viale_manager.models import ContactsCroises, Sejours, Visitors

logger = logging.getLogger(__name__)


class InscriptionView(auth_views.PasswordResetView):
    form_class = InscriptionForm
    template_name = 'viale_manager/compte/inscription.html'
    subject_template_name = 'viale_manager/mail/compte_lien_sujet.txt'
    email_template_name = 'viale_manager/mail/compte_lien.txt'
    html_email_template_name = 'viale_manager/mail/compte_lien.html'
    success_url = reverse_lazy('compte_inscription_envoyee')


class InscriptionEnvoyeeView(auth_views.PasswordResetDoneView):
    template_name = 'viale_manager/compte/inscription_envoyee.html'


class ActivationView(auth_views.PasswordResetConfirmView):
    form_class = ActivationForm
    template_name = 'viale_manager/compte/activer.html'
    post_reset_login = True
    post_reset_login_backend = 'django.contrib.auth.backends.ModelBackend'
    success_url = reverse_lazy('compte')


class ConnexionView(auth_views.LoginView):
    template_name = 'viale_manager/compte/connexion.html'
    authentication_form = ConnexionForm
    next_page = reverse_lazy('compte')


@login_required(login_url=reverse_lazy('compte_connexion'))
def mon_compte(request):
    visitor = getattr(request.user, 'visiteur', None)
    sejours = (
        Sejours.objects.filter(visitor=visitor).order_by('-arrival_date')
        if visitor else Sejours.objects.none()
    )
    today = date.today()
    return render(request, 'viale_manager/compte/mon_compte.html', {
        'visitor': visitor, 'aujourdhui': today, 'contact_croises': config.VIALE_CONTACT_CROISES,
        'a_venir': [s for s in sejours if s.departure_date is None or s.departure_date >= today],
        'passes': [s for s in sejours if s.departure_date is not None and s.departure_date < today],
    })


@login_required(login_url=reverse_lazy('compte_connexion'))
def accepte_contact(request):
    """Le visiteur accepte ou refuse d'être contacté par les personnes croisées pendant ses séjours."""
    visitor = getattr(request.user, 'visiteur', None)
    if visitor is None:
        raise PermissionDenied
    if not config.VIALE_CONTACT_CROISES:
        raise Http404
    if request.method == 'POST':
        visitor.accepte_contact = request.POST.get('accepte_contact') == 'on'
        visitor.save(update_fields=['accepte_contact', 'updated_at'])
        messages.success(request, 'Préférence enregistrée.')
    return redirect('compte')


@login_required(login_url=reverse_lazy('compte_connexion'))
def reserver(request):
    """Séjour que le visiteur connecté enregistre pour lui-même (fiche cochée « auto-enregistrement »)."""
    visitor = getattr(request.user, 'visiteur', None)
    if visitor is None or not visitor.auto_enregistrement:
        raise PermissionDenied
    ouvert = config.VIALE_AUTO_ENREGISTREMENT_MAX_PRESENTS > 0
    form = AutoEnregistrementForm(request.POST or None, visitor=visitor)
    if request.method == 'POST' and ouvert and form.is_valid():
        data = form.cleaned_data
        try:
            sejour = enregistrer(visitor, data['arrival_date'], data['departure_date'], data['profile'], data['remarques'])
        except LimiteAtteinte as complet:
            form.add_error(None, f"La Viale est complète la nuit du {complet.args[0]:%d/%m/%Y} : "
                                 "choisissez d'autres dates ou contactez l'accueil.")
        else:
            send_auto_enregistrement(request, sejour)
            if sejour.confirmed:
                messages.success(request, 'Séjour enregistré : vous recevez une confirmation par email.')
            else:
                messages.success(request, "Demande de séjour envoyée : l'accueil doit encore la valider.")
            return redirect('compte')
    return render(request, 'viale_manager/compte/reserver.html', {
        'visitor': visitor, 'form': form, 'ouvert': ouvert,
        'validation': config.VIALE_AUTO_ENREGISTREMENT_VALIDATION,
    })


def _sejour_a_venir(request, pk):
    """Séjour pas encore commencé du visiteur connecté, sinon 403 (pas de fiche) ou 404."""
    visitor = getattr(request.user, 'visiteur', None)
    if visitor is None:
        raise PermissionDenied
    return get_object_or_404(Sejours.objects.select_related('visitor__user', 'room'),
                             pk=pk, visitor=visitor, arrival_date__gt=date.today())


@login_required(login_url=reverse_lazy('compte_connexion'))
def annuler(request, pk):
    """Le visiteur annule un séjour pas encore commencé : il est supprimé aussitôt.

    Un message pour l'accueil est obligatoire. La réservation part avec le
    séjour si elle n'en contient pas d'autre.
    """
    sejour = _sejour_a_venir(request, pk)
    message = request.POST.get('message', '').strip()
    if request.method == 'POST' and message:
        reservation = sejour.reservation
        sejour.delete()
        if not Sejours.objects.filter(reservation=reservation).exists():
            reservation.delete()
        send_sejour_annule(sejour, message)
        messages.success(request, "Séjour annulé : l'accueil est prévenu et vous recevez une confirmation par email.")
        return redirect('compte')
    return render(request, 'viale_manager/compte/annuler.html', {
        'sejour': sejour, 'erreur': request.method == 'POST',
    })


@login_required(login_url=reverse_lazy('compte_connexion'))
def changer_dates(request, pk):
    """Demande de changement de dates d'un séjour pas encore commencé, à valider par l'accueil.

    Une nouvelle demande remplace celle encore en attente.
    """
    sejour = _sejour_a_venir(request, pk)
    form = ChangementDatesForm(request.POST or None, sejour=sejour)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        sejour.arrivee_demandee = data['arrival_date']
        sejour.depart_demande = data['departure_date']
        sejour.motif_changement = data['motif'] or None
        sejour.save(update_fields=['arrivee_demandee', 'depart_demande', 'motif_changement', 'updated_at'])
        send_changement_dates_demande(request, sejour)
        messages.success(request, "Demande de changement de dates envoyée : l'accueil doit encore la valider.")
        return redirect('compte')
    return render(request, 'viale_manager/compte/changer_dates.html', {'sejour': sejour, 'form': form})


LIMITE_PERSONNES_CROISEES = 200


def _sejour_passe(request, pk):
    """Séjour terminé du visiteur connecté, sinon 403 (pas de fiche) ou 404."""
    visitor = getattr(request.user, 'visiteur', None)
    if visitor is None:
        raise PermissionDenied
    return get_object_or_404(Sejours.objects.select_related('visitor__user'),
                             pk=pk, visitor=visitor, departure_date__lt=date.today())


def _personnes_croisees(sejour):
    """Visiteurs croisés pendant ``sejour``, triés par prénom puis nom.

    Croisée : un séjour confirmé d'une autre personne partage au moins une nuit
    avec celui-ci (nuit du jour ``d`` : arrivée <= d < départ). Les réservations
    de groupe sont masquées : leurs fiches portent le nom du groupe.
    """
    autres = (
        Sejours.objects.filter(confirmed=True, reservation__groupe=False, arrival_date__lt=sejour.departure_date)
        .filter(Q(departure_date__gt=sejour.arrival_date) | Q(departure_date__isnull=True))
        .exclude(visitor=sejour.visitor)
    )
    return (Visitors.objects.filter(pk__in=autres.values('visitor'), deleted_at__isnull=True)
            .select_related('user').order_by('prenom', 'nom'))


def _nom_court(visitor):
    """Prénom et initiale du nom, seul nom montré aux autres visiteurs."""
    nom = visitor.nom.strip()
    return f'{visitor.prenom} {nom[:1].upper()}.' if nom else visitor.prenom


def _contactable(visitor):
    """Personne croisée à qui l'on peut écrire : elle l'accepte, est joignable par email et majeure.

    Sans date de naissance, elle peut être mineure : on ne la contacte pas.
    """
    naissance = visitor.date_de_naissance
    if not visitor.accepte_contact or not email_de(visitor) or naissance is None:
        return False
    today = date.today()
    return today.year - naissance.year - ((today.month, today.day) < (naissance.month, naissance.day)) >= 18


@login_required(login_url=reverse_lazy('compte_connexion'))
def sejour_passe(request, pk):
    """Séjour terminé du visiteur connecté, avec les personnes croisées (prénom et initiale du nom).

    Au-delà de ``LIMITE_PERSONNES_CROISEES`` personnes, la liste est tronquée et
    ``autres`` le signale. Avec ``VIALE_CONTACT_CROISES``, chaque personne joignable
    par email, majeure et qui l'accepte peut recevoir un message, une seule fois.
    """
    sejour = _sejour_passe(request, pk)
    croisees = list(_personnes_croisees(sejour)[:LIMITE_PERSONNES_CROISEES + 1])
    contact = config.VIALE_CONTACT_CROISES
    contactees = set(
        ContactsCroises.objects.filter(expediteur=sejour.visitor).values_list('destinataire', flat=True)
    ) if contact else set()
    personnes = [
        {'id': v.id, 'nom': _nom_court(v),
         'contactable': contact and _contactable(v), 'contactee': v.id in contactees}
        for v in croisees[:LIMITE_PERSONNES_CROISEES]
    ]
    return render(request, 'viale_manager/compte/sejour_passe.html', {
        'sejour': sejour,
        'personnes': personnes,
        'autres': len(croisees) > LIMITE_PERSONNES_CROISEES,
    })


@login_required(login_url=reverse_lazy('compte_connexion'))
def contacter(request, pk, visitor_pk):
    """Le visiteur écrit à une personne croisée pendant ``pk`` : l'email part avec lui en reply-to.

    Activé par ``VIALE_CONTACT_CROISES``. Destinataire majeur qui l'accepte, une seule fois ; le
    contact n'est enregistré que si l'email est parti.
    """
    if not config.VIALE_CONTACT_CROISES:
        raise Http404
    sejour = _sejour_passe(request, pk)
    destinataire = get_object_or_404(_personnes_croisees(sejour), pk=visitor_pk)
    if not _contactable(destinataire):
        raise Http404
    nom = _nom_court(destinataire)
    if ContactsCroises.objects.filter(expediteur=sejour.visitor, destinataire=destinataire).exists():
        messages.info(request, f'Vous avez déjà écrit à {nom}.')
        return redirect('compte_sejour', pk=sejour.pk)
    message = request.POST.get('message', '').strip()
    erreur = None
    if request.method == 'POST':
        if not message:
            erreur = 'Écrivez un message.'
        else:
            contact = ContactsCroises(expediteur=sejour.visitor, destinataire=destinataire,
                                      sejour=sejour, message=message)
            try:
                with transaction.atomic():
                    contact.save()
                    send_contact_croise(contact, _nom_court(sejour.visitor))
            except IntegrityError:
                messages.info(request, f'Vous avez déjà écrit à {nom}.')
                return redirect('compte_sejour', pk=sejour.pk)
            except Exception:
                logger.exception("Échec de l'envoi d'un message entre visiteurs")
                erreur = "Le message n'a pas pu être envoyé : réessayez plus tard."
            else:
                messages.success(request, f'Message envoyé à {nom}.')
                return redirect('compte_sejour', pk=sejour.pk)
    return render(request, 'viale_manager/compte/contacter.html', {
        'sejour': sejour, 'nom': nom, 'message': message, 'erreur': erreur,
        'conservation': config.VIALE_CONTACT_CROISES_CONSERVATION_JOURS,
    })


@login_required(login_url=reverse_lazy('compte_connexion'))
def contacter_apercu(request):
    """Test de l'email entre visiteurs, pour un superuser : il se l'envoie à lui-même.

    Même formulaire et même email que :func:`contacter`, avec un visiteur et un séjour fictifs.
    Rien n'est enregistré : le test peut être refait, même si ``VIALE_CONTACT_CROISES`` est désactivé.
    """
    user = request.user
    if not user.is_superuser:
        raise Http404
    moi = Visitors(prenom=user.first_name or user.username, nom=user.last_name, email=user.email)
    message = request.POST.get('message', '').strip()
    erreur = None
    if not user.email:
        erreur = "Votre compte n'a pas d'adresse email."
    elif request.method == 'POST':
        if not message:
            erreur = 'Écrivez un message.'
        else:
            depart = date.today() - timedelta(days=30)
            sejour = Sejours(visitor=moi, arrival_date=depart - timedelta(days=5), departure_date=depart)
            try:
                send_contact_croise(
                    ContactsCroises(expediteur=moi, destinataire=moi, sejour=sejour, message=message), _nom_court(moi))
            except Exception:
                logger.exception("Échec de l'envoi du test de message entre visiteurs")
                erreur = "Le message n'a pas pu être envoyé : réessayez plus tard."
            else:
                messages.success(request, f'Email de test envoyé à {user.email}.')
                return redirect('compte_contacter_apercu')
    return render(request, 'viale_manager/compte/contacter.html', {
        'apercu': True, 'nom': _nom_court(moi), 'message': message, 'erreur': erreur,
        'conservation': config.VIALE_CONTACT_CROISES_CONSERVATION_JOURS,
    })
