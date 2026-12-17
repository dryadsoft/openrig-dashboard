"""Shared runtime metadata. An unknown runtime never inherits Codex actions."""
from dataclasses import dataclass


@dataclass(frozen=True)
class Runtime:
    family: str
    label: str
    resume_type: str
    capabilities: frozenset

    def supports(self, action):
        return action in self.capabilities

    def restorable(self, row):
        return bool(self.resume_type and row.get('resumeType') == self.resume_type
                    and row.get('restorePolicy') == 'resume_if_possible' and row.get('resumeToken'))
