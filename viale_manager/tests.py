import io
import json
import uuid
from datetime import date, timedelta

from constance.test import override_config
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from core.models import User
from viale_manager.forms import ReservationLinkForm
from viale_manager.models import ContactsCroises, Messages, Profiles, Reservations, Sejours, VisitorContacts, Visitors


def _reservation(**kwargs):
    defaults = dict(
        link_token=uuid.uuid4(), authorize_edition=True, link_sent=False,
        max_days_change=2, max_visitors=5, all_mails_required=False, groupe=False,
    )
    return Reservations.objects.create(**{**defaults, **kwargs})


@override_config(VIALE_EMAIL='accueil@viale.test')
class ReservationFormTests(TestCase):

    def setUp(self):
        self.profile = Profiles.objects.create(name='Standard', price=20, is_default=True, remarques='')
        self.arrival = date.today() + timedelta(days=10)
        self.departure = self.arrival + timedelta(days=3)

    def url(self, reservation):
        return reverse('reservation_form', args=[reservation.link_token])

    def payload(self, **kwargs):
        data = {
            'arrival': self.arrival.isoformat(),
            'departure': self.departure.isoformat(),
            'contactEmail': 'contact@example.com',
            'contactPhone': '0470000000',
            'remarques': '',
            'sejours': [{
                'nom': 'Dupont', 'prenom': 'Jean', 'email': 'jean@example.com',
                'phone': '', 'dob': '1990-01-01', 'profileId': self.profile.id,
                'arrival': '', 'departure': '',
            }],
        }
        data.update(kwargs)
        return data

    def post(self, reservation, data):
        return self.client.post(self.url(reservation), json.dumps(data), content_type='application/json')

    def test_soumission_confirme_et_verrouille(self):
        r = _reservation()
        resp = self.post(r, self.payload())
        self.assertEqual(resp.status_code, 200, resp.content)

        r.refresh_from_db()
        self.assertIsNotNone(r.confirmed_at)
        self.assertFalse(r.authorize_edition)
        sejour = Sejours.objects.get(reservation=r)
        self.assertTrue(sejour.confirmed)
        self.assertEqual(sejour.price, 20)
        self.assertEqual(sejour.arrival_date, self.arrival)
        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox),
            ['accueil@viale.test', 'contact@example.com'],
        )

    def test_apercu_reserve_au_superuser_sans_rien_enregistrer(self):
        url = reverse('reservation_apercu')
        self.assertEqual(self.client.get(url).status_code, 404)
        self.client.force_login(User.objects.create_user(username='staff', is_staff=True))
        self.assertEqual(self.client.get(url).status_code, 404)

        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        self.assertContains(self.client.get(url), 'Aperçu')
        self.assertContains(self.client.get(url, {'groupe': ''}), 'isGroupe: true')
        Messages.objects.create(type=Messages.TypeMessage.CONFIRMATION, title='Merci', message='<p>À bientôt</p>')
        resp = self.client.post(url, json.dumps(self.payload()), content_type='application/json')
        html = resp.json()['html']
        for texte in ('Réservation confirmée', 'Jean Dupont', 'contact@example.com', 'À bientôt', 'Aperçu'):
            self.assertIn(texte, html)
        resp = self.client.post(url, json.dumps(self.payload(contactPhone='')), content_type='application/json')
        self.assertIn('contactPhone', resp.json()['errors'])
        self.assertFalse(Reservations.objects.exists() or Sejours.objects.exists() or Visitors.objects.exists())
        self.assertEqual(mail.outbox, [])

    def _deux_personnes(self, **kwargs):
        data = self.payload(**kwargs)
        data['sejours'].append({
            'nom': 'Dupont', 'prenom': 'Anne', 'email': 'anne@example.com',
            'phone': '', 'dob': '1992-01-01', 'profileId': self.profile.id,
            'arrival': '', 'departure': '',
        })
        return data

    @override_config(VIALE_CONTACT_CROISES=True)
    def test_accepte_contact_seulement_pour_la_premiere_personne(self):
        resp = self.post(_reservation(), self._deux_personnes(accepteContact=True))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(Visitors.objects.get(prenom='Jean').accepte_contact)
        self.assertFalse(Visitors.objects.get(prenom='Anne').accepte_contact)

    def test_premiere_personne_confirmee(self):
        self.post(_reservation(), self._deux_personnes())
        self.assertTrue(Visitors.objects.get(prenom='Jean').confirmed)
        self.assertFalse(Visitors.objects.get(prenom='Anne').confirmed)

    @override_config(VIALE_CONTACT_CROISES=True)
    def test_accepte_contact_decoche(self):
        jean = Visitors.objects.create(nom='Dupont', prenom='Jean', date_de_naissance=date(1990, 1, 1),
                                       confirmed=False, accepte_contact=True)
        self.post(_reservation(), self.payload(accepteContact=False))
        jean.refresh_from_db()
        self.assertFalse(jean.accepte_contact)

    @override_config(VIALE_CONTACT_CROISES=False)
    def test_accepte_contact_ignore_si_fonction_desactivee(self):
        self.post(_reservation(), self.payload(accepteContact=True))
        self.assertFalse(Visitors.objects.get(prenom='Jean').accepte_contact)

    def test_case_accepte_contact_affichee_cochee_par_defaut(self):
        r = _reservation()
        with override_config(VIALE_CONTACT_CROISES=True, VIALE_CONTACT_CROISES_EXPLICATION='Explication de test'):
            resp = self.client.get(self.url(r))
            self.assertContains(resp, 'Explication de test')
            self.assertContains(resp, 'accepteContact: true')
            self.assertContains(resp, 'contactCroises: true')
        with override_config(VIALE_CONTACT_CROISES=False):
            self.assertContains(self.client.get(self.url(r)), 'contactCroises: false')

    def test_lien_verrouille_affiche_recap_et_refuse_post(self):
        r = _reservation()
        self.post(r, self.payload())

        resp = self.client.get(self.url(r))
        self.assertTemplateUsed(resp, 'viale_manager/reservation_confirmed.html')
        self.assertContains(resp, 'Jean Dupont')
        self.assertEqual(self.post(r, self.payload()).status_code, 403)

    def test_champs_obligatoires(self):
        r = _reservation()
        data = self.payload(contactPhone='')
        data['sejours'][0]['dob'] = ''
        resp = self.post(r, data)
        self.assertEqual(resp.status_code, 400)
        errors = resp.json()['errors']
        self.assertIn('contactPhone', errors)
        self.assertIn('dob', errors['sejour_0'])

    def test_arrivee_passee_refusee_a_la_premiere_saisie(self):
        r = _reservation()
        resp = self.post(r, self.payload(arrival=(date.today() - timedelta(days=1)).isoformat()))
        self.assertEqual(resp.status_code, 400)
        self.assertIn('dates', resp.json()['errors'])

    def test_reedition_met_a_jour_sans_recreer(self):
        r = _reservation()
        data = self.payload()
        data['sejours'].append({**data['sejours'][0], 'nom': 'Martin', 'prenom': 'Anne', 'email': ''})
        self.post(r, data)
        jean, anne = Sejours.objects.filter(reservation=r).order_by('id')
        jean.remove_from_stats = True
        jean.save()

        r.authorize_edition = True
        r.save()
        new_departure = self.departure + timedelta(days=1)
        data = self.payload()
        data['sejours'][0].update(
            sejourId=jean.id, visitorId=jean.visitor_id, phone='0499', departure=new_departure.isoformat(),
        )
        resp = self.post(r, data)
        self.assertEqual(resp.status_code, 200, resp.content)

        restants = list(Sejours.objects.filter(reservation=r))
        self.assertEqual([s.id for s in restants], [jean.id])
        self.assertTrue(restants[0].remove_from_stats)
        self.assertEqual(restants[0].departure_date, new_departure)
        self.assertEqual(restants[0].visitor.phone, '0499')

    def test_groupe_prenoms_seulement(self):
        r = _reservation(groupe=True, nom_groupe='Scouts', contact_email='chef@example.com')
        data = self.payload(
            groupProfileId=self.profile.id,
            sejours=[{'prenom': 'Paul'}, {'prenom': 'Léa'}],
        )
        resp = self.post(r, data)
        self.assertEqual(resp.status_code, 200, resp.content)
        visitors = Visitors.objects.filter(sejours__reservation=r).order_by('prenom')
        self.assertEqual([(v.nom, v.prenom) for v in visitors], [('Scouts', 'Léa'), ('Scouts', 'Paul')])
        self.assertFalse(any(v.confirmed for v in visitors))


    def test_homonyme_repris_sans_ecraser_ses_coordonnees(self):
        existant = Visitors.objects.create(
            nom='Dupont', prenom='Jean', date_de_naissance=date(1990, 1, 1),
            email='ancien@example.com', confirmed=False,
        )
        r = _reservation()
        data = self.payload()
        data['sejours'][0].update(nom=' dupont ', prenom='JEAN', email='nouveau@example.com', phone='0499')
        self.assertEqual(self.post(r, data).status_code, 200)

        self.assertEqual(Visitors.objects.count(), 1)
        existant.refresh_from_db()
        self.assertEqual(Sejours.objects.get(reservation=r).visitor_id, existant.id)
        self.assertEqual((existant.email, existant.phone), ('ancien@example.com', '0499'))
        self.assertEqual(list(existant.contacts.values_list('value', flat=True)), ['nouveau@example.com'])

    def test_autre_naissance_cree_un_nouveau_visiteur(self):
        Visitors.objects.create(nom='Dupont', prenom='Jean', date_de_naissance=date(1985, 1, 1), confirmed=False)
        self.post(_reservation(), self.payload())
        self.assertEqual(Visitors.objects.count(), 2)

    def test_visiteur_choisi_par_email_met_a_jour_ses_coordonnees(self):
        v = Visitors.objects.create(nom='Dupont', prenom='Jean', email='jean@example.com', phone='0470', confirmed=False)
        r = _reservation()
        data = self.payload()
        data['sejours'][0].update(visitorId=v.id, phone='0499')
        self.post(r, data)
        v.refresh_from_db()
        self.assertEqual(v.phone, '0499')
        self.assertEqual(list(v.contacts.values_list('type', 'value')), [('phone', '0470')])

class MigrationContactsConfirmesTests(TestCase):
    """Fonctions de données de la migration ``0018_contacts_confirmes``."""

    def test_confirmer_puis_accepte_contact(self):
        from importlib import import_module

        from django.apps import apps
        migration = import_module('viale_manager.migrations.0018_contacts_confirmes')
        debut = migration.DEBUT_ACCEPTE_CONTACT

        def visiteur(prenom, **kwargs):
            return Visitors.objects.create(nom='Test', prenom=prenom, confirmed=False, **kwargs)

        def sejour(reservation, visitor, arrivee):
            return Sejours.objects.create(reservation=reservation, visitor=visitor, arrival_date=arrivee,
                                          departure_date=arrivee + timedelta(days=2), price=20,
                                          confirmed=True, remove_from_stats=False)

        premier, second, ancien = visiteur('Premier'), visiteur('Second'), visiteur('Ancien')
        avec_compte = visiteur('Compte', user=User.objects.create_user(username='compte@example.com'))
        chef = visiteur('Chef')
        r = _reservation()
        sejour(r, premier, debut)
        sejour(r, second, debut)
        sejour(_reservation(), ancien, debut - timedelta(days=30))
        sejour(_reservation(), avec_compte, debut)
        sejour(_reservation(groupe=True, nom_groupe='Scouts'), chef, debut)

        migration.confirmer_premieres_personnes(apps, None)
        migration.activer_accepte_contact(apps, None)

        etats = {v.prenom: (v.confirmed, v.accepte_contact) for v in Visitors.objects.all()}
        self.assertEqual(etats, {
            'Premier': (True, True),
            'Second': (False, False),
            'Ancien': (True, False),      # séjour avant le début de la période
            'Compte': (True, False),      # garde le choix fait dans son compte
            'Chef': (False, False),       # groupes exclus
        })


class ReservationLinkFormTests(TestCase):

    def test_groupe_exige_nom_et_contact(self):
        form = ReservationLinkForm(data={
            'max_days_change': 2, 'max_visitors': 50, 'groupe': 'on', 'all_mails_required': 'on',
        })
        self.assertFalse(form.is_valid())
        self.assertIn('nom_groupe', form.errors)
        self.assertIn('contact_email', form.errors)

        form = ReservationLinkForm(data={
            'max_days_change': 2, 'max_visitors': 50, 'groupe': 'on', 'all_mails_required': 'on',
            'nom_groupe': 'Scouts', 'contact_email': 'chef@example.com',
        })
        self.assertTrue(form.is_valid(), form.errors)
        self.assertFalse(form.cleaned_data['all_mails_required'])


class SendLinkTests(TestCase):

    def test_envoi_du_lien(self):
        admin = User.objects.create_superuser(username='admin', email='a@example.com', password='x')
        self.client.force_login(admin)
        r = _reservation(authorize_edition=False, contact_email='contact@example.com')

        resp = self.client.post(reverse('viale_manager:viale_manager_reservation_send_link', args=[r.id]))
        self.assertEqual(resp.status_code, 302)
        r.refresh_from_db()
        self.assertTrue(r.link_sent)
        self.assertTrue(r.authorize_edition)
        self.assertEqual(mail.outbox[0].to, ['contact@example.com'])
        self.assertIn(str(r.link_token), mail.outbox[0].body)


class ArrivalMailsTests(TestCase):

    def test_envoi_aux_arrivees_visees(self):
        from io import StringIO

        from django.core.management import call_command

        from viale_manager.models import AutoMails

        AutoMails.objects.create(sujet='Rappel', body='<p>Bientôt</p>', type='arrival', time_delta=-5, actif=True)
        AutoMails.objects.create(sujet='Inactif', body='x', type='arrival', time_delta=-5, actif=False)
        r = _reservation(contact_email='contact@example.com')
        dans_5_jours = date.today() + timedelta(days=5)

        def sejour(email, arrival, confirmed=True):
            v = Visitors.objects.create(nom='X', prenom='Y', email=email, confirmed=False)
            Sejours.objects.create(reservation=r, visitor=v, arrival_date=arrival, confirmed=confirmed)

        sejour('vise@example.com', dans_5_jours)
        sejour(None, dans_5_jours)
        sejour('non-confirme@example.com', dans_5_jours, confirmed=False)
        sejour('autre-date@example.com', dans_5_jours + timedelta(days=1))

        call_command('send_arrival_mails', stdout=StringIO())
        self.assertEqual(
            sorted(m.to[0] for m in mail.outbox),
            ['contact@example.com', 'vise@example.com'],
        )
        self.assertTrue(all(m.subject == 'Rappel' for m in mail.outbox))


class VisitorSearchTests(TestCase):

    def test_email_secondaire_retrouve_sans_reveler_le_principal(self):
        r = _reservation()
        v = Visitors.objects.create(nom='Dupont', prenom='Jean', email='perso@example.com', confirmed=False)
        VisitorContacts.objects.create(visitor=v, type='email', value='famille@example.com')
        url = reverse('reservation_visitor_search', args=[r.link_token])

        data = self.client.get(url, {'q': 'Famille@example.com'}).json()
        self.assertEqual([(d['id'], d['email']) for d in data], [(v.id, 'Famille@example.com')])

    def test_recherche_partielle_reservee_au_staff(self):
        from django.contrib.auth.models import Permission

        r = _reservation()
        Visitors.objects.create(nom='Dupont', prenom='Jean', email='jean.dupont@example.com', confirmed=False)
        url = reverse('reservation_visitor_search', args=[r.link_token])

        self.assertEqual(self.client.get(url, {'q': 'dupont'}).json(), [])
        self.assertEqual(len(self.client.get(url, {'q': 'jean.dupont@example.com'}).json()), 1)

        staff = User.objects.create_user(username='accueil', password='x', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_visitors'))
        self.client.force_login(staff)
        self.assertEqual(len(self.client.get(url, {'q': 'dupont'}).json()), 1)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ReservationAddAdminTests(TestCase):

    def setUp(self):
        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        self.profile = Profiles.objects.create(name='Standard', price=20, is_default=True, remarques='')
        self.url = reverse('viale_manager:viale_manager_reservations_add')
        self.arrival = date.today() + timedelta(days=3)

    def post(self, rows=(), **data):
        payload = {
            'arrival_date': self.arrival.isoformat(), 'departure_date': '',
            'remarques_accueil': '', 'contact_email': '', 'contact_phone': '',
            'nom_groupe': '', 'groupe_profile': '', 'number_visitors': '',
            'sejours_set-TOTAL_FORMS': len(rows), 'sejours_set-INITIAL_FORMS': 0,
            'sejours_set-MIN_NUM_FORMS': 0, 'sejours_set-MAX_NUM_FORMS': 1000,
        }
        for i, row in enumerate(rows):
            for k, v in row.items():
                payload[f'sejours_set-{i}-{k}'] = v
        payload.update(data)
        return self.client.post(self.url, payload)

    def test_modification_revient_aux_sejours(self):
        r = _reservation(contact_email='contact@example.com')
        url = reverse('viale_manager:viale_manager_reservations_change', args=[r.pk])
        data = {
            'max_days_change': 2, 'max_visitors': 5, 'contact_email': 'nouveau@example.com',
            'contact_phone': '', 'remarques_visiteur': '', 'remarques_accueil': '', 'nom_groupe': '',
            'authorize_edition': 'on',
            'sejours_set-TOTAL_FORMS': 0, 'sejours_set-INITIAL_FORMS': 0,
            'sejours_set-MIN_NUM_FORMS': 0, 'sejours_set-MAX_NUM_FORMS': 1000,
        }
        resp = self.client.post(url, data)
        self.assertRedirects(resp, reverse('viale_manager:viale_manager_sejours_changelist'),
                             fetch_redirect_response=False)
        r.refresh_from_db()
        self.assertEqual(r.contact_email, 'nouveau@example.com')
        self.assertRedirects(self.client.post(url, {**data, '_continue': '1'}), url, fetch_redirect_response=False)

    def test_page_ajout_s_affiche(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)

    def test_personnes_reprennent_les_dates_de_la_reservation(self):
        v = Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=False)
        resp = self.post(rows=[{'visitor': v.id, 'profile': self.profile.id, 'price': '',
                                'arrival_date': '', 'departure_date': ''}])
        self.assertEqual(resp.status_code, 302, getattr(resp, 'context_data', {}).get('errors'))

        r = Reservations.objects.get()
        self.assertIsNotNone(r.confirmed_at)
        self.assertFalse(r.authorize_edition)
        s = Sejours.objects.get(reservation=r)
        self.assertEqual((s.arrival_date, s.departure_date, s.price, s.confirmed), (self.arrival, None, 20, True))

    def test_sans_personne_refuse(self):
        resp = self.post()
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Reservations.objects.exists())

    def test_groupe_cree_n_personnes(self):
        resp = self.post(
            groupe='on', nom_groupe='Scouts', contact_email='chef@example.com',
            groupe_profile=self.profile.id, number_visitors=3,
            departure_date=(self.arrival + timedelta(days=2)).isoformat(),
        )
        self.assertEqual(resp.status_code, 302)
        r = Reservations.objects.get()
        self.assertEqual(r.max_visitors, 3)
        prenoms = sorted(Sejours.objects.filter(reservation=r).values_list('visitor__prenom', flat=True))
        self.assertEqual(prenoms, ['Personne 1', 'Personne 2', 'Personne 3'])


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class SejourActionsTests(TestCase):

    def setUp(self):
        self.admin = User.objects.create_superuser(username='admin', email='a@example.com', password='x')
        self.client.force_login(self.admin)
        r = _reservation()
        v = Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=False)
        self.arrival = date.today() + timedelta(days=1)
        self.sejour = Sejours.objects.create(
            reservation=r, visitor=v, arrival_date=self.arrival,
            departure_date=self.arrival + timedelta(days=10), price=20, confirmed=True,
        )

    def url(self, name, sejour=None):
        return reverse(f'viale_manager:viale_manager_sejours_action_{name}', args=[(sejour or self.sejour).id])

    def post(self, name, sejour=None, **data):
        return self.client.post(self.url(name, sejour), {'_form_submitted': 'on', **data})

    def test_dialog_s_affiche_avec_les_dates(self):
        resp = self.client.get(self.url('edit_dates'))
        self.assertContains(resp, self.arrival.isoformat())

    def test_dialog_poste_en_https_derriere_le_proxy(self):
        resp = self.client.get(self.url('add_break'), headers={'X-Forwarded-Proto': 'https'})
        self.assertContains(resp, 'hx-post="https://')

    def test_modifier_les_dates(self):
        resp = self.post('edit_dates', arrival_date=self.arrival.isoformat(), departure_date='')
        self.assertIn('HX-Redirect', resp.headers)
        self.sejour.refresh_from_db()
        self.assertIsNone(self.sejour.departure_date)

    def test_ajouter_une_absence(self):
        begin, end = self.arrival + timedelta(days=3), self.arrival + timedelta(days=5)
        resp = self.post('add_break', begin=begin.isoformat(), end=end.isoformat())
        self.assertIn('HX-Redirect', resp.headers)
        premier, reprise = Sejours.objects.order_by('arrival_date')
        self.assertEqual((premier.arrival_date, premier.departure_date), (self.arrival, begin))
        self.assertEqual((reprise.arrival_date, reprise.departure_date), (end, self.arrival + timedelta(days=10)))
        self.assertEqual((reprise.visitor_id, reprise.price, reprise.confirmed), (premier.visitor_id, 20, True))

    def test_absence_hors_du_sejour_refusee(self):
        resp = self.post('add_break', begin=self.arrival.isoformat(), end=(self.arrival + timedelta(days=20)).isoformat())
        self.assertNotIn('HX-Redirect', resp.headers)
        self.assertEqual(Sejours.objects.count(), 1)

    def test_annuler(self):
        self.post('cancel')
        self.assertFalse(Sejours.objects.exists())

    def test_sejour_termine_non_annulable_sauf_superuser(self):
        from django.contrib.auth.models import Permission

        self.sejour.arrival_date = date.today() - timedelta(days=10)
        self.sejour.departure_date = date.today() - timedelta(days=5)
        self.sejour.save()
        staff = User.objects.create_user(username='accueil', password='x', is_staff=True)
        staff.user_permissions.add(*Permission.objects.filter(codename__in=['view_sejours', 'delete_sejours']))
        self.client.force_login(staff)
        self.post('cancel')
        self.assertTrue(Sejours.objects.exists())


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class FusionVisiteursTests(TestCase):

    def setUp(self):
        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        self.r = _reservation()
        self.url = reverse('viale_manager:viale_manager_visitors_changelist')

    def visitor(self, arrival=None, **kwargs):
        v = Visitors.objects.create(**{'nom': 'Peltier', 'prenom': 'Aloïs', 'confirmed': False, **kwargs})
        if arrival:
            Sejours.objects.create(reservation=self.r, visitor=v, arrival_date=arrival)
        return v

    def test_absorb(self):
        ref = self.visitor(arrival=date(2025, 1, 1), email='a@x.be')
        dup = self.visitor(arrival=date(2024, 1, 1), email='autre@x.be', phone='0470',
                           date_de_naissance=date(2010, 5, 5), remarques='allergique')

        self.assertEqual(ref.absorb([ref, dup]), 1)
        ref.refresh_from_db()
        self.assertFalse(Visitors.objects.filter(pk=dup.pk).exists())
        self.assertEqual(Sejours.objects.filter(visitor=ref).count(), 2)
        self.assertEqual((ref.email, ref.phone, ref.date_de_naissance), ('a@x.be', '0470', date(2010, 5, 5)))
        self.assertEqual(ref.remarques, 'allergique')
        self.assertEqual(list(ref.contacts.values_list('type', 'value')), [('email', 'autre@x.be')])

    def test_absorb_reprend_les_coordonnees_secondaires(self):
        ref = self.visitor(email='a@x.be')
        dup = self.visitor(email='A@x.be')
        VisitorContacts.objects.create(visitor=dup, type='email', value='famille@x.be')
        VisitorContacts.objects.create(visitor=dup, type='email', value='a@x.be')

        ref.absorb([dup])
        self.assertEqual(list(ref.contacts.values_list('value', flat=True)), ['famille@x.be'])

    def test_absorb_transfere_le_compte(self):
        user = User.objects.create_user(username='b@example.com')
        ref, dup = self.visitor(), self.visitor(user=user)
        ref.absorb([dup])
        ref.refresh_from_db()
        self.assertEqual(ref.user, user)

    def test_absorb_refuse_si_plusieurs_comptes(self):
        from viale_manager.models.visitor import FusionImpossible

        ref = self.visitor(arrival=date(2025, 1, 1), user=User.objects.create_user(username='a@example.com'))
        dup = self.visitor(arrival=date(2024, 1, 1), user=User.objects.create_user(username='b@example.com'))
        with self.assertRaises(FusionImpossible):
            ref.absorb([dup])
        self.assertEqual(Visitors.objects.count(), 2)
        self.assertEqual(Sejours.objects.get(visitor=dup).visitor_id, dup.id)

    def test_doublons_evidents_ecarte_les_groupes_a_plusieurs_comptes(self):
        dob = date(2010, 5, 5)
        pks = [
            self.visitor(date_de_naissance=dob, user=User.objects.create_user(username='a@example.com')).pk,
            self.visitor(date_de_naissance=dob, user=User.objects.create_user(username='b@example.com')).pk,
            self.visitor(prenom='Marin', date_de_naissance=dob).pk,
            self.visitor(prenom='Marin', date_de_naissance=dob).pk,
        ]
        resp = self.client.post(self.url, {'action': 'fusionner_doublons_evidents', '_selected_action': pks, 'apply': '1'},
                                follow=True)
        self.assertEqual(Visitors.objects.filter(prenom='Aloïs').count(), 2)
        self.assertEqual(Visitors.objects.filter(prenom='Marin').count(), 1)
        self.assertContains(resp, 'groupe(s) écarté(s)')

    def test_filtre_doublons(self):
        dob = date(2010, 5, 5)
        a, b = self.visitor(date_de_naissance=dob), self.visitor(nom=' PELTIER', date_de_naissance=dob)
        self.visitor(date_de_naissance=date(2011, 1, 1))
        self.visitor(prenom='Marin', date_de_naissance=dob)

        resp = self.client.get(self.url, {'doublons': 'naissance'})
        self.assertEqual({v.pk for v in resp.context['cl'].result_list}, {a.pk, b.pk})
        resp = self.client.get(self.url, {'doublons': 'nom'})
        self.assertEqual(len(resp.context['cl'].result_list), 3)

    def test_fusion_manuelle_avec_reference_choisie(self):
        a, b = self.visitor(arrival=date(2025, 1, 1)), self.visitor(prenom='Alois')
        data = {'action': 'fusionner', '_selected_action': [a.pk, b.pk]}

        resp = self.client.post(self.url, data)
        self.assertTemplateUsed(resp, 'viale_manager/admin/visitors_merge.html')
        self.assertEqual(Visitors.objects.count(), 2)

        self.client.post(self.url, {**data, 'apply': '1', 'reference': b.pk})
        self.assertEqual(list(Visitors.objects.values_list('pk', flat=True)), [b.pk])
        self.assertEqual(Sejours.objects.get().visitor_id, b.pk)

    def test_fusion_des_doublons_evidents(self):
        dob = date(2010, 5, 5)
        recent = self.visitor(arrival=date(2025, 1, 1), date_de_naissance=dob)
        vieux = self.visitor(arrival=date(2020, 1, 1), date_de_naissance=dob)
        sans_sejour = self.visitor(date_de_naissance=dob)
        autre = self.visitor(prenom='Marin', date_de_naissance=dob)
        pks = [recent.pk, vieux.pk, sans_sejour.pk, autre.pk]

        self.client.post(self.url, {'action': 'fusionner_doublons_evidents', '_selected_action': pks, 'apply': '1'})
        self.assertEqual(set(Visitors.objects.values_list('pk', flat=True)), {recent.pk, autre.pk})
        self.assertEqual(Sejours.objects.filter(visitor=recent).count(), 2)

    def test_fusion_1er_janvier_desactivee_par_defaut(self):
        resp = self.client.get(self.url)
        self.assertNotContains(resp, '1er_janvier')
        with self.settings(VIALE_FUSION_1ER_JANVIER=True):
            resp = self.client.get(self.url)
        self.assertContains(resp, 'value="fusionner_doublons_1er_janvier"')
        self.assertContains(resp, 'doublons=1er_janvier')

    @override_settings(VIALE_FUSION_1ER_JANVIER=True)
    def test_filtre_doublons_1er_janvier(self):
        ancien = self.visitor(date_de_naissance=date(2010, 1, 1))
        precis = self.visitor(date_de_naissance=date(2010, 5, 5))
        self.visitor(prenom='Marin', date_de_naissance=date(2010, 5, 5))
        self.visitor(prenom='Marin', date_de_naissance=date(2010, 6, 6))
        self.visitor(date_de_naissance=date(2011, 1, 1))

        resp = self.client.get(self.url, {'doublons': '1er_janvier'})
        self.assertEqual({v.pk for v in resp.context['cl'].result_list}, {ancien.pk, precis.pk})

    @override_settings(VIALE_FUSION_1ER_JANVIER=True)
    def test_fusion_doublons_1er_janvier(self):
        recent = self.visitor(arrival=date(2025, 1, 1), date_de_naissance=date(2010, 1, 1))
        precis = self.visitor(arrival=date(2020, 1, 1), date_de_naissance=date(2010, 5, 5))
        autre_annee = self.visitor(date_de_naissance=date(2011, 1, 1))
        a1, a2 = self.visitor(prenom='Marin', date_de_naissance=date(2010, 1, 1)), \
            self.visitor(prenom='Marin', date_de_naissance=date(2010, 1, 1))
        amb = [self.visitor(prenom='Zoé', date_de_naissance=d).pk
               for d in (date(2010, 1, 1), date(2010, 5, 5), date(2010, 6, 6))]
        pks = [recent.pk, precis.pk, autre_annee.pk, a1.pk, a2.pk, *amb]
        data = {'action': 'fusionner_doublons_1er_janvier', '_selected_action': pks}

        resp = self.client.post(self.url, data)
        self.assertContains(resp, 'date de naissance précise')
        self.assertContains(resp, '01/01/2010')
        self.assertEqual(Visitors.objects.count(), 8)

        resp = self.client.post(self.url, {**data, 'apply': '1'}, follow=True)
        self.assertContains(resp, 'plusieurs dates de naissance précises')
        self.assertEqual(
            set(Visitors.objects.exclude(prenom='Zoé').values_list('pk', flat=True)),
            {recent.pk, autre_annee.pk, a2.pk},
        )
        self.assertEqual(Visitors.objects.filter(prenom='Zoé').count(), 3)
        recent.refresh_from_db()
        self.assertEqual(recent.date_de_naissance, date(2010, 5, 5))
        self.assertEqual(Sejours.objects.filter(visitor=recent).count(), 2)

    def submit_confirmation(self, url, resp):
        """Soumet la page de confirmation telle que le navigateur le ferait."""
        import re

        html = resp.content.decode()
        data = {}
        for name, value in re.findall(r'<input type="hidden" name="([^"]+)" value="([^"]*)"', html):
            data.setdefault(name, []).append(value)
        for name, value in re.findall(r'<input type="radio" name="([^"]+)" value="([^"]*)" checked', html):
            data[name] = value
        return self.client.post(url, data)

    def test_tout_selectionner_refait_passer_le_filtre(self):
        dob = date(2010, 5, 5)
        a = self.visitor(date_de_naissance=dob)
        for _ in range(3):
            self.visitor(date_de_naissance=dob)
        url = self.url + '?doublons=naissance'

        resp = self.client.post(url, {
            'action': 'fusionner_doublons_evidents', '_selected_action': [a.pk], 'select_across': '1',
        })
        self.assertContains(resp, 'name="select_across"')

        self.submit_confirmation(url, resp)
        self.assertEqual(Visitors.objects.count(), 1)

    def test_confirmation_manuelle_soumise_telle_quelle(self):
        a, b = self.visitor(), self.visitor(prenom='Alois')
        resp = self.client.post(self.url, {'action': 'fusionner', '_selected_action': [a.pk, b.pk]})
        self.submit_confirmation(self.url, resp)
        self.assertEqual(Visitors.objects.count(), 1)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class StatistiquesTests(TestCase):

    def setUp(self):
        self.r = _reservation()
        self.v = Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=False)

    def sejour(self, arrival, departure, **kwargs):
        return Sejours.objects.create(**{
            'reservation': self.r, 'visitor': self.v, 'arrival_date': arrival,
            'departure_date': departure, 'price': 10, 'confirmed': True, **kwargs,
        })

    def test_nuits_decoupees_sur_la_periode(self):
        from viale_manager.stats import statistiques

        self.sejour(date(2025, 12, 28), date(2026, 1, 3))    # 4 nuits en 2025, 2 en 2026
        self.sejour(date(2026, 3, 1), None)                  # ouvert : jusqu'au 10/03 (« aujourd'hui »)
        self.sejour(date(2026, 2, 1), date(2026, 2, 5), confirmed=False)
        self.sejour(date(2026, 2, 1), date(2026, 2, 5), remove_from_stats=True)
        self.sejour(date(2025, 12, 20), date(2026, 1, 1))    # part le 1er : aucune nuit en 2026

        lignes, totaux = statistiques(date(2026, 1, 1), date(2026, 12, 31), today=date(2026, 3, 10))
        self.assertEqual([n for _, n, _ in lignes], [2, 9])
        self.assertEqual((totaux['nuitees'], totaux['revenus'], totaux['sejours'], totaux['visiteurs']), (11, 110, 2, 1))

    def test_presences_par_jour(self):
        from viale_manager.stats import presences

        d = date(2026, 5, 10)
        self.sejour(d, d + timedelta(days=2))
        self.sejour(d - timedelta(days=1), d + timedelta(days=1), confirmed=False)
        self.sejour(d - timedelta(days=5), None)

        jours = presences(d, d + timedelta(days=2))
        self.assertEqual([j[1:] for j in jours], [(2, 1, 0), (2, 0, 1), (1, 0, 1)])

    def test_repas_du_jour(self):
        from viale_manager.stats import repas_du_jour

        d = date(2026, 5, 10)
        self.assertEqual(repas_du_jour(d, d + timedelta(days=2), d), (0, 1, 1))                      # arrivée
        self.assertEqual(repas_du_jour(d, d + timedelta(days=2), d + timedelta(days=1)), (1, 1, 1))  # reste
        self.assertEqual(repas_du_jour(d, d + timedelta(days=2), d + timedelta(days=2)), (1, 1, 0))  # départ
        self.assertEqual(repas_du_jour(d, d, d), (0, 1, 0))                                          # même jour
        self.assertEqual(repas_du_jour(d, None, d + timedelta(days=5)), (1, 1, 1))                   # sans départ

    def test_tableau_de_bord(self):
        from viale_manager.stats import tableau_de_bord

        d = date(2026, 5, 10)
        arrive = self.sejour(d, d + timedelta(days=2))
        reste = self.sejour(d - timedelta(days=3), None)
        part = self.sejour(d - timedelta(days=1), d)
        passe = self.sejour(d, d)
        demande = self.sejour(d, d + timedelta(days=1), confirmed=False)
        self.sejour(d + timedelta(days=5), d + timedelta(days=6))   # hors période

        jours, totaux, demandes = tableau_de_bord(d, d + timedelta(days=1))
        j1, j2 = jours
        self.assertEqual((j1['arrivent'], j1['restent'], j1['partent']), ([arrive, passe], [reste], [part, passe]))
        self.assertEqual(j1['repas'], {'petit_dejeuner': 2, 'midi': 4, 'soir': 2})
        self.assertEqual((j2['arrivent'], j2['restent'], j2['partent']), ([], [arrive, reste], []))
        self.assertEqual(j2['repas'], {'petit_dejeuner': 2, 'midi': 2, 'soir': 2})
        self.assertEqual(totaux, {'arrivent': 2, 'restent': 1, 'partent': 2,
                                  'petit_dejeuner': 4, 'midi': 6, 'soir': 4})
        self.assertEqual(demandes, [demande])

    def test_page_presences_et_repas(self):
        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        self.v.prenom, self.v.nom = 'Lucie', 'Martin'
        self.v.save()
        self.sejour(date.today(), date.today() + timedelta(days=2))
        url = reverse('viale_manager:viale_manager_presences')
        resp = self.client.get(url)
        self.assertContains(resp, 'Lucie MARTIN')
        self.assertContains(resp, 'Petits-déjeuners')
        self.assertNotContains(resp, 'data-type="bar"')   # un seul jour : pas de graphique
        demain = (date.today() + timedelta(days=1)).isoformat()
        self.assertContains(resp, f'debut={demain}&amp;fin={demain}')   # jour suivant
        resp = self.client.get(url, {'debut': date.today().isoformat(), 'fin': demain})
        self.assertContains(resp, 'data-type="bar"')

    def test_liste_des_sejours_presents_entre_deux_dates(self):
        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        d = date(2025, 6, 10)   # dans le passé : la liste montre aussi les séjours terminés
        dedans = self.sejour(d - timedelta(days=2), d)
        self.sejour(d + timedelta(days=1), d + timedelta(days=3))
        self.sejour(d - timedelta(days=9), d - timedelta(days=5))
        presences = self.client.get(reverse('viale_manager:viale_manager_presences'), {'debut': d.isoformat()})
        url = reverse('viale_manager:viale_manager_sejours_changelist') + f'?present_du={d}&present_au={d}'
        self.assertContains(presences, url.replace('&', '&amp;'))
        resp = self.client.get(url)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(list(resp.context['cl'].queryset), [dedans])
        self.assertContains(resp, 'Le 10/06/2025')

    def test_pages(self):
        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        self.sejour(date.today(), date.today() + timedelta(days=2))
        for name in ('statistiques', 'presences'):
            resp = self.client.get(reverse(f'viale_manager:viale_manager_{name}'), {'debut': 'nimp'})
            self.assertEqual(resp.status_code, 200)
        resp = self.client.get(reverse('viale_manager:viale_manager_sejours_changelist'))
        self.assertContains(resp, 'data-type="bar"')


    def test_permission_statistiques(self):
        from django.contrib.auth.models import Permission

        user = User.objects.create_user(username='accueil', password='x', is_staff=True)
        self.client.force_login(user)
        url = reverse('viale_manager:viale_manager_statistiques')
        self.assertEqual(self.client.get(url).status_code, 403)
        self.assertNotContains(self.client.get(reverse('viale_manager:index')), f'href="{url}"')

        user.user_permissions.add(Permission.objects.get(codename='view_statistiques'))
        self.assertEqual(self.client.get(url).status_code, 200)

    def test_permission_remove_from_stats(self):
        from django.contrib.auth.models import Permission

        arrival = date.today() + timedelta(days=1)
        sejour = self.sejour(arrival, arrival + timedelta(days=4))
        user = User.objects.create_user(username='accueil', password='x', is_staff=True)
        user.user_permissions.add(*Permission.objects.filter(codename__in=['view_sejours', 'change_sejours']))
        self.client.force_login(user)
        url = reverse('viale_manager:viale_manager_sejours_change', args=[sejour.pk])
        data = {'confirmed': 'on', 'remove_from_stats': 'on', 'arrival_date': arrival.isoformat(),
                'departure_date': (arrival + timedelta(days=4)).isoformat(), 'price': '10'}

        self.assertNotContains(self.client.get(url), 'etirer des statistiques')
        changelist = self.client.get(reverse('viale_manager:viale_manager_sejours_changelist'))
        self.assertNotContains(changelist, 'remove_from_stats')
        self.client.post(url, data)
        sejour.refresh_from_db()
        self.assertFalse(sejour.remove_from_stats)

        user.user_permissions.add(Permission.objects.get(codename='change_remove_from_stats'))
        user = User.objects.get(pk=user.pk)  # vide le cache des permissions
        self.client.force_login(user)
        self.assertContains(self.client.get(url), 'name="remove_from_stats"')
        self.assertEqual(self.client.post(url, data).status_code, 302)
        sejour.refresh_from_db()
        self.assertTrue(sejour.remove_from_stats)

@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class PagesAdminPermissionsTests(TestCase):
    """Les vues maison de l'admin Viale demandent la permission du modèle, pas seulement ``is_staff``."""

    def setUp(self):
        from viale_manager.models import MaisonneesPlanning

        self.r = _reservation()
        self.planning = MaisonneesPlanning.objects.create(begin=date(2026, 7, 1), end=date(2026, 7, 31))
        self.staff = User.objects.create_user(username='accueil', password='x', is_staff=True)
        self.client.force_login(self.staff)

    def test_refus_sans_permission_puis_acces(self):
        from django.contrib.auth.models import Permission

        get = lambda name, *args: self.client.get(reverse(f'viale_manager:viale_manager_{name}', args=args))
        post = lambda name, *args: self.client.post(reverse(f'viale_manager:viale_manager_{name}', args=args))
        cas = [
            ('view_sejours', lambda: get('calendrier')),
            ('view_sejours', lambda: get('calendrier_events')),
            ('view_sejours', lambda: get('calendrier_resources')),
            ('view_sejours', lambda: get('presences')),
            ('view_maisonneesplanning', lambda: get('maisonnees', self.planning.pk)),
            ('add_maisonneesplanning', lambda: post('maisonnees_create')),
            ('change_maisonneesplanning', lambda: post('maisonnees_houses', self.planning.pk)),
            ('change_maisonneesplanning', lambda: post('maisonnees_reset', self.planning.pk)),
            ('change_assignationsmaisonnees', lambda: post('maisonnees_assign', self.planning.pk)),
            ('add_reservations', lambda: post('reservation_create_link')),
            ('change_reservations', lambda: post('reservation_toggle_link_sent', self.r.pk)),
            ('change_reservations', lambda: post('reservation_send_link', self.r.pk)),
            ('delete_reservations', lambda: post('reservation_delete', self.r.pk)),
        ]
        for codename, requete in cas:
            with self.subTest(codename=codename):
                self.assertEqual(requete().status_code, 403)
        self.assertTrue(Reservations.objects.filter(pk=self.r.pk).exists())

        self.staff.user_permissions.add(*Permission.objects.filter(codename__in={c for c, _ in cas}))
        for codename, requete in cas:
            with self.subTest(codename=codename):
                self.assertNotEqual(requete().status_code, 403)
        self.assertFalse(Reservations.objects.filter(pk=self.r.pk).exists())

    def test_widget_reservations_selon_les_permissions(self):
        from django.contrib.auth.models import Permission

        def boutons():
            html = self.client.get(reverse('viale_manager:index')).content.decode()
            urls = {
                'liste': 'Liens de réservation',
                'creer': reverse('viale_manager:viale_manager_reservation_create_link'),
                'basculer': reverse('viale_manager:viale_manager_reservation_toggle_link_sent', args=[self.r.pk]),
                'supprimer': reverse('viale_manager:viale_manager_reservation_delete', args=[self.r.pk]),
            }
            return {nom for nom, url in urls.items() if url in html}

        self.assertEqual(boutons(), set())
        self.staff.user_permissions.add(Permission.objects.get(codename='view_reservations'))
        self.assertEqual(boutons(), {'liste'})
        self.staff.user_permissions.add(*Permission.objects.filter(
            codename__in=['add_reservations', 'change_reservations', 'delete_reservations'],
        ))
        self.assertEqual(boutons(), {'liste', 'creer', 'basculer', 'supprimer'})

    def test_widget_reservation_confirmee_par_la_premiere_personne(self):
        from django.contrib.auth.models import Permission
        from django.utils import timezone

        self.staff.user_permissions.add(Permission.objects.get(codename='view_reservations'))
        jour = date.today()
        self.r.confirmed_at = timezone.now()
        self.r.save()
        for prenom in ('Jean', 'Anne'):
            Sejours.objects.create(
                reservation=self.r, visitor=Visitors.objects.create(nom='Dupont', prenom=prenom, confirmed=False),
                arrival_date=jour, departure_date=jour + timedelta(days=1), price=20,
                confirmed=True, remove_from_stats=False,
            )
        html = self.client.get(reverse('viale_manager:index')).content.decode()
        self.assertIn('Confirmée par Jean Dupont', html)
        self.assertNotIn('Anne Dupont', html)

    def test_menu_masque_sans_permission(self):
        resp = self.client.get(reverse('viale_manager:index'))
        for name in ('calendrier', 'presences', 'maisonnees_index', 'statistiques'):
            self.assertNotContains(resp, f'href="{reverse(f"viale_manager:viale_manager_{name}")}"')


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class MaisonneesTests(TestCase):

    def setUp(self):
        from viale_manager.models import Houses, MaisonneesPlanning

        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        self.h1 = Houses.objects.create(name='Tilleul', community=True)
        self.h2 = Houses.objects.create(name='Chêne', community=True)
        self.begin = date.today()
        self.planning = MaisonneesPlanning.objects.create(begin=self.begin, end=self.begin + timedelta(days=6))
        self.planning.set_houses([self.h1, self.h2])
        r = _reservation()
        v = Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=False)
        self.present = Sejours.objects.create(reservation=r, visitor=v, arrival_date=self.begin + timedelta(days=2))
        self.absent = Sejours.objects.create(
            reservation=r, visitor=v, arrival_date=self.begin + timedelta(days=10),
            departure_date=self.begin + timedelta(days=12),
        )

    def test_prepare_synchronise_les_sejours(self):
        self.planning.prepare()
        self.planning.prepare()
        a = self.planning.assignationsmaisonnees_set.get()
        self.assertEqual((a.sejour_id, a.house_id), (self.present.id, None))

        self.present.arrival_date = self.begin + timedelta(days=20)
        self.present.save()
        self.planning.prepare()
        self.assertFalse(self.planning.assignationsmaisonnees_set.exists())

    def test_retirer_une_maison_remet_a_placer(self):
        self.planning.prepare()
        self.planning.assignationsmaisonnees_set.update(house=self.h1)
        self.planning.set_houses([self.h2])
        self.assertIsNone(self.planning.assignationsmaisonnees_set.get().house_id)

    def test_tableau_et_deplacement(self):
        url = reverse('viale_manager:viale_manager_maisonnees', args=[self.planning.id])
        resp = self.client.get(url)
        self.assertContains(resp, 'Jean Dupont')
        self.assertEqual([c[1] for c in resp.context['colonnes']], ['À placer', 'Chêne', 'Tilleul'])

        a = self.planning.assignationsmaisonnees_set.get()
        assign = reverse('viale_manager:viale_manager_maisonnees_assign', args=[self.planning.id])
        post = lambda house: self.client.post(assign, json.dumps({'assignation': a.id, 'house': house}),
                                              content_type='application/json')
        self.assertEqual(post(self.h1.id).status_code, 200)
        a.refresh_from_db()
        self.assertEqual(a.house_id, self.h1.id)
        self.assertEqual(post(None).status_code, 200)
        a.refresh_from_db()
        self.assertIsNone(a.house_id)

        from viale_manager.models import Houses
        hors_planning = Houses.objects.create(name='Grange', community=True)
        self.assertEqual(post(hors_planning.id).status_code, 400)

    def test_index_redirige_vers_le_planning_en_cours_et_creation(self):
        resp = self.client.get(reverse('viale_manager:viale_manager_maisonnees_index'))
        self.assertRedirects(resp, reverse('viale_manager:viale_manager_maisonnees', args=[self.planning.id]))

        resp = self.client.post(reverse('viale_manager:viale_manager_maisonnees_create'), {
            'begin': (self.begin + timedelta(days=7)).isoformat(),
            'end': (self.begin + timedelta(days=13)).isoformat(),
            'houses': [self.h1.id],
        })
        from viale_manager.models import MaisonneesPlanning
        nouveau = MaisonneesPlanning.objects.latest('id')
        self.assertRedirects(resp, reverse('viale_manager:viale_manager_maisonnees', args=[nouveau.id]))
        self.assertEqual(list(nouveau.houses.all()), [self.h1])


class CompteVisiteurTests(TestCase):

    def setUp(self):
        self.jean = Visitors.objects.create(nom='Dupont', prenom='Jean', email='famille@example.com', confirmed=False)
        Sejours.objects.create(reservation=_reservation(), visitor=self.jean,
                               arrival_date=date.today() + timedelta(days=3), departure_date=date.today() + timedelta(days=5))

    def demander_lien(self, email):
        import re

        mail.outbox.clear()
        resp = self.client.post(reverse('compte_inscription'), {'email': email}, follow=True)
        self.assertTemplateUsed(resp, 'viale_manager/compte/inscription_envoyee.html')
        if not mail.outbox:
            return None
        return re.search(r'http://testserver(/viale/compte/activer/[^/\s"]+/[^/\s"]+/)', mail.outbox[0].body).group(1)

    def activer(self, lien, password='Un-mot-de-passe-solide', **data):
        page = self.client.get(lien, follow=True)
        return self.client.post(page.request['PATH_INFO'], {'new_password1': password, 'new_password2': password, **data})

    def assertLienInvalide(self, lien):
        self.assertContains(self.client.get(lien, follow=True), 'Ce lien a expiré')

    def test_email_inconnu_meme_reponse_sans_mail(self):
        self.assertIsNone(self.demander_lien('inconnu@example.com'))

    def test_compte_en_attente_inactif_sans_mot_de_passe(self):
        from core.models import User

        self.demander_lien('famille@example.com')
        user = User.objects.get(username='famille@example.com')
        self.assertFalse(user.is_active)
        self.assertFalse(user.has_usable_password())

    def test_creation_du_compte(self):
        lien = self.demander_lien('Famille@Example.com')
        resp = self.activer(lien, visitor=self.jean.pk)
        self.assertRedirects(resp, reverse('compte'))

        self.jean.refresh_from_db()
        user = self.jean.user
        self.assertEqual((user.username, user.is_active, user.is_staff), ('famille@example.com', True, False))
        self.assertContains(self.client.get(reverse('compte')), 'Séjours en cours et à venir')
        self.client.logout()
        self.assertLienInvalide(lien)

    def test_email_secondaire(self):
        VisitorContacts.objects.create(visitor=self.jean, type='email', value='perso@example.com')
        self.activer(self.demander_lien('perso@example.com'), visitor=self.jean.pk)
        self.jean.refresh_from_db()
        self.assertEqual(self.jean.user.username, 'perso@example.com')

    def test_email_partage_choix_de_la_fiche(self):
        lea = Visitors.objects.create(nom='Dupont', prenom='Léa', email='famille@example.com', confirmed=False)
        lien = self.demander_lien('famille@example.com')
        self.assertContains(self.client.get(lien, follow=True), 'Plusieurs personnes utilisent cet email')

        self.activer(lien, visitor=lea.pk)
        lea.refresh_from_db()
        self.jean.refresh_from_db()
        self.assertIsNotNone(lea.user)
        self.assertIsNone(self.jean.user)

    def test_fiche_deja_liee_exclue(self):
        from core.models import User

        self.jean.user = User.objects.create_user(username='autre@example.com')
        self.jean.save()
        self.assertIsNone(self.demander_lien('famille@example.com'))

    def test_compte_desactive_ne_recoit_pas_de_lien(self):
        from core.models import User

        User.objects.create_user(username='famille@example.com', password='x', is_active=False)
        self.assertIsNone(self.demander_lien('famille@example.com'))

    def test_mot_de_passe_oublie(self):
        self.activer(self.demander_lien('famille@example.com'), visitor=self.jean.pk)
        self.client.logout()

        lien = self.demander_lien('famille@example.com')
        self.assertIn('nouveau mot de passe', mail.outbox[0].body)
        self.activer(lien, password='Autre-mot-de-passe-9')
        self.client.logout()
        self.assertLienInvalide(lien)

        connexion = reverse('compte_connexion')
        resp = self.client.post(connexion, {'username': 'FAMILLE@example.com', 'password': 'Autre-mot-de-passe-9'})
        self.assertRedirects(resp, reverse('compte'))

    def test_lien_falsifie_et_admin_interdite(self):
        self.assertLienInvalide(reverse('compte_activer', args=['xx', 'nimp']))
        self.activer(self.demander_lien('famille@example.com'), visitor=self.jean.pk)
        resp = self.client.get(reverse('viale_manager:index'))
        self.assertEqual(resp.status_code, 302)
        self.assertIn('login', resp.url)


class AccueilTests(TestCase):

    @override_config(VIALE_EMAIL='accueil@viale.test', VIALE_TELEPHONE='', VIALE_ADRESSE='Rue du Four 1')
    def test_page_d_accueil(self):
        resp = self.client.get('/')
        self.assertContains(resp, 'mailto:accueil@viale.test')
        self.assertContains(resp, 'Rue du Four 1')
        self.assertNotContains(resp, 'Téléphone')
        self.assertContains(resp, reverse('compte_inscription'))

    @override_config(VIALE_NOM_AFFICHE_VISITEURS='Nom de test du lieu')
    def test_nom_affiche_aux_visiteurs(self):
        resp = self.client.get('/')
        self.assertContains(resp, 'Nom de test du lieu', count=2)  # titre et pied de page
        self.assertNotContains(resp, 'Gallet')

    def test_visiteur_connecte_voit_mon_compte(self):
        from core.models import User

        user = User.objects.create_user(username='jean@example.com')
        Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=False, user=user)
        self.client.force_login(user)
        resp = self.client.get('/')
        self.assertContains(resp, reverse('compte'))
        self.assertNotContains(resp, reverse('compte_inscription'))

    def test_staff_sans_fiche(self):
        from core.models import User

        self.client.force_login(User.objects.create_user(username='staff', is_staff=True))
        self.assertContains(self.client.get('/'), reverse('compte_inscription'))


class EnvoiTests(TestCase):

    def test_echec_journalise_ou_leve(self):
        from smtplib import SMTPException
        from unittest import mock

        from django.core.mail import EmailMessage

        from viale_manager.mailing import _send

        msg = EmailMessage(subject='Sujet', body='x', to=['a@example.com'])
        with mock.patch.object(EmailMessage, 'send', side_effect=SMTPException('panne')):
            with self.assertLogs('viale_manager.mailing', 'ERROR') as logs:
                self.assertEqual(_send(msg), 0)
            self.assertIn('a@example.com', logs.output[0])
            with self.assertRaises(SMTPException):
                _send(msg, silent=False)


class AnciensLiensTests(TestCase):

    def test_liens_laravel_rediriges_vers_le_formulaire(self):
        token = uuid.uuid4()
        attendu = reverse('reservation_form', args=[token])
        for chemin in (f'/confirmation/{token}', f'/confirmed/{token}', f'/confirmation/{token}/'):
            self.assertRedirects(self.client.get(chemin), attendu, fetch_redirect_response=False)
        self.assertEqual(self.client.get('/confirmation/pas-un-token').status_code, 404)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class CompteAttribueTests(TestCase):

    def setUp(self):
        self.visitor = Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=False)
        self.compte = User.objects.create_user(username='jean@example.com')
        self.url = reverse('viale_manager:viale_manager_visitors_change', args=[self.visitor.pk])

    def post(self):
        return self.client.post(self.url, {
            'nom': 'Dupont', 'prenom': 'Jean', 'confirmed': '', 'user': self.compte.pk,
            'contacts-TOTAL_FORMS': 0, 'contacts-INITIAL_FORMS': 0,
            'contacts-MIN_NUM_FORMS': 0, 'contacts-MAX_NUM_FORMS': 1000,
        })

    def test_equipe_ne_peut_pas_changer_le_compte(self):
        from django.contrib.auth.models import Permission

        staff = User.objects.create_user(username='accueil', password='x', is_staff=True)
        staff.user_permissions.add(*Permission.objects.filter(codename__in=['view_visitors', 'change_visitors']))
        self.client.force_login(staff)
        self.assertNotContains(self.client.get(self.url), 'name="user"')

        self.assertEqual(self.post().status_code, 302)
        self.visitor.refresh_from_db()
        self.assertIsNone(self.visitor.user)

    def test_superuser_peut_changer_le_compte(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.assertContains(self.client.get(self.url), 'name="user"')
        self.assertEqual(self.post().status_code, 302)
        self.visitor.refresh_from_db()
        self.assertEqual(self.visitor.user, self.compte)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
@override_config(VIALE_EMAIL='accueil@viale.test')
class EnvoiEmailVisiteursTests(TestCase):

    def setUp(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.url = reverse('viale_manager:viale_manager_visitors_changelist')
        mk = lambda prenom, email: Visitors.objects.create(nom='Dupont', prenom=prenom, email=email, confirmed=False).pk
        self.pks = [mk('Jean', 'famille@example.com'), mk('Léa', 'Famille@example.com '), mk('Paul', None),
                    mk('Anne', 'anne@example.com')]

    def test_envoi(self):
        base = {'action': 'envoyer_email', '_selected_action': self.pks}
        resp = self.client.post(self.url, base)
        self.assertTemplateUsed(resp, 'viale_manager/admin/visitors_email.html')
        self.assertContains(resp, '2 adresse(s)')
        self.assertEqual(len(mail.outbox), 0)

        resp = self.client.post(self.url, {**base, 'apply': '1', 'sujet': 'Bonjour',
                                           'message': 'Ligne 1\nLigne <2>'}, follow=True)
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ['anne@example.com', 'famille@example.com'])
        msg = mail.outbox[0]
        self.assertEqual((msg.subject, msg.reply_to), ('Bonjour', ['accueil@viale.test']))
        self.assertIn('Ligne 1<br>Ligne &lt;2&gt;', msg.alternatives[0].content)
        self.assertContains(resp, 'Email envoyé à 2 adresse(s)')
        self.assertContains(resp, '1 visiteur(s) sans email')

    def test_sujet_obligatoire(self):
        resp = self.client.post(self.url, {'action': 'envoyer_email', '_selected_action': self.pks,
                                           'apply': '1', 'sujet': '', 'message': 'x'})
        self.assertTemplateUsed(resp, 'viale_manager/admin/visitors_email.html')
        self.assertEqual(len(mail.outbox), 0)


@override_config(VIALE_LIEN_VALIDITE_JOURS=60)
class PeremptionLienTests(TestCase):

    def reservation(self, age_jours, **kwargs):
        from django.utils import timezone

        r = _reservation(**kwargs)
        Reservations.objects.filter(pk=r.pk).update(created_at=timezone.now() - timedelta(days=age_jours))
        r.refresh_from_db()
        return r

    def test_lien_non_confirme_expire(self):
        r = self.reservation(61)
        url = reverse('reservation_form', args=[r.link_token])
        self.assertTrue(r.lien_expire)
        self.assertContains(self.client.get(url), 'a expiré')
        self.assertEqual(self.client.post(url, '{}', content_type='application/json').status_code, 403)
        recherche = reverse('reservation_visitor_search', args=[r.link_token])
        self.assertEqual(self.client.get(recherche, {'q': 'x@example.com'}).json(), [])

    def test_lien_recent_ou_confirme_valable(self):
        from django.utils import timezone

        self.assertFalse(self.reservation(59).lien_expire)
        self.assertFalse(self.reservation(400, confirmed_at=timezone.now()).lien_expire)

    @override_config(VIALE_LIEN_VALIDITE_JOURS=90)
    def test_duree_reglable(self):
        self.assertFalse(self.reservation(61).lien_expire)

    @override_settings(STORAGES={
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
    })
    def test_envoi_du_lien_le_renouvelle(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        r = self.reservation(61, contact_email='contact@example.com')
        self.assertContains(self.client.get(reverse('viale_manager:index')), 'Lien expiré')

        self.client.post(reverse('viale_manager:viale_manager_reservation_send_link', args=[r.id]))
        r.refresh_from_db()
        self.assertFalse(r.lien_expire)


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class PlacementTests(TestCase):
    """Placement d'un séjour en chambre, avec les autres occupants sur la période."""

    def setUp(self):
        from viale_manager.models import Houses, Rooms

        self.admin = User.objects.create_superuser(username='admin', email='a@example.com', password='x')
        self.client.force_login(self.admin)
        self.maison = Houses.objects.create(name='Tilleul', community=False)
        self.chambre = Rooms.objects.create(name='Ch. 1', house=self.maison, beds=2)
        self.solo = Rooms.objects.create(name='Ch. 2', house=self.maison, beds=1)
        self.d = date.today() + timedelta(days=10)
        self.sejour = self.creer('Jean', self.d, self.d + timedelta(days=10))

    def creer(self, prenom, arrivee, depart, room=None):
        visiteur = Visitors.objects.create(nom='Dupont', prenom=prenom, confirmed=False)
        return Sejours.objects.create(
            reservation=_reservation(), visitor=visiteur, arrival_date=arrivee,
            departure_date=depart, room=room, confirmed=True,
        )

    def url(self, sejour=None):
        return reverse('viale_manager:viale_manager_placement', args=[(sejour or self.sejour).id])

    def chambres(self, resp):
        return {c['room'].name: c for maison in resp.context['maisons'] for c in maison['chambres']}

    def test_action_de_ligne_mene_a_la_page(self):
        resp = self.client.get(
            reverse('viale_manager:viale_manager_sejours_action_placer', args=[self.sejour.id]),
            headers={'Referer': '/accueil/viale_manager/sejours/?periode=futures'},
        )
        self.assertRedirects(resp, self.url() + '?next=%2Faccueil%2Fviale_manager%2Fsejours%2F%3Fperiode%3Dfutures',
                             fetch_redirect_response=False)
        self.assertContains(self.client.get(self.url()), 'Tilleul')

    def test_libelles_des_occupants(self):
        d = self.d
        self.creer('Tout', d - timedelta(days=5), d + timedelta(days=12), self.chambre)
        self.creer('Debut', d - timedelta(days=2), d + timedelta(days=3), self.chambre)
        self.creer('Fin', d + timedelta(days=4), None, self.solo)
        self.creer('Milieu', d + timedelta(days=2), d + timedelta(days=5), self.solo)
        # Ne croisent pas le séjour : départ le jour de l'arrivée, arrivée le jour du départ.
        self.creer('Avant', d - timedelta(days=3), d, self.chambre)
        self.creer('Apres', d + timedelta(days=10), d + timedelta(days=12), self.chambre)

        chambres = self.chambres(self.client.get(self.url()))
        libelles = {o['sejour'].visitor.prenom: o['libelle']
                    for c in chambres.values() for o in c['occupants']}
        fmt = lambda j: (d + timedelta(days=j)).strftime('%d/%m')
        self.assertEqual(libelles, {
            'Tout': 'Tout le séjour',
            'Debut': f'Début de séjour → {fmt(3)}',
            'Fin': f'{fmt(4)} → fin de séjour',
            'Milieu': f'{fmt(2)} → {fmt(5)}',
        })

    def test_chambre_complete_signalee(self):
        d = self.d
        self.creer('A', d - timedelta(days=1), d + timedelta(days=5), self.chambre)
        self.creer('B', d + timedelta(days=3), d + timedelta(days=8), self.chambre)
        chambres = self.chambres(self.client.get(self.url()))
        self.assertEqual(chambres['Ch. 1']['complet'], [(d + timedelta(days=3), d + timedelta(days=5))])
        self.assertEqual(chambres['Ch. 2']['complet'], [])

    def test_sejour_sans_depart_voit_tous_les_occupants_a_venir(self):
        sejour = self.creer('Long', self.d, None)
        self.creer('Loin', self.d + timedelta(days=90), self.d + timedelta(days=95), self.solo)
        resp = self.client.get(self.url(sejour))
        self.assertEqual(len(self.chambres(resp)['Ch. 2']['occupants']), 1)
        self.assertContains(resp, 'Départ indéterminé')

    def test_reperes_lisibles_sur_un_long_sejour(self):
        court = self.client.get(self.url()).context['reperes']
        self.assertEqual([r['jour'] for r in court], [self.d, self.d + timedelta(days=7)])

        long = self.creer('Long', date(2027, 1, 10), date(2028, 3, 20))
        reperes = self.client.get(self.url(long)).context['reperes']
        self.assertLessEqual(len(reperes), 10)
        self.assertTrue(all(r['jour'].day == 1 for r in reperes))
        self.assertTrue(all(r['gauche'] < 94 for r in reperes))
        self.assertEqual(reperes[0]['libelle'], 'fév. 2027')

    def test_placer_le_sejour(self):
        resp = self.client.post(self.url(), {'room': self.solo.id, 'next': '/accueil/viale_manager/sejours/?periode=futures'})
        self.assertRedirects(resp, '/accueil/viale_manager/sejours/?periode=futures', fetch_redirect_response=False)
        self.sejour.refresh_from_db()
        self.assertEqual(self.sejour.room, self.solo)

    def test_placer_dans_une_chambre_complete_reste_possible(self):
        self.creer('A', self.d, self.d + timedelta(days=10), self.solo)
        self.client.post(self.url(), {'room': self.solo.id})
        self.sejour.refresh_from_db()
        self.assertEqual(self.sejour.room, self.solo)

    def test_retirer_de_la_chambre(self):
        self.assertNotContains(self.client.get(self.url()), 'Retirer de la chambre')
        self.sejour.room = self.solo
        self.sejour.save()
        self.assertContains(self.client.get(self.url()), 'Retirer de la chambre')

        resp = self.client.post(self.url(), {'retirer': '1', 'next': '/accueil/viale_manager/sejours/'})
        self.assertRedirects(resp, '/accueil/viale_manager/sejours/', fetch_redirect_response=False)
        self.sejour.refresh_from_db()
        self.assertIsNone(self.sejour.room)

    def test_next_externe_ignore(self):
        resp = self.client.post(self.url(), {'room': self.solo.id, 'next': 'https://ailleurs.example/'})
        self.assertRedirects(resp, reverse('viale_manager:viale_manager_sejours_changelist'), fetch_redirect_response=False)

    def test_permission_modifier_requise(self):
        from django.contrib.auth.models import Permission

        staff = User.objects.create_user(username='accueil', password='x', is_staff=True)
        staff.user_permissions.add(Permission.objects.get(codename='view_sejours'))
        self.client.force_login(staff)
        self.assertEqual(self.client.get(self.url()).status_code, 403)
        self.assertEqual(self.client.post(self.url(), {'room': self.solo.id}).status_code, 403)
        self.sejour.refresh_from_db()
        self.assertIsNone(self.sejour.room)


@override_config(VIALE_EMAIL='accueil@viale.test', VIALE_AUTO_ENREGISTREMENT_MAX_PRESENTS=3,
                 VIALE_AUTO_ENREGISTREMENT_VALIDATION=False)
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class AutoEnregistrementTests(TestCase):
    """Un visiteur avec un compte enregistre lui-même son séjour."""

    def setUp(self):
        self.profile = Profiles.objects.create(name='Standard', price=20, is_default=True, remarques='')
        self.user = User.objects.create_user(username='jean@example.com', password='x')
        self.jean = Visitors.objects.create(
            nom='Dupont', prenom='Jean', email='jean@example.com', phone='0470', confirmed=True,
            user=self.user, auto_enregistrement=True,
        )
        self.client.force_login(self.user)
        self.d = date.today() + timedelta(days=10)
        self.url = reverse('compte_reserver')

    def poster(self, arrivee=0, depart=7, **data):
        return self.client.post(self.url, {
            'arrival_date': (self.d + timedelta(days=arrivee)).isoformat(),
            'departure_date': (self.d + timedelta(days=depart)).isoformat(),
            'profile': self.profile.id, 'remarques': 'Végétarien', **data,
        })

    def autre_sejour(self, arrivee, depart):
        visiteur = Visitors.objects.create(nom='Autre', prenom='Personne', confirmed=False)
        return Sejours.objects.create(
            reservation=_reservation(), visitor=visiteur, arrival_date=self.d + timedelta(days=arrivee),
            departure_date=None if depart is None else self.d + timedelta(days=depart),
        )

    def test_bouton_dans_mon_compte_selon_le_droit(self):
        self.assertContains(self.client.get(reverse('compte')), self.url)
        self.jean.auto_enregistrement = False
        self.jean.save()
        self.assertNotContains(self.client.get(reverse('compte')), self.url)
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.assertEqual(self.poster().status_code, 403)
        self.assertFalse(Sejours.objects.exists())

    def test_anonyme_renvoye_a_la_connexion(self):
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), f"{reverse('compte_connexion')}?next={self.url}",
                             fetch_redirect_response=False)

    def test_compte_sans_fiche_visiteur(self):
        self.client.force_login(User.objects.create_user(username='seul@example.com'))
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_enregistrement_confirme_directement(self):
        page = self.client.get(self.url)
        self.assertContains(page, 'Jean')
        self.assertContains(page, 'jean@example.com')

        resp = self.poster()
        self.assertRedirects(resp, reverse('compte'), fetch_redirect_response=False)
        sejour = Sejours.objects.get()
        self.assertEqual(sejour.visitor, self.jean)
        self.assertTrue(sejour.confirmed)
        self.jean.refresh_from_db()
        self.assertTrue(self.jean.confirmed)
        self.assertEqual((sejour.arrival_date, sejour.departure_date, sejour.price),
                         (self.d, self.d + timedelta(days=7), 20))
        r = sejour.reservation
        self.assertEqual((r.contact_email, r.contact_phone, r.remarques_visiteur), ('jean@example.com', '0470', 'Végétarien'))
        self.assertIsNotNone(r.confirmed_at)
        self.assertFalse(r.authorize_edition)
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ['accueil@viale.test', 'jean@example.com'])
        self.assertContains(self.client.get(reverse('compte')), 'Séjour enregistré')

    @override_config(VIALE_AUTO_ENREGISTREMENT_VALIDATION=True)
    def test_demande_a_valider_puis_validee_par_l_accueil(self):
        self.poster()
        sejour = Sejours.objects.get()
        self.assertFalse(sejour.confirmed)
        sujets = {m.to[0]: m.subject for m in mail.outbox}
        self.assertIn('à valider', sujets['accueil@viale.test'])
        self.assertIn('reçue', sujets['jean@example.com'])
        self.assertContains(self.client.get(reverse('compte')), 'en attente de validation')

        mail.outbox.clear()
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.client.post(reverse('viale_manager:viale_manager_sejours_changelist') + '?periode=futures', {
            'action': 'valider_demandes', '_selected_action': [sejour.id],
        })
        sejour.refresh_from_db()
        self.assertTrue(sejour.confirmed)
        self.assertEqual([m.to for m in mail.outbox], [['jean@example.com']])
        self.assertIn('confirmé', mail.outbox[0].subject)

    @override_config(VIALE_AUTO_ENREGISTREMENT_MAX_PRESENTS=0)
    def test_ferme_quand_la_limite_vaut_zero(self):
        self.assertContains(self.client.get(self.url), "pas ouvert")
        resp = self.poster()
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Sejours.objects.exists())

    def test_limite_de_presents_nuit_par_nuit(self):
        self.autre_sejour(-5, 3)    # présent les 3 premières nuits
        self.autre_sejour(2, None)  # présent à partir de la 3e nuit, sans départ
        self.autre_sejour(-3, 0)    # part le jour de l'arrivée : ne compte pas
        resp = self.poster()        # nuit 2 : 2 autres + Jean = 3, limite 3
        self.assertRedirects(resp, reverse('compte'), fetch_redirect_response=False)

        Sejours.objects.filter(visitor=self.jean).delete()
        self.autre_sejour(1, 4)     # nuits 2 et 3 : 3 autres
        resp = self.poster()
        self.assertContains(resp, 'La Viale est complète la nuit du')
        self.assertFalse(Sejours.objects.filter(visitor=self.jean).exists())

    def test_email_du_compte_si_la_fiche_n_en_a_pas(self):
        self.jean.email = None
        self.jean.save()
        self.user.email = 'compte@example.com'
        self.user.save()
        self.poster()
        self.assertEqual(Sejours.objects.get().reservation.contact_email, 'compte@example.com')
        self.assertIn(['compte@example.com'], [m.to for m in mail.outbox])

    def test_impossible_d_enregistrer_quelqu_un_d_autre(self):
        autre = Visitors.objects.create(nom='Martin', prenom='Paul', confirmed=False)
        self.poster(visitor=autre.id, nom='Martin', prenom='Paul')
        self.assertEqual(Sejours.objects.get().visitor, self.jean)
        self.assertFalse(Sejours.objects.filter(visitor=autre).exists())

    def test_dates_invalides(self):
        self.assertContains(self.poster(depart=0), 'La date de départ doit être après')
        resp = self.client.post(self.url, {
            'arrival_date': (date.today() - timedelta(days=1)).isoformat(),
            'departure_date': self.d.isoformat(), 'profile': self.profile.id,
        })
        self.assertContains(resp, 'passé')
        self.assertFalse(Sejours.objects.exists())

    def test_chevauchement_avec_son_propre_sejour(self):
        self.poster()
        self.assertContains(self.poster(arrivee=5, depart=9), 'déjà un séjour')
        self.assertEqual(Sejours.objects.count(), 1)


@override_config(VIALE_EMAIL='accueil@viale.test', VIALE_AUTO_ENREGISTREMENT_MAX_PRESENTS=10,
                 VIALE_AUTO_ENREGISTREMENT_VALIDATION=True)
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class DemandesAValiderTests(TestCase):
    """L'accueil repère, valide ou refuse les séjours demandés par les visiteurs."""

    def setUp(self):
        profile = Profiles.objects.create(name='Standard', price=20, is_default=True, remarques='')
        user = User.objects.create_user(username='jean@example.com', password='x')
        self.jean = Visitors.objects.create(nom='Dupont', prenom='Jean', email='jean@example.com',
                                            confirmed=True, user=user, auto_enregistrement=True)
        self.client.force_login(user)
        self.d = date.today() + timedelta(days=10)
        self.client.post(reverse('compte_reserver'), {
            'arrival_date': self.d.isoformat(), 'departure_date': (self.d + timedelta(days=5)).isoformat(),
            'profile': profile.id,
        })
        self.demande = Sejours.objects.get()
        self.confirme = Sejours.objects.create(
            reservation=_reservation(), visitor=Visitors.objects.create(nom='Martin', prenom='Paul', confirmed=False),
            arrival_date=self.d, departure_date=self.d + timedelta(days=2), confirmed=True,
        )
        # Non confirmé mais saisi par l'accueil : ce n'est pas une demande.
        self.non_demande = Sejours.objects.create(
            reservation=_reservation(), visitor=Visitors.objects.create(nom='Durand', prenom='Luc', confirmed=False),
            arrival_date=self.d, departure_date=self.d + timedelta(days=2), confirmed=False,
        )
        self.mail_viale = next(m for m in mail.outbox if m.to == ['accueil@viale.test'])
        mail.outbox.clear()
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        self.liste = reverse('viale_manager:viale_manager_sejours_changelist')

    def action(self, nom, sejour, **data):
        url = reverse(f'viale_manager:viale_manager_sejours_action_{nom}', args=[sejour.id])
        fiche = reverse('viale_manager:viale_manager_sejours_change', args=[sejour.id])
        return self.client.post(url, {'_form_submitted': 'on', **data}, headers={'Referer': fiche})

    def fiche(self, sejour):
        return self.client.get(reverse('viale_manager:viale_manager_sejours_change', args=[sejour.id]))

    def test_filtre_et_encadre(self):
        resp = self.client.get(self.liste + '?periode=demandes')
        self.assertEqual(list(resp.context['cl'].queryset), [self.demande])
        for url in (self.liste, reverse('viale_manager:index')):
            page = self.client.get(url)
            self.assertContains(page, '1 demande de séjour à valider')
            self.assertContains(page, '?periode=demandes')

    def test_pas_d_encadre_sans_demande(self):
        self.demande.delete()
        self.assertNotContains(self.client.get(reverse('viale_manager:index')), 'à valider')

    def test_email_a_la_viale_mene_aux_demandes(self):
        self.assertIn('?periode=demandes', self.mail_viale.alternatives[0][0])

    def test_valider_une_demande(self):
        resp = self.action('valider', self.demande)
        self.assertEqual(resp.headers['HX-Redirect'],
                         reverse('viale_manager:viale_manager_sejours_change', args=[self.demande.id]))
        self.demande.refresh_from_db()
        self.assertTrue(self.demande.confirmed)
        self.assertEqual([m.to for m in mail.outbox], [['jean@example.com']])
        self.assertIn('confirmé', mail.outbox[0].subject)

    def test_refuser_une_demande(self):
        reservation_id = self.demande.reservation_id
        resp = self.action('refuser', self.demande, motif='Complet pour un groupe.')
        self.assertEqual(resp.headers['HX-Redirect'], self.liste + '?periode=demandes')
        self.assertFalse(Sejours.objects.filter(pk=self.demande.pk).exists())
        self.assertFalse(Reservations.objects.filter(pk=reservation_id).exists())
        self.assertEqual([m.to for m in mail.outbox], [['jean@example.com']])
        self.assertIn('refusée', mail.outbox[0].subject)
        self.assertIn('Complet pour un groupe.', mail.outbox[0].body)

    def test_actions_sur_la_fiche_d_une_demande_seulement(self):
        self.assertContains(self.fiche(self.demande), 'Valider la demande')
        self.assertContains(self.fiche(self.demande), 'Refuser la demande')
        for sejour in (self.confirme, self.non_demande):
            self.assertNotContains(self.fiche(sejour), 'Valider la demande')
            self.assertNotContains(self.fiche(sejour), 'Refuser la demande')
        self.assertNotContains(self.client.get(self.liste), 'action_valider')

    def test_actions_refusees_hors_demande(self):
        for sejour in (self.confirme, self.non_demande):
            self.action('valider', sejour)
            self.action('refuser', sejour)
        self.assertTrue(Sejours.objects.filter(pk=self.confirme.pk).exists())
        self.non_demande.refresh_from_db()
        self.assertFalse(self.non_demande.confirmed)
        self.assertEqual(mail.outbox, [])

    def test_fiche_confirme_en_lecture_seule_et_lien_vers_le_tableau(self):
        page = self.fiche(self.demande)
        self.assertNotIn('confirmed', page.context['adminform'].form.fields)
        self.assertIn('room', page.context['adminform'].form.fields)
        placement = reverse('viale_manager:viale_manager_placement', args=[self.demande.id])
        self.assertContains(page, f'href="{placement}?next=')


@override_config(VIALE_EMAIL='accueil@viale.test')
@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class ChangementDatesTests(TestCase):
    """Un visiteur demande de nouvelles dates pour un séjour à venir ; l'accueil valide ou refuse."""

    def setUp(self):
        self.user = User.objects.create_user(username='jean@example.com', password='x')
        self.jean = Visitors.objects.create(nom='Dupont', prenom='Jean', email='jean@example.com',
                                            confirmed=True, user=self.user)
        self.d = date.today() + timedelta(days=10)
        self.sejour = Sejours.objects.create(
            reservation=_reservation(contact_email='groupe@example.com'), visitor=self.jean,
            arrival_date=self.d, departure_date=self.d + timedelta(days=5), confirmed=True,
        )
        self.url = reverse('compte_changer_dates', args=[self.sejour.id])
        self.client.force_login(self.user)

    def demander(self, arrivee=2, depart=8, sejour=None, **data):
        url = reverse('compte_changer_dates', args=[sejour.id]) if sejour else self.url
        return self.client.post(url, {
            'arrival_date': (self.d + timedelta(days=arrivee)).isoformat(),
            'departure_date': (self.d + timedelta(days=depart)).isoformat(), **data,
        })

    def action(self, nom, **data):
        admin, _ = User.objects.get_or_create(username='admin', defaults={'is_staff': True, 'is_superuser': True})
        self.client.force_login(admin)
        url = reverse(f'viale_manager:viale_manager_sejours_action_{nom}', args=[self.sejour.id])
        return self.client.post(url, {'_form_submitted': 'on', **data})

    def test_lien_seulement_sur_les_sejours_a_venir(self):
        passe = Sejours.objects.create(
            reservation=_reservation(), visitor=self.jean, arrival_date=date.today() - timedelta(days=3),
            departure_date=date.today() + timedelta(days=1),
        )
        page = self.client.get(reverse('compte'))
        self.assertContains(page, self.url)
        self.assertNotContains(page, reverse('compte_changer_dates', args=[passe.id]))
        self.assertEqual(self.client.get(reverse('compte_changer_dates', args=[passe.id])).status_code, 404)

    def test_pas_sur_le_sejour_d_un_autre(self):
        self.client.force_login(User.objects.create_user(username='paul@example.com'))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        paul = Visitors.objects.create(nom='Martin', prenom='Paul', confirmed=True,
                                       user=User.objects.create_user(username='paul2@example.com'))
        self.client.force_login(paul.user)
        self.assertEqual(self.demander().status_code, 404)
        self.sejour.refresh_from_db()
        self.assertFalse(self.sejour.changement_en_attente)

    def test_demande_enregistree_et_viale_prevenue(self):
        resp = self.demander(motif='Train annulé')
        self.assertRedirects(resp, reverse('compte'), fetch_redirect_response=False)
        self.sejour.refresh_from_db()
        self.assertEqual(self.sejour.arrival_date, self.d)
        self.assertEqual((self.sejour.arrivee_demandee, self.sejour.depart_demande, self.sejour.motif_changement),
                         (self.d + timedelta(days=2), self.d + timedelta(days=8), 'Train annulé'))
        self.assertEqual([m.to for m in mail.outbox], [['accueil@viale.test']])
        self.assertEqual(mail.outbox[0].reply_to, ['jean@example.com'])
        self.assertIn('Train annulé', mail.outbox[0].body)
        self.assertContains(self.client.get(reverse('compte')), 'Changement demandé')
        self.assertEqual(list(Sejours.objects.demandes()), [self.sejour])

    def test_dates_invalides(self):
        self.assertContains(self.demander(depart=2), 'La date de départ doit être après')
        self.assertContains(self.demander(arrivee=-11), 'passé')
        self.assertContains(self.demander(arrivee=0, depart=5), 'déjà les dates')
        Sejours.objects.create(reservation=_reservation(), visitor=self.jean,
                               arrival_date=self.d + timedelta(days=20), departure_date=self.d + timedelta(days=25))
        self.assertContains(self.demander(arrivee=3, depart=21), 'déjà un autre séjour')
        self.sejour.refresh_from_db()
        self.assertFalse(self.sejour.changement_en_attente)

    def test_valider_le_changement(self):
        self.demander()
        mail.outbox.clear()
        resp = self.action('valider_dates')
        self.assertEqual(resp.headers['HX-Redirect'],
                         reverse('viale_manager:viale_manager_sejours_change', args=[self.sejour.id]))
        self.sejour.refresh_from_db()
        self.assertEqual((self.sejour.arrival_date, self.sejour.departure_date),
                         (self.d + timedelta(days=2), self.d + timedelta(days=8)))
        self.assertFalse(self.sejour.changement_en_attente)
        self.assertEqual([m.to for m in mail.outbox], [['jean@example.com']])
        self.assertIn('accepté', mail.outbox[0].subject)

    def test_refuser_le_changement(self):
        self.demander()
        mail.outbox.clear()
        self.action('refuser_dates', motif='Maison complète.')
        self.sejour.refresh_from_db()
        self.assertEqual((self.sejour.arrival_date, self.sejour.departure_date), (self.d, self.d + timedelta(days=5)))
        self.assertFalse(self.sejour.changement_en_attente)
        self.assertEqual([m.to for m in mail.outbox], [['jean@example.com']])
        self.assertIn('refusé', mail.outbox[0].subject)
        self.assertIn('Maison complète.', mail.outbox[0].body)

    def test_annuler_le_sejour(self):
        self.assertContains(self.client.get(reverse('compte')), reverse('compte_annuler', args=[self.sejour.id]))
        url = reverse('compte_annuler', args=[self.sejour.id])
        page = self.client.get(url)
        self.assertContains(page, 'Voulez-vous vraiment annuler')
        self.assertContains(page, 'votre propre séjour')
        self.assertContains(self.client.get(self.url), 'votre propre séjour')
        self.assertTrue(Sejours.objects.filter(pk=self.sejour.pk).exists())
        reservation_id = self.sejour.reservation_id
        resp = self.client.post(url, {'message': 'Empêchement familial'})
        self.assertRedirects(resp, reverse('compte'), fetch_redirect_response=False)
        self.assertFalse(Sejours.objects.filter(pk=self.sejour.pk).exists())
        self.assertFalse(Reservations.objects.filter(pk=reservation_id).exists())
        mails = {m.to[0]: m for m in mail.outbox}
        self.assertEqual(sorted(mails), ['accueil@viale.test', 'jean@example.com'])
        self.assertIn('Empêchement familial', mails['accueil@viale.test'].body)
        self.assertNotIn('Empêchement familial', mails['jean@example.com'].body)
        self.assertIn('annulé', mails['jean@example.com'].subject)

    def test_annuler_garde_la_reservation_des_autres(self):
        autre = Sejours.objects.create(
            reservation=self.sejour.reservation, arrival_date=self.d,
            visitor=Visitors.objects.create(nom='Martin', prenom='Paul', confirmed=False),
        )
        self.client.post(reverse('compte_annuler', args=[self.sejour.id]), {'message': 'Malade'})
        self.assertFalse(Sejours.objects.filter(pk=self.sejour.pk).exists())
        self.assertTrue(Sejours.objects.filter(pk=autre.pk).exists())

    def test_annuler_sans_message_refuse(self):
        url = reverse('compte_annuler', args=[self.sejour.id])
        for data in ({}, {'message': '   '}):
            self.assertContains(self.client.post(url, data), 'Indiquez un message')
        self.assertTrue(Sejours.objects.filter(pk=self.sejour.pk).exists())
        self.assertEqual(mail.outbox, [])

    def test_annuler_impossible_hors_sejour_a_venir(self):
        passe = Sejours.objects.create(
            reservation=_reservation(), visitor=self.jean, arrival_date=date.today(),
            departure_date=date.today() + timedelta(days=1),
        )
        self.assertEqual(self.client.post(reverse('compte_annuler', args=[passe.id])).status_code, 404)
        self.client.force_login(User.objects.create_user(username='paul@example.com'))
        self.assertEqual(self.client.post(reverse('compte_annuler', args=[self.sejour.id])).status_code, 403)
        self.assertEqual(Sejours.objects.filter(visitor=self.jean).count(), 2)
        self.assertEqual(mail.outbox, [])

    def test_annuler_le_sejour_d_un_autre_visiteur(self):
        paul = Visitors.objects.create(nom='Martin', prenom='Paul', confirmed=True,
                                       user=User.objects.create_user(username='paul@example.com'))
        # Même réservation : un proche ou un membre du groupe n'annule pas non plus.
        Sejours.objects.create(reservation=self.sejour.reservation, visitor=paul, arrival_date=self.d)
        self.client.force_login(paul.user)
        self.assertEqual(self.client.get(reverse('compte_annuler', args=[self.sejour.id])).status_code, 404)
        self.assertEqual(self.client.post(reverse('compte_annuler', args=[self.sejour.id])).status_code, 404)
        self.assertTrue(Sejours.objects.filter(pk=self.sejour.pk).exists())
        self.assertEqual(mail.outbox, [])

    def test_anonyme_renvoye_a_la_connexion(self):
        self.client.logout()
        for url in (self.url, reverse('compte_annuler', args=[self.sejour.id])):
            self.assertRedirects(self.client.post(url), f"{reverse('compte_connexion')}?next={url}",
                                 fetch_redirect_response=False)
        self.sejour.refresh_from_db()
        self.assertFalse(self.sejour.changement_en_attente)
        self.assertEqual(mail.outbox, [])

    def test_boutons_seulement_avec_une_demande(self):
        self.client.force_login(User.objects.create_superuser(username='admin', password='x'))
        fiche = reverse('viale_manager:viale_manager_sejours_change', args=[self.sejour.id])
        self.assertNotContains(self.client.get(fiche), 'Valider le changement de dates')
        self.action('valider_dates')
        self.sejour.refresh_from_db()
        self.assertEqual(self.sejour.arrival_date, self.d)
        self.assertEqual(mail.outbox, [])
        self.client.force_login(self.user)
        self.demander()
        self.client.force_login(User.objects.get(username='admin'))
        page = self.client.get(fiche)
        self.assertContains(page, 'Valider le changement de dates')
        self.assertContains(page, 'Refuser le changement de dates')


@override_settings(STORAGES={
    'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
    'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
})
class VisiteursAutoEnregistrementEtVenuesTests(TestCase):
    """Permission dédiée à l'auto-enregistrement, modification en lot et filtre « venu au moins x fois »."""

    def setUp(self):
        from django.contrib.auth.models import Permission
        self.staff = User.objects.create_user(username='accueil', password='x', is_staff=True)
        self.staff.user_permissions.add(*Permission.objects.filter(codename__in=['view_visitors', 'change_visitors']))
        self.client.force_login(self.staff)
        self.liste = reverse('viale_manager:viale_manager_visitors_changelist')
        self.paul = Visitors.objects.create(nom='Martin', prenom='Paul', confirmed=True)
        self.luc = Visitors.objects.create(nom='Durand', prenom='Luc', confirmed=True)

    def donner_permission(self):
        from django.contrib.auth.models import Permission
        self.staff.user_permissions.add(Permission.objects.get(codename='change_auto_enregistrement'))

    def action(self, nom):
        return self.client.post(self.liste, {'action': nom, '_selected_action': [self.paul.id, self.luc.id]})

    def test_sans_permission_champ_en_lecture_seule_et_action_absente(self):
        fiche = self.client.get(reverse('viale_manager:viale_manager_visitors_change', args=[self.paul.id]))
        self.assertNotIn('auto_enregistrement', fiche.context['adminform'].form.fields)
        self.assertNotContains(self.client.get(self.liste), 'autoriser_auto_enregistrement')
        self.action('autoriser_auto_enregistrement')
        self.assertFalse(Visitors.objects.filter(auto_enregistrement=True).exists())

    def test_avec_permission_modification_en_lot(self):
        self.donner_permission()
        fiche = self.client.get(reverse('viale_manager:viale_manager_visitors_change', args=[self.paul.id]))
        self.assertIn('auto_enregistrement', fiche.context['adminform'].form.fields)
        self.action('autoriser_auto_enregistrement')
        self.assertEqual(Visitors.objects.filter(auto_enregistrement=True).count(), 2)
        self.action('retirer_auto_enregistrement')
        self.assertFalse(Visitors.objects.filter(auto_enregistrement=True).exists())

    def test_filtre_venu_au_moins_x_fois(self):
        passe = date.today() - timedelta(days=30)
        def sejour(visitor, debut, confirme=True):
            Sejours.objects.create(reservation=_reservation(), visitor=visitor, arrival_date=debut,
                                   departure_date=debut + timedelta(days=2), confirmed=confirme)
        sejour(self.paul, passe)
        sejour(self.paul, passe - timedelta(days=100))
        sejour(self.luc, passe)
        sejour(self.luc, date.today() + timedelta(days=10))  # pas encore venu
        sejour(self.luc, passe - timedelta(days=50), confirme=False)  # jamais confirmé

        def resultats(x):
            return set(self.client.get(self.liste, {'venues_min': x}).context['cl'].queryset)

        self.assertEqual(resultats(2), {self.paul})
        self.assertEqual(resultats(1), {self.paul, self.luc})
        self.assertEqual(resultats('abc'), {self.paul, self.luc})


class SejourPasseTests(TestCase):
    """Sur un séjour terminé, le visiteur voit le nom et le prénom des personnes croisées."""

    def setUp(self):
        self.user = User.objects.create_user(username='jean@example.com', password='x')
        self.jean = Visitors.objects.create(nom='Dupont', prenom='Jean', email='jean@example.com',
                                            confirmed=True, user=self.user)
        self.d = date.today() - timedelta(days=30)
        self.sejour = self.ajouter(self.jean, 0, 5)
        self.url = reverse('compte_sejour', args=[self.sejour.id])
        self.client.force_login(self.user)

    def ajouter(self, visitor, arrivee, depart, confirmed=True):
        return Sejours.objects.create(
            reservation=_reservation(), visitor=visitor, confirmed=confirmed,
            arrival_date=self.d + timedelta(days=arrivee),
            departure_date=None if depart is None else self.d + timedelta(days=depart),
        )

    def personne(self, prenom, **kwargs):
        return Visitors.objects.create(nom='Martin', prenom=prenom, confirmed=True,
                                       email=f'{prenom}@example.com', phone='0499', **kwargs)

    def test_lien_sur_les_sejours_passes_seulement(self):
        futur = Sejours.objects.create(reservation=_reservation(), visitor=self.jean,
                                       arrival_date=date.today() + timedelta(days=3))
        page = self.client.get(reverse('compte'))
        self.assertContains(page, f'href="{self.url}"')
        self.assertNotContains(page, f'href="{reverse("compte_sejour", args=[futur.id])}"')
        self.assertEqual(self.client.get(reverse('compte_sejour', args=[futur.id])).status_code, 404)

    def test_personnes_croisees(self):
        self.ajouter(self.personne('Avant'), -3, 1)          # nuit commune : la première
        self.ajouter(self.personne('Pendant'), 2, 3)
        self.ajouter(self.personne('Reste'), 4, None)        # pas encore de départ
        self.ajouter(self.personne('Parti'), -3, 0)          # part le jour de l'arrivée de Jean
        self.ajouter(self.personne('Arrive'), 5, 8)          # arrive le jour du départ de Jean
        self.ajouter(self.personne('Attente'), 1, 3, confirmed=False)
        supprime = self.personne('Supprime', deleted_at=date.today())
        self.ajouter(supprime, 1, 3)
        deux_fois = self.personne('Double')
        self.ajouter(deux_fois, 1, 2)
        self.ajouter(deux_fois, 3, 4)
        self.ajouter(self.jean, 1, 2)                         # lui-même n'apparaît pas
        Sejours.objects.create(reservation=_reservation(groupe=True, nom_groupe='Scouts'), confirmed=True,
                               visitor=self.personne('Groupe'), arrival_date=self.d, departure_date=self.d + timedelta(days=3))

        page = self.client.get(self.url)
        self.assertEqual([p['nom'] for p in page.context['personnes']], ['Avant M.', 'Double M.', 'Pendant M.', 'Reste M.'])
        self.assertNotContains(page, 'Martin')
        self.assertNotContains(page, 'Avant@example.com')
        self.assertNotContains(page, '0499')

    def test_aucune_personne(self):
        self.assertContains(self.client.get(self.url), 'Aucune autre personne')

    def test_liste_limitee(self):
        from unittest import mock
        for prenom in ['Anne', 'Bert', 'Carl']:
            self.ajouter(self.personne(prenom), 1, 3)
        with mock.patch('viale_manager.views.compte.LIMITE_PERSONNES_CROISEES', 3):
            page = self.client.get(self.url)
            self.assertFalse(page.context['autres'])
            self.assertNotContains(page, "et d'autres personnes")
            self.ajouter(self.personne('Dora'), 1, 3)
            page = self.client.get(self.url)
        self.assertEqual([p['nom'] for p in page.context['personnes']], ['Anne M.', 'Bert M.', 'Carl M.'])
        self.assertContains(page, "et d'autres personnes")

    def test_seulement_ses_propres_sejours(self):
        paul = self.personne('Paul', user=User.objects.create_user(username='paul@example.com'))
        self.client.force_login(paul.user)
        self.assertEqual(self.client.get(self.url).status_code, 404)
        self.client.force_login(User.objects.create_user(username='seul@example.com'))
        self.assertEqual(self.client.get(self.url).status_code, 403)
        self.client.logout()
        self.assertRedirects(self.client.get(self.url), f"{reverse('compte_connexion')}?next={self.url}",
                             fetch_redirect_response=False)


@override_config(VIALE_CONTACT_CROISES=True)
class ContactCroiseTests(TestCase):
    """Depuis un séjour passé, le visiteur écrit une fois à une personne croisée, sans voir son adresse."""

    def setUp(self):
        self.user = User.objects.create_user(username='jean@example.com', email='jean@example.com', password='x')
        self.jean = Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=True, user=self.user)
        self.anne = Visitors.objects.create(nom='Martin', prenom='Anne', email='anne@example.com', confirmed=True,
                                            date_de_naissance=date(1990, 4, 12), accepte_contact=True)
        debut = date.today() - timedelta(days=30)
        self.sejour = Sejours.objects.create(reservation=_reservation(), visitor=self.jean, confirmed=True,
                                             arrival_date=debut, departure_date=debut + timedelta(days=5))
        Sejours.objects.create(reservation=_reservation(), visitor=self.anne, confirmed=True,
                               arrival_date=debut + timedelta(days=1), departure_date=debut + timedelta(days=3))
        self.page = reverse('compte_sejour', args=[self.sejour.id])
        self.url = reverse('compte_contacter', args=[self.sejour.id, self.anne.id])
        self.client.force_login(self.user)

    def test_envoi(self):
        self.assertContains(self.client.get(self.page), f'href="{self.url}"')
        with override_config(VIALE_CONTACT_CROISES_CONSERVATION_JOURS=90):
            formulaire = self.client.get(self.url)
        self.assertContains(formulaire, 'une copie de votre message')
        self.assertContains(formulaire, 'effacé après 90 jours')
        with override_settings(SITE_URL='https://viale.example.be'):
            reponse = self.client.post(self.url, {'message': 'Bonjour Anne,\non se revoit ?'})
        self.assertRedirects(reponse, self.page)
        [envoye] = mail.outbox
        self.assertEqual(envoye.to, ['anne@example.com'])
        self.assertEqual(envoye.reply_to, ['jean@example.com'])
        self.assertIn('Jean D.', envoye.subject)
        self.assertIn('on se revoit ?', envoye.body)
        self.assertNotIn('Dupont', envoye.body)
        self.assertIn(f"https://viale.example.be{reverse('compte')}", envoye.body)
        contact = ContactsCroises.objects.get()
        self.assertEqual((contact.expediteur, contact.destinataire, contact.sejour), (self.jean, self.anne, self.sejour))
        self.assertEqual(contact.message, 'Bonjour Anne,\non se revoit ?')

    def test_une_seule_fois(self):
        self.client.post(self.url, {'message': 'Bonjour'})
        page = self.client.get(self.page)
        self.assertNotContains(page, f'href="{self.url}"')
        self.assertContains(page, 'Message envoyé')
        self.assertRedirects(self.client.post(self.url, {'message': 'Encore'}), self.page)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(ContactsCroises.objects.count(), 1)

    def test_message_obligatoire(self):
        self.assertContains(self.client.post(self.url, {'message': '  '}), 'Écrivez un message')
        self.assertFalse(mail.outbox)
        self.assertFalse(ContactsCroises.objects.exists())

    def test_echec_envoi_non_enregistre(self):
        from unittest import mock
        with mock.patch('viale_manager.views.compte.send_contact_croise', side_effect=OSError('panne')), \
                self.assertLogs('viale_manager.views.compte', 'ERROR'):
            reponse = self.client.post(self.url, {'message': 'Bonjour'})
        self.assertContains(reponse, "n&#x27;a pas pu être envoyé")
        self.assertFalse(ContactsCroises.objects.exists())

    def test_seulement_les_personnes_croisees_joignables(self):
        paul = Visitors.objects.create(nom='Durand', prenom='Paul', email='paul@example.com', confirmed=True)
        self.assertEqual(self.client.get(reverse('compte_contacter', args=[self.sejour.id, paul.id])).status_code, 404)
        self.anne.email = ''
        self.anne.save()
        self.assertNotContains(self.client.get(self.page), f'href="{self.url}"')
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_seulement_si_accepte(self):
        self.anne.accepte_contact = False
        self.anne.save()
        self.assertNotContains(self.client.get(self.page), f'href="{self.url}"')
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_accord_depuis_le_compte(self):
        url = reverse('compte_accepte_contact')
        compte = self.client.get(reverse('compte'))
        self.assertContains(compte, f'action="{url}"')
        self.assertContains(compte, 'Chaque personne ne peut vous écrire')
        self.assertRedirects(self.client.post(url, {'accepte_contact': 'on'}), reverse('compte'))
        self.jean.refresh_from_db()
        self.assertTrue(self.jean.accepte_contact)
        self.client.post(url, {})
        self.jean.refresh_from_db()
        self.assertFalse(self.jean.accepte_contact)
        with override_config(VIALE_CONTACT_CROISES=False):
            self.assertNotContains(self.client.get(reverse('compte')), f'action="{url}"')
            self.assertEqual(self.client.post(url, {'accepte_contact': 'on'}).status_code, 404)
        self.jean.refresh_from_db()
        self.assertFalse(self.jean.accepte_contact)

    def test_fusion_garde_l_accord_du_compte(self):
        self.jean.accepte_contact = True
        self.jean.save()
        doublon = Visitors.objects.create(nom='Dupont', prenom='Jean', confirmed=True)
        doublon.absorb([self.jean])
        doublon.refresh_from_db()
        self.assertEqual(doublon.user, self.user)
        self.assertTrue(doublon.accepte_contact)

    def test_pas_les_mineurs(self):
        today = date.today()
        try:
            dix_huit_ans = today.replace(year=today.year - 18)
        except ValueError:  # 29 février
            dix_huit_ans = today.replace(year=today.year - 18, day=28)
        for naissance, contactable in [(None, False), (dix_huit_ans + timedelta(days=1), False), (dix_huit_ans, True)]:
            with self.subTest(naissance=naissance):
                self.anne.date_de_naissance = naissance
                self.anne.save()
                if contactable:
                    self.assertContains(self.client.get(self.page), f'href="{self.url}"')
                    self.assertEqual(self.client.get(self.url).status_code, 200)
                else:
                    self.assertNotContains(self.client.get(self.page), f'href="{self.url}"')
                    self.assertEqual(self.client.get(self.url).status_code, 404)
        self.assertFalse(mail.outbox)

    @override_config(VIALE_CONTACT_CROISES_CONSERVATION_JOURS=30)
    def test_purge(self):
        from django.core.management import call_command
        from django.utils import timezone
        paul = Visitors.objects.create(nom='Durand', prenom='Paul', email='paul@example.com', confirmed=True)
        ancien = ContactsCroises.objects.create(expediteur=self.jean, destinataire=self.anne, message='Vieux')
        recent = ContactsCroises.objects.create(expediteur=self.jean, destinataire=paul, message='Récent')
        ContactsCroises.objects.filter(pk=ancien.pk).update(created_at=timezone.now() - timedelta(days=31))
        call_command('purge_contacts_croises', '--dry-run', stdout=io.StringIO())
        self.assertEqual(ContactsCroises.objects.get(pk=ancien.pk).message, 'Vieux')
        call_command('purge_contacts_croises', stdout=io.StringIO())
        self.assertEqual(ContactsCroises.objects.get(pk=ancien.pk).message, '')
        self.assertEqual(ContactsCroises.objects.get(pk=recent.pk).message, 'Récent')
        # La ligne reste : toujours pas de deuxième message.
        self.assertRedirects(self.client.post(self.url, {'message': 'Encore'}), self.page)
        self.assertFalse(mail.outbox)

    def test_desactive(self):
        with override_config(VIALE_CONTACT_CROISES=False):
            self.assertNotContains(self.client.get(self.page), f'href="{self.url}"')
            self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_apercu_envoye_au_superuser_lui_meme_sans_rien_enregistrer(self):
        url = reverse('compte_contacter_apercu')
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertNotContains(self.client.get(reverse('compte')), url)
        admin = User.objects.create_superuser(username='admin', email='a@example.com', password='x',
                                              first_name='Alice', last_name='Durand')
        self.client.force_login(admin)
        self.assertContains(self.client.get(reverse('compte')), f'href="{url}"')
        self.assertContains(self.client.get(url), 'Aperçu')
        self.assertContains(self.client.post(url, {'message': ' '}), 'Écrivez un message')
        with override_config(VIALE_CONTACT_CROISES=False):
            for _ in range(2):
                self.assertRedirects(self.client.post(url, {'message': 'Essai'}), url)
        self.assertEqual([(m.to, m.reply_to) for m in mail.outbox], [(['a@example.com'], ['a@example.com'])] * 2)
        self.assertIn('Alice D.', mail.outbox[0].subject)
        self.assertIn('Essai', mail.outbox[0].body)
        self.assertFalse(ContactsCroises.objects.exists())
        admin.email = ''
        admin.save()
        self.assertContains(self.client.post(url, {'message': 'Essai'}), 'pas d&#x27;adresse email')
        self.assertEqual(len(mail.outbox), 2)


class CalendrierTests(TestCase):

    def test_tri_par_nom_reservations_groupees(self):
        self.client.force_login(User.objects.create_superuser(username='admin', email='a@example.com', password='x'))
        debut = date.today()
        famille = _reservation()
        # (réservation, nom, prénom, jours avant l'arrivée) : ni les ids ni les arrivées ne suivent l'ordre attendu.
        for reservation, nom, prenom, jours in [
            (_reservation(), 'Zola', 'Emile', 0),
            (famille, 'Petit', 'Luc', 0),
            (_reservation(), 'Evrard', 'Paul', 1),
            (_reservation(), 'dupont', 'Zoé', 1),
            (famille, 'Élie', 'Anne', 2),
            (_reservation(), 'Dupont', 'Jean', 2),
        ]:
            visiteur = Visitors.objects.create(nom=nom, prenom=prenom, confirmed=True)
            Sejours.objects.create(reservation=reservation, visitor=visiteur, confirmed=True,
                                   arrival_date=debut + timedelta(days=jours),
                                   departure_date=debut + timedelta(days=5))
        ressources = self.client.get(
            reverse('viale_manager:viale_manager_calendrier_resources'),
            {'start': debut.isoformat(), 'end': (debut + timedelta(days=7)).isoformat()},
        ).json()
        self.assertEqual(
            [r['title'] for r in sorted(ressources, key=lambda r: r['ordre'])],
            ['DUPONT Jean', 'DUPONT Zoé', 'ÉLIE Anne', 'PETIT Luc', 'EVRARD Paul', 'ZOLA Emile'],
        )
