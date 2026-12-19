from django import template

from .. import academic


register = template.Library()


@register.filter
def percentage(value):
    formatted = academic.format_percentage(value)
    return formatted if formatted is not None else "غير متاح"


@register.filter
def delta_percentage(value):
    if value is None or value == "":
        return ""
    return f"{value}%"


@register.filter
def progress_chart(progress):
    return academic.progress_chart_geometry(progress)
