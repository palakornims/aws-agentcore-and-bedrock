#!/usr/bin/env python3
"""Sample login app for the QA agent to test. Local only: http://127.0.0.1:8100

    .venv/bin/python demo-app/app.py          # Ctrl+C to stop

Test accounts are listed in agent/test_targets.md. They are fake test data, not real users.
State (sessions, failed attempts) is in memory: restart the app or POST /test/reset for a clean start.
"""
import html
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HOST, PORT = "127.0.0.1", 8100
LOCK_AFTER = 3          # failed attempts before an account is locked (see the acceptance criteria)
LOCK_SECONDS = 15 * 60

# Fake test accounts. Never put real credentials here.
ACCOUNTS = {
    "demo":        {"password": "Demo@1234", "name": "Demo User"},
    "qa_user":     {"password": "Qa@12345",  "name": "QA User"},
    "locked_user": {"password": "Locked@1234", "name": "Locked User", "locked": True},
}
failed = {}     # username -> failed attempts in a row
locked = {}     # username -> unlock time
sessions = {}   # session id -> username


def reset_state():
    failed.clear()
    sessions.clear()
    locked.clear()
    locked.update({u: float("inf") for u, a in ACCOUNTS.items() if a.get("locked")})


reset_state()

PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 body {{ font-family: system-ui, sans-serif; background: #f4f5f7; margin: 0; }}
 main {{ max-width: 360px; margin: 10vh auto; background: #fff; padding: 2rem; border-radius: 8px;
        box-shadow: 0 1px 4px rgba(0,0,0,.12); }}
 h1 {{ font-size: 1.4rem; margin-top: 0; }}
 label {{ display: block; margin-top: 1rem; font-weight: 600; }}
 input[type=text], input[type=password] {{ width: 100%; box-sizing: border-box; padding: .6rem; margin-top: .3rem;
        border: 1px solid #c4c7cc; border-radius: 4px; font-size: 1rem; }}
 button {{ margin-top: 1.4rem; width: 100%; padding: .7rem; border: 0; border-radius: 4px; background: #2463eb;
        color: #fff; font-size: 1rem; cursor: pointer; }}
 .error {{ background: #fde8e8; color: #9b1c1c; padding: .7rem; border-radius: 4px; }}
 .info {{ background: #e1effe; color: #1e429f; padding: .7rem; border-radius: 4px; }}
</style></head>
<body><main>{body}</main></body></html>"""


def login_form(message="", kind="error", username=""):
    note = f'<p class="{kind}" role="{"alert" if kind == "error" else "status"}">{html.escape(message)}</p>' if message else ""
    return f"""<h1>Sign in</h1>{note}
<form method="post" action="/login" novalidate>
  <label for="username">Username</label>
  <input id="username" name="username" type="text" autocomplete="username" value="{html.escape(username)}">
  <label for="password">Password</label>
  <input id="password" name="password" type="password" autocomplete="current-password">
  <button type="submit">Sign in</button>
</form>"""


def check_login(username, password):
    """Return (username or None, error message)."""
    # Spec: leading and trailing spaces in the username are ignored.
    user = username
    if not user or not password:
        return None, "Username and password are required."
    if locked.get(user, 0) > time.time():
        return None, "Account locked. Try again in 15 minutes."
    account = ACCOUNTS.get(user)
    if account and secrets.compare_digest(account["password"], password):
        failed.pop(user, None)
        return user, ""
    if account:
        failed[user] = failed.get(user, 0) + 1
        if failed[user] > LOCK_AFTER:
            locked[user] = time.time() + LOCK_SECONDS
            return None, "Account locked. Try again in 15 minutes."
    return None, "Invalid username or password."


class App(BaseHTTPRequestHandler):
    server_version = "DemoLogin/1.0"

    def log_message(self, fmt, *args):
        print(f"{self.address_string()} {fmt % args}")

    def session_user(self):
        for part in self.headers.get("Cookie", "").split(";"):
            name, _, value = part.strip().partition("=")
            if name == "sid" and value in sessions:
                return sessions[value], value
        return None, None

    def send_page(self, title, body, status=200, headers=()):
        data = PAGE.format(title=title, body=body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def redirect(self, location, headers=()):
        self.send_response(303)
        self.send_header("Location", location)
        self.send_header("Content-Length", "0")
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()

    def form(self):
        length = min(int(self.headers.get("Content-Length") or 0), 10_000)
        fields = parse_qs(self.rfile.read(length).decode(errors="replace"))
        return {k: v[0] for k, v in fields.items()}

    def do_GET(self):
        path = urlsplit(self.path).path
        user, _ = self.session_user()
        if path == "/":
            return self.redirect("/dashboard" if user else "/login")
        if path == "/login":
            if user:
                return self.redirect("/dashboard")
            msg = "You have been signed out." if "signed_out" in self.path else ""
            return self.send_page("Sign in", login_form(msg, "info"))
        if path == "/dashboard":
            if not user:
                return self.redirect("/login")
            name = html.escape(ACCOUNTS[user]["name"])
            return self.send_page("Dashboard", f"""<h1>Dashboard</h1>
<p>Welcome, {name}!</p>
<form method="post" action="/logout"><button type="submit">Sign out</button></form>""")
        self.send_page("Not found", "<h1>Page not found</h1>", status=404)

    def do_POST(self):
        path = urlsplit(self.path).path
        if path == "/login":
            f = self.form()
            user, error = check_login(f.get("username", ""), f.get("password", ""))
            if not user:
                return self.send_page("Sign in", login_form(error, username=f.get("username", "")), status=401)
            sid = secrets.token_urlsafe(24)
            sessions[sid] = user
            return self.redirect("/dashboard", [("Set-Cookie", f"sid={sid}; HttpOnly; SameSite=Lax; Path=/")])
        if path == "/logout":
            _, sid = self.session_user()
            sessions.pop(sid, None)
            return self.redirect("/login?signed_out=1", [("Set-Cookie", "sid=; Max-Age=0; Path=/")])
        if path == "/test/reset":  # test hook: clears sessions, failed attempts and lockouts
            reset_state()
            return self.send_page("Reset", "<h1>Test data reset</h1>")
        self.send_page("Not found", "<h1>Page not found</h1>", status=404)


if __name__ == "__main__":
    print(f"Sample login app on http://{HOST}:{PORT}  (Ctrl+C to stop)")
    ThreadingHTTPServer((HOST, PORT), App).serve_forever()
