"""Comptes visiteurs, sur le parcours de réinitialisation de mot de passe de Django.

Seules changent la sélection des comptes (emails de visiteurs, cf.
:class:`~viale_manager.forms.InscriptionForm`) et la confirmation, qui active
le compte et le lie à une fiche (cf. :class:`~viale_manager.forms.ActivationForm`).
"""
from datetime import date

from constance import config
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse_lazy

from viale_manager.auto_enregistrement import LimiteAtteinte, enregistrer
from viale_manager.forms import ActivationForm, AutoEnregistrementForm, ChangementDatesForm, ConnexionForm, InscriptionForm
from viale_manager.mailing import send_auto_enregistrement, send_changement_dates_demande, send_sejour_annule
from viale_manager.models import Sejours, Visitors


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
        'visitor': visitor, 'aujourdhui': today,
        'a_venir': [s for s in sejours if s.departure_date is None or s.departure_date >= today],
        'passes': [s for s in sejours if s.departure_date is not None and s.departure_date < today],
    })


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


@login_required(login_url=reverse_lazy('compte_connexion'))
def sejour_passe(request, pk):
    """Séjour terminé du visiteur connecté, avec les personnes croisées (prénom et initiale du nom).

    Croisée : un séjour confirmé d'une autre personne partage au moins une nuit
    avec celui-ci (nuit du jour ``d`` : arrivée <= d < départ). Les réservations
    de groupe sont masquées : leurs fiches portent le nom du groupe. Au-delà de
    ``LIMITE_PERSONNES_CROISEES`` personnes, la liste est tronquée et ``autres`` le signale.
    """
    visitor = getattr(request.user, 'visiteur', None)
    if visitor is None:
        raise PermissionDenied
    sejour = get_object_or_404(Sejours, pk=pk, visitor=visitor, departure_date__lt=date.today())
    autres = (
        Sejours.objects.filter(confirmed=True, reservation__groupe=False, arrival_date__lt=sejour.departure_date)
        .filter(Q(departure_date__gt=sejour.arrival_date) | Q(departure_date__isnull=True))
        .exclude(visitor=visitor)
    )
    personnes = [
        f'{prenom} {nom.strip()[:1].upper()}.' if nom.strip() else prenom
        for prenom, nom in Visitors.objects.filter(pk__in=autres.values('visitor'), deleted_at__isnull=True)
        .order_by('prenom', 'nom').values_list('prenom', 'nom')[:LIMITE_PERSONNES_CROISEES + 1]
    ]
    return render(request, 'viale_manager/compte/sejour_passe.html', {
        'sejour': sejour,
        'personnes': personnes[:LIMITE_PERSONNES_CROISEES],
        'autres': len(personnes) > LIMITE_PERSONNES_CROISEES,
    })
