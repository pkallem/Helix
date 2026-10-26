from . import register


@register("upper")
def upper(value):
    return str(value).upper()


@register("day")
def day(value):
    return f"{value:%d %B %Y}"
