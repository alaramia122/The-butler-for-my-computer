"""One-time Google Drive OAuth helper (installed-app loopback flow).

Prereq: your own Google Cloud project -> OAuth client ID type "Desktop app"
(client_id + client_secret), Drive API enabled, scope drive.file is NOT enough
for full inventory — use https://www.googleapis.com/auth/drive.

Run:  python scripts/gdrive_auth.py --client-id XXX --client-secret YYY
Opens a browser, listens on http://localhost:8765 for the redirect, prints the
access/refresh tokens. Paste the access token into the chat:
  fs_cloud connect_token service=gdrive access_token=...
Tokens are stored OS-protected (DPAPI on Windows), never in the repo.
"""

from __future__ import annotations

import argparse
import http.server
import json
import secrets
import urllib.parse
import urllib.request
import webbrowser

SCOPE = "https://www.googleapis.com/auth/drive"
REDIRECT = "http://localhost:8765"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--client-id", required=True)
    ap.add_argument("--client-secret", required=True)
    args = ap.parse_args()

    state = secrets.token_urlsafe(16)
    url = ("https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": args.client_id, "redirect_uri": REDIRECT,
        "response_type": "code", "scope": SCOPE, "state": state,
        "access_type": "offline", "prompt": "consent"}))
    print("Откройте ссылку в браузере:\n" + url)
    try:
        webbrowser.open(url)
    except Exception:
        pass

    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [None])[0] != state:
                self.send_response(400)
                self.end_headers()
                return
            result["code"] = q.get("code", [None])[0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write("Готово — вернитесь в терминал.".encode("utf-8"))

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("localhost", 8765), Handler)
    while "code" not in result:
        srv.handle_request()
    srv.server_close()

    form = urllib.parse.urlencode({
        "client_id": args.client_id, "client_secret": args.client_secret,
        "code": result["code"], "grant_type": "authorization_code",
        "redirect_uri": REDIRECT}).encode()
    with urllib.request.urlopen(
            urllib.request.Request("https://oauth2.googleapis.com/token", data=form),
            timeout=60) as r:
        tok = json.loads(r.read())
    print("\naccess_token:", tok.get("access_token"))
    print("refresh_token:", tok.get("refresh_token"))
    print("\nПередайте access_token агенту: fs_cloud connect_token "
          "service=gdrive access_token=<...>")


if __name__ == "__main__":
    main()
