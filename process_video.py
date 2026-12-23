import os
import re
import sys
import base64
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
    subprocess.run(
        ["gdown", url, "-O", out_path],
        check=True,
    )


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
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def parse_srt_to_ass_lines(srt_text: str):
    lines = []
    blocks = re.split(r"\n\s*\n", srt_text.strip())
    for block in blocks:
        rows = [x.strip() for x in block.splitlines() if x.strip()]
        if len(rows) < 2:
            continue
        ts_idx = 0 if "-->" in rows[0] else 1
        if ts_idx >= len(rows) or "-->" not in rows[ts_idx]:
            continue
        start_raw, end_raw = [p.strip() for p in rows[ts_idx].split("-->")[:2]]
        txt = " ".join(rows[ts_idx + 1:]).strip()
        if not txt:
            continue

        def to_ass(t):
            t = t.replace(",", ".")
            parts = t.split(":")
            if len(parts) == 3:
                return f"{int(parts[0])}:{int(parts[1]):02d}:{float(parts[2]):05.2f}"
            if len(parts) == 2:
                return f"0:{int(parts[0]):02d}:{float(parts[1]):05.2f}"
            return "0:00:00.00"

        lines.append(
            f"Dialogue: 0,{to_ass(start_raw)},{to_ass(end_raw)},Reels,,0,0,0,,\u200f{txt}"
        )
    return lines


def generate_arabic_ass(video_path: str, ass_path: str):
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

            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.5-flash:generateContent?key={GEMINI_API_KEY}"
            )
            prompt = (
                "فرّغ الكلام العربي في الصوت ده بدقة تامة (بدون اختراع كلمات لو مش واضحة). "
                "رجّع النتيجة بصيغة SRT فقط بالتوقيت الصحيح، بدون أي مقدمة أو شرح أو علامات كود."
            )
            r = requests.post(
                url,
                json={
                    "contents": [
                        {
                            "parts": [
                                {"text": prompt},
                                {
                                    "inline_data": {
                                        "mime_type": "audio/mp3",
                                        "data": audio_b64,
                                    }
                                },
                            ]
                        }
                    ]
                },
                timeout=90,
            )
            r.raise_for_status()
            srt_text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
            srt_text = srt_text.replace("```srt", "").replace("```", "").strip()
            ass_lines = parse_srt_to_ass_lines(srt_text)
            if ass_lines:
                with open(ass_path, "w", encoding="utf-8") as f:
                    f.write("\n".join([header] + ass_lines))
                plain_text = " ".join(
                    l.split(",,", 1)[-1].replace("\u200f", "") for l in ass_lines
                )
                return True, plain_text
        except Exception as e:
            print(f"Gemini audio fallback to Whisper: {e}")

    model = WhisperModel("small", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(video_path, language="ar", vad_filter=True)
    lines = [header]
    transcript_parts = []
    for seg in segments:
        txt = seg.text.strip().replace("\n", " ")
        if not txt:
            continue
        transcript_parts.append(txt)
        lines.append(
            f"Dialogue: 0,{fmt_ass_time(seg.start)},{fmt_ass_time(seg.end)},Reels,,0,0,0,,\u200f{txt}"
        )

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
        "أنت خبير تسويق ومحتوى ريلز مصري. ده النص المفرغ من فيديو مدته 2-5 دقائق:\n"
        f"\"{transcript[:4000]}\"\n"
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


def ensure_under_telegram_limit(path: str, max_mb: float = 47.0) -> str:
    size_mb = os.path.getsize(path) / (1024 * 1024)
    if size_mb <= max_mb:
        return path

    duration = get_duration(path)
    total_kbps = int((42 * 8 * 1024) / duration)
    audio_kbps = 128
    video_kbps = max(total_kbps - audio_kbps, 400)
    compressed = "reel_telegram.mp4"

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
            "-c:v", "libx264", "-preset", "fast", "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k",
            "-movflags", "+faststart",
            out,
        ],
        check=True,
    )
    final_path = ensure_under_telegram_limit(out)
    return final_path, transcript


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
            timeout=300,
        )
        r.raise_for_status()


def main():
    source = get_latest_source()
    if not source:
        send_message("ما لقيتش فيديو أو رابط Google Drive جديد في الشات.")
        sys.exit(0)

    send_message("استلمت المصدر، جاري التحميل والمونتاج والكابشن العربي وكتابة الهوكات...")
    if source["type"] == "drive":
        download_drive_file(source["value"], "input.mp4")
    else:
        download_telegram_file(source["value"], "input.mp4")

    final_video, transcript = process_reel("input.mp4", "reel_ready.mp4")
    caption = generate_smart_caption(transcript, source["note"])
    send_video(final_video, caption)


if __name__ == "__main__":
    main()
