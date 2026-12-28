"""Registry of site adapters. Import each adapter module and list its instance here."""

from app.base import SiteAdapter
from app.sites.accenture import AccentureAdapter
from app.sites.cognizant import CognizantAdapter
from app.sites.fis import FISAdapter
from app.sites.sap import SAPAdapter
from app.sites.servicenow import ServiceNowAdapter

_ADAPTERS: list[SiteAdapter] = [
    AccentureAdapter(),
    CognizantAdapter(),
    FISAdapter(),
    SAPAdapter(),
    ServiceNowAdapter(),
]


def build_registry() -> dict[str, SiteAdapter]:
    return {a.name: a for a in _ADAPTERS}
