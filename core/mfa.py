"""Double authentification (allauth) obligatoire pour l'équipe (``is_staff``).

Second facteur, après le mot de passe :

- une application d'authentification (TOTP) ou une clé d'accès (passkey), si le staff
  en a configuré une (méthode ``mfa`` d'allauth) ;
- sinon, un code envoyé par email s'il a activé cette option (``User.code_email_actif``,
  méthode ``code``, cf. :class:`AccountAdapter` et :func:`code_email`) ;
- sans aucune de ces méthodes, le staff est renvoyé vers leur configuration.

Une session staff sans le second facteur attendu (formulaire des visiteurs, session
antérieure au MFA…) est déconnectée et renvoyée à la connexion.
"""
import secrets
import time
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required
from django.core.mail import send_mail
from django.http import Http404
from django.contrib.auth.views import redirect_to_login
from django.dispatch import receiver
from django.shortcuts import redirect, render

from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.decorators import secure_admin_login
from allauth.account.authentication import get_authentication_records
# Interne à allauth, mais seul moyen de consigner un second facteur prouvé hors de ses vues.
from allauth.account.internal.flows.login import record_authentication
from allauth.mfa.models import Authenticator
from allauth.mfa.signals import authenticator_added
from allauth.mfa.utils import is_mfa_enabled
from hijack.signals import hijack_ended

# Pages accessibles à un staff qui n'a pas encore configuré le MFA.
URLS_CONFIGURATION_MFA = {
    'mfa_index',
    'mfa_activate_totp',
    'mfa_add_webauthn',
    'mfa_code_email',
    'mfa_reauthenticate',
    'account_reauthenticate',
    'account_logout',
    'logout',
}

# Types d'authentificateur dont l'ajout prouve la possession du facteur (code saisi, clé utilisée).
TYPES_PROUVES = {Authenticator.Type.TOTP, Authenticator.Type.WEBAUTHN}


def code_email_utilise(user):
    """Le code par email sert de second facteur s'il est activé et qu'aucune
    application ni clé d'accès ne l'est."""
    return user.code_email_actif and bool(user.email) and not is_mfa_enabled(user)


def session_avec_second_facteur(request):
    methodes = {r.get('method') for r in get_authentication_records(request, request.user)}
    return 'mfa' in methodes or ('code' in methodes and code_email_utilise(request.user))


class MfaStaffMiddleware:
    """Impose le MFA aux utilisateurs ``is_staff``. À placer après ``HijackUserMiddleware``."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if not settings.MFA_STAFF_OBLIGATOIRE or not (user.is_authenticated and user.is_staff):
            return None
        # L'identité empruntée n'a pas d'historique d'authentification : le superuser
        # qui l'emprunte est, lui, passé par ce middleware.
        if getattr(user, 'is_hijacked', False) or session_avec_second_facteur(request):
            return None
        if is_mfa_enabled(user) or code_email_utilise(user):
            logout(request)
            return redirect_to_login(request.get_full_path())
        if request.resolver_match.url_name in URLS_CONFIGURATION_MFA:
            return None
        messages.warning(
            request,
            "Pour protéger l'application, l'équipe confirme son identité à chaque connexion, "
            "après le mot de passe : choisissez ci-dessous au moins une méthode.",
        )
        return redirect('mfa_index')


@receiver(authenticator_added)
def consigner_mfa_a_l_activation(sender, request, user, authenticator, **kwargs):
    """Activer un TOTP ou une clé d'accès prouve le facteur : la session reste ouverte."""
    if authenticator.type in TYPES_PROUVES:
        record_authentication(request, user, 'mfa', id=authenticator.pk, type=authenticator.type)


@receiver(hijack_ended)
def consigner_mfa_au_retour_de_hijack(sender, hijacker, request, **kwargs):
    """``login()`` vide la session en rendant l'identité : on rétablit le MFA du superuser,
    qui y était passé pour lancer le hijack."""
    if hijacker.is_staff:
        record_authentication(request, hijacker, 'mfa', hijack=True)


def connexion_admin(login_view):
    """Remplace la connexion d'un site d'admin par celle d'allauth (``secure_admin_login``).

    Un utilisateur connecté hors équipe (visiteur) est déconnecté pour se connecter
    avec un compte de l'équipe, au lieu du 403 d'allauth.
    """
    view = secure_admin_login(login_view)

    @wraps(login_view)
    def wrapper(request, *args, **kwargs):
        user = request.user
        if user.is_authenticated and not (user.is_active and user.is_staff):
            logout(request)
            messages.info(request, "Connectez-vous avec un compte de l'équipe.")
        return view(request, *args, **kwargs)

    return wrapper


class AccountAdapter(DefaultAccountAdapter):
    """Pas d'inscription via allauth : les comptes sont créés dans l'admin
    (ou par le formulaire des visiteurs de viale_manager).

    Après le mot de passe, un staff qui a choisi le code par email (sans application ni
    clé d'accès active) le reçoit.
    """

    def is_open_for_signup(self, request):
        return False

    def is_login_by_code_required(self, login):
        user = login.user
        return (
            settings.MFA_STAFF_OBLIGATOIRE and user is not None and user.is_staff
            and code_email_utilise(user) and super().is_login_by_code_required(login)
        )


SESSION_CODE_EMAIL = 'core.mfa.code_email'
CODE_EMAIL_DUREE = 10 * 60
CODE_EMAIL_ESSAIS = 3


@login_required
def code_email(request):
    """Active (après confirmation d'un code envoyé à l'adresse du compte) ou désactive
    le code de connexion par email."""
    user = request.user
    if not user.is_staff or not user.email:
        raise Http404
    action = request.POST.get('action')
    if request.method == 'POST' and action == 'desactiver':
        user.code_email_actif = False
        user.save(update_fields=['code_email_actif'])
        messages.success(request, 'Code par email désactivé.')
        return redirect('mfa_index')

    attente = request.session.get(SESSION_CODE_EMAIL)
    erreur = None
    if request.method == 'POST' and action == 'envoyer':
        code = f'{secrets.randbelow(10 ** 6):06d}'
        request.session[SESSION_CODE_EMAIL] = attente = {'code': code, 'at': time.time(), 'essais': 0}
        send_mail(
            '[ASBL la Viale] Activation du code par email',
            f"Bonjour,\n\nVotre code pour activer la connexion par email est :\n\n{code}\n\n"
            f"Il expire dans 10 minutes. Ignorez cet email si vous n'avez rien demandé.\n",
            None,
            [user.email],
        )
    elif request.method == 'POST' and action == 'confirmer' and attente:
        if time.time() - attente['at'] > CODE_EMAIL_DUREE or attente['essais'] >= CODE_EMAIL_ESSAIS:
            request.session.pop(SESSION_CODE_EMAIL)
            attente = None
            erreur = 'Code expiré : demandez-en un nouveau.'
        elif secrets.compare_digest(request.POST.get('code', '').strip(), attente['code']):
            request.session.pop(SESSION_CODE_EMAIL)
            user.code_email_actif = True
            user.save(update_fields=['code_email_actif'])
            # Le code reçu prouve l'accès à la boîte mail : la session reste ouverte.
            record_authentication(request, user, 'code', email=user.email)
            messages.success(request, 'Code par email activé.')
            return redirect('mfa_index')
        else:
            attente['essais'] += 1
            request.session.modified = True
            erreur = 'Code incorrect.'
    return render(request, 'mfa/code_email.html', {'attente': attente, 'erreur': erreur})

