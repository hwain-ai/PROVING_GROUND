"""Optional list-price comparisons. Never used for billing.

USD / million tokens at standard rates on 2026-12-29. The dashboard applies the
same assumptions to every recording date. See docs/usage.md for sources.
"""

from dataclasses import dataclass
from decimal import Decimal

AS_OF = "2026-12-29"


@dataclass(frozen=True)
class Rate:
    fresh: str
    cached: str
    output: str
    write: str | None
    basis: str

    def description(self):
        rate = (
            f"일반 입력 ${self.fresh}, 재사용 입력 ${self.cached}, 출력 ${self.output}"
        )
        if self.write is not None:
            rate += f", 새로 저장한 입력 ${self.write}"
        return f"{rate} · {self.basis}"


RATES = {
    ("codex", "gpt-6.3-astra"): Rate(
        "8",
        "0.40",
        "40",
        None,
        "일반 길이 기준. 긴 요청의 할증과 별도 캐시 저장 요금은 제외",
    ),
    ("claude", "claude-opus-5-6"): Rate(
        "4", "0.20", "20", "8", "캐시 보관 시간을 1시간으로 가정"
    ),
    ("gemini", "gemini-4-neon-xhigh"): Rate(
        "3", "0.15", "15", None, "Google Cloud 전 세계 표준 요금. 별도 캐시 보관료 제외"
    ),
}


def rate_for(row):
    if not row.get("demo"):
        return RATES.get((row.get("provider"), row.get("expected_model")))


def equivalent(row):
    rate = rate_for(row)
    usage = row.get("total_tokens")
    if not rate or not row.get("usage_complete") or not isinstance(usage, dict):
        return None
    total, cached, out = (usage.get(k) for k in ("input", "cached", "output"))
    write = usage.get("cache_write", 0 if rate.write is None else None)
    if any(type(v) is not int or v < 0 for v in (total, cached, out, write)):
        return None
    if cached + write > total or (write and rate.write is None):
        return None
    # The normalized input already includes both types of cache traffic, and
    # output includes reasoning. Never add the latter a second time.
    cost = (
        (total - cached - write) * Decimal(rate.fresh)
        + cached * Decimal(rate.cached)
        + out * Decimal(rate.output)
        + write * Decimal(rate.write or "0")
    )
    return float(cost / 1_000_000)
