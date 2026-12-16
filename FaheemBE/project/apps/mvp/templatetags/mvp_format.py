from django import template

from .. import academic


register = template.Library()


@register.filter
def percentage(value):
    formatted = academic.format_percentage(value)
    return formatted if formatted is not None else "غير متاح"
