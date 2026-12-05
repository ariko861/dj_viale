import io
from unittest import mock

from django.test import RequestFactory, TestCase, override_settings

from core.models import User


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class GroupAdminTests(TestCase):

    def test_bouton_ajouter_un_groupe(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.assertContains(self.client.get('/admin/auth/group/'), 'href="/admin/auth/group/add/"')


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class UserAdminTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser(username='admin', password='x')
        self.client.force_login(self.admin)

    def test_creation_hache_le_mot_de_passe(self):
        self.client.post('/admin/core/user/add/', {
            'username': 'nouveau', 'password1': 'Un-mot-de-passe-solide', 'password2': 'Un-mot-de-passe-solide',
            'usable_password': 'true',
        })
        user = User.objects.get(username='nouveau')
        self.assertTrue(user.check_password('Un-mot-de-passe-solide'))

    def test_modification_sans_champ_mot_de_passe_editable(self):
        resp = self.client.get(f'/admin/core/user/{self.admin.pk}/change/')
        self.assertNotContains(resp, 'name="password"')
        self.assertContains(resp, 'name="membre"')
        self.assertContains(resp, 'href="../password/"')


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class HijackTests(TestCase):

    def setUp(self):
        from viale_manager.models import Visitors

        self.visiteur = User.objects.create_user(username='jean@example.com')
        Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=False, user=self.visiteur)

    def test_superuser_se_fait_passer_pour_un_visiteur(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.assertContains(self.client.get('/admin/core/user/'), f'data-hijack-user="{self.visiteur.pk}"')

        resp = self.client.post('/hijack/acquire/', {'user_pk': self.visiteur.pk, 'next': '/viale/compte/'})
        self.assertRedirects(resp, '/viale/compte/')
        page = self.client.get('/viale/compte/')
        self.assertContains(page, 'Jean Dupont')
        self.assertContains(page, '/hijack/release/')

        self.assertContains(page, 'Revenir à mon compte')
        self.client.post('/hijack/release/', {'next': '/admin/'})
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_bandeau_sur_l_admin_viale(self):
        # Sur /accueil/, current_app vaut 'viale_manager' : le lien de retour ne doit pas en dépendre.
        staff = User.objects.create_user(username='equipe', password='x', is_staff=True)
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.client.post('/hijack/acquire/', {'user_pk': staff.pk})
        page = self.client.get('/accueil/')
        self.assertContains(page, 'Revenir à mon compte')
        self.assertContains(page, 'value="/admin/core/user/"')

    def test_equipe_ne_peut_pas_se_faire_passer_pour_quelqu_un(self):
        self.client.force_login(User.objects.create_user(username='accueil', password='x', is_staff=True))
        resp = self.client.post('/hijack/acquire/', {'user_pk': self.visiteur.pk})
        self.assertEqual(resp.status_code, 403)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.InMemoryStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class AnneeTests(TestCase):

    def setUp(self):
        from datetime import datetime

        from django.core.files.base import ContentFile

        from core.models import DocumentReunion, Organe, Reunion

        self.organe = Organe.objects.create(code='CA', nom="Conseil d'administration", nom_court='CA')
        self.reunion = Reunion.objects.create(organe=self.organe, debut=datetime(2025, 3, 10, 18))
        self.doc = DocumentReunion.objects.create(
            reunion=self.reunion, nom='pv.pdf', fichier=ContentFile(b'pv', name='pv.pdf'),
        )
        self.global_2025 = DocumentReunion.objects.create(
            annee=2025, nom='comptes.pdf', fichier=ContentFile(b'comptes', name='comptes.pdf'),
        )
        self.global_2026 = DocumentReunion.objects.create(
            annee=2026, nom='budget.pdf', fichier=ContentFile(b'budget', name='budget.pdf'),
        )

    def test_annee_par_defaut_depuis_debut(self):
        self.assertEqual(self.reunion.annee, 2025)

    def test_document_reprend_annee_de_la_reunion(self):
        self.assertEqual(self.doc.annee, 2025)
        self.doc.annee = 2030
        self.doc.save()
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.annee, 2025)

    def test_changer_annee_reunion_propage_aux_documents(self):
        self.reunion.annee = 2024
        self.reunion.save()
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.annee, 2024)

    def test_detacher_un_document_de_sa_reunion(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        url = f'/admin/core/documentreunion/{self.doc.pk}/change/'
        self.assertContains(self.client.get(url), 'name="reunion"')
        resp = self.client.post(url, {'nom': 'pv.pdf', 'reunion': ''})
        self.assertEqual(resp.status_code, 302)
        self.doc.refresh_from_db()
        self.assertIsNone(self.doc.reunion)
        self.assertEqual(self.doc.annee, 2025)
        self.assertTrue(self.doc.fichier)

    def test_zip_des_documents_d_une_annee(self):
        import io
        import zipfile

        from core.models import DocumentReunion

        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        ids = DocumentReunion.objects.filter(annee=2025).values_list('pk', flat=True)
        resp = self.client.post('/admin/core/documentreunion/', {
            'action': 'telecharger_zip', '_selected_action': list(ids),
        })
        self.assertEqual(resp['Content-Disposition'], 'attachment; filename="documents_2025.zip"')
        noms = zipfile.ZipFile(io.BytesIO(resp.content)).namelist()
        self.assertCountEqual(noms, [
            "2025/Conseil d'administration/2025-03-10 - CA/pv.pdf",
            '2025/Documents généraux/comptes.pdf',
        ])

    def test_onglets_annees(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        resp = self.client.get('/admin/core/documentreunion/?annee=2026')
        self.assertContains(resp, 'href="/admin/core/documentreunion/?annee=2025"')
        self.assertContains(resp, 'href="/admin/core/documentreunion/?annee=2026"')
        onglets = {i['title']: i['active'] for i in resp.context['tab_list'][1]['items']}
        self.assertEqual(onglets, {'Toutes': False, '2026': True, '2025': False})
        self.assertContains(self.client.get('/admin/core/reunion/'), 'href="/admin/core/reunion/?annee=2025"')

    def test_filtre_par_annee_dans_l_admin(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.assertEqual(self.client.get('/admin/core/reunion/?annee=2025').status_code, 200)
        resp = self.client.get('/admin/core/documentreunion/?annee=2026')
        self.assertContains(resp, 'budget.pdf')
        self.assertNotContains(resp, 'comptes.pdf')


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class AccesTests(TestCase):

    def setUp(self):
        import tempfile
        from datetime import datetime

        from core.models import DocumentReunion, Organe, Reunion

        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=media.name))

        organe = Organe.objects.create(code='CA', nom="Conseil d'administration")
        self.reunion = Reunion.objects.create(organe=organe, debut=datetime(2025, 3, 10, 18))
        from django.core.files.base import ContentFile
        self.doc = DocumentReunion.objects.create(
            reunion=self.reunion, nom='pv.pdf', fichier=ContentFile(b'pv', name='pv.pdf'),
        )
        self.staff = User.objects.create_user(username='accueil', password='x', is_staff=True)

    def donner(self, *codenames):
        from django.contrib.auth.models import Permission

        self.staff.user_permissions.add(*Permission.objects.filter(codename__in=codenames))

    def test_ical_et_document_genere(self):
        urls = [f'/reunions/{self.reunion.pk}/ical/', f'/reunions/{self.reunion.pk}/documents/1/']
        for url in urls:
            self.assertRedirects(self.client.get(url), f'/auth/login/?next={url}', fetch_redirect_response=False)
        self.client.force_login(self.staff)
        for url in urls:
            self.assertEqual(self.client.get(url).status_code, 403)
        self.donner('view_reunion')
        self.assertEqual(self.client.get(urls[0]).status_code, 200)
        self.assertEqual(self.client.get(urls[1]).status_code, 404)  # pas de modèle : la vue est atteinte

    def test_media_selon_le_dossier(self):
        url = '/media/' + self.doc.fichier.name
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.donner('view_documentreunion')
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_media_dossier_inconnu_reserve_aux_superusers(self):
        import os

        from django.conf import settings

        os.makedirs(os.path.join(settings.MEDIA_ROOT, 'autre'))
        with open(os.path.join(settings.MEDIA_ROOT, 'autre', 'x.txt'), 'w') as f:
            f.write('x')
        self.donner('view_documentreunion', 'view_modeledocument', 'view_procuration')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get('/media/autre/x.txt').status_code, 403)
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.assertEqual(self.client.get('/media/autre/x.txt').status_code, 200)

    def test_document_non_public_refuse_aux_comptes_visiteurs(self):
        url = f'/documents/{self.doc.token}/'
        self.client.force_login(User.objects.create_user(username='visiteur@example.com'))
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_envoyer_email_demande_la_modification(self):
        url = f'/admin/core/reunion/{self.reunion.pk}/email/'
        self.donner('view_reunion')
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertNotContains(self.client.get(f'/admin/core/reunion/{self.reunion.pk}/change/'), 'Envoyer un email')
        self.donner('change_reunion')
        self.assertEqual(self.client.get(url).status_code, 200)


STORAGES_TESTS = {
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
}


def creer_reunion_avec_membres():
    """Organe avec un membre officiel, un invité permanent et une adhésion inactive, puis une réunion."""
    from datetime import datetime

    from core.models import Adhesion, Adresse, Membre, Organe, Reunion

    organe = Organe.objects.create(code='CA', nom="Conseil d'administration", nom_court='CA')
    alice = Membre.objects.create(prenom='Alice', nom='Martin', email='alice@example.com')
    bob = Membre.objects.create(prenom='Bob', nom='Durand', email='bob@example.com')
    carl = Membre.objects.create(prenom='Carl', nom='Leroy', email='carl@example.com')
    Adhesion.objects.create(organe=organe, membre=alice)
    Adhesion.objects.create(organe=organe, membre=bob, statut=Adhesion.Statut.INVITE_PERMANENT)
    Adhesion.objects.create(organe=organe, membre=carl, active=False)
    adresse = Adresse.objects.create(adresse='Rue Haute 1', code_postal='5000', ville='Namur', est_lieu_reunion=True)
    reunion = Reunion.objects.create(
        organe=organe, adresse=adresse,
        debut=datetime(2025, 3, 10, 18), fin=datetime(2025, 3, 10, 20),
    )
    return reunion, alice, bob, carl


class SignauxTests(TestCase):

    def test_fin_adhesion_selon_duree_mandat(self):
        from datetime import date

        from core.models import Adhesion, Membre, Organe

        organe = Organe.objects.create(code='AG', nom='Assemblée générale', duree_mandat=4)
        sans_mandat = Organe.objects.create(code='CO', nom='Comité')
        membre = Membre.objects.create(prenom='Alice', nom='Martin', email='alice@example.com')

        adhesion = Adhesion.objects.create(organe=organe, membre=membre, debut=date(2024, 2, 29))
        adhesion.refresh_from_db()
        self.assertEqual(adhesion.fin, date(2028, 2, 29))

        adhesion = Adhesion.objects.create(organe=sans_mandat, membre=membre)
        adhesion.refresh_from_db()
        self.assertIsNone(adhesion.fin)

    def test_fin_adhesion_saisie_conservee(self):
        from datetime import date

        from core.models import Adhesion, Membre, Organe

        organe = Organe.objects.create(code='AG', nom='Assemblée générale', duree_mandat=4)
        membre = Membre.objects.create(prenom='Alice', nom='Martin', email='alice@example.com')
        adhesion = Adhesion.objects.create(organe=organe, membre=membre, debut=date(2024, 1, 1), fin=date(2025, 1, 1))
        adhesion.refresh_from_db()
        self.assertEqual(adhesion.fin, date(2025, 1, 1))

    def test_reunion_cree_les_membres_actifs(self):
        from core.models import MembreReunion

        reunion, alice, bob, carl = creer_reunion_avec_membres()
        statuts = dict(MembreReunion.objects.filter(reunion=reunion).values_list('membre__prenom', 'statut'))
        self.assertEqual(statuts, {
            'Alice': MembreReunion.Statut.MEMBRE_OFFICIEL,
            'Bob': MembreReunion.Statut.INVITE,
        })

        reunion.ordre_du_jour = 'Budget'
        reunion.save()
        self.assertEqual(MembreReunion.objects.filter(reunion=reunion).count(), 2)

    def test_procuration_met_le_mandant_en_procuration(self):
        from core.models import MembreReunion, Procuration

        reunion, alice, bob, _ = creer_reunion_avec_membres()
        mandant = MembreReunion.objects.get(reunion=reunion, membre=alice)
        mandataire = MembreReunion.objects.get(reunion=reunion, membre=bob)

        procuration = Procuration.objects.create(mandant=mandant, mandataire=mandataire)
        self.assertEqual(procuration.reunion, reunion)
        mandant.refresh_from_db()
        mandataire.refresh_from_db()
        self.assertEqual(mandant.etat, MembreReunion.Etat.PROCURATION)
        self.assertEqual(mandataire.etat, MembreReunion.Etat.INVITE)

    def test_procuration_hors_reunion_refusee(self):
        from datetime import datetime

        from django.core.exceptions import ValidationError

        from core.models import MembreReunion, Procuration, Reunion

        reunion, alice, bob, _ = creer_reunion_avec_membres()
        autre = Reunion.objects.create(organe=reunion.organe, debut=datetime(2025, 6, 1, 18))
        procuration = Procuration(
            reunion=reunion,
            mandant=MembreReunion.objects.get(reunion=reunion, membre=alice),
            mandataire=MembreReunion.objects.get(reunion=autre, membre=bob),
        )
        with self.assertRaises(ValidationError) as ctx:
            procuration.clean()
        self.assertEqual(list(ctx.exception.message_dict), ['mandataire'])


@override_settings(STORAGES=STORAGES_TESTS)
class IcalTests(TestCase):

    def test_contenu_du_fichier(self):
        from icalendar import Calendar

        reunion, *_ = creer_reunion_avec_membres()
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        resp = self.client.get(f'/reunions/{reunion.pk}/ical/')
        self.assertEqual(resp['Content-Type'], 'text/calendar; charset=utf-8')
        self.assertEqual(resp['Content-Disposition'], f'attachment; filename="reunion-{reunion.pk}.ics"')

        event = Calendar.from_ical(resp.content).walk('VEVENT')[0]
        self.assertEqual(str(event['summary']), "Conseil d'administration - 2025-03-10")
        self.assertEqual(str(event['location']), 'Rue Haute 1, 5000 Namur')
        self.assertEqual(event.decoded('dtstart').hour, 18)
        self.assertEqual(event.decoded('dtend').hour, 20)


@override_settings(STORAGES=STORAGES_TESTS, EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class DocumentsEtEmailTests(TestCase):

    def setUp(self):
        import tempfile

        import docx
        from django.core.files.base import ContentFile

        from core.models import DocumentReunion, ModeleDocument

        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=media.name))

        self.reunion, self.alice, self.bob, _ = creer_reunion_avec_membres()

        source = docx.Document()
        source.add_paragraph('Réunion {{ pronom }}{{ organe.nom }} du {{ date }} à {{ heure }}')
        source.add_paragraph('Présents : {% for mr in presents %}{{ mr.membre }}, {% endfor %}')
        source.add_paragraph('Le {{ debut|date("j F Y") }}')
        buf = io.BytesIO()
        source.save(buf)
        self.modele = ModeleDocument.objects.create(nom='Convocation', fichier=ContentFile(buf.getvalue(), name='convocation.docx'))
        self.modele.organes.add(self.reunion.organe)
        self.pv = DocumentReunion.objects.create(
            reunion=self.reunion, nom='pv.pdf', fichier=ContentFile(b'pv', name='pv.pdf'),
        )
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))

    @staticmethod
    def texte_docx(contenu):
        import docx

        return '\n'.join(p.text for p in docx.Document(io.BytesIO(contenu)).paragraphs)

    def test_generation_du_document(self):
        resp = self.client.get(f'/reunions/{self.reunion.pk}/documents/{self.modele.pk}/')
        self.assertEqual(resp['Content-Disposition'], 'attachment; filename="Convocation - 2025-03-10.docx"')
        texte = self.texte_docx(resp.content)
        self.assertIn("Réunion Conseil d'administration du 10/03/2025 à 18:00", texte)
        self.assertIn('Présents : Bob Durand, Alice Martin,', texte)
        self.assertIn('Le 10 mars 2025', texte)

    def test_modele_d_un_autre_organe_introuvable(self):
        from core.models import Organe

        self.modele.organes.set([Organe.objects.create(code='AG', nom='Assemblée générale')])
        self.assertEqual(self.client.get(f'/reunions/{self.reunion.pk}/documents/{self.modele.pk}/').status_code, 404)

    def test_formulaire_pre_rempli(self):
        resp = self.client.get(f'/admin/core/reunion/{self.reunion.pk}/email/')
        form = resp.context['form']
        self.assertCountEqual(form.initial['destinataires'], [self.alice.pk, self.bob.pk])
        self.assertEqual(form.initial['sujet'], "[Conseil d'administration] 10/03/2025")

    def test_envoi_avec_pieces_jointes(self):
        from django.core import mail

        from core.models import EmailEnvoye

        resp = self.client.post(f'/admin/core/reunion/{self.reunion.pk}/email/', {
            'destinataires': [self.alice.pk, self.bob.pk],
            'sujet': 'Convocation',
            'reply_to': 'secretariat@example.com',
            'corps': '<p>Bonjour</p>',
            'joindre_ical': 'on',
            'documents': [self.modele.pk],
            'documents_reunion': [self.pv.pk],
        })
        self.assertRedirects(resp, f'/admin/core/reunion/{self.reunion.pk}/change/', fetch_redirect_response=False)

        self.assertEqual(len(mail.outbox), 1)
        envoye = mail.outbox[0]
        self.assertCountEqual(envoye.to, ['alice@example.com', 'bob@example.com'])
        self.assertEqual(envoye.reply_to, ['secretariat@example.com'])
        self.assertEqual(envoye.content_subtype, 'html')
        noms = [a[0] for a in envoye.attachments]
        self.assertEqual(noms, [f'reunion-{self.reunion.pk}.ics', 'Convocation - 2025-03-10.docx', 'pv.pdf'])
        self.assertIn('Alice Martin', self.texte_docx(envoye.attachments[1][1]))

        historique = EmailEnvoye.objects.get(reunion=self.reunion)
        self.assertEqual(historique.sujet, 'Convocation')
        self.assertCountEqual(historique.destinataires, ['alice@example.com', 'bob@example.com'])


@override_settings(STORAGES=STORAGES_TESTS)
class AdminSmokeTests(TestCase):
    """Chaque liste et chaque formulaire d'ajout des deux sites d'admin s'affiche sans erreur."""

    def test_pages_admin(self):
        from django.contrib import admin
        from django.urls import reverse

        from viale_manager.admin import viale_admin

        creer_reunion_avec_membres()
        request = RequestFactory().get('/')
        request.user = User.objects.create_superuser(username='admin', password='x')
        self.client.force_login(request.user)
        for site in (admin.site, viale_admin):
            self.assertEqual(self.client.get(reverse(f'{site.name}:index')).status_code, 200)
            for model, model_admin in site._registry.items():
                prefixe = f'{site.name}:{model._meta.app_label}_{model._meta.model_name}'
                urls = [reverse(f'{prefixe}_changelist')]
                if model_admin.has_add_permission(request):
                    urls.append(reverse(f'{prefixe}_add'))
                # Constance enregistre un faux modèle, sans manager ni objets.
                obj = model_admin.get_queryset(request).first() if hasattr(model, '_default_manager') else None
                if obj is not None:
                    urls.append(reverse(f'{prefixe}_change', args=[obj.pk]))
                for url in urls:
                    with self.subTest(url=url):
                        self.assertEqual(self.client.get(url).status_code, 200)

        # Pages personnalisées du site Viale qu'aucun autre test n'affiche.
        for nom in ('calendrier', 'presences'):
            url = reverse(f'viale_manager:viale_manager_{nom}')
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)


@override_settings(STORAGES=STORAGES_TESTS)
class NouveautesTests(TestCase):

    def setUp(self):
        import tempfile

        from django.contrib.auth.models import Permission

        media = tempfile.TemporaryDirectory()
        self.addCleanup(media.cleanup)
        self.enterContext(override_settings(MEDIA_ROOT=media.name))

        self.redacteur = User.objects.create_superuser(username='admin', password='x')
        self.lecteur = User.objects.create_user(username='accueil', password='x', is_staff=True)
        self.lecteur.user_permissions.add(*Permission.objects.filter(
            codename__in=['view_nouveaute', 'view_sejours']))
        self.sans_droit = User.objects.create_user(username='autre', password='x', is_staff=True)
        self.sans_droit.user_permissions.add(Permission.objects.get(codename='view_sejours'))

    def publier(self, titre='Placement en chambre', **kwargs):
        from core.models import Nouveaute

        return Nouveaute.objects.create(**{'titre': titre, 'contenu': '<p>Nouveau !</p>', 'publiee': True, **kwargs})

    def test_contenu_nettoye(self):
        n = self.publier(contenu=(
            '<p onclick="x()">Texte <strong>gras</strong></p><script>alert(1)</script>'
            '<a href="javascript:alert(1)">piège</a><a href="https://example.com">lien</a>'
            '<figure data-trix-attachment="{}" class="attachment"><img src="/media/nouveautes/a.png" width="10"></figure>'
        ))
        self.assertNotIn('onclick', n.contenu)
        self.assertNotIn('<script', n.contenu)
        self.assertNotIn('javascript:', n.contenu)
        self.assertIn('<strong>gras</strong>', n.contenu)
        self.assertIn('href="https://example.com"', n.contenu)
        self.assertIn('<img src="/media/nouveautes/a.png" width="10">', n.contenu)
        self.assertIn('data-trix-attachment', n.contenu)

    def test_date_de_publication(self):
        from core.models import Nouveaute

        n = Nouveaute.objects.create(titre='Brouillon')
        self.assertIsNone(n.publiee_le)
        n.publiee = True
        n.save()
        self.assertIsNotNone(n.publiee_le)

    def test_bandeau_sur_les_deux_sites_jusqu_a_lecture(self):
        n = self.publier()
        self.client.force_login(self.lecteur)
        lien = f'/accueil/core/nouveaute/{n.pk}/lire/'
        self.assertContains(self.client.get('/accueil/'), lien)
        self.assertContains(self.client.get('/admin/'), f'/admin/core/nouveaute/{n.pk}/lire/')

        page = self.client.get(lien)
        self.assertContains(page, '<p>Nouveau !</p>', html=True)
        self.assertNotContains(page, lien)
        self.assertNotContains(self.client.get('/accueil/'), 'Marquer comme lu')

    def test_marquer_comme_lu(self):
        self.publier('Une')
        self.publier('Deux')
        self.client.force_login(self.lecteur)
        self.assertContains(self.client.get('/accueil/'), 'Marquer comme lu')
        resp = self.client.post('/accueil/core/nouveaute/marquer-lu/', {'next': '/accueil/viale_manager/sejours/'})
        self.assertRedirects(resp, '/accueil/viale_manager/sejours/', fetch_redirect_response=False)
        self.assertNotContains(self.client.get('/accueil/'), 'Marquer comme lu')

    def test_pas_de_bandeau(self):
        from datetime import timedelta

        from django.utils import timezone

        from core.models import Nouveaute

        Nouveaute.objects.create(titre='Brouillon', publiee=False)
        self.client.force_login(self.lecteur)
        self.assertNotContains(self.client.get('/accueil/'), 'Marquer comme lu')

        # Publiée avant la création du compte : pas d'alerte pour l'historique.
        self.publier('Ancienne')
        self.lecteur.date_joined = timezone.now() + timedelta(minutes=1)
        self.lecteur.save()
        self.assertNotContains(self.client.get('/accueil/'), 'Marquer comme lu')

        self.publier('Récente')
        self.client.force_login(self.sans_droit)
        self.assertNotContains(self.client.get('/accueil/'), 'Marquer comme lu')

    def test_droits_de_lecture(self):
        n = self.publier()
        brouillon = self.publier('Brouillon')
        brouillon.publiee = False
        brouillon.save()

        self.client.force_login(self.sans_droit)
        self.assertEqual(self.client.get(f'/accueil/core/nouveaute/{n.pk}/lire/').status_code, 403)

        self.client.force_login(self.lecteur)
        self.assertEqual(self.client.get(f'/accueil/core/nouveaute/{brouillon.pk}/lire/').status_code, 404)
        liste = self.client.get('/accueil/core/nouveaute/')
        self.assertContains(liste, 'Placement en chambre')
        self.assertNotContains(liste, 'Brouillon')
        self.assertEqual(self.client.get('/accueil/core/nouveaute/add/').status_code, 403)
        self.assertEqual(self.client.get('/admin/core/nouveaute/add/').status_code, 403)
        self.assertRedirects(self.client.get(f'/admin/core/nouveaute/{n.pk}/change/'),
                             f'/admin/core/nouveaute/{n.pk}/lire/', fetch_redirect_response=False)

    def test_redaction(self):
        self.client.force_login(self.redacteur)
        resp = self.client.get('/admin/core/nouveaute/add/')
        self.assertContains(resp, 'data-upload-url="/admin/core/nouveaute/image/"')
        self.assertContains(resp, 'core/js/nouveautes-editeur.js')
        resp = self.client.post('/admin/core/nouveaute/add/', {'titre': 'Nouveau', 'contenu': '<p>Texte</p>', 'publiee': 'on'})
        self.assertEqual(resp.status_code, 302)

        from core.models import Nouveaute

        n = Nouveaute.objects.get(titre='Nouveau')
        self.assertEqual(n.auteur, self.redacteur)
        self.assertIsNotNone(n.publiee_le)

    def test_envoi_d_image(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        url = '/admin/core/nouveaute/image/'
        self.client.force_login(self.redacteur)
        resp = self.client.post(url, {'image': SimpleUploadedFile('capture.PNG', b'\x89PNG...', content_type='image/png')})
        self.assertEqual(resp.status_code, 200)
        chemin = resp.json()['url']
        self.assertRegex(chemin, r'^/media/nouveautes/[0-9a-f]{32}\.png$')

        resp = self.client.post(url, {'image': SimpleUploadedFile('x.svg', b'<svg/>', content_type='image/svg+xml')})
        self.assertEqual(resp.status_code, 400)

        self.client.force_login(self.lecteur)
        self.assertEqual(self.client.get(chemin).status_code, 200)
        self.assertEqual(self.client.post(url, {'image': SimpleUploadedFile('a.png', b'x')}).status_code, 403)
        self.client.force_login(self.sans_droit)
        self.assertEqual(self.client.get(chemin).status_code, 403)


def code_totp(secret):
    from allauth.mfa.totp.internal.auth import format_hotp_value, hotp_value, yield_hotp_counters_from_time

    return format_hotp_value(hotp_value(secret, next(yield_hotp_counters_from_time())))


@override_settings(MFA_STAFF_OBLIGATOIRE=True, STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class MfaStaffTests(TestCase):

    def setUp(self):
        self.staff = User.objects.create_user(username='equipe', password='x', is_staff=True)

    def activer_totp(self, user):
        from allauth.mfa.totp.internal.auth import TOTP, generate_totp_secret

        secret = generate_totp_secret()
        TOTP.activate(user, secret)
        return secret

    def connecter(self, username, secret=None):
        resp = self.client.post('/auth/login/', {'login': username, 'password': 'x'})
        if secret:
            self.assertRedirects(resp, '/auth/2fa/authenticate/', fetch_redirect_response=False)
            resp = self.client.post('/auth/2fa/authenticate/', {'code': code_totp(secret)})
        return resp

    def test_login_admin_renvoie_vers_allauth(self):
        resp = self.client.get('/admin/login/?next=/admin/')
        self.assertRedirects(resp, '/auth/login/?next=%2Fadmin%2F', fetch_redirect_response=False)
        resp = self.client.get('/accueil/login/?next=/accueil/')
        self.assertRedirects(resp, '/auth/login/?next=%2Faccueil%2F', fetch_redirect_response=False)

    def test_visiteur_connecte_vers_l_espace_accueil(self):
        # Lien « Espace accueil » de la page publique, avec une session de visiteur.
        self.client.force_login(User.objects.create_user(username='jean@example.com', password='x'))
        resp = self.client.get('/accueil/', follow=True)
        self.assertRedirects(resp, '/auth/login/?next=%2Faccueil%2F')
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertContains(resp, 'Connectez-vous avec un compte de l&#x27;équipe.')

    def test_staff_sans_mfa_doit_le_configurer(self):
        self.connecter('equipe')
        self.assertRedirects(self.client.get('/admin/'), '/auth/2fa/', fetch_redirect_response=False)
        self.assertRedirects(self.client.get('/accueil/'), '/auth/2fa/', fetch_redirect_response=False)
        self.assertEqual(self.client.get('/auth/2fa/').status_code, 200)

        # Allauth redemande le mot de passe avant d'ajouter un facteur.
        resp = self.client.get('/auth/2fa/totp/activate/')
        self.assertRedirects(
            resp, '/auth/reauthenticate/?next=%2Fauth%2F2fa%2Ftotp%2Factivate%2F', fetch_redirect_response=False,
        )
        self.client.post(resp['Location'], {'password': 'x'})

        # Activer un TOTP garde la session ouverte, sans repasser par la connexion.
        self.assertEqual(self.client.get('/auth/2fa/totp/activate/').status_code, 200)
        secret = self.client.session['mfa.totp.secret']
        # Hors transaction de test, allauth consigne l'activation (on_commit) pendant la requête.
        with mock.patch('django.db.transaction.on_commit', lambda f, *a, **k: f()):
            resp = self.client.post('/auth/2fa/totp/activate/', {'code': code_totp(secret)})
        self.assertRedirects(resp, '/auth/2fa/recovery-codes/', fetch_redirect_response=False)
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_connexion_avec_second_facteur(self):
        secret = self.activer_totp(self.staff)
        self.connecter('equipe', secret)
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_code_par_email_sans_application_ni_cle(self):
        import re

        from django.core import mail

        self.staff.email = 'equipe@example.com'
        self.staff.code_email_actif = True
        self.staff.save()
        resp = self.connecter('equipe')
        self.assertRedirects(resp, '/auth/login/code/confirm/', fetch_redirect_response=False)
        self.assertContains(self.client.get(resp['Location']), "Pour protéger l'accès à l'application")
        self.assertEqual(mail.outbox[-1].to, ['equipe@example.com'])
        code = re.search(r'^\s*([A-Z0-9-]{6,})\s*$', mail.outbox[-1].body, re.MULTILINE).group(1)

        self.client.post('/auth/login/code/confirm/', {'code': code})
        self.assertEqual(self.client.get('/admin/').status_code, 200)
        # Pas d'obligation de configurer une application : le code par email suffit.
        self.assertContains(self.client.get('/auth/2fa/'), 'Actif : un code est envoyé à equipe@example.com')

    def test_pas_de_code_par_email_avec_une_application(self):
        self.staff.email = 'equipe@example.com'
        self.staff.code_email_actif = True
        self.staff.save()
        secret = self.activer_totp(self.staff)
        self.connecter('equipe', secret)
        self.assertEqual(self.client.get('/admin/').status_code, 200)

    def test_activer_le_code_par_email(self):
        import re

        from django.core import mail

        self.staff.email = 'equipe@example.com'
        self.staff.save()
        # Une adresse email ne suffit pas : le code par email est une méthode à choisir.
        self.connecter('equipe')
        self.assertRedirects(self.client.get('/admin/'), '/auth/2fa/', fetch_redirect_response=False)

        self.assertEqual(self.client.get('/auth/2fa/email/').status_code, 200)
        self.client.post('/auth/2fa/email/', {'action': 'envoyer'})
        self.assertEqual(mail.outbox[-1].to, ['equipe@example.com'])
        code = re.search(r'^(\d{6})$', mail.outbox[-1].body, re.MULTILINE).group(1)
        mauvais = '000000' if code != '000000' else '111111'
        self.assertContains(self.client.post('/auth/2fa/email/', {'action': 'confirmer', 'code': mauvais}), 'Code incorrect.')

        resp = self.client.post('/auth/2fa/email/', {'action': 'confirmer', 'code': code})
        self.assertRedirects(resp, '/auth/2fa/', fetch_redirect_response=False)
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.code_email_actif)
        self.assertEqual(self.client.get('/admin/').status_code, 200)

        self.client.post('/auth/2fa/email/', {'action': 'desactiver'})
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.code_email_actif)

    def test_session_sans_code_email_deconnectee(self):
        self.staff.email = 'equipe@example.com'
        self.staff.code_email_actif = True
        self.staff.save()
        self.client.force_login(self.staff)
        self.assertRedirects(self.client.get('/admin/'), '/auth/login/?next=/admin/', fetch_redirect_response=False)

    def test_session_sans_second_facteur_deconnectee(self):
        # Ex. connexion par le formulaire des visiteurs, ou session antérieure au MFA.
        self.activer_totp(self.staff)
        self.client.force_login(self.staff)
        self.assertRedirects(self.client.get('/admin/'), '/auth/login/?next=/admin/', fetch_redirect_response=False)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_visiteur_non_concerne(self):
        visiteur = User.objects.create_user(username='jean@example.com', password='x')
        self.client.force_login(visiteur)
        self.assertEqual(self.client.get('/viale/compte/').status_code, 200)

    def test_hijack_garde_le_mfa_du_superuser(self):
        admin = User.objects.create_superuser(username='admin', password='x')
        secret = self.activer_totp(admin)
        self.connecter('admin', secret)

        self.client.post('/hijack/acquire/', {'user_pk': self.staff.pk})
        self.assertEqual(self.client.get('/admin/').status_code, 200)
        self.client.post('/hijack/release/', {'next': '/admin/'})
        self.assertEqual(self.client.get('/admin/').status_code, 200)
        self.assertEqual(int(self.client.session['_auth_user_id']), admin.pk)
