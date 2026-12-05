from viale_manager.admin.widgets import demandes_widget_context, reservations_widget_context


def dashboard_callback(request, context):
    context.update(reservations_widget_context(request))
    context.update(demandes_widget_context(request))
    return context