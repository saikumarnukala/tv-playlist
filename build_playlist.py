#!/usr/bin/env python3
"""Build one M3U for Kodi (IPTV Simple): Telugu, Cricket, Cartoons, Anime, Movies.

Sources: iptv-org/iptv (main), Free-TV/IPTV (hand-checked) and Pluto TV (via
OwnerPlugins/pluto-tv-m3u). Every stream is tested down to a real video segment;
dead ones are dropped, except channels that only play from other countries
(geo-blocked, Pluto TV, Samsung TV Plus), which are kept and marked "(VPN)". Usage: python3 build_playlist.py [output.m3u]
"""
import concurrent.futures as cf
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://iptv-org.github.io/iptv/"
FREE_TV = "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8"
UA = "Mozilla/5.0 (Linux; Android 11) TiviMate"

GROUPS = [  # (group name, iptv-org playlist, Free-TV name pattern)
    ("Telugu", "languages/tel.m3u", r"telugu"),
    ("Cricket", "categories/sports.m3u", r"cricket|willow"),
    ("Cartoons", "categories/kids.m3u",
     r"kids|cartoon|junior|toon|baby|nick|disney|boomerang|pogo|kika|clan tve|gulli|piwi|yoyo|rai gulp|frisbee|jim ?jam|duck ?tv|minimax|teletoon|zouzou"),
    ("Anime & Animation", "categories/animation.m3u", r"anime|animax|crunchyroll|manga"),
    ("Movies", "categories/movies.m3u",
     r"movie|cinema|film|kino|cine|hollywood|bollywood|iris|paramount|warner|western"),
]
# Third source: Pluto TV (official free service) channel lists, auto-updated by OwnerPlugins/pluto-tv-m3u.
# Their links carry short-lived keys, so each channel is rewritten to the jmp2.uk redirector (as iptv-org
# does), which fetches a fresh key on every play.
PLUTO = "https://raw.githubusercontent.com/OwnerPlugins/pluto-tv-m3u/main/pluto-live-{}.m3u"
PLUTO_REGIONS = ["US", "GB"]
PLUTO_GROUPS = {"Movies": "Movies", "Westerns": "Movies", "Sci-Fi": "Movies", "Sci-Fi & Fantasy": "Movies",
                "Kids": "Cartoons", "Anime": "Anime & Animation"}

# Telugu channels that iptv-org files under India but without the Telugu language tag.
TELUGU_EXTRA = re.compile(r"gemini|\bmaa\b|star maa|zee telugu|zee cinemalu|\betv\b|telugu", re.I)
CRICKET_NAME = re.compile(r"cricket|willow|ptv sports|a sports|ten sports|t sports|gtv|star sports|"
                          r"sony (ten|sports)|dd sports|ssc|supersport|fox cricket|sky sports cricket", re.I)
CRICKET_COUNTRY = re.compile(r"\.(in|pk|lk|bd|af|au|nz|za)(@|$)")
ATTR = re.compile(r'([a-z-]+)="([^"]*)"')


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read().decode("utf-8", "replace").replace("\r", "")


def parse(text):
    out, cur = [], None
    for line in (l.strip() for l in text.split("\n")):
        if line.startswith("#EXTINF"):
            attrs = dict(ATTR.findall(line))
            cur = {"name": line.rsplit(",", 1)[-1].strip(), "logo": attrs.get("tvg-logo", ""),
                   "id": attrs.get("tvg-id", ""), "group": attrs.get("group-title", ""),
                   "ua": attrs.get("http-user-agent", ""), "ref": attrs.get("http-referrer", "")}
        elif cur and line.startswith("#EXTVLCOPT:http-user-agent="):
            cur["ua"] = line.split("=", 1)[1]
        elif cur and line.startswith("#EXTVLCOPT:http-referrer="):
            cur["ref"] = line.split("=", 1)[1]
        elif cur and line and not line.startswith("#"):
            cur["url"] = line
            out.append(cur)
            cur = None
    return out


def clean(name):
    name = re.sub(r"\s*\[[^]]*]", "", name)
    name = re.sub(r"\s*\(\d+p\)", "", name)
    return re.sub(r"[ⓈⒼⓎⒸⓂⓅⒻ]", "", name).strip()


# Set KEEP_COUNTRIES=in when building outside India (e.g. on GitHub's US servers): channels from
# those countries are kept even if they don't answer there, since they may block foreign servers.
KEEP_COUNTRIES = {c.strip().lower() for c in os.environ.get("KEEP_COUNTRIES", "").split(",") if c.strip()}


def keep_anyway(e):
    m = re.search(r"\.([a-z]{2})(@|$)", e["id"].lower())
    return bool(m and m.group(1) in KEEP_COUNTRIES)


def needs_vpn(e):
    u = e["url"].lower()
    return "[Geo-blocked]" in e["name"] or "Ⓖ" in e["name"] or "pluto.tv" in u or "jmp2.uk" in u or "samsung" in u


def works(e):
    """'ok' if the stream really delivers video (follows HLS playlists down to a media segment),
    'dead' if the server says it is gone (404/410, empty playlist), 'blocked' if unreachable here."""
    headers = {"User-Agent": e["ua"] or UA}
    if e["ref"]:
        headers["Referer"] = e["ref"]
    url = e["url"]
    try:
        for _ in range(3):  # master playlist -> media playlist -> segment
            with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=8) as r:
                head = r.read(65536)
                final = r.geturl()
            if not head.lstrip().startswith(b"#EXTM3U"):
                return "ok" if head else "dead"  # a media segment or a non-HLS stream
            lines = [l.strip() for l in head.decode("utf-8", "replace").splitlines()]
            nxt = next((l for l in lines if l and not l.startswith("#")), None)
            if nxt is None:
                return "dead"
            url = urllib.parse.urljoin(final, nxt)
        return "ok"
    except urllib.error.HTTPError as ex:
        return "dead" if ex.code in (404, 410) else "blocked"
    except Exception:
        return "blocked"


def main(out_path):
    seen_urls, seen_names, by_group = set(), set(), []
    for gname, path, _ in GROUPS:
        items = []
        for e in parse(fetch(BASE + path)):
            if e["url"] in seen_urls:
                continue
            if gname == "Cricket" and not (CRICKET_NAME.search(e["name"] + " " + e["id"])
                                           or CRICKET_COUNTRY.search(e["id"].lower())):
                continue
            seen_urls.add(e["url"])
            seen_names.add((gname, clean(e["name"]).lower()))
            items.append(e)
        by_group.append(items)

    # Extra Telugu channels from India's full list (e.g. Sun Gemini, tagged only "General").
    try:
        for e in parse(fetch(BASE + "countries/in.m3u")):
            if e["url"] not in seen_urls and TELUGU_EXTRA.search(e["name"]):
                key = ("Telugu", clean(e["name"]).lower())
                if key not in seen_names:
                    seen_urls.add(e["url"])
                    seen_names.add(key)
                    by_group[0].append(e)
    except Exception as ex:
        print("India list skipped:", ex)

    try:
        for e in parse(fetch(FREE_TV)):
            if "Ⓨ" in e["name"] or e["group"].startswith("VOD"):
                continue
            for gi, (gname, _, pat) in enumerate(GROUPS):
                if re.search(pat, e["name"], re.I):
                    key = (gname, clean(e["name"]).lower())
                    if e["url"] not in seen_urls and key not in seen_names:
                        seen_urls.add(e["url"])
                        seen_names.add(key)
                        by_group[gi].append(e)
                    break
    except Exception as ex:
        print("Free-TV skipped:", ex)

    # Pluto TV movie, kids and anime channels.
    group_index = {g[0]: i for i, g in enumerate(GROUPS)}
    for region in PLUTO_REGIONS:
        try:
            for e in parse(fetch(PLUTO.format(region))):
                target = PLUTO_GROUPS.get(e["group"])
                if not target or not re.fullmatch(r"[0-9a-f]{24}", e["id"]):
                    continue
                e["url"] = f"https://jmp2.uk/plu-{e['id']}.m3u8"
                key = (target, clean(e["name"]).lower())
                if e["url"] not in seen_urls and key not in seen_names:
                    seen_urls.add(e["url"])
                    seen_names.add(key)
                    by_group[group_index[target]].append(e)
        except Exception as ex:
            print(f"Pluto {region} skipped:", ex)

    lines, total = ['#EXTM3U'], 0
    with cf.ThreadPoolExecutor(48) as pool:
        for (gname, _, _), items in zip(GROUPS, by_group):
            ok = list(pool.map(works, items))
            good = [e for e, w in zip(items, ok)
                    if w == "ok" or (w == "blocked" and keep_anyway(e) and not needs_vpn(e))]
            vpn = [e for e, w in zip(items, ok) if w != "ok" and needs_vpn(e)]
            print(f"{gname}: {len(good)} working + {len(vpn)} VPN (of {len(items)})")
            for e in good + vpn:
                name = clean(e["name"]) + (" (VPN)" if e in vpn else "")
                lines.append(f'#EXTINF:-1 tvg-id="{e["id"]}" tvg-logo="{e["logo"]}" group-title="{gname}",{name}')
                if e["ua"]:
                    lines.append(f'#EXTVLCOPT:http-user-agent={e["ua"]}')
                if e["ref"]:
                    lines.append(f'#EXTVLCOPT:http-referrer={e["ref"]}')
                lines.append(e["url"])
                total += 1
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"Total: {total} channels -> {out_path}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "world.m3u")
