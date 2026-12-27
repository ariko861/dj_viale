from django.contrib.auth.views import LogoutView
from django.urls import path, reverse_lazy

from viale_manager.views import compte
from viale_manager.views.reservation_form import ApercuFormView, ReservationFormView, visitor_search

urlpatterns = [
    path('reservation/apercu/', ApercuFormView.as_view(), {'token': None}, name='reservation_apercu'),
    path(
        'reservation/<uuid:token>/',
        ReservationFormView.as_view(),
        name='reservation_form',
    ),
    path(
        'reservation/<uuid:token>/visitors/',
        visitor_search,
        name='reservation_visitor_search',
    ),
    path('compte/', compte.mon_compte, name='compte'),
    path('compte/reserver/', compte.reserver, name='compte_reserver'),
    path('compte/contact/', compte.accepte_contact, name='compte_accepte_contact'),
    path('compte/contact/apercu/', compte.contacter_apercu, name='compte_contacter_apercu'),
    path('compte/sejours/<int:pk>/', compte.sejour_passe, name='compte_sejour'),
    path('compte/sejours/<int:pk>/contacter/<int:visitor_pk>/', compte.contacter, name='compte_contacter'),
    path('compte/sejours/<int:pk>/dates/', compte.changer_dates, name='compte_changer_dates'),
    path('compte/sejours/<int:pk>/annuler/', compte.annuler, name='compte_annuler'),
    path('compte/inscription/', compte.InscriptionView.as_view(), name='compte_inscription'),
    path('compte/inscription/envoyee/', compte.InscriptionEnvoyeeView.as_view(), name='compte_inscription_envoyee'),
    path('compte/activer/<uidb64>/<token>/', compte.ActivationView.as_view(), name='compte_activer'),
    path('compte/connexion/', compte.ConnexionView.as_view(), name='compte_connexion'),
    path(
        'compte/deconnexion/',
        LogoutView.as_view(next_page=reverse_lazy('compte_connexion')),
        name='compte_deconnexion',
    ),
]
