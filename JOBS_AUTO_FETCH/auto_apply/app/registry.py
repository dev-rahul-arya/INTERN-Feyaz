"""Registry of apply adapters. Import each adapter and list its instance here.

Add a site: drop an adapter in app/sites/<name>.py (subclass ApplyAdapter, set name/label and any
apply/submit button wording or a prepare() login) and add an instance to the list below.
"""

from app.base import ApplyAdapter
from app.sites.amazon import AmazonAdapter
from app.sites.atlassian import AtlassianAdapter
from app.sites.enterprise import (
    AccentureAdapter,
    CognizantAdapter,
    SAPAdapter,
    ServiceNowAdapter,
)
from app.sites.generic import GenericAdapter
from app.sites.oraclehcm import OracleHCMAdapter
from app.sites.smartrecruiters import SmartRecruitersAdapter
from app.sites.tcs import TCSAdapter
from app.sites.zerodha import ZerodhaAdapter

_ADAPTERS: list[ApplyAdapter] = [
    GenericAdapter(),
    SmartRecruitersAdapter(),
    OracleHCMAdapter(),
    AmazonAdapter(),
    AtlassianAdapter(),
    TCSAdapter(),
    ZerodhaAdapter(),
    AccentureAdapter(),
    CognizantAdapter(),
    SAPAdapter(),
    ServiceNowAdapter(),
]


def build_registry() -> dict[str, ApplyAdapter]:
    return {a.name: a for a in _ADAPTERS}
