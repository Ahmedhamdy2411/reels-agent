
import os
import xml.etree.ElementTree as ET
import requests

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])
API = f"https://api.telegram.org/bot{TOKEN}"

FEEDS = [
    ("Social Media Today", "https://www.socialmediatoday.com/feeds/news/"),
    ("YouTube Official Blog", "https://blog.youtube/rss/"),
    ("Buffer Social Blog", "https://buffer.com/resources/rss/"),
]

KEYWORDS = (
    "algorithm", "reels", "shorts", "tiktok", "instagram",
    "reach", "retention", "video", "hook", "creator",
)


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
                found.append(f"• {title}\n  {link}")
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
    sections = []
    for name, url in FEEDS:
        items = fetch_items(name, url)
        if items:
            sections.append(f"📌 {name}\n" + "\n".join(items))

    if not sections:
        msg = "ملخص الخوارزميات الأسبوعي: ما لقيتش مقالات جديدة مطابقة الأسبوع ده."
    else:
        msg = "📈 آخر تحديثات خوارزميات الريلز والفيديو القصير:\n\n" + "\n\n".join(sections)

    send_message(msg[:4000])


if __name__ == "__main__":
    main()
