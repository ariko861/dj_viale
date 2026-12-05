import nh3
from django.conf import settings
from django.db import models
from django.utils import timezone

# Balises produites par l'éditeur (Trix), images comprises.
BALISES_AUTORISEES = {
    'div', 'p', 'br', 'span', 'strong', 'b', 'em', 'i', 'u', 'del', 's', 'strike',
    'h1', 'h2', 'h3', 'h4', 'ul', 'ol', 'li', 'blockquote', 'pre', 'code',
    'a', 'figure', 'figcaption', 'img',
}
ATTRIBUTS_AUTORISES = {
    'a': {'href', 'title'},
    'img': {'src', 'alt', 'width', 'height'},
    # Les attributs data-trix-* permettent à l'éditeur de retrouver les images à la modification.
    'figure': {'class', 'data-trix-attachment', 'data-trix-content-type', 'data-trix-attributes'},
    'figcaption': {'class'},
}


def nettoyer_html(html):
    """Ne garde du HTML que les balises et attributs de l'éditeur, sans script ni lien ``javascript:``."""
    return nh3.clean(
        html,
        tags=BALISES_AUTORISEES,
        attributes=ATTRIBUTS_AUTORISES,
        url_schemes={'http', 'https', 'mailto'},
        link_rel='noopener noreferrer',
    )


class NouveautesQuerySet(models.QuerySet):

    def publiees(self):
        return self.filter(publiee=True)

    def non_lues(self, user):
        """Nouveautés publiées depuis la création du compte de ``user`` et qu'il n'a pas lues."""
        return self.publiees().filter(publiee_le__gte=user.date_joined).exclude(lue_par=user)


class Nouveaute(models.Model):

    objects = NouveautesQuerySet.as_manager()

    titre = models.CharField(max_length=200)
    contenu = models.TextField(blank=True)
    publiee = models.BooleanField(
        'publiée',
        default=False,
        help_text="Tant que la case n'est pas cochée, la nouveauté reste un brouillon invisible des lecteurs.",
    )
    publiee_le = models.DateTimeField('publiée le', null=True, blank=True, editable=False)
    auteur = models.ForeignKey(
        settings.AUTH_USER_MODEL, models.SET_NULL, null=True, blank=True, editable=False, related_name='+',
    )
    cree_le = models.DateTimeField('créée le', auto_now_add=True)
    lue_par = models.ManyToManyField(
        settings.AUTH_USER_MODEL, blank=True, editable=False, related_name='nouveautes_lues',
    )

    class Meta:
        verbose_name = 'nouveauté'
        ordering = ['-publiee_le', '-cree_le']

    def save(self, *args, **kwargs):
        self.contenu = nettoyer_html(self.contenu)
        if self.publiee and self.publiee_le is None:
            self.publiee_le = timezone.now()
        super().save(*args, **kwargs)

    def __str__(self):
        return self.titre
