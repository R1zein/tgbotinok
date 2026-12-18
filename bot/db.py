import json
import os
import time
from typing import Any, Iterable

import aiosqlite

from .features import GLOBAL_FEATURES, GROUP_DEFAULTS, USER_DEFAULTS

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
    id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    settings TEXT NOT NULL DEFAULT '{}',
    is_banned INTEGER NOT NULL DEFAULT 0,
    started INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS chats(
    id INTEGER PRIMARY KEY,
    title TEXT,
    type TEXT,
    settings TEXT NOT NULL DEFAULT '{}',
    active INTEGER NOT NULL DEFAULT 1,
    created_at INTEGER
);
CREATE TABLE IF NOT EXISTS global_settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS chat_members(
    chat_id INTEGER, user_id INTEGER, first_name TEXT, username TEXT, last_seen INTEGER,
    PRIMARY KEY(chat_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_cm_username ON chat_members(chat_id, username);
CREATE TABLE IF NOT EXISTS warns(
    chat_id INTEGER, user_id INTEGER, count INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(chat_id, user_id)
);
CREATE TABLE IF NOT EXISTS economy(
    chat_id INTEGER, user_id INTEGER,
    balance INTEGER NOT NULL DEFAULT 0, last_bonus INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(chat_id, user_id)
);
CREATE TABLE IF NOT EXISTS cooldowns(
    chat_id INTEGER, user_id INTEGER, action TEXT, ts INTEGER,
    PRIMARY KEY(chat_id, user_id, action)
);
CREATE TABLE IF NOT EXISTS group_nicks(
    chat_id INTEGER, user_id INTEGER, alias TEXT,
    PRIMARY KEY(chat_id, alias)
);
CREATE TABLE IF NOT EXISTS group_ai_history(
    chat_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    author TEXT NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY(chat_id, message_id)
);
CREATE TRIGGER IF NOT EXISTS trim_group_ai_history AFTER INSERT ON group_ai_history
BEGIN
    DELETE FROM group_ai_history WHERE chat_id=NEW.chat_id AND message_id <= (
        SELECT message_id FROM group_ai_history WHERE chat_id=NEW.chat_id
        ORDER BY message_id DESC LIMIT 1 OFFSET 512
    );
END;
CREATE TABLE IF NOT EXISTS member_tone(
    chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, calm INTEGER NOT NULL,
    message_id INTEGER NOT NULL, PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS member_context(
    chat_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL,
    message_id INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY(chat_id, user_id, message_id)
);
CREATE TRIGGER IF NOT EXISTS trim_member_context AFTER INSERT ON member_context
BEGIN
    DELETE FROM member_context
    WHERE chat_id=NEW.chat_id AND user_id=NEW.user_id AND message_id <= (
        SELECT message_id FROM member_context WHERE chat_id=NEW.chat_id AND user_id=NEW.user_id
        ORDER BY message_id DESC LIMIT 1 OFFSET 40
    );
END;
CREATE TABLE IF NOT EXISTS user_style(
    user_id INTEGER PRIMARY KEY, samples TEXT NOT NULL DEFAULT '[]', updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS marriages(
    chat_id INTEGER, user1 INTEGER, user2 INTEGER, since INTEGER,
    PRIMARY KEY(chat_id, user1, user2)
);
CREATE TABLE IF NOT EXISTS agents(
    owner INTEGER PRIMARY KEY, enabled INTEGER DEFAULT 0, name TEXT DEFAULT '',
    offset INTEGER DEFAULT 180, reminder TEXT DEFAULT '08:00', reminded TEXT DEFAULT '',
    plan_date TEXT DEFAULT '', plan TEXT DEFAULT '', active_at INTEGER DEFAULT 0,
    busy_until INTEGER DEFAULT 0, activity TEXT DEFAULT '', all_chats INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS agent_contacts(
    owner INTEGER, peer INTEGER, name TEXT, relation TEXT, priority INTEGER DEFAULT 0,
    share TEXT DEFAULT 'нет', scenario TEXT DEFAULT '', restricted INTEGER DEFAULT 0, last_reply INTEGER DEFAULT 0,
    PRIMARY KEY(owner,peer)
);
CREATE TABLE IF NOT EXISTS agent_jobs(
    id INTEGER PRIMARY KEY, owner INTEGER, peer INTEGER, due INTEGER, body TEXT,
    status TEXT DEFAULT 'pending'
);
CREATE INDEX IF NOT EXISTS agent_due ON agent_jobs(status,due);
CREATE TABLE IF NOT EXISTS agent_events(
    owner INTEGER, peer INTEGER, mid INTEGER, created INTEGER, request TEXT DEFAULT '',
    answer TEXT DEFAULT '', PRIMARY KEY(owner,peer,mid)
);
CREATE TABLE IF NOT EXISTS agent_pending(
    owner INTEGER, peer INTEGER, mid INTEGER, bc_id TEXT NOT NULL, due INTEGER NOT NULL,
    PRIMARY KEY(owner,peer)
);
CREATE INDEX IF NOT EXISTS agent_pending_due ON agent_pending(due);
CREATE TRIGGER IF NOT EXISTS cancel_agent_reply AFTER DELETE ON agent_events BEGIN
    DELETE FROM agent_pending WHERE owner=OLD.owner AND peer=OLD.peer AND mid=OLD.mid;
END;
CREATE TRIGGER IF NOT EXISTS pause_agent AFTER UPDATE OF enabled ON agents WHEN NEW.enabled=0 BEGIN
    DELETE FROM agent_pending WHERE owner=NEW.owner;
END;
CREATE TRIGGER IF NOT EXISTS revoke_agent AFTER DELETE ON agents BEGIN
    DELETE FROM agent_contacts WHERE owner=OLD.owner;
    DELETE FROM agent_jobs WHERE owner=OLD.owner;
    DELETE FROM agent_events WHERE owner=OLD.owner;
END;
CREATE TRIGGER IF NOT EXISTS remove_agent_peer AFTER DELETE ON agent_contacts BEGIN
    DELETE FROM agent_jobs WHERE owner=OLD.owner AND peer=OLD.peer;
    DELETE FROM agent_events WHERE owner=OLD.owner AND peer=OLD.peer;
END;
CREATE TABLE IF NOT EXISTS business_connections(
    id TEXT PRIMARY KEY, user_id INTEGER, user_chat_id INTEGER,
    enabled INTEGER, can_reply INTEGER, can_delete INTEGER, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS business_messages(
    bc_id TEXT, chat_id INTEGER, message_id INTEGER,
    from_id INTEGER, from_name TEXT, from_username TEXT,
    text TEXT, media_type TEXT, file_id TEXT, date INTEGER,
    PRIMARY KEY(bc_id, chat_id, message_id)
);
CREATE INDEX IF NOT EXISTS idx_bm_date ON business_messages(date);
CREATE TABLE IF NOT EXISTS business_chat_modes(
    owner_id INTEGER, chat_id INTEGER,
    style TEXT NOT NULL DEFAULT 'none',
    clone INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(owner_id, chat_id)
);
CREATE TABLE IF NOT EXISTS business_mutes(
    owner_id INTEGER, chat_id INTEGER, bc_id TEXT, since INTEGER,
    PRIMARY KEY(owner_id, chat_id)
);
CREATE TABLE IF NOT EXISTS games(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT, chat_id INTEGER, bc_id TEXT, message_id INTEGER,
    p1 INTEGER, p2 INTEGER, p1_name TEXT, p2_name TEXT,
    state TEXT, status TEXT, created_at INTEGER, updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS gift_collections(
    slug TEXT PRIMARY KEY, title TEXT, gift_id INTEGER,
    last_num INTEGER, status TEXT NOT NULL DEFAULT 'new', updated_at INTEGER
);
CREATE TABLE IF NOT EXISTS gift_subs(
    user_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    all_collections INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS gift_sub_collections(
    user_id INTEGER, slug TEXT, PRIMARY KEY(user_id, slug)
);
CREATE TABLE IF NOT EXISTS gift_attrs(
    slug TEXT, kind TEXT, name TEXT, rarity TEXT, sort_key INTEGER,
    PRIMARY KEY(slug, kind, name)
);
CREATE TABLE IF NOT EXISTS resale_subs(
    user_id INTEGER PRIMARY KEY,
    enabled INTEGER NOT NULL DEFAULT 0,
    currency TEXT NOT NULL DEFAULT 'any',
    discount INTEGER NOT NULL DEFAULT 20,
    all_collections INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS resale_sub_collections(
    user_id INTEGER, slug TEXT, PRIMARY KEY(user_id, slug)
);
CREATE TABLE IF NOT EXISTS gift_sub_attrs(
    user_id INTEGER, kind TEXT, slug TEXT, name TEXT,
    PRIMARY KEY(user_id, kind, slug, name)
);
CREATE TABLE IF NOT EXISTS username_watch(
    user_id INTEGER, username TEXT, status TEXT, created_at INTEGER,
    PRIMARY KEY(user_id, username)
);
"""


def now() -> int:
    return int(time.time())


class Database:
    def __init__(self, path: str):
        self.path = path
        self.conn: aiosqlite.Connection | None = None
        self._global_cache: dict[str, str] = {}

    # ---------- базовое ----------
    async def connect(self) -> None:
        if os.path.dirname(self.path):
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.conn = await aiosqlite.connect(self.path)
        self.conn.row_factory = aiosqlite.Row
        await self.conn.execute("PRAGMA journal_mode=WAL")
        await self.conn.executescript(SCHEMA)
        await self._migrate()
        await self.conn.commit()
        async with self.conn.execute("SELECT key, value FROM global_settings") as cur:
            self._global_cache = {r["key"]: r["value"] for r in await cur.fetchall()}

    async def _migrate(self) -> None:
        """Добавляет столбцы, появившиеся в новых версиях, в уже существующую базу."""
        async with self.conn.execute("PRAGMA table_info(users)") as cur:
            user_cols = {row["name"] for row in await cur.fetchall()}
        if "ban_order" not in user_cols:
            await self.conn.execute("BEGIN IMMEDIATE")
            await self.conn.execute("ALTER TABLE users ADD COLUMN ban_order INTEGER NOT NULL DEFAULT 0")
            if await self.scalar("SELECT 1 FROM sqlite_master WHERE type='table' AND name='ai_ignore'"):
                await self.conn.execute(
                    "INSERT INTO users(id,is_banned,created_at) SELECT user_id,1,? FROM ai_ignore "
                    "WHERE enabled=1 ON CONFLICT(id) DO UPDATE SET is_banned=1", (now(),))
            else:
                await self.conn.execute(
                    "INSERT INTO users(id,is_banned,created_at) VALUES(5395604971,1,?) "
                    "ON CONFLICT(id) DO UPDATE SET is_banned=1", (now(),))
            await self.conn.commit()
        async with self.conn.execute("PRAGMA table_info(business_messages)") as cur:
            cols = {r["name"] for r in await cur.fetchall()}
        if "media_saved" not in cols:
            await self.conn.execute(
                "ALTER TABLE business_messages ADD COLUMN media_saved INTEGER NOT NULL DEFAULT 0"
            )
        if "auto" not in cols:
            # 1 — сообщение отправил чужой бизнес-бот (его правки/удаление не показываем)
            await self.conn.execute(
                "ALTER TABLE business_messages ADD COLUMN auto INTEGER NOT NULL DEFAULT 0"
            )

    async def close(self) -> None:
        if self.conn:
            await self.conn.close()

    async def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        cur = await self.conn.execute(sql, tuple(params))
        await self.conn.commit()
        return cur.lastrowid

    async def fetchone(self, sql: str, params: Iterable[Any] = ()) -> aiosqlite.Row | None:
        async with self.conn.execute(sql, tuple(params)) as cur:
            return await cur.fetchone()

    async def fetchall(self, sql: str, params: Iterable[Any] = ()) -> list[aiosqlite.Row]:
        async with self.conn.execute(sql, tuple(params)) as cur:
            return list(await cur.fetchall())

    async def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        row = await self.fetchone(sql, params)
        return row[0] if row else None

    # ---------- глобальные функции ----------
    def feature_enabled(self, key: str) -> bool:
        return self._global_cache.get(f"feature:{key}", "1") == "1"

    async def set_feature(self, key: str, enabled: bool) -> None:
        assert key in GLOBAL_FEATURES
        k = f"feature:{key}"
        self._global_cache[k] = "1" if enabled else "0"
        await self.execute(
            "INSERT INTO global_settings(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (k, self._global_cache[k]),
        )

    # ---------- пользователи ----------
    async def upsert_user(self, user_id: int, username: str | None, first_name: str | None,
                          started: bool = False) -> None:
        await self.execute(
            "INSERT INTO users(id, username, first_name, started, created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET username=excluded.username, "
            "first_name=excluded.first_name, started=MAX(users.started, excluded.started)",
            (user_id, username, first_name, int(started), now()),
        )

    async def is_banned(self, user_id: int) -> bool:
        return bool(await self.scalar("SELECT is_banned FROM users WHERE id=?", (user_id,)))

    async def set_banned(self, user_id: int, banned: bool) -> None:
        if not banned:
            await self.execute("UPDATE users SET is_banned=0 WHERE id=?", (user_id,))
            return
        await self.execute(
            "INSERT INTO users(id,is_banned,created_at,ban_order) "
            "SELECT ?,1,?,COALESCE(MAX(ban_order),0)+1 FROM users WHERE 1 "
            "ON CONFLICT(id) DO UPDATE SET is_banned=1,ban_order=excluded.ban_order "
            "WHERE users.is_banned=0", (user_id, now()),
        )

    async def blacklist_page(self, page: int):
        return await self.fetchall(
            "SELECT id, COALESCE(username,(SELECT username FROM chat_members WHERE user_id=users.id "
            "ORDER BY last_seen DESC LIMIT 1)) AS username FROM users WHERE is_banned=1 "
            "ORDER BY ban_order DESC,id LIMIT 11 OFFSET ?", (page * 10,))

    async def lookup_username(self, username: str):
        return await self.fetchall(
            "SELECT id FROM users WHERE username=? COLLATE NOCASE UNION "
            "SELECT user_id FROM chat_members WHERE username=? COLLATE NOCASE LIMIT 2",
            (username, username))

    async def get_user_settings(self, user_id: int) -> dict:
        raw = await self.scalar("SELECT settings FROM users WHERE id=?", (user_id,))
        data = dict(USER_DEFAULTS)
        if raw:
            data.update(json.loads(raw))
        return data

    async def set_user_setting(self, user_id: int, key: str, value: Any) -> dict:
        settings = await self.get_user_settings(user_id)
        settings[key] = value
        await self.execute(
            "INSERT INTO users(id, settings, created_at) VALUES(?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET settings=excluded.settings",
            (user_id, json.dumps(settings), now()),
        )
        return settings

    # ---------- чаты ----------
    async def upsert_chat(self, chat_id: int, title: str | None, chat_type: str,
                          active: bool = True) -> None:
        await self.execute(
            "INSERT INTO chats(id, title, type, active, created_at) VALUES(?,?,?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET title=excluded.title, type=excluded.type, "
            "active=excluded.active",
            (chat_id, title, chat_type, int(active), now()),
        )

    async def get_chat_settings(self, chat_id: int) -> dict:
        raw = await self.scalar("SELECT settings FROM chats WHERE id=?", (chat_id,))
        data = dict(GROUP_DEFAULTS)
        if raw:
            data.update(json.loads(raw))
        return data

    async def set_chat_setting(self, chat_id: int, key: str, value: Any) -> dict:
        settings = await self.get_chat_settings(chat_id)
        settings[key] = value
        await self.execute(
            "INSERT INTO chats(id, settings, created_at) VALUES(?,?,?) "
            "ON CONFLICT(id) DO UPDATE SET settings=excluded.settings",
            (chat_id, json.dumps(settings), now()),
        )
        return settings

    async def group_feature(self, chat_id: int, key: str) -> bool:
        if not self.feature_enabled(key):
            return False
        return bool((await self.get_chat_settings(chat_id)).get(key, True))

    # ---------- участники ----------
    async def touch_member(self, chat_id: int, user_id: int, first_name: str | None,
                           username: str | None) -> None:
        await self.execute(
            "INSERT INTO chat_members(chat_id, user_id, first_name, username, last_seen) "
            "VALUES(?,?,?,?,?) ON CONFLICT(chat_id, user_id) DO UPDATE SET "
            "first_name=excluded.first_name, username=excluded.username, last_seen=excluded.last_seen",
            (chat_id, user_id, first_name, username.lower() if username else None, now()),
        )

    async def remove_member(self, chat_id: int, user_id: int) -> None:
        await self.execute("DELETE FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, user_id))

    async def find_member_by_username(self, chat_id: int, username: str) -> aiosqlite.Row | None:
        return await self.fetchone(
            "SELECT * FROM chat_members WHERE chat_id=? AND username=?",
            (chat_id, username.lstrip("@").lower()),
        )

    async def get_member(self, chat_id: int, user_id: int) -> aiosqlite.Row | None:
        return await self.fetchone(
            "SELECT * FROM chat_members WHERE chat_id=? AND user_id=?", (chat_id, user_id)
        )

    async def list_members(self, chat_id: int) -> list[aiosqlite.Row]:
        return await self.fetchall(
            "SELECT * FROM chat_members WHERE chat_id=? ORDER BY last_seen DESC", (chat_id,)
        )

    # ---------- варны ----------
    async def add_warn(self, chat_id: int, user_id: int, delta: int = 1) -> int:
        await self.execute(
            "INSERT INTO warns(chat_id, user_id, count) VALUES(?,?,MAX(?,0)) "
            "ON CONFLICT(chat_id, user_id) DO UPDATE SET count=MAX(warns.count + ?, 0)",
            (chat_id, user_id, delta, delta),
        )
        return await self.get_warns(chat_id, user_id)

    async def get_warns(self, chat_id: int, user_id: int) -> int:
        return await self.scalar(
            "SELECT count FROM warns WHERE chat_id=? AND user_id=?", (chat_id, user_id)
        ) or 0

    async def reset_warns(self, chat_id: int, user_id: int) -> None:
        await self.execute("DELETE FROM warns WHERE chat_id=? AND user_id=?", (chat_id, user_id))

    # ---------- экономика ----------
    START_BALANCE = 1000

    async def get_balance(self, chat_id: int, user_id: int) -> int:
        row = await self.fetchone(
            "SELECT balance FROM economy WHERE chat_id=? AND user_id=?", (chat_id, user_id)
        )
        if row is None:
            await self.execute(
                "INSERT OR IGNORE INTO economy(chat_id, user_id, balance) VALUES(?,?,?)",
                (chat_id, user_id, self.START_BALANCE),
            )
            return self.START_BALANCE
        return row["balance"]

    async def add_balance(self, chat_id: int, user_id: int, delta: int) -> int:
        await self.get_balance(chat_id, user_id)
        await self.execute(
            "UPDATE economy SET balance=balance+? WHERE chat_id=? AND user_id=?",
            (delta, chat_id, user_id),
        )
        return await self.get_balance(chat_id, user_id)

    async def try_spend(self, chat_id: int, user_id: int, amount: int) -> bool:
        """Атомарно списывает сумму, если хватает средств."""
        await self.get_balance(chat_id, user_id)
        cur = await self.conn.execute(
            "UPDATE economy SET balance=balance-? WHERE chat_id=? AND user_id=? AND balance>=?",
            (amount, chat_id, user_id, amount),
        )
        await self.conn.commit()
        return cur.rowcount > 0

    async def get_last_bonus(self, chat_id: int, user_id: int) -> int:
        await self.get_balance(chat_id, user_id)
        return await self.scalar(
            "SELECT last_bonus FROM economy WHERE chat_id=? AND user_id=?", (chat_id, user_id)
        ) or 0

    async def set_last_bonus(self, chat_id: int, user_id: int, ts: int) -> None:
        await self.execute(
            "UPDATE economy SET last_bonus=? WHERE chat_id=? AND user_id=?", (ts, chat_id, user_id)
        )

    async def get_cooldown(self, chat_id: int, user_id: int, action: str) -> int:
        return await self.scalar(
            "SELECT ts FROM cooldowns WHERE chat_id=? AND user_id=? AND action=?",
            (chat_id, user_id, action),
        ) or 0

    async def set_cooldown(self, chat_id: int, user_id: int, action: str, ts: int) -> None:
        await self.execute(
            "INSERT INTO cooldowns(chat_id, user_id, action, ts) VALUES(?,?,?,?) "
            "ON CONFLICT(chat_id, user_id, action) DO UPDATE SET ts=excluded.ts",
            (chat_id, user_id, action, ts),
        )

    # ---------- имена для автоотметок ----------
    async def add_nick(self, chat_id: int, user_id: int, alias: str) -> None:
        await self.execute(
            "INSERT INTO group_nicks(chat_id, user_id, alias) VALUES(?,?,?) "
            "ON CONFLICT(chat_id, alias) DO UPDATE SET user_id=excluded.user_id",
            (chat_id, user_id, alias),
        )

    async def remove_nick(self, chat_id: int, alias: str) -> bool:
        cur = await self.conn.execute("DELETE FROM group_nicks WHERE chat_id=? AND alias=?",
                                      (chat_id, alias))
        await self.conn.commit()
        return cur.rowcount > 0

    async def list_nicks(self, chat_id: int) -> list[aiosqlite.Row]:
        return await self.fetchall(
            "SELECT n.user_id, n.alias, m.first_name, m.username FROM group_nicks n "
            "LEFT JOIN chat_members m ON m.chat_id=n.chat_id AND m.user_id=n.user_id "
            "WHERE n.chat_id=? ORDER BY n.user_id, n.alias", (chat_id,)
        )

    # ---------- стиль общения (адаптивный режим ИИ) ----------
    async def remember_group(self, chat_id: int, message_id: int, author: str, text: str) -> None:
        await self.execute(
            "INSERT INTO group_ai_history VALUES (?, ?, ?, ?) "
            "ON CONFLICT(chat_id,message_id) DO UPDATE SET body=excluded.body, author=excluded.author",
            (chat_id, message_id, author, text),
        )

    async def group_history(self, chat_id: int, before: int, limit: int = 512) -> list[tuple[str, str]]:
        rows = await self.fetchall(
            "SELECT author,body FROM group_ai_history WHERE chat_id=? AND message_id<? "
            "ORDER BY message_id DESC LIMIT ?", (chat_id, before, limit),
        )
        return [(row["author"], row["body"]) for row in reversed(rows)]

    async def remember_member_message(self, chat_id: int, user_id: int, message_id: int, text: str) -> None:
        await self.execute(
            "INSERT OR IGNORE INTO member_context(chat_id,user_id,message_id,text) VALUES(?,?,?,?)",
            (chat_id, user_id, message_id, text),
        )

    async def calm_tone(self, chat_id: int, user_id: int) -> bool:
        return bool(await self.scalar("SELECT calm FROM member_tone WHERE chat_id=? AND user_id=?",
                                      (chat_id, user_id)))

    async def set_calm_tone(self, chat_id: int, user_id: int, calm: bool, message_id: int) -> None:
        await self.execute(
            "INSERT INTO member_tone VALUES(?,?,?,?) ON CONFLICT(chat_id,user_id) DO UPDATE SET "
            "calm=excluded.calm,message_id=excluded.message_id WHERE excluded.message_id>=member_tone.message_id",
            (chat_id, user_id, int(calm), message_id))

    async def member_history(self, chat_id: int, user_id: int, before: int) -> list[str]:
        rows = await self.fetchall(
            "SELECT text FROM member_context WHERE chat_id=? AND user_id=? AND message_id<? "
            "ORDER BY message_id", (chat_id, user_id, before),
        )
        return [row["text"] for row in rows]

    async def get_style(self, user_id: int) -> list[str]:
        raw = await self.scalar("SELECT samples FROM user_style WHERE user_id=?", (user_id,))
        return json.loads(raw) if raw else []

    async def add_style_sample(self, user_id: int, text: str, keep: int = 15) -> None:
        samples = (await self.get_style(user_id) + [text[:200]])[-keep:]
        await self.execute(
            "INSERT INTO user_style(user_id, samples, updated_at) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET samples=excluded.samples, "
            "updated_at=excluded.updated_at",
            (user_id, json.dumps(samples, ensure_ascii=False), now()),
        )

    async def top_balances(self, chat_id: int, limit: int = 10) -> list[aiosqlite.Row]:
        return await self.fetchall(
            "SELECT e.user_id, e.balance, m.first_name FROM economy e "
            "LEFT JOIN chat_members m ON m.chat_id=e.chat_id AND m.user_id=e.user_id "
            "WHERE e.chat_id=? ORDER BY e.balance DESC LIMIT ?",
            (chat_id, limit),
        )

    # ---------- браки ----------
    async def get_marriage(self, chat_id: int, user_id: int) -> aiosqlite.Row | None:
        return await self.fetchone(
            "SELECT * FROM marriages WHERE chat_id=? AND (user1=? OR user2=?)",
            (chat_id, user_id, user_id),
        )

    async def add_marriage(self, chat_id: int, u1: int, u2: int) -> None:
        await self.execute(
            "INSERT INTO marriages(chat_id, user1, user2, since) VALUES(?,?,?,?)",
            (chat_id, u1, u2, now()),
        )

    async def remove_marriage(self, chat_id: int, user_id: int) -> None:
        await self.execute(
            "DELETE FROM marriages WHERE chat_id=? AND (user1=? OR user2=?)",
            (chat_id, user_id, user_id),
        )

    async def list_marriages(self, chat_id: int) -> list[aiosqlite.Row]:
        return await self.fetchall(
            "SELECT * FROM marriages WHERE chat_id=? ORDER BY since", (chat_id,)
        )

    # ---------- бизнес ----------
    async def save_business_connection(self, bc_id: str, user_id: int, user_chat_id: int,
                                       enabled: bool, can_reply: bool, can_delete: bool) -> None:
        await self.execute(
            "INSERT INTO business_connections(id, user_id, user_chat_id, enabled, can_reply, "
            "can_delete, updated_at) VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
            "user_id=excluded.user_id, user_chat_id=excluded.user_chat_id, enabled=excluded.enabled, "
            "can_reply=excluded.can_reply, can_delete=excluded.can_delete, updated_at=excluded.updated_at",
            (bc_id, user_id, user_chat_id, int(enabled), int(can_reply), int(can_delete), now()),
        )

    async def get_business_connection(self, bc_id: str) -> aiosqlite.Row | None:
        return await self.fetchone("SELECT * FROM business_connections WHERE id=?", (bc_id,))

    async def get_user_business_connection(self, user_id: int) -> aiosqlite.Row | None:
        return await self.fetchone(
            "SELECT * FROM business_connections WHERE user_id=? ORDER BY updated_at DESC LIMIT 1",
            (user_id,),
        )

    async def cache_business_message(self, bc_id: str, chat_id: int, message_id: int,
                                     from_id: int, from_name: str, from_username: str | None,
                                     text: str | None, media_type: str | None,
                                     file_id: str | None, date: int, auto: bool = False) -> None:
        await self.execute(
            "INSERT INTO business_messages(bc_id, chat_id, message_id, from_id, from_name, "
            "from_username, text, media_type, file_id, date, auto) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(bc_id, chat_id, message_id) DO UPDATE SET text=excluded.text, "
            "media_type=excluded.media_type, file_id=excluded.file_id, "
            "auto=MAX(business_messages.auto, excluded.auto)",
            (bc_id, chat_id, message_id, from_id, from_name, from_username, text,
             media_type, file_id, date, int(auto)),
        )

    async def get_business_message(self, bc_id: str, chat_id: int, message_id: int):
        return await self.fetchone(
            "SELECT * FROM business_messages WHERE bc_id=? AND chat_id=? AND message_id=?",
            (bc_id, chat_id, message_id),
        )

    async def delete_business_message(self, bc_id: str, chat_id: int, message_id: int) -> None:
        await self.execute(
            "DELETE FROM business_messages WHERE bc_id=? AND chat_id=? AND message_id=?",
            (bc_id, chat_id, message_id),
        )

    async def cleanup_business_messages(self, older_than_days: int) -> None:
        await self.execute(
            "DELETE FROM business_messages WHERE date < ?", (now() - older_than_days * 86400,)
        )

    async def get_chat_mode(self, owner_id: int, chat_id: int) -> dict:
        row = await self.fetchone(
            "SELECT style, clone FROM business_chat_modes WHERE owner_id=? AND chat_id=?",
            (owner_id, chat_id),
        )
        return dict(row) if row else {"style": "none", "clone": 0}

    async def set_chat_mode(self, owner_id: int, chat_id: int, **fields: Any) -> dict:
        mode = await self.get_chat_mode(owner_id, chat_id)
        mode.update(fields)
        await self.execute(
            "INSERT INTO business_chat_modes(owner_id, chat_id, style, clone) VALUES(?,?,?,?) "
            "ON CONFLICT(owner_id, chat_id) DO UPDATE SET style=excluded.style, clone=excluded.clone",
            (owner_id, chat_id, mode["style"], int(mode["clone"])),
        )
        return mode

    async def is_business_muted(self, owner_id: int, chat_id: int) -> bool:
        return await self.fetchone(
            "SELECT 1 FROM business_mutes WHERE owner_id=? AND chat_id=?", (owner_id, chat_id)
        ) is not None

    async def set_business_mute(self, owner_id: int, chat_id: int, bc_id: str, muted: bool) -> None:
        if muted:
            await self.execute(
                "INSERT OR REPLACE INTO business_mutes(owner_id, chat_id, bc_id, since) VALUES(?,?,?,?)",
                (owner_id, chat_id, bc_id, now()),
            )
        else:
            await self.execute(
                "DELETE FROM business_mutes WHERE owner_id=? AND chat_id=?", (owner_id, chat_id)
            )

    # ---------- игры ----------
    async def create_game(self, kind: str, chat_id: int, bc_id: str | None, p1: int, p1_name: str,
                          p2: int | None, p2_name: str | None, state: dict, status: str) -> int:
        return await self.execute(
            "INSERT INTO games(kind, chat_id, bc_id, p1, p2, p1_name, p2_name, state, status, "
            "created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (kind, chat_id, bc_id, p1, p2, p1_name, p2_name, json.dumps(state), status, now(), now()),
        )

    async def get_game(self, game_id: int) -> dict | None:
        row = await self.fetchone("SELECT * FROM games WHERE id=?", (game_id,))
        if not row:
            return None
        game = dict(row)
        game["state"] = json.loads(game["state"] or "{}")
        return game

    async def update_game(self, game_id: int, **fields: Any) -> None:
        if "state" in fields:
            fields["state"] = json.dumps(fields["state"])
        fields["updated_at"] = now()
        cols = ", ".join(f"{k}=?" for k in fields)
        await self.execute(f"UPDATE games SET {cols} WHERE id=?", (*fields.values(), game_id))

    # ---------- подарки ----------
    async def get_gift_sub(self, user_id: int) -> dict:
        row = await self.fetchone("SELECT * FROM gift_subs WHERE user_id=?", (user_id,))
        if not row:
            return {"user_id": user_id, "enabled": 0, "all_collections": 1}
        return dict(row)

    async def set_gift_sub(self, user_id: int, **fields: Any) -> None:
        sub = await self.get_gift_sub(user_id)
        sub.update(fields)
        await self.execute(
            "INSERT INTO gift_subs(user_id, enabled, all_collections) VALUES(?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled, "
            "all_collections=excluded.all_collections",
            (user_id, int(sub["enabled"]), int(sub["all_collections"])),
        )

    async def get_user_gift_collections(self, user_id: int) -> set[str]:
        rows = await self.fetchall("SELECT slug FROM gift_sub_collections WHERE user_id=?", (user_id,))
        return {r["slug"] for r in rows}

    async def toggle_user_gift_collection(self, user_id: int, slug: str) -> bool:
        if slug in await self.get_user_gift_collections(user_id):
            await self.execute(
                "DELETE FROM gift_sub_collections WHERE user_id=? AND slug=?", (user_id, slug)
            )
            return False
        await self.execute(
            "INSERT OR IGNORE INTO gift_sub_collections(user_id, slug) VALUES(?,?)", (user_id, slug)
        )
        return True

    async def clear_user_gift_collections(self, user_id: int) -> None:
        await self.execute("DELETE FROM gift_sub_collections WHERE user_id=?", (user_id,))

    async def list_gift_collections(self, only_ok: bool = True) -> list[aiosqlite.Row]:
        sql = "SELECT * FROM gift_collections"
        if only_ok:
            sql += " WHERE status IN ('ok', 'new')"
        return await self.fetchall(sql + " ORDER BY title")

    async def gift_subscribers_for(self, slug: str, backdrop: str | None = None,
                                   pattern: str | None = None) -> list[int]:
        """Подписчики коллекции с учётом фильтров по фону (общий) и узору (для коллекции)."""
        rows = await self.fetchall(
            "SELECT s.user_id FROM gift_subs s WHERE s.enabled=1 AND (s.all_collections=1 OR "
            "s.user_id IN (SELECT user_id FROM gift_sub_collections WHERE slug=?)) "
            "AND (NOT EXISTS (SELECT 1 FROM gift_sub_attrs a WHERE a.user_id=s.user_id "
            "AND a.kind='backdrop') OR EXISTS (SELECT 1 FROM gift_sub_attrs a "
            "WHERE a.user_id=s.user_id AND a.kind='backdrop' AND a.name=?)) "
            "AND (NOT EXISTS (SELECT 1 FROM gift_sub_attrs a WHERE a.user_id=s.user_id "
            "AND a.kind='pattern' AND a.slug=?) OR EXISTS (SELECT 1 FROM gift_sub_attrs a "
            "WHERE a.user_id=s.user_id AND a.kind='pattern' AND a.slug=? AND a.name=?))",
            (slug, backdrop or "", slug, slug, pattern or ""),
        )
        return [r["user_id"] for r in rows]

    # ---------- маркет: выгодные лоты ----------
    async def get_resale_sub(self, user_id: int) -> dict:
        row = await self.fetchone("SELECT * FROM resale_subs WHERE user_id=?", (user_id,))
        if not row:
            return {"user_id": user_id, "enabled": 0, "currency": "any", "discount": 20,
                    "all_collections": 1}
        return dict(row)

    async def set_resale_sub(self, user_id: int, **fields: Any) -> None:
        sub = await self.get_resale_sub(user_id)
        sub.update(fields)
        await self.execute(
            "INSERT INTO resale_subs(user_id, enabled, currency, discount, all_collections) "
            "VALUES(?,?,?,?,?) ON CONFLICT(user_id) DO UPDATE SET enabled=excluded.enabled, "
            "currency=excluded.currency, discount=excluded.discount, "
            "all_collections=excluded.all_collections",
            (user_id, int(sub["enabled"]), sub["currency"], int(sub["discount"]),
             int(sub["all_collections"])),
        )

    async def get_resale_collections(self, user_id: int) -> set[str]:
        rows = await self.fetchall("SELECT slug FROM resale_sub_collections WHERE user_id=?",
                                   (user_id,))
        return {r["slug"] for r in rows}

    async def toggle_resale_collection(self, user_id: int, slug: str) -> None:
        if slug in await self.get_resale_collections(user_id):
            await self.execute("DELETE FROM resale_sub_collections WHERE user_id=? AND slug=?",
                               (user_id, slug))
        else:
            await self.execute("INSERT OR IGNORE INTO resale_sub_collections(user_id, slug) "
                               "VALUES(?,?)", (user_id, slug))

    async def clear_resale_collections(self, user_id: int) -> None:
        await self.execute("DELETE FROM resale_sub_collections WHERE user_id=?", (user_id,))

    async def resale_wanted_slugs(self) -> set[str] | None:
        """None — нужны все коллекции; иначе — набор нужных (пустой — никто не подписан)."""
        if await self.fetchone("SELECT 1 FROM resale_subs WHERE enabled=1 AND all_collections=1"):
            return None
        rows = await self.fetchall(
            "SELECT DISTINCT c.slug FROM resale_sub_collections c "
            "JOIN resale_subs s ON s.user_id=c.user_id WHERE s.enabled=1"
        )
        return {r["slug"] for r in rows}

    async def resale_candidates(self, slug: str, model: str | None, backdrop: str | None,
                                pattern: str | None) -> list[aiosqlite.Row]:
        """Подписчики маркета, которым подходит лот по коллекции, фону и узору."""
        def attr(kind: str, attr_slug: str) -> str:
            return (f"(NOT EXISTS (SELECT 1 FROM gift_sub_attrs a WHERE a.user_id=s.user_id "
                    f"AND a.kind='{kind}' AND a.slug=?) OR EXISTS (SELECT 1 FROM gift_sub_attrs a "
                    f"WHERE a.user_id=s.user_id AND a.kind='{kind}' AND a.slug=? AND a.name=?))")
        sql = ("SELECT s.user_id, s.currency, s.discount, EXISTS(SELECT 1 FROM gift_sub_attrs b "
               "WHERE b.user_id=s.user_id AND b.kind='r_backdrop') AS by_backdrop "
               "FROM resale_subs s WHERE s.enabled=1 "
               "AND (s.all_collections=1 OR s.user_id IN "
               "(SELECT user_id FROM resale_sub_collections WHERE slug=?)) "
               f"AND {attr('r_backdrop', '*')} AND {attr('r_pattern', slug)}")
        return await self.fetchall(sql, (slug, "*", "*", backdrop or "", slug, slug, pattern or ""))

    async def count_user_attrs(self, user_id: int, kind: str) -> int:
        return await self.scalar(
            "SELECT COUNT(*) FROM gift_sub_attrs WHERE user_id=? AND kind=?", (user_id, kind)
        ) or 0

    # ---------- фоны и узоры подарков ----------
    async def save_gift_attr(self, slug: str, kind: str, name: str, rarity: str,
                             sort_key: int) -> None:
        await self.execute(
            "INSERT INTO gift_attrs(slug, kind, name, rarity, sort_key) VALUES(?,?,?,?,?) "
            "ON CONFLICT(slug, kind, name) DO UPDATE SET rarity=excluded.rarity, "
            "sort_key=excluded.sort_key",
            (slug, kind, name, rarity, sort_key),
        )

    async def slugs_with_attrs(self) -> set[str]:
        rows = await self.fetchall("SELECT DISTINCT slug FROM gift_attrs WHERE kind='model'")
        return {r["slug"] for r in rows}

    async def list_backdrops(self) -> list[aiosqlite.Row]:
        """Все известные фоны (они общие для коллекций), от редких к частым."""
        return await self.fetchall(
            "SELECT name, MIN(sort_key) AS sort_key, MIN(rarity) AS rarity FROM gift_attrs "
            "WHERE kind='backdrop' GROUP BY name ORDER BY sort_key, name"
        )

    async def list_patterns(self, slug: str) -> list[aiosqlite.Row]:
        return await self.fetchall(
            "SELECT name, rarity, sort_key FROM gift_attrs WHERE kind='pattern' AND slug=? "
            "ORDER BY sort_key, name", (slug,)
        )

    async def get_user_gift_attrs(self, user_id: int, kind: str, slug: str = "*") -> set[str]:
        rows = await self.fetchall(
            "SELECT name FROM gift_sub_attrs WHERE user_id=? AND kind=? AND slug=?",
            (user_id, kind, slug),
        )
        return {r["name"] for r in rows}

    async def count_user_patterns(self, user_id: int) -> int:
        return await self.scalar(
            "SELECT COUNT(*) FROM gift_sub_attrs WHERE user_id=? AND kind='pattern'", (user_id,)
        ) or 0

    async def toggle_user_gift_attr(self, user_id: int, kind: str, slug: str, name: str) -> None:
        if name in await self.get_user_gift_attrs(user_id, kind, slug):
            await self.execute(
                "DELETE FROM gift_sub_attrs WHERE user_id=? AND kind=? AND slug=? AND name=?",
                (user_id, kind, slug, name),
            )
        else:
            await self.execute(
                "INSERT OR IGNORE INTO gift_sub_attrs(user_id, kind, slug, name) VALUES(?,?,?,?)",
                (user_id, kind, slug, name),
            )

    async def clear_user_gift_attrs(self, user_id: int, kind: str, slug: str | None = None) -> None:
        if slug is None:
            await self.execute("DELETE FROM gift_sub_attrs WHERE user_id=? AND kind=?",
                               (user_id, kind))
        else:
            await self.execute("DELETE FROM gift_sub_attrs WHERE user_id=? AND kind=? AND slug=?",
                               (user_id, kind, slug))

    async def wanted_gift_slugs(self) -> set[str] | None:
        """None — нужны все коллекции; иначе — набор нужных."""
        if await self.fetchone("SELECT 1 FROM gift_subs WHERE enabled=1 AND all_collections=1"):
            return None
        rows = await self.fetchall(
            "SELECT DISTINCT c.slug FROM gift_sub_collections c "
            "JOIN gift_subs s ON s.user_id=c.user_id WHERE s.enabled=1"
        )
        return {r["slug"] for r in rows}

    # ---------- юзернеймы ----------
    async def list_user_usernames(self, user_id: int) -> list[aiosqlite.Row]:
        return await self.fetchall(
            "SELECT * FROM username_watch WHERE user_id=? ORDER BY created_at", (user_id,)
        )

    async def add_username_watch(self, user_id: int, username: str) -> None:
        await self.execute(
            "INSERT OR IGNORE INTO username_watch(user_id, username, status, created_at) "
            "VALUES(?,?,?,?)",
            (user_id, username.lower(), "unknown", now()),
        )

    async def remove_username_watch(self, user_id: int, username: str) -> None:
        await self.execute(
            "DELETE FROM username_watch WHERE user_id=? AND username=?", (user_id, username.lower())
        )

    async def all_watched_usernames(self) -> list[str]:
        rows = await self.fetchall("SELECT DISTINCT username FROM username_watch")
        return [r["username"] for r in rows]

    async def watchers_of(self, username: str) -> list[aiosqlite.Row]:
        return await self.fetchall(
            "SELECT * FROM username_watch WHERE username=?", (username.lower(),)
        )

    async def set_watch_status(self, user_id: int, username: str, status: str) -> None:
        await self.execute(
            "UPDATE username_watch SET status=? WHERE user_id=? AND username=?",
            (status, user_id, username.lower()),
        )

    # ---------- статистика ----------
    async def stats(self) -> dict[str, int]:
        q = {
            "users": "SELECT COUNT(*) FROM users WHERE started=1",
            "banned": "SELECT COUNT(*) FROM users WHERE is_banned=1",
            "groups": "SELECT COUNT(*) FROM chats WHERE active=1 AND type IN ('group','supergroup')",
            "business": "SELECT COUNT(*) FROM business_connections WHERE enabled=1",
            "gift_subs": "SELECT COUNT(*) FROM gift_subs WHERE enabled=1",
            "usernames": "SELECT COUNT(*) FROM username_watch",
            "games": "SELECT COUNT(*) FROM games WHERE status='active'",
        }
        return {k: await self.scalar(sql) or 0 for k, sql in q.items()}

    async def started_user_ids(self) -> list[int]:
        rows = await self.fetchall("SELECT id FROM users WHERE started=1 AND is_banned=0")
        return [r["id"] for r in rows]
