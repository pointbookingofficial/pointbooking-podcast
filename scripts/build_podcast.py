import html
import os
import re
import json
import asyncio
import subprocess
import unicodedata
from datetime import datetime, timezone
from email.utils import format_datetime
import xml.etree.ElementTree as ET
import requests
import edge_tts
from bs4 import BeautifulSoup
from mutagen.mp3 import MP3

# =======================================================
# CẤU HÌNH KÊNH PODCAST CỦA BẠN (SỬA CHO ĐÚNG TÊN GITHUB)
# =======================================================
PAGES_BASE_URL = "https://TEN_GITHUB_CUA_BAN.github.io/pointbooking-podcast"
PODCAST_TITLE = "Point Booking Travel Audio Guides"
PODCAST_AUTHOR = "Point Booking Official"
PODCAST_EMAIL = "contact@pointbookingofficial.com"  # Email quản trị RSS (Apple Podcasts yêu cầu)
PODCAST_DESC = "Accessible audio travel guides for Da Nang, Hoi An, and Central Vietnam."
VOICE_NAME = "en-US-AvaNeural"  # Hoặc "en-US-AndrewNeural" (giọng Nam)
VOICE_RATE = "-5%"              # Hơi chậm nhẹ cho người khiếm thị dễ nghe
MP3_BITRATE = "64k"             # Giọng nói mono 64k cực nhẹ (~2.3MB / 5 phút), vẫn trong vắt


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


def is_heading_line(line):
    """Tự nhận diện đề mục ngay trên văn bản thuần (không cần thẻ HTML)."""
    s = line.strip()
    if not s or len(s) > 110:
        return False
    # 1. Dạng đánh số mục: "1. What Is Christmas..." hoặc "2) Best Places..."
    if re.match(r"^\d+[\.\)]\s+\S", s):
        return True
    # 2. Câu hỏi ngắn làm tiêu đề mục
    if s.endswith("?") and len(s.split()) <= 15:
        return True
    # 3. Dòng tiêu đề ngắn (<= 12 từ) không kết thúc bằng dấu chấm/phẩy/hai chấm
    if len(s.split()) <= 12 and s[-1] not in ".,;:!":
        return True
    return False


def clean_content_for_accessibility(raw_content):
    """Tách rõ từng khối ('heading' hoặc 'body') từ cả HTML lẫn văn bản thuần."""
    if not raw_content:
        return []

    raw_items = []  # list of (kind, text)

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
    """Tách riêng Heading (để nhấn giọng + nghỉ rõ), chỉ gom các đoạn Body liền kề."""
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


async def synthesize_chunks(title, chunks, tmp_dir):
    os.makedirs(tmp_dir, exist_ok=True)
    audio_files = []

    # 1. Đọc Tiêu đề bài viết (chậm rõ, cao độ ấm, nghỉ 0.8s)
    title_text = title.strip()
    if title_text and title_text[-1] not in ".!?":
        title_text += "."
    title_mp3 = os.path.join(tmp_dir, "part_000_title.mp3")
    await edge_tts.Communicate(title_text, VOICE_NAME, rate="-8%", pitch="+2Hz").save(title_mp3)
    audio_files.append(("speech", title_mp3, 0.8))

    # 2. Đọc lần lượt Đề mục và Nội dung với tốc độ & khoảng nghỉ riêng
    for idx, (kind, text) in enumerate(chunks, start=1):
        out_mp3 = os.path.join(tmp_dir, f"part_{idx:03d}.mp3")
        if kind == "heading":
            # Đề mục: đọc chậm hơn nhẹ (-9%) + nâng nhẹ tông (+2Hz) cho nổi bật, nghỉ 0.55s sau đề mục
            await edge_tts.Communicate(text, VOICE_NAME, rate="-9%", pitch="+2Hz").save(out_mp3)
            audio_files.append(("speech", out_mp3, 0.55))
        else:
            # Nội dung chính: tốc độ tự nhiên dễ nghe (-4%), nghỉ 0.4s
            await edge_tts.Communicate(text, VOICE_NAME, rate="-4%", pitch="+0Hz").save(out_mp3)
            audio_files.append(("speech", out_mp3, 0.4))

    return audio_files


def build_final_mp3(audio_items, output_mp3, tmp_dir):
    """Chuyển sang WAV đồng nhất + chèn khoảng nghỉ + nén 1 lần ra MP3 64kbps mono siêu nhẹ."""
    concat_list_path = os.path.join(tmp_dir, "concat.txt")
    wav_entries = []

    for idx, (_, mp3_path, pause_sec) in enumerate(audio_items):
        wav_path = os.path.join(tmp_dir, f"norm_{idx:03d}.wav")
        subprocess.run([
            "ffmpeg", "-y", "-i", mp3_path,
            "-ar", "24000", "-ac", "1", wav_path
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wav_entries.append(os.path.abspath(wav_path))

        # Tạo file khoảng nghỉ (silence)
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


def update_podcast_rss(feed_path, episode):
    """Tạo mới hoặc cập nhật tập mới lên đầu file feed.xml chuẩn Spotify & Apple Podcasts."""
    ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"
    ATOM_NS = "http://www.w3.org/2005/Atom"
    ET.register_namespace("itunes", ITUNES_NS)
    ET.register_namespace("atom", ATOM_NS)

    feed_url = f"{PAGES_BASE_URL.rstrip('/')}/feed.xml"
    cover_url = f"{PAGES_BASE_URL.rstrip('/')}/cover.jpg"

    if os.path.exists(feed_path):
        tree = ET.parse(feed_path)
        rss = tree.getroot()
        channel = rss.find("channel")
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
        ET.SubElement(channel, f"{{{ITUNES_NS}}}image", {"href": cover_url})
        owner = ET.SubElement(channel, f"{{{ITUNES_NS}}}owner")
        ET.SubElement(owner, f"{{{ITUNES_NS}}}name").text = PODCAST_AUTHOR
        ET.SubElement(owner, f"{{{ITUNES_NS}}}email").text = PODCAST_EMAIL
        cat = ET.SubElement(channel, f"{{{ITUNES_NS}}}category", {"text": "Society & Culture"})
        ET.SubElement(cat, f"{{{ITUNES_NS}}}category", {"text": "Places & Travel"})
        tree = ET.ElementTree(rss)

    # Xóa item cũ nếu trùng GUID (để cập nhật lại sạch)
    for old_item in list(channel.findall("item")):
        g = old_item.find("guid")
        if g is not None and g.text == episode["guid"]:
            channel.remove(old_item)

    item = ET.Element("item")
    ET.SubElement(item, "title").text = episode["title"]
    ET.SubElement(item, "link").text = episode["link"] or episode["audio_url"]
    ET.SubElement(item, "description").text = episode["description"]
    ET.SubElement(item, "guid", {"isPermaLink": "false"}).text = episode["guid"]
    ET.SubElement(item, "pubDate").text = episode["pub_date"]
    ET.SubElement(item, "enclosure", {
        "url": episode["audio_url"],
        "length": str(episode["file_size"]),
        "type": "audio/mpeg"
    })
    ET.SubElement(item, f"{{{ITUNES_NS}}}duration").text = str(episode["duration_sec"])
    ET.SubElement(item, f"{{{ITUNES_NS}}}explicit").text = "false"

    # Chèn tập mới ngay sau phần thông tin channel (trên cùng danh sách item)
    first_item_idx = next((i for i, el in enumerate(list(channel)) if el.tag == "item"), len(list(channel)))
    channel.insert(first_item_idx, item)

    ET.indent(tree, space="  ")
    tree.write(feed_path, encoding="utf-8", xml_declaration=True)


def main():
    payload = json.loads(os.environ["PAYLOAD_JSON"])
    try:
        post_id = str(payload.get("post_id") or payload.get("row"))
        title = str(payload.get("title", "Audio Travel Guide")).strip()
        post_url = str(payload.get("url", "")).strip()
        description = str(payload.get("description", "")).strip() or title
        full_content = str(payload.get("full_content", "")).strip()

        blocks = clean_content_for_accessibility(full_content)
        if not blocks:
            raise RuntimeError("Không có nội dung văn bản hợp lệ trong Full_Content.")

        chunks = group_chunks(blocks, max_chars=1400)
        tmp_dir = "tmp_audio"
        audio_items = asyncio.run(synthesize_chunks(title, chunks, tmp_dir))

        slug = slugify(title)
        mp3_rel_path = f"episodes/{post_id}-{slug}.mp3"
        build_final_mp3(audio_items, mp3_rel_path, tmp_dir)

        mp3_info = MP3(mp3_rel_path)
        duration_sec = int(round(mp3_info.info.length))
        file_size = os.path.getsize(mp3_rel_path)
        audio_url = f"{PAGES_BASE_URL.rstrip('/')}/{mp3_rel_path}"

        show_notes = description
        if post_url and post_url not in show_notes:
            show_notes = f"{show_notes}\n\nRead original article: {post_url}".strip()

        update_podcast_rss("feed.xml", {
            "guid": f"pointbooking-audio-{post_id}",
            "title": title,
            "link": post_url,
            "description": show_notes,
            "audio_url": audio_url,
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
