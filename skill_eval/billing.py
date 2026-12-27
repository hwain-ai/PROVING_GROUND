"""Reconcile one exclusive trial with an unpaginated, provider-generated cost export.

Scope exclusivity and ownership must be verified by the caller. These exports
report charges at collection time, not a final invoice or a subscription price.
"""

import json
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, localcontext
from pathlib import Path


def _time(text):
    if not isinstance(text, str):
        raise ValueError("시간대가 있는 시작·종료 시각이 필요합니다.")
    if text.endswith(" UTC"):
        text = text[:-4] + "Z"
    try:
        value = datetime.fromisoformat(text)
        if value.tzinfo is None:
            raise ValueError
        return value.astimezone(timezone.utc)
    except (ValueError, OverflowError):
        raise ValueError(
            "청구 시각은 시간대를 포함한 ISO 8601 형식이어야 합니다."
        ) from None


def _epoch(value):
    if type(value) is not int:
        raise ValueError("OpenAI 시작·종료 시각은 정수 초 단위여야 합니다.")
    return datetime.fromtimestamp(value, timezone.utc)


def _money(value):
    if isinstance(value, bool) or not isinstance(value, (str, Decimal, int)):
        raise ValueError("청구 금액이 누락됐거나 형식이 잘못됐습니다.")
    if isinstance(value, str) and not re.fullmatch(
        r"-?[0-9]+(?:\.[0-9]+)?(?:[Ee][+-]?[0-9]+)?", value
    ):
        raise ValueError("숫자로 표시된 청구 금액이 필요합니다.")
    amount = Decimal(value)
    if (
        not amount.is_finite()
        or amount.adjusted() > 20
        or amount.as_tuple().exponent < -60
    ):
        raise ValueError("유효한 청구 금액을 확인할 수 없습니다.")
    return amount


def _rows(values):
    if not isinstance(values, list) or not values:
        raise ValueError("청구 내역이 비었습니다. 0원으로 간주하지 않습니다.")
    seen = set()
    for row in values:
        if not isinstance(row, dict):
            raise ValueError("청구 내역의 행 형식이 잘못됐습니다.")
        fingerprint = json.dumps(row, default=str, sort_keys=True)
        if fingerprint in seen:
            raise ValueError(
                "중복된 행이 있습니다. 원본의 세부 구분 필드를 포함해 다시 내보내세요."
            )
        seen.add(fingerprint)
        yield row


def _lines(provider, doc):
    if provider == "gemini":
        for row in _rows(doc):
            if not isinstance(row["credits"], list):
                raise ValueError("Google Cloud 결제 할인 항목을 확인할 수 없습니다.")
            total = _money(row["cost"]) + sum(
                _money(c["amount"]) for c in row["credits"]
            )
            yield (
                _time(row["usage_start_time"]),
                _time(row["usage_end_time"]),
                row["project"]["id"],
                row["currency"],
                total,
            )
        return

    if provider not in ("codex", "claude") or not isinstance(doc, dict):
        raise ValueError("지원하지 않는 청구 형식입니다.")
    if doc.get("has_more") is not False or doc.get("next_page") is not None:
        raise ValueError("전체 청구 페이지가 필요합니다.")
    if provider == "claude":
        refreshed = _time(doc["data_refreshed_at"])
        for row in _rows(doc["data"]):
            end = _time(row["ending_at"])
            if end > refreshed:
                raise ValueError("Anthropic 청구 구간의 갱신이 아직 끝나지 않았습니다.")
            # /analytics/cost returns fractional US cents even though currency is USD.
            cost = row["cost"]
            yield (
                _time(row["starting_at"]),
                end,
                row["group"]["workspace_id"],
                cost["currency"],
                _money(cost["amount"]) / 100,
            )
        return

    seen = set()
    for bucket in _rows(doc["data"]):
        period = _epoch(bucket["start_time"]), _epoch(bucket["end_time"])
        if period in seen:
            raise ValueError("OpenAI 청구 구간이 중복되었습니다.")
        seen.add(period)
        for row in _rows(bucket["results"]):
            if (
                row.get("object", "organization.costs.result")
                != "organization.costs.result"
            ):
                raise ValueError("OpenAI 비용 결과가 아닙니다.")
            yield (
                *period,
                row["project_id"],
                row["amount"]["currency"],
                _money(row["amount"]["value"]),
            )


def reconcile(
    provider: str, source: Path, scope: str, started: str, ended: str
) -> dict:
    """Sum a dedicated project/workspace, never prorating a shared billing window."""
    begin, finish = _time(started), _time(ended)
    if finish <= begin or not isinstance(scope, str) or not scope.strip():
        raise ValueError("전용 프로젝트 또는 워크스페이스와 실행 구간을 확인하세요.")
    currencies, periods = set(), set()
    total = Decimal(0)
    try:
        doc = json.loads(source.read_text(encoding="utf-8-sig"), parse_float=Decimal)
        with localcontext() as ctx:
            ctx.prec = 100
            for left, right, project, unit, amount in _lines(provider, doc):
                if project != scope:
                    raise ValueError("청구 범위가 다르거나 여러 프로젝트가 섞였습니다.")
                if not isinstance(unit, str) or not re.fullmatch("[a-zA-Z]{3}", unit):
                    raise ValueError("청구 통화가 명확하지 않습니다.")
                if provider != "gemini" and unit.upper() != "USD":
                    raise ValueError("달러 기준 청구 단위를 검증할 수 없습니다.")
                if left >= right or right <= begin or left >= finish:
                    raise ValueError("실행과 무관하거나 잘못된 청구 구간이 있습니다.")
                currencies.add(unit.upper())
                periods.add((left, right))
                total += amount
    except (
        OSError,
        OverflowError,
        InvalidOperation,
        TypeError,
        KeyError,
        json.JSONDecodeError,
    ):
        raise ValueError(
            "공급자 청구 원본의 필수 필드와 숫자·시간 형식을 확인하세요."
        ) from None
    if len(currencies) != 1 or not periods:
        raise ValueError("청구 통화가 다르거나 확인 가능한 구간이 없습니다.")
    windows = sorted(periods)
    if (
        windows[0][0] > begin
        or windows[-1][1] < finish
        or any(a[1] != b[0] for a, b in zip(windows, windows[1:]))
    ):
        raise ValueError("실행 구간이 모두 포함되지 않거나 청구 구간이 겹칩니다.")
    return {
        "provider": provider,
        "scope": scope,
        "currency": currencies.pop(),
        "amount": format(total, "f"),
        "period_start": windows[0][0].isoformat().replace("+00:00", "Z"),
        "period_end": windows[-1][1].isoformat().replace("+00:00", "Z"),
    }
