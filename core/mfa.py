"""Double authentification (allauth) des utilisateurs ``mfa_obligatoire``.

Second facteur, après le mot de passe :

- une application d'authentification (TOTP) ou une clé d'accès (passkey), si l'utilisateur
  en a configuré une (méthode ``mfa`` d'allauth) ;
- sinon, un code envoyé par email (méthode ``code``, cf. :class:`AccountAdapter`) ;
- sans email ni authentificateur, il doit configurer une application ou une clé.

Une session sans le second facteur attendu (formulaire des visiteurs, session antérieure
au MFA…) est déconnectée et renvoyée à la connexion.
"""
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.contrib.auth.views import redirect_to_login
from django.dispatch import receiver
from django.shortcuts import redirect

from allauth.account.adapter import DefaultAccountAdapter
from allauth.account.decorators import secure_admin_login
from allauth.account.authentication import get_authentication_records
# Interne à allauth, mais seul moyen de consigner un second facteur prouvé hors de ses vues.
from allauth.account.internal.flows.login import record_authentication
from allauth.mfa.models import Authenticator
from allauth.mfa.signals import authenticator_added
from allauth.mfa.utils import is_mfa_enabled
from hijack.signals import hijack_ended

# Pages accessibles à un utilisateur qui n'a pas encore configuré le MFA.
URLS_CONFIGURATION_MFA = {
    'mfa_index',
    'mfa_activate_totp',
    'mfa_add_webauthn',
    'mfa_reauthenticate',
    'account_reauthenticate',
    'account_logout',
    'logout',
}

# Types d'authentificateur dont l'ajout prouve la possession du facteur (code saisi, clé utilisée).
TYPES_PROUVES = {Authenticator.Type.TOTP, Authenticator.Type.WEBAUTHN}


def code_email_possible(user):
    """Le second facteur par email suffit à qui n'a ni application ni clé d'accès."""
    return bool(user.email) and not is_mfa_enabled(user)


def session_avec_second_facteur(request):
    methodes = {r.get('method') for r in get_authentication_records(request, request.user)}
    return 'mfa' in methodes or ('code' in methodes and code_email_possible(request.user))


class MfaObligatoireMiddleware:
    """Impose le MFA aux utilisateurs ``mfa_obligatoire``. À placer après ``HijackUserMiddleware``."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = request.user
        if not settings.MFA_OBLIGATOIRE or not (user.is_authenticated and user.mfa_obligatoire):
            return None
        # L'identité empruntée n'a pas d'historique d'authentification : le superuser
        # qui l'emprunte est, lui, passé par ce middleware.
        if getattr(user, 'is_hijacked', False) or session_avec_second_facteur(request):
            return None
        if is_mfa_enabled(user) or user.email:
            logout(request)
            return redirect_to_login(request.get_full_path())
        if request.resolver_match.url_name in URLS_CONFIGURATION_MFA:
            return None
        messages.warning(
            request,
            "Pour protéger l'application, votre identité doit être confirmée à chaque connexion. "
            "Votre compte n'a pas d'adresse email pour recevoir un code : "
            "choisissez ci-dessous une application d'authentification ou une clé d'accès (passkey).",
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
    if hijacker.mfa_obligatoire:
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

    Après le mot de passe, un utilisateur ``mfa_obligatoire`` sans application ni clé d'accès
    reçoit un code par email.
    """

    def is_open_for_signup(self, request):
        return False

    def is_login_by_code_required(self, login):
        user = login.user
        return (
            settings.MFA_OBLIGATOIRE and user is not None and user.mfa_obligatoire
            and code_email_possible(user) and super().is_login_by_code_required(login)
        )
