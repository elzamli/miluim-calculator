"""
בדיקות למסך שיבוץ – לפי specs/shibutz/07-testing.md ו-08-parsing.md.
אין גישה לגוגל: load_users ו-append_data_row מוחלפים בזיופים.
הרצה: python -m pytest tests -q
"""
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import shibutz_app as sa  # noqa: E402
from shibutz_app import STATUS_FULL, STATUS_PARTIAL, parse_message  # noqa: E402

# כל הערכים מומצאים
VALID_ID = "123456782"
VALID_PHONE = "0501234567"

LINES = {
    "candidate_name": "*שם המלשב:* ישראל ישראלי",
    "candidate_id": f"*תעודת זהות מלשב:* {VALID_ID}",
    "desired_unit": "*יחידה רצויה:* גבעתי",
    "requester_name": "*שם מבקש(שולח ההודעה):* משה כהן",
    "requester_phone": f"*טלפון מבקש(שולח ההודעה):* {VALID_PHONE}",
    "notes": "*הערות:* ביקש להגיע לגדוד שקד",
}
ORDER = list(LINES)


def msg(**overrides):
    lines = []
    for k in ORDER:
        v = overrides.get(k, LINES[k])
        if v is not None:
            lines.append(v)
    return "\n".join(lines)


EXPECTED_FULL = {
    "candidate_name": "ישראל ישראלי",
    "candidate_id": VALID_ID,
    "desired_unit": "גבעתי",
    "requester_name": "משה כהן",
    "requester_phone": VALID_PHONE,
    "notes": "ביקש להגיע לגדוד שקד",
}


# ─────────────── פירוק: M1–M14 ───────────────

def test_m1_exact_message():
    r = parse_message(msg())
    assert r["status"] == STATUS_FULL
    assert r["values"] == EXPECTED_FULL
    assert r["notes_cell"] == "ביקש להגיע לגדוד שקד"


def test_m2_without_notes():
    r = parse_message(msg(notes=None))
    assert r["status"] == STATUS_FULL
    assert "notes" not in r["values"]
    assert r["notes_cell"] == ""


def test_m3_multiline_notes():
    r = parse_message(msg(notes="*הערות:* שורה 1\nשורה 2\nשורה 3"))
    assert r["status"] == STATUS_FULL
    assert r["notes_cell"] == "שורה 1\nשורה 2\nשורה 3"


def test_m4_other_order():
    text = "\n".join(LINES[k] for k in reversed(ORDER[:-1])) + "\n" + LINES["notes"]
    r = parse_message(text)
    assert r["status"] == STATUS_FULL
    assert r["values"] == EXPECTED_FULL


def test_m5_invisible_chars_from_whatsapp():
    text = "‏" + msg().replace("\n", "\r\n‏").replace(" ", " ", 1)
    r = parse_message(text)
    assert r["status"] == STATUS_FULL
    assert r["values"] == EXPECTED_FULL


def test_m6_eight_digit_id_padded():
    r = parse_message(msg(candidate_id="*תעודת זהות מלשב:* 12345674"))
    assert r["status"] == STATUS_FULL
    assert r["values"]["candidate_id"] == "012345674"


def test_m7_international_phone():
    r = parse_message(msg(requester_phone="*טלפון מבקש(שולח ההודעה):* +972-50-123-4567"))
    assert r["status"] == STATUS_FULL
    assert r["values"]["requester_phone"] == VALID_PHONE


def _assert_partial(r, missing_key, original):
    assert r["status"] == STATUS_PARTIAL
    assert missing_key not in r["values"]
    assert r["notes_cell"] == original.strip()


def test_m8_missing_colon():
    text = msg(desired_unit="*יחידה רצויה* גבעתי")
    r = parse_message(text)
    _assert_partial(r, "desired_unit", text)
    assert r["values"]["candidate_name"] == "ישראל ישראלי"
    assert r["values"]["requester_phone"] == VALID_PHONE


def test_m9_bad_id_checksum():
    text = msg(candidate_id="*תעודת זהות מלשב:* 123456789")
    _assert_partial(parse_message(text), "candidate_id", text)


@pytest.mark.parametrize("raw, expected", [
    ("03-1234567", "031234567"),        # קווי
    ("+972-3-123-4567", "031234567"),   # קווי בפורמט בינלאומי
    ("97231234567", "031234567"),        # קווי עם 972 בלי +
    ("077-1234567", "0771234567"),      # 07X
])
def test_m10_landline_phone(raw, expected):
    r = parse_message(msg(requester_phone=f"*טלפון מבקש(שולח ההודעה):* {raw}"))
    assert r["status"] == STATUS_FULL
    assert r["values"]["requester_phone"] == expected


@pytest.mark.parametrize("raw", ["12345", "01-1234567", "0612345678", "05012345"])
def test_m10b_invalid_phone(raw):
    text = msg(requester_phone=f"*טלפון מבקש(שולח ההודעה):* {raw}")
    _assert_partial(parse_message(text), "requester_phone", text)


def test_m11_missing_phone_line():
    text = msg(requester_phone=None)
    r = parse_message(text)
    _assert_partial(r, "requester_phone", text)
    assert len(r["values"]) == 5  # 4 חובה + הערות


def test_m12_greeting_line():
    text = "היי, מצרף פרטים\n" + msg()
    r = parse_message(text)
    assert r["status"] == STATUS_PARTIAL
    assert {k: v for k, v in r["values"].items()} == EXPECTED_FULL
    assert r["notes_cell"] == text


def test_m13_duplicate_label():
    text = msg() + "\n*שם המלשב:* מישהו אחר"
    # שורת תווית מזוהה אינה שורת המשך של ההערות, ולכן נספרת ככפולה
    _assert_partial(parse_message(text), "candidate_name", text)


def test_max_hebrew_message_fits_body_limit(client):
    big = "*הערות:* " + "😀" * 4990
    assert len(big) <= 5000
    r = post(client, "submit", "TEST01", {"message": big})
    assert r.status_code == 200


def test_m14_free_text():
    text = "סתם טקסט בלי שום מבנה"
    r = parse_message(text)
    assert r["status"] == STATUS_PARTIAL
    assert r["values"] == {}
    assert r["notes_cell"] == text


def test_notes_too_long_is_partial():
    text = msg(notes="*הערות:* " + "א" * 501)
    _assert_partial(parse_message(text), "notes", text)


def test_israeli_id_checksum():
    assert sa.israeli_id_valid("123456782")
    assert sa.israeli_id_valid("012345674")
    assert not sa.israeli_id_valid("123456789")


def test_sheet_safe_formula_prefix():
    assert sa.sheet_safe("=HYPERLINK(1)") == "'=HYPERLINK(1)"
    assert sa.sheet_safe("-x") == "'-x"
    assert sa.sheet_safe("רגיל") == "רגיל"


def test_build_row_layout():
    row = sa.build_row(parse_message(msg()), "בודק א")
    assert row[1:] == ["בודק א", STATUS_FULL, "ישראל ישראלי", VALID_ID, "גבעתי",
                       "משה כהן", VALID_PHONE, "ביקש להגיע לגדוד שקד", ""]
    assert len(row) == len(sa.header_row())
    assert sa.header_row()[-1] == sa.ERRORS_COLUMN


# ─────────────── תיאור שגיאה ───────────────

def test_errors_empty_when_full():
    assert parse_message(msg())["errors"] == []


def test_error_id_checksum_with_digit_count():
    r = parse_message(msg(candidate_id="*תעודת זהות מלשב:* 12345678"))
    assert len(r["errors"]) == 1
    assert r["errors"][0].startswith('ת"ז מלש"ב: ספרת ביקורת שגויה (8 ספרות)')
    assert "12345678" not in r["errors"][0]  # הערך עצמו לא נכתב בתיאור


def test_error_id_not_digits_and_too_long():
    r = parse_message(msg(candidate_id="*תעודת זהות מלשב:* 12a45"))
    assert "שאינם ספרות" in r["errors"][0]
    r = parse_message(msg(candidate_id="*תעודת זהות מלשב:* 1234567890"))
    assert "יותר מ-9 ספרות (10)" in r["errors"][0]


def test_error_missing_line_and_phone_and_unrecognized():
    text = "היי\n" + msg(desired_unit="*יחידה רצויה* גבעתי",
                         requester_phone="*טלפון מבקש(שולח ההודעה):* 12345")
    errors = parse_message(text)["errors"]
    assert errors == [
        "יחידה רצויה: חסרה שורה (או שהמבנה שלה לא *תווית:* ערך)",
        "טלפון מבקש: לא מספר טלפון ישראלי תקין (נייד או קווי)",
        "שורות שלא זוהו: 2 (המבנה הנדרש: *תווית:* ערך)",
    ]


def test_error_duplicate_and_length():
    text = msg(desired_unit="*יחידה רצויה:* א") + "\n*שם המלשב:* מישהו אחר"
    errors = parse_message(text)["errors"]
    assert 'שם המלש"ב: מופיע 2 פעמים' in errors
    assert "יחידה רצויה: קצר מדי (לפחות 2 תווים)" in errors


def test_error_column_in_row():
    r = parse_message(msg(requester_phone=None))
    row = sa.build_row(r, "בודק א")
    assert row[-1] == "טלפון מבקש: חסרה שורה (או שהמבנה שלה לא *תווית:* ערך)"


class FakeWs:
    def __init__(self, header):
        self.header, self.appended, self.updated = header, [], []

    def row_values(self, n):
        return list(self.header)

    def append_row(self, row, **kw):
        self.appended.append(row)

    def update(self, values=None, range_name=None, **kw):
        self.updated.append((range_name, values))


def test_header_written_when_empty():
    ws = FakeWs([])
    sa._ensure_header(ws)
    assert ws.appended == [sa.header_row()] and ws.updated == []


def test_header_extended_for_old_sheet():
    ws = FakeWs(sa.header_row()[:-1])  # גיליון מלפני עמודת תיאור השגיאה
    sa._ensure_header(ws)
    assert ws.updated == [("A1", [sa.header_row()])] and ws.appended == []


def test_header_untouched_when_different():
    for header in (sa.header_row(), ["משהו", "אחר"]):
        ws = FakeWs(header)
        sa._ensure_header(ws)
        assert ws.updated == [] and ws.appended == []


# ─────────────── API ───────────────

USERS = {"TEST01": "בודק א"}


@pytest.fixture
def client(monkeypatch):
    from flask import Flask
    sa.reset_state()
    rows = []
    monkeypatch.setattr(sa, "load_users", lambda: dict(USERS))
    monkeypatch.setattr(sa, "append_data_row", lambda row: rows.append(row))
    sheet = []  # (timestamp, ת"ז) שכבר "בגיליון"
    monkeypatch.setattr(sa, "load_recent_rows", lambda: list(sheet))
    devices = []  # (שם, מכשיר) שנשלחו ל-track_device
    monkeypatch.setattr(sa, "track_device", lambda n, d, now=None: devices.append((n, d)))
    app = Flask(__name__)
    app.register_blueprint(sa.shibutz_bp)
    c = app.test_client()
    c.rows = rows
    c.sheet = sheet
    c.devices = devices
    return c


def post(c, path, code=None, body=None, ip="1.1.1.1", device=None):
    headers = {"X-Forwarded-For": ip}
    if device is not None:
        headers["X-Device-Id"] = device
    if code is not None:
        headers["X-Access-Code"] = code
    # כמו JSON.stringify בדפדפן: UTF-8 גולמי, בלי \\u escapes
    return c.post(f"/shibutz/api/{path}", headers=headers,
                  data=json.dumps(body or {}, ensure_ascii=False).encode("utf-8"),
                  content_type="application/json")


def test_a1_verify_without_code(client):
    r = post(client, "verify")
    assert r.status_code == 401 and r.json["error"] == "invalid_code"


def test_a2_verify_ok(client):
    r = post(client, "verify", "TEST01")
    assert r.status_code == 200 and r.json == {"ok": True, "name": "בודק א"}
    assert r.headers["Cache-Control"] == "no-store"


def test_a3_inactive_user(client, monkeypatch):
    monkeypatch.setattr(sa, "load_users", lambda: {})
    assert post(client, "verify", "TEST02").status_code == 401


def test_a4_lockout_after_5_bad_codes(client):
    codes = [post(client, "verify", "WRONG").status_code for _ in range(6)]
    assert codes == [401] * 5 + [429]
    # גם קוד נכון חסום מאותו IP
    assert post(client, "verify", "TEST01").status_code == 429
    # IP אחר לא מושפע
    assert post(client, "verify", "TEST01", ip="2.2.2.2").status_code == 200


def test_a5_submit_ok_writes_row(client):
    r = post(client, "submit", "TEST01", {"message": msg(), "website": ""})
    assert r.status_code == 200 and r.json == {"ok": True}
    assert len(client.rows) == 1
    assert client.rows[0][1:4] == ["בודק א", STATUS_FULL, "ישראל ישראלי"]


def test_a6_partial_is_accepted(client):
    r = post(client, "submit", "TEST01", {"message": msg(requester_phone=None)})
    assert r.status_code == 200
    assert client.rows[0][2] == STATUS_PARTIAL


BAD_ID_MSG = msg(candidate_id="*תעודת זהות מלשב:* 12345678")


def test_invalid_id_warns_without_writing(client):
    r = post(client, "submit", "TEST01", {"message": BAD_ID_MSG})
    assert r.status_code == 422 and r.json["error"] == "invalid_id"
    assert r.json["detail"].startswith("ספרת ביקורת שגויה (8 ספרות)")
    assert "12345678" not in r.json["detail"]
    assert client.rows == []


def test_invalid_id_confirmed_is_written(client):
    r = post(client, "submit", "TEST01", {"message": BAD_ID_MSG, "confirm_invalid_id": True})
    assert r.status_code == 200
    row = client.rows[0]
    assert row[2] == STATUS_PARTIAL and row[4] == ""   # עמודת ת"ז נשארת ריקה
    assert row[-1].endswith(sa.CONFIRMED_INVALID_ID_NOTE)


def test_confirm_flag_must_be_true(client):
    r = post(client, "submit", "TEST01", {"message": BAD_ID_MSG, "confirm_invalid_id": "yes"})
    assert r.status_code == 422


def test_missing_id_line_is_not_warned(client):
    r = post(client, "submit", "TEST01", {"message": msg(candidate_id=None)})
    assert r.status_code == 200 and client.rows[0][2] == STATUS_PARTIAL


def test_other_errors_are_not_warned(client):
    text = msg(requester_phone="*טלפון מבקש(שולח ההודעה):* 12345")
    assert post(client, "submit", "TEST01", {"message": text}).status_code == 200


def test_a8_too_long(client):
    r = post(client, "submit", "TEST01", {"message": "a" * 5001})
    assert r.status_code == 400 and r.json["error"] == "message_too_long"
    assert client.rows == []


def test_a8b_empty(client):
    r = post(client, "submit", "TEST01", {"message": "   "})
    assert r.status_code == 400 and r.json["error"] == "empty_message"


def test_a9_honeypot(client):
    r = post(client, "submit", "TEST01", {"message": msg(), "website": "http://spam"})
    assert r.status_code == 200 and r.json == {"ok": True}
    assert client.rows == []


def test_a11_rate_limit_per_code(client):
    codes = [post(client, "submit", "TEST01", {"message": "x"}).status_code for _ in range(11)]
    assert codes == [200] * 10 + [429]


def test_a12_body_too_large(client):
    r = post(client, "submit", "TEST01", {"message": "a" * 30000})
    assert r.status_code == 413


def test_a14_unavailable(client, monkeypatch):
    def boom():
        raise sa.SheetsUnavailable("missing config")
    monkeypatch.setattr(sa, "load_users", boom)
    r = post(client, "verify", "TEST01")
    assert r.status_code == 503 and r.json["error"] == "unavailable"


def test_a16_static_whitelist(client):
    assert client.get("/shibutz/").status_code == 200
    assert client.get("/shibutz/sw.js").status_code == 200
    assert client.get("/shibutz/icon-192.png?v=4").status_code == 200
    m = client.get("/shibutz/manifest.webmanifest")
    assert m.status_code == 200 and m.mimetype == "application/manifest+json"
    assert client.get("/shibutz/fields.json").status_code == 404
    assert client.get("/shibutz/../shibutz_app.py").status_code == 404
    assert client.get("/shibutz/index.html").status_code == 404


def test_submit_after_block_returns_401(client, monkeypatch):
    assert post(client, "submit", "TEST01", {"message": msg()}).status_code == 200
    monkeypatch.setattr(sa, "load_users", lambda: {})
    sa._users_cache.update(at=0.0)  # מדמה שעברה דקה
    assert post(client, "submit", "TEST01", {"message": msg()}).status_code == 401


# ─────────────── רגרסיה: המחשבונים לא השתנו ───────────────

def test_regression_existing_routes():
    import miluim_calculator as mc
    c = mc.app.test_client()
    assert c.get("/health").status_code == 200
    assert c.get("/").status_code == 200
    assert c.get("/nofesh").status_code == 200
    assert c.get("/fighter").status_code == 200
    assert c.get("/s/test").status_code == 302
    assert c.get("/f/test").status_code == 302
    assert c.get("/shibutz/").status_code == 200
    assert c.get("/shibutz").status_code in (301, 308)


# ─────────────── תבנית ונתוני דמה ───────────────

def test_template_text_has_all_labels_in_order():
    lines = sa.template_text().splitlines()
    assert [l.split(":*")[0].lstrip("*") for l in lines] == [f["label"] for f in sa.FIELDS]
    assert lines[1] == "*תעודת זהות מלשב:* 000000000"


def test_template_endpoint_requires_code(client):
    assert post(client, "template").status_code == 401
    r = post(client, "template", "TEST01")
    assert r.status_code == 200 and r.json["template"] == sa.template_text()


def test_unedited_template_is_flagged():
    r = parse_message(sa.template_text())
    assert r["status"] == STATUS_PARTIAL
    assert set(r["invalid"]) == {"candidate_id", "requester_phone"}
    assert r["values"]["desired_unit"] == "גולני"   # ערך אמיתי אפשרי, לא נחסם


def test_dummy_id_triggers_warning(client):
    text = msg(candidate_id="*תעודת זהות מלשב:* 000000000")
    r = post(client, "submit", "TEST01", {"message": text})
    assert r.status_code == 422 and r.json["detail"] == sa.DUMMY_VALUE_PROBLEM
    assert client.rows == []


def test_dummy_phone_is_noted(client):
    text = msg(requester_phone="*טלפון מבקש(שולח ההודעה):* 050-0000000")
    assert post(client, "submit", "TEST01", {"message": text}).status_code == 200
    assert client.rows[0][-1] == "טלפון מבקש: " + sa.DUMMY_VALUE_PROBLEM


# ─────────────── כפילויות ת"ז ───────────────

def _days_ago(n):
    return (sa.datetime.now(sa.TZ) - sa.timedelta(days=n)).strftime(sa.TIMESTAMP_FORMAT)


def test_duplicate_within_window_is_noted(client):
    ts = _days_ago(3)
    client.sheet.append((ts, VALID_ID))
    assert post(client, "submit", "TEST01", {"message": msg()}).status_code == 200
    row = client.rows[0]
    assert row[2] == STATUS_FULL                      # לא משנה סטטוס
    assert row[-1] == f'ת"ז מלש"ב: נשלחה כבר ב-{ts[:10]}'


def test_duplicate_outside_window_is_ignored(client):
    client.sheet.append((_days_ago(sa.DUPLICATE_WINDOW_DAYS + 1), VALID_ID))
    post(client, "submit", "TEST01", {"message": msg()})
    assert client.rows[0][-1] == ""


def test_back_to_back_duplicate_uses_cache(client):
    post(client, "submit", "TEST01", {"message": msg()})
    post(client, "submit", "TEST01", {"message": msg()})
    assert client.rows[0][-1] == ""
    assert "נשלחה כבר ב-" in client.rows[1][-1]


def test_duplicate_check_failure_does_not_block(client, monkeypatch):
    def boom():
        raise sa.SheetsUnavailable("read failed")
    monkeypatch.setattr(sa, "load_recent_rows", boom)
    assert post(client, "submit", "TEST01", {"message": msg()}).status_code == 200
    assert client.rows[0][-1] == ""


def test_load_recent_rows_reads_two_columns(monkeypatch):
    class Ws:
        def batch_get(self, ranges):
            assert ranges == ["A2:A", "E2:E"]
            return [[["2026-12-01 10:00:00"], ["2026-12-02 10:00:00"]], [[VALID_ID]]]
    monkeypatch.setattr(sa, "_tab", lambda *a: Ws())
    assert sa.load_recent_rows() == [("2026-12-01 10:00:00", VALID_ID), ("2026-12-02 10:00:00", "")]


# ─────────────── כותרות אבטחה ───────────────

def test_security_headers_on_shibutz_only():
    import base64
    import hashlib
    import re
    import miluim_calculator as mc
    c = mc.app.test_client()
    page = c.get("/shibutz/")
    csp = page.headers["Content-Security-Policy"]
    assert "frame-ancestors 'self'" in csp and "object-src 'none'" in csp
    assert page.headers["X-Content-Type-Options"] == "nosniff"
    assert page.headers["Referrer-Policy"] == "no-referrer"
    # ה-hash ב-CSP תואם לסקריפט כפי שהדפדפן מחשב אותו: אחרי נרמול ירידות שורה ל-LF
    data = page.data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    script = re.search(rb"<script>(.*?)</script>", data, re.S).group(1)
    expected = "sha256-" + base64.b64encode(hashlib.sha256(script).digest()).decode()
    assert f"'{expected}'" in csp
    assert "Content-Security-Policy" in c.post("/shibutz/api/verify").headers
    assert "Content-Security-Policy" not in c.get("/").headers   # המחשבונים לא מושפעים


# ─────────────── ניחוש קודים מכתובות רבות ───────────────

def test_global_bad_code_limit_blocks_only_failing_ips(client, capsys):
    limit = sa.LIMIT_BAD_CODE_GLOBAL[0]
    for i in range(limit):
        assert post(client, "verify", "WRONG", ip=f"10.0.{i // 250}.{i % 250}").status_code == 401
    # כתובת שכבר טעתה: חסומה, גם עם קוד נכון
    assert post(client, "verify", "TEST01", ip="10.0.0.0").status_code == 429
    # כתובת חדשה עם קוד נכון: לא מושפעת
    assert post(client, "verify", "TEST01", ip="9.9.9.9").status_code == 200
    # כתובת חדשה עם קוד שגוי: מקבלת ניסיון, ואחריו נחסמת
    assert post(client, "verify", "WRONG", ip="8.8.8.8").status_code == 401
    assert post(client, "verify", "WRONG", ip="8.8.8.8").status_code == 429
    assert capsys.readouterr().out.count("ALERT brute_force_suspected") == 1


# ─────────────── מזהה מכשיר ───────────────

DEV_A = "11111111-aaaa-4bbb-8ccc-000000000001"
DEV_B = "22222222-aaaa-4bbb-8ccc-000000000002"


def test_device_header_is_passed(client):
    post(client, "verify", "TEST01", device=DEV_A)
    post(client, "submit", "TEST01", {"message": msg()}, device=DEV_A)
    assert client.devices == [("בודק א", DEV_A), ("בודק א", DEV_A)]


class FakeDevicesWs:
    def __init__(self, rows=None):
        self.rows = [list(sa.DEVICES_HEADER_ROW)] + (rows or [])
        self.updates = []

    def get_all_values(self):
        return [list(r) for r in self.rows]

    def append_row(self, row, **kw):
        self.rows.append(list(row))
        return {"updates": {"updatedRange": f"devices!A{len(self.rows)}:E{len(self.rows)}"}}

    def update_cell(self, row, col, value):
        self.updates.append((row, col, value))
        self.rows[row - 1][col - 1] = value


@pytest.fixture
def devices_ws(monkeypatch):
    sa.reset_state()
    ws = FakeDevicesWs()
    monkeypatch.setattr(sa, "_devices_ws", lambda: ws)
    return ws


def test_first_device_no_alert(devices_ws):
    assert sa.track_device("בודק א", DEV_A) is None
    assert devices_ws.rows[1][:2] == ["בודק א", DEV_A] and devices_ws.rows[1][4] == ""


def test_second_device_alerts(devices_ws, capsys):
    sa.track_device("בודק א", DEV_A)
    alert = sa.track_device("בודק א", DEV_B)
    assert alert == "מכשיר נוסף לאותו משתמש (2 מכשירים)"
    assert devices_ws.rows[2][4] == alert
    assert "ALERT device_added" in capsys.readouterr().out


def test_same_device_no_new_row_and_daily_touch(devices_ws):
    t0 = sa.datetime(2026, 12, 1, 10, 0, tzinfo=sa.TZ)
    sa.track_device("בודק א", DEV_A, now=t0)
    sa.track_device("בודק א", DEV_A, now=t0 + sa.timedelta(hours=2))
    assert len(devices_ws.rows) == 2 and devices_ws.updates == []
    sa.track_device("בודק א", DEV_A, now=t0 + sa.timedelta(days=1, hours=1))
    assert devices_ws.updates == [(2, 4, "2026-12-02 11:00:00")]


def test_other_user_same_device_is_separate(devices_ws):
    sa.track_device("בודק א", DEV_A)
    assert sa.track_device("בודק ב", DEV_A) is None   # שני משתמשים באותו טלפון: לא התרעה על אף אחד


def test_existing_rows_are_loaded(monkeypatch):
    sa.reset_state()
    ws = FakeDevicesWs([["בודק א", DEV_A, "2026-12-01 10:00:00", "2026-12-01 10:00:00", ""]])
    monkeypatch.setattr(sa, "_devices_ws", lambda: ws)
    assert sa.track_device("בודק א", DEV_B) == "מכשיר נוסף לאותו משתמש (2 מכשירים)"


@pytest.mark.parametrize("bad", ["", "short", "x" * 65, "bad id with spaces", "=HYPERLINK(1)"])
def test_invalid_device_id_ignored(devices_ws, bad):
    assert sa.track_device("בודק א", bad) is None
    assert len(devices_ws.rows) == 1


def test_device_tracking_failure_never_raises(monkeypatch):
    sa.reset_state()

    def boom():
        raise RuntimeError("sheet down")
    monkeypatch.setattr(sa, "_devices_ws", boom)
    assert sa.track_device("בודק א", DEV_A) is None
