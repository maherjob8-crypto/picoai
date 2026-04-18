import sqlite3
from fastapi import FastAPI, Request, UploadFile, File, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel
from datetime import datetime, timedelta
import uvicorn
import os
import io
import json
import requests
import base64

app = FastAPI(title="Pico Ai Pro System")

# ================= دالة للاتصال بقاعدة البيانات بأمان (تمنع التجميد) =================
def get_db():
    # timeout=10 يجبر السيرفر على الانتظار وعدم إعطاء خطأ database is locked
    return sqlite3.connect('pico_ai.db', timeout=10)

# ================= إعداد قاعدة البيانات =================
def init_db():
    conn = get_db()
    c = conn.cursor()
    
    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT, email TEXT UNIQUE, password TEXT,
        role TEXT DEFAULT 'user', status TEXT DEFAULT 'active',
        subscription TEXT DEFAULT 'inactive', expiry_date TEXT DEFAULT ''
    )''')
    
    c.execute('''CREATE TABLE IF NOT EXISTS support (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT, message TEXT, reply TEXT DEFAULT '', status TEXT DEFAULT 'open'
    )''')
    
    c.execute('''CREATE TABLE IF NOT EXISTS settings (
        id INTEGER PRIMARY KEY, broadcast_msg TEXT DEFAULT '', msg_type TEXT DEFAULT 'info'
    )''')
    c.execute("INSERT OR IGNORE INTO settings (id, broadcast_msg) VALUES (1, '')")
    
    c.execute('''CREATE TABLE IF NOT EXISTS stats (id INTEGER PRIMARY KEY, visitors INTEGER)''')
    c.execute("INSERT OR IGNORE INTO stats (id, visitors) VALUES (1, 0)")
    
    c.execute('''CREATE TABLE IF NOT EXISTS payments (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_email TEXT, txid TEXT, status TEXT DEFAULT 'pending'
    )''')

    try:
        c.execute("INSERT INTO users (name, email, password, role, subscription) VALUES (?, ?, ?, ?, ?)", 
                  ('المدير العام', 'admin@picoai.site', '963Maher#Maher@', 'admin', 'active'))
    except sqlite3.IntegrityError: pass
        
    conn.commit()
    conn.close()

init_db()

app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_credentials=True, allow_methods=["*"], allow_headers=["*"])

@app.middleware("http")
async def count_visitors(request: Request, call_next):
    # ننفذ الطلب أولاً ثم نحدث العداد لتجنب تعليق الطلبات الأساسية
    response = await call_next(request)
    if request.url.path == "/" and response.status_code == 200:
        try:
            conn = get_db()
            c = conn.cursor()
            c.execute("UPDATE stats SET visitors = visitors + 1 WHERE id = 1")
            conn.commit()
            conn.close()
        except: pass # تجاهل أخطاء العداد إن حدثت كي لا يتأثر المستخدم
    return response

# ================= نماذج البيانات =================
class AuthUser(BaseModel): name: str = ""; email: str; password: str
class AdminReply(BaseModel): msg_id: int; reply: str
class UserAction(BaseModel): email: str; action: str; days: int = 30; value: str = ""
class BroadcastReq(BaseModel): message: str; type: str = "info"
class SupportMsg(BaseModel): email: str; message: str
class PaymentReq(BaseModel): email: str; txid: str

# ================= مسارات الإدارة والمستخدمين =================

@app.post("/api/payment/submit")
async def submit_payment(req: PaymentReq):
    conn = get_db()
    c = conn.cursor()
    c.execute("DELETE FROM payments WHERE user_email=? AND status='pending'", (req.email,))
    c.execute("INSERT INTO payments (user_email, txid) VALUES (?, ?)", (req.email, req.txid))
    conn.commit()
    conn.close()
    return {"status": "success"}

@app.post("/api/admin/broadcast")
async def set_broadcast(req: BroadcastReq):
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE settings SET broadcast_msg = ?, msg_type = ? WHERE id = 1", (req.message, req.type))
    conn.commit()
    conn.close()
    return {"status": "success"}

@app.get("/api/broadcast")
async def get_broadcast():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT broadcast_msg, msg_type FROM settings WHERE id = 1")
    res = c.fetchone()
    conn.close()
    return {"message": res[0], "type": res[1]} if res else {"message": ""}

@app.post("/api/support/send")
async def send_msg(msg: SupportMsg):
    conn = get_db()
    c = conn.cursor()
    c.execute("INSERT INTO support (user_email, message) VALUES (?, ?)", (msg.email, msg.message))
    conn.commit()
    conn.close()
    return {"status": "success"}

@app.get("/api/support/my_msgs")
async def get_my_msgs(email: str):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT message, reply, status FROM support WHERE user_email=?", (email,))
    rows = c.fetchall()
    msgs = [{"msg": r[0], "reply": r[1], "status": r[2]} for r in rows] if rows else []
    conn.close()
    return msgs

@app.get("/api/admin/support/all")
async def get_all_support():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT id, user_email, message, reply, status FROM support ORDER BY id DESC")
    rows = c.fetchall()
    msgs = [{"id": r[0], "email": r[1], "msg": r[2], "reply": r[3], "status": r[4]} for r in rows] if rows else []
    conn.close()
    return msgs

@app.post("/api/admin/support/reply")
async def reply_support(req: AdminReply):
    conn = get_db()
    c = conn.cursor()
    c.execute("UPDATE support SET reply = ?, status = 'closed' WHERE id = ?", (req.reply, req.msg_id))
    conn.commit()
    conn.close()
    return {"status": "success"}

@app.post("/api/admin/user_action")
async def manage_user(req: UserAction):
    conn = get_db()
    c = conn.cursor()
    if req.action == "approve":
        expiry = (datetime.now() + timedelta(days=req.days)).strftime("%Y-%m-%d")
        c.execute("UPDATE users SET subscription='active', expiry_date=? WHERE email=?", (expiry, req.email))
        c.execute("UPDATE payments SET status='approved' WHERE user_email=? AND status='pending'", (req.email,))
    elif req.action == "reject_payment":
        c.execute("UPDATE payments SET status='rejected' WHERE user_email=? AND status='pending'", (req.email,))
    elif req.action == "deactivate":
        c.execute("UPDATE users SET subscription='inactive', expiry_date='' WHERE email=?", (req.email,))
    elif req.action == "ban":
        c.execute("UPDATE users SET status='banned' WHERE email=?", (req.email,))
    elif req.action == "unban":
        c.execute("UPDATE users SET status='active' WHERE email=?", (req.email,))
    conn.commit()
    conn.close()
    return {"status": "success"}

@app.get("/api/admin/stats")
async def get_stats():
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT visitors FROM stats WHERE id=1")
    v = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM users")
    u = c.fetchone()[0]
    c.execute("SELECT COUNT(*) FROM support WHERE status='open'")
    m = c.fetchone()[0]
    conn.close()
    return {"visitors": v, "total_users": u, "open_tickets": m}

@app.get("/api/admin/users")
async def get_all_users():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        SELECT name, email, role, status, subscription, expiry_date, 
        (SELECT txid FROM payments WHERE user_email = users.email AND status = 'pending' ORDER BY id DESC LIMIT 1) as txid
        FROM users WHERE role != 'admin' ORDER BY id DESC
    ''')
    rows = c.fetchall()
    users = [{"name": r[0], "email": r[1], "role": r[2], "status": r[3], "sub": r[4], "expiry": r[5], "txid": r[6] or ""} for r in rows] if rows else []
    conn.close()
    return users

@app.post("/api/signup")
async def signup(user: AuthUser):
    try:
        conn = get_db()
        c = conn.cursor()
        c.execute("INSERT INTO users (name, email, password) VALUES (?, ?, ?)", (user.name, user.email, user.password))
        conn.commit()
        conn.close()
        return {"status": "success", "message": "تم إنشاء الحساب بنجاح!"}
    except sqlite3.IntegrityError:
        raise HTTPException(status_code=400, detail="هذا البريد الإلكتروني مسجل مسبقاً!")
    except sqlite3.OperationalError:
        raise HTTPException(status_code=500, detail="النظام مشغول حالياً، حاول مرة أخرى.")

@app.post("/api/login")
async def login(user: AuthUser):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT name, email, role, status, subscription, expiry_date FROM users WHERE email=? AND password=?", (user.email, user.password))
    res = c.fetchone()
    conn.close()
    if res:
        if res[3] == 'banned': raise HTTPException(status_code=403, detail="تم حظر حسابك من قبل الإدارة.")
        return {"status": "success", "name": res[0], "email": res[1], "role": res[2], "subscription": res[4], "expiry": res[5]}
    raise HTTPException(status_code=401, detail="البيانات غير صحيحة.")

@app.get("/api/user/status")
async def get_user_status(email: str):
    conn = get_db()
    c = conn.cursor()
    c.execute("SELECT subscription, status, expiry_date FROM users WHERE email=?", (email,))
    res = c.fetchone()
    conn.close()
    if res:
        return {"subscription": res[0], "status": res[1], "expiry": res[2]}
    raise HTTPException(status_code=404)

# ================= العقل المدبر (OpenRouter) =================
OPENROUTER_API_KEY = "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"

@app.post("/api/analyze-chart")
async def analyze_chart(chart_image: UploadFile = File(...)):
    if not chart_image.content_type.startswith('image/'):
        raise HTTPException(status_code=400, detail="يجب رفع صورة فقط")

    try:
        image_bytes = await chart_image.read()
        base64_image = base64.b64encode(image_bytes).decode('utf-8')
        mime_type = chart_image.content_type

        prompt = """
        أنت خبير تداول فوركس تعتمد على استراتيجية السكالبينج (SMC - Smart Money Concepts).
        حلل الصورة المرفقة (فريم 15 دقيقة).
        أرجع النتيجة حصراً بصيغة JSON صحيحة بهذا الشكل بالضبط وبدون أي نصوص إضافية:
        {
            "type": "BUY أو SELL",
            "entry": "رقم الدخول",
            "stop_loss": "رقم الستوب",
            "take_profit": "رقم الهدف",
            "confidence": "نسبة الثقة كـ 85%",
            "explanation": "شرح فني بسيط لسبب الدخول"
        }
        """

        headers = {
            "Authorization": f"Bearer {OPENROUTER_API_KEY}",
            "Content-Type": "application/json",
            "HTTP-Referer": "http://localhost:8000",
            "X-Title": "Pico Ai"
        }

        payload = {
            "model": "google/gemini-3.1-pro-preview", 
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime_type};base64,{base64_image}"}}
                    ]
                }
            ]
        }

        response = requests.post("https://openrouter.ai/api/v1/chat/completions", headers=headers, json=payload)
        response_data = response.json()

        if "error" in response_data:
            raise Exception(response_data["error"]["message"])

        ai_reply = response_data["choices"][0]["message"]["content"]
        clean_text = ai_reply.replace('```json', '').replace('```', '').strip()
        signal_data = json.loads(clean_text)

        return {"status": "success", "signal": signal_data}

    except Exception as e:
        print(f"OpenRouter Error: {str(e)}")
        raise HTTPException(status_code=500, detail="فشل التحليل، تأكد من المفتاح ووضوح الصورة.")

@app.get("/")
async def serve_home(): return FileResponse("index.html")
@app.get("/dashboard")
async def serve_dashboard(): return FileResponse("dashboard.html")

@app.get("/manifest.json")
async def serve_manifest(): return FileResponse("manifest.json")

@app.get("/sw.js")
async def serve_sw(): return FileResponse("sw.js", media_type="application/javascript")

if __name__ == "__main__":
    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)