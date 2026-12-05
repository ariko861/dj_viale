from django.db import models


class ContactsCroises(models.Model):
    """Message envoyé, via l'application, par un visiteur à une personne croisée pendant un séjour.

    L'expéditeur ne voit pas l'adresse du destinataire ; il ne peut lui écrire qu'une fois.
    Le texte est vidé après ``VIALE_CONTACT_CROISES_CONSERVATION_JOURS`` (commande
    ``purge_contacts_croises``) ; la ligne reste, pour garder la règle.
    """

    id = models.BigAutoField(primary_key=True)
    expediteur = models.ForeignKey('Visitors', models.CASCADE, related_name='contacts_envoyes', verbose_name='expéditeur')
    destinataire = models.ForeignKey('Visitors', models.CASCADE, related_name='contacts_recus')
    sejour = models.ForeignKey('Sejours', models.SET_NULL, null=True, blank=True, related_name='+',
                               verbose_name='séjour', help_text="Séjour de l'expéditeur pendant lequel ils se sont croisés.")
    message = models.TextField()
    created_at = models.DateTimeField(auto_now_add=True, verbose_name='envoyé le')

    def __str__(self):
        return f'{self.expediteur} → {self.destinataire}'

    class Meta:
        db_table = '"viale_manager"."contacts_croises"'
        verbose_name = 'contact entre visiteurs'
        verbose_name_plural = 'contacts entre visiteurs'
        constraints = [
            models.UniqueConstraint(fields=['expediteur', 'destinataire'], name='contact_croise_unique'),
        ]
