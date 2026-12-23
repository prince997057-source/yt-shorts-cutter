#!/usr/bin/env python3
"""
yt-shorts-website — backend server (Flask)

Koi bhi user website par video ka link paste karega (ya apni video file upload karega)
aur server usi time par continuous 9:16 Shorts bana kar dega.

  • Koi paid AI API nahi — sirf yt-dlp + FFmpeg
  • Jobs ek queue mein ek-ek karke process hote hain (chhote/free server par bhi safe)
  • Har Short ke saath auto title + description milta hai (copy-paste ready)

Run locally:
    pip install -r requirements.txt
    python app.py            →  http://localhost:5000

Production (Docker / Render / VPS):
    gunicorn -b 0.0.0.0:$PORT app:app --workers 1 --threads 4 --timeout 300
"""

import json
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_file

# --------------------------------------------------------------------------- #
#  Setup
# --------------------------------------------------------------------------- #
BASE_DIR = Path(__file__).resolve().parent
JOBS_DIR = BASE_DIR / "jobs"
JOBS_DIR.mkdir(exist_ok=True)

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 600 * 1024 * 1024  # upload limit: 600 MB

ALLOWED_VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}

jobs: dict[str, dict] = {}
jobs_lock = threading.Lock()
job_queue: "queue.Queue[str]" = queue.Queue()


# --------------------------------------------------------------------------- #
#  FFmpeg / helpers
# --------------------------------------------------------------------------- #
def find_ffmpeg() -> str:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:  # sirf testing/sandbox fallback — production mein system ffmpeg hota hai
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        raise RuntimeError("Server par FFmpeg nahi mila. Dockerfile se deploy karo (ffmpeg included hai).")


def find_ffprobe() -> str | None:
    return shutil.which("ffprobe")


def slugify(text: str, max_len: int = 50) -> str:
    text = re.sub(r"[^\w\s-]", "", text or "video").strip()
    text = re.sub(r"\s+", "_", text)[:max_len].strip("_")
    return text or "video"


def clean_title(text: str, max_len: int = 80) -> str:
    text = re.sub(r"\s+", " ", (text or "").replace("_", " ")).strip()
    return text[:max_len].strip() or "My Video"


def fmt_time(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    return f"{m:02d}m{s:02d}s"


def fmt_range(start: float, end: float) -> str:
    return f"{int(start)//60:02d}:{int(start)%60:02d}–{int(end)//60:02d}:{int(end)%60:02d}"


def get_duration(path: Path) -> float:
    ffprobe = find_ffprobe()
    if ffprobe:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-show_entries", "format=duration",
             "-of", "json", str(path)],
            capture_output=True, text=True,
        )
        try:
            return float(json.loads(r.stdout)["format"]["duration"])
        except Exception:
            pass
    r = subprocess.run([find_ffmpeg(), "-i", str(path)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):([\d.]+)", r.stderr)
    if not m:
        raise RuntimeError("Video ka duration nahi mil paaya. File sahi hai?")
    h, mi, s = m.groups()
    return int(h) * 3600 + int(mi) * 60 + float(s)


def has_audio(path: Path) -> bool:
    ffprobe = find_ffprobe()
    if ffprobe:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=index", "-of", "csv=p=0", str(path)],
            capture_output=True, text=True,
        )
        return bool(r.stdout.strip())
    r = subprocess.run([find_ffmpeg(), "-i", str(path)], capture_output=True, text=True)
    return " Audio: " in r.stderr


def escape_subtitle_path(path: Path) -> str:
    p = str(path.resolve()).replace("\\", "/")
    p = p.replace("'", r"\'").replace(":", r"\:")
    return p


def build_filter(mode: str, width: int, height: int, srt_path: Path | None) -> str:
    sub = f",subtitles='{escape_subtitle_path(srt_path)}'" if srt_path else ""
    if mode == "crop":
        return (f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height}{sub},setsar=1")
    if mode == "pad":
        return (f"scale={width}:-2,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:black{sub},setsar=1")
    # blur (default): background blurred full-frame, foreground beech mein sharp
    return (
        "split=2[a][b];"
        f"[a]scale={width}:{height}:force_original_aspect_ratio=increase,"
        f"crop={width}:{height},boxblur=20:5[bg];"
        f"[b]scale={width}:-2[fg];"
        f"[bg][fg]overlay=(W-w)/2:(H-h)/2{sub},setsar=1"
    )


def make_caption_texts(base_title: str, index: int, start: float, end: float) -> tuple[str, str]:
    """Bina AI ke — smart template se ready-made title/description."""
    title = f"{base_title} | Part {index} 🚀"
    desc = (
        f"{base_title} — Part {index} ({fmt_range(start, end)})\n\n"
        f"➡️ Ye clip main video ke {fmt_range(start, end)} hisse se banayi gayi hai.\n"
        f"👍 Pasand aaye toh like + subscribe zaroor karo!\n\n"
        f"#shorts #viral #trending #youtubeshorts #part{index}"
    )
    return title, desc


# --------------------------------------------------------------------------- #
#  Job processing (background worker — ek time par ek job)
# --------------------------------------------------------------------------- #
def set_job(job_id: str, **kwargs):
    with jobs_lock:
        if job_id in jobs:
            jobs[job_id].update(kwargs)


def download_video(job_id: str, url: str, dest_dir: Path) -> tuple[Path, str]:
    import yt_dlp

    set_job(job_id, status="downloading", message="Video download ho raha hai ⬇️ …")
    out_template = str(dest_dir / "%(title).60s.%(ext)s")
    opts = {
        "format": "bv*[height<=1080]+ba/b[height<=1080]/best",
        "merge_output_format": "mp4",
        "outtmpl": out_template,
        "quiet": True,
        "noplaylist": True,
        "restrictfilenames": True,
    }
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        title = clean_title(info.get("title") or "video")
        path = Path(ydl.prepare_filename(info))
        if not path.exists():
            for cand in (path.with_suffix(".mp4"), path.with_suffix(".mkv"), path.with_suffix(".webm")):
                if cand.exists():
                    path = cand
                    break
    return path, title


def process_job(job_id: str) -> None:
    with jobs_lock:
        job = dict(jobs[job_id])
    job_dir = JOBS_DIR / job_id
    out_dir = job_dir / "shorts"
    out_dir.mkdir(parents=True, exist_ok=True)
    try:
        ffmpeg = find_ffmpeg()

        # ---- source video ----
        if job["source_type"] == "upload":
            source = Path(job["source_path"])
            base_title = clean_title(source.stem)
        else:
            source, base_title = download_video(job_id, job["url"], job_dir)

        duration = get_duration(source)
        start = int(job["start"])
        end = min(float(job["end"]), duration) if job["end"] not in (None, "", 0) else duration
        if start >= end:
            raise RuntimeError("Start time video ke andar hona chahiye.")
        segment = int(job["segment"])
        width, height = job["width"], job["height"]

        total = int((end - start - 1) // segment) + 1
        if job["max_shorts"]:
            total = min(total, int(job["max_shorts"]))

        srt_path = Path(job["srt_path"]) if job.get("srt_path") else None
        audio = has_audio(source)
        vf = build_filter(job["mode"], width, height, srt_path)

        set_job(job_id, status="cutting", message="Shorts ban rahe hain ✂️ …",
                total=total, current=0, percent=0, base_title=base_title)

        made = []
        for i in range(total):
            cs = start + i * segment
            clen = min(segment, end - cs)
            name = f"short_{i+1:03d}_{fmt_time(cs)}-{fmt_time(cs + clen)}.mp4"
            dest = out_dir / name
            title, desc = make_caption_texts(base_title, i + 1, cs, cs + clen)

            cmd = [ffmpeg, "-y", "-ss", str(cs), "-i", str(source), "-t", str(clen),
                   "-vf", vf, "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                   "-pix_fmt", "yuv420p"]
            if audio:
                cmd += ["-c:a", "aac", "-b:a", "128k"]
            cmd += ["-movflags", "+faststart", str(dest)]

            r = subprocess.run(cmd, capture_output=True, text=True)
            if r.returncode != 0 or not dest.exists():
                raise RuntimeError(f"Clip {i+1} banate waqt error: {r.stderr[-400:]}")

            made.append({
                "name": name,
                "size": dest.stat().st_size,
                "seconds": round(float(clen), 1),
                "time_range": fmt_range(cs, cs + clen),
                "title": title,
                "description": desc,
            })
            set_job(job_id, current=i + 1, percent=round((i + 1) / total * 100))

        # ---- ZIP bana do (Download All ke liye) ----
        zip_path = job_dir / "all_shorts.zip"
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
            for m in made:
                zf.write(out_dir / m["name"], arcname=m["name"])
            manifest = {"source_title": base_title, "mode": job["mode"],
                        "resolution": f"{width}x{height}", "segment_seconds": segment,
                        "shorts": made}
            zf.writestr("_titles_and_descriptions.json",
                        json.dumps(manifest, indent=2, ensure_ascii=False))
            txt = "\n\n".join(f"【 {m['name']} 】\nTITLE: {m['title']}\n\n{m['description']}" for m in made)
            zf.writestr("titles_and_descriptions.txt", txt)

        # badi source file saaf karo (upload bhi) — server disk bharta nahi
        try:
            Path(job["source_path"]).unlink(missing_ok=True) if job["source_type"] == "upload" else source.unlink(missing_ok=True)
        except Exception:
            pass

        set_job(job_id, status="done", percent=100,
                message=f"🎉 Ho gaya! {len(made)} Shorts ready hain.",
                shorts=made, has_zip=True)

    except Exception as e:
        set_job(job_id, status="error", message=f"❌ Kuch gadbad ho gayi: {e}", error=str(e))


def worker_loop() -> None:
    while True:
        job_id = job_queue.get()
        try:
            process_job(job_id)
        except Exception as e:  # worker kabhi mare nahi
            set_job(job_id, status="error", message=f"❌ {e}")
        finally:
            job_queue.task_done()


threading.Thread(target=worker_loop, daemon=True).start()


def cleanup_old_jobs(max_age_seconds: int = 3600) -> None:
    """1 ghante purane jobs delete — warna server disk bhar jayega."""
    now = time.time()
    with jobs_lock:
        old = [jid for jid, j in jobs.items()
               if now - j.get("created_at", now) > max_age_seconds and j["status"] in ("done", "error")]
    for jid in old:
        shutil.rmtree(JOBS_DIR / jid, ignore_errors=True)
        with jobs_lock:
            jobs.pop(jid, None)


# --------------------------------------------------------------------------- #
#  Routes
# --------------------------------------------------------------------------- #
@app.get("/")
def index():
    return render_template("index.html")


@app.get("/api/health")
def health():
    try:
        find_ffmpeg()
        ffmpeg_ok = True
    except Exception:
        ffmpeg_ok = False
    return jsonify(ok=True, ffmpeg=ffmpeg_ok)


def parse_int(value, default, lo, hi):
    try:
        v = int(float(value))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


@app.post("/api/jobs")
def create_job():
    cleanup_old_jobs()
    url = (request.form.get("url") or "").strip()
    upload = request.files.get("file")
    srt = request.files.get("srt")
    mode = request.form.get("mode", "blur")
    if mode not in ("blur", "crop", "pad"):
        mode = "blur"
    segment = parse_int(request.form.get("segment"), 60, 5, 600)
    start = parse_int(request.form.get("start"), 0, 0, 86400)
    max_shorts_raw = request.form.get("max_shorts") or ""
    max_shorts = parse_int(max_shorts_raw, 0, 0, 200) or None
    res = (request.form.get("resolution") or "1080x1920").lower()
    width, height = (720, 1280) if res == "720x1280" else (1080, 1920)

    if not url and not (upload and upload.filename):
        return jsonify(error="Pehle video ka link daalo ya apni video file upload karo."),
        400
    if url and not url.startswith(("http://", "https://")):
        return jsonify(error="Link sahi nahi lag raha — http(s):// se shuru hona chahiye."), 400

    job_id = uuid.uuid4().hex[:12]
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)

    source_type, source_path, srt_path = "url", "", ""
    if upload and upload.filename:
        ext = Path(upload.filename).suffix.lower()
        if ext not in ALLOWED_VIDEO_EXTS:
            return jsonify(error=f"Ye file type supported nahi hai: {ext}"), 400
        # asli file ka naam rakho taaki auto-title sahi bane ("source" nahi)
        saved = job_dir / f"{slugify(Path(upload.filename).stem)}{ext}"
        upload.save(saved)
        source_type, source_path = "upload", str(saved)

    if srt and srt.filename:
        srt_saved = job_dir / "captions.srt"
        srt.save(srt_saved)
        srt_path = str(srt_saved)

    job = {
        "id": job_id, "status": "queued", "message": "Queue mein hai… ⏳",
        "source_type": source_type, "url": url, "source_path": source_path,
        "srt_path": srt_path, "mode": mode, "segment": segment,
        "start": start, "end": None, "max_shorts": max_shorts,
        "width": width, "height": height,
        "total": 0, "current": 0, "percent": 0,
        "shorts": [], "has_zip": False, "error": "",
        "created_at": time.time(),
    }
    with jobs_lock:
        jobs[job_id] = job
    job_queue.put(job_id)
    return jsonify(job_id=job_id), 201


@app.get("/api/jobs/<job_id>")
def get_job(job_id: str):
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify(error="Job nahi mila (shayad purana ho gaya, dobara try karo)."), 404
        return jsonify({k: job[k] for k in
                        ("id", "status", "message", "percent", "current", "total",
                         "shorts", "has_zip", "error", "base_title") if k in job} | {"base_title": job.get("base_title", "")})


@app.get("/api/jobs/<job_id>/files/<path:filename>")
def serve_short(job_id: str, filename: str):
    path = (JOBS_DIR / job_id / "shorts" / Path(filename).name)
    if not path.exists():
        return jsonify(error="File nahi mili."), 404
    return send_file(path, mimetype="video/mp4",
                     as_attachment=bool(request.args.get("dl")))


@app.get("/api/jobs/<job_id>/download-all")
def download_all(job_id: str):
    zip_path = JOBS_DIR / job_id / "all_shorts.zip"
    if not zip_path.exists():
        return jsonify(error="ZIP abhi ready nahi hai."), 404
    return send_file(zip_path, mimetype="application/zip", as_attachment=True,
                     download_name="my_shorts.zip")


@app.delete("/api/jobs/<job_id>")
def delete_job(job_id: str):
    shutil.rmtree(JOBS_DIR / job_id, ignore_errors=True)
    with jobs_lock:
        jobs.pop(job_id, None)
    return jsonify(ok=True)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    print(f"🚀 yt-shorts-website chal raha hai: http://localhost:{port}")
    app.run(host="0.0.0.0", port=port, threaded=True)
