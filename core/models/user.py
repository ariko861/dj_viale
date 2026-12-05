from django.contrib.auth.models import AbstractUser
from django.db import models


class User(AbstractUser):

    membre = models.OneToOneField(
        'Membre',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
    )
    code_email_actif = models.BooleanField(
        "code de connexion par email",
        default=False,
        help_text="Second facteur à la connexion (équipe) : un code envoyé à l'adresse email, "
                  "si aucune application ni clé d'accès n'est active.",
    )
