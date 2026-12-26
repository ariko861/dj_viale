from datetime import date

from django.db import migrations
from django.db.models import Min

# Début de la période dont les visiteurs confirmés acceptent d'être contactés.
DEBUT_ACCEPTE_CONTACT = date(2026, 12, 1)


def confirmer_premieres_personnes(apps, schema_editor):
    """La première personne de chaque réservation individuelle (son séjour le plus ancien) est confirmée."""
    Sejours = apps.get_model('viale_manager', 'Sejours')
    Visitors = apps.get_model('viale_manager', 'Visitors')
    premiers = (Sejours.objects.filter(reservation__groupe=False)
                .values('reservation').annotate(premier=Min('id')).values('premier'))
    Visitors.objects.filter(sejours__id__in=premiers).update(confirmed=True)


def activer_accepte_contact(apps, schema_editor):
    """Les visiteurs confirmés ayant un séjour depuis ``DEBUT_ACCEPTE_CONTACT`` acceptent d'être contactés.

    Ceux qui ont un compte gardent le choix qu'ils y ont fait ; les fiches supprimées ne sont pas touchées.
    """
    Visitors = apps.get_model('viale_manager', 'Visitors')
    Visitors.objects.filter(
        confirmed=True, user__isnull=True, deleted_at__isnull=True,
        sejours__arrival_date__gte=DEBUT_ACCEPTE_CONTACT,
    ).update(accepte_contact=True)


class Migration(migrations.Migration):

    dependencies = [
        ('viale_manager', '0017_visitor_accepte_contact'),
    ]

    operations = [
        # Pas de retour arrière : les valeurs d'avant ne sont pas conservées.
        migrations.RunPython(confirmer_premieres_personnes, migrations.RunPython.noop),
        migrations.RunPython(activer_accepte_contact, migrations.RunPython.noop),
    ]
