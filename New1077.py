# app.py
# بوت + ويب مدموج — تسجيل مستخدمين، إدارة عبر بوت (أدمن واحد)، رفع ملفات، إظهار الإجابات حسب الصف،
# رفع ملفات إلى ImgBB، واختصار روابط ShrinkEarn.
#
# تثبيت المتطلبات:
# pip install Flask pytelegrambotapi requests

from flask import Flask, request, redirect, url_for, render_template_string, jsonify
import sqlite3, threading, time, requests, os, json, random, html
from datetime import datetime
import telebot
from telebot import types as tbtypes

# ============================
# ===== إعدادات أساسية =======
# ============================
TOKEN = "7616600089:AAFAw1IWjkqsWmscV963Iz7ss0CMWMAJ_tA"
ADMIN_ID = 5494215273
IMGBB_API_KEY = "41342e6fd39fd0e33df6903ab49b3374"
SHRINKEARN_API_KEY = "46a013b21e8e27eff226acde2b06387ccae91be5"

# Flask host/port
FLASK_HOST = "0.0.0.0"
FLASK_PORT = 5000

# DB file
DB_FILE = "app_data.db"

# ellibrary link
ELLIBRARY_URL = "https://ellibrary.moe.gov.eg/cha/"

# WhatsApp support number (from your request)
WHATSAPP_NUMBER = "201205669854"  # international format (Egypt 20 + number)
WHATSAPP_PLAIN_DISPLAY = "01205669854"  # display format for user

# ============================
# ===== Categories list ======
# ============================
# keys used internally (english-like), display names shown to users
CATEGORIES = {
    "math": "🧮 رياضيات",
    "science": "🔬 علوم",
    "arabic": "📚 لغة عربية",
    "english": "💬 انجليزي",
    "social": "🌍 دراسات",
    "computer": "⚙️ تكنولوجيا"
}

# mapping grade_key -> display name and stage
GRADE_MAP = {
    # ابتدائي
    "prim_1": ("أولى ابتدائي", "ابتدائي"),
    "prim_2": ("ثانية ابتدائي", "ابتدائي"),
    "prim_3": ("ثالثة ابتدائي", "ابتدائي"),
    "prim_4": ("رابعة ابتدائي", "ابتدائي"),
    "prim_5": ("خامسة ابتدائي", "ابتدائي"),
    "prim_6": ("سادسة ابتدائي", "ابتدائي"),
    # اعدادي
    "prep_1": ("أولى إعدادي", "إعدادي"),
    "prep_2": ("ثانية إعدادي", "إعدادي"),
    "prep_3": ("ثالثة إعدادي", "إعدادي"),
    # ثانوي
    "sec_1": ("أولى ثانوي", "ثانوي"),
    "sec_2": ("ثانية ثانوي", "ثانوي"),
    "sec_3": ("ثالثة ثانوي", "ثانوي"),
}

# ============================
# ===== Helpers & DB init ====
# ============================
app = Flask(__name__)
bot = telebot.TeleBot(TOKEN)

db_lock = threading.Lock()

def init_db():
    with db_lock:
        conn = sqlite3.connect(DB_FILE, check_same_thread=False)
        cur = conn.cursor()
        # users table
        cur.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE,
            name TEXT,
            email TEXT,
            stage TEXT,
            grade_key TEXT,
            grade_name TEXT,
            phone TEXT,
            telegram_id TEXT,
            status TEXT,
            created_at TEXT,
            reviewed_at TEXT,
            reviewed_by TEXT
        )
        """)
        # uploads table (each upload groups 1+ files under same classification)
        cur.execute("""
        CREATE TABLE IF NOT EXISTS uploads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            upload_key TEXT UNIQUE,
            category_key TEXT,
            category_name TEXT,
            stage TEXT,
            grade_key TEXT,
            grade_name TEXT,
            term TEXT,
            week INTEGER,
            files_json TEXT,    -- JSON array of {name,type,telegram_file_id,external_url}
            uploader_id TEXT,
            created_at TEXT
        )
        """)
        conn.commit()
        conn.close()

def db_connect():
    # Return a new connection (we guard writes with db_lock)
    return sqlite3.connect(DB_FILE, check_same_thread=False)

def generate_3digit_code():
    # generate unique 3-digit code (100-999)
    with db_lock:
        conn = db_connect()
        cur = conn.cursor()
        for _ in range(1000):
            n = random.randint(100, 999)
            cur.execute("SELECT 1 FROM users WHERE code = ?", (str(n),))
            if not cur.fetchone():
                conn.close()
                return str(n)
        conn.close()
        raise RuntimeError("Failed to generate unique code")

# ============================
# ====== ShrinkEarn API ======
# ============================
def shorten_link(original_url):
    try:
        api_key = SHRINKEARN_API_KEY
        if not api_key:
            return original_url
        # ShrinkEarn API endpoint format (we attempt this public API style)
        api_url = f"https://shrinkearn.com/api?api={api_key}&url={requests.utils.requote_uri(original_url)}"
        r = requests.get(api_url, timeout=10)
        data = r.json()
        # possible response keys: 'shortenedUrl' or 'url' depending on provider
        if isinstance(data, dict):
            for k in ("shortenedUrl", "shortUrl", "url"):
                if k in data and data[k]:
                    return data[k]
        # fallback
        return original_url
    except Exception as e:
        print("Shorten error:", e)
        return original_url

# ============================
# ====== ImgBB upload ========
# ============================
def upload_to_imgbb(image_bytes):
    try:
        if not IMGBB_API_KEY:
            return None
        url = "https://api.imgbb.com/1/upload"
        files = {
            'image': ('file', image_bytes)
        }
        data = {
            'key': IMGBB_API_KEY
        }
        resp = requests.post(url, data=data, files=files, timeout=30)
        resp.raise_for_status()
        js = resp.json()
        if js.get("success"):
            return js["data"]["url"]
        return None
    except Exception as e:
        print("ImgBB upload failed:", e)
        return None

# ============================
# ====== Flask Templates =====
# ============================
# For single-file delivery we use render_template_string.
# You can later move templates to files.
BASE_CSS = """
<style>
body{font-family: 'Tajawal', Tahoma, Arial; background: #f4f7fb; color:#0f172a; margin:0; padding:0}
.container{max-width:900px;margin:28px auto;padding:18px}
.card{background:#fff;border-radius:12px;padding:18px;box-shadow:0 6px 24px rgba(15,23,42,0.06)}
.header{display:flex;align-items:center;justify-content:space-between}
.h1{font-size:20px;font-weight:700;color:#0f172a}
.small{color:#475569;font-size:14px}
.btn{display:inline-block;padding:10px 14px;border-radius:10px;border:0;cursor:pointer}
.btn-primary{background:linear-gradient(90deg,#2563eb,#7c3aed);color:#fff}
.btn-ghost{background:transparent;border:1px solid #e2e8f0;color:#0f172a}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px;margin-top:12px}
.field{margin-top:10px}
label{display:block;font-weight:600;margin-bottom:6px}
input[type=text], select, input[type=email], input[type=tel]{
    width:100%;padding:10px;border-radius:8px;border:1px solid #e6eef8;background:#fbfdff
}
.notice{padding:10px;background:#eef2ff;border-radius:8px;margin-top:12px}
.footer{margin-top:18px;color:#64748b;font-size:13px}
.link{color:#2563eb;text-decoration:none}
.center{text-align:center}
.kv{font-weight:700;color:#0f172a}
.card-grid{display:grid;grid-template-columns:1fr;gap:10px}
.file-card{border:1px solid #eef2ff;padding:10px;border-radius:8px;background:#fbfdff}
</style>
"""

INDEX_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>تسجيل - نظام التقييمات</title>
""" + BASE_CSS + """
</head>
<body>
<div class="container">
  <div class="card">
    <div class="header">
      <div>
        <div class="h1">📚 تسجيل مستخدم جديد</div>
        <div class="small">املأ البيانات التالية للتسجيل. سيتم مراجعة طلبك بواسطة الإدارة.</div>
      </div>
      <div class="small">لو عندك كود متابعة سابق، استخدم <a class="link" href="/status">فحص الحالة</a></div>
    </div>

    <form method="post" action="/register" id="regForm">
      <div class="field">
        <label>الاسم الكامل</label>
        <input name="name" required placeholder="مثال: مينا فليبوس" />
      </div>
      <div class="field">
        <label>البريد الإلكتروني (اختياري)</label>
        <input name="email" type="email" placeholder="mena@example.com" />
      </div>
      <div class="grid">
        <div>
          <div class="field">
            <label>المرحلة</label>
            <select id="stage" name="stage" required onchange="updateGrades()">
              <option value="">اختر المرحلة</option>
              <option value="ابتدائي">ابتدائي</option>
              <option value="إعدادي">إعدادي</option>
              <option value="ثانوي">ثانوي</option>
            </select>
          </div>
        </div>
        <div>
          <div class="field">
            <label>الصف</label>
            <select id="grade" name="grade_key" required>
              <option value="">اختر أولاً المرحلة</option>
            </select>
          </div>
        </div>
      </div>

      <div class="field">
        <label>رقم الهاتف</label>
        <input name="phone" type="tel" placeholder="010xxxxxxxx" required />
      </div>

      <div class="field">
        <label>Telegram ID (اختياري - لإرسال إشعارات عبر البوت)</label>
        <input name="telegram_id" type="text" placeholder="مثال: 5494215273" />
      </div>

      <div style="margin-top:12px" class="center">
        <button type="submit" class="btn btn-primary">إرسال طلب التسجيل</button>
      </div>
    </form>

    <div class="footer center">
      بعد الإرسال ستظهر لك صفحة تحتوي كود متابعة (3 أرقام). استخدمه في صفحة <a class="link" href="/status">فحص الحالة</a>.
    </div>
  </div>
</div>

<script>
const gradeMap = {
  "ابتدائي": [
    ["prim_1","أولى ابتدائي"],["prim_2","ثانية ابتدائي"],["prim_3","ثالثة ابتدائي"],
    ["prim_4","رابعة ابتدائي"],["prim_5","خامسة ابتدائي"],["prim_6","سادسة ابتدائي"]
  ],
  "إعدادي": [
    ["prep_1","أولى إعدادي"],["prep_2","ثانية إعدادي"],["prep_3","ثالثة إعدادي"]
  ],
  "ثانوي": [
    ["sec_1","أولى ثانوي"],["sec_2","ثانية ثانوي"],["sec_3","ثالثة ثانوي"]
  ]
};

function updateGrades(){
  const stage = document.getElementById('stage').value;
  const sel = document.getElementById('grade');
  sel.innerHTML = "";
  if(!stage || !gradeMap[stage]){ sel.innerHTML = '<option value=\"\">اختر أولاً المرحلة</option>'; return; }
  sel.innerHTML = '<option value=\"\">اختر الصف</option>';
  for(const g of gradeMap[stage]){
    const opt = document.createElement('option');
    opt.value = g[0];
    opt.textContent = g[1];
    sel.appendChild(opt);
  }
}
</script>
</body>
</html>
"""

STATUS_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">
<head><meta charset="utf-8" /><meta name="viewport" content="width=device-width,initial-scale=1" /><title>فحص الحالة</title>
""" + BASE_CSS + """
</head><body>
<div class="container">
  <div class="card">
    <div class="h1">🔎 فحص حالة طلب التسجيل</div>
    <div class="small">ادخل كود المتابعة (3 أرقام)</div>
    <form method="get" action="/status/check">
      <div class="field"><label>كود المتابعة</label><input name="code" required placeholder="مثال: 245" /></div>
      <div class="center"><button class="btn btn-primary" type="submit">فحص</button></div>
    </form>
  </div>
</div>
</body></html>
"""

STATUS_RESULT_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">
<head><meta charset="utf-8" /><meta name="viewport" content="width=device-width,initial-scale=1" /><title>نتيجة الفحص</title>
""" + BASE_CSS + """
</head><body>
<div class="container">
  <div class="card">
    <div class="h1">نتيجة فحص الحالة</div>
    <div class="notice">
      <div><span class="kv">الاسم:</span> {{name}}</div>
      <div><span class="kv">الصف:</span> {{grade_name}}</div>
      <div><span class="kv">الحالة:</span> {{status}}</div>
      {% if reviewed_at %}<div>مُراجع بتاريخ: {{reviewed_at}}</div>{% endif %}
    </div>

    {% if status == 'rejected' %}
      <div class="field">
        <p>نعتذر، لم يتم قبول حسابك. للتواصل مع المدير اضغط زر الواتساب.</p>
        <a class="btn btn-primary" href="https://wa.me/{{wa_num}}?text={{wa_msg}}" target="_blank">📲 تواصل مع المدير عبر واتساب</a>
      </div>
    {% elif status == 'approved' %}
      <div class="field">
        <p>✅ تم قبول حسابك! يمكنك الآن الدخول إلى الصفحة الخاصة بك.</p>
        <a class="btn btn-primary" href="/home?code={{code}}">➡️ اذهب إلى صفحتي</a>
      </div>
    {% else %}
      <div class="field">
        <p>⌛ طلبك تحت المراجعة. انتظر الموافقة من الإدارة.</p>
      </div>
    {% endif %}

    <div style="margin-top:12px" class="small">كود المتابعة: <strong>{{code}}</strong></div>
  </div>
</div>
</body></html>
"""

HOME_HTML = """
<!doctype html>
<html lang="ar" dir="rtl">
<head><meta charset="utf-8" /><meta name="viewport" content="width=device-width,initial-scale=1" /><title>لوحة المستخدم</title>
""" + BASE_CSS + """
</head><body>
<div class="container">
  <div class="card">
    <div class="h1">أهلاً، {{first_name}} 👋</div>
    <div class="small">الصف: {{grade_name}}</div>

    <div class="grid">
      <div>
        <a class="btn btn-primary" href="/library?code={{code}}">🎓 التقييمات</a>
      </div>
      <div>
        <a class="btn btn-ghost" href="/answers?code={{code}}">📝 الإجابات</a>
      </div>
    </div>

    <div style="margin-top:12px" class="small">
      رابط التقييمات سيُفتح في صفحة داخلية ويمكن فتحه في تبويب جديد. كل الروابط الخارجية تمر عبر اختصار لتوفير دخل.
    </div>
  </div>
</div>
</body></html>
"""

LIBRARY_HTML = """
<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/><title>التقييمات</title>
""" + BASE_CSS + """
</head><body>
<div class="container">
  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <div class="h1">🎓 التقييمات</div>
      <div><a class="btn btn-ghost" href="/home?code={{code}}">🔙 رجوع</a></div>
    </div>

    <div style="margin-top:12px">
      <div class="small">محتوى الموقع يفتح داخل الإطار أدناه. إذا لم يظهر، اضغط على زر "فتح في نافذة جديدة".</div>
      <div style="margin-top:12px" class="center">
        <a class="btn btn-primary" href="{{short_link}}" target="_blank">افتح التقييمات في نافذة جديدة</a>
      </div>
      <div style="margin-top:12px">
        <iframe src="{{ellib}}" width="100%" height="600" style="border:1px solid #e6eef8;border-radius:8px"></iframe>
      </div>
    </div>
  </div>
</div>
</body></html>
"""

ANSWERS_HTML = """
<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/><title>الإجابات</title>
""" + BASE_CSS + """
</head><body>
<div class="container">
  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <div class="h1">📝 الإجابات</div>
      <div><a class="btn btn-ghost" href="/home?code={{code}}">🔙 رجوع</a></div>
    </div>

    <div style="margin-top:12px" class="small">اختر المادة لعرض الملفات الخاصة بصفك الدراسي.</div>

    <div class="grid" style="margin-top:12px">
      {% for key, name in categories.items() %}
        <div><a class="btn btn-ghost" href="/answers/{{key}}?code={{code}}">{{name}}</a></div>
      {% endfor %}
    </div>
  </div>
</div>
</body></html>
"""

ANSWERS_CATEGORY_HTML = """
<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/><title>ملفات - {{cat_name}}</title>
""" + BASE_CSS + """
</head><body>
<div class="container">
  <div class="card">
    <div style="display:flex;justify-content:space-between;align-items:center">
      <div class="h1">{{cat_name}}</div>
      <div><a class="btn btn-ghost" href="/answers?code={{code}}">🔙 رجوع</a></div>
    </div>

    <div style="margin-top:12px" class="small">الصف: {{grade_name}}</div>

    <div style="margin-top:12px">
      {% if files %}
        <div class="card-grid">
          {% for f in files %}
            <div class="file-card">
              <div><strong>{{f.name}}</strong></div>
              <div class="small">الترم: {{f.term}} — أسبوع: {{f.week}}</div>
              <div style="margin-top:8px">
                {% if f.external_url %}
                  <a class="btn btn-primary" href="{{f.short_external}}" target="_blank">عرض الملف</a>
                {% elif f.telegram_file_id %}
                  <a class="btn btn-primary" href="/file/{{f.upload_key}}/{{f.idx}}?code={{code}}" target="_blank">تحميل الملف</a>
                {% endif %}
              </div>
            </div>
          {% endfor %}
        </div>
      {% else %}
        <div class="notice">لا توجد ملفات حالياً لهذه المادة والصف. تواصل مع الإدارة لطلب الملف.</div>
      {% endif %}
    </div>
  </div>
</div>
</body></html>
"""

FILE_DOWNLOAD_HTML = """
<!doctype html>
<html lang="ar" dir="rtl"><head><meta charset="utf-8"/><meta name="viewport" content="width=device-width,initial-scale=1"/><title>تحميل ملف</title>
""" + BASE_CSS + """
</head><body>
<div class="container">
  <div class="card center">
    <div class="h1">تحميل الملف</div>
    <div class="small">اضغط الزر لتنزيل الملف أو عرضه في نافذة جديدة.</div>
    <div style="margin-top:12px">
      <a class="btn btn-primary" href="{{url}}" target="_blank">عرض/تحميل</a>
    </div>
  </div>
</div>
</body></html>
"""

# ============================
# ===== Flask Endpoints ======
# ============================

@app.route("/", methods=["GET"])
def index():
    return render_template_string(INDEX_HTML)

@app.route("/register", methods=["POST"])
def register():
    name = (request.form.get("name") or "").strip()
    email = (request.form.get("email") or "").strip()
    stage = (request.form.get("stage") or "").strip()
    grade_key = (request.form.get("grade_key") or "").strip()
    phone = (request.form.get("phone") or "").strip()
    telegram_id = (request.form.get("telegram_id") or "").strip()
    if not (name and stage and grade_key and phone):
        return "البيانات ناقصة", 400
    if grade_key not in GRADE_MAP:
        return "صف غير صالح", 400
    grade_name, _stage = GRADE_MAP[grade_key]
    code = generate_3digit_code()
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("""INSERT INTO users (code,name,email,stage,grade_key,grade_name,phone,telegram_id,status,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?)""", (code, name, email, stage, grade_key, grade_name, phone, telegram_id, "pending", now))
        conn.commit(); conn.close()
    # Notify admin via bot
    def notify_admin():
        try:
            txt = f"📩 طلب تسجيل جديد\n\n👤 {name}\n📞 {phone}\n📍 {stage} - {grade_name}\n✉️ {email or '-'}\n\nكود المتابعة: {code}"
            kb = tbtypes.InlineKeyboardMarkup()
            kb.row(tbtypes.InlineKeyboardButton("✅ تأكيد", callback_data=f"approve:{code}"),
                   tbtypes.InlineKeyboardButton("❌ رفض", callback_data=f"reject:{code}"))
            bot.send_message(ADMIN_ID, txt, reply_markup=kb)
        except Exception as e:
            print("Notify admin failed:", e)
    threading.Thread(target=notify_admin).start()
    # Show result page with code
    html_ret = f"""
    <!doctype html>
    <html lang='ar' dir='rtl'>
    <head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>{BASE_CSS}</head>
    <body><div class='container'><div class='card center'><h2>✅ تم إرسال طلبك</h2>
    <p>حفظ رقم المتابعة هذا: <strong>{code}</strong></p>
    <p>يمكنك فحص حالة الطلب من صفحة <a class='link' href='/status'>فحص الحالة</a></p>
    <div style='margin-top:12px'><a class='btn btn-primary' href='/status/check?code={code}'>فحص الآن</a></div>
    </div></div></body></html>
    """
    return html_ret

@app.route("/status", methods=["GET"])
def status_page():
    return render_template_string(STATUS_HTML)

@app.route("/status/check", methods=["GET"])
def status_check():
    code = (request.args.get("code") or "").strip()
    if not code:
        return "كود مفقود", 400
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT name,grade_name,status,reviewed_at FROM users WHERE code = ?", (code,))
        row = cur.fetchone(); conn.close()
    if not row:
        return render_template_string(STATUS_RESULT_HTML, name="غير معروف", grade_name="-", status="غير موجود", reviewed_at=None, code=code, wa_num=WHATSAPP_NUMBER, wa_msg="")
    name, grade_name, status, reviewed_at = row
    wa_msg = requests.utils.quote(f"عندي مشكلة في الابليكشن كود {code}")
    return render_template_string(STATUS_RESULT_HTML, name=name, grade_name=grade_name, status=status, reviewed_at=reviewed_at, code=code, wa_num=WHATSAPP_NUMBER, wa_msg=wa_msg)

@app.route("/home", methods=["GET"])
def home():
    code = (request.args.get("code") or "").strip()
    if not code:
        return redirect("/")
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT name,grade_name,status FROM users WHERE code = ?", (code,))
        row = cur.fetchone(); conn.close()
    if not row:
        return "User not found", 404
    name, grade_name, status = row
    if status != "approved":
        return redirect(f"/status/check?code={code}")
    first_name = name.split()[0] if name else name
    return render_template_string(HOME_HTML, first_name=first_name, grade_name=grade_name, code=code)

@app.route("/library", methods=["GET"])
def library():
    code = (request.args.get("code") or "").strip()
    if not code:
        return redirect("/")
    # short link for opens in new tab
    short = shorten_link(ELLIBRARY_URL)
    return render_template_string(LIBRARY_HTML, code=code, ellib=ELLIBRARY_URL, short_link=short)

@app.route("/answers", methods=["GET"])
def answers_main():
    code = (request.args.get("code") or "").strip()
    if not code:
        return redirect("/")
    return render_template_string(ANSWERS_HTML, categories=CATEGORIES, code=code)

@app.route("/answers/<cat_key>", methods=["GET"])
def answers_category(cat_key):
    code = (request.args.get("code") or "").strip()
    if not code:
        return redirect("/")
    if cat_key not in CATEGORIES:
        return "تصنيف غير موجود", 404
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT grade_key,grade_name FROM users WHERE code = ?", (code,))
        row = cur.fetchone()
        conn.close()
    if not row:
        return "مستخدم غير موجود", 404
    grade_key, grade_name = row
    # fetch uploads matching category & grade_key
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT upload_key,files_json,term,week FROM uploads WHERE category_key=? AND grade_key=?", (cat_key, grade_key))
        rows = cur.fetchall(); conn.close()
    files_out = []
    for r in rows:
        upload_key, files_json, term, week = r
        try:
            files = json.loads(files_json)
        except:
            files = []
        for idx, f in enumerate(files):
            files_out.append({
                "upload_key": upload_key,
                "idx": idx,
                "name": f.get("name") or f.get("telegram_file_id") or "ملف",
                "term": term or "-",
                "week": week or "-",
                "external_url": f.get("external_url"),
                "telegram_file_id": f.get("telegram_file_id"),
          "short_external": f.get("external_url")
            })
    return render_template_string(ANSWERS_CATEGORY_HTML, cat_name=CATEGORIES[cat_key], files=files_out, grade_name=grade_name, code=code)

@app.route("/file/<upload_key>/<int:idx>", methods=["GET"])
def file_download(upload_key, idx):
    code = (request.args.get("code") or "").strip()
    # get the requested file entry
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT files_json FROM uploads WHERE upload_key=?", (upload_key,))
        row = cur.fetchone(); conn.close()
    if not row:
        return "غير موجود", 404
    try:
        files = json.loads(row[0])
    except:
        files = []
    if idx < 0 or idx >= len(files):
        return "غير موجود", 404
    f = files[idx]
    url = f.get("external_url") or ""
    if not url and f.get("telegram_file_id"):
        # create a temporary file link via Telegram file_url
        try:
            file_info = bot.get_file(f.get("telegram_file_id"))
            file_path = file_info.file_path
            url = f"https://api.telegram.org/file/bot{TOKEN}/{file_path}"
        except Exception as e:
            print("Get telegram file failed:", e)
            url = ""
    if not url:
        return "لا يوجد رابط للملف", 404
    return render_template_string(FILE_DOWNLOAD_HTML, url=url)

# ============================
# ====== TeleBot (Admin) =====
# ============================
# Simple admin menu via text commands + inline flows for upload
ADMIN_MENU = [
    ["رفع إجابة", "الإجابات"],
    ["حذف إجابة", "طلبات التسجيل"],
    ["بيانات المستخدمين", "إحصائيات"]
]

# In-memory admin upload states
admin_states = {}  # admin_id -> state dict

def admin_only(func):
    def wrapper(message):
        uid = getattr(message, 'from_user', None).id if getattr(message, 'from_user', None) else None
        if uid != ADMIN_ID:
            try:
                bot.send_message(message.chat.id, "غير مصرح لك باستخدام هذا الأمر.")
            except:
                pass
            return
        return func(message)
    return wrapper

@bot.message_handler(commands=['start'])
def bot_start(message):
    if message.from_user.id != ADMIN_ID:
        bot.send_message(message.chat.id, "هذا البوت خاص بالإدارة فقط.")
        return
    kb = tbtypes.ReplyKeyboardMarkup(resize_keyboard=True)
    kb.row("رفع إجابة", "الإجابات")
    kb.row("حذف إجابة", "طلبات التسجيل")
    kb.row("بيانات المستخدمين", "إحصائيات")
    kb.row("🔙 خروج")
    bot.send_message(message.chat.id, "أهلاً أيها المدير — اختر:", reply_markup=kb)

@bot.message_handler(func=lambda m: m.text == "🔙 خروج")
def bot_exit(m):
    if m.from_user.id != ADMIN_ID: return
    bot.send_message(m.chat.id, "تم الخروج.", reply_markup=tbtypes.ReplyKeyboardRemove())

@bot.message_handler(func=lambda m: m.text == "طلبات التسجيل")
@admin_only
def show_requests(m):
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT code,name,phone,grade_name,created_at FROM users WHERE status='pending' ORDER BY created_at DESC")
        rows = cur.fetchall(); conn.close()
    if not rows:
        bot.send_message(m.chat.id, "لا توجد طلبات جديدة ✅")
        return
    for r in rows:
        code, name, phone, grade_name, created_at = r
        txt = f"📩 طلب تسجيل:\n\n👤 {name}\n📞 {phone}\n📍 {grade_name}\n⏰ {created_at}\nكود: {code}"
        kb = tbtypes.InlineKeyboardMarkup()
        kb.row(tbtypes.InlineKeyboardButton("✅ تأكيد", callback_data=f"approve:{code}"),
               tbtypes.InlineKeyboardButton("❌ رفض", callback_data=f"reject:{code}"))
        bot.send_message(m.chat.id, txt, reply_markup=kb)

@bot.callback_query_handler(func=lambda call: call.data and (call.data.startswith("approve:") or call.data.startswith("reject:")))
def cb_approve_reject(call):
    try:
        if call.from_user.id != ADMIN_ID:
            bot.answer_callback_query(call.id, "غير مصرح")
            return
        action, code = call.data.split(":",1)
        with db_lock:
            conn = db_connect(); cur = conn.cursor()
            cur.execute("SELECT name,telegram_id FROM users WHERE code=?", (code,))
            row = cur.fetchone()
            if not row:
                bot.answer_callback_query(call.id, "المستخدم غير موجود")
                conn.close(); return
            name, telegram_id = row
            if action == "approve":
                cur.execute("UPDATE users SET status=?, reviewed_at=?, reviewed_by=? WHERE code=?", ("approved", datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), str(call.from_user.id), code))
                conn.commit()
                conn.close()
                bot.answer_callback_query(call.id, "✅ تم قبول المستخدم")
                bot.edit_message_text(f"✅ تم قبول: {name}\nكود: {code}", call.message.chat.id, call.message.message_id)
                # notify user if telegram_id present
                if telegram_id:
                    try:
                        bot.send_message(int(telegram_id), f"✅ تم قبول تسجيلك في النظام! يمكنك الآن تسجيل الدخول عبر الموقع (كود: {code}).")
                    except Exception as e:
                        print("Notify user failed:", e)
            else:
                cur.execute("UPDATE users SET status=?, reviewed_at=?, reviewed_by=? WHERE code=?", ("rejected", datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"), str(call.from_user.id), code))
                conn.commit()
                conn.close()
                bot.answer_callback_query(call.id, "❌ تم رفض المستخدم")
                bot.edit_message_text(f"❌ تم رفض: {name}\nكود: {code}", call.message.chat.id, call.message.message_id)
                if telegram_id:
                    try:
                        bot.send_message(int(telegram_id), f"❌ تم رفض طلب تسجيلك. تواصل مع الإدارة (كود: {code}).")
                    except:
                        pass
    except Exception as e:
        print("approve_reject cb err:", e)

@bot.message_handler(func=lambda m: m.text == "بيانات المستخدمين")
@admin_only
def show_users(m):
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT code,name,phone,grade_name,status,created_at FROM users ORDER BY created_at DESC LIMIT 200")
        rows = cur.fetchall(); conn.close()
    if not rows:
        bot.send_message(m.chat.id, "لا يوجد مستخدمين حتى الآن.")
        return
    for r in rows:
        code,name,phone,grade_name,status,created = r
        txt = f"👤 {name}\n📞 {phone}\n📍 {grade_name}\n🔢 كود: {code}\n🗓 الحالة: {status}\n⏰ {created}"
        bot.send_message(m.chat.id, txt)

@bot.message_handler(func=lambda m: m.text == "إحصائيات")
@admin_only
def show_stats(m):
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM users"); total = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM users WHERE status='approved'"); approved = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM users WHERE status='pending'"); pending = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM users WHERE status='rejected'"); rejected = cur.fetchone()[0]
        # uploads count by stage
        cur.execute("SELECT stage, COUNT(*) FROM uploads GROUP BY stage"); bystage = cur.fetchall()
        conn.close()
    text = f"📊 إحصائيات النظام:\n\n📋 الإجمالي: {total}\n✅ المقبولين: {approved}\n⌛ بانتظار: {pending}\n❌ المرفوضين: {rejected}\n\n"
    if bystage:
        text += "📁 إجابات حسب المرحلة:\n"
        for s,cnt in bystage:
            text += f"- {s}: {cnt}\n"
    bot.send_message(m.chat.id, text)

# ===== Upload flow via Inline Buttons =====
def make_categories_kb():
    kb = tbtypes.InlineKeyboardMarkup(row_width=2)
    for k, name in CATEGORIES.items():
        kb.add(tbtypes.InlineKeyboardButton(name, callback_data=f"cat|{k}"))
    kb.add(tbtypes.InlineKeyboardButton("🔙 إلغاء", callback_data="cancel_upload"))
    return kb

def make_stages_kb():
    kb = tbtypes.InlineKeyboardMarkup(row_width=3)
    for s in ["ابتدائي","إعدادي","ثانوي"]:
        kb.add(tbtypes.InlineKeyboardButton(s, callback_data=f"stage|{s}"))
    kb.add(tbtypes.InlineKeyboardButton("🔙 إلغاء", callback_data="cancel_upload"))
    return kb

def make_grades_kb(stage):
    kb = tbtypes.InlineKeyboardMarkup(row_width=2)
    if stage == "ابتدائي":
        items = [("prim_1","أولى ابتدائي"),("prim_2","ثانية ابتدائي"),("prim_3","ثالثة ابتدائي"),("prim_4","رابعة ابتدائي"),("prim_5","خامسة ابتدائي"),("prim_6","سادسة ابتدائي")]
    elif stage == "إعدادي":
        items = [("prep_1","أولى إعدادي"),("prep_2","ثانية إعدادي"),("prep_3","ثالثة إعدادي")]
    else:
        items = [("sec_1","أولى ثانوي"),("sec_2","ثانية ثانوي"),("sec_3","ثالثة ثانوي")]
    for key, display in items:
        kb.add(tbtypes.InlineKeyboardButton(display, callback_data=f"grade|{key}|{display}"))
    kb.add(tbtypes.InlineKeyboardButton("🔙 إلغاء", callback_data="cancel_upload"))
    return kb

def make_terms_kb():
    kb = tbtypes.InlineKeyboardMarkup()
    kb.row(tbtypes.InlineKeyboardButton("الأول", callback_data="term|الأول"),
           tbtypes.InlineKeyboardButton("الثاني", callback_data="term|الثاني"))
    kb.add(tbtypes.InlineKeyboardButton("🔙 إلغاء", callback_data="cancel_upload"))
    return kb

def make_weeks_kb():
    kb = tbtypes.InlineKeyboardMarkup(row_width=5)
    for i in range(1,16):
        kb.add(tbtypes.InlineKeyboardButton(str(i), callback_data=f"week|{i}"))
    kb.add(tbtypes.InlineKeyboardButton("🔙 إلغاء", callback_data="cancel_upload"))
    return kb

@bot.message_handler(func=lambda m: m.text == "رفع إجابة")
@admin_only
def start_upload(m):
    admin_states[m.from_user.id] = {"step":"choose_category","data":{}}
    bot.send_message(m.chat.id, "اختر التصنيف (المادة):", reply_markup=make_categories_kb())

@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("cat|"))
def cb_cat(c):
    admin_id = c.from_user.id
    if admin_id != ADMIN_ID:
        bot.answer_callback_query(c.id, "غير مصرح")
        return
    _, cat_key = c.data.split("|",1)
    state = admin_states.get(admin_id, {"step":None})
    state["data"]["category_key"] = cat_key
    state["data"]["category_name"] = CATEGORIES.get(cat_key, cat_key)
    state["step"] = "choose_stage"
    admin_states[admin_id] = state
    bot.edit_message_text(f"المادة: {state['data']['category_name']}\nاختر المرحلة:", c.message.chat.id, c.message.message_id, reply_markup=make_stages_kb())

@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("stage|"))
def cb_stage(c):
    admin_id = c.from_user.id
    if admin_id != ADMIN_ID:
        bot.answer_callback_query(c.id, "غير مصرح")
        return
    _, stage = c.data.split("|",1)
    state = admin_states.get(admin_id, {"step":None})
    state["data"]["stage"] = stage
    state["step"] = "choose_grade"
    admin_states[admin_id] = state
    bot.edit_message_text(f"المرحلة: {stage}\nاختر الصف:", c.message.chat.id, c.message.message_id, reply_markup=make_grades_kb(stage))

@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("grade|"))
def cb_grade(c):
    admin_id = c.from_user.id
    if admin_id != ADMIN_ID:
        bot.answer_callback_query(c.id, "غير مصرح")
        return
    parts = c.data.split("|")
    # grade|<key>|<display>
    if len(parts) < 3:
        bot.answer_callback_query(c.id, "خطأ البيانات")
        return
    _, grade_key, grade_display = parts[0], parts[1], parts[2]
    state = admin_states.get(admin_id, {"step":None})
    state["data"]["grade_key"] = grade_key
    state["data"]["grade_name"] = grade_display
    state["step"] = "choose_term"
    admin_states[admin_id] = state
    bot.edit_message_text(f"الصف: {grade_display}\nاختر الترم:", c.message.chat.id, c.message.message_id, reply_markup=make_terms_kb())

@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("term|"))
def cb_term(c):
    admin_id = c.from_user.id
    if admin_id != ADMIN_ID:
        bot.answer_callback_query(c.id, "غير مصرح")
        return
    _, term = c.data.split("|",1)
    state = admin_states.get(admin_id, {"step":None})
    state["data"]["term"] = term
    state["step"] = "choose_week"
    admin_states[admin_id] = state
    bot.edit_message_text(f"الترم: {term}\nاختر الأسبوع:", c.message.chat.id, c.message.message_id, reply_markup=make_weeks_kb())

@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("week|"))
def cb_week(c):
    admin_id = c.from_user.id
    if admin_id != ADMIN_ID:
        bot.answer_callback_query(c.id, "غير مصرح")
        return
    _, w = c.data.split("|",1)
    try:
        week = int(w)
    except:
        week = 1
    state = admin_states.get(admin_id, {"step":None})
    state["data"]["week"] = week
    state["step"] = "waiting_files"
    state["files"] = []
    admin_states[admin_id] = state
    bot.edit_message_text(f"الأسبوع: {week}\nالآن أرسل صورًا/ملفات (واحد أو أكثر). عند الانتهاء اكتب /done", c.message.chat.id, c.message.message_id)

@bot.message_handler(commands=['done'])
def cmd_done(message):
    admin_id = message.from_user.id
    if admin_id != ADMIN_ID:
        return
    state = admin_states.get(admin_id)
    if not state or state.get("step") != "waiting_files":
        bot.send_message(message.chat.id, "لا يوجد تحميل جارٍ الآن.")
        return
    files = state.get("files", [])
    if not files:
        bot.send_message(message.chat.id, "لم يتم استلام أي ملفات. الإلغاء.")
        admin_states.pop(admin_id, None)
        return
    # Save to DB
    data = state["data"]
    category_key = data.get("category_key")
    category_name = data.get("category_name")
    stage = data.get("stage")
    grade_key = data.get("grade_key")
    grade_name = data.get("grade_name")
    term = data.get("term")
    week = data.get("week")
    upload_key = f"ans_{int(time.time())}"
    now = datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S")
    files_json = json.dumps(files, ensure_ascii=False)
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("""INSERT INTO uploads (upload_key,category_key,category_name,stage,grade_key,grade_name,term,week,files_json,uploader_id,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?)""", (upload_key, category_key, category_name, stage, grade_key, grade_name, term, week, files_json, str(admin_id), now))
        conn.commit(); conn.close()
    bot.send_message(admin_id, "✅ تم حفظ الملفات بنجاح.", reply_markup=tbtypes.ReplyKeyboardMarkup(resize_keyboard=True).row("رفع إجابة","الإجابات"))
    admin_states.pop(admin_id, None)

@bot.message_handler(content_types=['photo','document'])
def receive_files(message):
    admin_id = message.from_user.id
    if admin_id != ADMIN_ID:
        return
    state = admin_states.get(admin_id)
    if not state or state.get("step") != "waiting_files":
        bot.send_message(admin_id, "لم يتم بدء عملية رفع. اضغط 'رفع إجابة' أولاً.")
        return
    file_entry = {"name": None, "type": None, "telegram_file_id": None, "external_url": None}
    try:
        if message.content_type == 'photo':
            # take largest photo
            ph = message.photo[-1]
            file_id = ph.file_id
            file_entry["telegram_file_id"] = file_id
            file_entry["type"] = "photo"
            file_entry["name"] = f"صورة_{int(time.time())}"
            # download and upload to imgbb
            try:
                f_info = bot.get_file(file_id)
                bdata = bot.download_file(f_info.file_path)
                url = upload_to_imgbb(bdata)
                if url:
                    file_entry["external_url"] = url
            except Exception as e:
                print("photo upload err:", e)
        elif message.content_type == 'document':
            doc = message.document
            file_id = doc.file_id
            file_entry["telegram_file_id"] = file_id
            file_entry["type"] = "pdf"
            file_entry["name"] = doc.file_name or f"doc_{int(time.time())}"
            # download & upload to imgbb if small image or keep telegram file_id
            try:
                f_info = bot.get_file(file_id)
                bdata = bot.download_file(f_info.file_path)
                # attempt to upload to imgbb for a web link (imgbb for images only, for pdf it might fail)
                url = None
                if len(bdata) < 5_000_000:  # arbitrary small limit
                    url = upload_to_imgbb(bdata)
                if url:
                    file_entry["external_url"] = url
            except Exception as e:
                print("doc upload err:", e)
        # append to state
        state_files = state.get("files", [])
        state_files.append(file_entry)
        state["files"] = state_files
        admin_states[admin_id] = state
        bot.send_message(admin_id, "✅ تم استلام الملف/الصورة. أرسِل ملفات أخرى أو اكتب /done للانتهاء.")
    except Exception as e:
        print("receive_files err:", e)
        bot.send_message(admin_id, "حدث خطأ أثناء استقبال الملف.")

@bot.message_handler(func=lambda m: m.text == "الإجابات")
@admin_only
def admin_view_uploads(m):
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("SELECT upload_key,category_name,grade_name,term,week,files_json FROM uploads ORDER BY created_at DESC LIMIT 50")
        rows = cur.fetchall(); conn.close()
    if not rows:
        bot.send_message(m.chat.id, "لا توجد إجابات مرفوعة حتى الآن.")
        return
    for r in rows:
        upload_key, cat_name, grade_name, term, week, files_json = r
        caption = f"📁 {cat_name} — {grade_name} — {term} — أسبوع {week}\nكود: {upload_key}"
        try:
            files = json.loads(files_json)
        except:
            files = []
        # send first file preview if exists
        if files:
            first = files[0]
            if first.get("external_url"):
                try:
                    bot.send_message(m.chat.id, caption + f"\n{first.get('external_url')}")
                except:
                    bot.send_message(m.chat.id, caption)
            elif first.get("telegram_file_id"):
                if first.get("type") == "photo":
                    try:
                        bot.send_photo(m.chat.id, first.get("telegram_file_id"), caption=caption)
                    except:
                        bot.send_message(m.chat.id, caption)
                else:
                    try:
                        bot.send_document(m.chat.id, first.get("telegram_file_id"), caption=caption)
                    except:
                        bot.send_message(m.chat.id, caption)
        else:
            bot.send_message(m.chat.id, caption)
        kb = tbtypes.InlineKeyboardMarkup()
        kb.row(tbtypes.InlineKeyboardButton("🗑 حذف", callback_data=f"del|{upload_key}"))
        bot.send_message(m.chat.id, "خيارات:", reply_markup=kb)

@bot.callback_query_handler(func=lambda c: c.data and c.data.startswith("del|"))
def cb_delete_upload(c):
    if c.from_user.id != ADMIN_ID:
        bot.answer_callback_query(c.id, "غير مصرح")
        return
    _, upload_key = c.data.split("|",1)
    with db_lock:
        conn = db_connect(); cur = conn.cursor()
        cur.execute("DELETE FROM uploads WHERE upload_key=?", (upload_key,))
        conn.commit(); conn.close()
    bot.answer_callback_query(c.id, "✅ تم الحذف")
    try:
        bot.edit_message_text(f"🗑 تم حذف: {upload_key}", c.message.chat.id, c.message.message_id)
    except:
        pass

# ============================
# ====== Run Flask + Bot ======
# ============================
def start_flask():
    # create DB if not exists
    init_db()
    app.run(host=FLASK_HOST, port=FLASK_PORT)

def start_bot():
    # start polling (non-blocking)
    print("Bot polling started...")
    bot.infinity_polling()

if __name__ == "__main__":
    init_db()
    # run flask in a thread, bot in main thread or vice versa
    threading.Thread(target=start_flask).start()
    # delay small time to ensure flask started if needed
    time.sleep(1)
    start_bot()
    