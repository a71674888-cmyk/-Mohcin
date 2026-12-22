# -*- coding: utf-8 -*-
import json, os, asyncio, traceback
from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    Application, CommandHandler, CallbackQueryHandler,
    MessageHandler, filters, ContextTypes
)
import google.generativeai as genai
import requests

CONFIG_FILE = "config.json"
PROJECTS_DIR = "projects"
os.makedirs(PROJECTS_DIR, exist_ok=True)

# ---------- الإعدادات ----------
def load_config():
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg = json.load(f)
        except Exception:
            cfg = {}
    else:
        cfg = {}
    cfg.setdefault("telegram_token", "")
    cfg.setdefault("active_provider", "gemini")
    cfg.setdefault("keys", {"gemini": "", "openrouter": "", "groq": ""})
    return cfg

def save_config(cfg):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=2)

config = load_config()

# حالات المستخدم
waiting_for_key = {}      # {user_id: provider}
user_mode = {}            # {user_id: "task" | "code" | "app"}

# ---------- الأزرار ----------
def main_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🤖 مهمة جديدة", callback_data="new_task"),
         InlineKeyboardButton("📄 توليد كود", callback_data="gen_code")],
        [InlineKeyboardButton("📱 صنع تطبيق", callback_data="gen_app")],
        [InlineKeyboardButton("🔑 تغيير المفتاح", callback_data="change_key")],
        [InlineKeyboardButton("🔄 تبديل المزوّد", callback_data="switch_provider"),
         InlineKeyboardButton("ℹ️ الحالة", callback_data="status")],
    ])

def provider_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🟢 Gemini", callback_data="prov_gemini")],
        [InlineKeyboardButton("🔵 OpenRouter", callback_data="prov_openrouter")],
        [InlineKeyboardButton("🟣 Groq", callback_data="prov_groq")],
        [InlineKeyboardButton("🔙 رجوع", callback_data="status")],
    ])

def key_prompt_menu():
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔑 أدخل الرمز المشحون / الجديد", callback_data="change_key")],
        [InlineKeyboardButton("🔄 تبديل المزوّد", callback_data="switch_provider")],
    ])

# ---------- المزوّدون ----------
def call_gemini(prompt, key):
    genai.configure(api_key=key)
    model = genai.GenerativeModel("gemini-1.5-flash")
    r = model.generate_content(prompt)
    return r.text

def call_openrouter(prompt, key):
    url = "https://openrouter.ai/api/v1/chat/completions"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    body = {
        "model": "meta-llama/llama-3.1-8b-instruct:free",
        "messages": [{"role": "user", "content": prompt}],
    }
    r = requests.post(url, headers=headers, json=body, timeout=60)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]

def call_groq(prompt, key):
    url = "https://api.groq.com/openai/v1/chat/completions"
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    body = {
        "model": "llama-3.1-8b-instant",
        "messages": [{"role": "user", "content": prompt}],
    }
    r = requests.post(url, headers=headers, json=body, timeout=60)
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]

PROVIDERS = {
    "gemini": call_gemini,
    "openrouter": call_openrouter,
    "groq": call_groq,
}

async def ask_ai(prompt: str):
    """يحاول المزوّد النشط، ثم يجرّب البقية تلقائياً عند نفاد الرصيد."""
    cfg = load_config()
    order = [cfg["active_provider"]] + [p for p in PROVIDERS if p != cfg["active_provider"]]
    last_err = None
    for prov in order:
        key = cfg["keys"].get(prov, "").strip()
        if not key:
            continue
        try:
            result = await asyncio.to_thread(PROVIDERS[prov], prompt, key)
            if prov != cfg["active_provider"]:
                cfg["active_provider"] = prov
                save_config(cfg)
            return result, None, prov
        except Exception as e:
            last_err = str(e)
            msg = last_err.lower()
            if any(x in msg for x in [
                "429", "quota", "insufficient", "401", "unauthorized",
                "invalid api key", "rate limit"
            ]):
                continue
            return None, f"ERR: {last_err}", prov
    return None, "QUOTA", None

# ---------- الأوامر ----------
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "👋 أهلاً! أنا بوت ذكاء اصطناعي بأزرار.\nاختر من القائمة:",
        reply_markup=main_menu()
    )

async def status_text():
    cfg = load_config()
    lines = ["📊 الحالة:", f"- المزوّد النشط: `{cfg['active_provider']}`"]
    for p, k in cfg["keys"].items():
        lines.append(f"- مفتاح {p}: {'✅ موجود' if k else '❌ غير موجود'}")
    return "\n".join(lines)

# ---------- الأزرار ----------
async def on_button(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    uid = q.from_user.id
    data = q.data
    cfg = load_config()

    if data == "new_task":
        user_mode[uid] = "task"
        await q.message.reply_text("✍️ اكتب مهمتك الآن:")
    elif data == "gen_code":
        user_mode[uid] = "code"
        await q.message.reply_text("💻 اكتب وصف الكود (اللغة + الوظيفة):")
    elif data == "gen_app":
        user_mode[uid] = "app"
        await q.message.reply_text("📱 اكتب وصف التطبيق (الفكرة + الميزات):")
    elif data == "change_key":
        waiting_for_key[uid] = cfg["active_provider"]
        await q.message.reply_text(
            f"🔑 أرسل المفتاح الجديد لـ `{cfg['active_provider']}` الآن:",
            parse_mode="Markdown"
        )
    elif data == "switch_provider":
        await q.message.reply_text("اختر المزوّد:", reply_markup=provider_menu())
    elif data.startswith("prov_"):
        prov = data.replace("prov_", "")
        cfg["active_provider"] = prov
        save_config(cfg)
        if not cfg["keys"].get(prov):
            waiting_for_key[uid] = prov
            await q.message.reply_text(f"✅ تم التبديل إلى {prov}.\n🔑 أرسل المفتاح الآن:")
        else:
            await q.message.reply_text(f"✅ تم التبديل إلى {prov}.", reply_markup=main_menu())
    elif data == "status":
        await q.message.reply_text(
            await status_text(),
            reply_markup=main_menu(),
            parse_mode="Markdown"
        )

# ---------- النصوص ----------
def save_project(name: str, content: str) -> str:
    safe = "".join(c for c in name if c.isalnum() or c in "-_ ").strip() or "project"
    path = os.path.join(PROJECTS_DIR, f"{safe}.txt")
    i = 1
    while os.path.exists(path):
        path = os.path.join(PROJECTS_DIR, f"{safe}_{i}.txt")
        i += 1
    with open(path, "w", encoding="utf-8") as f:
        f.write(content)
    return path

async def on_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    uid = update.effective_user.id
    text = update.message.text.strip()

    # إدخال مفتاح جديد
    if uid in waiting_for_key:
        prov = waiting_for_key.pop(uid)
        cfg = load_config()
        cfg["keys"][prov] = text
        cfg["active_provider"] = prov
        save_config(cfg)
        await update.message.reply_text(
            f"✅ تم حفظ مفتاح {prov} وتحديث الإعدادات.\nالبوت جاهز للعمل.",
            reply_markup=main_menu()
        )
        return

    mode = user_mode.get(uid, "task")
    if mode == "code":
        prompt = f"اكتب كوداً كاملاً جاهزاً للتشغيل حسب الوصف التالي، مع تعليقات مختصرة:\n{text}"
    elif mode == "app":
        prompt = (
            "اقترح هيكل تطبيق كامل حسب الفكرة التالية، واكتب الكود الأساسي له "
            "بلغة مناسبة، مع خطوات التشغيل:\n" + text
        )
    else:
        prompt = text

    msg = await update.message.reply_text("⏳ جاري المعالجة...")
    answer, err, prov = await ask_ai(prompt)

    if err == "QUOTA" or (err and "quota" in err.lower()):
        await msg.edit_text(
            "⚠️ انتهى الرصيد أو المفتاح غير صالح في كل المزوّدات.\nاضغط لإدخال رمز جديد:",
            reply_markup=key_prompt_menu()
        )
        return
    if err:
        await msg.edit_text(f"❌ خطأ: {err}", reply_markup=main_menu())
        return

    # حفظ المشاريع المولّدة
    if mode in ("code", "app"):
        save_project(text[:40], answer)

    chunks = [answer[i:i+4000] for i in range(0, len(answer), 4000)]
    await msg.edit_text(f"✅ (عبر {prov})\n\n" + chunks[0], reply_markup=main_menu())
    for c in chunks[1:]:
        await update.message.reply_text(c)

# ---------- التشغيل ----------
def main():
    cfg = load_config()
    token = cfg.get("telegram_token", "").strip()
    if not token:
        token = input("أدخل توكن البوت (BotFather): ").strip()
        cfg["telegram_token"] = token
        save_config(cfg)

    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    print("✅ البوت يعمل... اضغط Ctrl+C للإيقاف")
    app.run_polling()

if __name__ == "__main__":
    try:
        main()
    except Exception:
        traceback.print_exc()