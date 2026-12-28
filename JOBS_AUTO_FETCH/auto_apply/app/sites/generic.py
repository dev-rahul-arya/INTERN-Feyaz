"""Generic adapter — works for any standard hosted apply form given its apply_url."""

from app.base import ApplyAdapter


class GenericAdapter(ApplyAdapter):
    name = "generic"
    label = "Generic hosted apply form"
    note = "Pass any apply_url; the generic filler matches fields by label/name/placeholder."
