import os
import re
import html
import json
import asyncio
import textwrap
import subprocess
import unicodedata
from datetime import datetime, timezone
from email.utils import format_datetime
from urllib.parse import quote
import xml.etree.ElementTree as ET
import requests
import edge_tts
from bs4 import BeautifulSoup
from mutagen.mp3 import MP3
from PIL import Image, ImageDraw, ImageFont, ImageOps

# =======================================================
# CẤU HÌNH KÊNH PODCAST CỦA BẠN
# =======================================================
PAGES_BASE_URL = "https://pointbookingofficial.github.io/pointbooking-podcast"
CHANNEL_COVER_SOURCE_URL = "https://blogger.googleusercontent.com/img/b/R29vZ2xl/AVvXsEgedsDdqBRSfGhyu7HYwhitEhK3iJjRyy2_MrOEyOy9GHzILf-IShLfzqmD4HS-bbWGWH-Mcr7W9Y17Vp9aoFuc19msLW5mlcIlyuBSF8oC_OU1XHXBQ2EkLFmw6_78G7KHYrsHTME2qSdhqntBnBVC8smw5th0SjdJ_dhgRGA84zGgEIbsV8QkON0lJ7e5/w640-h640/banner-postcast.png"
CHANNEL_COVER_REL_PATH = "covers/channel-cover.jpg"  # Gom ảnh bìa kênh vào chung thư mục covers/

PODCAST_TITLE = "Point Booking Official | Da Nang &amp; Hoi An Travel Guide"
PODCAST_AUTHOR = "Point Booking Official"
PODCAST_EMAIL = "pointbookingofficial@gmail.com"  # <-- Điền Gmail thật để nhận mã OTP từ YouTube/Spotify
PODCAST_DESC = "Explore Da Nang, Hoi An, and Central Vietnam through informative and easy-to-follow audio travel guides by Point Booking Official. Discover travel itineraries, beautiful beaches, local food, cultural attractions, transportation tips, seasonal events, hidden gems, and practical travel advice. Whether you're planning your first visit or looking for new experiences, enjoy thoughtfully narrated travel stories and helpful destination guides anytime, anywhere — perfect for accessible, screen-free listening."

VOICE_NAME = "en-US-AvaNeural"
MP3_BITRATE = "64k"
COVER_SIZE = 1400
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


def notify_sheet(payload, status, audio_url=""):
    webhook = os.environ.get("APPS_SCRIPT_WEBHOOK", "").strip()
    secret = os.environ.get("WEBHOOK_SECRET", "").strip()
    if not webhook:
        return
    try:
        requests.post(webhook, json={
            "secret": secret,
            "row": payload.get("row"),
            "status": status,
            "audio_url": audio_url
        }, timeout=20)
    except Exception as e:
        print("Webhook notify error:", e)


def slugify(text):
    text = unicodedata.normalize("NFD", str(text))
    text = "".join(ch for ch in text if unicodedata.category(ch) != "Mn")
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text.lower()).strip("-")
    return text[:80] or f"episode-{int(datetime.now().timestamp())}"


def upgrade_blogger_image_url(url, target_size="s0"):
    upgraded = re.sub(r"/(?:s\d+|w\d+-h\d+)(?:-[a-zA-Z0-9_-]+)?/", f"/{target_size}/", url)
    upgraded = re.sub(r"=(?:s\d+|w\d+-h\d+)(?:-[a-zA-Z0-9_-]+)?$", f"={target_size}", upgraded)
    return upgraded


def download_image_bytes(url):
    headers = {"User-Agent": "Mozilla/5.0"}
    candidates = [upgrade_blogger_image_url(url, "s0"), upgrade_blogger_image_url(url, "s1600"), url]
    for candidate in list(dict.fromkeys(candidates)):
        if not candidate:
            continue
        try:
            r = requests.get(candidate, headers=headers, timeout=15)
            if r.status_code == 200 and len(r.content) > 2000:
                return r.content
        except Exception:
            pass
    return None


def ensure_channel_cover(cover_path=CHANNEL_COVER_REL_PATH):
    if os.path.exists(cover_path):
        return
    parent_dir = os.path.dirname(cover_path)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    raw_bytes = download_image_bytes(CHANNEL_COVER_SOURCE_URL)
    if not raw_bytes:
        print("⚠️ Không tải được ảnh bìa kênh từ CHANNEL_COVER_SOURCE_URL")
        return
    tmp_raw = "tmp_channel_cover_raw"
    with open(tmp_raw, "wb") as f:
        f.write(raw_bytes)
    with Image.open(tmp_raw) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        sq = ImageOps.fit(im, (COVER_SIZE, COVER_SIZE), method=Image.LANCZOS, centering=(0.5, 0.5))
        sq.save(cover_path, "JPEG", quality=90, optimize=True)
    print(f"✅ Đã tạo ảnh bìa kênh chuẩn 1400x1400: {cover_path}")


def build_episode_banner(image_url, title, out_jpg_path):
    os.makedirs(os.path.dirname(out_jpg_path), exist_ok=True)
    raw_bytes = download_image_bytes(image_url) if image_url else None
    if not raw_bytes:
        raw_bytes = download_image_bytes(CHANNEL_COVER_SOURCE_URL)

    if not raw_bytes:
        canvas = Image.new("RGBA", (COVER_SIZE, COVER_SIZE), (18, 28, 46, 255))
    else:
        tmp_ep = "tmp_ep_img"
        with open(tmp_ep, "wb") as f:
            f.write(raw_bytes)
        with Image.open(tmp_ep) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            sq = ImageOps.fit(im, (COVER_SIZE, COVER_SIZE), method=Image.LANCZOS, centering=(0.5, 0.5))
            canvas = sq.convert("RGBA")

        overlay = Image.new("RGBA", (COVER_SIZE, COVER_SIZE), (0, 0, 0, 0))
        odraw = ImageDraw.Draw(overlay)
        for y in range(280):
            alpha = int(150 * (1 - y / 280))
            odraw.line([(0, y), (COVER_SIZE, y)], fill=(0, 0, 0, alpha))
        for i in range(780):
            y = COVER_SIZE - 780 + i
            alpha = int(215 * (i / 780))
            odraw.line([(0, y), (COVER_SIZE, y)], fill=(0, 0, 0, alpha))
        canvas = Image.alpha_composite(canvas, overlay)

    draw = ImageDraw.Draw(canvas)
    font_badge = ImageFont.truetype(FONT_PATH, 34)
    font_title = ImageFont.truetype(FONT_PATH, 68)
    sub_font_path = FONT_REG_PATH if os.path.exists(FONT_REG_PATH) else FONT_PATH
    font_sub = ImageFont.truetype(sub_font_path, 34)

    badge_text = "POINT BOOKING OFFICIAL  |  AUDIO"
    bb = draw.textbbox((0, 0), badge_text, font=font_badge)
    bw, bh = bb[2] - bb[0], bb[3] - bb[1]
    bx, by = 80, 76
    draw.rounded_rectangle(
        [(bx, by), (bx + bw + 56, by + bh + 32)],
        radius=26,
        fill=(0, 0, 0, 90),
        outline=(255, 255, 255, 235),
        width=3
    )
    draw.text((bx + 28, by + 14), badge_text, font=font_badge, fill=(255, 255, 255, 255))

    wrapped = textwrap.wrap(title, width=28)[:4]
    line_h = 84
    start_y = COVER_SIZE - 160 - len(wrapped) * line_h
    for line in wrapped:
        draw.text((83, start_y + 3), line, font=font_title, fill=(0, 0, 0, 220))
        draw.text((80, start_y), line, font=font_title, fill=(255, 255, 255, 255))
        start_y += line_h

    draw.text((80, COVER_SIZE - 105), "Full Article Reading  |  pointbookingofficial.com", font=font_sub, fill=(225, 235, 245, 235))
    canvas.convert("RGB").save(out_jpg_path, "JPEG", quality=85, optimize=True)


def is_heading_line(line):
    s = line.strip()
    if not s or len(s) > 110:
        return False
    if re.match(r"^\d+[\.\)]\s+\S", s):
        return True
    if s.endswith("?") and len(s.split()) <= 15:
        return True
    if len(s.split()) <= 12 and s[-1] not in ".,;:!":
        return True
    return False


def clean_content_for_accessibility(raw_content):
    if not raw_content:
        return []

    raw_items = []

    if "<" in raw_content and ">" in raw_content:
        soup = BeautifulSoup(raw_content, "html.parser")
        post_body = soup.find(id="postBody") or soup.find(class_=re.compile(r"\bpost-body\b"))
        if post_body:
            soup = post_body

        for tag in soup(["img", "figure", "figcaption", "picture", "svg", "video", "audio",
                         "iframe", "script", "style", "noscript", "button", "nav", "header", "footer", "aside"]):
            tag.decompose()
        for div in soup.find_all(class_=re.compile(r"(brdCmb|pDesc|pInf|pTtl|pLbls|bm-button|post-header|post-footer|share)", re.I)):
            div.decompose()

        for br in soup.find_all("br"):
            br.replace_with("\n")
        for h in soup.find_all(["h2", "h3", "h4"]):
            h.insert_before("\n__HEADING__")
            h.insert_after("\n")
        for blk in soup.find_all(["p", "div", "li", "blockquote", "tr"]):
            blk.insert_before("\n")
            blk.insert_after("\n")

        for line in soup.get_text(" ").splitlines():
            line = line.strip()
            if not line:
                continue
            if line.startswith("__HEADING__"):
                raw_items.append(("heading", line.replace("__HEADING__", "", 1).strip()))
            else:
                raw_items.append(("auto", line))
    else:
        for line in raw_content.splitlines():
            line = line.strip()
            if line:
                raw_items.append(("auto", line))

    cleaned = []
    for kind, b in raw_items:
        b = html.unescape(b)
        b = re.sub(r"https?://\S+", "", b)
        b = b.replace("|", ", ")
        b = re.sub(r"[#*_`~>]+", " ", b)
        b = re.sub(r"\s+", " ", b).strip()
        b = re.sub(r"\s+([.,!?;:])", r"\1", b)
        if len(b) < 2:
            continue

        detected_kind = "heading" if (kind == "heading" or is_heading_line(b)) else "body"
        if b[-1] not in ".!?":
            b += "."
        cleaned.append((detected_kind, b))

    return cleaned


def group_chunks(blocks, max_chars=1400):
    chunks = []
    current_body = ""
    for kind, text in blocks:
        if kind == "heading":
            if current_body:
                chunks.append(("body", current_body))
                current_body = ""
            chunks.append(("heading", text))
        else:
            if len(current_body) + len(text) + 1 <= max_chars:
                current_body = (current_body + " " + text).strip()
            else:
                if current_body:
                    chunks.append(("body", current_body))
                current_body = text
    if current_body:
        chunks.append(("body", current_body))
    return chunks


async def synthesize_single_tts(text, out_mp3, rate="-4%", pitch="+0Hz", retries=3):
    """Đọc 1 đoạn văn bản với cơ chế tự thử lại nếu kết nối bị gián đoạn."""
    for attempt in range(1, retries + 1):
        try:
            await edge_tts.Communicate(text, VOICE_NAME, rate=rate, pitch=pitch).save(out_mp3)
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 500:
                return True
        except Exception as e:
            print(f"⚠️ Thử lại TTS lần {attempt}/{retries}: {e}")
            await asyncio.sleep(1.5)
    return False


async def synthesize_chunks(title, chunks, tmp_dir):
    os.makedirs(tmp_dir, exist_ok=True)
    audio_files = []

    # 1. Lời mở đầu + Đọc Tiêu đề bài viết (nghỉ 0.85s trước khi vào thân bài)
    clean_title = title.strip().rstrip(".")
    intro_text = f"Welcome to Point Booking Official Travel Audio Guides. Today's article: {clean_title}."
    title_mp3 = os.path.join(tmp_dir, "part_000_intro_title.mp3")
    if await synthesize_single_tts(intro_text, title_mp3, rate="-7%", pitch="+1Hz"):
        audio_files.append(("speech", title_mp3, 0.85))

    # 2. Đọc nội dung chính (phân biệt Đề mục, Câu hỏi, và Đoạn văn)
    for idx, (kind, text) in enumerate(chunks, start=1):
        await asyncio.sleep(0.3)  # Nghỉ nhẹ tránh bị giới hạn tốc độ khi bài dài 20 phút
        out_mp3 = os.path.join(tmp_dir, f"part_{idx:03d}.mp3")

        if kind == "heading":
            ok = await synthesize_single_tts(text, out_mp3, rate="-9%", pitch="+2Hz")
            pause = 0.6
        elif text.strip().endswith("?"):
            ok = await synthesize_single_tts(text, out_mp3, rate="-3%", pitch="+2Hz")
            pause = 0.45
        else:
            ok = await synthesize_single_tts(text, out_mp3, rate="-4%", pitch="+0Hz")
            pause = 0.4

        if ok:
            audio_files.append(("speech", out_mp3, pause))

    # 3. Lời kết thúc (nghỉ 0.5s cuối file)
    outro_text = (
        "Thank you for listening to Point Booking Official Travel Audio Guides. "
        "You can find the original written article in the episode description, "
        "and follow our channel for more Central Vietnam travel guides."
    )
    outro_mp3 = os.path.join(tmp_dir, "part_999_outro.mp3")
    if await synthesize_single_tts(outro_text, outro_mp3, rate="-5%", pitch="+1Hz"):
        audio_files.append(("speech", outro_mp3, 0.5))

    if not audio_files:
        raise RuntimeError("Không tạo được đoạn audio nào.")

    return audio_files


def build_final_mp3(audio_items, output_mp3, tmp_dir):
    concat_list_path = os.path.join(tmp_dir, "concat.txt")
    wav_entries = []

    for idx, (_, mp3_path, pause_sec) in enumerate(audio_items):
        wav_path = os.path.join(tmp_dir, f"norm_{idx:03d}.wav")
        subprocess.run([
            "ffmpeg", "-y", "-i", mp3_path,
            "-ar", "24000", "-ac", "1", wav_path
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wav_entries.append(os.path.abspath(wav_path))

        if pause_sec > 0:
            sil_path = os.path.join(tmp_dir, f"sil_{idx:03d}.wav")
            subprocess.run([
                "ffmpeg", "-y", "-f", "lavfi",
                "-i", "anullsrc=r=24000:cl=mono",
                "-t", str(pause_sec), sil_path
            ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            wav_entries.append(os.path.abspath(sil_path))

    with open(concat_list_path, "w", encoding="utf-8") as f:
        for wp in wav_entries:
            f.write(f"file '{wp}'\n")

    os.makedirs(os.path.dirname(output_mp3), exist_ok=True)
    subprocess.run([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", concat_list_path,
        "-c:a", "libmp3lame", "-b:a", MP3_BITRATE,
        "-ac", "1", "-ar", "24000",
        output_mp3
    ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def upload_mp3_to_github_release(mp3_path, asset_name):
    token = os.environ["GITHUB_TOKEN"]
    repo = os.environ["GITHUB_REPOSITORY"]
    tag = f"podcast-{datetime.now(timezone.utc).year}"

    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28"
    }

    rel_url = f"https://api.github.com/repos/{repo}/releases/tags/{tag}"
    rel_res = requests.get(rel_url, headers=headers, timeout=20)

    if rel_res.status_code == 404:
        create_res = requests.post(
            f"https://api.github.com/repos/{repo}/releases",
            headers=headers,
            json={
                "tag_name": tag,
                "name": f"Podcast Audio Episodes ({datetime.now(timezone.utc).year})",
                "body": "Automated MP3 episodes hosted via GitHub Releases.",
                "draft": False,
                "prerelease": False
            },
            timeout=20
        )
        create_res.raise_for_status()
        release_data = create_res.json()
    else:
        rel_res.raise_for_status()
        release_data = rel_res.json()

    release_id = release_data["id"]

    for asset in release_data.get("assets", []):
        if asset.get("name") == asset_name:
            del_url = f"https://api.github.com/repos/{repo}/releases/assets/{asset['id']}"
            requests.delete(del_url, headers=headers, timeout=20)

    upload_url = f"https://uploads.github.com/repos/{repo}/releases/{release_id}/assets?name={quote(asset_name)}"
    upload_headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "audio/mpeg"
    }
    with open(mp3_path, "rb") as f:
        up_res = requests.post(upload_url, headers=upload_headers, data=f.read(), timeout=120)
    up_res.raise_for_status()

    download_url = up_res.json()["browser_download_url"]
    print(f"🚀 Đã upload lên GitHub Releases: {download_url}")
    return download_url


def format_show_notes_for_rss(text):
    """Hàm dùng chung (EN & VI): tách dòng mở đầu (cặp emoji), danh sách, link bấm được và giữ nguyên cụm hashtag."""
    if not text:
        return ""
    s = text.strip()

    # Nếu chưa có <br/> hoặc <p> thì mới chạy bước tách dòng và in đậm
    if "<br" not in s.lower() and "<p>" not in s.lower():
        SINGLE_EMOJI = r"(?:[\U0001F300-\U0001FAFF\u2600-\u27BF]\uFE0F?(?:\u200D[\U0001F300-\U0001FAFF\u2600-\u27BF]\uFE0F?)*)"

        # 1. Đổi **chữ** thành <b>chữ</b>
        s = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", s)

        # 2. Tách đoạn mở đầu khi có 2 emoji đứng cạnh nhau sau dấu kết thúc câu (. ! ?)
        #    VD: "Show! 🎧✈️ Are you..." -> "Show! 🎧\n\n✈️ Are you..."
        s = re.sub(
            rf"([.!?])[ \t]*({SINGLE_EMOJI})[ \t]*({SINGLE_EMOJI})(?=[ \t]*[^\s\U0001F300-\U0001FAFF\u2600-\u27BF])",
            r"\1 \2\n\n\3",
            s
        )

        # 3. Xuống 2 dòng trước các mốc mục chính (chỉ thêm nếu trước đó chưa xuống dòng)
        for marker in ["What You'll Discover:", "Episode Resources", "Call to Action:", "📌", "🔗"]:
            s = re.sub(r"(?<!\n)[ \t]*(" + re.escape(marker) + r")", r"\n\n\1", s)

        # 4. MỌI emoji đi liền trước chữ in đậm <b> -> tự xuống dòng
        s = re.sub(r"(?<!\n)[ \t]*(" + SINGLE_EMOJI + r"[ \t]*<b>)", r"\n\1", s)

        # 5. Trong vùng danh sách: mọi emoji đứng sau (. ! ? :) đều xuống dòng
        list_start = max(s.find("What You'll Discover:"), s.find("📌"))
        if list_start != -1:
            end_candidates = [idx for idx in [s.find("🔗", list_start), s.find("Episode Resources", list_start)] if idx != -1]
            list_end = min(end_candidates) if end_candidates else len(s)

            head = s[:list_start]
            body_list = re.sub(r"([.!?:])[ \t]+(" + SINGLE_EMOJI + r")", r"\1\n\2", s[list_start:list_end])
            tail = s[list_end:]
            s = head + body_list + tail

        # 6. Xuống 2 dòng sau URL nếu phía sau còn chữ
        s = re.sub(r"(https?://\S+?)[ \t]+(?=[^\s#])", r"\1\n\n", s)

        # 7. Chỉ tách trước cụm #Hashtag nếu dòng đó bắt đầu bằng chữ (không tách lẻ giữa các hashtag)
        s = re.sub(r"(?m)^([^#\n].*?)[ \t]+(#[A-Za-z0-9_]+)", r"\1\n\n\2", s, count=1)

        s = re.sub(r"\n{3,}", "\n\n", s).strip()
        s = s.replace("\n", "<br/>\n")

    # Dọn lại nếu có tập cũ trước đó đã lỡ bị tách lẻ "#TravelPodcast<br/><br/>#DaNang"
    s = re.sub(r"(#[A-Za-z0-9_]+)(?:<br\s*/?>\s*)+(#)", r"\1 \2", s)

    # 8. Bọc mọi link https://... thành thẻ <a href="..."> để bấm được
    if "<a " not in s.lower():
        def _wrap_link(m):
            raw = m.group(1)
            clean_url = raw.rstrip(".,;:!?)")
            trailing = raw[len(clean_url):]
            return f'<a href="{clean_url}">{clean_url}</a>{trailing}'

        s = re.sub(r'(https?://[^\s<>"\']+)', _wrap_link, s)

    return s


def update_podcast_rss(feed_path, episode):
    ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
    ATOM_NS = "http://www.w3.org/2005/Atom"
    ET.register_namespace("itunes", ITUNES_NS)
    ET.register_namespace("atom", ATOM_NS)

    feed_url = f"{PAGES_BASE_URL.rstrip('/')}/feed.xml"
    channel_cover_url = f"{PAGES_BASE_URL.rstrip('/')}/{CHANNEL_COVER_REL_PATH}"

    if os.path.exists(feed_path):
        tree = ET.parse(feed_path)
        rss = tree.getroot()
        channel = rss.find("channel")

        title_el = channel.find("title")
        if title_el is not None:
            title_el.text = PODCAST_TITLE

        img_el = channel.find(f"{{{ITUNES_NS}}}image")
        if img_el is not None:
            img_el.set("href", channel_cover_url)

        # Tự động gắn <br/> xuống dòng cho luôn cả 4 tập cũ đã có trong feed.xml
        for old_item in channel.findall("item"):
            desc_el = old_item.find("description")
            if desc_el is not None and desc_el.text:
                desc_el.text = format_show_notes_for_rss(desc_el.text)
    else:
        rss = ET.Element("rss", {"version": "2.0"})
        channel = ET.SubElement(rss, "channel")
        ET.SubElement(channel, "title").text = PODCAST_TITLE
        ET.SubElement(channel, "link").text = PAGES_BASE_URL
        ET.SubElement(channel, "description").text = PODCAST_DESC
        ET.SubElement(channel, "language").text = "en-us"
        ET.SubElement(channel, f"{{{ATOM_NS}}}link", {
            "href": feed_url, "rel": "self", "type": "application/rss+xml"
        })
        ET.SubElement(channel, f"{{{ITUNES_NS}}}author").text = PODCAST_AUTHOR
        ET.SubElement(channel, f"{{{ITUNES_NS}}}explicit").text = "false"
        ET.SubElement(channel, f"{{{ITUNES_NS}}}image", {"href": channel_cover_url})
        owner = ET.SubElement(channel, f"{{{ITUNES_NS}}}owner")
        ET.SubElement(owner, f"{{{ITUNES_NS}}}name").text = PODCAST_AUTHOR
        ET.SubElement(owner, f"{{{ITUNES_NS}}}email").text = PODCAST_EMAIL
        cat = ET.SubElement(channel, f"{{{ITUNES_NS}}}category", {"text": "Society & Culture"})
        ET.SubElement(cat, f"{{{ITUNES_NS}}}category", {"text": "Places & Travel"})
        tree = ET.ElementTree(rss)

    for old_item in list(channel.findall("item")):
        g = old_item.find("guid")
        if g is not None and g.text == episode["guid"]:
            channel.remove(old_item)

    item = ET.Element("item")
    ET.SubElement(item, "title").text = episode["title"]
    ET.SubElement(item, "link").text = episode["link"] or episode["audio_url"]
    ET.SubElement(item, "description").text = format_show_notes_for_rss(episode["description"])
    ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = episode["guid"]
    ET.SubElement(item, "pubDate").text = episode["pub_date"]
    ET.SubElement(item, "enclosure", {
        "url": episode["audio_url"],
        "length": str(episode["file_size"]),
        "type": "audio/mpeg"
    })
    ET.SubElement(item, f"{{{ITUNES_NS}}}duration").text = str(episode["duration_sec"])
    ET.SubElement(item, f"{{{ITUNES_NS}}}explicit").text = "false"
    if episode.get("cover_url"):
        ET.SubElement(item, f"{{{ITUNES_NS}}}image", {"href": episode["cover_url"]})

    first_item_idx = next((i for i, el in enumerate(list(channel)) if el.tag == "item"), len(list(channel)))
    channel.insert(first_item_idx, item)

    ET.indent(tree, space="  ")
    tree.write(feed_path, encoding="utf-8", xml_declaration=True)


def main():
    payload = json.loads(os.environ["PAYLOAD_JSON"])
    try:
        post_id = str(payload.get("post_id") or payload.get("row"))
        title = html.unescape(str(payload.get("title", "Audio Travel Guide")).strip())
        post_url = str(payload.get("url", "")).strip()
        description = html.unescape(str(payload.get("description", "")).strip() or title)
        full_content = str(payload.get("full_content", "")).strip()
        image_url = str(payload.get("image_url", "")).strip()
        print(f"DEBUG image_url nhận từ Sheet: '{image_url}'")

        ensure_channel_cover(CHANNEL_COVER_REL_PATH)

        slug = slugify(title)
        ep_cover_rel = f"covers/{post_id}-{slug}.jpg"
        build_episode_banner(image_url, title, ep_cover_rel)
        ep_cover_url = f"{PAGES_BASE_URL.rstrip('/')}/{ep_cover_rel}"

        blocks = clean_content_for_accessibility(full_content)
        if not blocks:
            raise RuntimeError("Không có nội dung văn bản hợp lệ trong Full_Content.")

        chunks = group_chunks(blocks, max_chars=1400)
        tmp_dir = "tmp_audio"
        audio_items = asyncio.run(synthesize_chunks(title, chunks, tmp_dir))

        mp3_filename = f"{post_id}-{slug}.mp3"
        local_mp3_path = f"tmp_episodes/{mp3_filename}"
        build_final_mp3(audio_items, local_mp3_path, tmp_dir)

        mp3_info = MP3(local_mp3_path)
        duration_sec = int(round(mp3_info.info.length))
        file_size = os.path.getsize(local_mp3_path)

        audio_url = upload_mp3_to_github_release(local_mp3_path, mp3_filename)

        preview_text = " ".join(text for _, text in blocks[:8])[:2500]
        show_notes = description if len(description) >= 600 else f"{description}\n\nHighlights in this episode:\n{preview_text}"
        if post_url and post_url not in show_notes:
            show_notes = f"{show_notes}\n\nRead full article: {post_url}".strip()
        show_notes = show_notes[:3800]

        update_podcast_rss("feed.xml", {
            "guid": f"pointbooking-audio-{post_id}",
            "title": title,
            "link": post_url,
            "description": show_notes,
            "audio_url": audio_url,
            "cover_url": ep_cover_url,
            "file_size": file_size,
            "duration_sec": duration_sec,
            "pub_date": format_datetime(datetime.now(timezone.utc))
        })

        print(f"Created MP3 ({duration_sec}s, {file_size} bytes): {audio_url}")
        notify_sheet(payload, f"PODCAST_DONE ({duration_sec}s)", audio_url)
    except Exception as e:
        print("FAILED:", str(e))
        notify_sheet(payload, f"PODCAST_ERROR: {str(e)[:120]}", "")
        raise


if __name__ == "__main__":
    main()
