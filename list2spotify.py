#!/usr/bin/env python3
"""Turn a list of albums into a Spotify playlist.

Input: a TSV file, one album per line:
    artist <TAB> album [<TAB> section [<TAB> spotify_album_id [<TAB> disc]]]
  - section: optional label (e.g. "main", "classical"); sections are kept in the
    order they first appear, so put the ones you want last at the bottom.
  - spotify_album_id: optional manual override when search picks wrong.
  - disc: optional disc number; only that disc's tracks are added.

Commands:
    match INPUT.tsv OUTPUT.tsv     search Spotify for every album
    checklist RESULTS.tsv OUT.md "Title"
                                   write a markdown checklist with Spotify links
    build RESULTS.tsv "Playlist name" [--public] [--description TEXT] [--into PLAYLIST_ID]
                                   create a NEW playlist and add every track of
                                   every FOUND album (CHECK/NOT_FOUND are skipped).
                                   --into resumes an interrupted build of the same list.
    topup RESULTS.tsv PLAYLIST_ID [--dry-run]
                                   append FOUND albums the playlist doesn't have yet,
                                   for source lists that keep growing.

Safety: this program only creates playlists and adds tracks. It contains no
code that deletes, unfollows, or removes anything, and `build` refuses to run if
a playlist with the same name already exists.

Auth: token JSON (from auth.py) at $SPOTIFY_TOKEN_FILE.
"""
import csv, difflib, json, os, re, sys, time, unicodedata, urllib.error, urllib.parse, urllib.request

API = "https://api.spotify.com/v1"
TOKEN_FILE = os.environ.get("SPOTIFY_TOKEN_FILE", os.path.expanduser("~/.config/list2spotify/token.json"))
EDITION = re.compile(r"\b(deluxe|expanded|super|bonus|anniversary|remaster(ed)?|special edition|collector'?s|tour edition|complete edition)\b", re.I)
VARIANT = re.compile(r"\b(instrumentals?|a ?cappella|sped up|slowed|karaoke|clean)\b", re.I)


# ---------------------------------------------------------------- auth / http
def _token():
    t = json.load(open(TOKEN_FILE))
    if time.time() > t.get("obtained_at", 0) + t.get("expires_in", 3600) - 120:
        data = urllib.parse.urlencode({"grant_type": "refresh_token", "refresh_token": t["refresh_token"],
                                       "client_id": t["client_id"]}).encode()
        r = json.load(urllib.request.urlopen(urllib.request.Request(
            "https://accounts.spotify.com/api/token", data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"})))
        t.update(r)
        t["obtained_at"] = time.time()
        with open(TOKEN_FILE, "w") as f:
            json.dump(t, f)
        os.chmod(TOKEN_FILE, 0o600)
    elif "obtained_at" not in t:
        t["obtained_at"] = time.time()
        with open(TOKEN_FILE, "w") as f:
            json.dump(t, f)
    return t["access_token"]


def call(method, path, body=None, params=None):
    # No DELETE ever. PUT is allowed only to change a playlist's own details (name/visibility).
    assert method in ("GET", "POST") or (method == "PUT" and re.fullmatch(r"/playlists/\w+", path)), \
        "only GET/POST (and PUT on playlist details) are allowed; nothing is ever deleted"
    url = path if path.startswith("http") else API + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    for attempt in range(6):
        req = urllib.request.Request(url, method=method,
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": "Bearer " + _token(),
                                              "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                raw = r.read()
                return json.loads(raw) if raw else {}
        except urllib.error.HTTPError as e:
            if e.code == 429 or e.code >= 500:
                time.sleep(int(e.headers.get("Retry-After", 2 ** attempt)))
                continue
            raise RuntimeError(f"{method} {url} -> {e.code}: {e.read().decode()[:300]}")
    raise RuntimeError(f"{method} {url} kept failing")


# ---------------------------------------------------------------- matching
def norm(s):
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    s = s.replace("&", " and ").replace("$", "s")
    s = re.sub(r"[\[\(].*?[\]\)]", " ", s) if len(re.sub(r"[\[\(].*?[\]\)]", "", s).strip()) > 2 else s
    return " ".join(re.sub(r"[^a-z0-9 ]", " ", s).split())


def sim(a, b):
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def score(want_artist, want_album, cand):
    name = cand["name"]
    title = max(sim(want_album, name), sim(want_album, EDITION.sub("", name)))
    if ":" in want_album:  # match either half of "Composer: Work" / "Title: Subtitle"
        for part in want_album.split(":", 1):
            if len(norm(part)) > 8:  # short generic halves only count via similarity
                title = max(title, sim(part, name) - 0.05,
                            0.9 if len(norm(part)) > 20 and norm(part) in norm(name) else 0)
    if norm(want_album) and norm(want_album) in norm(name):
        title = max(title, 0.92)
    want_artists = [a.strip() for a in re.split(r"\s*/\s*|,", want_artist) if a.strip()]
    cand_artists = [a["name"] for a in cand["artists"]]
    artist_ok = any(sim(w, c) > 0.85 or norm(c) in norm(w) or norm(w) in norm(c)
                    for w in want_artists for c in cand_artists if norm(c) and norm(w))
    # names made only of symbols or non-Latin letters (e.g. "@") normalize to nothing; compare them as written
    if not artist_ok:
        artist_ok = any(not norm(w) and w.casefold() == c.casefold() for w in want_artists for c in cand_artists)
    # classical: album artist is often the composer, who is named in the title
    if not artist_ok:
        artist_ok = any(norm(c).split()[-1] in norm(want_album).split() for c in cand_artists if norm(c))
    s = title
    if EDITION.search(name) and not EDITION.search(want_album):
        s -= 0.08          # prefer the standard edition over deluxe etc.
    if VARIANT.search(name) and not VARIANT.search(want_album):
        s -= 0.15
    if cand.get("album_type") == "single" and cand.get("total_tracks", 99) < 5:
        s -= 0.1
    year = cand.get("release_date", "")[:4]
    s += {"2026": 0.05, "2025": 0.02}.get(year, 0)
    return s, title, artist_ok


def find_album(artist, album):
    primary = re.split(r"\s*/\s*", artist)[0]
    queries = [f'album:"{album}" artist:"{primary}"', f"{primary} {album}", f'album:"{album}"']
    if ":" in album:  # "Composer: Work" or "Title: Subtitle" -> try each half
        head, tail = [p.strip() for p in album.split(":", 1)]
        queries += [f"{tail} {primary}", f"{head} {primary}", tail]
    seen, cands = set(), []
    for q in queries:
        for a in call("GET", "/search", params={"q": q, "type": "album", "limit": 10})["albums"]["items"]:
            if a and a["id"] not in seen:
                seen.add(a["id"])
                cands.append(a)
        if any(score(artist, album, c)[1] > 0.9 and score(artist, album, c)[2] for c in cands):
            break
    ranked = sorted(cands, key=lambda c: -score(artist, album, c)[0])
    for c in ranked:
        s, title, ok = score(artist, album, c)
        if ok and title >= 0.9:
            return "FOUND", c
        if (ok and title >= 0.7) or title >= 0.95:
            return "CHECK", c
    return "NOT_FOUND", None


def cmd_match(inp, out):
    rows = [r for r in csv.reader(open(inp, encoding="utf-8"), delimiter="\t") if r and r[0].strip()]
    res = []
    for r in rows:
        artist, album = r[0], r[1]
        section = r[2] if len(r) > 2 and r[2] else "main"
        override = r[3] if len(r) > 3 and r[3] else ""
        disc = r[4].strip() if len(r) > 4 else ""
        if override:
            c = call("GET", f"/albums/{override}")
            status = "FOUND"
        else:
            status, c = find_album(artist, album)
        row = [artist, album, section, status]
        if c:
            row += [c["id"], c["name"], ", ".join(a["name"] for a in c["artists"]),
                    c.get("release_date", ""), str(c.get("total_tracks", "")), c["external_urls"]["spotify"], disc]
        res.append(row)
        print(f"{status:9} {artist} — {album}" + (f"  =>  {row[5]} ({row[7]})" if c else ""), flush=True)
    with open(out, "w", encoding="utf-8", newline="") as f:
        f.write("\t".join(["artist", "album", "section", "status", "album_id", "spotify_name",
                           "spotify_artists", "release_date", "tracks", "url", "disc"]) + "\n")
        csv.writer(f, delimiter="\t", lineterminator="\n").writerows(res)


# ---------------------------------------------------------------- playlist
def album_tracks(album_id, disc=None):
    uris, url = [], f"{API}/albums/{album_id}/tracks?limit=50"
    while url:
        page = call("GET", url)
        uris += [t["uri"] for t in page["items"] if not disc or t["disc_number"] == int(disc)]
        url = page.get("next")
    return uris


def playlist_uris(pid):
    uris, url = [], f"{API}/playlists/{pid}/items?limit=100&fields=next,items(track(uri),item(uri))"
    while url:
        page = call("GET", url)
        uris += [(it.get("item") or it.get("track") or {}).get("uri") for it in page["items"]]
        url = page.get("next")
    return uris


def cmd_build(results, name, public=False, into=None, description=None):
    rows = list(csv.DictReader(open(results, encoding="utf-8"), delimiter="\t"))
    sections = list(dict.fromkeys(r["section"] for r in rows))
    uris = []
    for sec in sections:
        for r in rows:
            if r["section"] == sec and r["status"] == "FOUND":
                uris += album_tracks(r["album_id"], r.get("disc"))
    skipped = [f'{r["artist"]} — {r["album"]} ({r["status"]})' for r in rows if r["status"] != "FOUND"]
    if into:
        # resume an interrupted build: the playlist must already hold a prefix of this exact list
        pid = into
        have = playlist_uris(pid)
        if have != uris[:len(have)]:
            sys.exit("That playlist's contents don't match the start of this list; refusing to add. Nothing was changed.")
        uris = uris[len(have):]
        print(f"Resuming: {len(have)} tracks already there, adding {len(uris)}.")
    else:
        # refuse to touch an existing playlist with this name
        url = f"{API}/me/playlists?limit=50"
        while url:
            page = call("GET", url)
            if any(p and p["name"] == name for p in page["items"]):
                sys.exit(f"A playlist named {name!r} already exists; pick another name. Nothing was changed.")
            url = page.get("next")
        pid = call("POST", "/me/playlists", {"name": name, "public": public, "description": description or
                   f"{sum(r['status'] == 'FOUND' for r in rows)} albums. Made with list2spotify."})["id"]
    # Spotify sometimes ignores "public" on create, so set it explicitly
    call("PUT", f"/playlists/{pid}", {"public": public})
    for i in range(0, len(uris), 100):
        call("POST", f"/playlists/{pid}/items", {"uris": uris[i:i + 100]})
        print(f"  added {min(i + 100, len(uris))}/{len(uris)}", flush=True)
    print(f"Done: https://open.spotify.com/playlist/{pid}")
    if skipped:
        print("Skipped:\n  " + "\n  ".join(skipped))


def playlist_albums(pid):
    """Return {album_id: (name, [artist names])} for everything in the playlist, and its track URIs."""
    albums, uris = {}, set()
    want = "uri,album(id,name,artists(name))"
    url = f"{API}/playlists/{pid}/items?limit=100&fields=next,items(track({want}),item({want}))"
    while url:
        page = call("GET", url)
        for it in page["items"]:
            t = it.get("item") or it.get("track") or {}
            uris.add(t.get("uri"))
            a = t.get("album") or {}
            if a.get("id"):
                albums[a["id"]] = (a["name"], [x["name"] for x in a.get("artists", [])])
        url = page.get("next")
    return albums, uris


def cmd_topup(results, pid, dry_run=False):
    """Append FOUND albums the playlist doesn't have yet. Never removes or reorders."""
    rows = list(csv.DictReader(open(results, encoding="utf-8"), delimiter="\t"))
    albums, have = playlist_albums(pid)
    # compare names too, so another edition of an album already there isn't added again
    names = {(norm(EDITION.sub("", n)), norm(a)) for n, artists in albums.values() for a in artists}
    new = []
    for r in rows:
        if r["status"] != "FOUND" or r["album_id"] in albums:
            continue
        title = norm(EDITION.sub("", r["spotify_name"]))
        if any((title, norm(a)) in names for a in r["spotify_artists"].split(", ")):
            continue
        uris = [u for u in album_tracks(r["album_id"], r.get("disc")) if u not in have]
        if uris:
            new.append((r, uris))
    for r, uris in new:
        print(f'{"would add" if dry_run else "adding"}: {r["artist"]} — {r["album"]} ({len(uris)} tracks)', flush=True)
        if not dry_run:
            for i in range(0, len(uris), 100):
                call("POST", f"/playlists/{pid}/items", {"uris": uris[i:i + 100]})
    print(f"{len(new)} new album(s). https://open.spotify.com/playlist/{pid}")
    skipped = [f'{r["artist"]} — {r["album"]} ({r["status"]})' for r in rows if r["status"] != "FOUND"]
    if skipped:
        print("Skipped:\n  " + "\n  ".join(skipped))


def cmd_checklist(results, out, title):
    rows = list(csv.DictReader(open(results, encoding="utf-8"), delimiter="\t"))
    lines = [f"# {title}\n"]
    for sec in dict.fromkeys(r["section"] for r in rows):
        rs = [r for r in rows if r["section"] == sec]
        lines.append(f"## {'Main list' if sec == 'main' else sec} ({len(rs)})\n")
        for r in rs:
            tail = f"[Spotify]({r['url']})" if r["status"] != "NOT_FOUND" else "not found"
            if r["status"] == "CHECK":
                tail += f" — check: Spotify has \"{r['spotify_name']}\""
            lines.append(f"- [ ] {r['artist']} — *{r['album']}* — {tail}")
        lines.append("")
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


if __name__ == "__main__":
    a = sys.argv[1:]
    if a[:1] == ["match"] and len(a) == 3:
        cmd_match(a[1], a[2])
    elif a[:1] == ["build"] and len(a) >= 3:
        into = a[a.index("--into") + 1] if "--into" in a else None
        desc = a[a.index("--description") + 1] if "--description" in a else None
        cmd_build(a[1], a[2], public="--public" in a, into=into, description=desc)
    elif a[:1] == ["topup"] and len(a) >= 3:
        cmd_topup(a[1], a[2], dry_run="--dry-run" in a)
    elif a[:1] == ["checklist"] and len(a) == 4:
        cmd_checklist(a[1], a[2], a[3])
    else:
        sys.exit(__doc__)
