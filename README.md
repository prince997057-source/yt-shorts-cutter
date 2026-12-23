# 🎬 yt-shorts-cutter — Website (sab use kar sakte hain, bina install kiye)

Koi bhi insaan browser mein tumhari website kholega, video ka **link paste**
karega (ya apni **file upload** karega), aur website use **continuous 1-1 / 2-2
minute ke 9:16 Shorts** bana kar de degi — har Short ke saath ready-made
**title + description** bhi. Koi paid AI API nahi, sirf **yt-dlp + FFmpeg**.

```
yt-shorts-website/
├── app.py               ← server (Flask) — saara kaam yahi karta hai
├── templates/index.html ← website ka page (jo log dekhte hain)
├── Dockerfile           ← publish karne ke liye (FFmpeg included)
├── render.yaml          ← Render.com par 1-click deploy ke liye
├── requirements.txt
└── cli/                 ← wahi agent terminal-command wale users ke liye
    ├── shorts_agent.py
    └── README-CLI.md
```

---

## ▶️ Apne computer par chalao (test ke liye)

```bash
pip install -r requirements.txt
# Windows/Mac/Linux par FFmpeg bhi chahiye (ek baar):
#   Windows: winget install Gyan.FFmpeg
#   Mac:     brew install ffmpeg
#   Linux:   sudo apt install ffmpeg

python app.py
```
Phir browser mein kholein: **http://localhost:5000** — ho gaya! 🎉

---

## 🌍 Website publish karo (sab log use karenge)

### Option A — Render.com (sabse easy, free plan hai)
1. specially is ZIP ko kholo, aur saari files ko ek **GitHub repo** mein daal do:
   github.com → New repository → "uploading an existing file" → saari files drag karke commit.
2. **render.com** par account banao → **New +** → **Web Service** → apni GitHub repo select karo.
3. Render khud **Dockerfile** dekh lega, FFmpeg install ho jayega, site live ho jayegi.
   Tumhe ek link milega jaisa: `https://yt-shorts-cutter.onrender.com`
4. Bas! Wahi link sabse share karo.

> Note: is repo mein `render.yaml` bhi hai — Render mein "Blueprint" se bhi deploy kar sakte ho, fir settings khud set ho jati hain.

### Option B — Railway / koi bhi Docker host
1. Repo ko Railway (railway.app) par "Deploy from GitHub repo" karo — Dockerfile auto-detect hota hai.
2. Ya kisi VPS (apna server) par:
   ```bash
   docker build -t yt-shorts .
   docker run -d -p 80:10000 --name yt-shorts yt-shorts
   ```

### Option C — Apna VPS (bina Docker)
```bash
sudo apt install ffmpeg python3-pip
pip install -r requirements.txt
gunicorn -b 0.0.0.0:5000 app:app --workers 1 --threads 4 --timeout 300
```

---

## 👥 Users ka experience
1. Link paste karo **ya** video file upload karo (max 600 MB)
2. Clip length chuno — 30 sec / 1 min / 90 sec / 2 min
3. Style chuno — **Blur** (best) / Crop / Black Bars, quality 1080p ya 720p
4. "Shorts Banao" dabao → progress dikhega → har Short ka **preview + download**
5. "Sab ek saath ZIP" button se saare Shorts ek file mein download
6. Har Short ka **title + hashtags wala description** ready milta hai — copy karke YouTube par paste kar do

Extras: intro skip (seconds), sirf pehle N Shorts, aur agar `.srt` subtitle file
ho toh captions bhi Shorts par jal jayenge.

---

## 💡 Dhyaan do (important)
- **Free hosting par** bot ek time par ek hi video process karega (queue hai) —
  ye jaan-bujh kar hai taaki chhota server hang na ho.
- **Purane results khud delete** ho jate hain server se (1 ghante baad) — disk bharne se bachne ke liye.
- **yt-dlp kabhi-kabhi update** maangta hai (YouTube changes). Agar download fail hone lage toh:
  `pip install -U yt-dlp` karke dobara deploy karo.
- Sirf **wahi videos** cut karne do jinke rights user ke paas hain — website par ye note likha hai.
- Zyada traffic aaye toh Render/Railway par plan upgrade karna pad sakta hai (free servers so jate hain / slow hote hain).

---

## ⌨️ Terminal wale users ke liye (cli/)
Agar kisi ko browser nahi, command chalana hai:
```bash
cd cli
pip install yt-dlp   # + FFmpeg system mein
python shorts_agent.py "https://www.youtube.com/watch?v=XXXX" --segment 120
```
Poori guide `cli/README-CLI.md` mein hai.
