from django.db import migrations


def marquer_demandes(apps, schema_editor):
    """Les auto-enregistrements créés avant le champ ``demande`` se reconnaissent à la remarque de l'accueil."""
    Sejours = apps.get_model('viale_manager', 'Sejours')
    Sejours.objects.filter(reservation__remarques_accueil__startswith='Auto-enregistrement de ').update(demande=True)


class Migration(migrations.Migration):

    dependencies = [
        ('viale_manager', '0012_sejour_demande'),
    ]

    operations = [
        migrations.RunPython(marquer_demandes, migrations.RunPython.noop),
    ]
