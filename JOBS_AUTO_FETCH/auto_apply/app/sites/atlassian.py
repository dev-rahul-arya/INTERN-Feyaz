"""Atlassian apply form. Atlassian hosts its own application form on the job detail page; the
common fields (name/email/phone/resume) are matched by the generic filler."""

from app.base import ApplyAdapter


class AtlassianAdapter(ApplyAdapter):
    name = "atlassian"
    label = "Atlassian Careers apply"
    apply_button_texts = ("apply", "apply for this job", "apply now")
    note = "Hosted form on the job page; no account needed for the first step."
