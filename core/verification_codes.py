"""短信验证码的保守提取与临时展示模型。

这里只处理“已经读到的短信正文”，不接触 GUI、网络或磁盘；不保存短信。
只认带安全提示词的短信，并且只把刚收到、尚未过有效期的验证码当作可用。
"""

from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable


DEFAULT_TTL_MINUTES = 5
MAX_TTL_MINUTES = 120
MAX_ACTIVE_CODES = 3
MAX_FUTURE_SKEW_SECONDS = 120

_BIDI_RE = re.compile(r"[\u200e\u200f\u202a-\u202e\u2066-\u2069\ufeff]")
_CODE_KEYWORD = (
    r"(?:验证码|校验码|确认码|动态码|登录码|安全码|短信码"
    r"|verification\s+code|security\s+code|login\s+code"
    r"|one[-\s]?time\s+(?:code|password)|passcode)"
)
_CODE_VALUE = r"(?P<code>(?:[A-Za-z]-)?\d{4,8})(?!\d)"
_AFTER_CODE_RE = re.compile(
    _CODE_KEYWORD + r"[^\d]{0,12}?" + _CODE_VALUE,
    re.IGNORECASE,
)
_BEFORE_CODE_RE = re.compile(
    r"(?<![\dA-Za-z])" + _CODE_VALUE
    + r"\s*(?:是|为|is(?:\s+your)?)\s*(?:您的|你的|your\s+)?"
    + _CODE_KEYWORD,
    re.IGNORECASE,
)
_TTL_PATTERNS = (
    re.compile(
        r"(?:有效期|时效|时限)\s*(?:为|是|:)?\s*(\d{1,3})\s*"
        r"(分钟|分|小时|hours?|hrs?|mins?|minutes?)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(\d{1,3})\s*(分钟|分|小时|hours?|hrs?|mins?|minutes?)\s*"
        r"(?:之内|内|之内)?\s*(?:有效|过期|失效)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:within|valid\s+for|expires?\s+in)\s*(\d{1,3})\s*"
        r"(minutes?|mins?|hours?|hrs?)",
        re.IGNORECASE,
    ),
)
_BRACKET_SERVICE_RE = re.compile(
    r"^\s*(?:【([^】]{1,24})】|\[([^\]]{1,24})\])\s*"
)


@dataclass(frozen=True)
class SmsMessage:
    """UI Automation 读出的消息正文；时间戳统一为本地 epoch 秒。"""

    body: str = field(repr=False)
    sent_at: float | None = None
    incoming: bool = True


@dataclass(frozen=True)
class VerificationCode:
    """一条仍在有效期内的验证码，不应被日志 repr 直接打印。"""

    code: str = field(repr=False)
    service: str
    sent_at: float
    expires_at: float

    def remaining_seconds(self, now: float) -> float:
        return max(0.0, self.expires_at - now)


@dataclass(frozen=True)
class CodeSnapshot:
    """一次读取的结果，可安全传给 UI 线程；验证码本身只放内存。"""

    status: str
    codes: tuple[VerificationCode, ...] = ()
    message: str = ""
    checked_at: float = 0.0


def _clean(text: str) -> str:
    return _BIDI_RE.sub("", unicodedata.normalize("NFKC", str(text or ""))).strip()


def parse_verification_code(text: str) -> str | None:
    """从一条短信正文中取一个验证码；没有安全关键词时返回 None。"""
    norm = _clean(text)
    if not norm:
        return None
    for pattern in (_AFTER_CODE_RE, _BEFORE_CODE_RE):
        match = pattern.search(norm)
        if match:
            return match.group("code").upper()
    return None


def parse_ttl_minutes(text: str) -> int:
    """解析短信自述有效期；没有或超出保守上限时回退/收敛到上限。"""
    norm = _clean(text)
    for pattern in _TTL_PATTERNS:
        match = pattern.search(norm)
        if not match:
            continue
        try:
            value = int(match.group(1))
        except (TypeError, ValueError):
            continue
        unit = match.group(2).casefold()
        if unit in ("小时", "hour", "hours", "hr", "hrs", "h"):
            minutes = value * 60
        else:
            minutes = value
        if minutes > 0:
            return min(MAX_TTL_MINUTES, minutes)
    return DEFAULT_TTL_MINUTES


def extract_verification_code(
    text: str, sent_at: float, now: float | None = None
) -> VerificationCode | None:
    """从带时间戳的短信生成候选；发送时间未知或已过期都不算有效。"""
    try:
        sent = float(sent_at)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(sent):
        return None
    if now is not None and sent > now + MAX_FUTURE_SKEW_SECONDS:
        return None
    code = parse_verification_code(text)
    if not code:
        return None
    norm = _clean(text)
    bracket = _BRACKET_SERVICE_RE.match(norm)
    service = ""
    if bracket:
        service = str(bracket.group(1) or bracket.group(2) or "").strip()
    service = re.sub(r"\s+", " ", service)[:16] or "手机短信"
    expires_at = sent + parse_ttl_minutes(text) * 60.0
    if now is not None and now >= expires_at:
        return None
    return VerificationCode(code=code, service=service, sent_at=sent, expires_at=expires_at)


def active_codes_from_messages(
    messages: Iterable[SmsMessage],
    now: float,
    max_codes: int = MAX_ACTIVE_CODES,
) -> tuple[VerificationCode, ...]:
    """合并完整短信与预览，按验证码去重，保留最新且未过期的少量候选。"""
    chosen: dict[tuple[str, str], VerificationCode] = {}
    for message in messages:
        if not message.incoming or message.sent_at is None or not message.body:
            continue
        item = extract_verification_code(message.body, message.sent_at, now=now)
        if item is None:
            continue
        key = (item.service.casefold(), item.code)
        old = chosen.get(key)
        if old is None or item.expires_at >= old.expires_at:
            chosen[key] = item
    ordered = sorted(
        chosen.values(),
        key=lambda item: (item.sent_at, item.expires_at),
        reverse=True,
    )
    return tuple(ordered[: max(0, int(max_codes))])
