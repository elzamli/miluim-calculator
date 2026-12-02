# 03 – API

כל התשובות של `/shibutz/api/*` הן JSON, עם `Cache-Control: no-store`.

## קבצים סטטיים
| שיטה | נתיב | תוצאה |
|---|---|---|
| GET | `/shibutz` | 301 ל-`/shibutz/` |
| GET | `/shibutz/` | `index.html` |
| GET | `/shibutz/<file>` | רק קבצים מהרשימה המותרת (`manifest.webmanifest`, `sw.js`, אייקונים). אחרת 404, וגם `fields.json` מחזיר 404 |

כותרות cache:
- `index.html`, `sw.js`, manifest: `no-cache`, כדי שעדכונים יגיעו מיד.
- אייקונים: `max-age=604800`.

---

## `POST /shibutz/api/verify`
בדיקת קוד אישי, במסך הכניסה.

**בקשה**
```http
POST /shibutz/api/verify
Content-Type: application/json
X-Access-Code: 7Kq2m9
```
גוף הבקשה ריק או `{}`.

**תגובות**
| קוד | גוף | מתי |
|---|---|---|
| 200 | `{"ok": true, "name": "דני כהן"}` | קוד קיים ופעיל |
| 401 | `{"ok": false, "error": "invalid_code"}` | קוד חסר, שגוי או חסום |
| 429 | `{"ok": false, "error": "too_many_attempts", "retry_after": 900}` | יותר מדי ניסיונות שגויים |
| 503 | `{"ok": false, "error": "unavailable"}` | הגדרות Google חסרות או הגיליון לא זמין |

---

## `POST /shibutz/api/submit`
שליחת טופס.

**בקשה**
```http
POST /shibutz/api/submit
Content-Type: application/json
X-Access-Code: 7Kq2m9
```
```json
{
  "message": "*שם המלשב:* ישראל ישראלי\n*תעודת זהות מלשב:* 123456782\n*יחידה רצויה:* גבעתי\n*שם מבקש(שולח ההודעה):* משה כהן\n*טלפון מבקש(שולח ההודעה):* 0501234567\n*הערות:* ביקש להגיע לגדוד שקד",
  "website": ""
}
```
- **`message`**: הטקסט המלא כפי שהודבק. השרת מפרק אותו לפי [08-parsing.md](08-parsing.md).
- **הודעה שלא זוהתה במלואה לא נדחית**: היא נכתבת בסטטוס `חלקי`.
- **`website`**: שדה honeypot. חייב להיות ריק.

**תגובות**
| קוד | גוף | מתי |
|---|---|---|
| 200 | `{"ok": true}` | השורה נכתבה, בין אם הפירוק היה מלא ובין אם חלקי |
| 400 | `{"ok": false, "error": "empty_message"}` / `{"ok": false, "error": "message_too_long"}` | הודעה ריקה, או מעל 5,000 תווים |
| 401 | `{"ok": false, "error": "invalid_code"}` | קוד חסר, שגוי או חסום |
| 413 | `{"ok": false, "error": "too_large"}` | גוף הבקשה מעל 10KB |
| 429 | `{"ok": false, "error": "rate_limited", "retry_after": 60}` | חריגה מהגבלת קצב |
| 503 | `{"ok": false, "error": "unavailable"}` | הכתיבה לגיליון נכשלה או הגדרות חסרות |

- **Honeypot מלא**: מוחזר 200 `{"ok": true}`, אבל **לא נכתב כלום**, כדי לא לחשוף את ההגנה.

**השורה שנכתבת ללשונית `data`**
| timestamp | sender | סטטוס | שם המלש"ב | ת"ז מלש"ב | יחידה רצויה | שם מבקש | טלפון מבקש | הערות |
|---|---|---|---|---|---|---|---|---|
| `2026-12-02 14:31:07` (שעון ישראל) | שם מלשונית `users` | `תקין` / `חלקי` | … | … | … | … | … | הערות מההודעה, או **כל ההודעה** כשהסטטוס `חלקי` |
