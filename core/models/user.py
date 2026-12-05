from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):

    membre = models.OneToOneField(
        'Membre',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    mfa_obligatoire = models.BooleanField(
        "double authentification obligatoire",
        default=False,
        help_text="À chaque connexion, après le mot de passe : code par email, ou application "
                  "d'authentification / clé d'accès (passkey) si l'utilisateur en a configuré une.",
    )
