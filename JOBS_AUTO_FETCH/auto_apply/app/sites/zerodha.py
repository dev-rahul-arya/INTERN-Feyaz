"""Zerodha careers apply form (careers.zerodha.com). SmartRecruiters-style hosted form reached
from the job page; common fields handled generically."""

from app.base import ApplyAdapter


class ZerodhaAdapter(ApplyAdapter):
    name = "zerodha"
    label = "Zerodha Careers apply"
    apply_button_texts = ("apply", "apply now", "i'm interested")
    note = "Hosted form; no account needed for the first step."
