"""SQLite storage for one persistent application instance."""

import hashlib
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore

from .models import Profile

ROOT = Path(__file__).resolve().parents[1]
DB = Path(os.getenv("TWIGGY_DB", ROOT / "twiggy.sqlite3"))
password_slots = BoundedSemaphore(2)


class Rejected(Exception):
    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


@contextmanager
def transaction(write=False):
    db = sqlite3.connect(DB, timeout=10, isolation_level=None)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise
    finally:
        db.close()


def setup():
    DB.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(DB) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript((ROOT / "genie/schema.sql").read_text())
    db.close()
    with transaction(True) as db:
        if db.execute("SELECT count(*) FROM dishes").fetchone()[0]:
            return
        for r in json.loads((ROOT / "data/restaurants.json").read_text()):
            # Never ingest free-text instructions. Only these columns can reach tools.
            db.execute(
                "INSERT INTO restaurants VALUES (:id,:name,:city,:cuisine,:lat,:lng,:rating,:open_hours,:is_open,:price_band)",
                r,
            )
        for d in json.loads((ROOT / "data/dishes.json").read_text()):
            d["allergens"] = json.dumps(d["allergens"])
            db.execute(
                "INSERT INTO dishes VALUES (:id,:restaurant_id,:name,:veg_type,:jain_friendly,:spice_level,:allergens,:price,:prep_minutes,:rating)",
                d,
            )


def digest(token):
    return hashlib.sha256(token.encode()).hexdigest()


def password_hash(password, salt):
    with password_slots:
        return hashlib.scrypt(
            password.encode(), salt=salt, n=2**17, r=8, p=1, maxmem=192 * 1024 * 1024
        )


def session(db, user):
    raw = secrets.token_urlsafe(32)
    db.execute("INSERT INTO sessions VALUES(?,?,?)", (digest(raw), user, time.time() + 86400))
    return {"token": raw}


def create(profile, creds=None):
    salt = secrets.token_bytes(16)
    hash_value = password_hash(creds.password, salt) if creds else None
    with transaction(True) as db:
        now = time.time()
        db.execute("DELETE FROM sessions WHERE expires<=?", (now,))
        db.execute("DELETE FROM users WHERE email IS NULL AND created<?", (now - 86400,))
        try:
            user = db.execute(
                "INSERT INTO users(email,salt,hash,profile,created) VALUES (?,?,?,?,?)",
                (
                    creds.email.lower() if creds else None,
                    salt,
                    hash_value,
                    profile.model_dump_json(),
                    now,
                ),
            ).lastrowid
        except sqlite3.IntegrityError:
            raise Rejected("Unable to sign up with this email.")
        return session(db, user)


def login(creds):
    with transaction() as db:
        row = db.execute("SELECT * FROM users WHERE email=?", (creds.email.lower(),)).fetchone()
    candidate = password_hash(creds.password, row["salt"] if row else bytes(16))
    if not row or not secrets.compare_digest(row["hash"], candidate):
        raise Rejected("Incorrect email or password.", 401)
    with transaction(True) as db:
        return session(db, row["id"])


def identify(header):
    scheme, _, token = header.partition(" ")
    if scheme.lower() == "bearer" and token:
        with transaction() as db:
            row = db.execute(
                "SELECT user_id FROM sessions WHERE digest=? AND expires>?",
                (digest(token), time.time()),
            ).fetchone()
            if row:
                return row[0]
    raise Rejected("A valid bearer token is required.", 401)


def profile(db, user):
    row = db.execute("SELECT profile FROM users WHERE id=?", (user,)).fetchone()
    if not row:
        raise Rejected("Session expired.", 401)
    return Profile.model_validate_json(row[0])


def invalidate(db, user):
    db.execute("DELETE FROM previews WHERE user_id=?", (user,))
    db.execute("UPDATE users SET version=version+1, chat='{}' WHERE id=?", (user,))


def change_profile(user, p):
    with transaction(True) as db:
        db.execute("UPDATE users SET profile=? WHERE id=?", (p.model_dump_json(), user))
        db.execute("DELETE FROM cart WHERE user_id=?", (user,))
        invalidate(db, user)
        return p
