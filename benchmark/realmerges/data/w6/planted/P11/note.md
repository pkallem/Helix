**a** makes `ChoiceLoader.list_templates` skip loaders that cannot list their templates. Before, one such loader, for example the `ModuleLoader` of the class's own example, made the whole call raise `TypeError`.

**b** adds `Environment.has_template`. It trusts the list if there is one, and takes the `TypeError` as the sign that it has to try to load the template.

**Together** the list of a mixed `ChoiceLoader` is incomplete but raises nothing, so `has_template` answers `False` for templates that `get_template` finds.

**In practice:** the exception was the documented signal for "not supported". a turns it into a partial result, which is more useful for people who print the list.
