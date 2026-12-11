"""Өгөгдлийн сангийн давхарга: MySQL (үндсэн) эсвэл SQLite.

Тохиргоог `.env` файлаас (эсвэл орчны хувьсагчаас) уншина:
    DB_ENGINE=mysql        (mysql эсвэл sqlite)
    MYSQL_HOST, MYSQL_PORT, MYSQL_USER, MYSQL_PASSWORD, MYSQL_DB
"""
import os
import sqlite3
import sys

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def load_env(path=os.path.join(BASE_DIR, ".env")):
    """`.env` файлын KEY=VALUE мөрүүдийг уншина (орчны хувьсагчийг дарахгүй)."""
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key, value = key.strip(), value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except FileNotFoundError:
        pass


load_env()

ENGINE = os.environ.get("DB_ENGINE", "mysql").strip().lower()
SQLITE_PATH = os.environ.get("DATABASE", os.path.join(BASE_DIR, "users.db"))
LEGACY_SQLITE = os.path.join(BASE_DIR, "users.db")     # хуучин хэрэглэгчдийг MySQL рүү зөөх эх файл

MYSQL = {
    "host": os.environ.get("MYSQL_HOST", "127.0.0.1"),
    "port": int(os.environ.get("MYSQL_PORT", "3306") or 3306),
    "user": os.environ.get("MYSQL_USER", "root"),
    "password": os.environ.get("MYSQL_PASSWORD", ""),
    "database": os.environ.get("MYSQL_DB", "erhee_mediye"),
}

if ENGINE == "mysql":
    try:
        import pymysql
        import pymysql.cursors
    except ImportError:
        sys.exit("[АЛДАА] PyMySQL суугаагүй байна. Ингэж суулгана: pip install -r requirements.txt")
    IntegrityError = (sqlite3.IntegrityError, pymysql.err.IntegrityError)
else:
    pymysql = None
    IntegrityError = (sqlite3.IntegrityError,)


class Row(dict):
    """dict, гэхдээ row[0] гэж тоон индексээр ч хандаж болно."""

    def __getitem__(self, key):
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


class Result:
    def __init__(self, cur):
        self.cur = cur

    def _row(self, r):
        if r is None:
            return None
        if isinstance(r, dict):
            return Row(r)
        return Row(zip(r.keys(), tuple(r)))     # sqlite3.Row

    def fetchone(self):
        return self._row(self.cur.fetchone())

    def fetchall(self):
        return [self._row(r) for r in self.cur.fetchall()]

    def __iter__(self):
        return iter(self.fetchall())

    @property
    def lastrowid(self):
        return self.cur.lastrowid


class Conn:
    def __init__(self):
        if ENGINE == "mysql":
            self.raw = pymysql.connect(
                charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor, autocommit=False, **MYSQL
            )
        else:
            self.raw = sqlite3.connect(SQLITE_PATH)
            self.raw.row_factory = sqlite3.Row
            self.raw.execute("PRAGMA foreign_keys = ON")

    def execute(self, sql, params=()):
        if ENGINE == "mysql":
            cur = self.raw.cursor()
            cur.execute(sql.replace("?", "%s"), tuple(params))
        else:
            cur = self.raw.execute(sql, tuple(params))
        return Result(cur)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.raw.commit()
        else:
            self.raw.rollback()
        return False

    def commit(self):
        self.raw.commit()

    def close(self):
        try:
            self.raw.close()
        except Exception:
            pass


def ensure_database():
    """MySQL дээр өгөгдлийн сан байхгүй бол үүсгэнэ. Холбогдож чадахгүй бол ойлгомжтой тайлбар хэвлээд зогсоно."""
    if ENGINE != "mysql":
        return
    cfg = dict(MYSQL)
    name = cfg.pop("database")
    try:
        conn = pymysql.connect(charset="utf8mb4", **cfg)
    except pymysql.err.OperationalError as e:
        code = e.args[0] if e.args else 0
        hint = {
            1045: "Хэрэглэгчийн нэр эсвэл нууц үг буруу. `.env` файлын MYSQL_USER, MYSQL_PASSWORD-г шалгана уу "
                  "(MySQL Workbench-д нэвтэрдэг нууц үгээ бичнэ).",
            1698: "Хэрэглэгчийн нэр эсвэл нууц үг буруу. `.env` файлын MYSQL_USER, MYSQL_PASSWORD-г шалгана уу.",
            2003: "MySQL сервер ажиллахгүй байна. XAMPP Control Panel-аас MySQL-ийн Start товчийг дарж (ногооноор гэрэлтэх хүртэл хүлээ), "
                  "MYSQL_HOST, MYSQL_PORT-г `.env` файлд шалгана уу.",
        }.get(code, "MySQL холболтын тохиргоог `.env` файлд шалгана уу.")
        sys.exit(f"\n[АЛДАА] MySQL-д холбогдож чадсангүй ({cfg['host']}:{cfg['port']}, хэрэглэгч {cfg['user']}).\n"
                 f"{hint}\nДэлгэрэнгүй: {e}\n")
    with conn.cursor() as cur:
        cur.execute(f"CREATE DATABASE IF NOT EXISTS `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci")
    conn.commit()
    conn.close()


def columns(db, table):
    if ENGINE == "mysql":
        rows = db.execute(
            "SELECT column_name AS name FROM information_schema.columns WHERE table_schema = ? AND table_name = ?",
            (MYSQL["database"], table),
        ).fetchall()
    else:
        rows = db.execute(f"PRAGMA table_info({table})").fetchall()
    return {r["name"] for r in rows}


SCHEMA_MYSQL = [
    """CREATE TABLE IF NOT EXISTS users (
        id INT AUTO_INCREMENT PRIMARY KEY,
        name VARCHAR(100) NOT NULL,
        email VARCHAR(190) NOT NULL UNIQUE,
        password VARCHAR(255) NOT NULL,
        role VARCHAR(10) NOT NULL DEFAULT 'user',
        created_at VARCHAR(20)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS topics (
        id INT AUTO_INCREMENT PRIMARY KEY,
        title VARCHAR(160) NOT NULL,
        category VARCHAR(60) NOT NULL DEFAULT 'Ерөнхий',
        icon VARCHAR(16) NOT NULL DEFAULT '📘',
        summary VARCHAR(255) NOT NULL DEFAULT '',
        body MEDIUMTEXT NOT NULL,
        created_at VARCHAR(20)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS questions (
        id INT AUTO_INCREMENT PRIMARY KEY,
        text VARCHAR(500) NOT NULL,
        options TEXT NOT NULL,
        correct INT NOT NULL,
        explanation TEXT NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
    """CREATE TABLE IF NOT EXISTS results (
        id INT AUTO_INCREMENT PRIMARY KEY,
        user_id INT NOT NULL,
        score INT NOT NULL,
        total INT NOT NULL,
        created_at VARCHAR(20),
        FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci""",
]

SCHEMA_SQLITE = [
    """CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        email TEXT UNIQUE NOT NULL,
        password TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS topics (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'Ерөнхий',
        icon TEXT NOT NULL DEFAULT '📘',
        summary TEXT NOT NULL DEFAULT '',
        body TEXT NOT NULL DEFAULT '',
        created_at TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS questions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        options TEXT NOT NULL,
        correct INTEGER NOT NULL,
        explanation TEXT NOT NULL DEFAULT ''
    )""",
    """CREATE TABLE IF NOT EXISTS results (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        score INTEGER NOT NULL,
        total INTEGER NOT NULL,
        created_at TEXT
    )""",
]


def create_schema(db):
    for stmt in (SCHEMA_MYSQL if ENGINE == "mysql" else SCHEMA_SQLITE):
        db.execute(stmt)
    # Хуучин SQLite users.db-д шинэ баганууд нэмэх (өгөгдөл устахгүй)
    cols = columns(db, "users")
    if "role" not in cols:
        db.execute("ALTER TABLE users ADD COLUMN role VARCHAR(10) NOT NULL DEFAULT 'user'")
    if "created_at" not in cols:
        db.execute("ALTER TABLE users ADD COLUMN created_at VARCHAR(20)")


def import_legacy_users(db):
    """MySQL дээр users хоосон бол хуучин SQLite users.db доторх хэрэглэгчдийг (нууц үгийн hash-тай нь) зөөнө."""
    if ENGINE != "mysql" or not os.path.exists(LEGACY_SQLITE):
        return 0
    if db.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]:
        return 0
    moved = 0
    try:
        old = sqlite3.connect(f"file:{LEGACY_SQLITE}?mode=ro", uri=True)
        old.row_factory = sqlite3.Row
        for u in old.execute("SELECT name, email, password FROM users").fetchall():
            db.execute(
                "INSERT INTO users (name, email, password, role) VALUES (?, ?, ?, 'user')",
                (u["name"], u["email"], u["password"]),
            )
            moved += 1
        old.close()
    except sqlite3.Error:
        pass
    return moved
