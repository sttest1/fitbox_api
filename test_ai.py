# اجرا:  python test_ai.py
# این اسکریپت چک می‌کند: ۱) اینترنت تا گوگل ۲) مدل‌های قابل استفاده ۳) سرعت پاسخ
import json, os, sys, time, urllib.request, urllib.error
from pathlib import Path

env_file = Path(__file__).with_name(".env")
if env_file.exists():
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))

key = os.environ.get("GEMINI_API_KEY")
if not key:
    sys.exit("GEMINI_API_KEY در .env پیدا نشد")

BASE = "https://generativelanguage.googleapis.com/v1beta"


def call(url, payload=None, timeout=30):
    data = json.dumps(payload).encode() if payload else None
    req = urllib.request.Request(url, data=data, headers={
        "content-type": "application/json", "x-goog-api-key": key})
    t = time.time()
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode()), time.time() - t


print("۱) در حال اتصال به گوگل و گرفتن لیست مدل‌ها ...")
try:
    data, sec = call(BASE + "/models?pageSize=200")
except urllib.error.HTTPError as e:
    sys.exit(f"خطای {e.code}: {e.read().decode()[:300]}")
except Exception as e:
    sys.exit(f"اتصال به گوگل ناموفق یا خیلی کند بود: {e}\n=> مشکل از اینترنت/شبکه است، نه کد.")
print(f"   اتصال OK ({sec:.1f} ثانیه)")

names = [m["name"].split("/")[-1] for m in data.get("models", [])
         if "generateContent" in m.get("supportedGenerationMethods", [])]
flash = [n for n in names if "flash" in n]
print("   مدل‌های flash قابل استفاده:", ", ".join(flash) or "(هیچ)")

for model in (os.environ.get("AI_MODEL") or "gemini-3.8-flash", *flash[:4]):
    print(f"\n۲) تست سرعت مدل {model} ...")
    try:
        d, sec = call(f"{BASE}/models/{model}:generateContent", {
            "contents": [{"parts": [{"text": "یک جمله کوتاه فارسی بگو: سلام"}]}],
            "generationConfig": {"maxOutputTokens": 200}}, timeout=60)
        txt = "".join(p.get("text", "") for p in d["candidates"][0]["content"]["parts"])
        print(f"   پاسخ در {sec:.1f} ثانیه: {txt.strip()[:80]}")
    except urllib.error.HTTPError as e:
        print(f"   خطای {e.code}: {e.read().decode()[:200]}")
    except Exception as e:
        print(f"   ناموفق: {e}")
