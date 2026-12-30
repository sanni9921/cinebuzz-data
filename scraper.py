import os
import re
import json
import time
import urllib.parse
from urllib.parse import urljoin
import requests
from bs4 import BeautifulSoup

# ==================== SETTINGS ====================
# ऑफ़िशियल डोमेन सबसे ऊपर रखे गए हैं
DOMAINS = [
    "https://filmyfly.it",
    "https://filmyfly.net",
    "https://filmyfly.eat",
    "https://filmyfly.ml",
    "https://filmyfly.io",
    "https://kingfilms.org",
]

STATE_FILE = "state.json"

# एक बार में कितने पेज चेक होंगे (0 रखने पर पूरा अनलिमिटेड चलेगा)
MAX_PAGES_PER_RUN = 20

FILES = {
    "movies": "movies.json",
    "web_series": "web_series.json",
    "kdrama": "kdrama.json",
    "anime": "anime.json"
}

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "@allchannel97")
WEBSITE_BASE_URL = "https://sunnisk807325-ship-it.github.io/skcinebuzz/"
# ==================================================

headers = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}


def make_key(title):
    """डुप्लीकेट रोकने के लिए टाइटल से एक साफ़ की बनाएं"""
    return re.sub(r"\s+", " ", str(title or "").strip().lower())


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"next_page": 1, "initial_scan_done": False}


def save_state(state):
    temp_path = STATE_FILE + ".tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(temp_path, STATE_FILE)


def load_all_data():
    """सारी JSON फाइलें लोड करें और title से तेज़ इंडेक्स मैप बनाएं"""
    data = {key: [] for key in FILES}
    index_map = {key: {} for key in FILES}

    for key, filename in FILES.items():
        if os.path.exists(filename):
            try:
                with open(filename, "r", encoding="utf-8") as f:
                    items = json.load(f)
                    if isinstance(items, list):
                        data[key] = items
                        for idx, item in enumerate(items):
                            t_key = make_key(item.get("title", ""))
                            if t_key:
                                index_map[key][t_key] = idx
            except Exception as e:
                print(f"{filename} error: {e}")
    return data, index_map


def save_all_data(data):
    """सुरक्षित सेविंग (temp फाइल के ज़रिए)"""
    for key, filename in FILES.items():
        temp_path = filename + ".tmp"
        with open(temp_path, "w", encoding="utf-8") as f:
            json.dump(data[key], f, ensure_ascii=False, indent=2)
        os.replace(temp_path, filename)


def get_working_page(page_num):
    """सभी ऑफ़िशियल डोमेन में से चालू डोमेन ढूँढकर पेज लोड करें"""
    for domain in DOMAINS:
        url = f"{domain.rstrip('/')}/?page={page_num}"
        try:
            res = requests.get(url, headers=headers, timeout=15)
            res.encoding = "utf-8"
            if res.status_code == 200 and ("row-title" in res.text or "A10" in res.text):
                return domain.rstrip("/"), url, res.text
        except Exception:
            continue
    return None, None, None


def get_img_src(img_tag, base_url=""):
    """src या data-src दोनों से इमेज लिंक निकालें"""
    if not img_tag:
        return ""
    for attr in ["src", "data-src", "data-lazy-src"]:
        val = img_tag.get(attr, "").strip()
        if val and not val.startswith("data:"):
            return urljoin(base_url, val) if base_url else val
    return ""


def send_telegram_post(movie_obj):
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return

    title = movie_obj.get("title", "New Release").strip()
    poster = movie_obj.get("image", "").strip()
    direct_movie_url = f"{WEBSITE_BASE_URL}?movie={urllib.parse.quote(title)}"

    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "caption": title,
        "reply_markup": {
            "inline_keyboard": [
                [{"text": "Watch Offer & Details", "url": direct_movie_url}]
            ]
        }
    }

    try:
        if poster:
            api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendPhoto"
            payload["photo"] = poster
        else:
            api_url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
            payload["text"] = title

        res = requests.post(api_url, json=payload, timeout=15)
        if res.status_code == 200:
            print(f"    [Telegram] Posted: {title}")
        else:
            print(f"    [Telegram] Failed: {res.text}")
    except Exception as e:
        print(f"    [Telegram] Error: {e}")


def detect_target_files(title, categories, language):
    t = title.lower()
    g = " ".join(categories).lower()
    l = language.lower()
    targets = []

    is_web_series = (
        "web series" in g
        or "web series" in t
        or "completed web series" in t
        or bool(re.search(r"\b(s0?\d+|season\s*\d+)\b", t))
    )
    is_korean = "korean" in l or "korean" in t or "k-drama" in g or "k drama" in g
    is_anime = "anime" in g or "japanese anime" in g or "animation" in g or "anime" in t

    if is_web_series:
        targets.append("web_series")
    if is_korean:
        targets.append("kdrama")
    if is_anime:
        targets.append("anime")
    if not targets:
        targets.append("movies")

    return targets


def scrape_linkmake_page(linkmake_url):
    """linkmake.in/view/... पेज से सिर्फ़ डाउनलोड बटन वाले लिंक निकालें (Watch Online छोड़ कर)"""
    result = {"download_links": [], "file_size": ""}
    try:
        res = requests.get(linkmake_url, headers=headers, timeout=15)
        res.encoding = "utf-8"
        if res.status_code != 200:
            return result

        soup = BeautifulSoup(res.text, "html.parser")

        fsize_tag = soup.select_one("div.pt-fsize span")
        if fsize_tag:
            result["file_size"] = fsize_tag.get_text(strip=True)

        for a in soup.select("div.dlink.dl a"):
            # Watch Online (dotplay) वाला बटन पूरी तरह छोड़ दें
            if a.get("id") == "dotplay-watch-link" or "dotplay" in a.get("href", "").lower():
                continue
            if "watch online" in a.get_text(strip=True).lower():
                continue

            href = a.get("href", "").strip()
            if not href:
                continue

            dll_div = a.select_one("div.dll")
            label = dll_div.get_text(strip=True) if dll_div else a.get_text(strip=True)

            size_match = re.search(r"(\d+(?:\.\d+)?\s*(?:MB|GB|Mb|Gb))", label)
            size_str = size_match.group(1) if size_match else ""

            result["download_links"].append({
                "label": label,
                "size": size_str,
                "url": href,
                "class": " ".join(a.get("class", []))
            })

    except Exception as e:
        print(f"  [Error] Linkmake page ({linkmake_url}): {e}")
    return result


def scrape_movie_details(movie_url):
    details = {
        "image": "",
        "screenshots": [],
        "download_links": [],
        "categories": [],
        "info": {}
    }
    try:
        res = requests.get(movie_url, headers=headers, timeout=15)
        res.encoding = "utf-8"
        if res.status_code != 200:
            return details

        soup = BeautifulSoup(res.text, "html.parser")

        # 1. बैनर / बड़ा पोस्टर (div.movie-thumb img.movie-cover)
        poster_img = soup.select_one("div.movie-thumb img.movie-cover, div.movie-thumb img, div.poster img")
        details["image"] = get_img_src(poster_img, movie_url)

        # Fallback: अगर ऊपर से न मिले तो og:image चेक करें
        if not details["image"]:
            og_img = soup.select_one('meta[property="og:image"]')
            if og_img and og_img.get("content", "").strip():
                details["image"] = urljoin(movie_url, og_img["content"].strip())

        # 2. स्क्रीनशॉट (div.showimage.ss img)
        for img in soup.select("div.showimage.ss img, div.ss img"):
            src = get_img_src(img, movie_url)
            if src and src not in details["screenshots"]:
                details["screenshots"].append(src)

        # 3. मूवी जानकारी (Name, Genre, Duration, Language, Size आदि)
        sizes_list = []
        for row in soup.select("div.movie-info div.fname"):
            key_tag = row.select_one("strong")
            val_tag = row.select_one("span")
            if key_tag and val_tag:
                key = key_tag.get_text(strip=True).replace(":", "").strip().lower().replace(" ", "_")
                val = val_tag.get_text(strip=True)
                details["info"][key] = val
                if key == "genre":
                    details["categories"] = [c.strip() for c in val.split(",") if c.strip()]
                if key == "size":
                    sizes_list = [s.strip() for s in val.split("||") if s.strip()]

        # 4. डाउनलोड लिंक (पुराना + नया linkmake.in दोनों सपोर्ट, Watch Online को छोड़कर)
        raw_dl_buttons = soup.select("div.dlbtn a")
        if raw_dl_buttons:
            for idx, a in enumerate(raw_dl_buttons):
                if not a.has_attr("href"):
                    continue
                href = urljoin(movie_url, a["href"].strip())
                label = a.get_text(strip=True)
                if "watch online" in label.lower() or "dotplay" in href.lower():
                    continue
                file_size = sizes_list[idx] if idx < len(sizes_list) else ""

                if "linkmake.in" in href.lower():
                    lm_data = scrape_linkmake_page(href)
                    if lm_data["file_size"] and "size" not in details["info"]:
                        details["info"]["size"] = lm_data["file_size"]

                    if lm_data["download_links"]:
                        details["download_links"].extend(lm_data["download_links"])
                    else:
                        details["download_links"].append({
                            "label": label,
                            "size": file_size,
                            "url": href,
                            "class": " ".join(a.get("class", []))
                        })
                else:
                    details["download_links"].append({
                        "label": label,
                        "size": file_size,
                        "url": href,
                        "class": " ".join(a.get("class", []))
                    })
        else:
            for a in soup.select("div.dlink.dl a"):
                if a.get("id") == "dotplay-watch-link" or "dotplay" in a.get("href", "").lower():
                    continue
                if "watch online" in a.get_text(strip=True).lower():
                    continue
                href = urljoin(movie_url, a.get("href", "").strip())
                if not href:
                    continue
                dll_div = a.select_one("div.dll")
                label = dll_div.get_text(strip=True) if dll_div else a.get_text(strip=True)
                size_match = re.search(r"(\d+(?:\.\d+)?\s*(?:MB|GB|Mb|Gb))", label)
                details["download_links"].append({
                    "label": label,
                    "size": size_match.group(1) if size_match else "",
                    "url": href,
                    "class": " ".join(a.get("class", []))
                })

    except Exception as e:
        print(f"  [Error] Detail page ({movie_url}): {e}")
    return details


def main():
    state = load_state()
    initial_done = state.get("initial_scan_done", False)
    page = 1 if initial_done else state.get("next_page", 1)

    data, index_map = load_all_data()
    new_counts = {key: 0 for key in FILES}

    reached_end = False
    pages_done = 0

    print(f"Mode: {'Full Sync & Smart Update (Top Insert)' if initial_done else 'Initial Full Scan (Bottom Append)'}")
    print(f"Starting from page: {page} | Max pages per run: {MAX_PAGES_PER_RUN if MAX_PAGES_PER_RUN > 0 else 'Unlimited'}")

    while True:
        # मैक्सिमम पेज लिमिट चेक
        if MAX_PAGES_PER_RUN > 0 and pages_done >= MAX_PAGES_PER_RUN:
            print(f"\nBatch limit ({MAX_PAGES_PER_RUN} pages) reached. Saving state safely.")
            break

        print(f"\n=== Checking Page {page} ===")
        active_domain, page_url, html = get_working_page(page)
        if not html:
            print(f"Page {page}: कोई भी ऑफ़िशियल डोमेन काम नहीं कर रहा। Stopping safely.")
            break

        print(f"Active Domain: {active_domain} ({page_url})")
        soup = BeautifulSoup(html, "html.parser")

        cards = soup.select("div.A10") or soup.select("div.row-title")
        if not cards:
            print("No cards found. Reached end.")
            reached_end = True
            break

        added_on_page = 0
        updated_on_page = 0

        for node in cards:
            if "A10" in node.get("class", []):
                card = node
                title_tag = card.select_one("div.row-title")
            else:
                title_tag = node
                card = title_tag.find_parent("div", class_="A10") or title_tag.find_parent("table") or title_tag.find_parent("div")

            if not card or not title_tag:
                continue

            link_tag = card.select_one("a.row-thumb-link") or title_tag.find_parent("a", href=True)
            img_tag = card.select_one("img.row-thumb") or card.select_one("img")
            badge_tag = card.select_one("div.row-badge")

            raw_link = link_tag["href"].strip() if link_tag and link_tag.has_attr("href") else ""
            if not raw_link:
                continue

            link = urljoin(active_domain + "/", raw_link)
            title = title_tag.get_text(strip=True)
            thumb_image = get_img_src(img_tag, active_domain + "/")
            badge = badge_tag.get_text(strip=True) if badge_tag else ""

            extra = scrape_movie_details(link)
            final_image = extra["image"] or thumb_image
            language = extra["info"].get("language", "")
            targets = detect_target_files(title, extra["categories"], language)

            movie_obj = {
                "title": title,
                "category_badge": badge,
                "categories": extra["categories"],
                "target_groups": targets,
                "image": final_image,
                "link": link,
                "screenshots": extra["screenshots"],
                "download_links": extra["download_links"],
                "info": extra["info"]
            }

            t_key = make_key(title)
            is_completely_new = False

            for target in targets:
                if t_key in index_map[target]:
                    idx = index_map[target][t_key]
                    existing = data[target][idx]
                    changed = False

                    for field in ["title", "category_badge", "categories", "image", "link", "screenshots", "download_links", "info"]:
                        new_val = movie_obj.get(field)
                        if new_val and existing.get(field) != new_val:
                            existing[field] = new_val
                            changed = True

                    if changed:
                        updated_on_page += 1
                        print(f"  [Updated] {title} in {target}.json")
                else:
                    if initial_done:
                        insert_pos = new_counts[target]
                        data[target].insert(insert_pos, movie_obj)
                        index_map[target] = {
                            k: (v + 1 if v >= insert_pos else v)
                            for k, v in index_map[target].items()
                        }
                        index_map[target][t_key] = insert_pos
                    else:
                        data[target].append(movie_obj)
                        index_map[target][t_key] = len(data[target]) - 1

                    new_counts[target] += 1
                    added_on_page += 1
                    is_completely_new = True
                    print(f"  [Added] {title} to {target}.json")

            if is_completely_new and initial_done:
                send_telegram_post(movie_obj)

            time.sleep(0.5)

        save_all_data(data)
        pages_done += 1

        next_btn = soup.select_one("div.page a:-soup-contains('Next')")
        if not next_btn:
            print(f"Page {page} complete (Added: {added_on_page}, Updated: {updated_on_page}). All pages finished!")
            reached_end = True
            break

        page += 1
        state["next_page"] = page
        save_state(state)
        print(f"  [Saved] Page {page - 1} done (Added: {added_on_page}, Updated: {updated_on_page}). Next: {page}")

    if reached_end:
        state["initial_scan_done"] = True
        state["next_page"] = 1
    else:
        state["next_page"] = page

    save_state(state)
    save_all_data(data)
    print(f"\nDone! Pages done this run: {pages_done} | Next page: {state['next_page']} | Initial scan done: {state['initial_scan_done']}")


if __name__ == "__main__":
    main()
