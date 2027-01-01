import os
import re
import time
from datetime import datetime, timedelta, timezone
from functools import wraps
from urllib.parse import urlparse

import psycopg
from psycopg.rows import dict_row
import requests
from flask import (
    Flask,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

import signale_daten

app = Flask(__name__)

# Session- & Cookie-Sicherheit für Login/Accounts
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(32)
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(
        os.environ.get("RENDER") or os.environ.get("DATABASE_URL")
    ),
)

DATABASE_URL = os.environ.get("DATABASE_URL")
USERNAME_CHANGE_COOLDOWN_DAYS = 30


@app.context_processor
def inject_globals():
    return {
        "copyright_year": str(datetime.now().year),
        "current_user_id": session.get("user_id"),
        "current_username": session.get("username"),
    }


# ---------------------------------------------------------------------------
# Datenbank (Supabase PostgreSQL) & Auth-Helfer
# ---------------------------------------------------------------------------

def get_db():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL ist nicht gesetzt.")
    return psycopg.connect(DATABASE_URL, sslmode="require", row_factory=dict_row)


def init_db():
    if not DATABASE_URL:
        return
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id SERIAL PRIMARY KEY,
                    username TEXT UNIQUE NOT NULL,
                    email TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    gender TEXT DEFAULT '',
                    age INTEGER,
                    private_note TEXT DEFAULT '',
                    is_admin BOOLEAN NOT NULL DEFAULT FALSE,
                    username_changed_at TIMESTAMPTZ,
                    created_at TIMESTAMPTZ DEFAULT NOW()
                );
                """
            )
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS gender TEXT DEFAULT '';")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS age INTEGER;")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS private_note TEXT DEFAULT '';")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE;")
            cur.execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS username_changed_at TIMESTAMPTZ;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS user_saves (
                    id SERIAL PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    slot_name TEXT NOT NULL,
                    score INTEGER NOT NULL DEFAULT 0,
                    updated_at TIMESTAMPTZ DEFAULT NOW(),
                    UNIQUE (user_id, slot_name)
                );
                """
            )
        conn.commit()


@app.before_request
def ensure_tables():
    if not getattr(app, "_db_initialized", False) and DATABASE_URL:
        try:
            init_db()
            app._db_initialized = True
        except Exception as e:
            print("DB-INIT-FEHLER:", repr(e))


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if "user_id" not in session:
            return redirect(url_for("login", next=request.path))
        return view(*args, **kwargs)

    return wrapped


def _safe_next_url(next_url):
    if not next_url:
        return url_for("profil")
    parsed = urlparse(next_url)
    if parsed.scheme == "" and parsed.netloc == "" and next_url.startswith("/"):
        return next_url
    return url_for("profil")


def _parse_age(raw_age):
    val = (raw_age or "").strip()
    if not val:
        return None
    try:
        age = int(val)
    except ValueError:
        return None
    if age < 10 or age > 120:
        return None
    return age


# ---------------------------------------------------------------------------
# HIER PASST DU DEINE DATEN AN
# ---------------------------------------------------------------------------

CHANNEL_ID = "UCsPV0AoF_XE0paQPl85l8Bg"
YOUTUBE_API_KEY = os.environ.get(
    "YOUTUBE_API_KEY", "AIzaSyDEe8XyC8sSW23MJIWOiQnC3I7GsA-FKmo"
)

CHANNEL = {
    "name": "Max-Luka TV",
    "tagline": "Alles rund um meinen YouTube-Kanal - News, Videos und Community.",
    "bio": (
        "Hey, ich bin Max-Luka! Hier auf Max-Luka TV findest du alle Infos zu "
        "meinem YouTube-Kanal: meine neuesten Videos, die beliebtesten Uploads "
        "und wie du Teil der Community wirst. Schau vorbei und abonniere den Kanal!"
    ),
    "status": "AKTIV",
}

LINKS = [
    {
        "name": "YouTube",
        "url": "https://www.youtube.com/@max-lukatv",
        "handle": "@max-lukatv",
        "description": "Alle Videos & Uploads",
        "icon": "youtube",
    },
    {
        "name": "Instagram",
        "url": "https://www.instagram.com/max_luka_tv/",
        "handle": "@max_luka_tv",
        "description": "Mein Hauptaccount - Behind the Scenes",
        "icon": "instagram",
    },
    {
        "name": "Instagram: Schiene & Weiche",
        "url": "https://www.instagram.com/schiene_und_weiche/",
        "handle": "@schiene_und_weiche",
        "description": "Modellbahn-Content & Community",
        "icon": "instagram",
        "featured": True,
    },
    {
        "name": "WhatsApp Community",
        "url": "https://chat.whatsapp.com/JeiNjBWYGNe3rXNjxwJ2hA?s=cl&p=a&ilr=2",
        "handle": "Schiene und Weiche",
        "description": "Community beitreten & News zuerst",
        "icon": "whatsapp",
        "featured": True,
    },
]

EVENTS = []
SUBSCRIBER_GOAL = 5000
EINSENDUNG_FORM_URL = "https://forms.gle/Y6D38VwWpqJV5RW97"

NAV_ITEMS = [
    {"label": "Videos", "href": "/#latest-videos"},
    {"label": "Shorts", "href": "/#latest-shorts"},
    {"label": "Playlists", "href": "/#playlists"},
    {"label": "Events", "href": "/event"},
    {"label": "Einsendung", "href": "/einsendung"},
    {"label": "Schiene & Weiche", "href": "/schiene_und_weiche"},
    {"label": "Signale lernen", "href": "/signale_lernen"},
    {"label": "Kanäle", "href": "/#links"},
]

# ---------------------------------------------------------------------------
# Community-Seite "Schiene und Weiche"
# ---------------------------------------------------------------------------

SCHIENE_UND_WEICHE = {
    "name": "Schiene und Weiche",
    "tagline": "Die WhatsApp-Community rund um Züge, Bahn und Eisenbahn-Content.",
    "bio": (
        "Schiene und Weiche ist unsere WhatsApp-Community für alle, die Züge "
        "und Bahn genauso lieben wie ich. Hier tauschen wir uns aus, teilen "
        "Aufnahmen und bleiben gemeinsam auf dem Laufenden."
    ),
    "member_count": 30,
    "whatsapp_link": "https://chat.whatsapp.com/JeiNjBWYGNe3rXNjxwJ2hA?s=cl&p=a&ilr=2",
    "instagram_link": "https://www.instagram.com/schiene_und_weiche/",
    "instagram_handle": "@schiene_und_weiche",
    "contact_email": "schieneundweiche9@gmail.com",
}

SCHIENE_ANGEBOTE = [
    {"title": "Chatten & Austauschen", "text": "Quatscht mit Gleichgesinnten über alles rund um Züge und Bahn."},
    {"title": "Zug-Fotos & Videos teilen", "text": "Teilt eure eigenen Aufnahmen und schaut euch die der anderen an."},
    {"title": "Bahn-Störungen sofort", "text": "Wir informieren euch schnell über aktuelle Störungen im Bahnverkehr."},
    {"title": "Sonderzug-Fahrpläne", "text": "Infos zu Sonderzügen und ihren Fahrplänen aus erster Hand."},
    {"title": "Regelmäßige Events", "text": "Von gemeinsamen Aktionen bis zu Community-Terminen ist immer was los."},
]

SCHIENE_ADMINS = [
    {"name": "Max-Luka TV", "role": "Owner"},
    {"name": "Louis", "role": "Admin - Management Leiter"},
    {"name": "Thomas", "role": "Head Admin"},
    {"name": "‹Ul®|CH›", "role": "General Admin"},
]

SCHIENE_REGELN = [
    {"title": "Respekt und Höflichkeit", "text": "Bitte behandle alle Mitglieder mit Respekt. Beleidige und diskriminiere niemanden."},
    {"title": "Themenbezogene Beiträge", "text": "Schreibe bitte nur themenbezogene Beiträge in die jeweiligen Gruppen."},
    {"title": "Keine Werbung", "text": "Bitte mache keine Werbung für Produkte, Dienstleistungen oder andere Gruppen/Communitys/Kanäle."},
    {"title": "Privatsphäre respektieren", "text": "Teile bitte keine persönlichen Informationen von und über andere ohne deren Zustimmung."},
    {"title": "Keine Spam-Nachrichten", "text": "Vermeide das Senden von Kettenbriefen, schicke nicht unnötig viele Sticker und übertreibe nicht mit Nachrichten."},
    {"title": "Kritik gegenüber Admins und Mitgliedern", "text": "Wenn du Kritik übst, bleibe immer respektvoll und konstruktiv."},
    {"title": "Respektiere die Admins", "text": "Widersetze dich nicht den Admins und diskutiere nicht mit ihnen."},
    {"title": "Keine illegalen Inhalte", "text": "Sende bitte keine illegalen, obszönen oder unangemessenen Nachrichten."},
    {"title": "Nachrichten in den Chats", "text": "Verwende bitte immer eine angemessene Sprache und beleidige keine Mitglieder."},
    {"title": "Probleme/Streitereien melden", "text": "Bei Anregungen oder Streitereien melde dich bitte bei einem Admin. Melde uns auch Regelverstöße."},
    {"title": "Mitgliederlabel", "text": "Bitte verwende keine bösen oder obszönen Inhalte - nutze am besten deinen Künstlernamen oder ein Kürzel."},
    {"title": "Chat-Sperrungen", "text": "Bitte beachte Chatsperren und schreibe während einer aktiven Sperre nicht in andere Gruppen."},
]

SCHIENE_STRAFEN_HINWEIS = (
    "Bei Nichtbeachten der Regeln droht eine Verwarnung, eine schwere "
    "Verwarnung oder der Ausschluss aus unserer Community. Eine Verwarnung "
    "dauert zwischen 2 und 24 Stunden an - bei einer erneuten Verwarnung "
    "während dieser Zeit werden 24 Stunden addiert. Eine schwere Verwarnung "
    "dauert 1-3 Wochen an; bei einer erneuten Verwarnung während dieser "
    "Zeit folgt der Ausschluss."
)

LATEST_VIDEOS_COUNT = 5
TOP_VIDEOS_COUNT = 5
LATEST_SHORTS_COUNT = 8
TOP_SHORTS_COUNT = 8
PLAYLISTS_COUNT = 6
SHORT_MAX_SECONDS = 180
MAX_PAGES_TO_SCAN = 20
CACHE_SECONDS = 600

# ---------------------------------------------------------------------------
# YouTube-Anbindung
# ---------------------------------------------------------------------------

_cache = {
    "channel_info": None,
    "channel_info_fetched_at": 0,
    "videos": None,
    "videos_fetched_at": 0,
    "playlists": None,
    "playlists_fetched_at": 0,
}


def _api_key_configured():
    return bool(YOUTUBE_API_KEY) and YOUTUBE_API_KEY != "DEIN_API_KEY_HIER"


def _parse_iso8601_duration(duration):
    match = re.match(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$", duration or "")
    if not match:
        return 0
    hours, minutes, seconds = (int(x) if x else 0 for x in match.groups())
    return hours * 3600 + minutes * 60 + seconds


def _get_channel_info():
    now = time.time()
    if _cache["channel_info"] is not None and (now - _cache["channel_info_fetched_at"]) < CACHE_SECONDS:
        return _cache["channel_info"]

    resp = requests.get(
        "https://www.googleapis.com/youtube/v3/channels",
        params={
            "part": "snippet,statistics,contentDetails",
            "id": CHANNEL_ID,
            "key": YOUTUBE_API_KEY,
        },
        timeout=10,
    )
    resp.raise_for_status()
    data = resp.json()
    items = data.get("items", [])
    if not items:
        raise ValueError("Kanal nicht gefunden - CHANNEL_ID prüfen.")

    item = items[0]
    snippet = item.get("snippet", {})
    stats = item.get("statistics", {})
    thumbnails = snippet.get("thumbnails", {})
    thumb = thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default") or {}

    info = {
        "uploads_playlist_id": item["contentDetails"]["relatedPlaylists"]["uploads"],
        "avatar": thumb.get("url", ""),
        "title": snippet.get("title", ""),
        "subscriber_count": (
            None if stats.get("hiddenSubscriberCount") else int(stats.get("subscriberCount", 0))
        ),
    }
    _cache["channel_info"] = info
    _cache["channel_info_fetched_at"] = now
    return info


def _get_uploads_playlist_id():
    return _get_channel_info()["uploads_playlist_id"]


def _fetch_recent_videos_with_stats():
    now = time.time()
    if _cache["videos"] is not None and (now - _cache["videos_fetched_at"]) < CACHE_SECONDS:
        return _cache["videos"]

    playlist_id = _get_uploads_playlist_id()

    video_ids = []
    page_token = None
    for _ in range(MAX_PAGES_TO_SCAN):
        params = {
            "part": "snippet",
            "playlistId": playlist_id,
            "maxResults": 50,
            "key": YOUTUBE_API_KEY,
        }
        if page_token:
            params["pageToken"] = page_token

        resp = requests.get(
            "https://www.googleapis.com/youtube/v3/playlistItems",
            params=params,
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        items = data.get("items", [])
        video_ids.extend(it["snippet"]["resourceId"]["videoId"] for it in items)

        page_token = data.get("nextPageToken")
        if not page_token:
            break

    if not video_ids:
        _cache["videos"] = []
        _cache["videos_fetched_at"] = now
        return []

    order = {vid: i for i, vid in enumerate(video_ids)}

    videos = []
    for batch_start in range(0, len(video_ids), 50):
        batch_ids = video_ids[batch_start : batch_start + 50]

        details_resp = requests.get(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "snippet,statistics,contentDetails",
                "id": ",".join(batch_ids),
                "key": YOUTUBE_API_KEY,
            },
            timeout=10,
        )
        details_resp.raise_for_status()

        for v in details_resp.json().get("items", []):
            vid = v["id"]
            snippet = v.get("snippet", {})
            thumbnails = snippet.get("thumbnails", {})
            thumb = thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default") or {}
            duration_seconds = _parse_iso8601_duration(
                v.get("contentDetails", {}).get("duration")
            )
            published_at_str = snippet.get("publishedAt", "")[:10]
            is_new = False
            if published_at_str:
                try:
                    published_date = datetime.strptime(published_at_str, "%Y-%m-%d")
                    is_new = (datetime.now() - published_date).days < 7
                except ValueError:
                    is_new = False
            videos.append(
                {
                    "id": vid,
                    "title": snippet.get("title", ""),
                    "published_at": published_at_str,
                    "thumbnail": thumb.get("url", ""),
                    "url": (
                        f"https://www.youtube.com/shorts/{vid}"
                        if duration_seconds and duration_seconds <= SHORT_MAX_SECONDS
                        else f"https://www.youtube.com/watch?v={vid}"
                    ),
                    "views": int(v.get("statistics", {}).get("viewCount", 0)),
                    "duration_seconds": duration_seconds,
                    "is_short": bool(duration_seconds) and duration_seconds <= SHORT_MAX_SECONDS,
                    "is_new": is_new,
                }
            )

    videos.sort(key=lambda v: order.get(v["id"], 0))
    _cache["videos"] = videos
    _cache["videos_fetched_at"] = now
    return videos


def get_latest_videos():
    videos = [v for v in _fetch_recent_videos_with_stats() if not v["is_short"]]
    return videos[:LATEST_VIDEOS_COUNT]


def get_top_videos():
    videos = [v for v in _fetch_recent_videos_with_stats() if not v["is_short"]]
    return sorted(videos, key=lambda v: v["views"], reverse=True)[:TOP_VIDEOS_COUNT]


def get_latest_shorts():
    shorts = [v for v in _fetch_recent_videos_with_stats() if v["is_short"]]
    return shorts[:LATEST_SHORTS_COUNT]


def get_top_shorts():
    shorts = [v for v in _fetch_recent_videos_with_stats() if v["is_short"]]
    return sorted(shorts, key=lambda v: v["views"], reverse=True)[:TOP_SHORTS_COUNT]


def get_playlists():
    now = time.time()
    if _cache["playlists"] is not None and (now - _cache["playlists_fetched_at"]) < CACHE_SECONDS:
        return _cache["playlists"]

    resp = requests.get(
        "https://www.googleapis.com/youtube/v3/playlists",
        params={
            "part": "snippet,contentDetails",
            "channelId": CHANNEL_ID,
            "maxResults": PLAYLISTS_COUNT,
            "key": YOUTUBE_API_KEY,
        },
        timeout=10,
    )
    resp.raise_for_status()

    playlists = []
    for pl in resp.json().get("items", []):
        snippet = pl.get("snippet", {})
        thumbnails = snippet.get("thumbnails", {})
        thumb = thumbnails.get("high") or thumbnails.get("medium") or thumbnails.get("default") or {}
        playlists.append(
            {
                "id": pl["id"],
                "title": snippet.get("title", ""),
                "thumbnail": thumb.get("url", ""),
                "url": f"https://www.youtube.com/playlist?list={pl['id']}",
                "item_count": pl.get("contentDetails", {}).get("itemCount", 0),
            }
        )

    _cache["playlists"] = playlists
    _cache["playlists_fetched_at"] = now
    return playlists


def _get_channel_avatar_safe():
    if not _api_key_configured():
        return None
    try:
        return _get_channel_info()["avatar"]
    except Exception as e:
        print("YOUTUBE-FEHLER (Avatar):", repr(e))
        return None


# ---------------------------------------------------------------------------
# Account-Routen (Registrieren, Login, Logout, Profil, Spielstände, Löschen)
# ---------------------------------------------------------------------------

@app.route("/register", methods=["GET", "POST"])
def register():
    error = None
    form_email = ""
    form_username = ""

    if request.method == "POST":
        form_email = (request.form.get("email") or "").strip().lower()
        form_username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        password_confirm = (
            request.form.get("password_confirm")
            or request.form.get("password_repeat")
            or ""
        )
        gender = (request.form.get("gender") or "").strip()
        age_raw = (request.form.get("age") or "").strip()
        age = _parse_age(age_raw) if age_raw else None

        if not form_email or not form_username or not password:
            error = "Bitte alle Pflichtfelder ausfüllen."
        elif "@" not in form_email or "." not in form_email.split("@")[-1]:
            error = "Bitte eine gültige E-Mail-Adresse eingeben."
        elif len(form_username) < 3 or len(form_username) > 30:
            error = "Benutzername muss 3 bis 30 Zeichen lang sein."
        elif len(password) < 8:
            error = "Passwort muss mindestens 8 Zeichen lang sein."
        elif password != password_confirm:
            error = "Die Passwörter stimmen nicht überein."
        elif age_raw and age is None:
            error = "Bitte ein gültiges Alter zwischen 10 und 120 eingeben."
        elif not DATABASE_URL:
            error = "Datenbank ist aktuell nicht verbunden."
        else:
            pw_hash = generate_password_hash(password)
            try:
                with get_db() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            """
                            INSERT INTO users (email, username, password_hash, gender, age)
                            VALUES (%s, %s, %s, %s, %s)
                            RETURNING id, username;
                            """,
                            (form_email, form_username, pw_hash, gender, age),
                        )
                        user = cur.fetchone()
                    conn.commit()

                session.clear()
                session["user_id"] = user["id"]
                session["username"] = user["username"]
                return redirect(url_for("profil"))
            except psycopg.errors.UniqueViolation:
                error = "Benutzername oder E-Mail ist bereits vergeben."
            except Exception as e:
                print("REGISTER-FEHLER:", repr(e))
                error = "Registrierung fehlgeschlagen. Bitte später erneut versuchen."

    return render_template(
        "register.html",
        channel=CHANNEL,
        nav_items=NAV_ITEMS,
        channel_avatar=_get_channel_avatar_safe(),
        error=error,
        form_email=form_email,
        form_username=form_username,
    )


@app.route("/login", methods=["GET", "POST"])
def login():
    is_fetch = request.headers.get("X-Requested-With") == "fetch"
    next_url = _safe_next_url(request.form.get("next") or request.args.get("next"))
    error = None
    username = ""

    if request.method == "POST":
        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""

        if not DATABASE_URL:
            error = "Datenbank ist aktuell nicht verbunden."
        else:
            try:
                with get_db() as conn:
                    with conn.cursor() as cur:
                        cur.execute(
                            "SELECT id, username, password_hash FROM users WHERE LOWER(username) = LOWER(%s);",
                            (username,),
                        )
                        user = cur.fetchone()

                if not user or not check_password_hash(user["password_hash"], password):
                    error = "Benutzername oder Passwort ist falsch."
                else:
                    session.clear()
                    session["user_id"] = user["id"]
                    session["username"] = user["username"]
                    if is_fetch:
                        return jsonify({"ok": True, "redirect": next_url})
                    return redirect(next_url)
            except Exception as e:
                print("LOGIN-FEHLER:", repr(e))
                error = "Anmeldung fehlgeschlagen. Bitte später erneut versuchen."

        if is_fetch:
            return jsonify({"ok": False, "error": error}), 401

    return render_template(
        "login.html",
        channel=CHANNEL,
        nav_items=NAV_ITEMS,
        channel_avatar=_get_channel_avatar_safe(),
        error=error,
        username=username,
        next_url=next_url,
    )


@app.route("/logout", methods=["GET", "POST"])
def logout():
    session.clear()
    return redirect(url_for("index"))


@app.route("/profil", methods=["GET", "POST"])
@login_required
def profil():
    user = None
    saves = []
    message = None
    error = None

    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT id, username, email, password_hash, gender, age,
                           private_note, is_admin, username_changed_at, created_at
                    FROM users
                    WHERE id = %s;
                    """,
                    (session["user_id"],),
                )
                user = cur.fetchone()

                if not user:
                    session.clear()
                    return redirect(url_for("login"))

                if request.method == "POST":
                    action = (request.form.get("action") or "update_profile").strip()

                    if action == "update_profile":
                        new_username = (request.form.get("username") or "").strip()
                        gender = (request.form.get("gender") or "").strip()
                        age_raw = (request.form.get("age") or "").strip()
                        age = _parse_age(age_raw) if age_raw else None
                        private_note = (request.form.get("private_note") or "").strip()[:200]

                        if age_raw and age is None:
                            error = "Bitte ein gültiges Alter zwischen 10 und 120 eingeben."
                        elif new_username != user["username"]:
                            if len(new_username) < 3 or len(new_username) > 30:
                                error = "Benutzername muss 3 bis 30 Zeichen lang sein."
                            else:
                                now_utc = datetime.now(timezone.utc)
                                last_change = user["username_changed_at"]
                                if last_change is not None:
                                    if last_change.tzinfo is None:
                                        last_change = last_change.replace(tzinfo=timezone.utc)
                                    elapsed = now_utc - last_change
                                    cooldown = timedelta(days=USERNAME_CHANGE_COOLDOWN_DAYS)
                                    if elapsed < cooldown:
                                        remaining = max(1, (cooldown - elapsed).days)
                                        error = (
                                            f"Benutzername kann nur alle 30 Tage geändert werden. "
                                            f"Nächste Änderung in {remaining} Tag(en) möglich."
                                        )

                                if not error:
                                    try:
                                        cur.execute(
                                            """
                                            UPDATE users
                                            SET username = %s,
                                                username_changed_at = %s,
                                                gender = %s,
                                                age = %s,
                                                private_note = %s
                                            WHERE id = %s;
                                            """,
                                            (new_username, now_utc, gender, age, private_note, user["id"]),
                                        )
                                        conn.commit()
                                        session["username"] = new_username
                                        message = "Profil und Benutzername gespeichert."
                                    except psycopg.errors.UniqueViolation:
                                        conn.rollback()
                                        error = "Dieser Benutzername ist bereits vergeben."
                        else:
                            cur.execute(
                                """
                                UPDATE users
                                SET gender = %s,
                                    age = %s,
                                    private_note = %s
                                WHERE id = %s;
                                """,
                                (gender, age, private_note, user["id"]),
                            )
                            conn.commit()
                            message = "Private Angaben gespeichert (nur für Admins sichtbar)."

                    elif action == "change_password":
                        current_pw = request.form.get("current_password") or ""
                        new_pw = request.form.get("new_password") or ""

                        if not check_password_hash(user["password_hash"], current_pw):
                            error = "Das aktuelle Passwort stimmt nicht."
                        elif len(new_pw) < 8:
                            error = "Das neue Passwort muss mindestens 8 Zeichen lang sein."
                        else:
                            new_hash = generate_password_hash(new_pw)
                            cur.execute(
                                "UPDATE users SET password_hash = %s WHERE id = %s;",
                                (new_hash, user["id"]),
                            )
                            conn.commit()
                            message = "Passwort erfolgreich geändert."

                cur.execute(
                    """
                    SELECT id, username, email, gender, age, private_note,
                           is_admin, username_changed_at, created_at
                    FROM users
                    WHERE id = %s;
                    """,
                    (session["user_id"],),
                )
                user = cur.fetchone()

                cur.execute(
                    """
                    SELECT slot_name, score, updated_at
                    FROM user_saves
                    WHERE user_id = %s
                    ORDER BY updated_at DESC;
                    """,
                    (user["id"],),
                )
                saves = cur.fetchall()
    except Exception as e:
        print("PROFIL-FEHLER:", repr(e))
        error = "Profil konnte nicht geladen oder gespeichert werden."

    days_until_username_change = 0
    if user and user.get("username_changed_at"):
        last_change = user["username_changed_at"]
        if last_change.tzinfo is None:
            last_change = last_change.replace(tzinfo=timezone.utc)
        remaining_td = timedelta(days=USERNAME_CHANGE_COOLDOWN_DAYS) - (
            datetime.now(timezone.utc) - last_change
        )
        if remaining_td.total_seconds() > 0:
            days_until_username_change = max(1, remaining_td.days)

    return render_template(
        "profil.html",
        channel=CHANNEL,
        nav_items=NAV_ITEMS,
        channel_avatar=_get_channel_avatar_safe(),
        user=user,
        saves=saves,
        days_until_username_change=days_until_username_change,
        message=message,
        error=error,
    )


@app.route("/profil/delete", methods=["POST"])
@login_required
def profil_delete():
    user_id = session.get("user_id")
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("DELETE FROM user_saves WHERE user_id = %s;", (user_id,))
                cur.execute("DELETE FROM users WHERE id = %s;", (user_id,))
            conn.commit()
    except Exception as e:
        print("DELETE-USER-FEHLER:", repr(e))
        return redirect(url_for("profil"))

    session.clear()
    return redirect(url_for("index"))


@app.route("/api/saves", methods=["GET", "POST"])
@login_required
def api_saves():
    user_id = session["user_id"]
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                if request.method == "POST":
                    payload = request.get_json(silent=True) or {}
                    slot_name = (payload.get("slot_name") or "signale_quiz").strip()[:60]
                    score = int(payload.get("score") or 0)
                    cur.execute(
                        """
                        INSERT INTO user_saves (user_id, slot_name, score, updated_at)
                        VALUES (%s, %s, %s, NOW())
                        ON CONFLICT (user_id, slot_name)
                        DO UPDATE SET score = GREATEST(user_saves.score, EXCLUDED.score),
                                      updated_at = NOW()
                        RETURNING slot_name, score, updated_at;
                        """,
                        (user_id, slot_name, score),
                    )
                    saved = cur.fetchone()
                    conn.commit()
                    return jsonify({"ok": True, "save": saved})

                cur.execute(
                    """
                    SELECT slot_name, score, updated_at
                    FROM user_saves
                    WHERE user_id = %s
                    ORDER BY updated_at DESC;
                    """,
                    (user_id,),
                )
                rows = cur.fetchall()
                return jsonify({"ok": True, "saves": rows})
    except Exception as e:
        print("SAVES-FEHLER:", repr(e))
        return jsonify({"ok": False, "error": "Spielstand konnte nicht verarbeitet werden."}), 500


# ---------------------------------------------------------------------------
# Bestehende Seiten
# ---------------------------------------------------------------------------

@app.route("/ping")
def ping():
    return "OK", 200


@app.route("/")
def index():
    latest_videos = []
    top_videos = []
    latest_shorts = []
    top_shorts = []
    playlists = []
    channel_avatar = None
    subscriber_count = None
    videos_error = None

    if not _api_key_configured():
        videos_error = (
            "Kein YouTube-API-Key eingerichtet. Trage deinen Key in app.py "
            "(YOUTUBE_API_KEY) ein - Anleitung dazu in der README."
        )
    else:
        try:
            channel_info = _get_channel_info()
            channel_avatar = channel_info["avatar"]
            subscriber_count = channel_info["subscriber_count"]
            latest_videos = get_latest_videos()
            top_videos = get_top_videos()
            latest_shorts = get_latest_shorts()
            top_shorts = get_top_shorts()
            playlists = get_playlists()
        except requests.RequestException as e:
            print("YOUTUBE-FEHLER (Verbindung):", repr(e))
            videos_error = "Videos konnten gerade nicht geladen werden (keine Verbindung zu YouTube)."
        except Exception as e:
            print("YOUTUBE-FEHLER (Sonstiges):", repr(e))
            videos_error = "Videos konnten gerade nicht geladen werden. Prüfe API-Key und Kanal-ID."

    subscriber_remaining = None
    subscriber_progress_percent = 0
    if subscriber_count is not None:
        subscriber_remaining = max(SUBSCRIBER_GOAL - subscriber_count, 0)
        subscriber_progress_percent = min(
            100, round(subscriber_count / SUBSCRIBER_GOAL * 100)
        )

    return render_template(
        "index.html",
        channel=CHANNEL,
        links=LINKS,
        nav_items=NAV_ITEMS,
        events=EVENTS,
        latest_videos=latest_videos,
        top_videos=top_videos,
        latest_shorts=latest_shorts,
        top_shorts=top_shorts,
        playlists=playlists,
        channel_avatar=channel_avatar,
        subscriber_count=subscriber_count,
        subscriber_goal=SUBSCRIBER_GOAL,
        subscriber_remaining=subscriber_remaining,
        subscriber_progress_percent=subscriber_progress_percent,
        videos_error=videos_error,
    )


@app.route("/event")
def event():
    return render_template(
        "event.html",
        channel=CHANNEL,
        links=LINKS,
        nav_items=NAV_ITEMS,
        events=EVENTS,
        channel_avatar=_get_channel_avatar_safe(),
    )


@app.route("/einsendung")
def einsendung():
    return render_template(
        "einsendung.html",
        channel=CHANNEL,
        links=LINKS,
        nav_items=NAV_ITEMS,
        form_url=EINSENDUNG_FORM_URL,
        channel_avatar=_get_channel_avatar_safe(),
    )


@app.route("/schiene_und_weiche")
def schiene_und_weiche():
    return render_template(
        "schiene_und_weiche.html",
        channel=CHANNEL,
        nav_items=NAV_ITEMS,
        community=SCHIENE_UND_WEICHE,
        angebote=SCHIENE_ANGEBOTE,
        admins=SCHIENE_ADMINS,
        regeln=SCHIENE_REGELN,
        strafen_hinweis=SCHIENE_STRAFEN_HINWEIS,
        channel_avatar=_get_channel_avatar_safe(),
    )


@app.route("/signale_lernen")
def signale_lernen():
    return render_template(
        "signale_lernen.html",
        channel=CHANNEL,
        nav_items=NAV_ITEMS,
        fragen_pro_runde=signale_daten.FRAGEN_PRO_RUNDE,
        sound_max=signale_daten.SOUND_MAX_ABSPIELEN,
        katalog=signale_daten.baue_katalog(),
        channel_avatar=_get_channel_avatar_safe(),
    )


@app.route("/signale_lernen/fragen")
def signale_lernen_fragen():
    return jsonify(signale_daten.baue_fragen())


# --- Routen für Impressum & Datenschutz (für den Footer) ---

@app.route("/impressum")
def impressum():
    return render_template(
        "impressum.html",
        channel=CHANNEL,
        nav_items=NAV_ITEMS,
        channel_avatar=_get_channel_avatar_safe(),
    )


@app.route("/datenschutz")
def datenschutz():
    return render_template(
        "datenschutz.html",
        channel=CHANNEL,
        nav_items=NAV_ITEMS,
        channel_avatar=_get_channel_avatar_safe(),
    )


@app.errorhandler(404)
def page_not_found(e):
    try:
        return (
            render_template(
                "404.html",
                channel=CHANNEL,
                links=LINKS,
                nav_items=NAV_ITEMS,
                channel_avatar=_get_channel_avatar_safe(),
            ),
            404,
        )
    except Exception as render_err:
        print("404-TEMPLATE-FEHLER:", repr(render_err))
        return "404 – Seite nicht gefunden", 404


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5050, debug=True)