# 06 – PWA

## עקרון הבידוד
- **מיקום הקבצים**: ה-manifest וה-service worker מוגשים מתוך `/shibutz/`.
- **Scope**: ה-scope של שניהם הוא `/shibutz/`. הדפדפן לא מאפשר ל-SW לשלוט בנתיבים מעליו, ולכן `/`, `/nofesh` ו-`/fighter` לא מושפעים בשום מצב.
- **נתיבים מוחלטים**: כל הנתיבים בקבצים מתחילים ב-`/shibutz/`.

## `manifest.webmanifest`
```json
{
  "name": "שיבוץ",
  "short_name": "שיבוץ",
  "id": "/shibutz/",
  "start_url": "/shibutz/",
  "scope": "/shibutz/",
  "display": "standalone",
  "dir": "rtl",
  "lang": "he",
  "background_color": "#ffffff",
  "theme_color": "#1f4e79",
  "icons": [
    { "src": "/shibutz/icon-192.png", "sizes": "192x192", "type": "image/png" },
    { "src": "/shibutz/icon-512.png", "sizes": "512x512", "type": "image/png" },
    { "src": "/shibutz/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }
  ]
}
```
- **מוגש כ**: `Content-Type: application/manifest+json`.
- **פתוח**: השם, הצבעים והאייקונים ⏳ זמניים, ויוחלפו כשיוחלט.

ב-`index.html`:
```html
<link rel="manifest" href="/shibutz/manifest.webmanifest">
<meta name="theme-color" content="#1f4e79">
<link rel="apple-touch-icon" href="/shibutz/icon-192.png">
<meta name="apple-mobile-web-app-capable" content="yes">
```

### `share_target`: קבלת שיתוף מוואטסאפ
```json
"share_target": { "action": "/shibutz/", "method": "GET", "params": { "title": "title", "text": "text" } }
```
- אנדרואיד מוסיף את רותמים לרשימת השיתוף, ופותח `/shibutz/?text=<ההודעה>`. הדף מעביר את הטקסט לשדה ומנקה את הכתובת.
- **רק באפליקציה מותקנת באנדרואיד.** באייפון אין תמיכה.
- **התקנות קיימות**: הדפדפן מרענן את ה-manifest בעצמו, לפעמים אחרי יום-יומיים. התקנה מחדש מוסיפה את רותמים לרשימת השיתוף מיד.

## `sw.js`
- **רישום**: `navigator.serviceWorker.register('/shibutz/sw.js', { scope: '/shibutz/' })`.
- **גרסה**: קבוע `CACHE = 'shibutz-v1'`. כל שינוי בקבצי האפליקציה מחייב להעלות את הגרסה.
- **install**: precache של `/shibutz/`, manifest ואייקונים, ואז `skipWaiting()`.
- **activate**: מחיקת caches שמתחילים ב-`shibutz-` ושונים מהגרסה הנוכחית (לא נוגעים ב-caches אחרים), ואז `clients.claim()`.
- **fetch**:
  | בקשה | אסטרטגיה |
  |---|---|
  | `/shibutz/api/*` | **רשת בלבד**, אף פעם לא cache |
  | ניווט ל-`/shibutz/` | network-first, ונפילה ל-cache כשאין רשת |
  | אייקונים ו-manifest | cache-first |
  | כל בקשה מחוץ ל-`/shibutz/` | לא מטופלת (ממילא מחוץ ל-scope) |
- **אין Background Sync או תור אופליין בשלב זה.** ראו "מחוץ לתחום" ב-[README.md](README.md).

## התקנה
| מכשיר | איך |
|---|---|
| Android (Chrome) | פתיחת הקישור → באנר "התקנה", או תפריט ⋮ → "התקנת אפליקציה". ניתן גם כפתור התקנה בתוך הדף דרך `beforeinstallprompt` |
| iPhone (Safari) | פתיחת הקישור ב-**Safari** → כפתור שיתוף → "הוספה למסך הבית". מומלץ להציג הסבר קצר במסך כשמזוהה iOS שעדיין לא מותקן |

הערה: ב-iPhone, נתוני `localStorage` של האפליקציה המותקנת נפרדים מאלה של Safari. לכן המשתמש יקליד את הקוד שוב אחרי ההתקנה, וזה מקובל.

## דרישות לבדיקת "ניתן להתקנה"
- HTTPS (קיים ב-Render).
- manifest תקין עם `name`, `start_url`, `display` ואייקונים 192 ו-512.
- service worker רשום עם טיפול ב-`fetch`.
