**b** no longer falls back to the format "simple" for an unknown name. It checks the name against the public list `tabulate_formats` and raises `ValueError`. The list is made once from `_table_formats` when the module is loaded.

**a** adds `register_format`, which puts a custom format into the dictionary `_table_formats`. `tabulate` finds it there by its name. The list keeps the predefined formats only.

**Together** a registered format is in the dictionary but not in the list, so using it by name raises `ValueError`.

**In practice:** the list and the dictionary have always had the same names, and both are natural places to check a name against.
