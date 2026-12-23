import os
import xml.etree.ElementTree as ET
import requests

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}"

GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
]

FEEDS = [
    ("Social Media Today", "https://www.socialmediatoday.com/feeds/news/"),
    ("YouTube Official Blog", "https://blog.youtube/rss/"),
    ("Buffer Social Blog", "https://buffer.com/resources/rss/"),
]

KEYWORDS = (
    "algorithm", "reels", "shorts", "tiktok", "instagram",
    "reach", "retention", "video", "hook", "creator",
)


def call_gemini(prompt: str) -> str:
    for model_name in GEMINI_MODELS:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        try:
            r = requests.post(
                url,
                json={"contents": [{"parts": [{"text": prompt}]}]},
                timeout=45,
            )
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception as e:
            print(f"Gemini model {model_name} failed: {e}")
    return ""


def fetch_items(name: str, url: str, limit: int = 4):
    found = []
    try:
        r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        r.raise_for_status()
        root = ET.fromstring(r.content)
        for item in root.findall(".//item"):
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            if not title or not link:
                continue
            low = title.lower()
            if any(k in low for k in KEYWORDS):
                found.append(f"• {title} ({name})\n  {link}")
            if len(found) >= limit:
                break
    except Exception:
        pass
    return found


def send_message(text: str):
    requests.post(
        f"{API}/sendMessage",
        json={
            "chat_id": ALLOWED_CHAT_ID,
            "text": text,
            "disable_web_page_preview": True,
        },
        timeout=30,
    ).raise_for_status()


def main():
    all_items = []
    for name, url in FEEDS:
        all_items.extend(fetch_items(name, url))

    if not all_items:
        send_message("ملخص الخوارزميات الأسبوعي: ما لقيتش مقالات جديدة الأسبوع ده.")
        return

    raw_report = "\n".join(all_items)
    summary = ""
    if GEMINI_API_KEY:
        prompt = (
            "أنت خبير نمو قنوات ريلز وتيك توك ويوتيوب شورتس مصري. دي أحدث مقالات الأسبوع:\n"
            f"{raw_report[:4000]}\n\n"
            "لخصلي بالعربي المصري البسيط والمختصر:\n"
            "1) أهم 3 تغييرات أو ترندات الأسبوع ده في سطر لكل واحدة.\n"
            "2) 3 خطوات عملية أطبقها فوراً في فيديوهات الريلز الجاية."
        )
        summary = call_gemini(prompt)

    if summary:
        msg = f"📈 ملخص الخوارزميات الأسبوعي:\n\n{summary}\n\n🔗 أبرز المصادر:\n" + "\n".join(all_items[:5])
    else:
        msg = "📈 آخر تحديثات خوارزميات الريلز:\n\n" + raw_report

    send_message(msg[:4000])


if __name__ == "__main__":
    main()
