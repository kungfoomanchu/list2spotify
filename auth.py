#!/usr/bin/env python3
"""Log in to Spotify for list2spotify (Authorization Code + PKCE, no client secret).

    python3 auth.py url CLIENT_ID      print a login link; open it and click Agree
    python3 auth.py exchange URL       paste the 127.0.0.1 address you land on

The token is saved to $SPOTIFY_TOKEN_FILE (default ~/.config/list2spotify/token.json),
outside the repo. Never commit it.
"""
import base64, hashlib, json, os, secrets, sys, time, urllib.parse, urllib.request

TOKEN_FILE = os.environ.get("SPOTIFY_TOKEN_FILE", os.path.expanduser("~/.config/list2spotify/token.json"))
PKCE_FILE = os.path.join(os.path.dirname(TOKEN_FILE), "pkce.json")
REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = "playlist-modify-private playlist-modify-public playlist-read-private"


def private_write(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(obj, f)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("url", "exchange"):
        sys.exit(__doc__)
    cmd, arg = sys.argv[1], sys.argv[2]
    if cmd == "url":
        verifier = secrets.token_urlsafe(64)[:96]
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        private_write(PKCE_FILE, {"client_id": arg, "verifier": verifier})
        print("https://accounts.spotify.com/authorize?" + urllib.parse.urlencode(dict(
            client_id=arg, response_type="code", redirect_uri=REDIRECT,
            code_challenge_method="S256", code_challenge=challenge, scope=SCOPES)))
    else:
        p = json.load(open(PKCE_FILE))
        code = urllib.parse.parse_qs(urllib.parse.urlparse(arg).query)["code"][0] if arg.startswith("http") else arg
        data = urllib.parse.urlencode(dict(grant_type="authorization_code", code=code, redirect_uri=REDIRECT,
                                           client_id=p["client_id"], code_verifier=p["verifier"])).encode()
        t = json.load(urllib.request.urlopen(urllib.request.Request(
            "https://accounts.spotify.com/api/token", data=data,
            headers={"Content-Type": "application/x-www-form-urlencoded"})))
        t.update(client_id=p["client_id"], obtained_at=time.time())
        private_write(TOKEN_FILE, t)
        os.remove(PKCE_FILE)
        print("Logged in. Scopes:", t.get("scope"))
