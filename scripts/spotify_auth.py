"""
One-time Spotify OAuth setup — get SPOTIFY_REFRESH_TOKEN.

Before running:
1. Open https://developer.spotify.com/dashboard
2. Your app → Settings → Redirect URIs → add:
   http://127.0.0.1:8888/callback
3. Save

Then run:
   python scripts/spotify_auth.py

Copy the refresh_token into .env as SPOTIFY_REFRESH_TOKEN=
"""

import os
import sys
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import httpx

# Load .env from project root
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

CLIENT_ID = os.getenv("SPOTIFY_CLIENT_ID", "")
CLIENT_SECRET = os.getenv("SPOTIFY_CLIENT_SECRET", "")
REDIRECT_URI = "http://127.0.0.1:8888/callback"
# playlist-read-public does NOT exist in Spotify API — causes invalid_scope
SCOPES = "playlist-read-private playlist-read-collaborative"
PORT = 8888

auth_code: str | None = None


class CallbackHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        global auth_code
        query = urllib.parse.urlparse(self.path).query
        params = urllib.parse.parse_qs(query)
        if "code" in params:
            auth_code = params["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"<h1>OK! Close this tab and return to terminal.</h1>")
        else:
            error = params.get("error", ["unknown"])[0]
            self.send_response(400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(
                f"<h1>Spotify error: {error}</h1>"
                f"<p>Close this tab and check the terminal.</p>".encode()
            )
            print(f"\nSpotify returned error: {error}")
            if error == "invalid_scope":
                print("Fix: update scripts/spotify_auth.py scopes and run again.")
            raise SystemExit(1)

    def log_message(self, format, *args):
        pass


def main():
    if not CLIENT_ID or not CLIENT_SECRET:
        print("Set SPOTIFY_CLIENT_ID and SPOTIFY_CLIENT_SECRET in .env first.")
        sys.exit(1)

    params = urllib.parse.urlencode(
        {
            "client_id": CLIENT_ID,
            "response_type": "code",
            "redirect_uri": REDIRECT_URI,
            "scope": SCOPES,
        }
    )
    auth_url = f"https://accounts.spotify.com/authorize?{params}"

    print("Opening browser for Spotify login...")
    print(f"If browser doesn't open, visit:\n{auth_url}\n")
    webbrowser.open(auth_url)

    server = HTTPServer(("127.0.0.1", PORT), CallbackHandler)
    print(f"Waiting for callback on {REDIRECT_URI} ...")
    while auth_code is None:
        server.handle_request()

    print("Exchanging code for tokens...")
    response = httpx.post(
        "https://accounts.spotify.com/api/token",
        data={
            "grant_type": "authorization_code",
            "code": auth_code,
            "redirect_uri": REDIRECT_URI,
        },
        auth=(CLIENT_ID, CLIENT_SECRET),
    )
    response.raise_for_status()
    data = response.json()

    refresh = data.get("refresh_token")
    if not refresh:
        print("No refresh_token received. Try again and approve all scopes.")
        sys.exit(1)

    print("\n" + "=" * 60)
    print("Add this line to your .env file:\n")
    print(f"SPOTIFY_REFRESH_TOKEN={refresh}")
    print("=" * 60)


if __name__ == "__main__":
    main()
