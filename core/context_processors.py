from django.urls import reverse

# Sites d'admin (espaces de noms d'URL) qui affichent le bandeau des nouveautés.
SITES_NOUVEAUTES = ('admin', 'viale_manager')


def nouveautes(request):
    """``nouveautes_non_lues`` : nouveautés à signaler dans le bandeau de l'admin.

    Calculées seulement si un template s'en sert (``admin/base.html``), pour un membre
    de l'équipe qui a le droit de les lire, sur l'un des ``SITES_NOUVEAUTES``.
    """
    def non_lues():
        from core.models import Nouveaute

        user = getattr(request, 'user', None)
        match = request.resolver_match
        if not (user and user.is_authenticated and user.is_staff and match and match.namespace in SITES_NOUVEAUTES
                and user.has_perm('core.view_nouveaute')):
            return None
        liste = [
            {'titre': n.titre, 'url': reverse(f'{match.namespace}:core_nouveaute_lire', args=[n.pk])}
            for n in Nouveaute.objects.non_lues(user)
        ]
        if not liste:
            return None
        return {'liste': liste, 'url_marquer_lu': reverse(f'{match.namespace}:core_nouveaute_marquer_lu')}

    return {'nouveautes_non_lues': non_lues}


def unfold_allauth(request):
    """Contexte d'Unfold (couleurs, titre…) pour les pages d'allauth (``/auth/``),
    habillées par ``templates/allauth/layouts/base.html``."""
    match = request.resolver_match
    if not (match and match.route.startswith('auth/')):
        return {}
    from django.contrib import admin

    return admin.site.each_context(request)
