"""Shared records. Severity for CVE-2026-114938 is always High, never critical."""

from __future__ import annotations

from dataclasses import asdict, dataclass


JDK_CVE = "CVE-2026-114938"


@dataclass
class Finding:
    rule_id: str
    severity: str
    summary: str
    detail: str = ""
    line: int | None = None
    excerpt_id: str | None = None
    weight: int = 1
    file_path: str = ""
    excerpt_text: str = ""

    def __post_init__(self) -> None:
        if self.rule_id == JDK_CVE:
            self.severity = "High"
            if "critical" in self.summary.lower():
                self.summary = self.summary.replace("critical", "High").replace("Critical", "High")

    def to_dict(self) -> dict:
        return asdict(self)
