from django import template

register = template.Library()


@register.filter
def class_label(value, labels):
    if not isinstance(labels, dict):
        return value
    return labels.get(value, value)


@register.filter
def class_option_label(value, choices):
    for code, label in choices:
        if code == value:
            return label
    return value
