"""Standalone FastAPI production launcher for Anime Universe City."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import sys
import time
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parent
ROOT = PROJECT_DIR.parent.parent
if str(PROJECT_DIR) not in sys.path:
    sys.path.insert(0, str(PROJECT_DIR))
if (ROOT / "antonella").is_dir() and str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))


def _load_env_defaults(env_path: Path, allowed_keys: set[str] | None = None) -> None:
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        clean = raw_line.strip()
        if not clean or clean.startswith("#") or "=" not in clean:
            continue
        key, val = clean.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if allowed_keys is not None and key not in allowed_keys:
            continue
        if key and val and not os.environ.get(key):
            os.environ[key] = val


# Load standalone AU City .env BEFORE importing antonella.api.routes_au_city / AuCityService
_load_env_defaults(
    PROJECT_DIR / ".env",
    allowed_keys={"PORT", "AU_CITY_DB_PATH", "DATABASE_URL", "AU_CITY_GOOGLE_CLIENT_ID", "TRIPO_API_KEY", "AU_CITY_SITE_PASSWORD"},
)
_load_env_defaults(ROOT / ".env", allowed_keys={"TRIPO_API_KEY"})

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from antonella.api.routes_au_city import phase_manager, router as au_city_router

app = FastAPI(title="Anime Universe City Server", version="1.1.0")

FORBIDDEN_PREFIXES = ("/.env", "/.git", "/data", "/server", "/shared", "/node_modules")
DOT_SEGMENT_RE = re.compile(r"/\.[^/]+")

SITE_GATE_COOKIE = "au_site_gate"
SITE_GATE_TTL_SEC = 60 * 60 * 24 * 30  # 30 days
_SITE_GATE_FAILS: dict[str, list[float]] = {}


def _get_site_password() -> str:
    return (os.getenv("AU_CITY_SITE_PASSWORD") or "").strip()


def _site_gate_secret(password: str) -> bytes:
    return hashlib.sha256(f"au-city-site-gate-v1:{password}".encode("utf-8")).digest()


def _make_site_gate_cookie(password: str, issued_at: int | None = None) -> str:
    ts = int(issued_at if issued_at is not None else time.time())
    payload = f"v1.{ts}"
    sig = hmac.new(_site_gate_secret(password), payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def _verify_site_gate_cookie(cookie_val: str | None, password: str) -> bool:
    if not password:
        return True
    raw = (cookie_val or "").strip()
    parts = raw.split(".")
    if len(parts) != 3 or parts[0] != "v1" or not parts[1].isdigit():
        return False
    ts = int(parts[1])
    now = int(time.time())
    if ts > now + 300 or (now - ts) > SITE_GATE_TTL_SEC:
        return False
    expected = _make_site_gate_cookie(password, issued_at=ts)
    return hmac.compare_digest(raw, expected)


def _client_ip(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd[:64]
    return (request.client.host if request.client else "unknown")[:64]


def _is_rate_limited(ip: str) -> bool:
    now = time.time()
    recent = [t for t in _SITE_GATE_FAILS.get(ip, []) if (now - t) < 60.0]
    _SITE_GATE_FAILS[ip] = recent
    return len(recent) >= 12


def _record_gate_fail(ip: str) -> None:
    now = time.time()
    recent = [t for t in _SITE_GATE_FAILS.get(ip, []) if (now - t) < 60.0]
    recent.append(now)
    _SITE_GATE_FAILS[ip] = recent


def _render_password_gate_html(error_msg: str = "") -> str:
    err_block = (
        f'<div id="gateErr" class="err" role="alert">{error_msg}</div>'
        if error_msg
        else '<div id="gateErr" class="err" role="alert" style="display:none"></div>'
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover" />
  <meta name="robots" content="noindex, nofollow" />
  <title>Anime Universe City — Private Access</title>
  <style>
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0; padding: 0; min-height: 100%; width: 100%;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, sans-serif;
      background: radial-gradient(circle at 20% 15%, #1e1b4b 0%, #090d1a 55%, #020617 100%);
      color: #f1f5f9;
      display: flex; align-items: center; justify-content: center;
      padding: 20px;
    }}
    .card {{
      width: 100%; max-width: 400px;
      background: rgba(15, 23, 42, 0.88);
      border: 1px solid rgba(148, 163, 184, 0.28);
      border-radius: 22px;
      padding: 28px 24px 24px;
      box-shadow: 0 24px 64px rgba(2, 6, 23, 0.72), 0 0 0 1px rgba(56, 189, 248, 0.14);
      backdrop-filter: blur(18px);
    }}
    .badge {{
      display: inline-flex; align-items: center; justify-content: center;
      width: 48px; height: 48px; border-radius: 14px;
      background: linear-gradient(135deg, #38bdf8, #ec4899);
      color: #020617; font-weight: 900; font-size: 18px; letter-spacing: 0.04em;
      margin-bottom: 14px;
      box-shadow: 0 10px 26px rgba(56, 189, 248, 0.28);
    }}
    h1 {{ margin: 0 0 6px; font-size: 21px; font-weight: 800; letter-spacing: -0.01em; color: #ffffff; }}
    p {{ margin: 0 0 20px; font-size: 13.5px; line-height: 1.5; color: #94a3b8; }}
    label {{ display: block; font-size: 11px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.08em; color: #cbd5e1; margin-bottom: 8px; }}
    .input-wrap {{ position: relative; display: flex; align-items: center; margin-bottom: 14px; }}
    input[type="password"], input[type="text"] {{
      width: 100%; height: 46px; border-radius: 12px;
      border: 1px solid rgba(148, 163, 184, 0.35);
      background: rgba(2, 6, 23, 0.85); color: #ffffff;
      font-size: 15px; padding: 0 64px 0 14px; outline: none;
      transition: border-color 0.15s, box-shadow 0.15s;
    }}
    input:focus {{ border-color: #38bdf8; box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.22); }}
    .toggle {{
      position: absolute; right: 10px;
      background: rgba(30, 41, 59, 0.9); border: 1px solid rgba(148, 163, 184, 0.25);
      color: #cbd5e1; border-radius: 8px; padding: 5px 9px;
      font-size: 11px; font-weight: 700; cursor: pointer;
    }}
    button[type="submit"] {{
      width: 100%; height: 46px; border: 0; border-radius: 12px;
      background: linear-gradient(90deg, #38bdf8, #ec4899);
      color: #020617; font-size: 14.5px; font-weight: 900; letter-spacing: 0.02em;
      cursor: pointer; transition: opacity 0.15s, transform 0.1s;
    }}
    button[type="submit"]:active {{ transform: scale(0.99); }}
    button[type="submit"]:disabled {{ opacity: 0.65; cursor: wait; }}
    .err {{
      margin-bottom: 14px; border-radius: 10px; padding: 10px 12px;
      background: rgba(244, 63, 94, 0.16); border: 1px solid rgba(251, 113, 133, 0.45);
      color: #fecdd3; font-size: 12.5px; font-weight: 600;
    }}
    .foot {{ margin-top: 16px; text-align: center; font-size: 11px; color: #64748b; }}
  </style>
</head>
<body>
  <main class="card">
    <div class="badge">AU</div>
    <h1>Anime Universe City</h1>
    <p>This preview build is password protected. Enter the access password to enter the 3D city.</p>
    {err_block}
    <form id="gateForm" autocomplete="off">
      <label for="pwInput">Access Password</label>
      <div class="input-wrap">
        <input id="pwInput" name="password" type="password" placeholder="Enter password" autocomplete="current-password" required autofocus />
        <button type="button" class="toggle" id="toggleBtn">Show</button>
      </div>
      <button type="submit" id="submitBtn">Unlock Anime Universe City</button>
    </form>
    <div class="foot">Protected private preview • JoinAnimeUniverse</div>
  </main>
  <script>
    (function() {{
      var form = document.getElementById('gateForm');
      var inp = document.getElementById('pwInput');
      var err = document.getElementById('gateErr');
      var btn = document.getElementById('submitBtn');
      var tog = document.getElementById('toggleBtn');
      tog.addEventListener('click', function() {{
        var show = inp.type === 'password';
        inp.type = show ? 'text' : 'password';
        tog.textContent = show ? 'Hide' : 'Show';
        inp.focus();
      }});
      form.addEventListener('submit', async function(e) {{
        e.preventDefault();
        err.style.display = 'none';
        btn.disabled = true;
        btn.textContent = 'Verifying...';
        try {{
          var res = await fetch('/api/site-unlock', {{
            method: 'POST',
            credentials: 'include',
            headers: {{ 'Content-Type': 'application/json' }},
            body: JSON.stringify({{ password: inp.value }})
          }});
          var data = await res.json().catch(function() {{ return {{}}; }});
          if (!res.ok) {{
            err.textContent = data.detail || 'Incorrect password. Please try again.';
            err.style.display = 'block';
            btn.disabled = false;
            btn.textContent = 'Unlock Anime Universe City';
            inp.select();
            return;
          }}
          window.location.reload();
        }} catch (ex) {{
          err.textContent = 'Connection error. Please try again.';
          err.style.display = 'block';
          btn.disabled = false;
          btn.textContent = 'Unlock Anime Universe City';
        }}
      }});
    }})();
  </script>
</body>
</html>"""


@app.middleware("http")
async def security_and_dotfile_gate(request: Request, call_next):
    low_path = str(request.url.path or "/").lower()
    if (
        ".." in low_path
        or any(low_path == p or low_path.startswith(f"{p}/") or low_path.startswith(f"{p}.") for p in FORBIDDEN_PREFIXES)
        or DOT_SEGMENT_RE.search(low_path)
    ):
        return PlainTextResponse("Not found", status_code=404)

    # Canonicalize 127.0.0.1 browser visits -> localhost so Google OAuth Origin checks pass automatically
    host_hdr = (request.headers.get("host") or "").strip().lower()
    if request.method == "GET" and host_hdr.startswith("127.0.0.1") and not low_path.startswith(("/api/", "/assets/", "/models/", "/images/", "/textures/")):
        target_host = host_hdr.replace("127.0.0.1", "localhost", 1)
        qs = f"?{request.url.query}" if request.url.query else ""
        return RedirectResponse(url=f"{request.url.scheme}://{target_host}{request.url.path}{qs}", status_code=307)

    # Optional site-wide password protection (active whenever AU_CITY_SITE_PASSWORD is set in env)
    site_pw = _get_site_password()
    if site_pw and low_path not in ("/api/health", "/api/site-unlock", "/api/site-lock", "/robots.txt"):
        gate_cookie = request.cookies.get(SITE_GATE_COOKIE)
        if not _verify_site_gate_cookie(gate_cookie, site_pw):
            is_asset_or_api = low_path.startswith(("/api/", "/assets/", "/models/", "/images/", "/textures/"))
            if is_asset_or_api or request.method != "GET":
                response: Response = JSONResponse(
                    {"detail": "Password required to access Anime Universe City.", "locked": True},
                    status_code=401,
                    headers={"Cache-Control": "no-store"},
                )
            else:
                response = HTMLResponse(
                    content=_render_password_gate_html(),
                    status_code=401,
                    headers={"Cache-Control": "no-store"},
                )
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            return response

    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' 'unsafe-inline' 'unsafe-eval' https://accounts.google.com https://apis.google.com https://www.gstatic.com; "
        "style-src 'self' 'unsafe-inline' https://accounts.google.com https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com data:; "
        "img-src 'self' https: data: blob:; "
        "connect-src 'self' https://accounts.google.com https://oauth2.googleapis.com https://www.googleapis.com ws: wss: blob: data: https:; "
        "frame-src https://accounts.google.com https://content.googleapis.com https://www.youtube.com; "
        "frame-ancestors 'none';"
    )
    return response


_cors_origins = [
    origin.strip().rstrip("/")
    for origin in (
        os.getenv("CORS_ALLOWED_ORIGINS", "").split(",")
        + [
            os.getenv("PUBLIC_ORIGIN", ""),
            "https://joinanimeuniverse.onrender.com",
            "https://guspro-hub.onrender.com",
            "http://127.0.0.1:5173",
            "http://localhost:5173",
            "http://127.0.0.1:8000",
            "http://localhost:8000",
            "http://127.0.0.1:8010",
            "http://localhost:8010",
        ]
    )
    if origin and origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=list(dict.fromkeys(_cors_origins)),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(au_city_router)


@app.get("/api/health")
def health():
    return {
        "ok": True,
        "service": "anime-universe-city",
        "db_backend": "postgres" if os.getenv("DATABASE_URL", "").strip() else "sqlite",
        "google_client_id_configured": bool(os.getenv("AU_CITY_GOOGLE_CLIENT_ID", "").strip()),
        "tripo_configured": bool(os.getenv("TRIPO_API_KEY", "").strip()),
        "password_protected": bool(_get_site_password()),
        "active_online": len(phase_manager.clients),
    }


@app.post("/api/site-unlock")
async def site_unlock(request: Request):
    site_pw = _get_site_password()
    if not site_pw:
        return JSONResponse({"ok": True, "password_protected": False})
    ip = _client_ip(request)
    if _is_rate_limited(ip):
        return JSONResponse(
            {"detail": "Too many attempts. Please wait a minute and try again."},
            status_code=429,
        )
    try:
        payload = await request.json()
    except Exception:
        payload = {}
    entered = str((payload or {}).get("password") or "")
    if not entered or not hmac.compare_digest(entered, site_pw):
        _record_gate_fail(ip)
        return JSONResponse({"detail": "Incorrect password. Please try again."}, status_code=401)
    token = _make_site_gate_cookie(site_pw)
    proto = (request.headers.get("x-forwarded-proto") or request.url.scheme or "").lower()
    is_https = proto == "https"
    res = JSONResponse({"ok": True, "unlocked": True}, headers={"Cache-Control": "no-store"})
    res.set_cookie(
        key=SITE_GATE_COOKIE,
        value=token,
        max_age=SITE_GATE_TTL_SEC,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )
    return res


@app.post("/api/site-lock")
def site_lock():
    res = JSONResponse({"ok": True, "locked": True}, headers={"Cache-Control": "no-store"})
    res.delete_cookie(key=SITE_GATE_COOKIE, path="/")
    return res


@app.get("/robots.txt")
def robots(request: Request):
    if _get_site_password():
        return PlainTextResponse("User-agent: *\nDisallow: /\n")
    origin = str(request.base_url).rstrip("/")
    return PlainTextResponse(f"User-agent: *\nAllow: /\nDisallow: /api/\nSitemap: {origin}/sitemap.xml\n")


@app.get("/sitemap.xml")
def sitemap(request: Request):
    origin = str(request.base_url).rstrip("/")
    xml = f'<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>{origin}/</loc></url></urlset>'
    return Response(content=xml, media_type="application/xml")


STANDALONE_DIST = PROJECT_DIR / "static" / "dist"
FRONTEND_DIST = STANDALONE_DIST if (STANDALONE_DIST / "index.html").is_file() else (ROOT / "frontend" / "dist")
FRONTEND_PUBLIC = ROOT / "frontend" / "public"
if (FRONTEND_DIST / "assets").is_dir():
    app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIST / "assets")), name="assets")
MODELS_DIR = (FRONTEND_DIST / "models" / "au_city") if (FRONTEND_DIST / "models" / "au_city").is_dir() else (FRONTEND_PUBLIC / "models" / "au_city")
if MODELS_DIR.is_dir():
    app.mount(
        "/models/au_city",
        StaticFiles(directory=str(MODELS_DIR)),
        name="au-city-models",
    )
STUDIO_MODELS_DIR = (FRONTEND_DIST / "models" / "studio_blender") if (FRONTEND_DIST / "models" / "studio_blender").is_dir() else (FRONTEND_PUBLIC / "models" / "studio_blender")
if STUDIO_MODELS_DIR.is_dir():
    app.mount(
        "/models/studio_blender",
        StaticFiles(directory=str(STUDIO_MODELS_DIR)),
        name="studio-blender-models",
    )
TEXTURES_DIR = (FRONTEND_DIST / "textures") if (FRONTEND_DIST / "textures").is_dir() else (FRONTEND_PUBLIC / "textures")
if TEXTURES_DIR.is_dir():
    app.mount(
        "/textures",
        StaticFiles(directory=str(TEXTURES_DIR)),
        name="au-city-textures",
    )
IMAGES_DIR = (FRONTEND_DIST / "images" / "au_city") if (FRONTEND_DIST / "images" / "au_city").is_dir() else (FRONTEND_PUBLIC / "images" / "au_city")
if IMAGES_DIR.is_dir():
    app.mount(
        "/images/au_city",
        StaticFiles(directory=str(IMAGES_DIR)),
        name="au-city-images",
    )


@app.get("/{full_path:path}")
def serve_au_city(full_path: str = ""):
    clean_path = str(full_path or "").lstrip("/").lower()
    if clean_path.startswith(("api/", "assets/", "models/", "images/", "textures/")):
        return PlainTextResponse("Not found", status_code=404)
    idx = FRONTEND_DIST / "index.html"
    if idx.is_file():
        html = idx.read_text(encoding="utf-8")
        html = re.sub(
            r"<title>.*?</title>",
            "<title>Anime Universe City — 3D Map & RP World</title>",
            html,
            count=1,
            flags=re.IGNORECASE | re.DOTALL,
        )
        inject = "<script>window.__AU_CITY_STANDALONE__ = true;</script>"
        if "</head>" in html:
            html = html.replace("</head>", f"  {inject}\n  </head>", 1)
        else:
            html = f"{inject}\n{html}"
        return HTMLResponse(content=html)
    return {"ok": True, "service": "Anime Universe City Backend"}
