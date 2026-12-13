
import base64
import binascii
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import time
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
          1: "Teriyaki", 0: "Torta"}
TEMP_PASSWORD = "1234"
ADMIN_PROFILE_NAME = "Upcountrylist"
PASSWORD_ITERATIONS = 600_000
TOP_CATEGORIES = ("perolas", "potorro")
SITE_ACCESS_PASSWORD = os.getenv("SITE_ACCESS_PASSWORD")
if SITE_ACCESS_PASSWORD and (
    len(SITE_ACCESS_PASSWORD) < 12 or len(SITE_ACCESS_PASSWORD) > 128
    or not SITE_ACCESS_PASSWORD.strip()
):
    raise RuntimeError("SITE_ACCESS_PASSWORD debe tener entre 12 y 128 caracteres.")
SITE_ACCESS_SALT = b"salsexys-site-access-v1"
SITE_ACCESS_HASH = (
    hashlib.pbkdf2_hmac("sha256", SITE_ACCESS_PASSWORD.encode("utf-8"),
                        SITE_ACCESS_SALT, PASSWORD_ITERATIONS)
    if SITE_ACCESS_PASSWORD else b""
)


def connect():
    db = sqlite3.connect(DATA / "salsexys.sqlite3", timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    return db


def password_record(value):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return salt.hex(), digest.hex()


def valid_password(value):
    if not isinstance(value, str) or not 8 <= len(value) <= 128:
        raise ValueError("La contraseña nueva debe tener entre 8 y 128 caracteres.")
    if value == TEMP_PASSWORD:
        raise ValueError("Elige una contraseña distinta de la temporal.")
    return value


def password_matches(profile, value):
    if not isinstance(value, str):
        return False
    try:
        salt = bytes.fromhex(profile["password_salt"])
        expected = hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), salt, PASSWORD_ITERATIONS).hex()
    except (TypeError, ValueError):
        return False
    return hmac.compare_digest(expected, profile["password_hash"])


def site_password_matches(value):
    if not SITE_ACCESS_PASSWORD or not isinstance(value, str):
        return False
    candidate = hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"),
                                    SITE_ACCESS_SALT, PASSWORD_ITERATIONS)
    return hmac.compare_digest(SITE_ACCESS_HASH, candidate)


def site_session_valid(token):
    if not SITE_ACCESS_PASSWORD:
        return True
    if not isinstance(token, str) or not token:
        return False
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with closing(connect()) as database:
        return database.execute("""SELECT 1 FROM site_sessions
                                   WHERE token_hash=? AND password_hash=? AND expires_at>?""",
                                (token_hash, SITE_ACCESS_HASH.hex(), int(time.time()))).fetchone() is not None


def site_access_login(env, headers):
    size = int(env.get("CONTENT_LENGTH") or 0)
    if not 0 < size <= 2048 or env.get("HTTP_X_SALSEXYS") != "1":
        raise ValueError("Solicitud de acceso inválida.")
    payload = json.loads(env["wsgi.input"].read(size))
    if not site_password_matches(payload.get("password")):
        return "401 Unauthorized", json.dumps({"error": "La contraseña de acceso no es correcta."}).encode()
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    with closing(connect()) as database, database:
        database.execute("DELETE FROM site_sessions WHERE expires_at<=?", (now,))
        database.execute("INSERT INTO site_sessions VALUES (?,?,?)",
                         (hashlib.sha256(token.encode("utf-8")).hexdigest(),
                          SITE_ACCESS_HASH.hex(), now + 43_200))
    secure = "; Secure" if os.getenv("COOKIE_SECURE") == "1" else ""
    headers.append(("Set-Cookie", f"sx_access={token}; Path=/; Max-Age=43200; HttpOnly; SameSite=Lax{secure}"))
    return "200 OK", json.dumps({"ok": True}).encode()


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
    password_migration = "profile_passwords_admin_v1"
    if not database.execute("SELECT 1 FROM app_migrations WHERE name=?",
                            (password_migration,)).fetchone():
        try:
            admin_password = valid_password(os.getenv("ADMIN_INITIAL_PASSWORD"))
        except ValueError as err:
            raise RuntimeError(
                "Configura ADMIN_INITIAL_PASSWORD con una clave propia de al menos 8 caracteres antes del primer inicio."
            ) from err
        profile_columns = {row[1] for row in database.execute("PRAGMA table_info(profiles)")}
        if "password_salt" not in profile_columns:
            database.execute("ALTER TABLE profiles ADD COLUMN password_salt TEXT NOT NULL DEFAULT ''")
        if "password_hash" not in profile_columns:
            database.execute("ALTER TABLE profiles ADD COLUMN password_hash TEXT NOT NULL DEFAULT ''")
        if "must_change_password" not in profile_columns:
            database.execute("ALTER TABLE profiles ADD COLUMN must_change_password INTEGER NOT NULL DEFAULT 1")
        if "is_admin" not in profile_columns:
            database.execute("ALTER TABLE profiles ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")
        admin_first_key = unicodedata.normalize("NFC", ADMIN_PROFILE_NAME).casefold()
        admin = database.execute("""SELECT id FROM profiles
                                    WHERE first_key=? AND surname_key=''""",
                                 (admin_first_key,)).fetchone()
        admin_id = admin[0] if admin else None
        for profile in database.execute("SELECT id FROM profiles").fetchall():
            initial_password = admin_password if profile[0] == admin_id else TEMP_PASSWORD
            salt, digest = password_record(initial_password)
            database.execute("""UPDATE profiles
                                SET password_salt=?,password_hash=?,must_change_password=1,is_admin=?
                                WHERE id=?""",
                             (salt, digest, int(profile[0] == admin_id), profile[0]))
        if admin_id is None:
            salt, digest = password_record(admin_password)
            database.execute("""INSERT INTO profiles
                (first_name,first_key,surname,surname_key,password_salt,password_hash,
                 must_change_password,is_admin)
                VALUES (?,?, '', '', ?, ?, 1, 1)""",
                (ADMIN_PROFILE_NAME, admin_first_key, salt, digest))
        database.execute("DELETE FROM sessions")
        database.execute("INSERT INTO app_migrations(name) VALUES (?)", (password_migration,))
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


def review_comment(value):
    if not isinstance(value, str):
        raise ValueError("Escribe un comentario válido.")
    value = " ".join(unicodedata.normalize("NFC", value).split())
    if not 1 <= len(value) <= 300:
        raise ValueError("El comentario debe tener entre 1 y 300 caracteres.")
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
            profile = db.execute("""SELECT id,password_salt,password_hash FROM profiles
                                    WHERE id=? AND first_key=?""",
                                 (p.get("id"), first.casefold())).fetchone()
            if not profile or not password_matches(profile, p.get("password")):
                raise ValueError("Nombre o contraseña incorrectos.")
            uid = profile["id"]
        else:
            surname = name(p.get("surname")) if matches else ""
            if any(r["surname"].casefold() == surname.casefold() for r in matches):
                raise ValueError("Ya existe ese nombre completo. Agrega tu segundo apellido.")
            salt, digest = password_record(TEMP_PASSWORD)
            uid = db.execute("""INSERT INTO profiles
                (first_name,first_key,surname,surname_key,password_salt,password_hash,
                 must_change_password,is_admin)
                VALUES (?,?,?,?,?,?,1,0)""",
                (first, first.casefold(), surname, surname.casefold(), salt, digest)).lastrowid
        token = secrets.token_urlsafe(32)
        db.execute("INSERT INTO sessions VALUES (?,?)", (token, uid))
        return {"ok": True}, token
    if not uid:
        if op == "state":
            return {"login": True}, None
        raise ValueError("Ingresa a tu perfil.")
    auth = db.execute("SELECT is_admin,must_change_password FROM profiles WHERE id=?", (uid,)).fetchone()
    if not auth:
        raise ValueError("El perfil ya no existe.")
    is_admin = bool(auth["is_admin"])
    must_change_password = bool(auth["must_change_password"])
    if op == "logout":
        db.execute("DELETE FROM sessions WHERE token=?", (key,))
        return {"login": True}, ""
    if must_change_password and op not in ("state", "change_password"):
        raise ValueError("Cambia tu contraseña antes de continuar.")
    if op == "change_password":
        if not must_change_password:
            current = db.execute("""SELECT password_salt,password_hash FROM profiles
                                    WHERE id=?""", (uid,)).fetchone()
            if not password_matches(current, p.get("current_password")):
                raise ValueError("La contraseña actual no es correcta.")
        password = valid_password(p.get("new_password"))
        if password != p.get("confirm_password"):
            raise ValueError("Las contraseñas nuevas no coinciden.")
        salt, digest = password_record(password)
        db.execute("""UPDATE profiles
                      SET password_salt=?,password_hash=?,must_change_password=0
                      WHERE id=?""", (salt, digest, uid))
        db.execute("DELETE FROM sessions WHERE profile_id=? AND token<>?", (uid, key))
        return {"ok": True}, None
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
    elif op == "entry_review":
        entry_id = p.get("entry_id")
        source_profile_id = p.get("source_profile_id", uid)
        score = p.get("score")
        if type(entry_id) is not int or entry_id <= 0:
            raise ValueError("Elige una persona válida.")
        if not db.execute("SELECT 1 FROM entries WHERE id=?", (entry_id,)).fetchone():
            raise ValueError("No se encontró esa persona clasificada.")
        if type(source_profile_id) is not int or source_profile_id <= 0:
            raise ValueError("Elige un perfil de origen válido.")
        if type(score) is not int or score not in SCORES:
            raise ValueError("Elige una salsa.")
        source = db.execute("""SELECT p.image FROM profile_ratings r
                               LEFT JOIN profile_photos p USING(profile_id,entry_id)
                               WHERE r.profile_id=? AND r.entry_id=?""",
                            (source_profile_id, entry_id)).fetchone()
        if not source:
            raise ValueError("Esta persona ya no aparece en ese perfil.")
        db.execute("""INSERT INTO entry_reviews(reviewer_id,entry_id,score)
                      VALUES (?,?,?)
                      ON CONFLICT(reviewer_id,entry_id) DO UPDATE SET score=excluded.score""",
                   (uid, entry_id, score))
        synced_to_list = source_profile_id != uid
        db.execute("""INSERT INTO profile_ratings(profile_id,entry_id,score)
                      VALUES (?,?,?)
                      ON CONFLICT(profile_id,entry_id) DO UPDATE SET score=excluded.score""",
                   (uid, entry_id, score))
        if synced_to_list and source["image"] is not None:
            db.execute("INSERT OR REPLACE INTO profile_photos VALUES (?,?,?)",
                       (uid, entry_id, source["image"]))
        return {"ok": True, "synced_to_list": synced_to_list}, None
    elif op == "entry_comment":
        entry_id = p.get("entry_id")
        if type(entry_id) is not int or entry_id <= 0:
            raise ValueError("Elige una persona válida.")
        if not db.execute("SELECT 1 FROM entries WHERE id=?", (entry_id,)).fetchone():
            raise ValueError("No se encontró esa persona clasificada.")
        comment = review_comment(p.get("comment"))
        db.execute("""INSERT INTO entry_comments(reviewer_id,entry_id,comment)
                      VALUES (?,?,?)
                      ON CONFLICT(reviewer_id,entry_id) DO UPDATE SET comment=excluded.comment""",
                   (uid, entry_id, comment))
    elif op == "remove":
        target_profile = p.get("profile_id", uid)
        if type(target_profile) is not int or (target_profile != uid and not is_admin):
            raise ValueError("No tienes permiso para borrar esta clasificación.")
        deleted = db.execute("DELETE FROM profile_ratings WHERE profile_id=? AND entry_id=?",
                             (target_profile, p.get("id"))).rowcount
        if not deleted:
            raise ValueError("No se encontró esa clasificación.")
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
        sql = "DELETE FROM memorable_photos WHERE id=?"
        args = (memory_id,)
        if not is_admin:
            sql += " AND profile_id=?"
            args += (uid,)
        deleted = db.execute(sql, args).rowcount
        if not deleted:
            raise ValueError("No tienes permiso para borrar esa foto o ya no existe.")
    elif op == "admin_delete_profile":
        if not is_admin:
            raise ValueError("Solo el administrador puede borrar perfiles.")
        profile_id = p.get("id")
        if type(profile_id) is not int or profile_id <= 0 or profile_id == uid:
            raise ValueError("No puedes borrar ese perfil.")
        target = db.execute("SELECT is_admin FROM profiles WHERE id=?", (profile_id,)).fetchone()
        if not target:
            raise ValueError("No se encontró ese perfil.")
        if target["is_admin"] and db.execute("SELECT count(*) FROM profiles WHERE is_admin=1").fetchone()[0] <= 1:
            raise ValueError("No se puede borrar el último perfil administrador.")
        db.execute("DELETE FROM sessions WHERE profile_id=?", (profile_id,))
        db.execute("DELETE FROM voters WHERE profile_id=?", (profile_id,))
        db.execute("DELETE FROM profile_ratings WHERE profile_id=?", (profile_id,))
        db.execute("DELETE FROM entry_reviews WHERE reviewer_id=?", (profile_id,))
        db.execute("DELETE FROM entry_comments WHERE reviewer_id=?", (profile_id,))
        db.execute("DELETE FROM memorable_photos WHERE profile_id=?", (profile_id,))
        db.execute("DELETE FROM top_votes WHERE voter_id=?", (profile_id,))
        db.execute("UPDATE top_entries SET added_by=NULL WHERE added_by=?", (profile_id,))
        db.execute("DELETE FROM profiles WHERE id=?", (profile_id,))
        db.execute("""DELETE FROM ballots
                      WHERE status='Abierta'
                        AND NOT EXISTS (SELECT 1 FROM voters WHERE voters.ballot_id=ballots.id)""")
    elif op in ("top_add", "top_vote"):
        score = p.get("score")
        if type(score) is not int or not 1 <= score <= 10:
            raise ValueError("Elige un número del 1 al 10.")
        if op == "top_add":
            category = p.get("category")
            if category not in TOP_CATEGORIES:
                raise ValueError("Elige un apartado válido.")
            eid = entry(db, p.get("name"))
            db.execute("""INSERT OR IGNORE INTO top_entries(category,entry_id,added_by)
                          VALUES (?,?,?)""", (category, eid, uid))
            top_id = db.execute("SELECT id FROM top_entries WHERE category=? AND entry_id=?",
                                (category, eid)).fetchone()[0]
        else:
            top_id = p.get("id")
            if type(top_id) is not int or not db.execute("SELECT 1 FROM top_entries WHERE id=?",
                                                         (top_id,)).fetchone():
                raise ValueError("No se encontró esa persona en el top.")
        db.execute("""INSERT INTO top_votes(top_id,voter_id,score) VALUES (?,?,?)
                      ON CONFLICT(top_id,voter_id) DO UPDATE SET score=excluded.score""",
                   (top_id, uid, score))
        if op == "top_add" and p.get("photo"):
            image = photo(p["photo"])
            owner = db.execute("SELECT added_by FROM top_entries WHERE id=?", (top_id,)).fetchone()[0]
            has_photo = db.execute("SELECT 1 FROM top_photos WHERE top_id=?", (top_id,)).fetchone()
            if not has_photo or owner == uid or is_admin:
                db.execute("INSERT OR REPLACE INTO top_photos(top_id,image) VALUES (?,?)", (top_id, image))
    elif op == "top_photo":
        top_id = p.get("id")
        row = db.execute("SELECT added_by FROM top_entries WHERE id=?", (top_id,)).fetchone() \
            if type(top_id) is int else None
        if not row:
            raise ValueError("No se encontró esa persona en el top.")
        if row[0] != uid and not is_admin:
            raise ValueError("Solo quien agregó a esta persona o el administrador pueden cambiar su foto.")
        db.execute("INSERT OR REPLACE INTO top_photos(top_id,image) VALUES (?,?)",
                   (top_id, photo(p.get("photo"))))
    elif op == "admin_delete_top":
        if not is_admin:
            raise ValueError("Solo el administrador puede quitar personas del top.")
        top_id = p.get("id")
        if type(top_id) is not int or top_id <= 0:
            raise ValueError("Elige una persona válida.")
        db.execute("DELETE FROM top_votes WHERE top_id=?", (top_id,))
        db.execute("DELETE FROM top_photos WHERE top_id=?", (top_id,))
        if not db.execute("DELETE FROM top_entries WHERE id=?", (top_id,)).rowcount:
            raise ValueError("No se encontró esa persona en el top.")
    elif op == "admin_delete_ballot":
        if not is_admin:
            raise ValueError("Solo el administrador puede borrar votaciones.")
        ballot_id = p.get("id")
        if type(ballot_id) is not int or ballot_id <= 0:
            raise ValueError("Elige una votación válida.")
        if not db.execute("SELECT 1 FROM ballots WHERE id=?", (ballot_id,)).fetchone():
            raise ValueError("No se encontró esa votación.")
        db.execute("DELETE FROM voters WHERE ballot_id=?", (ballot_id,))
        db.execute("DELETE FROM ballots WHERE id=?", (ballot_id,))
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
        memories = rows(db, """SELECT m.id,m.profile_id,m.caption,p.first_name,p.surname
                               FROM memorable_photos m JOIN profiles p ON p.id=m.profile_id
                               ORDER BY m.id DESC""")
        entry_reviews = rows(db, """SELECT r.reviewer_id,r.entry_id,r.score,
                                      p.first_name AS reviewer_first_name,
                                      p.surname AS reviewer_surname
                                      FROM entry_reviews r
                                      JOIN profiles p ON p.id=r.reviewer_id
                                      ORDER BY p.first_key,p.surname_key""")
        entry_comments = rows(db, """SELECT c.reviewer_id,c.entry_id,c.comment,
                                       p.first_name AS reviewer_first_name,
                                       p.surname AS reviewer_surname
                                       FROM entry_comments c
                                       JOIN profiles p ON p.id=c.reviewer_id
                                       ORDER BY p.first_key,p.surname_key""")
        tops = rows(db, """SELECT t.id,t.category,t.added_by,e.display_name,
                           EXISTS(SELECT 1 FROM top_photos ph WHERE ph.top_id=t.id) AS has_photo,
                           avg(v.score) AS mean,count(v.score) AS votes,
                           max(CASE WHEN v.voter_id=? THEN v.score END) AS mine
                           FROM top_entries t JOIN entries e ON e.id=t.entry_id
                           LEFT JOIN top_votes v ON v.top_id=t.id
                           GROUP BY t.id
                           ORDER BY mean IS NULL, mean DESC, votes DESC, e.name_key""", (uid,))
        ballots = rows(db, """SELECT b.id,e.display_name,b.status,count(v.profile_id) AS total,
                              sum(v.choice=1) AS yes,sum(v.choice=0) AS no,
                              max(CASE WHEN v.profile_id=? THEN coalesce(v.choice,-1) END) AS mine
                              FROM ballots b JOIN entries e ON e.id=b.entry_id
                              LEFT JOIN voters v ON v.ballot_id=b.id GROUP BY b.id ORDER BY b.id DESC""", (uid,))
        return dict(uid=uid, profiles=profiles, scores=list(SCORES.items()),
                    ratings=ratings, entry_reviews=entry_reviews, entry_comments=entry_comments,
                    ballots=ballots, memories=memories, tops=tops, is_admin=is_admin,
                    must_change_password=must_change_password), None
    else:
        raise ValueError("Acción desconocida.")
    return {"ok": True}, None


def app(env, start):
    headers = [("Cache-Control", "no-store"), ("X-Content-Type-Options", "nosniff")]
    status, mime = "200 OK", "application/json; charset=utf-8"
    path = env["PATH_INFO"]
    try:
        cookies = SimpleCookie()
        cookies.load(env.get("HTTP_COOKIE", ""))
        access_token = cookies["sx_access"].value if "sx_access" in cookies else ""
        if SITE_ACCESS_PASSWORD and path == "/access" and env["REQUEST_METHOD"] == "POST":
            status, body = site_access_login(env, headers)
        elif SITE_ACCESS_PASSWORD and not site_session_valid(access_token):
            if path == "/" and env["REQUEST_METHOD"] == "GET":
                mime = "text/html; charset=utf-8"
                body = (ROOT / "access.html").read_bytes()
            else:
                raise FileNotFoundError
        else:
            static = {"/": ("index.html", "text/html; charset=utf-8"),
                      "/app.js": ("static/app.js", "text/javascript; charset=utf-8"),
                      "/style.css": ("static/style.css", "text/css; charset=utf-8")}
            if path in static:
                file, mime = static[path]
                body = (ROOT / file).read_bytes()
            else:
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
                    elif user and (m := re.fullmatch(r"/top-photo/(\d+)", path)):
                        item = db.execute("SELECT image FROM top_photos WHERE top_id=?", m.groups()).fetchone()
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

