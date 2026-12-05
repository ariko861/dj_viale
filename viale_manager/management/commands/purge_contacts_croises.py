from datetime import timedelta

from constance import config
from django.core.management.base import BaseCommand
from django.utils import timezone

from viale_manager.models import ContactsCroises


class Command(BaseCommand):
    help = (
        "Efface le texte des messages entre visiteurs plus anciens que "
        "VIALE_CONTACT_CROISES_CONSERVATION_JOURS. La ligne reste : on ne peut "
        "toujours écrire qu'une fois à une personne. À lancer une fois par jour."
    )

    def add_arguments(self, parser):
        parser.add_argument('--dry-run', action='store_true', help="Compte les messages sans les effacer.")

    def handle(self, *args, dry_run=False, **options):
        limite = timezone.now() - timedelta(days=config.VIALE_CONTACT_CROISES_CONSERVATION_JOURS)
        anciens = ContactsCroises.objects.filter(created_at__lt=limite).exclude(message='')
        n = anciens.count() if dry_run else anciens.update(message='')
        verbe = 'seraient effacés' if dry_run else 'effacés'
        self.stdout.write(f'{n} message(s) {verbe}.')
