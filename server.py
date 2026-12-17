"""
بک‌اند فیت‌باکس (FastAPI)
  - صفحه اصلی: مشاور هوشمند (/api/smart-plan)
  - لاگین و داشبورد: ثبت‌نام، ورود، پروفایل (با دیتابیس SQLite)

نصب:
    pip install fastapi "uvicorn[standard]"

اجرا (داخل همین پوشه):
    python -m uvicorn server:app --reload

سایت (وب‌اپ) هم از همین سرور باز می‌شود:  http://127.0.0.1:8000

مستندات تعاملی (برای تست دستی): http://127.0.0.1:8000/docs
"""

import hashlib
import hmac
import json
import os
import random
import re
import secrets
import sqlite3
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import date
from pathlib import Path
from typing import Literal, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from paid_content import ACCESS as PAID_ACCESS, DIET_PROGRAMS, EXERCISE_PROGRAMS

# --- خواندن فایل .env کنار server.py (برای ست کردن ساده‌ی کلید هوش مصنوعی) ---
# یک فایل به اسم .env بسازید و داخلش بنویسید:  ANTHROPIC_API_KEY=sk-ant-...
_env_file = Path(__file__).with_name(".env")
if _env_file.exists():
    for _line in _env_file.read_text(encoding="utf-8").splitlines():
        _line = _line.strip()
        if _line and not _line.startswith("#") and "=" in _line:
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))

app = FastAPI(title="FitBox API", version="1.0")

# ------------------------------------------------------------------
# CORS: بدون این بخش، مرورگر درخواست fetch از main.html را بلاک می‌کند
# (چه فایل را با دوبار کلیک باز کنید، چه از یک پورت دیگر سرو شود).
# موقع انتشار واقعی به‌جای "*" آدرس سایت خودتان را بگذارید.
# ------------------------------------------------------------------
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ------------------------------------------------------------------
# مدل‌های ورودی و خروجی (کلیدها دقیقاً همان data-ingredient و data-pain در main.html)
# ------------------------------------------------------------------
Ingredient = Literal[
    "egg", "chicken", "potato", "lentil", "tomato", "rice", "mushroom", "cheese"
]
PainType = Literal["neck", "back", "knee"]


class PlanRequest(BaseModel):
    ingredients: list[Ingredient] = []
    pain_type: PainType = "neck"
    custom_ingredients: list[str] = []  # موادی که کاربر دستی تایپ کرده


class RecipeOut(BaseModel):
    title: str
    calories: str
    protein: str
    recipe: str


class PlanResponse(BaseModel):
    recipes: list[RecipeOut]
    ai_recipe: Optional[RecipeOut] = None  # بهترین رسپی پیشنهادی هوش مصنوعی (اگر فعال باشد)
    ai_error: Optional[str] = None  # دلیل نیامدن رسپی هوش مصنوعی (برای نمایش به کاربر)
    exercise: str  # HTML آماده؛ main.js آن را با innerHTML داخل باکس نارنجی می‌گذارد


# ------------------------------------------------------------------
# بانک رسپی‌ها
# needs = مواد لازم (از همان ۸ کلید بالا)، calories و protein تقریبی برای یک وعده هستند
# ------------------------------------------------------------------
INGREDIENT_LABELS = {
    "egg": "تخم‌مرغ",
    "chicken": "سینه مرغ",
    "potato": "سیب‌زمینی",
    "lentil": "عدس و حبوبات",
    "tomato": "گوجه و خیار",
    "rice": "برنج",
    "mushroom": "قارچ و اسفناج",
    "cheese": "پنیر و گردو",
}

RECIPES = [
    # --- سه ماده‌ای ---
    {
        "title": "خوراک مرغ، قارچ و گوجه",
        "needs": {"chicken", "mushroom", "tomato"},
        "calories": 310,
        "protein": 41,
        "recipe": "۱۲۰ گرم سینه مرغ را تکه‌تکه کنید و در تابه نچسب با ۱ قاشق چایخوری روغن زیتون تفت بدهید. قارچ ورقه‌شده و گوجه خردشده را اضافه کنید و با نمک، فلفل و کمی زردچوبه ۱۵ دقیقه روی حرارت ملایم بپزید.",
    },
    # --- دو ماده‌ای ---
    {
        "title": "چلو مرغ رژیمی",
        "needs": {"chicken", "rice"},
        "calories": 340,
        "protein": 40,
        "recipe": "۱۲۰ گرم سینه مرغ را با کمی زعفران و آبلیمو ماریناد کنید و در تابه نچسب یا فر بپزید. کنارش فقط ۵ قاشق غذاخوری برنج آبکش‌شده بکشید و با سالاد سرو کنید.",
    },
    {
        "title": "خوراک مرغ و سیب‌زمینی تنوری",
        "needs": {"chicken", "potato"},
        "calories": 370,
        "protein": 40,
        "recipe": "سیب‌زمینی را درشت خرد کنید و با ۱۲۰ گرم سینه مرغ، نمک، فلفل و کمی روغن زیتون در فر ۲۰۰ درجه حدود ۳۵ دقیقه بپزید تا طلایی شود.",
    },
    {
        "title": "سالاد مرغ گریل",
        "needs": {"chicken", "tomato"},
        "calories": 280,
        "protein": 38,
        "recipe": "سینه مرغ را گریل یا در تابه نچسب بپزید و ورقه کنید. روی گوجه و خیار خردشده بریزید و با آبلیمو، نمک و کمی زیتون سس کنید.",
    },
    {
        "title": "مرغ و قارچ تفت‌داده",
        "needs": {"chicken", "mushroom"},
        "calories": 280,
        "protein": 40,
        "recipe": "مرغ خردشده را در تابه تفت بدهید تا رنگ بگیرد، سپس قارچ ورقه‌شده را اضافه کنید و تا کشیده شدن آب قارچ بپزید. با فلفل سیاه و کمی آبلیمو سرو کنید.",
    },
    {
        "title": "عدس‌پلو رژیمی",
        "needs": {"lentil", "rice"},
        "calories": 290,
        "protein": 12,
        "recipe": "۵ قاشق برنج را با یک پیاله عدس پخته مخلوط کنید و با کمی دارچین و زیره دم بگذارید. روغن را به حداقل برسانید و با سالاد سرو کنید.",
    },
    {
        "title": "سوپ عدس و سبزیجات",
        "needs": {"lentil", "tomato"},
        "calories": 220,
        "protein": 13,
        "recipe": "عدس را با پیاز و گوجه خردشده در آب بپزید تا نرم شود. با نمک، زردچوبه و آبلیمو طعم‌دار کنید و در صورت دلخواه نیمه‌له کنید.",
    },
    {
        "title": "کوکو سیب‌زمینی رژیمی",
        "needs": {"potato", "egg"},
        "calories": 300,
        "protein": 16,
        "recipe": "یک سیب‌زمینی آب‌پز را له کنید، با ۲ تخم‌مرغ، نمک و زردچوبه مخلوط کنید و در تابه نچسب با کمترین روغن از دو طرف سرخ کنید.",
    },
    {
        "title": "سیب‌زمینی تنوری با پنیر",
        "needs": {"potato", "cheese"},
        "calories": 270,
        "protein": 16,
        "recipe": "سیب‌زمینی را در فر بپزید، وسطش را باز کنید و پنیر کم‌چرب و کمی گردوی خردشده داخلش بگذارید. چند دقیقه دیگر در فر بماند تا پنیر نرم شود.",
    },
    {
        "title": "املت قارچ و اسفناج",
        "needs": {"egg", "mushroom"},
        "calories": 280,
        "protein": 19,
        "recipe": "قارچ و اسفناج را در تابه نچسب با ۱ قاشق چایخوری روغن زیتون تفت بدهید تا آبشان کشیده شود. ۲ تخم‌مرغ را اضافه کنید و با نمک و فلفل روی حرارت ملایم بپزید.",
    },
    {
        "title": "املت گوجه کم‌روغن",
        "needs": {"egg", "tomato"},
        "calories": 240,
        "protein": 13,
        "recipe": "گوجه را با کمی پیاز در تابه نچسب بپزید تا آبش کشیده شود. ۲ تخم‌مرغ را اضافه کنید و با نمک و فلفل بپزید؛ نان سنگک فقط به اندازه یک کف دست.",
    },
    {
        "title": "صبحانه تخم‌مرغ، پنیر و گردو",
        "needs": {"egg", "cheese"},
        "calories": 340,
        "protein": 24,
        "recipe": "۲ تخم‌مرغ آبپز، یک تکه پنیر کم‌چرب و ۲ عدد گردو را کنار هم سرو کنید. سیر بودن این صبحانه تا ظهر پایدار می‌ماند.",
    },
    {
        "title": "خوراک قارچ و پنیر",
        "needs": {"mushroom", "cheese"},
        "calories": 240,
        "protein": 14,
        "recipe": "قارچ را در تابه نچسب تفت بدهید، اسفناج و پنیر کم‌چرب را اضافه کنید و تا ذوب شدن پنیر هم بزنید. گردوی خردشده را روی آن بپاشید.",
    },
    # --- تک‌ماده‌ای (برای وقتی که کاربر فقط یک ماده انتخاب کرده) ---
    {
        "title": "عدسی خانگی",
        "needs": {"lentil"},
        "calories": 220,
        "protein": 14,
        "recipe": "عدس پخته را با ۱ قاشق چایخوری روغن زیتون و کمی سیر داغ، نمک و زیره مخلوط کنید و با آبلیمو و نان سبوس‌دار بخورید.",
    },
    {
        "title": "تخم‌مرغ آبپز با سبزی",
        "needs": {"egg"},
        "calories": 140,
        "protein": 12,
        "recipe": "۲ تخم‌مرغ را ۹ دقیقه بپزید، سرد کنید و با سبزی تازه، نمک و فلفل سیاه سرو کنید.",
    },
    {
        "title": "سینه مرغ گریل ساده",
        "needs": {"chicken"},
        "calories": 240,
        "protein": 37,
        "recipe": "سینه مرغ را با نمک، فلفل، زردچوبه و آبلیمو ماریناد کنید و در تابه نچسب از هر طرف ۶ تا ۷ دقیقه بپزید.",
    },
    {
        "title": "سیب‌زمینی تنوری ادویه‌دار",
        "needs": {"potato"},
        "calories": 170,
        "protein": 4,
        "recipe": "سیب‌زمینی را ورقه کنید، با نمک و کمی ادویه و چند قطره روغن مخلوط کنید و در فر ۲۰۰ درجه حدود ۳۰ دقیقه بپزید.",
    },
    {
        "title": "سالاد شیرازی با آبلیمو",
        "needs": {"tomato"},
        "calories": 60,
        "protein": 2,
        "recipe": "گوجه، خیار و پیاز را ریز خرد کنید و با آبلیمو، نعناع خشک، نمک و کمی زیتون مخلوط کنید. به‌عنوان مکمل کنار هر وعده عالی است.",
    },
]

MAX_RECIPES = 4  # main.html رسپی‌ها را در دو ستون نشان می‌دهد
MIN_RECIPES = 2

_FA_DIGITS = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")


def _fa(n: int) -> str:
    return str(n).translate(_FA_DIGITS)


def _to_out(r: dict, note: str = "") -> RecipeOut:
    return RecipeOut(
        title=r["title"],
        calories=f"{_fa(r['calories'])} kcal",
        protein=f"{_fa(r['protein'])} گرم",
        recipe=note + r["recipe"],
    )


def pick_recipes(selected: set[str]) -> list[RecipeOut]:
    """
    ۱) رسپی‌هایی که همه مواد لازمشان را کاربر انتخاب کرده؛ ترکیب‌های پرمواد اول می‌آیند.
    ۲) اگر کمتر از ۲ رسپی پیدا شد، رسپی‌هایی که فقط یک ماده کم دارند (با یادداشت) اضافه می‌شوند.
    ترتیب هر روز عوض می‌شود (طبق وعده «پیشنهاد متفاوت برای هر روز»)، ولی در طول یک روز
    برای مواد یکسان ثابت می‌ماند.
    """
    rng = random.Random(f"{date.today().isoformat()}|{','.join(sorted(selected))}")

    full = [r for r in RECIPES if r["needs"] <= selected]
    rng.shuffle(full)
    full.sort(key=lambda r: len(r["needs"]), reverse=True)  # sort پایدار است
    picked = [_to_out(r) for r in full[:MAX_RECIPES]]

    if len(picked) < MIN_RECIPES:
        near = [
            r for r in RECIPES
            if len(r["needs"] - selected) == 1 and r["needs"] & selected
        ]
        rng.shuffle(near)
        for r in near[: MIN_RECIPES - len(picked)]:
            missing = INGREDIENT_LABELS[next(iter(r["needs"] - selected))]
            picked.append(
                _to_out(r, note=f"💡 برای این غذا کمی «{missing}» هم لازم دارید. ")
            )
    return picked


# ------------------------------------------------------------------
# حرکات اصلاحی (خروجی HTML است چون main.js از innerHTML استفاده می‌کند)
# ------------------------------------------------------------------
EXERCISES = {
    "neck": {
        "title": "قوز پشت و گردن‌درد",
        "moves": [
            "جمع کردن چانه (Chin Tuck): ۱۰ تکرار، هر بار ۵ ثانیه نگه دارید",
            "فرشته دیواری (Wall Angel): ۲ ست ۱۰ تکراری",
            "کشش سینه در چارچوب در: ۳ بار، هر بار ۳۰ ثانیه",
            "کشش گربه-گاو: ۱۰ تکرار آهسته",
        ],
    },
    "back": {
        "title": "گودی کمر و ضعف شکم",
        "moves": [
            "کج کردن لگن به عقب (Pelvic Tilt): ۱۰ تکرار، هر بار ۵ ثانیه نگه دارید",
            "پل باسن: ۳ ست ۱۲ تکراری",
            "پلانک: ۳ بار، هر بار ۳۰ ثانیه",
            "زانو به سینه: ۳۰ ثانیه برای هر پا",
        ],
    },
    "knee": {
        "title": "زانو درد و تقویت مفاصل",
        "moves": [
            "اسکات دیواری تا زاویه راحت: ۳ ست ۱۰ تکراری",
            "بالا آوردن پا در حالت خوابیده: ۳ ست ۱۲ تکراری برای هر پا",
            "حرکت صدف (Clamshell): ۲ ست ۱۲ تکراری برای هر طرف",
            "کشش جلوی ران: ۳۰ ثانیه برای هر پا",
        ],
    },
}


def build_exercise_html(pain_type: str) -> str:
    ex = EXERCISES[pain_type]
    items = "".join(f"<li>{m}</li>" for m in ex["moves"])
    return (
        f"<b>🧘‍♂️ برنامه ۱۵ دقیقه‌ای امروز: {ex['title']}</b>"
        f'<ul class="list-disc pr-5 mt-2 space-y-1">{items}</ul>'
        '<p class="text-xs mt-2 opacity-75">اگر حین حرکت درد شدید، تیر کشیدن یا بی‌حسی داشتید، '
        "تمرین را قطع کنید و با پزشک یا فیزیوتراپیست مشورت کنید.</p>"
    )


# ------------------------------------------------------------------
# هوش مصنوعی: پشتیبانی از چند سرویس (رایگان و پولی)
# تنظیمات را در فایل .env کنار server.py بنویسید (راهنما در پایین):
#
#  رایگان با Gemini (گوگل):     AI_PROVIDER=gemini   و   GEMINI_API_KEY=...
#  رایگان با Groq:              AI_PROVIDER=groq     و   GROQ_API_KEY=...
#  رایگان و لوکال با Ollama:    AI_PROVIDER=ollama   و   AI_MODEL=llama3.1
#  پولی با Claude:              AI_PROVIDER=anthropic و ANTHROPIC_API_KEY=...
#
# اختیاری: AI_MODEL=نام-مدل  برای عوض کردن مدل پیش‌فرض
# ------------------------------------------------------------------
def _ai_config() -> Optional[dict]:
    env = os.environ.get
    p = (env("AI_PROVIDER") or "").strip().lower()
    if not p:  # تشخیص خودکار از روی کلیدهای موجود
        for name, key in (("gemini", "GEMINI_API_KEY"), ("groq", "GROQ_API_KEY"),
                          ("anthropic", "ANTHROPIC_API_KEY")):
            if env(key):
                p = name
                break
    if p == "gemini" and env("GEMINI_API_KEY"):
        # آدرس اصلی (native) Gemini؛ کلیدهای جدید AQ. فقط روی همین کار می‌کنند
        return {"kind": "gemini", "name": "Gemini", "key": env("GEMINI_API_KEY"),
                "url": "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
                "model": env("AI_MODEL", "gemini-3.8-flash")}
    if p == "groq" and env("GROQ_API_KEY"):
        return {"kind": "openai", "name": "Groq", "key": env("GROQ_API_KEY"),
                "url": "https://api.groq.com/openai/v1",
                "model": env("AI_MODEL", "llama-3.3-70b-versatile")}
    if p == "ollama":
        return {"kind": "openai", "name": "Ollama (لوکال)", "key": "ollama",
                "url": env("OLLAMA_URL", "http://localhost:11434/v1"),
                "model": env("AI_MODEL", "llama3.1")}
    if p == "anthropic" and env("ANTHROPIC_API_KEY"):
        return {"kind": "anthropic", "name": "Claude", "key": env("ANTHROPIC_API_KEY"),
                "url": "https://api.anthropic.com/v1/messages",
                "model": env("AI_MODEL", env("FITBOX_AI_MODEL", "claude-haiku-5-5"))}
    return None


def _post_json(url: str, payload: dict, headers: dict) -> dict:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json", **headers}, method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _call_llm(cfg: dict, prompt: str, image: Optional[tuple[str, str]] = None) -> str:
    """image = (mime_type, base64) برای مدل‌هایی که عکس را می‌فهمند (Gemini / Claude)."""
    if image is not None and cfg["kind"] == "openai":
        raise RuntimeError(f"{cfg['name']} عکس را پشتیبانی نمی‌کند؛ در .env مقدار AI_PROVIDER را gemini بگذارید")
    if cfg["kind"] == "anthropic":
        content = prompt
        if image is not None:
            content = [
                {"type": "image", "source": {"type": "base64", "media_type": image[0], "data": image[1]}},
                {"type": "text", "text": prompt},
            ]
        data = _post_json(cfg["url"], {
            "model": cfg["model"], "max_tokens": 2000,
            "messages": [{"role": "user", "content": content}],
        }, {"x-api-key": cfg["key"], "anthropic-version": "2023-06-01"})
        return "".join(b.get("text", "") for b in data["content"] if b.get("type") == "text")
    if cfg["kind"] == "gemini":
        parts = [{"text": prompt}]
        if image is not None:
            parts.append({"inline_data": {"mime_type": image[0], "data": image[1]}})
        data = _post_json(cfg["url"].format(model=cfg["model"]), {
            "contents": [{"parts": parts}],
            "generationConfig": {"maxOutputTokens": 4000, "temperature": 0.7},
        }, {"x-goog-api-key": cfg["key"]})
        parts = data["candidates"][0]["content"]["parts"]
        return "".join(p.get("text", "") for p in parts)
    # سرویس‌های سازگار با OpenAI (Groq / Ollama)
    data = _post_json(cfg["url"].rstrip("/") + "/chat/completions", {
        "model": cfg["model"], "max_tokens": 3000, "temperature": 0.7,
        "messages": [{"role": "user", "content": prompt}],
    }, {"Authorization": "Bearer " + cfg["key"]})
    return data["choices"][0]["message"]["content"] or ""


def ask_ai_recipe(labels: list[str]) -> tuple[Optional[RecipeOut], Optional[str]]:
    """برمی‌گرداند (رسپی, پیام_خطا). هر ماده‌ای (میوه، لبنیات، ...) پذیرفته می‌شود."""
    cfg = _ai_config()
    if cfg is None:
        return None, "هوش مصنوعی تنظیم نشده؛ فایل .env را طبق راهنما پر کنید"
    if not labels:
        return None, "ماده‌ای انتخاب نشده"

    prompt = (
        "تو یک سرآشپز و متخصص تغذیه ایرانی هستی. کاربر این مواد را در خانه دارد: "
        + "، ".join(labels)
        + ".\nاین مواد می‌توانند هر چیزی باشند (میوه، لبنیات، سبزی، گوشت، حبوبات و ...). "
        "خودت تشخیص بده هر کدام چیست و بهترین، خوشمزه‌ترین و سالم‌ترین رسپی ممکن را با آن‌ها پیشنهاد بده "
        "(بسته به مواد، می‌تواند غذای اصلی، میان‌وعده، دسر سالم یا اسموتی باشد). "
        "فقط ادویه، نمک، روغن، آب، شکر/عسل کم و مواد پایه خیلی رایج را می‌توانی اضافه فرض کنی.\n"
        "خروجی فقط یک JSON معتبر باشد، بدون هیچ متن یا بک‌تیک اضافه، با همین کلیدها:\n"
        '{"title": "نام غذا", "calories": عدد کالری یک وعده, "protein": عدد گرم پروتئین, '
        '"recipe": "دستور پخت کوتاه (حداکثر ۶ جمله) به فارسی با مقادیر مشخص"}'
    )
    try:
        text = _call_llm(cfg, prompt)
        m = re.search(r"\{.*\}", text, re.DOTALL)  # اولین { تا آخرین }
        if not m:
            return None, "پاسخ هوش مصنوعی JSON نبود"
        r = json.loads(m.group(0))
        return RecipeOut(
            title=str(r["title"]),
            calories=f"{_fa(int(float(r['calories'])))} kcal",
            protein=f"{_fa(int(float(r['protein'])))} گرم",
            recipe=str(r["recipe"]),
        ), None
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:300]
        print(f"AI ({cfg['name']}) failed:", e.code, detail)
        hint = " (سقف رایگان پر شده؛ کمی صبر کنید)" if e.code == 429 else ""
        return None, f"خطای {cfg['name']} ({e.code}){hint}: {detail}"
    except Exception as e:
        print(f"AI ({cfg['name']}) failed:", repr(e))
        return None, f"خطا در اتصال به {cfg['name']}: {e}"


_cfg = _ai_config()
if _cfg:
    print(f"✅ هوش مصنوعی فعال است: {_cfg['name']} / مدل {_cfg['model']}")
else:
    print("⚠️  هوش مصنوعی تنظیم نشده؛ فایل .env را پر کنید.")


# ------------------------------------------------------------------
# Endpointها
# ------------------------------------------------------------------
class AiRecipeRequest(BaseModel):
    ingredients: list[Ingredient] = []
    custom_ingredients: list[str] = []


@app.post("/api/ai-recipe", response_model=RecipeOut)
def ai_recipe(req: AiRecipeRequest) -> RecipeOut:
    """رسپی لحظه‌ای هوش مصنوعی؛ هر ماده‌ای (حتی خارج از بانک رسپی‌ها) قبول می‌شود."""
    custom = [c.strip()[:40] for c in req.custom_ingredients if c.strip()][:15]
    labels = [INGREDIENT_LABELS[i] for i in req.ingredients] + custom
    if not labels:
        raise HTTPException(status_code=400, detail="حداقل یک ماده غذایی لازم است")
    result, error = ask_ai_recipe(labels)
    if result is None:
        raise HTTPException(status_code=502, detail=error or "هوش مصنوعی پاسخ نداد")
    return result


# ------------------------------------------------------------------
# اسکن یخچال: عکس -> لیست مواد غذایی (با هوش مصنوعی بینا: Gemini یا Claude)
# ------------------------------------------------------------------
MAX_IMAGE_B64 = 4_000_000  # حدود ۳ مگابایت؛ فرانت‌اند عکس را قبلاً کوچک می‌کند
ALLOWED_IMAGE_TYPES = {"image/jpeg", "image/png", "image/webp"}


class ScanRequest(BaseModel):
    image_base64: str
    mime_type: str = "image/jpeg"


class ScanResponse(BaseModel):
    ingredients: list[str]


def ask_ai_scan(image_b64: str, mime: str) -> tuple[list[str], Optional[str]]:
    """برمی‌گرداند (لیست_مواد, پیام_خطا)."""
    cfg = _ai_config()
    if cfg is None:
        return [], "هوش مصنوعی تنظیم نشده؛ فایل .env را طبق راهنما پر کنید"

    prompt = (
        "این عکس از داخل یخچال یا آشپزخانه است. فقط مواد غذایی‌ای را که واضح در عکس می‌بینی "
        "فهرست کن و اسم هر کدام را به فارسی، کوتاه و ساده (یک یا دو کلمه، مثل: شیر، تخم‌مرغ، گوجه) بنویس. "
        "اگر چیزی غذایی نیست یا مطمئن نیستی، ننویس. حداکثر ۲۰ مورد و بدون تکرار.\n"
        "خروجی فقط یک آرایه JSON معتبر از رشته‌ها باشد، بدون هیچ متن یا بک‌تیک اضافه، مثل:\n"
        '["شیر", "تخم‌مرغ", "گوجه"]\n'
        "اگر ماده غذایی‌ای دیده نشد، آرایه خالی [] بده."
    )
    try:
        text = _call_llm(cfg, prompt, image=(mime, image_b64))
        m = re.search(r"\[.*\]", text, re.DOTALL)
        if not m:
            return [], "پاسخ هوش مصنوعی لیست نبود؛ دوباره امتحان کنید"
        raw = json.loads(m.group(0))
        items: list[str] = []
        for x in raw:
            name = str(x).strip()[:40]
            if name and name not in items:
                items.append(name)
        return items[:20], None
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:300]
        print(f"AI scan ({cfg['name']}) failed:", e.code, detail)
        hint = " (سقف رایگان پر شده؛ کمی صبر کنید)" if e.code == 429 else ""
        return [], f"خطای {cfg['name']} ({e.code}){hint}"
    except Exception as e:
        print(f"AI scan ({cfg['name']}) failed:", repr(e))
        return [], f"خطا در تشخیص عکس: {e}"


@app.post("/api/scan-ingredients", response_model=ScanResponse)
def scan_ingredients(req: ScanRequest) -> ScanResponse:
    """عکس یخچال را می‌گیرد و فهرست مواد غذایی قابل‌دیدن را برمی‌گرداند."""
    if req.mime_type not in ALLOWED_IMAGE_TYPES:
        raise HTTPException(status_code=400, detail="فقط عکس JPG، PNG یا WebP قبول است")
    if not req.image_base64 or len(req.image_base64) > MAX_IMAGE_B64:
        raise HTTPException(status_code=413, detail="عکس خالی است یا خیلی بزرگ است")
    items, error = ask_ai_scan(req.image_base64, req.mime_type)
    if error:
        raise HTTPException(status_code=502, detail=error)
    return ScanResponse(ingredients=items)


@app.post("/api/smart-plan", response_model=PlanResponse)
def smart_plan(req: PlanRequest) -> PlanResponse:
    selected = set(req.ingredients)
    custom = [c.strip()[:40] for c in req.custom_ingredients if c.strip()][:15]
    if not selected and not custom:
        raise HTTPException(status_code=400, detail="حداقل یک ماده غذایی لازم است")

    labels = [INGREDIENT_LABELS[i] for i in req.ingredients] + custom
    ai, ai_error = ask_ai_recipe(labels)
    return PlanResponse(
        recipes=pick_recipes(selected),
        ai_recipe=ai,
        ai_error=ai_error,
        exercise=build_exercise_html(req.pain_type),
    )


@app.get("/api/health")
def health():
    return {"status": "ok"}


# ==================================================================
# ثبت‌نام و ورود (login.html / account-dashboard.html)
# ==================================================================

# ------------------------------------------------------------------
# دیتابیس SQLite: یک فایل fitbox.db کنار server.py ساخته می‌شود
# ------------------------------------------------------------------
DB_PATH = os.environ.get("FITBOX_DB") or str(Path(__file__).with_name("fitbox.db"))
SESSION_TTL = 30 * 24 * 3600  # اعتبار ورود: ۳۰ روز
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@contextmanager
def db():
    """برای هر درخواست یک اتصال تازه باز می‌کند؛ در پایان ذخیره (commit) و می‌بندد."""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id            INTEGER PRIMARY KEY AUTOINCREMENT,
                name          TEXT    NOT NULL,
                email         TEXT    NOT NULL UNIQUE,
                password_hash TEXT    NOT NULL,
                height        REAL,
                weight        REAL,
                goal          TEXT,
                created_at    INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token      TEXT PRIMARY KEY,
                user_id    INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS orders (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code  TEXT    NOT NULL UNIQUE,
                user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                course_id   TEXT    NOT NULL,
                title       TEXT    NOT NULL,
                icon        TEXT    NOT NULL,
                price       INTEGER NOT NULL,
                created_at  INTEGER NOT NULL,
                expires_at  INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_orders_user ON orders(user_id);
            """
        )


init_db()


# ------------------------------------------------------------------
# رمز عبور: هرگز خود رمز ذخیره نمی‌شود؛ فقط «نمک + هش PBKDF2»
# ------------------------------------------------------------------
def hash_password(password: str, salt: Optional[bytes] = None) -> str:
    salt = salt or os.urandom(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return salt.hex() + "$" + digest.hex()


def verify_password(password: str, stored: str) -> bool:
    salt_hex, digest_hex = stored.split("$")
    candidate = hash_password(password, bytes.fromhex(salt_hex)).split("$")[1]
    return hmac.compare_digest(candidate, digest_hex)


# ------------------------------------------------------------------
# مدل‌ها
# ------------------------------------------------------------------
class RegisterRequest(BaseModel):
    name: str
    email: str
    password: str


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdate(BaseModel):
    name: Optional[str] = None
    height: Optional[float] = None
    weight: Optional[float] = None
    goal: Optional[str] = None


class AuthOut(BaseModel):
    token: str
    name: str
    email: str


class ProfileOut(BaseModel):
    name: str
    email: str
    height: Optional[float] = None
    weight: Optional[float] = None
    goal: Optional[str] = None


def _create_session(conn, user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token, user_id, created_at) VALUES (?, ?, ?)",
        (token, user_id, int(time.time())),
    )
    return token


def current_user(authorization: Optional[str] = Header(default=None)) -> dict:
    """
    کاربر واردشده را از هدر «Authorization: Bearer <token>» پیدا می‌کند.
    اگر توکن نبود، اشتباه بود یا منقضی شده بود، خطای ۴۰۱ می‌دهد.
    """
    token = ""
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()

    if token:
        with db() as conn:
            row = conn.execute(
                """
                SELECT u.*, s.created_at AS session_created
                FROM sessions s JOIN users u ON u.id = s.user_id
                WHERE s.token = ?
                """,
                (token,),
            ).fetchone()
            if row is not None and time.time() - row["session_created"] <= SESSION_TTL:
                user = dict(row)
                user["token"] = token
                return user
            if row is not None:  # منقضی شده
                conn.execute("DELETE FROM sessions WHERE token = ?", (token,))

    raise HTTPException(status_code=401, detail="لطفاً وارد حساب کاربری خود شوید")


def _profile(user: dict) -> ProfileOut:
    return ProfileOut(
        name=user["name"],
        email=user["email"],
        height=user["height"],
        weight=user["weight"],
        goal=user["goal"],
    )


# ------------------------------------------------------------------
# Endpointها
# ------------------------------------------------------------------
@app.post("/api/register", response_model=AuthOut, status_code=201)
def register(req: RegisterRequest) -> AuthOut:
    name = req.name.strip()
    email = req.email.strip().lower()

    if not name:
        raise HTTPException(status_code=400, detail="نام و نام خانوادگی را وارد کنید")
    if not EMAIL_RE.match(email):
        raise HTTPException(status_code=400, detail="آدرس ایمیل معتبر نیست")
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="رمز عبور باید حداقل ۶ کاراکتر باشد")

    with db() as conn:
        try:
            cur = conn.execute(
                "INSERT INTO users (name, email, password_hash, created_at) VALUES (?, ?, ?, ?)",
                (name, email, hash_password(req.password), int(time.time())),
            )
        except sqlite3.IntegrityError:  # ایمیل تکراری (ستون email یکتاست)
            raise HTTPException(
                status_code=409,
                detail="با این ایمیل قبلاً ثبت‌نام شده است؛ وارد حساب خود شوید",
            )
        token = _create_session(conn, cur.lastrowid)

    return AuthOut(token=token, name=name, email=email)


@app.post("/api/login", response_model=AuthOut)
def login(req: LoginRequest) -> AuthOut:
    email = req.email.strip().lower()

    with db() as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()
        # عمداً یک پیام برای هر دو حالت (ایمیل ناموجود / رمز غلط) می‌دهیم تا کسی
        # نتواند با امتحان کردن، بفهمد کدام ایمیل‌ها در سایت ثبت‌نام کرده‌اند.
        if user is None or not verify_password(req.password, user["password_hash"]):
            raise HTTPException(
                status_code=401,
                detail="اکانتی با این مشخصات پیدا نشد؛ ایمیل یا رمز عبور اشتباه است. "
                "اگر ثبت‌نام نکرده‌اید ابتدا اکانت بسازید.",
            )
        token = _create_session(conn, user["id"])

    return AuthOut(token=token, name=user["name"], email=user["email"])


@app.get("/api/me", response_model=ProfileOut)
def me(user: dict = Depends(current_user)) -> ProfileOut:
    return _profile(user)


@app.put("/api/profile", response_model=ProfileOut)
def update_profile(req: ProfileUpdate, user: dict = Depends(current_user)) -> ProfileOut:
    name = (req.name or "").strip() or user["name"]
    if req.height is not None and not 50 <= req.height <= 250:
        raise HTTPException(status_code=400, detail="قد باید بین ۵۰ تا ۲۵۰ سانتی‌متر باشد")
    if req.weight is not None and not 20 <= req.weight <= 400:
        raise HTTPException(status_code=400, detail="وزن باید بین ۲۰ تا ۴۰۰ کیلوگرم باشد")
    goal = (req.goal or "").strip()[:100] or None

    with db() as conn:
        conn.execute(
            "UPDATE users SET name = ?, height = ?, weight = ?, goal = ? WHERE id = ?",
            (name, req.height, req.weight, goal, user["id"]),
        )

    user.update(name=name, height=req.height, weight=req.weight, goal=goal)
    return _profile(user)


@app.post("/api/logout")
def logout(user: dict = Depends(current_user)):
    with db() as conn:
        conn.execute("DELETE FROM sessions WHERE token = ?", (user["token"],))
    return {"ok": True}


# ==================================================================
# دوره‌های پولی: کاتالوگ، سفارش‌ها، پرداخت و محتوای ویژه مشترکین
# ==================================================================
# قیمت و مدت اشتراک فقط از همین‌جا خوانده می‌شود؛ سبد خرید مرورگر هر قیمتی بفرستد نادیده گرفته می‌شود.
COURSE_CATALOG = {
    "diet-pack": {"title": "اشتراک ۳۰ روزه رژیم هوشمند", "icon": "🥗", "price": 59000, "days": 30},
    "combo-pack": {"title": "دوره جامع رژیم + حرکات اصلاحی", "icon": "🔥", "price": 99000, "days": 30},
}

# test = پرداخت آزمایشی: سفارش بدون درگاه ثبت می‌شود (فقط برای توسعه).
# موقع انتشار واقعی، درگاه پرداخت را وصل کن و در .env بنویس PAYMENT_MODE=live
PAYMENT_MODE = (os.environ.get("PAYMENT_MODE") or "test").lower()


class CheckoutRequest(BaseModel):
    course_ids: list[str]


class OrderOut(BaseModel):
    order_code: str
    course_id: str
    title: str
    icon: str
    price: int
    created_at: int
    expires_at: int
    active: bool


class OrdersOut(BaseModel):
    orders: list[OrderOut]
    has_active: bool


class CheckoutOut(BaseModel):
    orders: list[OrderOut]
    skipped: list[str]  # دوره‌هایی که اشتراک فعالشان را قبلاً داشت و دوباره حساب نشد


def _order_out(row, now: int) -> OrderOut:
    return OrderOut(
        order_code=row["order_code"], course_id=row["course_id"], title=row["title"],
        icon=row["icon"], price=row["price"], created_at=row["created_at"],
        expires_at=row["expires_at"], active=row["expires_at"] > now,
    )


def _user_orders(conn, user_id: int) -> list[OrderOut]:
    now = int(time.time())
    rows = conn.execute(
        "SELECT * FROM orders WHERE user_id = ? ORDER BY created_at DESC, id DESC", (user_id,)
    ).fetchall()
    return [_order_out(r, now) for r in rows]


def _new_order_code(conn) -> str:
    for _ in range(20):
        code = "FB-" + str(100000 + secrets.randbelow(900000))
        if conn.execute("SELECT 1 FROM orders WHERE order_code = ?", (code,)).fetchone() is None:
            return code
    raise HTTPException(status_code=500, detail="ساخت شماره فاکتور ناموفق بود؛ دوباره تلاش کنید")


@app.get("/api/orders", response_model=OrdersOut)
def my_orders(user: dict = Depends(current_user)) -> OrdersOut:
    with db() as conn:
        orders = _user_orders(conn, user["id"])
    return OrdersOut(orders=orders, has_active=any(o.active for o in orders))


@app.post("/api/checkout", response_model=CheckoutOut)
def checkout(req: CheckoutRequest, user: dict = Depends(current_user)) -> CheckoutOut:
    """سبد خرید را برای کاربر واردشده به سفارش تبدیل می‌کند (فعلاً پرداخت آزمایشی)."""
    if PAYMENT_MODE != "test":
        raise HTTPException(status_code=501, detail="درگاه پرداخت هنوز متصل نشده است")

    ids = list(dict.fromkeys(req.course_ids))  # حذف تکراری‌ها با حفظ ترتیب
    if not ids:
        raise HTTPException(status_code=400, detail="سبد خرید خالی است")
    if any(i not in COURSE_CATALOG for i in ids):
        raise HTTPException(status_code=400, detail="دوره نامعتبری در سبد خرید وجود دارد")

    now = int(time.time())
    created: list[str] = []
    skipped: list[str] = []
    with db() as conn:
        # قفل نوشتن SQLite مانع ثبت هم‌زمان دو سفارش تکراری برای یک کاربر می‌شود.
        conn.execute("BEGIN IMMEDIATE")
        for cid in ids:
            if cid == "combo-pack":
                # دوره Pro فقط یک‌بار در کل عمر حساب قابل خرید است؛ حتی پس از انقضا.
                already = conn.execute(
                    "SELECT 1 FROM orders WHERE user_id = ? AND course_id = ? LIMIT 1",
                    (user["id"], cid),
                ).fetchone()
            else:
                # سایر اشتراک‌ها طبق رفتار قبلی پس از انقضا قابل خرید مجدد هستند.
                already = conn.execute(
                    "SELECT 1 FROM orders WHERE user_id = ? AND course_id = ? AND expires_at > ?",
                    (user["id"], cid, now),
                ).fetchone()
            if already:
                skipped.append(cid)
                continue
            item = COURSE_CATALOG[cid]
            code = _new_order_code(conn)
            conn.execute(
                "INSERT INTO orders (order_code, user_id, course_id, title, icon, price, created_at, expires_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (code, user["id"], cid, item["title"], item["icon"], item["price"],
                 now, now + item["days"] * 86400),
            )
            created.append(code)
        orders = [o for o in _user_orders(conn, user["id"]) if o.order_code in created]
    return CheckoutOut(orders=orders, skipped=skipped)


# برنامه هفتگی غذایی و اصلاحی: فقط برای دارندگان اشتراک فعال از سرور داده می‌شود
WEEKLY_PLAN = [
    {
        "day": "شنبه",
        "breakfast": "املت پروتئینی قارچ و اسفناج + ۱ کف دست نان سنگک",
        "lunch": "چلو جوجه تابه‌ای رژیمی با ۶ قاشق برنج و لیموترش",
        "dinner": "سالاد سینه مرغ گریل شده با ماست یونانی",
        "exercise": "۱۵ دقیقه حرکات اصلاحی رفع قوز پشت (فرشته دیواری + کشش گربه-گاو)"
    },
    {
        "day": "یکشنبه",
        "breakfast": "پنیر کم‌چرب و گردو + خیار و گوجه + نان سبوس‌دار",
        "lunch": "خوراک مرغ و سیب‌زمینی تنوری با سبزیجات معطر",
        "dinner": "کوکو سیب‌زمینی رژیمی (پخته شده در تابه رژیمی بدون روغن)",
        "exercise": "۱۵ دقیقه تمرینات تقویت عضلات مرکزی و اصلاح گودی کمر (پل باسن)"
    },
    {
        "day": "دوشنبه",
        "breakfast": "۲ عدد تخم‌مرغ آبپز + گوجه و فلفل دلمه‌ای",
        "lunch": "عدس‌پلو رژیمی (۵ قاشق برنج + ۱ پیاله عدس پخته) با ماست",
        "dinner": "سوپ جو و سبزیجات خانگی + ۱۰۰ گرم سینه مرغ",
        "exercise": "۱۰ دقیقه حرکات کششی گردن ویژه پشت‌میزنشین‌ها (Chin Tucks)"
    },
    {
        "day": "سه‌شنبه",
        "breakfast": "املت گوجه ایرانی کم‌روغن + نان سنگک",
        "lunch": "تهچین قالبی مرغ و ماست کم‌چرب در تابه دوطرفه",
        "dinner": "بشقاب سبزیجات بخارپز با قارچ گریل و پنیر لبنه",
        "exercise": "۱۵ دقیقه حرکات ترکیبی اصلاح ستون فقرات و کشش کودک (Child Pose)"
    },
    {
        "day": "چهارشنبه",
        "breakfast": "تخم‌مرغ نیمرو در تابه نچسب + پنیر و گردو",
        "lunch": "پلو مرغ زعفرانی رژیمی با کاهو و خیار تازه",
        "dinner": "خوراک لوبیا چیتی و قارچ با آبلیمو و گلپر",
        "exercise": "۱۵ دقیقه تمرینات تقویتی مفاصل زانو و عضله چهارسر ران"
    },
    {
        "day": "پنجشنبه",
        "breakfast": "عدسی مقوی خانگی با ۱ قاشق روغن زیتون و لیموترش",
        "lunch": "خوراک سینه مرغ گریل شده با سیب‌زمینی تنوری",
        "dinner": "املت قارچ و پنیر کم‌چرب + سالاد فصل",
        "exercise": "۲۰ دقیقه پیاده‌روی ملایم + ۵ حرکت کششی کامل بدن"
    },
    {
        "day": "جمعه",
        "breakfast": "صبحانه آزاد رژیمی (پنیر، گردو، تخم‌مرغ آبپز و چای سبز)",
        "lunch": "وعده آزاد کنترل‌شده (چلوکباب یا جوجه کباب خانگی کم‌روغن)",
        "dinner": "ماست و خیار مجلسی با گردو، کشمش و نعناع خشک",
        "exercise": "روز استراحت فعال (۱۰ دقیقه کشش‌های ریلکسیشن شبانه)"
    }
]


@app.get("/api/weekly-plan")
def weekly_plan(user: dict = Depends(current_user)):
    with db() as conn:
        active = conn.execute(
            "SELECT 1 FROM orders WHERE user_id = ? AND expires_at > ? LIMIT 1",
            (user["id"], int(time.time())),
        ).fetchone()
    if active is None:
        raise HTTPException(status_code=403, detail="برنامه هفتگی ویژه دارندگان اشتراک فعال است")
    return {"plans": WEEKLY_PLAN}


# ------------------------------------------------------------------
# صفحه دوره پولی (courses/pro/pro.html)
# محتوا فقط از همین‌جا و فقط برای اشتراک فعال داده می‌شود:
#   diet-pack  -> برنامه‌های غذایی
#   combo-pack -> برنامه‌های غذایی + حرکات پیشرفته
# ------------------------------------------------------------------
@app.get("/api/paid-course")
def paid_course(user: dict = Depends(current_user)):
    now = int(time.time())
    with db() as conn:
        rows = conn.execute(
            "SELECT course_id, title, icon, created_at, expires_at FROM orders"
            " WHERE user_id = ? AND expires_at > ? ORDER BY expires_at DESC",
            (user["id"], now),
        ).fetchall()
    if not rows:
        raise HTTPException(status_code=403, detail="این صفحه ویژه دارندگان اشتراک فعال است")

    has_diet = any(PAID_ACCESS.get(r["course_id"], {}).get("diet") for r in rows)
    has_exercise = any(PAID_ACCESS.get(r["course_id"], {}).get("exercise") for r in rows)
    return {
        "name": user["name"],
        "now": now,
        "subscriptions": [
            {"course_id": r["course_id"], "title": r["title"], "icon": r["icon"],
             "created_at": r["created_at"], "expires_at": r["expires_at"]}
            for r in rows
        ],
        "has_diet": has_diet,
        "has_exercise": has_exercise,
        "diet_programs": DIET_PROGRAMS if has_diet else [],
        "exercise_programs": EXERCISE_PROGRAMS if has_exercise else [],
    }


# ------------------------------------------------------------------
# سرو کردن خود سایت (برای وب‌اپ / PWA)
# Service Worker و دوربین فقط روی http://127.0.0.1:8000 (یا https) کار می‌کنند،
# نه وقتی فایل را با دوبار کلیک (file://) باز می‌کنی.
#
# امنیت: فقط فایل‌های عمومی سایت سرو می‌شوند. server.py، .env و fitbox.db
# هرگز از بیرون قابل دانلود نیستند.
# این بخش باید آخر فایل بماند (بعد از همه مسیرهای /api).
# ------------------------------------------------------------------
SITE_DIR = Path(__file__).parent
PUBLIC_FILES = {
    "main.html": "text/html",
    "main.css": "text/css",
    "main.js": "text/javascript",
    "offline.html": "text/html",
    "sw.js": "text/javascript",
    "manifest.webmanifest": "application/manifest+json",
}


@app.get("/", include_in_schema=False)
def site_home():
    return FileResponse(SITE_DIR / "main.html", media_type="text/html",
                        headers={"Cache-Control": "no-cache"})


@app.get("/{name}", include_in_schema=False)
def site_file(name: str):
    media_type = PUBLIC_FILES.get(name)
    if media_type is None or not (SITE_DIR / name).is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(SITE_DIR / name, media_type=media_type,
                        headers={"Cache-Control": "no-cache"})


for _folder in ("login", "accdashboard", "courses", "icons"):
    if (SITE_DIR / _folder).is_dir():
        app.mount("/" + _folder, StaticFiles(directory=SITE_DIR / _folder), name=_folder)
      allow_origins=["https://sttest1.github.io"],
