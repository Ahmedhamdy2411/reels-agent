import os
import re
import csv
import sys
import json
import base64
import datetime
import subprocess
import requests
from faster_whisper import WhisperModel

TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
ALLOWED_CHAT_ID = int(os.environ["ALLOWED_CHAT_ID"])
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY", "").strip()
API = f"https://api.telegram.org/bot{TOKEN}"
STATS_FILE = "performance.csv"

GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.1-flash-lite",
]


def call_gemini(parts: list, timeout: int = 90) -> str:
    last_err = None
    for model_name in GEMINI_MODELS:
        url = (
            "https://generativelanguage.googleapis.com/v1beta/models/"
            f"{model_name}:generateContent?key={GEMINI_API_KEY}"
        )
        try:
            r = requests.post(
                url,
                json={"contents": [{"parts": parts}]},
                timeout=timeout,
            )
            r.raise_for_status()
            return r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception as e:
            print(f"Gemini model {model_name} failed: {e}")
            last_err = e
    raise last_err


def send_message(text: str):
    requests.post(
        f"{API}/sendMessage",
        json={"chat_id": ALLOWED_CHAT_ID, "text": text[:4000]},
        timeout=30,
    )


def extract_drive_url(text: str):
    m = re.search(r"https?://drive\.google\.com/\S+", text or "")
    return m.group(0) if m else None


def get_latest_source():
    r = requests.get(f"{API}/getUpdates", params={"timeout": 10}, timeout=30)
    r.raise_for_status()
    updates = r.json().get("result", [])
    for upd in reversed(updates):
        msg = upd.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id != ALLOWED_CHAT_ID:
            continue

        text = (msg.get("text") or "").strip()
        if text.startswith("/log"):
            return {"type": "log", "value": text, "note": ""}
        if text.startswith("/stats"):
            return {"type": "stats", "value": text, "note": ""}

        drive_url = extract_drive_url(text)
        if drive_url:
            note = text.replace(drive_url, "").strip()
            return {"type": "drive", "value": drive_url, "note": note}

        video = msg.get("video")
        if not video:
            doc = msg.get("document") or {}
            if (doc.get("mime_type") or "").startswith("video/"):
                video = doc
        if video:
            return {
                "type": "telegram",
                "value": video["file_id"],
                "note": (msg.get("caption") or "").strip(),
            }
    return None


def handle_log_command(text: str):
    # الشكل: /log 15000 35s ملاحظة أو نوع الهوك
    parts = text.split(maxsplit=3)
    if len(parts) < 3:
        send_message("اكتب الأمر بالشكل ده:\n/log 15000 35s موضوع الفيديو")
        return
    views, duration = parts[1], parts[2]
    note = parts[3] if len(parts) > 3 else ""
    exists = os.path.exists(STATS_FILE)
    with open(STATS_FILE, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if not exists:
            w.writerow(["date", "views", "duration", "note"])
        w.writerow([datetime.date.today().isoformat(), views, duration, note])
    send_message(f"✅ اتسجّل في ذاكرة الأداء:\nمشاهدات: {views} | مدة: {duration}\n{note}")


def handle_stats_command():
    if not os.path.exists(STATS_FILE):
        send_message("لسه مفيش بيانات مسجلة. سجّل أول فيديو بأمر:\n/log 15000 35s موضوع الفيديو")
        return
    with open(STATS_FILE, "r", encoding="utf-8") as f:
        content = f.read().strip()
    if not GEMINI_API_KEY:
        send_message(f"📊 بيانات أدائك:\n\n{content}")
        return
    prompt = (
        "أنت محلل نمو قنوات ريلز مصري. دي بيانات أداء فيديوهاتي:\n"
        f"{content[:3000]}\n\n"
        "اديني تحليل مختصر جداً في 4 نقط بالمصري: إيه اللي نجح، أنسب مدة، وإيه الخطوة الجاية."
    )
    try:
        analysis = call_gemini([{"text": prompt}], timeout=30)
        send_message(f"📊 تحليل ذاكرة أدائك:\n\n{analysis}")
    except Exception:
        send_message(f"📊 بيانات أدائك:\n\n{content}")


def download_telegram_file(file_id: str, out_path: str):
    r = requests.get(f"{API}/getFile", params={"file_id": file_id}, timeout=30)
    r.raise_for_status()
    file_path = r.json()["result"]["file_path"]
    dl_url = f"https://api.telegram.org/file/bot{TOKEN}/{file_path}"
    with requests.get(dl_url, stream=True, timeout=180) as resp:
        resp.raise_for_status()
        with open(out_path, "wb") as f:
            for chunk in resp.iter_content(chunk_size=8192):
                f.write(chunk)


def download_drive_file(url: str, out_path: str):
    subprocess.run(["gdown", url, "-O", out_path], check=True)


def get_duration(path: str) -> float:
    out = subprocess.check_output(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1",
            path,
        ],
        text=True,
    ).strip()
    return max(float(out), 1.0)


def fmt_ass_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def generate_arabic_ass(video_path: str, ass_path: str):
    # BorderStyle=3 يضيف خلفية سوداء شفافة ناعمة + MarginV=380 فوق أزرار إنستجرام وتيك توك
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Reels,Noto Sans Arabic,66,&H0000D7FF,&H00FFFFFF,&H80000000,&H99000000,-1,0,0,0,100,100,0,0,3,14,0,2,70,70,380,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    if GEMINI_API_KEY:
        try:
            audio_path = "temp_audio.mp3"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", video_path,
                    "-vn", "-ac", "1", "-ar", "16000", "-b:a", "32k",
                    audio_path,
                ],
                check=True,
            )
            with open(audio_path, "rb") as af:
                audio_b64 = base64.b64encode(af.read()).decode("utf-8")

            prompt = (
                "فرّغ كل كلمة عربية مسموعة في الصوت ده بدقة تامة "
                "(لو تلاوة قرآن أو كلام هادي اكتبه كامل وصحيح). "
                "قسّم الكلام لجمل قصيرة (من 3 إلى 6 كلمات في كل جملة) "
                "ورجّع النتيجة كـ JSON array فقط بهذا الشكل بدون أي شرح أو علامات كود:\n"
                '[{"start": 0.0, "end": 2.5, "text": "النص القصير"}]'
            )
            raw = call_gemini(
                [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "audio/mpeg", "data": audio_b64}},
                ],
                timeout=90,
            )
            m = re.search(r"\[.*\]", raw, re.S)
            if m:
                items = json.loads(m.group(0))
                ass_lines = []
                segments_out = []
                for idx, item in enumerate(items):
                    txt = str(item.get("text", "")).strip().replace("\n", " ")
                    txt = re.sub(r"\d{1,2}:\d{2}(?:[.,]\d+)?", "", txt)
                    txt = txt.replace("-->", "").strip()
                    if not txt:
                        continue
                    start = float(item.get("start", 0.0))
                    end = float(item.get("end", start + 2.0))
                    if end <= start:
                        end = start + 2.0
                    # تبادل اللون بين الذهبي والأبيض للفت الانتباه
                    color_tag = r"{\c&H00FFFFFF&}" if idx % 2 == 1 else r"{\c&H0000D7FF&}"
                    segments_out.append({"start": start, "end": end, "text": txt})
                    ass_lines.append(
                        f"Dialogue: 0,{fmt_ass_time(start)},{fmt_ass_time(end)},Reels,,0,0,0,,{color_tag}\u200f{txt}"
                    )
                if ass_lines:
                    with open(ass_path, "w", encoding="utf-8") as f:
                        f.write("\n".join([header] + ass_lines))
                    return True, segments_out
        except Exception as e:
            print(f"Gemini audio fallback to Whisper: {e}")

    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(video_path, language="ar", vad_filter=True)
    lines = [header]
    segments_out = []
    for idx, seg in enumerate(segments):
        txt = seg.text.strip().replace("\n", " ")
        if not txt:
            continue
        color_tag = r"{\c&H00FFFFFF&}" if idx % 2 == 1 else r"{\c&H0000D7FF&}"
        segments_out.append({"start": seg.start, "end": seg.end, "text": txt})
        lines.append(
            f"Dialogue: 0,{fmt_ass_time(seg.start)},{fmt_ass_time(seg.end)},Reels,,0,0,0,,{color_tag}\u200f{txt}"
        )

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return len(lines) > 1, segments_out


def pick_highlight_clip(video_path: str, segments: list, out_path: str):
    duration = get_duration(video_path)
    if duration <= 65 or not GEMINI_API_KEY or not segments:
        return None
    timeline = "\n".join(
        f"[{s['start']:.1f} - {s['end']:.1f}] {s['text']}" for s in segments[:80]
    )
    prompt = (
        f"مدة الفيديو {duration:.0f} ثانية. ده النص بتوقيتاته:\n{timeline[:3500]}\n\n"
        "اختار أقوى مقطع متواصل مدته بين 30 و 55 ثانية يصلح كـ Reel سريع. "
        "رجّع JSON فقط بالشكل ده بدون أي كلام إضافي:\n"
        '{"start": 0, "end": 40}'
    )
    try:
        raw = call_gemini([{"text": prompt}], timeout=30)
        m = re.search(r"\{.*?\}", raw, re.S)
        if not m:
            return None
        data = json.loads(m.group(0))
        start = max(0.0, float(data["start"]))
        end = min(duration, float(data["end"]))
        if end - start < 20 or end - start > 65:
            return None
        subprocess.run(
            [
                "ffmpeg", "-y",
                "-ss", f"{start:.2f}",
                "-to", f"{end:.2f}",
                "-i", video_path,
                "-c", "copy",
                out_path,
            ],
            check=True,
        )
        return out_path
    except Exception as e:
        print(f"Highlight clip skipped: {e}")
        return None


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
        "أنت خبير تسويق ومحتوى ريلز مصري. ده النص المفرغ من فيديو:\n"
        f"\"{transcript[:4000]}\"\n"
        f"ملاحظة إضافية من صاحب الفيديو: {topic}\n\n"
        "اكتب رد قصير ومنظم وجاهز للنسخ (أقل من 900 حرف) باللهجة المصرية يحتوي على:\n"
        "1) 3 أفكار Hook قوية جداً لأول 3 ثواني مبنية على كلام الفيديو نفسه.\n"
        "2) كابشن قصير جذاب للنشر.\n"
        "3) 8 هاشتاجز مناسبة (عربي وإنجليزي)."
    )
    try:
        ai_text = call_gemini([{"text": prompt}], timeout=30)
        return f"✅ الريلز جاهز!\n\n{ai_text}"[:1000]
    except Exception:
        return fallback


def ensure_under_telegram_limit(path: str, max_mb: float = 47.0) -> str:
    size_mb = os.path.getsize(path) / (1024 * 1024)
    if size_mb <= max_mb:
        return path

    duration = get_duration(path)
    total_kbps = int((42 * 8 * 1024) / duration)
    audio_kbps = 128
    video_kbps = max(total_kbps - audio_kbps, 400)
    compressed = f"compressed_{os.path.basename(path)}"

    subprocess.run(
        [
            "ffmpeg", "-y", "-i", path,
            "-c:v", "libx264", "-preset", "fast",
            "-b:v", f"{video_kbps}k",
            "-maxrate", f"{int(video_kbps * 1.2)}k",
            "-bufsize", f"{video_kbps * 2}k",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", f"{audio_kbps}k",
            "-movflags", "+faststart",
            compressed,
        ],
        check=True,
    )
    return compressed


def process_reel(inp: str, out: str):
    trimmed = "trimmed.mp4"
    try:
        subprocess.run(
            [
                "auto-editor", inp,
                "--edit", "audio:threshold=0.015",
                "--margin", "0.3sec",
                "-o", trimmed,
            ],
            check=True,
        )
        src = trimmed if os.path.exists(trimmed) else inp
    except Exception:
        src = inp

    has_subs = False
    segments = []
    try:
        has_subs, segments = generate_arabic_ass(src, "subs.ass")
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
            "-c:v", "libx264", "-preset", "fast", "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart",
            out,
        ],
        check=True,
    )
    final_full = ensure_under_telegram_limit(out)
    highlight_path = pick_highlight_clip(final_full, segments, "reel_highlight.mp4")
    if highlight_path:
        highlight_path = ensure_under_telegram_limit(highlight_path)
    transcript = " ".join(s["text"] for s in segments)
    return final_full, highlight_path, transcript


def send_video(path: str, caption: str):
    with open(path, "rb") as f:
        r = requests.post(
            f"{API}/sendVideo",
            data={
                "chat_id": ALLOWED_CHAT_ID,
                "caption": caption[:1024],
                "supports_streaming": "true",
            },
            files={"video": f},
            timeout=300,
        )
        r.raise_for_status()


def main():
    source = get_latest_source()
    if not source:
        send_message("ما لقيتش فيديو أو رابط Google Drive جديد في الشات.")
        sys.exit(0)

    if source["type"] == "log":
        handle_log_command(source["value"])
        return
    if source["type"] == "stats":
        handle_stats_command()
        return

    send_message("استلمت المصدر، جاري المونتاج والكابشن الذهبي + اختيار أقوى لقطة ريلز...")
    if source["type"] == "drive":
        download_drive_file(source["value"], "input.mp4")
    else:
        download_telegram_file(source["value"], "input.mp4")

    final_video, highlight_video, transcript = process_reel("input.mp4", "reel_ready.mp4")
    caption = generate_smart_caption(transcript, source["note"])
    send_video(final_video, caption)
    if highlight_video:
        send_video(highlight_video, "🔥 دي نسخة الريلز السريعة (أقوى 30–55 ثانية اختارها الذكاء الاصطناعي)!")


if __name__ == "__main__":
    main()
