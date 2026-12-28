import os
import re
import json
import time
import urllib.parse
import requests
from bs4 import BeautifulSoup

# ==================== SETTINGS ====================
BASE_URL = "https://kingfilms.org/?page={page}"
STATE_FILE = "state.json"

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
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
}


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
    """सारी JSON फाइलें लोड करें और link से तेज़ इंडेक्स मैप बनाएं"""
    data = {key: [] for key in FILES}
    # index_map[category][link] = list_index
    index_map = {key: {} for key in FILES}

    for key, filename in FILES.items():
        if os.path.exists(filename):
            try:
                with open(filename, "r", encoding="utf-8") as f:
                    items = json.load(f)
                    if isinstance(items, list):
                        data[key] = items
                        for idx, item in enumerate(items):
                            lnk = item.get("link", "").strip()
                            if lnk:
                                index_map[key][lnk] = idx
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


def scrape_movie_details(movie_url):
    details = {"screenshots": [], "download_links": [], "categories": [], "info": {}}
    try:
        res = requests.get(movie_url, headers=headers, timeout=15)
        res.encoding = "utf-8"
        if res.status_code != 200:
            return details

        soup = BeautifulSoup(res.text, "html.parser")

        for img in soup.select("div.showimage.ss img"):
            if img.has_attr("src") and img["src"].strip():
                details["screenshots"].append(img["src"].strip())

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

        for idx, a in enumerate(soup.select("div.dlbtn a")):
            if a.has_attr("href"):
                file_size = sizes_list[idx] if idx < len(sizes_list) else ""
                details["download_links"].append({
                    "label": a.get_text(strip=True),
                    "size": file_size,
                    "url": a["href"].strip(),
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

    print(f"Mode: {'Full Sync & Smart Update (Top Insert)' if initial_done else 'Initial Full Scan (Bottom Append)'}")
    print(f"Starting from page: {page}")

    while True:
        url = BASE_URL.format(page=page)
        print(f"\n=== Checking Page {page}: {url} ===")

        try:
            response = requests.get(url, headers=headers, timeout=15)
            response.encoding = "utf-8"
            if response.status_code != 200:
                print(f"Page {page} failed (Status {response.status_code}). Stopping safely.")
                break
        except Exception as e:
            print(f"Page {page} load error: {e}. Stopping safely.")
            break

        soup = BeautifulSoup(response.text, "html.parser")
        cards = soup.select("div.row-title")
        if not cards:
            print("No cards found. Reached end.")
            reached_end = True
            break

        added_on_page = 0
        updated_on_page = 0

        for title_tag in cards:
            card = title_tag.find_parent("table") or title_tag.find_parent("div")
            if not card:
                continue

            link_tag = card.select_one("a.row-thumb-link") or title_tag.find_parent("a")
            img_tag = card.select_one("img.row-thumb") or card.select_one("img")
            badge_tag = card.select_one("div.row-badge")

            link = link_tag["href"].strip() if link_tag and link_tag.has_attr("href") else ""
            if not link:
                continue

            title = title_tag.get_text(strip=True)
            image = img_tag["src"].strip() if img_tag and img_tag.has_attr("src") else ""
            badge = badge_tag.get_text(strip=True) if badge_tag else ""

            # डिटेल पेज से ताज़ा डेटा लाएं (ताकि अपडेट चेक हो सके)
            extra = scrape_movie_details(link)
            language = extra["info"].get("language", "")
            targets = detect_target_files(title, extra["categories"], language)

            movie_obj = {
                "title": title,
                "category_badge": badge,
                "categories": extra["categories"],
                "target_groups": targets,
                "image": image,
                "link": link,
                "screenshots": extra["screenshots"],
                "download_links": extra["download_links"],
                "info": extra["info"]
            }

            is_completely_new = False

            for target in targets:
                if link in index_map[target]:
                    # पहले से मौजूद है -> चेक करें कि नाम, इमेज, स्क्रीनशॉट या डाउनलोड लिंक बदले हैं या नहीं
                    idx = index_map[target][link]
                    existing = data[target][idx]
                    changed = False

                    for field in ["title", "category_badge", "categories", "image", "screenshots", "download_links", "info"]:
                        new_val = movie_obj.get(field)
                        if new_val and existing.get(field) != new_val:
                            existing[field] = new_val
                            changed = True

                    if changed:
                        updated_on_page += 1
                        print(f"  [Updated] {title} in {target}.json")
                else:
                    # नई या मिसिंग मूवी -> initial_scan_done (true/false) के हिसाब से जोड़ें
                    if initial_done:
                        # true होने पर सबसे ऊपर (Top पर)
                        insert_pos = new_counts[target]
                        data[target].insert(insert_pos, movie_obj)
                        # इंडेक्स शिफ्ट करें
                        index_map[target] = {
                            k: (v + 1 if v >= insert_pos else v)
                            for k, v in index_map[target].items()
                        }
                        index_map[target][link] = insert_pos
                    else:
                        # false होने पर नीचे (Bottom पर)
                        data[target].append(movie_obj)
                        index_map[target][link] = len(data[target]) - 1

                    new_counts[target] += 1
                    added_on_page += 1
                    is_completely_new = True
                    print(f"  [Added] {title} to {target}.json")

            # Telegram पर सिर्फ़ नई मूवी और initial_scan_done = True होने पर ही पोस्ट करें
            if is_completely_new and initial_done:
                send_telegram_post(movie_obj)

            time.sleep(0.5)

        # --- हर 1 पेज पूरा होते ही JSON और state.json तुरंत सेव करें ---
        save_all_data(data)

        next_btn = soup.select_one("div.page a:-soup-contains('Next')")
        if not next_btn:
            print(f"Page {page} complete (Added: {added_on_page}, Updated: {updated_on_page}). All pages finished!")
            reached_end = True
            break

        page += 1
        state["next_page"] = page
        save_state(state)
        print(f"  [Saved] Page {page - 1} done (Added: {added_on_page}, Updated: {updated_on_page}). Next: {page}")

    # आखिरी स्टेट अपडेट
    if reached_end:
        state["initial_scan_done"] = True
        state["next_page"] = 1
    else:
        state["next_page"] = page

    save_state(state)
    save_all_data(data)
    print(f"\nDone! Next page: {state['next_page']} | Initial scan done: {state['initial_scan_done']}")


if __name__ == "__main__":
    main()
