"""Account record passed to provider provision/deprovision stubs."""
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class ProvisionRequest:
    name: str
    email: str
    userid: str
    team: str
    role: Optional[str] = None
    # Extra values a provider wants persisted with the provision (e.g. an invitation id)
    provision_data: dict = field(default_factory=dict)
