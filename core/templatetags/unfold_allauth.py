from django import template
from unfold.widgets import CHECKBOX_CLASSES, INPUT_CLASSES

register = template.Library()


@register.filter
def classes_unfold(bound_field):
    """Donne au widget d'un champ de formulaire allauth les classes CSS d'Unfold."""
    widget = bound_field.field.widget
    classes = CHECKBOX_CLASSES if getattr(widget, 'input_type', None) == 'checkbox' else INPUT_CLASSES
    widget.attrs['class'] = ' '.join(classes)
    return bound_field
