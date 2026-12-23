import os
import sys
import subprocess
import requests
from faster_whisper import WhisperModel

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}"


def send_message(text: str):
    requests.post(
        f"{API}/sendMessage",
        json={"chat_id": ALLOWED_CHAT_ID, "text": text},
        timeout=30,
    )


def get_latest_video():
    r = requests.get(f"{API}/getUpdates", params={"timeout": 10}, timeout=30)
    r.raise_for_status()
    updates = r.json().get("result", [])
    for upd in reversed(updates):
        msg = upd.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id != ALLOWED_CHAT_ID:
            continue
        video = msg.get("video")
        if not video:
            doc = msg.get("document") or {}
            if (doc.get("mime_type") or "").startswith("video/"):
                video = doc
        if video:
            return video["file_id"], msg.get("caption") or ""
    return None, ""


def download_file(file_id: str, out_path: str):
    r = requests.get(f"{API}/getFile", params={"file_id": file_id}, timeout=30)
    r.raise_for_status()
    file_path = r.json()["result"]["file_path"]
    dl_url = f"https://api.telegram.org/file/bot{TOKEN}/{file_path}"
    with requests.get(dl_url, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with open(out_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)


def fmt_ass_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def generate_arabic_ass(video_path: str, ass_path: str):
    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(video_path, language="ar", vad_filter=True)

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Reels,Noto Sans Arabic,68,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,80,80,280,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines = [header]
    transcript_parts = []
    for seg in segments:
        txt = seg.text.strip().replace("\n", " ")
        if not txt:
            continue
        transcript_parts.append(txt)
        start = fmt_ass_time(seg.start)
        end = fmt_ass_time(seg.end)
        lines.append(f"Dialogue: 0,{start},{end},Reels,,0,0,0,,\u200f{txt}")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return len(lines) > 1, " ".join(transcript_parts)


def generate_smart_caption(transcript: str, user_note: str) -> str:
    topic = user_note.strip() or "الفيديو"
    fallback = (
        f"✅ الريلز جاهز (9:16 + تلوين سينمائي + صوت محسّن + كابشن عربي)\n\n"
        f"🎯 3 أفكار Hook لأول 3 ثواني:\n"
        f"1) لو لسه بتعمل {topic} بالطريقة العادية، استنى شوف دي!\n"
        f"2) غلطة واحدة في {topic} بتضيع النتيجة كلها...\n"
        f"3) ده السر اللي فرق معايا جداً في {topic} 👇\n\n"
        f"📝 هاشتاجز:\n#ريلز #محتوى #اكسبلور #نصائح #reels #viral #egypt"
    )
    if not GEMINI_API_KEY or not transcript.strip():
        return fallback

    prompt = (
        "أنت خبير تسويق ومحتوى ريلز مصري. ده النص المفرغ من فيديو ريلز:\n"
        f"\"{transcript[:3000]}\"\n"
        f"ملاحظة إضافية من صاحب الفيديو: {topic}\n\n"
        "اكتب رد قصير ومنظم وجاهز للنسخ (أقل من 900 حرف) باللهجة المصرية يحتوي على:\n"
        "1) 3 أفكار Hook قوية جداً لأول 3 ثواني مبنية على كلام الفيديو نفسه.\n"
        "2) كابشن قصير جذاب للنشر.\n"
        "3) 8 هاشتاجز مناسبة (عربي وإنجليزي)."
    )
    try:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
        )
        r = requests.post(
            url,
            json={"contents": [{"parts": [{"text": prompt}]}]},
            timeout=30,
        )
        r.raise_for_status()
        ai_text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        return f"✅ الريلز جاهز!\n\n{ai_text}"[:1000]
    except Exception:
        return fallback


def process_reel(inp: str, out: str):
    trimmed = "trimmed.mp4"
    try:
        subprocess.run(
            ["auto-editor", inp, "--margin", "0.15sec", "-o", trimmed],
            check=True,
        )
        src = trimmed if os.path.exists(trimmed) else inp
    except Exception:
        src = inp

    has_subs = False
    transcript = ""
    try:
        has_subs, transcript = generate_arabic_ass(src, "subs.ass")
    except Exception as e:
        print(f"Subtitle generation skipped: {e}")

    vf_parts = [
        "scale=1080:1920:force_original_aspect_ratio=increase",
        "crop=1080:1920",
        "eq=contrast=1.08:brightness=0.02:saturation=1.18",
        "colorbalance=rs=0.03:gs=0.0:bs=-0.02",
        "unsharp=5:5:0.4",
    ]
    if has_subs and os.path.exists("subs.ass"):
        vf_parts.append("ass=subs.ass")
    vf = ",".join(vf_parts)

    af = (
        "highpass=f=80,"
        "afftdn=nf=-25,"
        "acompressor=threshold=-18dB:ratio=3:attack=5:release=50,"
        "loudnorm=I=-14:TP=-1.5:LRA=11"
    )

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", src,
            "-vf", vf,
            "-af", af,
            "-c:v", "libx264", "-preset", "fast", "-crf", "21",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-movflags", "+faststart",
            out,
        ],
        check=True,
    )
    return transcript


def send_video(path: str, caption: str):
    with open(path, "rb") as f:
        r = requests.post(
            f"{API}/sendVideo",
            data={
                "chat_id": ALLOWED_CHAT_ID,
                "caption": caption,
                "supports_streaming": "true",
            },
            files={"video": f},
            timeout=180,
        )
        r.raise_for_status()


def main():
    file_id, user_note = get_latest_video()
    if not file_id:
        send_message("ما لقيتش فيديو جديد في الشات. ابعت فيديو أقل من 20MB وشغّل الـ Workflow تاني.")
        sys.exit(0)

    send_message("استلمت الفيديو، جاري المونتاج والكابشن العربي وكتابة الهوكات بالذكاء الاصطناعي...")
    download_file(file_id, "input.mp4")
    transcript = process_reel("input.mp4", "reel_ready.mp4")
    caption = generate_smart_caption(transcript, user_note)
    send_video("reel_ready.mp4", caption)


if __name__ == "__main__":
    main()
