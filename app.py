"""Salsexys. Servidor WSGI y almacenamiento compartido en SQLite."""
import base64
import binascii
import io
import json
import os
import re
import secrets
import sqlite3
import unicodedata
from contextlib import closing
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from pathlib import Path
from wsgiref.simple_server import make_server

from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("DATA_DIR", ROOT / "data"))
DATA.mkdir(parents=True, exist_ok=True)
SCORES = {20: "Atomic Sauce", 10: "Mango habanero", 9: "Mango habanero",
          8: "Buffalo", 7: "Jerk Jamaicana", 6: "Caribbean Scotch Bonnet",
          5: "Tamarindo chipotle", 4: "Hot BBQ", 3: "BBQ", 2: "Ajo parmesano",
          1: "Teriyaki", 0: "Mostaza Maple"}


def connect():
    db = sqlite3.connect(DATA / "salsexys.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


with closing(connect()) as database:
    database.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]


def name(value):
    if not isinstance(value, str):
        raise ValueError("Escribe un nombre.")
    value = " ".join(unicodedata.normalize("NFC", value).split())
    if not 1 <= len(value) <= 80:
        raise ValueError("Usa entre 1 y 80 caracteres.")
    return value


def entry(db, label):
    label = name(label)
    db.execute("INSERT OR IGNORE INTO entries(display_name,name_key) VALUES (?,?)",
               (label, label.casefold()))
    return db.execute("SELECT id FROM entries WHERE name_key=?", (label.casefold(),)).fetchone()[0]


def month_now():
    return datetime.now(timezone(timedelta(hours=-6))).strftime("%Y-%m")


def photo(raw):
    try:
        data = base64.b64decode(raw, validate=True)
        if len(data) > 6_000_000:
            raise ValueError
        with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as im:
            if im.width * im.height > 24_000_000:
                raise ValueError
            im.thumbnail((1000, 1000))
            out = io.BytesIO()
            ImageOps.exif_transpose(im).convert("RGB").save(out, "JPEG", quality=80)
            return out.getvalue()
    except (ValueError, OSError, TypeError, binascii.Error, Image.DecompressionBombError, UnidentifiedImageError):
        raise ValueError("Usa una foto JPG, PNG o WebP de hasta 6 MB y 24 megapíxeles.")


def resolve_ballot(db, ballot):
    counts = db.execute("""SELECT count(*),count(choice),coalesce(sum(choice),0)
                           FROM voters WHERE ballot_id=?""", (ballot,)).fetchone()
    total, cast, yes = counts
    if yes >= total // 2 + 1:
        status = "Aprobada"
    elif yes + total - cast < total // 2 + 1:
        status = "Rechazada"
    else:
        return
    db.execute("UPDATE ballots SET status=? WHERE id=?", (status, ballot))


def action(db, p, uid, key):
    op = p.get("op")
    month = month_now()
    if op in ("lookup", "register", "login"):
        first = name(p.get("first"))
        matches = rows(db, "SELECT id,first_name,surname FROM profiles WHERE first_key=? ORDER BY id",
                       (first.casefold(),))
        if op == "lookup" and matches:
            return {"matches": matches}, None
        if op == "login":
            ids = [r["id"] for r in matches]
            uid = p.get("id")
            if uid not in ids:
                raise ValueError("Elige un perfil de la lista.")
        else:
            surname = name(p.get("surname")) if matches else ""
            if any(r["surname"].casefold() == surname.casefold() for r in matches):
                raise ValueError("Ya existe ese nombre completo. Agrega tu segundo apellido.")
            uid = db.execute("""INSERT INTO profiles(first_name,first_key,surname,surname_key)
                                VALUES (?,?,?,?)""", (first, first.casefold(), surname, surname.casefold())).lastrowid
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES (?,?)", (token, uid))
        return {"ok": True}, token
    if not uid:
        if op == "state":
            return {"login": True}, None
        raise ValueError("Ingresa a tu perfil.")
    if op == "logout":
        db.execute("DELETE FROM sessions WHERE token=?", (key,))
        return {"login": True}, ""
    if op == "rate":
        score = p.get("score")
        if type(score) is not int or score not in SCORES:
            raise ValueError("Elige una salsa.")
        eid = entry(db, p.get("name"))
        db.execute("""INSERT INTO ratings VALUES (?,?,?,?)
                      ON CONFLICT(profile_id,month,entry_id) DO UPDATE SET score=excluded.score""",
                   (uid, month, eid, score))
        if p.get("photo"):
            db.execute("INSERT OR REPLACE INTO photos VALUES (?,?,?,?)",
                       (uid, month, eid, photo(p["photo"])))
    elif op == "remove":
        db.execute("DELETE FROM ratings WHERE profile_id=? AND month=? AND entry_id=?",
                   (uid, month, p.get("id")))
    elif op == "nominate":
        if db.execute("SELECT 1 FROM ballots WHERE status='Abierta'").fetchone():
            raise ValueError("Ya hay una nominación abierta. Actualiza la página.")
        eid = entry(db, p.get("name"))
        holder = db.execute("SELECT entry_id FROM ballots WHERE status='Aprobada' ORDER BY id DESC LIMIT 1").fetchone()
        if holder and holder[0] == eid:
            raise ValueError("Esa persona ya tiene Buldak.")
        ballot = db.execute("INSERT INTO ballots(entry_id) VALUES (?)", (eid,)).lastrowid
        db.execute("INSERT INTO voters(ballot_id,profile_id) SELECT ?,id FROM profiles", (ballot,))
        db.execute("UPDATE voters SET choice=1 WHERE ballot_id=? AND profile_id=?", (ballot, uid))
        resolve_ballot(db, ballot)
    elif op == "vote":
        choice = p.get("choice")
        if type(choice) is not int or choice not in (1, 0):
            raise ValueError("Elige Sí o No.")
        ballot = p.get("id")
        changed = db.execute("""UPDATE voters SET choice=? WHERE ballot_id=? AND profile_id=?
                                AND choice IS NULL AND EXISTS
                                (SELECT 1 FROM ballots WHERE id=? AND status='Abierta')""",
                             (choice, ballot, uid, ballot)).rowcount
        if not changed:
            raise ValueError("Este voto ya se registró o la votación no está disponible para tu perfil.")
        resolve_ballot(db, ballot)
    elif op == "state":
        selected = p.get("month") or month
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", selected):
            raise ValueError("Elige un mes válido.")
        profiles = rows(db, "SELECT id,first_name,surname FROM profiles ORDER BY first_key,surname_key")
        ratings = rows(db, """SELECT r.*,e.display_name, ph.entry_id IS NOT NULL AS has_photo
                              FROM ratings r JOIN entries e ON e.id=r.entry_id
                              LEFT JOIN photos ph USING(profile_id,month,entry_id)
                              WHERE r.month=? ORDER BY r.score DESC,e.name_key""", (selected,))
        ranking = rows(db, """SELECT e.display_name,avg(score) AS mean,count(*) AS votes
                              FROM ratings r JOIN entries e ON e.id=r.entry_id WHERE month=?
                              GROUP BY e.id ORDER BY mean DESC,e.name_key""", (selected,))
        ballots = rows(db, """SELECT b.id,e.display_name,b.status,count(*) AS total,
                              sum(v.choice=1) AS yes,sum(v.choice=0) AS no,
                              max(CASE WHEN v.profile_id=? THEN coalesce(v.choice,-1) END) AS mine
                              FROM ballots b JOIN entries e ON e.id=b.entry_id
                              JOIN voters v ON v.ballot_id=b.id GROUP BY b.id ORDER BY b.id DESC""", (uid,))
        return dict(uid=uid, current=month, month=selected, scores=list(SCORES.items()),
                    profiles=profiles, ratings=ratings, ranking=ranking, ballots=ballots), None
    else:
        raise ValueError("Acción desconocida.")
    return {"ok": True}, None


def app(env, start):
    headers = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
    status, mime = "200 OK", "application/json; charset=utf-8"
    path = env["PATH_INFO"]
    try:
        static = {"/": ("index.html", "text/html; charset=utf-8"),
                  "/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
                  "/style.css": ("static/style.css", "text/css; charset=utf-8")}
        if path in static:
            file, mime = static[path]
            body = (ROOT / file).read_bytes()
        else:
            cookies = SimpleCookie()
            cookies.load(env.get("HTTP_COOKIE", ""))
            key = cookies["sx"].value if "sx" in cookies else ""
            with closing(connect()) as db, db:
                if path == "/api" and env["REQUEST_METHOD"] == "POST":
                    size = int(env.get("CONTENT_LENGTH") or 0)
                    if not 0 < size <= 8_100_000 or env.get("HTTP_X_SALSEXYS") != "1":
                        raise ValueError("Solicitud inválida o foto demasiado grande.")
                    payload = json.loads(env["wsgi.input"].read(size))
                    db.execute("BEGIN" if payload.get("op") == "state" else "BEGIN IMMEDIATE")
                user = db.execute("SELECT profile_id FROM sessions WHERE token=?", (key,)).fetchone()
                if path == "/api" and env["REQUEST_METHOD"] == "POST":
                    data, token = action(db, payload, user[0] if user else None, key)
                    if token is not None:
                        secure = "; Secure" if os.getenv("COOKIE_SECURE") == "1" else ""
                        headers.append(("Set-Cookie", f"sx={token}; Path=/; HttpOnly; SameSite=Lax{secure}"))
                    body = json.dumps(data).encode()
                elif user and (m := re.fullmatch(r"/photo/(\d+)/(\d{4}-\d{2})/(\d+)", path)):
                    item = db.execute("SELECT image FROM photos WHERE profile_id=? AND month=? AND entry_id=?", m.groups()).fetchone()
                    if not item:
                        raise FileNotFoundError
                    mime, body = "image/jpeg", item[0]
                else:
                    raise FileNotFoundError
    except (ValueError, AttributeError, TypeError) as err:
        status, body = "400 Bad Request", json.dumps({"error": str(err)}).encode()
    except FileNotFoundError:
        status, body = "404 Not Found", b"{}"
    start(status, headers + [("Content-Type", mime), ("Content-Length", str(len(body)))])
    return [body]


if __name__ == "__main__":
    print("Abre http://127.0.0.1:8000 en tu navegador.", flush=True)
    with make_server("127.0.0.1", 8000, app) as server:
        server.serve_forever()

