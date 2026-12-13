import os, json, re, urllib.request, urllib.parse
from datetime import datetime, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_PATH = os.path.join(ROOT, ".env")
DATA_PATH = os.path.join(ROOT, "data.json")

def load_env():
    env = dict(os.environ)
    if os.path.exists(ENV_PATH):
        with open(ENV_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if not env.get(k.strip()):
                    env[k.strip()] = v.strip()
    return env

def http_get_json(url):
    req = urllib.request.Request(url, headers={"User-Agent": "MoonNoirAnalytics/1.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))

def parse_iso_dur(dur):
    m = re.match(r"PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", dur or "")
    if not m:
        return 0, "0:00"
    h, mn, s = int(m.group(1) or 0), int(m.group(2) or 0), int(m.group(3) or 0)
    total = h * 3600 + mn * 60 + s
    if h:
        return total, f"{h}:{mn:02d}:{s:02d}"
    return total, f"{mn}:{s:02d}"

def norm_title(s):
    s = (s or "").lower()
    for a, b in [("á","a"),("é","e"),("í","i"),("ó","o"),("ú","u"),("ñ","n"),("¿",""),("?",""),("¡",""),("!","")]:
        s = s.replace(a, b)
    return re.sub(r"[^a-z0-9 ]+", " ", s).strip()

def sync_youtube(api_key, handle, data):
    q = urllib.parse.urlencode({
        "part": "snippet,statistics,contentDetails",
        "forHandle": handle.lstrip("@"),
        "key": api_key
    })
    ch_res = http_get_json(f"https://www.googleapis.com/youtube/v3/channels?{q}")
    items = ch_res.get("items", [])
    if not items:
        raise RuntimeError(f"Channel not found for handle @{handle}")
    ch = items[0]
    stats = ch["statistics"]
    uploads_pl = ch["contentDetails"]["relatedPlaylists"]["uploads"]

    subs = int(stats.get("subscriberCount", 0))
    total_views = int(stats.get("viewCount", 0))
    video_count = int(stats.get("videoCount", 0))
    print(f"[YouTube LIVE] {ch['snippet']['title']} (@{handle}) | Subs: {subs} | Total Views: {total_views:,} | Videos: {video_count}")

    # Fetch up to 50 latest uploads
    q_pl = urllib.parse.urlencode({
        "part": "contentDetails",
        "playlistId": uploads_pl,
        "maxResults": 50,
        "key": api_key
    })
    pl_res = http_get_json(f"https://www.googleapis.com/youtube/v3/playlistItems?{q_pl}")
    vid_ids = [it["contentDetails"]["videoId"] for it in pl_res.get("items", [])]

    yt_videos = []
    if vid_ids:
        q_v = urllib.parse.urlencode({
            "part": "snippet,statistics,contentDetails",
            "id": ",".join(vid_ids),
            "key": api_key
        })
        v_res = http_get_json(f"https://www.googleapis.com/youtube/v3/videos?{q_v}")
        for it in v_res.get("items", []):
            sn = it["snippet"]
            st = it.get("statistics", {})
            secs, dur_str = parse_iso_dur(it["contentDetails"].get("duration"))
            yt_videos.append({
                "ytId": it["id"],
                "title": sn["title"],
                "date": sn["publishedAt"][:10],
                "secs": secs,
                "durStr": dur_str,
                "isShort": secs <= 95,
                "views": int(st.get("viewCount", 0)),
                "likes": int(st.get("likeCount", 0)),
                "comments": int(st.get("commentCount", 0)),
            })

    # Merge into data.json
    data["channel"]["youtubeSubs"] = subs
    data["channel"]["youtubeTotalViews"] = total_views
    data["channel"]["updatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    existing = data.get("videos", [])
    matched_idx = set()
    for yv in yt_videos:
        yn = norm_title(yv["title"])
        # Match by ytId or fuzzy title/keyword overlap
        best_i = None
        for idx, ex in enumerate(existing):
            if ex.get("ytId") == yv["ytId"]:
                best_i = idx
                break
            en = norm_title(ex.get("title", ""))
            # Keyword check (e.g. canserbero, puccio, kemper, lindsay, alcatraz, marisela, yiya)
            yt_words = set(w for w in yn.split() if len(w) >= 5)
            ex_words = set(w for w in en.split() if len(w) >= 5)
            if (yt_words and ex_words and len(yt_words & ex_words) >= 1 and ex.get("date", "")[:7] == yv["date"][:7]) or yn == en:
                # Distinguish Lindsay promo short vs long-form doc
                ex_is_short = "short" in (ex.get("format", "").lower())
                if ex_is_short == yv["isShort"]:
                    best_i = idx
                    break
        if best_i is not None:
            matched_idx.add(best_i)
            ex = existing[best_i]
            ex["ytId"] = yv["ytId"]
            ex["yt"]["views"] = yv["views"]
            ex["yt"]["likes"] = yv["likes"]
            ex["yt"]["comments"] = yv["comments"]
        else:
            # Add newly published video automatically at the top!
            fmt = f"Short 9:16 · {yv['durStr']}" if yv["isShort"] else f"Largo 16:9 · {yv['durStr']}"
            existing.insert(0, {
                "id": f"yt-{yv['ytId']}",
                "ytId": yv["ytId"],
                "title": yv["title"],
                "format": fmt,
                "era": "True Crime Real",
                "date": yv["date"],
                "status": "NUEVO",
                "yt": {"views": yv["views"], "stayed": None, "avd": None, "likes": yv["likes"], "comments": yv["comments"]},
                "fb": {"views": 0, "shares": 0, "comments": 0, "likes": 0},
                "ig": {"views": 0, "shares": 0, "comments": 0, "likes": 0},
                "notes": "Sincronizado automáticamente vía YouTube Data API v3"
            })

    # Sort videos by date descending
    existing.sort(key=lambda x: x.get("date", ""), reverse=True)
    data["videos"] = existing

    print("\n--- TOP VIDEOS EN VIVO (YouTube Data API v3) ---")
    for yv in yt_videos[:10]:
        kind = "SHORT" if yv["isShort"] else "LARGO"
        print(f"  [{yv['date']}] ({kind} {yv['durStr']}) {yv['views']:>5,} vistas | {yv['likes']:>3} likes | {yv['comments']:>2} com | {yv['title']}")

def sync_meta(token, fb_page_id, ig_user_id, data):
    if not token:
        print("\n[Meta Graph API] Pendiente de configurar META_ACCESS_TOKEN en .env")
        return
    if fb_page_id:
        q = urllib.parse.urlencode({"fields": "followers_count,fan_count,name", "access_token": token})
        fb = http_get_json(f"https://graph.facebook.com/v21.0/{fb_page_id}?{q}")
        if "followers_count" in fb:
            data["channel"]["facebookFollowers"] = int(fb["followers_count"])
            print(f"[Facebook LIVE] {fb.get('name')} | Seguidores: {fb['followers_count']}")
    if ig_user_id:
        q = urllib.parse.urlencode({"fields": "followers_count,username,media_count", "access_token": token})
        ig = http_get_json(f"https://graph.facebook.com/v21.0/{ig_user_id}?{q}")
        if "followers_count" in ig:
            data["channel"]["instagramFollowers"] = int(ig["followers_count"])
            print(f"[Instagram LIVE] @{ig.get('username')} | Seguidores: {ig['followers_count']} | Posts: {ig.get('media_count')}")

def main():
    env = load_env()
    with open(DATA_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)

    yt_key = env.get("YOUTUBE_API_KEY", "")
    yt_handle = env.get("YOUTUBE_HANDLE", "MoonNoirON")
    if yt_key:
        sync_youtube(yt_key, yt_handle, data)

    sync_meta(env.get("META_ACCESS_TOKEN", ""), env.get("FB_PAGE_ID", ""), env.get("IG_USER_ID", ""), data)

    # Refresh audience note summary
    ch = data["channel"]
    ch["audienceNote"] = (
        f"YT {ch.get('youtubeTotalViews', 0):,} vistas ({ch.get('youtubeSubs', 0)} subs) · "
        f"FB {ch.get('facebookFollowers', 0)} seg · IG {ch.get('instagramFollowers', 0)} seg · "
        f"Actualizado {ch.get('updatedAt', '')}"
    )

    with open(DATA_PATH, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"\nOK -> {DATA_PATH} actualizado.")

if __name__ == "__main__":
    main()
