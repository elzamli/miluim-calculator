# 02 – ארכיטקטורה

## תמונה כללית
```
טלפון (PWA, scope=/shibutz/)
   │  HTTPS, כותרת X-Access-Code
   ▼
Render – אותו שירות gunicorn miluim_calculator:app
   ├─ /, /nofesh, /fighter, ...     ← המחשבונים (ללא שינוי)
   └─ /shibutz/...                   ← Blueprint חדש (shibutz_app.py)
            │  Service Account (gspread)
            ▼
      Google Sheets: לשוניות data + users
```

## מבנה קבצים עתידי
```
shibutz/                    ← קבצים סטטיים של המסך בלבד
  index.html                ← HTML/CSS/JS עצמאי, ללא build
  fields.json               ← הגדרת שדות ההודעה (נקרא רק בשרת, לא מוגש)
  manifest.webmanifest
  sw.js
  icon-192.png
  icon-512.png
  icon-maskable-512.png
shibutz_app.py              ← Flask Blueprint: נתיבים, אבטחה, כתיבה לגיליון
specs/shibutz/              ← מסמכי SPEC (לא מוגשים לאתר)
```

## נקודת החיבור היחידה לקוד הקיים
ב-`miluim_calculator.py`, בתוך `create_flask_app()`, לפני `return app`:
```python
from shibutz_app import shibutz_bp
app.register_blueprint(shibutz_bp)
```
- **נתיבים קיימים**: אף נתיב קיים לא משתנה, וה-`after_request` הקיים לא נוגע בנתיבי `/shibutz/`.
- **ייבוא מאובטח**: אם `shibutz_app.py` נכשל בייבוא, למשל בגלל ספרייה חסרה, המחשבונים צריכים להמשיך לעבוד. לכן הייבוא של `gspread` נעשה רק בתוך הפונקציה שכותבת לגיליון, ולא בראש הקובץ.

## Blueprint
- **הגדרה**: `Blueprint("shibutz", __name__, url_prefix="/shibutz")`.
- **הגשת קבצים**: קבצים סטטיים מוגשים מתוך רשימה מותרת (whitelist), ולא כל קובץ בתיקייה.
- **מצב הזיכרון**: מצב הגבלת הקצב וה-cache של המשתמשים נשמר בזיכרון התהליך. ב-gunicorn עם כמה workers לכל worker יש מצב משלו, וזה מקובל כאן. ראו [04-security.md](04-security.md).

## תלויות חדשות (`requirements.txt`)
| חבילה | שימוש |
|---|---|
| `gspread` | כתיבה וקריאה מ-Google Sheets |
| `google-auth` | אימות Service Account |

(בנוסף, `openpyxl` כבר נדרש היום על ידי סקריפטי Excel ולא רשום. מומלץ להוסיף אותו, אבל זה לא חלק מהפיצ'ר.)

## משתני סביבה (Render → Environment)
| שם | חובה | תיאור |
|---|---|---|
| `GOOGLE_SERVICE_ACCOUNT_JSON` | ✅ | כל התוכן של קובץ המפתח JSON |
| `SHIBUTZ_SHEET_ID` | ✅ | המזהה מכתובת הגיליון: `docs.google.com/spreadsheets/d/<ID>/edit` |
| `SHIBUTZ_DATA_TAB` | ❌ | שם לשונית הנתונים (ברירת מחדל `data`) |
| `SHIBUTZ_USERS_TAB` | ❌ | שם לשונית המשתמשים (ברירת מחדל `users`) |

אם משתנה חובה חסר, `/shibutz/` עדיין נטען, אבל `verify` ו-`submit` מחזירים 503 ונכתב לוג אזהרה.

## הרצה מקומית
```powershell
$env:GOOGLE_SERVICE_ACCOUNT_JSON = Get-Content .\sa.json -Raw
$env:SHIBUTZ_SHEET_ID = "<ID>"
python miluim_calculator.py --serve
# http://localhost:5000/shibutz/
```
⚠️ את קובץ המפתח (`sa.json`) לא שומרים בריפו, ויש להוסיף אותו ל-`.gitignore`.
