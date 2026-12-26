from __future__ import annotations

from core.verification_codes import (
    CodeSnapshot,
    DEFAULT_TTL_MINUTES,
    MAX_ACTIVE_CODES,
    MAX_TTL_MINUTES,
    SmsMessage,
    active_codes_from_messages,
    extract_verification_code,
    parse_ttl_minutes,
    parse_verification_code,
)


def test_parse_verification_code_requires_security_keyword():
    assert parse_verification_code("【某银行】您的验证码为：123456，请勿泄露。") == "123456"
    assert parse_verification_code("Your verification code is 482913.") == "482913"
    assert parse_verification_code("验证码：Ｇ-123456") == "G-123456"
    assert parse_verification_code("886644 是您的登录码") == "886644"
    assert parse_verification_code("订单 123456 已发货，请查收。") is None
    assert parse_verification_code("验证码 123456789 不是候选") is None
    assert parse_verification_code("") is None


def test_parse_ttl_minutes_defaults_caps_and_units():
    assert parse_ttl_minutes("【银行】验证码 123456，请及时使用。") == DEFAULT_TTL_MINUTES
    assert parse_ttl_minutes("验证码 5 分钟内有效。") == 5
    assert parse_ttl_minutes("验证码有效期：10 分钟。") == 10
    assert parse_ttl_minutes("验证码有效期 2 小时。") == 120
    assert parse_ttl_minutes("This security code expires in 3 hours after sending.") == MAX_TTL_MINUTES
    assert parse_ttl_minutes("验证码有效期 999 分钟。") == MAX_TTL_MINUTES
    assert parse_ttl_minutes("验证码有效期 0 分钟。") == DEFAULT_TTL_MINUTES


def test_extract_verification_code_time_window_and_service():
    now = 1_000_000.0
    valid = extract_verification_code("【测试银行】您的验证码是 123456，5 分钟内有效。", now - 61, now)
    assert valid is not None
    assert valid.code == "123456"
    assert valid.service == "测试银行"
    assert valid.expires_at == now - 61 + 300
    assert valid.remaining_seconds(now) == 239

    assert extract_verification_code("【测试银行】验证码 123456，5 分钟内有效。", now - 300, now) is None
    assert extract_verification_code("验证码 123456，5 分钟内有效。", now + 121, now) is None
    assert extract_verification_code("验证码 123456，5 分钟内有效。", now + 119, now) is not None
    assert extract_verification_code("订单 123456 已送达。", now - 10, now) is None


def test_active_codes_dedup_sort_and_ignore_outgoing():
    now = 2_000_000.0
    messages = [
        SmsMessage("【甲】验证码 111111，5分钟内有效。", now - 120),
        SmsMessage("【甲】验证码 111111，10分钟内有效。", now - 90),
        SmsMessage("【乙】校验码 222222，2分钟内有效。", now - 60),
        SmsMessage("【丙】验证码 333333，5分钟内有效。", now - 10, incoming=False),
        SmsMessage("【丁】验证码 444444，5分钟内有效。", now - 10),
        SmsMessage("【戊】登录码 555555，5分钟内有效。", now - 200),
        SmsMessage("【己】验证码 666666，5分钟内有效。", now - 5),
        SmsMessage("普通消息", now - 1),
    ]
    active = active_codes_from_messages(messages, now)
    assert [item.code for item in active] == ["666666", "444444", "222222"]
    assert len(active) == MAX_ACTIVE_CODES
    assert all(item.code != "333333" for item in active)
    capped = active_codes_from_messages(messages, now, max_codes=1)
    assert [item.code for item in capped] == ["666666"]

    # 同服务同码保留过期更晚的完整版本，不重复列出预览版本。
    deduped = active_codes_from_messages(messages[:2], now)
    assert len(deduped) == 1
    assert deduped[0].expires_at == now - 90 + 600


def test_sensitive_values_are_not_in_dataclass_repr():
    now = 3_000_000.0
    item = extract_verification_code("【测试】验证码 765432，5分钟内有效。", now - 1, now)
    assert item is not None
    snapshot = CodeSnapshot("ok", (item,), "已读取", now)
    assert "765432" not in repr(item)
    assert "765432" not in repr(snapshot)
    assert "验证码 765432" not in repr(SmsMessage("验证码 765432", now))
