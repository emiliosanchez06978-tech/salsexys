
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
from http.cookies import SimpleCookie
from pathlib import Path
from urllib.parse import urlsplit
from wsgiref.simple_server import make_server

from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parent
DATA = Path(os.getenv("DATA_DIR", ROOT / "data"))
DATA.mkdir(parents=True, exist_ok=True)
SCORES = {20: "Atomic Spice", 10: "Mango habanero", 9: "Buffalo",
          8: "Jerk Jamaicana", 7: "Kung pao", 6: "Caribbean Scotch Bonnet",
          5: "Tamarindo chipotle", 4: "Hot BBQ", 3: "BBQ", 2: "Ajo parmesano",
          1: "Teriyaki", 0: "Mostaza Maple"}


def connect():
    db = sqlite3.connect(DATA / "salsexys.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


with closing(connect()) as database:
    database.executescript((ROOT / "schema.sql").read_text(encoding="utf-8"))
    tables = {row[0] for row in database.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    )}
    migration = "persistent_profile_ratings_v1"
    migrated = database.execute("SELECT 1 FROM app_migrations WHERE name=?", (migration,)).fetchone()
    if not migrated:
        if "ratings" in tables:
            database.execute("""INSERT OR IGNORE INTO profile_ratings(profile_id,entry_id,score)
                                SELECT profile_id,entry_id,score FROM ratings""")
            database.execute("""UPDATE profile_ratings SET score=(
                                    SELECT score FROM ratings
                                    WHERE ratings.profile_id=profile_ratings.profile_id
                                      AND ratings.entry_id=profile_ratings.entry_id
                                    ORDER BY month DESC LIMIT 1
                                )
                                WHERE EXISTS (
                                    SELECT 1 FROM ratings
                                    WHERE ratings.profile_id=profile_ratings.profile_id
                                      AND ratings.entry_id=profile_ratings.entry_id
                                )""")
        if "profile_names" in tables:
            database.execute("""INSERT OR IGNORE INTO profile_ratings(profile_id,entry_id,score)
                                SELECT profile_id,entry_id,NULL FROM profile_names""")
        if "photos" in tables:
            database.execute("""INSERT OR IGNORE INTO profile_photos(profile_id,entry_id,image)
                                SELECT p.profile_id,p.entry_id,p.image FROM photos p
                                WHERE p.month=(SELECT MAX(old.month) FROM photos old
                                               WHERE old.profile_id=p.profile_id
                                                 AND old.entry_id=p.entry_id)""")
        database.execute("INSERT INTO app_migrations(name) VALUES (?)", (migration,))
    social_migration = "classified_entry_social_url_v1"
    if not database.execute("SELECT 1 FROM app_migrations WHERE name=?",
                            (social_migration,)).fetchone():
        entry_columns = {row[1] for row in database.execute("PRAGMA table_info(entries)")}
        if "social_url" not in entry_columns:
            database.execute("ALTER TABLE entries ADD COLUMN social_url TEXT NOT NULL DEFAULT ''")
        database.execute("INSERT INTO app_migrations(name) VALUES (?)", (social_migration,))
    database.commit()


def rows(db, sql, args=()):
    return [dict(row) for row in db.execute(sql, args)]


def name(value):
    if not isinstance(value, str):
        raise ValueError("Escribe un nombre.")
    value = " ".join(unicodedata.normalize("NFC", value).split())
    if not 1 <= len(value) <= 80:
        raise ValueError("Usa entre 1 y 80 caracteres.")
    return value


def caption(value):
    if not isinstance(value, str):
        raise ValueError("Escribe una descripción válida.")
    value = " ".join(unicodedata.normalize("NFC", value).split())
    if len(value) > 200:
        raise ValueError("La descripción puede tener hasta 200 caracteres.")
    return value


def social_url(value):
    if not isinstance(value, str):
        raise ValueError("Agrega un enlace válido de Instagram o TikTok.")
    value = value.strip()
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        valid = (
            parsed.scheme == "https"
            and parsed.hostname in {"instagram.com", "www.instagram.com", "tiktok.com", "www.tiktok.com"}
            and parsed.username is None
            and parsed.password is None
            and parsed.port is None
            and parsed.path not in ("", "/")
            and not any(char.isspace() for char in value)
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Usa el enlace HTTPS de un perfil de Instagram o TikTok.")
    return value


def entry(db, label):
    label = name(label)
    db.execute("INSERT OR IGNORE INTO entries(display_name,name_key) VALUES (?,?)",
               (label, label.casefold()))
    return db.execute("SELECT id FROM entries WHERE name_key=?", (label.casefold(),)).fetchone()[0]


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
                                VALUES (?,?,?,?)""",
                             (first, first.casefold(), surname, surname.casefold())).lastrowid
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
        link = social_url(p.get("social_url", ""))
        eid = entry(db, p.get("name"))
        if link:
            db.execute("UPDATE entries SET social_url=? WHERE id=?", (link, eid))
        db.execute("""INSERT INTO profile_ratings VALUES (?,?,?)
                      ON CONFLICT(profile_id,entry_id) DO UPDATE SET score=excluded.score""",
                   (uid, eid, score))
        if p.get("photo"):
            db.execute("INSERT OR REPLACE INTO profile_photos VALUES (?,?,?)",
                       (uid, eid, photo(p["photo"])))
    elif op == "remove":
        db.execute("DELETE FROM profile_ratings WHERE profile_id=? AND entry_id=?",
                   (uid, p.get("id")))
    elif op == "profile":
        first = name(p.get("first"))
        raw_surname = p.get("surname", "")
        if not isinstance(raw_surname, str):
            raise ValueError("Escribe un apellido válido.")
        surname = name(raw_surname) if raw_surname.strip() else ""
        if db.execute("""SELECT 1 FROM profiles
                         WHERE first_key=? AND surname_key=? AND id<>?""",
                      (first.casefold(), surname.casefold(), uid)).fetchone():
            raise ValueError("Ya existe ese nombre completo. Agrega tu segundo apellido.")
        db.execute("""UPDATE profiles
                      SET first_name=?,first_key=?,surname=?,surname_key=?
                      WHERE id=?""",
                   (first, first.casefold(), surname, surname.casefold(), uid))
    elif op == "memory_add":
        image = photo(p.get("photo"))
        description = caption(p.get("caption", ""))
        db.execute("""INSERT INTO memorable_photos(profile_id,caption,image)
                      VALUES (?,?,?)""", (uid, description, image))
    elif op == "memory_delete":
        memory_id = p.get("id")
        if type(memory_id) is not int or memory_id <= 0:
            raise ValueError("Elige una foto válida.")
        deleted = db.execute("""DELETE FROM memorable_photos
                                WHERE id=? AND profile_id=?""", (memory_id, uid)).rowcount
        if not deleted:
            raise ValueError("Solo puedes borrar las fotos que tú subiste.")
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
        profiles = rows(db, "SELECT id,first_name,surname FROM profiles ORDER BY first_key,surname_key")
        ratings = rows(db, """SELECT r.profile_id,r.entry_id,r.score,e.display_name,
                              e.social_url,
                              p.entry_id IS NOT NULL AS has_photo
                              FROM profile_ratings r JOIN entries e ON e.id=r.entry_id
                              LEFT JOIN profile_photos p USING(profile_id,entry_id)
                              ORDER BY r.score DESC,e.name_key""")
        ranking = rows(db, """SELECT e.display_name,e.social_url,avg(r.score) AS mean,count(r.score) AS votes
                              FROM profile_ratings r JOIN entries e ON e.id=r.entry_id
                              WHERE r.score IS NOT NULL
                              GROUP BY e.id ORDER BY mean DESC,e.name_key""")
        memories = rows(db, """SELECT m.id,m.profile_id,m.caption,p.first_name,p.surname
                               FROM memorable_photos m JOIN profiles p ON p.id=m.profile_id
                               ORDER BY m.id DESC""")
        ballots = rows(db, """SELECT b.id,e.display_name,b.status,count(*) AS total,
                              sum(v.choice=1) AS yes,sum(v.choice=0) AS no,
                              max(CASE WHEN v.profile_id=? THEN coalesce(v.choice,-1) END) AS mine
                              FROM ballots b JOIN entries e ON e.id=b.entry_id
                              JOIN voters v ON v.ballot_id=b.id GROUP BY b.id ORDER BY b.id DESC""", (uid,))
        return dict(uid=uid, profiles=profiles, scores=list(SCORES.items()),
                    ratings=ratings, ranking=ranking, ballots=ballots,
                    memories=memories), None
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
                elif user and (m := re.fullmatch(r"/photo/(\d+)/(\d+)", path)):
                    item = db.execute("""SELECT image FROM profile_photos
                                         WHERE profile_id=? AND entry_id=?""", m.groups()).fetchone()
                    if not item:
                        raise FileNotFoundError
                    mime, body = "image/jpeg", item[0]
                elif user and (m := re.fullmatch(r"/memory/(\d+)", path)):
                    item = db.execute("SELECT image FROM memorable_photos WHERE id=?", m.groups()).fetchone()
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

