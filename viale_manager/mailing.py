import logging

from constance import config
from django.conf import settings
from django.core.mail import EmailMultiAlternatives
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils.html import linebreaks, strip_tags

from viale_manager.models import AutoMails, Sejours

logger = logging.getLogger(__name__)


def _send(msg, silent=True):
    """Envoie ``msg`` ; avec ``silent``, un échec est journalisé au lieu d'être levé.

    Remplace ``fail_silently``, déprécié depuis Django 6.1 : l'échec reste
    visible dans les logs.
    """
    if not silent:
        return msg.send()
    try:
        return msg.send()
    except Exception:
        logger.exception("Échec de l'envoi de « %s » à %s", msg.subject, ', '.join(msg.to))
        return 0


def send_confirmation_auto_mails(recipient_emails):
    """Envoie les emails automatiques actifs de type « confirmation ».

    Un message HTML par destinataire (pour ne pas exposer les adresses entre
    elles). N'échoue jamais bruyamment : la confirmation de réservation ne doit
    pas être bloquée par un problème d'envoi.
    """
    recipients = [e for e in (recipient_emails or []) if e]
    if not recipients:
        return

    mails = list(AutoMails.objects.filter(
        type=AutoMails.TypeAutoMail.CONFIRMATION, actif=True,
    ))
    for mail in mails:
        send_auto_mail(mail, recipients)


def send_auto_mail(mail, recipients):
    """Envoie un email automatique, un message par destinataire."""
    for email in recipients:
        msg = EmailMultiAlternatives(
            subject=mail.sujet,
            body=strip_tags(mail.body),
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[email],
            reply_to=[config.VIALE_EMAIL] if config.VIALE_EMAIL else None,
        )
        msg.attach_alternative(mail.body, 'text/html')
        _send(msg)


def _send_html(subject, template, context, to, reply_to=None, silent=True):
    html = render_to_string(template, context)
    msg = EmailMultiAlternatives(
        subject=f'[Viale] {subject}',
        body=strip_tags(html),
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=to,
        reply_to=[reply_to] if reply_to else None,
    )
    msg.attach_alternative(html, 'text/html')
    _send(msg, silent=silent)


def _reservation_context(request, reservation):
    return {
        'reservation': reservation,
        'sejours': (
            Sejours.objects.filter(reservation=reservation)
            .select_related('visitor').order_by('arrival_date', 'id')
        ),
        'public_url': request.build_absolute_uri(
            reverse('reservation_form', args=[reservation.link_token])
        ),
    }


def send_reservation_link(request, reservation):
    """Envoie le lien du formulaire à la personne de contact.

    Contrairement aux notifications de confirmation, lève une exception en cas
    d'échec : l'accueil doit savoir que le lien n'est pas parti.
    """
    _send_html(
        'Lien du formulaire de réservation',
        'viale_manager/mail/reservation_link.html',
        _reservation_context(request, reservation),
        to=[reservation.contact_email],
        reply_to=config.VIALE_EMAIL,
        silent=False,
    )


def send_reservation_confirmed(request, reservation):
    """Notifie la Viale et la personne de contact d'une réservation confirmée."""
    context = _reservation_context(request, reservation)

    if config.VIALE_EMAIL:
        context['admin_url'] = request.build_absolute_uri(
            reverse('viale_manager:viale_manager_reservations_change', args=[reservation.id])
        )
        _send_html(
            'Réservation confirmée',
            'viale_manager/mail/reservation_confirmed_viale.html',
            context,
            to=[config.VIALE_EMAIL],
            reply_to=reservation.contact_email,
        )

    if reservation.contact_email:
        _send_html(
            'Votre réservation est confirmée',
            'viale_manager/mail/reservation_confirmed_contact.html',
            context,
            to=[reservation.contact_email],
            reply_to=config.VIALE_EMAIL,
        )



def _auto_enregistrement_visiteur(request, sejour):
    """Email au visiteur : séjour confirmé, ou demande reçue en attente de l'accueil."""
    email = sejour.reservation.contact_email
    if not email:
        return
    en_attente = not sejour.confirmed
    _send_html(
        'Demande de séjour reçue' if en_attente else 'Votre séjour est confirmé',
        'viale_manager/mail/auto_enregistrement_visiteur.html',
        {'sejour': sejour, 'en_attente': en_attente,
         'compte_url': request.build_absolute_uri(reverse('compte'))},
        to=[email],
        reply_to=config.VIALE_EMAIL,
    )
    if not en_attente:
        send_confirmation_auto_mails([email])


def send_auto_enregistrement(request, sejour):
    """Notifie la Viale et le visiteur d'un séjour qu'il a enregistré lui-même."""
    if config.VIALE_EMAIL:
        _send_html(
            'Demande de séjour à valider' if not sejour.confirmed else 'Séjour auto-enregistré',
            'viale_manager/mail/auto_enregistrement_viale.html',
            {'sejour': sejour,
             'admin_url': request.build_absolute_uri(
                 reverse('viale_manager:viale_manager_sejours_change', args=[sejour.id])),
             'demandes_url': request.build_absolute_uri(
                 reverse('viale_manager:viale_manager_sejours_changelist') + '?periode=demandes')},
            to=[config.VIALE_EMAIL],
            reply_to=sejour.reservation.contact_email,
        )
    _auto_enregistrement_visiteur(request, sejour)


def send_sejour_valide(request, sejour):
    """Prévient le visiteur que l'accueil a validé le séjour qu'il avait demandé."""
    _auto_enregistrement_visiteur(request, sejour)


def send_demande_refusee(request, sejour, motif):
    """Prévient le visiteur que l'accueil a refusé le séjour qu'il avait demandé."""
    email = sejour.reservation.contact_email
    if not email:
        return
    _send_html(
        'Demande de séjour refusée',
        'viale_manager/mail/auto_enregistrement_refus.html',
        {'sejour': sejour, 'motif': motif},
        to=[email],
        reply_to=config.VIALE_EMAIL,
    )


def send_message(emails, sujet, message):
    """Envoie un message libre (texte), un email par adresse, avec la Viale en reply-to.

    :param emails: adresses destinataires (doublons et vides ignorés).
    :param message: texte brut ; les retours à la ligne sont conservés en HTML.
    :return: ``(envoyes, echecs)``, les échecs étant les adresses non jointes.
    """
    html = linebreaks(message, autoescape=True)
    envoyes, echecs = 0, []
    for email in sorted({e.strip() for e in emails if e and e.strip()}):
        msg = EmailMultiAlternatives(
            subject=sujet,
            body=message,
            from_email=settings.DEFAULT_FROM_EMAIL,
            to=[email],
            reply_to=[config.VIALE_EMAIL] if config.VIALE_EMAIL else None,
        )
        msg.attach_alternative(html, 'text/html')
        if _send(msg):
            envoyes += 1
        else:
            echecs.append(email)
    return envoyes, echecs


def _email_visiteur(sejour):
    """Adresse du visiteur lui-même : sa fiche, sinon son compte."""
    return email_de(sejour.visitor)


def email_de(visitor):
    """Adresse d'un visiteur : sa fiche, sinon son compte."""
    return visitor.email or (visitor.user.email if visitor.user else None)


def send_changement_dates_demande(request, sejour):
    """Prévient la Viale qu'un visiteur demande à changer les dates de son séjour."""
    if not config.VIALE_EMAIL:
        return
    _send_html(
        'Changement de dates à valider',
        'viale_manager/mail/changement_dates_viale.html',
        {'sejour': sejour,
         'admin_url': request.build_absolute_uri(
             reverse('viale_manager:viale_manager_sejours_change', args=[sejour.id]))},
        to=[config.VIALE_EMAIL],
        reply_to=_email_visiteur(sejour),
    )


def send_changement_dates_reponse(request, sejour, valide, arrivee, depart, motif=''):
    """Prévient le visiteur que l'accueil a validé ou refusé son changement de dates.

    :param arrivee: arrivée demandée (la demande est déjà effacée du séjour).
    :param depart: départ demandé.
    """
    email = _email_visiteur(sejour)
    if not email:
        return
    _send_html(
        'Changement de dates accepté' if valide else 'Changement de dates refusé',
        'viale_manager/mail/changement_dates_visiteur.html',
        {'sejour': sejour, 'valide': valide, 'arrivee': arrivee, 'depart': depart, 'motif': motif,
         'compte_url': request.build_absolute_uri(reverse('compte'))},
        to=[email],
        reply_to=config.VIALE_EMAIL,
    )


def send_sejour_annule(sejour, message=''):
    """Prévient la Viale et le visiteur que celui-ci a annulé son séjour (déjà supprimé)."""
    context = {'sejour': sejour, 'message': message}
    email = _email_visiteur(sejour)
    if config.VIALE_EMAIL:
        _send_html('Séjour annulé par le visiteur', 'viale_manager/mail/annulation_viale.html', context,
                   to=[config.VIALE_EMAIL], reply_to=email)
    if email:
        _send_html('Votre séjour est annulé', 'viale_manager/mail/annulation_visiteur.html', context,
                   to=[email], reply_to=config.VIALE_EMAIL)


def send_contact_croise(contact, nom_expediteur):
    """Transmet le message d'un visiteur à une personne croisée, avec l'expéditeur en reply-to.

    Lève l'exception en cas d'échec : le contact n'est alors pas enregistré.

    :param contact: :class:`~viale_manager.models.ContactsCroises` (pas encore enregistré).
    :param nom_expediteur: prénom et initiale du nom de l'expéditeur.
    """
    _send_html(
        f'Message de {nom_expediteur}',
        'viale_manager/mail/contact_croise.html',
        {'contact': contact, 'nom_expediteur': nom_expediteur,
         'compte_url': settings.SITE_URL + reverse('compte')},
        to=[email_de(contact.destinataire)],
        reply_to=email_de(contact.expediteur),
        silent=False,
    )
