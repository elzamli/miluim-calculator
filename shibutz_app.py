"""
shibutz_app.py – מסך שיבוץ (PWA) בנתיב /shibutz/

מודול עצמאי לחלוטין מהמחשבונים. מחובר לאפליקציה רק דרך register_blueprint
ב-create_flask_app(). ראו specs/shibutz/ לתיאור המלא.

תלוי רק ב-Flask ובספריה הסטנדרטית בזמן ייבוא; gspread נטען רק בעת פנייה לגיליון,
כך שתקלה בהגדרות Google לא מפילה את המחשבונים.
"""

import base64
import hashlib
import hmac
import json
import os
import re
import threading
import time
import unicodedata
from collections import defaultdict, deque
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, jsonify, request, send_from_directory

# ─────────────────────────────────────────────
# הגדרות
# ─────────────────────────────────────────────

STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "shibutz")
FIELDS_PATH = os.path.join(STATIC_DIR, "fields.json")
TZ = ZoneInfo("Asia/Jerusalem")

MAX_BODY_BYTES = 24 * 1024  # 5,000 תווים × עד 4 בייט (אימוג'י) + מעטפת JSON
USERS_CACHE_SECONDS = 60
USERS_STALE_MAX_SECONDS = 600

# (מספר, חלון בשניות)
LIMIT_BAD_CODE_PER_IP = (5, 15 * 60)
LIMIT_BAD_CODE_GLOBAL = (30, 60 * 60)  # קודים שגויים מכל הכתובות יחד בשעה
GLOBAL_BAD_KEY = "bad:*"
LIMIT_SUBMIT_PER_CODE_MIN = (10, 60)
LIMIT_SUBMIT_PER_CODE_DAY = (300, 24 * 60 * 60)
LIMIT_SUBMIT_PER_IP_MIN = (20, 60)

STATUS_FULL = "תקין"
STATUS_PARTIAL = "חלקי"
NOTES_KEY = "notes"
ERRORS_COLUMN = "תיאור שגיאה"
ERRORS_SEPARATOR = "; "
ID_KEY = "candidate_id"
DUPLICATE_WINDOW_DAYS = 30
DUPLICATE_CACHE_SECONDS = 60
TIMESTAMP_FORMAT = "%Y-%m-%d %H:%M:%S"
DUPLICATE_NOTE = "נשלחה כבר ב-"
CONFIRMED_INVALID_ID_NOTE = 'המשתמש אישר "שלח בכל זאת" למרות ת"ז לא תקינה'

# קבצים סטטיים מותרים: שם → (Content-Type, Cache-Control)
_NO_CACHE = "no-cache"
_LONG_CACHE = "public, max-age=604800"
STATIC_WHITELIST = {
    "manifest.webmanifest": ("application/manifest+json", _NO_CACHE),
    "sw.js": ("application/javascript", _NO_CACHE),
    "icon-192.png": ("image/png", _LONG_CACHE),
    "icon-512.png": ("image/png", _LONG_CACHE),
    "icon-maskable-512.png": ("image/png", _LONG_CACHE),
}


def _inline_script_hash():
    """
    hash של הסקריפט היחיד בתוך index.html, כדי שמדיניות CSP תתיר רק אותו
    ותחסום כל סקריפט אחר שיוזרק לדף.
    """
    with open(os.path.join(STATIC_DIR, "index.html"), encoding="utf-8", newline="") as f:
        html = f.read()
    # הדפדפן מנרמל ירידות שורה (CRLF/CR → LF) לפני חישוב ה-hash, לפי תקן HTML.
    # לכן מנרמלים גם כאן, וה-hash נכון בין אם הקובץ נשמר ב-CRLF (Windows) או ב-LF (Render).
    html = html.replace("\r\n", "\n").replace("\r", "\n")
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    if len(scripts) != 1:
        raise RuntimeError("index.html must contain exactly one inline <script>")
    digest = hashlib.sha256(scripts[0].encode("utf-8")).digest()
    return "sha256-" + base64.b64encode(digest).decode("ascii")


SECURITY_HEADERS = {
    "Content-Security-Policy": "; ".join([
        "default-src 'self'",
        f"script-src 'self' '{_inline_script_hash()}'",
        "style-src 'self' 'unsafe-inline'",
        "img-src 'self' data:",
        "connect-src 'self'",
        "manifest-src 'self'",
        "worker-src 'self'",
        "object-src 'none'",
        "base-uri 'none'",
        "form-action 'self'",
        "frame-ancestors 'self'",
    ]),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Strict-Transport-Security": "max-age=31536000",
}


def _load_fields_config():
    with open(FIELDS_PATH, encoding="utf-8") as f:
        return json.load(f)


FIELDS_CONFIG = _load_fields_config()
FIELDS = FIELDS_CONFIG["fields"]
MAX_MESSAGE_LENGTH = int(FIELDS_CONFIG.get("maxMessageLength", 5000))
ID_COLUMN = next(f["column"] for f in FIELDS if f["key"] == ID_KEY)


# ─────────────────────────────────────────────
# פירוק ההודעה (פונקציות טהורות, ללא גישה לרשת)
# ─────────────────────────────────────────────

_INVISIBLE = re.compile("[‎‏‪-‮⁦-⁩﻿]")
_LINE_PATTERNS = [
    (f, re.compile(r"^\s*\*" + re.escape(f["label"]) + r":\*\s*(.*?)\s*$"))
    for f in FIELDS
]


def normalize_text(text):
    """נרמול 'בלתי נראה' בלבד: כיווניות, רווח קשיח, ירידות שורה, NFC."""
    text = unicodedata.normalize("NFC", text)
    text = _INVISIBLE.sub("", text)
    text = text.replace(" ", " ").replace("\r\n", "\n").replace("\r", "\n")
    return text


def _strip_controls(value, multiline=False):
    keep = {"\n"} if multiline else set()
    return "".join(
        ch for ch in value
        if ch in keep or unicodedata.category(ch) != "Cc"
    )


def israeli_id_valid(digits9):
    total = 0
    for i, ch in enumerate(digits9):
        n = int(ch) * (1 if i % 2 == 0 else 2)
        total += n - 9 if n > 9 else n
    return total % 10 == 0


# נייד 05X, מספרי 07X (10 ספרות), קווי 02/03/04/08/09 (9 ספרות)
_IL_PHONE = re.compile(r"0[57]\d{8}|0[23489]\d{7}")


def _validate(field, raw):
    """
    מחזיר (ערך מנורמל, None) אם תקין, אחרת (None, תיאור הבעיה).
    התיאור לא כולל את הערך עצמו.
    """
    multiline = bool(field.get("multiline"))
    value = _strip_controls(raw, multiline).strip()
    ftype = field.get("type", "text")

    if not value:
        return None, "ריק"

    if ftype == "israeli_id":
        digits = re.sub(r"[\s\-]", "", value)
        if not re.fullmatch(r"\d+", digits):
            return None, "מכיל תווים שאינם ספרות"
        if len(digits) > 9:
            return None, f"יותר מ-9 ספרות ({len(digits)})"
        padded = digits.zfill(9)
        if not israeli_id_valid(padded):
            return None, (f"ספרת ביקורת שגויה ({len(digits)} ספרות), "
                          "כנראה חסרה ספרה או שיש טעות הקלדה")
        return padded, None

    if ftype == "il_phone":
        phone = re.sub(r"[\s\-().]", "", value)
        if phone.startswith("+972"):
            phone = "0" + phone[4:]
        elif phone.startswith("972") and len(phone) in (11, 12):
            phone = "0" + phone[3:]
        if _IL_PHONE.fullmatch(phone):
            return phone, None
        return None, "לא מספר טלפון ישראלי תקין (נייד או קווי)"

    # text
    if not multiline:
        value = re.sub(r"\s+", " ", value)
    min_len = int(field.get("minLength", 0))
    if len(value) < min_len:
        return None, f"קצר מדי (לפחות {min_len} תווים)"
    if "maxLength" in field and len(value) > int(field["maxLength"]):
        return None, f"ארוך מדי (עד {field['maxLength']} תווים)"
    return value, None


DUMMY_VALUE_PROBLEM = "ערך דמה מהתבנית לא הוחלף"

# ערכי דמה שאסור שיגיעו כמו שהם (rejectExample: ת"ז וטלפון, שאינם יכולים להיות אמיתיים),
# מנורמלים כמו ערך אמיתי. שם או יחידה מהתבנית יכולים להיות אמיתיים, ולכן לא נבדקים.
_EXAMPLES = {
    f["key"]: (_validate(f, f["example"])[0] or f["example"])
    for f in FIELDS if f.get("example") and f.get("rejectExample")
}


def template_text():
    """תבנית ההודעה עם נתוני דמה, לפי סדר השדות ב-fields.json."""
    return "\n".join(f"*{f['label']}:* {f.get('example', '')}".rstrip() for f in FIELDS)


def parse_message(message):
    """
    מפרק הודעה לפי specs/shibutz/08-parsing.md.
    מחזיר dict: status ('תקין'/'חלקי'), values (key → ערך תקין בלבד),
    notes_cell (מה שנכתב לעמודת ההערות), errors (תיאורי הבעיות, ריק אם תקין).
    """
    text = normalize_text(message)

    raw = {}            # key → רשימת שורות
    counts = defaultdict(int)
    unrecognized = 0
    multiline_key = None

    for line in text.split("\n"):
        matched = None
        for field, pattern in _LINE_PATTERNS:
            m = pattern.match(line)
            if m:
                matched = (field, m.group(1))
                break

        if matched:
            field, value = matched
            key = field["key"]
            counts[key] += 1
            raw[key] = [value]
            multiline_key = key if field.get("multiline") else None
        elif multiline_key:
            raw[multiline_key].append(line)
        elif line.strip():
            unrecognized += 1

    values = {}
    errors = []
    invalid = {}  # key → תיאור הבעיה, רק לשורה שקיימת פעם אחת וערכה לא תקין
    for field in FIELDS:
        key, column = field["key"], field["column"]
        if counts[key] > 1:
            errors.append(f"{column}: מופיע {counts[key]} פעמים")
            continue
        if key not in raw:
            if field.get("required"):
                errors.append(f"{column}: חסרה שורה (או שהמבנה שלה לא *תווית:* ערך)")
            continue
        joined = "\n".join(raw[key]).strip()
        if not joined and not field.get("required"):
            continue
        valid, problem = _validate(field, joined)
        if not problem and key in _EXAMPLES and valid == _EXAMPLES[key]:
            valid, problem = None, DUMMY_VALUE_PROBLEM
        if problem:
            errors.append(f"{column}: {problem}")
            invalid[key] = problem
        else:
            values[key] = valid

    if unrecognized:
        errors.append(f"שורות שלא זוהו: {unrecognized} (המבנה הנדרש: *תווית:* ערך)")

    if not errors:
        status = STATUS_FULL
        notes_cell = values.get(NOTES_KEY, "")
    else:
        status = STATUS_PARTIAL
        notes_cell = text.strip()

    return {"status": status, "values": values, "notes_cell": notes_cell,
            "errors": errors, "invalid": invalid}


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sheet_safe(value):
    """מניעת הזרקת נוסחאות לגיליון."""
    value = "" if value is None else str(value)
    return "'" + value if value.startswith(_FORMULA_PREFIXES) else value


def header_row():
    return (["timestamp", "sender", "סטטוס"] + [f["column"] for f in FIELDS]
            + [ERRORS_COLUMN])


def build_row(parsed, sender, now=None):
    now = now or datetime.now(TZ)
    row = [now.strftime(TIMESTAMP_FORMAT), sender, parsed["status"]]
    for f in FIELDS:
        if f["key"] == NOTES_KEY:
            row.append(parsed["notes_cell"])
        else:
            row.append(parsed["values"].get(f["key"], ""))
    row.append(ERRORS_SEPARATOR.join(parsed.get("errors", [])))
    return [sheet_safe(v) for v in row]


# ─────────────────────────────────────────────
# Google Sheets (נטען רק בעת הצורך)
# ─────────────────────────────────────────────

class SheetsUnavailable(Exception):
    pass


_sheet_lock = threading.Lock()
_spreadsheet = None
_header_checked = False


def _get_spreadsheet():
    global _spreadsheet
    with _sheet_lock:
        if _spreadsheet is not None:
            return _spreadsheet
        sa_json = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
        sheet_id = os.environ.get("SHIBUTZ_SHEET_ID")
        if not sa_json or not sheet_id:
            raise SheetsUnavailable("missing GOOGLE_SERVICE_ACCOUNT_JSON or SHIBUTZ_SHEET_ID")
        try:
            import gspread
            client = gspread.service_account_from_dict(json.loads(sa_json))
            _spreadsheet = client.open_by_key(sheet_id)
        except Exception as e:  # noqa: BLE001 – כל כשל מתורגם ל-503
            raise SheetsUnavailable(f"{type(e).__name__}: {e}") from e
        return _spreadsheet


def _tab(env_name, default):
    try:
        return _get_spreadsheet().worksheet(os.environ.get(env_name, default))
    except SheetsUnavailable:
        raise
    except Exception as e:  # noqa: BLE001
        raise SheetsUnavailable(f"{type(e).__name__}: {e}") from e


def load_users():
    """קורא את לשונית users ומחזיר dict קוד → שם (פעילים בלבד)."""
    try:
        rows = _tab("SHIBUTZ_USERS_TAB", "users").get_all_values()
    except SheetsUnavailable:
        raise
    except Exception as e:  # noqa: BLE001
        raise SheetsUnavailable(f"{type(e).__name__}: {e}") from e
    if not rows:
        return {}
    header = [h.strip().lower() for h in rows[0]]
    try:
        i_code, i_name = header.index("code"), header.index("name")
    except ValueError:
        raise SheetsUnavailable("users tab must have 'code' and 'name' headers")
    i_active = header.index("active") if "active" in header else None

    users, dupes = {}, set()
    for r in rows[1:]:
        cell = lambda i: r[i].strip() if i is not None and i < len(r) else ""  # noqa: E731
        code, name, active = cell(i_code), cell(i_name), cell(i_active)
        if not code or not name:
            continue
        if active.lower() in ("לא", "no", "false", "0"):
            continue
        if code in users or code in dupes:
            dupes.add(code)
            users.pop(code, None)
            continue
        users[code] = name
    if dupes:
        _log(f"warning duplicate_codes count={len(dupes)}")
    return users


def _ensure_header(ws):
    """
    לשונית ריקה: כותב את שורת הכותרות.
    כותרות קיימות שהן התחלה של הכותרות הנוכחיות (למשל מלפני שנוספה עמודת
    "תיאור שגיאה"): משלים את העמודות החסרות בסוף. בכל מצב אחר לא נוגע.
    """
    expected = header_row()
    existing = [c.strip() for c in ws.row_values(1)]
    if not existing:
        ws.append_row(expected, value_input_option="RAW", table_range="A1")
    elif len(existing) < len(expected) and existing == expected[:len(existing)]:
        ws.update(values=[expected], range_name="A1", value_input_option="RAW")
        _log(f"header extended from {len(existing)} to {len(expected)} columns")
    elif existing != expected:
        _log("warning data header differs from fields.json, left unchanged")


def _col_letter(index0):
    letters = ""
    n = index0 + 1
    while n:
        n, rem = divmod(n - 1, 26)
        letters = chr(ord("A") + rem) + letters
    return letters


def load_recent_rows():
    """קורא מהגיליון זוגות (timestamp, ת"ז) של כל השורות הקיימות. קריאה אחת."""
    header = header_row()
    id_col = _col_letter(header.index(ID_COLUMN))
    try:
        ws = _tab("SHIBUTZ_DATA_TAB", "data")
        ts_values, id_values = ws.batch_get([f"A2:A", f"{id_col}2:{id_col}"])
    except SheetsUnavailable:
        raise
    except Exception as e:  # noqa: BLE001
        raise SheetsUnavailable(f"{type(e).__name__}: {e}") from e
    cell = lambda rows, i: (rows[i][0].strip() if i < len(rows) and rows[i] else "")  # noqa: E731
    return [(cell(ts_values, i), cell(id_values, i)) for i in range(len(ts_values))]


_dup_lock = threading.Lock()
_dup_cache = {"at": 0.0, "rows": None}


def _recent_rows():
    now = time.time()
    with _dup_lock:
        if _dup_cache["rows"] is not None and now - _dup_cache["at"] < DUPLICATE_CACHE_SECONDS:
            return list(_dup_cache["rows"])
    rows = load_recent_rows()
    with _dup_lock:
        _dup_cache.update(at=now, rows=list(rows))
    return rows


def _remember_row(row):
    """אחרי כתיבה: מוסיף את השורה ל-cache, כדי ששליחה כפולה מיד אחריה תזוהה."""
    with _dup_lock:
        if _dup_cache["rows"] is not None:
            _dup_cache["rows"].append((row[0], row[header_row().index(ID_COLUMN)]))


def find_recent_id(id_value, now=None):
    """
    מחזיר את תאריך השליחה האחרונה (YYYY-MM-DD) של אותה ת"ז בחלון DUPLICATE_WINDOW_DAYS,
    או None. מתבסס רק על השורות שקיימות בגיליון; כשל קריאה לא חוסם שליחה.
    """
    now = now or datetime.now(TZ)
    try:
        rows = _recent_rows()
    except SheetsUnavailable as e:
        _log(f"duplicate check skipped reason=unavailable detail={e}")
        return None
    latest = None
    for ts, value in rows:
        if value != id_value:
            continue
        try:
            when = datetime.strptime(ts, TIMESTAMP_FORMAT).replace(tzinfo=TZ)
        except ValueError:
            continue
        if now - when <= timedelta(days=DUPLICATE_WINDOW_DAYS) and (latest is None or when > latest):
            latest = when
    return latest.strftime("%Y-%m-%d") if latest else None


def append_data_row(row):
    global _header_checked
    try:
        ws = _tab("SHIBUTZ_DATA_TAB", "data")
        if not _header_checked:
            _ensure_header(ws)
            _header_checked = True
        ws.append_row(row, value_input_option="RAW", table_range="A1")
    except SheetsUnavailable:
        raise
    except Exception as e:  # noqa: BLE001
        raise SheetsUnavailable(f"{type(e).__name__}: {e}") from e


# ─────────────────────────────────────────────
# מכשירים: מזהה אקראי שהאפליקציה שומרת במכשיר (X-Device-Id).
# קוד שנכנס ממכשיר נוסף → שורה בלשונית devices עם התרעה. לא חוסם.
# ─────────────────────────────────────────────

DEVICE_HEADER = "X-Device-Id"
_DEVICE_RE = re.compile(r"[A-Za-z0-9-]{8,64}")
DEVICES_HEADER_ROW = ["name", "device", "first_seen", "last_seen", "alert"]
DEVICE_TOUCH_SECONDS = 24 * 60 * 60     # עדכון last_seen לכל היותר פעם ביום למכשיר
DEVICES_RELOAD_SECONDS = 10 * 60        # טעינה מחדש של הלשונית (אם המנהל מחק שורות)
_LAST_DEVICE_COL = DEVICES_HEADER_ROW.index("last_seen") + 1

_devices_lock = threading.Lock()
_devices = {"at": 0.0, "rows": None, "ws": None}


def _devices_ws():
    """לשונית devices; נוצרת עם כותרות אם אינה קיימת."""
    sp = _get_spreadsheet()
    title = os.environ.get("SHIBUTZ_DEVICES_TAB", "devices")
    try:
        return sp.worksheet(title)
    except Exception as e:  # noqa: BLE001
        if type(e).__name__ != "WorksheetNotFound":
            raise
    ws = sp.add_worksheet(title=title, rows=1000, cols=len(DEVICES_HEADER_ROW))
    ws.append_row(DEVICES_HEADER_ROW, value_input_option="RAW", table_range="A1")
    _log(f"devices tab created title={title}")
    return ws


def load_devices(ws):
    """(שם, מכשיר) → {"row": מספר שורה, "last": last_seen}."""
    out = {}
    for i, r in enumerate(ws.get_all_values()[1:], start=2):
        r = list(r) + [""] * len(DEVICES_HEADER_ROW)
        name, device, last = r[0].strip(), r[1].strip(), r[3].strip()
        if name and device:
            out[(name, device)] = {"row": i, "last": last}
    return out


def _row_from_append(resp):
    m = re.search(r"![A-Z]+(\d+)", ((resp or {}).get("updates") or {}).get("updatedRange", ""))
    return int(m.group(1)) if m else None


def track_device(name, device, now=None):
    """
    רושם את המכשיר של המשתמש. מחזיר את טקסט ההתרעה אם זה מכשיר נוסף לאותו משתמש, אחרת None.
    לעולם לא זורק: כשל נרשם בלוג והבקשה ממשיכה.
    """
    if not device or not _DEVICE_RE.fullmatch(device):
        return None
    now = now or datetime.now(TZ)
    stamp = now.strftime(TIMESTAMP_FORMAT)
    alert = None
    try:
        with _devices_lock:
            if _devices["ws"] is None:
                _devices["ws"] = _devices_ws()
            ws = _devices["ws"]
            if _devices["rows"] is None or time.time() - _devices["at"] > DEVICES_RELOAD_SECONDS:
                _devices.update(rows=load_devices(ws), at=time.time())
            rows = _devices["rows"]

            known = rows.get((name, device))
            if known:
                try:
                    last = datetime.strptime(known["last"], TIMESTAMP_FORMAT).replace(tzinfo=TZ)
                    due = (now - last).total_seconds() >= DEVICE_TOUCH_SECONDS
                except ValueError:
                    due = True
                if due:
                    ws.update_cell(known["row"], _LAST_DEVICE_COL, stamp)
                    known["last"] = stamp
                return None

            count = 1 + sum(1 for (n, _) in rows if n == name)
            alert = f"מכשיר נוסף לאותו משתמש ({count} מכשירים)" if count > 1 else ""
            resp = ws.append_row([sheet_safe(v) for v in (name, device, stamp, stamp, alert)],
                                 value_input_option="RAW", table_range="A1")
            row = _row_from_append(resp)
            if row:
                rows[(name, device)] = {"row": row, "last": stamp}
            else:
                _devices["rows"] = None  # לא ידוע מספר השורה: טעינה מחדש בפעם הבאה
    except Exception as e:  # noqa: BLE001
        _log(f"device tracking skipped reason={type(e).__name__}")
        return None
    if alert:
        _log(f"ALERT device_added sender={name} devices={count}")
    return alert or None


# ─────────────────────────────────────────────
# משתמשים (cache) והגבלת קצב – בזיכרון התהליך
# ─────────────────────────────────────────────

_users_lock = threading.Lock()
_users_cache = {"at": 0.0, "users": None}


def get_users():
    now = time.time()
    with _users_lock:
        cached, at = _users_cache["users"], _users_cache["at"]
        if cached is not None and now - at < USERS_CACHE_SECONDS:
            return cached
    try:
        users = load_users()
    except SheetsUnavailable:
        if cached is not None and now - at < USERS_STALE_MAX_SECONDS:
            return cached
        raise
    with _users_lock:
        _users_cache.update(at=now, users=users)
    return users


def lookup_code(code):
    """מחזיר את שם המשתמש לקוד, או None. השוואה בזמן קבוע."""
    if not code:
        return None
    code_b = code.strip().encode("utf-8")
    found = None
    for c, name in get_users().items():
        if hmac.compare_digest(c.encode("utf-8"), code_b):
            found = name
    return found


_rate_lock = threading.Lock()
_hits = defaultdict(deque)


def _prune(key, window, now):
    dq = _hits[key]
    while dq and dq[0] <= now - window:
        dq.popleft()
    return dq


def rate_exceeded(key, limit_window, record=False):
    """מחזיר מספר שניות להמתנה אם חורג, אחרת 0. record=True רושם ניסיון אם לא חורג."""
    limit, window = limit_window
    now = time.time()
    with _rate_lock:
        dq = _prune(key, window, now)
        if len(dq) >= limit:
            return int(dq[0] + window - now) + 1
        if record:
            dq.append(now)
        if not dq:
            _hits.pop(key, None)
    return 0


def record_hit(key):
    with _rate_lock:
        _hits[key].append(time.time())


def reset_state():
    """לבדיקות בלבד."""
    global _spreadsheet, _header_checked
    with _rate_lock:
        _hits.clear()
    _alert_state["brute_force_at"] = 0.0
    with _devices_lock:
        _devices.update(at=0.0, rows=None, ws=None)
    with _users_lock:
        _users_cache.update(at=0.0, users=None)
    with _dup_lock:
        _dup_cache.update(at=0.0, rows=None)
    _spreadsheet, _header_checked = None, False


# ─────────────────────────────────────────────
# Blueprint
# ─────────────────────────────────────────────

shibutz_bp = Blueprint("shibutz", __name__, url_prefix="/shibutz")


def _log(msg):
    print(f"[SHIBUTZ] {datetime.now(TZ).isoformat(timespec='seconds')} {msg}", flush=True)


def _client_ip():
    fwd = request.headers.get("X-Forwarded-For", "")
    return fwd.split(",")[0].strip() if fwd else (request.remote_addr or "unknown")


def _err(status, error, **extra):
    return jsonify({"ok": False, "error": error, **extra}), status


@shibutz_bp.after_request
def _headers(response):
    if request.path.startswith("/shibutz/api/"):
        response.headers["Cache-Control"] = "no-store"
    # כותרות אבטחה: רק בנתיבי /shibutz/ (ה-Blueprint), המחשבונים לא מושפעים
    for header, value in SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    return response


@shibutz_bp.route("/")
def index():
    resp = send_from_directory(STATIC_DIR, "index.html")
    resp.headers["Cache-Control"] = _NO_CACHE
    return resp


@shibutz_bp.route("/<path:filename>")
def static_file(filename):
    if filename not in STATIC_WHITELIST:
        return "Not found", 404
    mimetype, cache = STATIC_WHITELIST[filename]
    resp = send_from_directory(STATIC_DIR, filename, mimetype=mimetype)
    resp.headers["Cache-Control"] = cache
    return resp


_alert_state = {"brute_force_at": 0.0}


def _authenticate(ip):
    """מחזיר (name, None) או (None, response)."""
    wait = rate_exceeded(f"bad:{ip}", LIMIT_BAD_CODE_PER_IP)
    if wait:
        return None, _err(429, "too_many_attempts", retry_after=wait)
    # ניחוש מכתובות רבות: מעל סף כללי של קודים שגויים, כתובת שכבר טעתה בשעה האחרונה
    # נחסמת לשעה. משתמש עם קוד נכון שלא טעה לא מושפע.
    if rate_exceeded(GLOBAL_BAD_KEY, LIMIT_BAD_CODE_GLOBAL):
        wait = rate_exceeded(f"bad1h:{ip}", (1, LIMIT_BAD_CODE_GLOBAL[1]))
        if wait:
            return None, _err(429, "too_many_attempts", retry_after=wait)
    try:
        name = lookup_code(request.headers.get("X-Access-Code", ""))
    except SheetsUnavailable as e:
        _log(f"unavailable reason={e}")
        return None, _err(503, "unavailable")
    if not name:
        record_hit(f"bad:{ip}")
        record_hit(f"bad1h:{ip}")
        record_hit(GLOBAL_BAD_KEY)
        _log(f"auth rejected reason=invalid_code ip={ip}")
        _maybe_alert_brute_force()
        return None, _err(401, "invalid_code")
    return name, None


def _maybe_alert_brute_force():
    """שורת ALERT ביומן של Render, לכל היותר פעם בשעה, כשעוברים את הסף הכללי."""
    limit, window = LIMIT_BAD_CODE_GLOBAL
    now = time.time()
    with _rate_lock:
        count = len(_prune(GLOBAL_BAD_KEY, window, now))
        if count < limit or now - _alert_state["brute_force_at"] < window:
            return
        _alert_state["brute_force_at"] = now
    _log(f"ALERT brute_force_suspected bad_codes_last_hour={count}")


@shibutz_bp.route("/api/verify", methods=["POST"])
def api_verify():
    ip = _client_ip()
    name, error = _authenticate(ip)
    if error:
        return error
    _log(f"verify ok sender={name} ip={ip}")
    track_device(name, request.headers.get(DEVICE_HEADER, "").strip())
    return jsonify({"ok": True, "name": name})


@shibutz_bp.route("/api/template", methods=["POST"])
def api_template():
    """תבנית ההודעה עם נתוני דמה, להעתקה ושליחה למבקשים."""
    name, error = _authenticate(_client_ip())
    if error:
        return error
    return jsonify({"ok": True, "template": template_text()})


@shibutz_bp.route("/api/submit", methods=["POST"])
def api_submit():
    ip = _client_ip()
    if (request.content_length or 0) > MAX_BODY_BYTES:
        return _err(413, "too_large")

    name, error = _authenticate(ip)
    if error:
        return error
    track_device(name, request.headers.get(DEVICE_HEADER, "").strip())

    for key, limit in (
        (f"ip:{ip}", LIMIT_SUBMIT_PER_IP_MIN),
        (f"code-min:{name}", LIMIT_SUBMIT_PER_CODE_MIN),
        (f"code-day:{name}", LIMIT_SUBMIT_PER_CODE_DAY),
    ):
        wait = rate_exceeded(key, limit, record=True)
        if wait:
            _log(f"submit rejected reason=rate_limited sender={name} ip={ip}")
            return _err(429, "rate_limited", retry_after=wait)

    body = request.stream.read(MAX_BODY_BYTES + 1)
    if len(body) > MAX_BODY_BYTES:
        return _err(413, "too_large")
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return _err(400, "bad_request")
    if not isinstance(data, dict):
        return _err(400, "bad_request")

    if data.get("website"):
        _log(f"submit honeypot sender={name} ip={ip}")
        return jsonify({"ok": True})

    message = data.get("message")
    if not isinstance(message, str) or not message.strip():
        return _err(400, "empty_message")
    if len(message) > MAX_MESSAGE_LENGTH:
        return _err(400, "message_too_long")

    parsed = parse_message(message)

    # ת"ז לא תקינה: אזהרה למשתמש, שיכול לתקן או לאשר "שלח בכל זאת" (specs/shibutz/09 ש1)
    id_problem = parsed["invalid"].get(ID_KEY)
    if id_problem:
        if data.get("confirm_invalid_id") is not True:
            _log(f"submit warned reason=invalid_id sender={name} ip={ip}")
            return _err(422, "invalid_id", detail=id_problem)
        parsed["errors"].append(CONFIRMED_INVALID_ID_NOTE)

    # כפילות: אותה ת"ז כבר בגיליון בחלון הזמן. רק הערה, לא חוסם (specs/shibutz/08)
    candidate_id = parsed["values"].get(ID_KEY)
    if candidate_id:
        previous = find_recent_id(candidate_id)
        if previous:
            parsed["errors"].append(f"{ID_COLUMN}: {DUPLICATE_NOTE}{previous}")

    row = build_row(parsed, name)
    try:
        append_data_row(row)
    except SheetsUnavailable as e:
        _log(f"submit failed reason=unavailable detail={e} sender={name}")
        return _err(503, "unavailable")
    _remember_row(row)

    _log(f"submit ok status={'full' if parsed['status'] == STATUS_FULL else 'partial'} sender={name} ip={ip}")
    return jsonify({"ok": True})
