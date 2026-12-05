import os
import uuid

from django.contrib import admin
from django.core.exceptions import PermissionDenied
from django.core.files.storage import default_storage
from django.db.models import Exists, OuterRef
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import path, reverse
from django.utils.html import format_html
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from unfold.admin import ModelAdmin
from unfold.contrib.forms.widgets import WysiwygWidget

from core.models import Nouveaute

# Pas de SVG : il peut contenir du script.
EXTENSIONS_IMAGES = {'.png', '.jpg', '.jpeg', '.gif', '.webp'}
TAILLE_MAX_IMAGE = 5 * 1024 * 1024


class NouveauteLectureAdmin(ModelAdmin):
    """Liste et lecture des nouveautés publiées ; la rédaction est ajoutée par ``NouveauteAdmin``."""

    list_display = ['titre_lien', 'publiee_le', 'lue']
    list_display_links = None
    search_fields = ['titre']

    def _nom_url(self, suffixe):
        return f'{self.admin_site.name}:core_nouveaute_{suffixe}'

    def get_urls(self):
        return [
            path('<int:pk>/lire/', self.admin_site.admin_view(self.lire_view), name='core_nouveaute_lire'),
            path('marquer-lu/', self.admin_site.admin_view(require_POST(self.marquer_lu_view)),
                 name='core_nouveaute_marquer_lu'),
        ] + super().get_urls()

    def get_queryset(self, request):
        qs = super().get_queryset(request).annotate(lue_par_moi=Exists(
            Nouveaute.lue_par.through.objects.filter(nouveaute=OuterRef('pk'), user=request.user.pk)
        ))
        return qs if self.has_change_permission(request) else qs.publiees()

    @admin.display(description='Titre', ordering='titre')
    def titre_lien(self, obj):
        return format_html('<a href="{}" class="font-medium text-primary-600">{}</a>',
                           reverse(self._nom_url('lire'), args=[obj.pk]), obj.titre)

    @admin.display(description='Lue', boolean=True, ordering='lue_par_moi')
    def lue(self, obj):
        return obj.lue_par_moi

    def change_view(self, request, object_id, form_url='', extra_context=None):
        if not self.has_change_permission(request):
            return redirect(reverse(self._nom_url('lire'), args=[object_id]))
        return super().change_view(request, object_id, form_url, extra_context)

    def lire_view(self, request, pk):
        if not self.has_view_permission(request):
            raise PermissionDenied
        nouveaute = get_object_or_404(self.get_queryset(request), pk=pk)
        if nouveaute.publiee:
            nouveaute.lue_par.add(request.user)
        context = {
            **self.admin_site.each_context(request),
            'opts': self.opts,
            'title': nouveaute.titre,
            'nouveaute': nouveaute,
            'url_liste': reverse(self._nom_url('changelist')),
            'url_modifier': (reverse('admin:core_nouveaute_change', args=[pk])
                             if request.user.has_perm('core.change_nouveaute') else None),
        }
        return render(request, 'core/nouveautes/lire.html', context)

    @staticmethod
    def marquer_lu_view(request):
        for nouveaute in Nouveaute.objects.non_lues(request.user):
            nouveaute.lue_par.add(request.user)
        url = request.POST.get('next', '')
        if not url_has_allowed_host_and_scheme(url, allowed_hosts={request.get_host()},
                                               require_https=request.is_secure()):
            url = '/'
        return redirect(url)


@admin.register(Nouveaute)
class NouveauteAdmin(NouveauteLectureAdmin):
    list_display = ['titre_lien', 'publiee', 'publiee_le', 'lue', 'auteur']
    list_filter = ['publiee']
    fields = ['titre', 'contenu', 'publiee']

    class Media:
        js = ['core/js/nouveautes-editeur.js']

    def get_urls(self):
        return [
            path('image/', self.admin_site.admin_view(require_POST(self.image_view)), name='core_nouveaute_image'),
        ] + super().get_urls()

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'contenu':
            kwargs['widget'] = WysiwygWidget(attrs={'data-upload-url': reverse('admin:core_nouveaute_image')})
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.auteur = request.user
        super().save_model(request, obj, form, change)

    def image_view(self, request):
        """Enregistre une image insérée dans l'éditeur et renvoie son URL."""
        if not (self.has_add_permission(request) or self.has_change_permission(request)):
            raise PermissionDenied
        fichier = request.FILES.get('image')
        extension = os.path.splitext(fichier.name)[1].lower() if fichier else ''
        if extension not in EXTENSIONS_IMAGES:
            return JsonResponse({'erreur': 'Formats acceptés : PNG, JPEG, GIF, WebP.'}, status=400)
        if fichier.size > TAILLE_MAX_IMAGE:
            return JsonResponse({'erreur': 'Image trop lourde (5 Mo maximum).'}, status=400)
        nom = default_storage.save(f'nouveautes/{uuid.uuid4().hex}{extension}', fichier)
        return JsonResponse({'url': default_storage.url(nom)})
