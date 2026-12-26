import uuid
from datetime import date, timedelta

from django.contrib import admin, messages
from django.shortcuts import redirect
from django.urls import reverse
from django.http import HttpResponse
from django.utils.http import urlencode
from django.utils import timezone
from django.utils.html import format_html
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import action
from unfold.enums import ActionVariant
from unfold.forms import BaseDialogForm
from unfold.sections import TemplateSection

from viale_manager.forms import (
    ReservationAddForm, SejourBreakDialogForm, SejourDatesDialogForm, SejourInlineForm, SejourInlineFormSet,
    SejourRefusDialogForm,
)
from viale_manager.mailing import (
    send_changement_dates_reponse, send_demande_refusee, send_sejour_valide,
)
from viale_manager.models import Reservations, Sejours, Visitors
from viale_manager.stats import chevauchent, presences, presences_chart
from .site import viale_admin
from .widgets import demandes_widget_context, reservations_widget_context


class PeriodeSejourFilter(admin.SimpleListFilter):
    title = 'Période'
    parameter_name = 'periode'

    def lookups(self, request, model_admin):
        return [
            ('demandes',  'Demandes à valider'),
            ('presents',  'Présents en ce moment'),
            ('arrivent',  "Arrivent aujourd'hui"),
            ('partent',   "Partent aujourd'hui"),
            ('futures',   'Arrivées futures'),
            ('termines',  'Séjours terminés'),
        ]

    def queryset(self, request, queryset):
        match self.value():
            case 'demandes':  return queryset.demandes()
            case 'presents':  return queryset.presents()
            case 'arrivent':  return queryset.arrivent_aujourd_hui()
            case 'partent':   return queryset.partent_aujourd_hui()
            case 'futures':   return queryset.futurs()
            case 'termines':  return queryset.termines()
        return queryset


class PresentsEntreFilter(admin.ListFilter):
    """Séjours présents au moins un jour entre ``present_du`` et ``present_au`` (lien du tableau des présences)."""

    title = 'Présents'
    parametres = ('present_du', 'present_au')
    parameter_name = 'present_du'   # lu par Unfold pour afficher le filtre

    def __init__(self, request, params, model, model_admin):
        super().__init__(request, params, model, model_admin)
        self.dates = {}
        for nom in self.parametres:
            if nom in params:
                valeur = params.pop(nom)[-1]
                try:
                    self.dates[nom] = date.fromisoformat(valeur)
                except ValueError:
                    pass
                self.used_parameters[nom] = valeur

    def has_output(self):
        return len(self.dates) == 2

    def expected_parameters(self):
        return list(self.parametres)

    def queryset(self, request, queryset):
        if not self.has_output():
            return queryset
        return chevauchent(queryset, self.dates['present_du'], self.dates['present_au'])

    def choices(self, changelist):
        du, au = self.dates['present_du'], self.dates['present_au']
        yield {'selected': False, 'query_string': changelist.get_query_string(remove=self.parametres),
               'display': 'Tous'}
        yield {'selected': True, 'query_string': changelist.get_query_string(),
               'display': f"Du {du:%d/%m/%Y} au {au:%d/%m/%Y}" if du != au else f"Le {du:%d/%m/%Y}"}


class ReservationSection(TemplateSection):
    template_name = 'viale_manager/admin/sections/reservation.html'


class SejourAdmin(ModelAdmin):
    list_display = ['reservation_label', 'visitor', 'arrival_date', 'departure_date', 'nuitees', 'room', 'price', 'confirmed', 'total']
    list_display_links = ['visitor']
    list_filter = [PeriodeSejourFilter, PresentsEntreFilter, 'confirmed']
    search_fields = ['visitor__nom', 'visitor__prenom', 'reservation__nom_groupe', 'reservation__contact_email']
    autocomplete_fields = ['room']
    list_select_related = ['visitor', 'room', 'reservation']
    ordering = ['arrival_date', '-reservation_id']
    date_hierarchy = 'arrival_date'
    readonly_fields = ['visitor', 'reservation', 'changement_dates', 'created_at', 'updated_at']
    list_sections = [ReservationSection]
    change_list_template = 'viale_manager/admin/sejours_change_list.html'

    actions_detail = ['action_valider', 'action_refuser', 'action_valider_dates', 'action_refuser_dates']
    actions_row = ['action_placer', 'action_edit_dates', 'action_add_break',
                   'action_cancel']
    actions = ['valider_demandes']

    @admin.action(description='Valider les demandes sélectionnées', permissions=['change'])
    def valider_demandes(self, request, queryset):
        """Confirme les séjours non confirmés et prévient chaque visiteur par email."""
        demandes = list(queryset.filter(demande=True, confirmed=False).select_related('visitor', 'reservation'))
        for sejour in demandes:
            sejour.confirmed = True
            sejour.save(update_fields=['confirmed', 'updated_at'])
            send_sejour_valide(request, sejour)
        if demandes:
            messages.success(request, f'{len(demandes)} séjour(s) validé(s), visiteur(s) prévenu(s) par email.')
        else:
            messages.info(request, 'Aucune demande à valider parmi les séjours sélectionnés.')

    def _back_to_list(self, request):
        """Réponse d'un dialog htmx : recharge la liste (filtres conservés)."""
        url = request.headers.get('Referer') or reverse('viale_manager:viale_manager_sejours_changelist')
        return HttpResponse(headers={'HX-Redirect': url})

    def _demande_en_attente(self, object_id):
        return object_id is not None and Sejours.objects.filter(pk=object_id, demande=True, confirmed=False).exists()

    def has_valider_demande_permission(self, request, object_id=None):
        """Seulement sur la fiche d'une demande d'auto-enregistrement pas encore confirmée."""
        return self.has_change_permission(request) and self._demande_en_attente(object_id)

    def has_refuser_demande_permission(self, request, object_id=None):
        return self.has_delete_permission(request) and self._demande_en_attente(object_id)

    @action(
        description='Valider la demande', icon='check_circle', permissions=['valider_demande'],
        variant=ActionVariant.SUCCESS,
        dialog={'title': 'Valider la demande de séjour',
                'description': 'Le séjour est confirmé et le visiteur reçoit un email de confirmation.',
                'form_class': BaseDialogForm, 'form_submit_text': 'Valider'},
    )
    def action_valider(self, request, form, object_id):
        sejour = Sejours.objects.select_related('visitor', 'reservation').get(pk=object_id)
        sejour.confirmed = True
        sejour.save(update_fields=['confirmed', 'updated_at'])
        send_sejour_valide(request, sejour)
        messages.success(request, f'Demande de {sejour.visitor} validée : le visiteur est prévenu par email.')
        url = reverse('viale_manager:viale_manager_sejours_change', args=[object_id])
        return HttpResponse(headers={'HX-Redirect': url})

    @action(
        description='Refuser la demande', icon='block', permissions=['refuser_demande'],
        variant=ActionVariant.DANGER,
        dialog={'title': 'Refuser la demande de séjour',
                'description': 'Le visiteur reçoit un email de refus, puis la demande est supprimée.',
                'form_class': SejourRefusDialogForm, 'form_submit_text': 'Refuser'},
    )
    def action_refuser(self, request, form, object_id):
        sejour = Sejours.objects.select_related('visitor', 'reservation').get(pk=object_id)
        send_demande_refusee(request, sejour, form.cleaned_data['motif'])
        reservation = sejour.reservation
        sejour.delete()
        if not Sejours.objects.filter(reservation=reservation).exists():
            reservation.delete()
        messages.warning(request, f'Demande de {sejour.visitor} refusée : le visiteur est prévenu par email.')
        url = reverse('viale_manager:viale_manager_sejours_changelist') + '?periode=demandes'
        return HttpResponse(headers={'HX-Redirect': url})

    def has_changement_dates_permission(self, request, object_id=None):
        """Seulement sur la fiche d'un séjour dont le visiteur a demandé de nouvelles dates."""
        return (self.has_change_permission(request) and object_id is not None
                and Sejours.objects.filter(pk=object_id, arrivee_demandee__isnull=False).exists())

    def _repondre_changement(self, request, object_id, valide, motif=''):
        """Applique (si ``valide``) puis efface la demande de changement de dates, et prévient le visiteur."""
        sejour = Sejours.objects.select_related('visitor__user').get(pk=object_id)
        arrivee, depart = sejour.arrivee_demandee, sejour.depart_demande
        if valide:
            sejour.arrival_date, sejour.departure_date = arrivee, depart
        sejour.arrivee_demandee = sejour.depart_demande = sejour.motif_changement = None
        sejour.save(update_fields=['arrival_date', 'departure_date', 'arrivee_demandee', 'depart_demande',
                                   'motif_changement', 'updated_at'])
        send_changement_dates_reponse(request, sejour, valide, arrivee, depart, motif)
        return sejour

    @action(
        description='Valider le changement de dates', icon='event_available', permissions=['changement_dates'],
        variant=ActionVariant.SUCCESS,
        dialog={'title': 'Valider le changement de dates',
                'description': 'Le séjour prend les dates demandées et le visiteur est prévenu par email. '
                               'Vérifiez la chambre : elle reste attribuée.',
                'form_class': BaseDialogForm, 'form_submit_text': 'Valider'},
    )
    def action_valider_dates(self, request, form, object_id):
        sejour = self._repondre_changement(request, object_id, valide=True)
        messages.success(request, f'Nouvelles dates de {sejour.visitor} validées : le visiteur est prévenu par email.')
        url = reverse('viale_manager:viale_manager_sejours_change', args=[object_id])
        return HttpResponse(headers={'HX-Redirect': url})

    @action(
        description='Refuser le changement de dates', icon='event_busy', permissions=['changement_dates'],
        variant=ActionVariant.DANGER,
        dialog={'title': 'Refuser le changement de dates',
                'description': 'Le séjour garde ses dates et le visiteur reçoit un email de refus.',
                'form_class': SejourRefusDialogForm, 'form_submit_text': 'Refuser'},
    )
    def action_refuser_dates(self, request, form, object_id):
        sejour = self._repondre_changement(request, object_id, valide=False, motif=form.cleaned_data['motif'])
        messages.warning(request, f'Changement de dates de {sejour.visitor} refusé : le visiteur est prévenu par email.')
        url = reverse('viale_manager:viale_manager_sejours_change', args=[object_id])
        return HttpResponse(headers={'HX-Redirect': url})

    @admin.display(description='Changement de dates demandé')
    def changement_dates(self, obj):
        if not obj.changement_en_attente:
            return '—'
        motif = f' — motif : {obj.motif_changement}' if obj.motif_changement else ''
        return f'Du {obj.arrivee_demandee:%d/%m/%Y} au {obj.depart_demande:%d/%m/%Y}{motif}'

    @action(description='Placer en chambre', icon='bed', permissions=['change'])
    def action_placer(self, request, object_id):
        url = reverse('viale_manager:viale_manager_placement', args=[object_id])
        retour = request.headers.get('Referer')
        return redirect(f"{url}?{urlencode({'next': retour})}" if retour else url)

    @action(
        description='Modifier les dates', icon='calendar_month', permissions=['change'],
        dialog={'title': 'Modifier les dates du séjour', 'form_class': SejourDatesDialogForm,
                'form_submit_text': 'Enregistrer'},
    )
    def action_edit_dates(self, request, form, object_id):
        sejour = form.sejour
        sejour.arrival_date = form.cleaned_data['arrival_date']
        sejour.departure_date = form.cleaned_data['departure_date']
        sejour.save(update_fields=['arrival_date', 'departure_date', 'updated_at'])
        messages.success(request, f"Dates du séjour de {sejour.visitor} mises à jour.")
        return self._back_to_list(request)

    @action(
        description='Ajouter une absence', icon='beach_access', permissions=['change'],
        dialog={'title': 'Ajouter une absence',
                'description': "Le séjour est coupé en deux : il se termine au début de l'absence "
                               "et reprend au retour.",
                'form_class': SejourBreakDialogForm, 'form_submit_text': 'Créer'},
    )
    def action_add_break(self, request, form, object_id):
        form.sejour.create_break(form.cleaned_data['begin'], form.cleaned_data['end'])
        messages.success(request, f"Absence ajoutée au séjour de {form.sejour.visitor}.")
        return self._back_to_list(request)

    @action(
        description='Annuler le séjour', icon='cancel', permissions=['delete'],
        dialog={'title': 'Annuler le séjour', 'description': 'Le séjour sera supprimé définitivement.',
                'form_class': BaseDialogForm, 'form_submit_text': 'Annuler le séjour'},
    )
    def action_cancel(self, request, form, object_id):
        sejour = Sejours.objects.select_related('visitor').get(pk=object_id)
        # Un séjour terminé fait partie de l'historique : seul un superuser le supprime.
        if sejour.departure_date and sejour.departure_date < date.today() and not request.user.is_superuser:
            messages.error(request, "Un séjour terminé ne peut pas être annulé.")
        else:
            sejour.delete()
            messages.warning(request, f"Séjour de {sejour.visitor} annulé.")
        return self._back_to_list(request)

    def get_exclude(self, request, obj=None):
        exclude = super().get_exclude(request, obj) or []
        if not request.user.has_perm('viale_manager.change_remove_from_stats'):
            exclude = [*exclude, 'remove_from_stats']
        return exclude

    def get_readonly_fields(self, request, obj=None):
        # Une fois le séjour créé, la confirmation passe par « Valider la demande ».
        return [*self.readonly_fields, 'confirmed'] if obj else self.readonly_fields

    def get_form(self, request, obj=None, change=False, **kwargs):
        form = super().get_form(request, obj, change=change, **kwargs)
        if obj and 'room' in form.base_fields:
            fiche = reverse('viale_manager:viale_manager_sejours_change', args=[obj.pk])
            url = reverse('viale_manager:viale_manager_placement', args=[obj.pk])
            form.base_fields['room'].help_text = format_html(
                '<a href="{}?{}" class="text-primary-600 dark:text-primary-500 underline font-medium">'
                'Voir les occupants de chaque chambre et choisir dans le tableau</a>',
                url, urlencode({'next': fiche}),
            )
        return form

    def get_queryset(self, request):
        qs = super().get_queryset(request)
        # Sans filtre de période, seuls les séjours non terminés sont listés.
        if not {'periode', 'present_du'} & request.GET.keys():
            qs = qs.actifs()
        return qs

    def changelist_view(self, request, extra_context=None):
        today = date.today()
        jours = presences(today, today + timedelta(days=6))
        chart_data, chart_options = presences_chart(jours)
        extra_context = {
            **(extra_context or {}), **reservations_widget_context(request), **demandes_widget_context(request),
            'jours': jours, 'chart_data': chart_data, 'chart_options': chart_options,
        }
        return super().changelist_view(request, extra_context=extra_context)

    @admin.display(description='', ordering='reservation_id')
    def reservation_label(self, obj):
        color = obj.reservation.color
        return format_html(
            '<span style="display:inline-block;width:16px;height:16px;border-radius:3px;background:{};"></span>',
            color,
        )


class SejoursInline(TabularInline):
    model = Sejours
    form = SejourInlineForm
    formset = SejourInlineFormSet
    fields = ['visitor', 'profile', 'price', 'arrival_date', 'departure_date']
    autocomplete_fields = ['visitor']
    extra = 0


class ReservationAdmin(ModelAdmin):
    list_display = ['id', 'contact_email', 'contact_phone', 'confirmed_at', 'link_sent', 'groupe', 'nom_groupe']
    list_filter = ['link_sent', 'groupe', 'all_mails_required']
    search_fields = ['contact_email', 'contact_phone', 'nom_groupe']
    readonly_fields = ['created_at', 'updated_at', 'confirmed_at', 'link_token', 'link_valid_from']
    inlines = [SejoursInline]
    conditional_fields = {
        'nom_groupe': 'groupe == true',
        'groupe_profile': 'groupe == true',
        'number_visitors': 'groupe == true',
    }

    def has_module_permission(self, request):
        # Masqué de l'index/sidebar, mais les vues (édition des paramètres
        # depuis le widget) restent accessibles.
        return False

    def has_view_permission(self, request, obj=None):
        return True

    def has_change_permission(self, request, obj=None):
        return True

    def get_form(self, request, obj=None, change=False, **kwargs):
        if obj is None:
            kwargs['form'] = ReservationAddForm
        return super().get_form(request, obj, change=change, **kwargs)

    def get_fieldsets(self, request, obj=None):
        if obj is None:
            return [
                (None, {'fields': ['arrival_date', 'departure_date', 'remarques_accueil']}),
                ('Contact', {'fields': ['contact_email', 'contact_phone']}),
                ('Groupe', {'fields': ['groupe', 'nom_groupe', 'groupe_profile', 'number_visitors']}),
            ]
        return super().get_fieldsets(request, obj)

    def get_readonly_fields(self, request, obj=None):
        return self.readonly_fields if obj else []

    def save_model(self, request, obj, form, change):
        if not change:
            # Saisie par l'accueil : confirmée d'office, lien verrouillé
            # (« envoyer le lien » le rouvre au besoin).
            obj.link_token = uuid.uuid4()
            obj.authorize_edition = False
            obj.link_sent = False
            obj.all_mails_required = False
            obj.max_days_change = 2
            obj.max_visitors = 1
            obj.confirmed_at = timezone.now()
        super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change):
        sejours = formset.save(commit=False)
        for sejour in sejours:
            if sejour.pk is None:
                sejour.confirmed = True
                if not change:
                    sejour.arrival_date = sejour.arrival_date or form.cleaned_data['arrival_date']
                    sejour.departure_date = sejour.departure_date or form.cleaned_data['departure_date']
            sejour.save()
        for sejour in formset.deleted_objects:
            sejour.delete()

    def save_related(self, request, form, formsets, change):
        super().save_related(request, form, formsets, change)
        reservation = form.instance
        if not change and reservation.groupe:
            data = form.cleaned_data
            for i in range(1, data['number_visitors'] + 1):
                visitor = Visitors.objects.create(
                    nom=reservation.nom_groupe, prenom=f'Personne {i}', confirmed=False,
                )
                Sejours.objects.create(
                    reservation=reservation, visitor=visitor, confirmed=True,
                    arrival_date=data['arrival_date'], departure_date=data['departure_date'],
                    price=data['groupe_profile'].price,
                )
        if not change:
            reservation.max_visitors = max(1, Sejours.objects.filter(reservation=reservation).count())
            reservation.save(update_fields=['max_visitors', 'updated_at'])

    def response_add(self, request, obj, post_url_continue=None):
        if '_addanother' in request.POST or '_continue' in request.POST:
            return super().response_add(request, obj, post_url_continue)
        messages.success(request, f"Réservation {obj.id} créée.")
        return redirect(reverse('viale_manager:viale_manager_sejours_changelist'))

    def response_change(self, request, obj):
        # Les réservations n'ont pas de liste dans la sidebar : on revient aux séjours.
        if '_addanother' in request.POST or '_continue' in request.POST or '_saveasnew' in request.POST:
            return super().response_change(request, obj)
        messages.success(request, f"Réservation {obj.id} enregistrée.")
        return redirect(reverse('viale_manager:viale_manager_sejours_changelist'))


viale_admin.register(Sejours, SejourAdmin)
viale_admin.register(Reservations, ReservationAdmin)