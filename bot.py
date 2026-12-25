from __future__ import annotations

import logging
import os
import re
import secrets
import sqlite3
import time
from collections import OrderedDict
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from urllib.parse import urlsplit

import httpx
from dotenv import load_dotenv

LOG = logging.getLogger(__name__)
HOUR = 3600
WEEK = 7 * 86400
DAILY_GIFT = 10
LEVELS = ((25,50), (50,100), (100,200), (150,300), (200,400),
          (300,600), (400,800), (500,1000), (750,1500), (1000,2000))
BASE58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
BECH32 = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
MINT = {
    "sol": "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
    "usdc": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
}
CONTRACT = {
    "eth": "0xdAC17F958D2ee523a2206206994597C13D831ec7",
    "bsc": "0x55d398326f99059fF775485246999027B3197955",
}
CONFIRMATIONS = {"btc": 2, "eth": 12, "bsc": 15, "xmr": 10}
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
NETWORKS = {
    "xmr": "Monero (XMR)",
    "btc": "Bitcoin (BTC)", "sol": "USDT · Solana", "usdc": "USDC · Solana",
    "eth": "USDT · Ethereum", "bsc": "USDT · BNB Chain",
}


def decode_base58(address: str) -> bytes:
    number = 0
    for char in address:
        number = number * 58 + BASE58.index(char)
    return bytes(len(address) - len(address.lstrip("1"))) + number.to_bytes(
        (number.bit_length() + 7) // 8, "big"
    )


def valid_btc(address: str) -> bool:
    if re.fullmatch(r"[13][1-9A-HJ-NP-Za-km-z]{25,34}", address):
        from hashlib import sha256

        raw = decode_base58(address)
        return (len(raw) == 25 and raw[0] in (0, 5)
                and sha256(sha256(raw[:-4]).digest()).digest()[:4] == raw[-4:])
    if not re.fullmatch(r"bc1[" + BECH32 + r"]{7,87}", address):
        return False
    values = [BECH32.index(char) for char in address[3:]]
    version = values[0]
    if version > 16:
        return False
    checksum = 1
    for item in [3, 3, 0, 2, 3, *values]:
        top = checksum >> 25
        checksum = ((checksum & 0x1ffffff) << 5) ^ item
        for index, generator in enumerate((0x3b6a57b2, 0x26508e6d, 0x1ea119fa,
                                           0x3d4233dd, 0x2a1462b3)):
            if (top >> index) & 1:
                checksum ^= generator
    program = values[1:-6]
    size, padding = divmod(5 * len(program), 8)
    if not 2 <= size <= 40 or padding >= 5 or program[-1] & ((1 << padding) - 1):
        return False
    if version == 0:
        return size in (20, 32) and checksum == 1
    return checksum == 0x2bc830a3


@dataclass(frozen=True)
class Config:
    token: str
    admin: int
    support: str
    enable_crypto: bool
    stars_rate: int
    vip_discount: Decimal
    db_path: str
    addresses: dict[str, str]
    rpc: dict[str, str]


def load_config() -> Config:
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Set BOT_TOKEN in .env")
    try:
        admin = int(os.getenv("ADMIN_ID", "0"))
    except ValueError:
        raise ValueError("ADMIN_ID must be a numeric Telegram user ID") from None
    support = os.getenv("SUPPORT_USERNAME", "").strip().lstrip("@")
    if admin <= 0 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{4,31}", support):
        raise ValueError("Set ADMIN_ID and SUPPORT_USERNAME in .env")
    try:
        rate = int(os.getenv("STARS_PER_USD", "50"))
        discount = Decimal(os.getenv("VIP_DISCOUNT", "0.10"))
    except (ValueError, ArithmeticError):
        raise ValueError("Set a numeric STARS_PER_USD and VIP_DISCOUNT") from None
    if not 1 <= rate <= (2**31 - 1) // 200 or not discount.is_finite() or not 0 <= discount < 1:
        raise ValueError("STARS_PER_USD is out of range or VIP_DISCOUNT is outside [0, 1)")
    enable = os.getenv("ENABLE_CRYPTO", "false").strip().lower()
    if enable not in {"true", "false"}:
        raise ValueError("ENABLE_CRYPTO must be true or false")
    btc = os.getenv("BTC_ADDRESS", "").strip()
    if btc.startswith("BC1") and btc.isupper():
        btc = btc.lower()
    sol = os.getenv("SOLANA_ADDRESS", "").strip()
    evm = os.getenv("EVM_ADDRESS", "").strip()
    if btc and not valid_btc(btc):
        raise ValueError("Invalid mainnet BTC_ADDRESS")
    if sol and (not re.fullmatch(r"[1-9A-HJ-NP-Za-km-z]{32,44}", sol)
                or len(decode_base58(sol)) != 32):
        raise ValueError("Invalid SOLANA_ADDRESS")
    if evm and (not re.fullmatch(r"0x[0-9a-fA-F]{40}", evm) or int(evm, 16) == 0):
        raise ValueError("Invalid EVM_ADDRESS")
    xmr = os.getenv("XMR_ADDRESS", "").strip()
    if xmr and not re.fullmatch(r"[48][1-9A-HJ-NP-Za-km-z]{94}", xmr):
        raise ValueError("Invalid XMR_ADDRESS")
    if enable == "true" and not any((btc, sol, evm, xmr)):
        raise ValueError("Set at least one receiving address for crypto")
    rpc = {
        "sol": os.getenv("SOLANA_RPC", "https://api.mainnet-beta.solana.com"),
        "eth": os.getenv("ETH_RPC", "https://ethereum-rpc.publicnode.com"),
        "bsc": os.getenv("BSC_RPC", "https://bsc-rpc.publicnode.com"),
        "btc": os.getenv("MEMPOOL_API", "https://mempool.space/api").rstrip("/"),
    }
    for method, url in rpc.items():
        endpoint = urlsplit(url)
        if endpoint.scheme != "https" or not endpoint.hostname:
            raise ValueError(f"Invalid HTTPS endpoint for {method}")
    if xmr:
        port = int(os.getenv("XMR_RPC_PORT", "18083"))
        if not 1 <= port <= 65535:
            raise ValueError("Invalid XMR_RPC_PORT")
        rpc["xmr"] = f"http://127.0.0.1:{port}/json_rpc"
    return Config(token, admin, support, enable == "true", rate, discount,
                  os.getenv("DB_PATH", "shop.db"),
                  {"btc": btc, "sol": sol, "usdc": sol, "eth": evm, "bsc": evm, "xmr": xmr}, rpc)


class AmountUnavailable(Exception):
    pass


class DB:
    def __init__(self, path: str):
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, lang TEXT);
            CREATE TABLE IF NOT EXISTS invoices(
                id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                method TEXT NOT NULL, amount INTEGER NOT NULL, quoted_usd TEXT NOT NULL,
                ref TEXT, status TEXT NOT NULL DEFAULT 'pending', created INTEGER NOT NULL,
                cursor INTEGER, checkout TEXT, delivery TEXT NOT NULL,
                buyer_sent INTEGER NOT NULL DEFAULT 0, admin_sent INTEGER NOT NULL DEFAULT 0,
                UNIQUE(method, ref)
            );
            CREATE INDEX IF NOT EXISTS invoice_amount ON invoices(method, amount, created);
            CREATE INDEX IF NOT EXISTS invoice_status ON invoices(status, method);
            CREATE TABLE IF NOT EXISTS orders(
                invoice_id TEXT PRIMARY KEY REFERENCES invoices(id), category TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS library(
                chat INTEGER, kind TEXT, uid TEXT, file_id TEXT, source INTEGER,
                PRIMARY KEY(chat,kind,uid)
            );
            CREATE TABLE IF NOT EXISTS last_media(
                user INTEGER, kind TEXT, uid TEXT, PRIMARY KEY(user,kind)
            );
            CREATE TABLE IF NOT EXISTS topup_quotes(
                invoice_id TEXT PRIMARY KEY REFERENCES invoices(id),
                points INTEGER NOT NULL CHECK(points > 0)
            );
            CREATE TABLE IF NOT EXISTS members(
                user_id INTEGER PRIMARY KEY REFERENCES users(id),
                inviter INTEGER REFERENCES members(user_id),
                activated INTEGER DEFAULT 0, spent INTEGER DEFAULT 0
            );
            CREATE INDEX IF NOT EXISTS invited ON members(inviter, activated);
            CREATE TABLE IF NOT EXISTS activity(
                user_id INTEGER REFERENCES members(user_id), kind TEXT NOT NULL,
                points INTEGER NOT NULL, created INTEGER DEFAULT (strftime('%s','now'))
            );
            CREATE INDEX IF NOT EXISTS activity_user ON activity(user_id,created);
            CREATE UNIQUE INDEX IF NOT EXISTS one_daily ON activity(user_id,created/86400)
                WHERE kind='daily';
            CREATE UNIQUE INDEX IF NOT EXISTS one_milestone ON activity(user_id,kind)
                WHERE kind GLOB 'level:*';
            CREATE TABLE IF NOT EXISTS media_orders(
                user INTEGER, uid TEXT, kind TEXT, file_id TEXT, PRIMARY KEY(user,uid)
            );
            CREATE TRIGGER IF NOT EXISTS welcome_activity AFTER UPDATE OF activated ON members
            WHEN NEW.activated=1 AND OLD.activated=0 BEGIN
                INSERT INTO activity(user_id,kind,points) VALUES(NEW.user_id,'welcome',15);
                INSERT INTO activity(user_id,kind,points)
                    SELECT NEW.inviter,'friends',min(30,5030-count(*)*30) FROM members
                    WHERE inviter=NEW.inviter AND activated=1 HAVING count(*) BETWEEN 1 AND 167;
            END;
            CREATE TRIGGER IF NOT EXISTS spent_activity AFTER UPDATE OF spent ON members
            WHEN OLD.spent<>NEW.spent BEGIN
                INSERT INTO activity(user_id,kind,points) VALUES(
                    NEW.user_id,CASE WHEN NEW.spent>OLD.spent THEN 'spent' ELSE 'returned' END,
                    OLD.spent-NEW.spent);
            END;
            CREATE TRIGGER IF NOT EXISTS credit_activity AFTER UPDATE OF status ON invoices
            WHEN NEW.status IN ('paid','refunded') AND OLD.status<>NEW.status BEGIN
                INSERT INTO activity(user_id,kind,points)
                SELECT NEW.user_id,CASE NEW.status WHEN 'paid' THEN 'topup' ELSE 'refund' END,
                       CASE NEW.status WHEN 'paid' THEN 1 ELSE -1 END *
                       COALESCE(points,NEW.amount*6/5)
                FROM orders LEFT JOIN topup_quotes USING(invoice_id)
                WHERE invoice_id=NEW.id AND category='credits'
                AND EXISTS(SELECT 1 FROM members WHERE user_id=NEW.user_id);
            END;
            CREATE TABLE IF NOT EXISTS redemptions(
                id TEXT PRIMARY KEY, user_id INTEGER REFERENCES members(user_id),
                category TEXT, delivery TEXT, created INTEGER DEFAULT (strftime('%s','now'))
            );
        """)

    def enroll(self, user: int, inviter: int = 0) -> None:
        self.update("""INSERT OR IGNORE INTO members(user_id,inviter)
                       VALUES (?,(SELECT user_id FROM members WHERE user_id=? AND activated=1
                                 AND user_id<>?))""", (user, inviter, user))

    def account(self, user: int) -> tuple[int, int, int, int]:
        active, spent, friends, bought = self.conn.execute("""
            SELECT activated, spent,
              (SELECT count(*) FROM members WHERE inviter=? AND activated=1),
              (SELECT COALESCE(sum(COALESCE(points, CASE WHEN method='stars' THEN amount*6/5 END)),0)
               FROM invoices JOIN orders ON id=invoice_id LEFT JOIN topup_quotes USING(invoice_id)
               WHERE user_id=? AND category='credits' AND status='paid')
            FROM members WHERE user_id=?""", (user, user, user)).fetchone()
        gifts = self.conn.execute(
            "SELECT COALESCE(sum(points),0) FROM activity WHERE user_id=? AND (kind='daily' OR kind GLOB 'level:*')", (user,)
        ).fetchone()[0]
        return active * 15 + min(5000, friends * 30) + bought + gifts - spent, spent, friends, bought

    def wallet(self, user: int) -> tuple[int, int, int]:
        return self.account(user)[:3]

    def claim_level(self, user: int, level: int) -> bool:
        if not 1 <= level <= len(LEVELS):
            return False
        target, reward = LEVELS[level-1]
        return self.update("""INSERT OR IGNORE INTO activity(user_id,kind,points)
            SELECT user_id,?,? FROM members WHERE user_id=? AND activated=1
            AND (SELECT count(*) FROM members WHERE inviter=? AND activated=1)>=?""",
            (f"level:{level}", reward, user, user, target))

    def claim_daily(self, user: int) -> bool:
        return self.update("""INSERT OR IGNORE INTO activity(user_id,kind,points)
                              SELECT user_id,'daily',? FROM members
                              WHERE user_id=? AND activated=1""", (DAILY_GIFT,user))

    def recent_activity(self, user: int) -> list[sqlite3.Row]:
        return self.conn.execute("""
            SELECT kind,points,strftime('%d/%m %H:%M',created,'unixepoch') AS stamp
            FROM activity WHERE user_id=? ORDER BY created DESC,rowid DESC LIMIT 10
        """, (user,)).fetchall()

    def spend(self, user: int, cost: int, category: str = "", delivery: str = "") -> bool:
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            if cost <= 0 or self.wallet(user)[0] < cost:
                return False
            self.conn.execute("UPDATE members SET spent=spent+? WHERE user_id=?", (cost, user))
            if category:
                self.conn.execute("INSERT INTO redemptions(id,user_id,category,delivery) VALUES (?,?,?,?)",
                                  (secrets.token_hex(12), user, category, delivery))
        return True

    def user(self, user_id: int, lang: str | None = None) -> str | None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO users VALUES (?, ?) ON CONFLICT(id) DO UPDATE
                   SET lang=COALESCE(excluded.lang, users.lang)""", (user_id, lang)
            )
        return self.conn.execute("SELECT lang FROM users WHERE id=?", (user_id,)).fetchone()[0]

    def create(self, user_id: int, method: str, usd: Decimal, base: int, category: str,
               delivery: str, cursor: int | None = None, points: int | None = None) -> sqlite3.Row:
        now = int(time.time())
        invoice_id = secrets.token_hex(12)
        with self.conn:
            self.conn.execute("BEGIN IMMEDIATE")
            amount = base
            if method != "stars":
                count, step = (999, 1) if method in {"btc", "xmr"} else (99, 100)
                taken = {row[0] for row in self.conn.execute(
                    """SELECT amount FROM invoices WHERE method=? AND amount BETWEEN ? AND ?
                       AND (created>=? OR status='pending')""",
                    (method, base + step, base + count * step, now - WEEK)
                )}
                choices = [base + i * step for i in range(1, count + 1)
                           if base + i * step not in taken]
                if not choices:
                    raise AmountUnavailable
                amount = secrets.choice(choices)
            self.conn.execute(
                """INSERT INTO invoices(id,user_id,method,amount,quoted_usd,created,cursor,delivery)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (invoice_id, user_id, method, amount, str(usd), now, cursor, delivery)
            )
            self.conn.execute("INSERT INTO orders VALUES (?,?)", (invoice_id, category))
            if points is not None:
                self.conn.execute("INSERT INTO topup_quotes VALUES (?,?)", (invoice_id, points))
        return self.get(invoice_id)

    def get(self, invoice_id: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM invoices JOIN orders ON invoice_id=id WHERE id=?", (invoice_id,)
        ).fetchone()

    def update(self, query: str, args: tuple) -> bool:
        with self.conn:
            return self.conn.execute(query, args).rowcount == 1

    def claim(self, row: sqlite3.Row, ref: str, confirmed: bool) -> bool:
        try:
            return self.update(
                """UPDATE invoices SET ref=?, status=? WHERE id=? AND status='pending'
                   AND (ref IS NULL OR ref=?)""",
                (ref, "paid" if confirmed else "pending", row["id"], ref)
            )
        except sqlite3.IntegrityError:
            return False

    def expire(self, row: sqlite3.Row) -> None:
        self.update("UPDATE invoices SET status='expired' WHERE id=? AND status='pending' "
                    "AND ref IS NULL", (row["id"],))


class Payments:
    def __init__(self, config: Config, db: DB, client: httpx.AsyncClient):
        self.cfg, self.db, self.client = config, db, client
        self.sol_cache: OrderedDict[str, dict] = OrderedDict()
        self.price: tuple[float, Decimal] | None = None

    async def get(self, url: str) -> httpx.Response:
        try:
            response = await self.client.get(url)
        except httpx.TimeoutException:
            LOG.warning("Network timeout for %s, retrying once", urlsplit(url).hostname)
            response = await self.client.get(url, timeout=12)
        response.raise_for_status()
        return response

    async def rpc(self, network: str, method: str, params: list):
        response = await self.client.post(self.cfg.rpc[network], json={
            "jsonrpc": "2.0", "id": 1, "method": method, "params": params,
        })
        response.raise_for_status()
        payload = response.json()
        if "error" in payload:
            raise ValueError(f"{network} RPC {method} failed ({payload['error'].get('code')})")
        return payload["result"]

    async def btc_quote(self) -> Decimal:
        now = time.monotonic()
        if self.price and now - self.price[0] < 45:
            return self.price[1]
        for url, keys in (
            ("https://api.coingecko.com/api/v3/simple/price?ids=bitcoin&vs_currencies=usd",
             ("bitcoin", "usd")),
            ("https://api.coinbase.com/v2/prices/BTC-USD/spot", ("data", "amount")),
        ):
            try:
                data = (await self.get(url)).json()
                price = Decimal(str(data[keys[0]][keys[1]]))
                if price.is_finite() and price > 0:
                    self.price = now, price
                    return price
            except (httpx.HTTPError, ValueError, ArithmeticError, KeyError, TypeError) as exc:
                LOG.warning("BTC price source failed (%s)", type(exc).__name__)
        raise ValueError("BTC price unavailable")

    async def monero(self, method: str, params: dict) -> dict:
        username = os.getenv("XMR_RPC_USER")
        auth = httpx.DigestAuth(username, os.getenv("XMR_RPC_PASSWORD", "")) if username else None
        async with httpx.AsyncClient(trust_env=False, timeout=8) as client:
            response = await client.post(self.cfg.rpc["xmr"], auth=auth, json={
                "jsonrpc": "2.0", "id": "shop", "method": method, "params": params})
        response.raise_for_status()
        result = response.json().get("result")
        if not isinstance(result, dict):
            raise ValueError("Monero wallet RPC failed")
        return result

    async def create(self, user: int, method: str, usd: Decimal, category: str,
                     delivery: str, points: int | None = None) -> sqlite3.Row:
        cursor = None
        if method == "stars":
            scale = Decimal(self.cfg.stars_rate)
        elif method == "btc":
            scale = Decimal(10**8) / await self.btc_quote()
        elif method == "xmr":
            address = self.cfg.addresses["xmr"]
            index = (await self.monero("get_address_index", {"address": address}))["index"]
            if index["major"] != 0:
                raise ValueError("Use a Monero address from account 0")
            cursor = (await self.monero("get_height", {}))["height"]
            quote = await self.get("https://api.coingecko.com/api/v3/simple/price?ids=monero&vs_currencies=usd")
            price = Decimal(str(quote.json()["monero"]["usd"]))
            if not price.is_finite() or price <= 0:
                raise ValueError("Invalid XMR quote")
            scale = Decimal(10**12) / price
        else:
            scale = Decimal(10**6)
            if method in CONTRACT:
                cursor = int(await self.rpc(method, "eth_blockNumber", []), 16) + 1
        base = int((usd * scale).to_integral_value(rounding=ROUND_HALF_UP))
        return self.db.create(user, method, usd, max(1, base), category, delivery, cursor, points)

    async def check(self, invoice_id: str) -> None:
        row = self.db.get(invoice_id)
        if not row or row["status"] != "pending" or row["method"] == "stars":
            return
        method = row["method"]
        if not self.cfg.enable_crypto or not self.cfg.addresses[method]:
            return
        expired = int(time.time()) >= row["created"] + 2 * HOUR
        if method == "btc":
            await self.check_btc(row)
        elif method == "xmr":
            result = await self.monero("get_transfers", {
                "in": True, "pool": True, "account_index": 0, "filter_by_height": True,
                "min_height": max(0, row["cursor"] - 1)})
            for tx in result.get("in", []) + result.get("pool", []):
                if (tx.get("address") != self.cfg.addresses["xmr"] or tx["amount"] != row["amount"]
                        or tx.get("double_spend_seen") or not tx.get("txid")):
                    continue
                if not row["ref"] and not row["created"] <= tx["timestamp"] <= row["created"] + 2 * HOUR:
                    continue
                confirmed = (tx.get("type") == "in" and not tx.get("locked", True)
                             and tx.get("confirmations", 0) >= CONFIRMATIONS["xmr"])
                if self.db.claim(row, tx["txid"], confirmed):
                    return
        elif method in MINT:
            await self.check_solana(row)
            if expired:
                slot = await self.rpc("sol", "getSlot", [{"commitment": "finalized"}])
                block_time = await self.rpc("sol", "getBlockTime", [slot])
                expired = block_time is not None and block_time > row["created"] + 2 * HOUR
        else:
            # Catch up across several watcher iterations before expiring.
            if not await self.check_evm(row, expired):
                return
        if expired:
            self.db.expire(row)

    async def check_btc(self, row: sqlite3.Row) -> None:
        url = self.cfg.rpc["btc"]
        address = self.cfg.addresses["btc"]
        if row["ref"]:
            response = await self.client.get(f"{url}/tx/{row['ref']}")
            if response.status_code == 404:
                LOG.warning("Seen BTC transaction currently unavailable for %s", row["id"])
                return
            response.raise_for_status()
            transactions = [response.json()]
        else:
            transactions = (await self.get(f"{url}/address/{address}/txs")).json()
            page = [tx for tx in transactions if tx["status"]["confirmed"]]
            while len(page) == 25 and page[-1]["status"]["block_time"] >= row["created"] - 7800:
                page = (await self.get(f"{url}/address/{address}/txs/chain/{page[-1]['txid']}")).json()
                transactions.extend(page)
        for tx in transactions:
            status = tx["status"]
            if not row["ref"]:
                if status["confirmed"]:
                    if not row["created"] - 600 <= status["block_time"] <= row["created"] + 2 * HOUR:
                        continue
            if not any(out.get("scriptpubkey_address") == address and out["value"] == row["amount"]
                       for out in tx["vout"]):
                continue
            if not row["ref"] and not status["confirmed"]:
                seen = (await self.get(f"{url}/v1/transaction-times?txId[]={tx['txid']}")).json()
                if not seen or not seen[0] or not row["created"] - 600 <= seen[0] <= row["created"] + 2 * HOUR:
                    continue
            if not row["ref"] and not self.db.claim(row, tx["txid"], False):
                continue
            confirmed = False
            if status["confirmed"]:
                tip = int((await self.get(f"{url}/blocks/tip/height")).text)
                confirmed = tip - status["block_height"] + 1 >= CONFIRMATIONS["btc"]
            if self.db.claim(row, tx["txid"], confirmed):
                return

    async def check_solana(self, row: sqlite3.Row) -> None:
        mint = MINT[row["method"]]
        owner = self.cfg.addresses[row["method"]]
        commitment = {"commitment": "finalized"}
        accounts = await self.rpc("sol", "getTokenAccountsByOwner",
                                  [owner, {"mint": mint}, commitment])
        for account in accounts["value"]:
            options = dict(commitment, limit=100)
            while True:
                signatures = await self.rpc("sol", "getSignaturesForAddress",
                                            [account["pubkey"], options])
                for item in signatures:
                    timestamp = item.get("blockTime")
                    if timestamp is not None and timestamp < row["created"]:
                        break
                    if item["err"] is not None or (
                        timestamp is not None and timestamp > row["created"] + 2 * HOUR
                    ):
                        continue
                    sig = item["signature"]
                    tx = self.sol_cache.get(sig)
                    if tx is None:
                        tx = await self.rpc("sol", "getTransaction", [sig, dict(
                            commitment, encoding="jsonParsed", maxSupportedTransactionVersion=0
                        )])
                        if not tx:
                            continue
                        self.sol_cache[sig] = tx
                        if len(self.sol_cache) > 256:
                            self.sol_cache.popitem(last=False)
                    meta = tx.get("meta")
                    block_time = tx.get("blockTime")
                    if not meta or meta["err"] is not None or block_time is None:
                        continue
                    if not row["created"] <= block_time <= row["created"] + 2 * HOUR:
                        continue
                    pre, post = (sum(int(balance["uiTokenAmount"]["amount"])
                                     for balance in meta.get(field, [])
                                     if balance.get("owner") == owner and balance["mint"] == mint
                                     and balance["uiTokenAmount"]["decimals"] == 6)
                                 for field in ("preTokenBalances", "postTokenBalances"))
                    if post - pre == row["amount"] and self.db.claim(row, sig, True):
                        return
                else:
                    if len(signatures) == options["limit"]:
                        options["before"] = signatures[-1]["signature"]
                        continue
                break

    async def check_evm(self, row: sqlite3.Row, expired: bool) -> bool:
        method = row["method"]
        address = self.cfg.addresses[method]
        destination = "0x" + address[2:].lower().rjust(64, "0")
        cursor = row["cursor"]
        tip = int(await self.rpc(method, "eth_blockNumber", []), 16)
        safe_tip = tip - CONFIRMATIONS[method] + 1
        amount = row["amount"] * (10**12 if method == "bsc" else 1)
        for _ in range(4):
            if cursor > safe_tip:
                if not expired or safe_tip < 0:
                    return False
                block = await self.rpc(method, "eth_getBlockByNumber", [hex(safe_tip), False])
                return bool(block and int(block["timestamp"], 16) > row["created"] + 2 * HOUR)
            end = min(cursor + 499, safe_tip)
            logs = await self.rpc(method, "eth_getLogs", [{
                "address": CONTRACT[method], "fromBlock": hex(cursor), "toBlock": hex(end),
                "topics": [TRANSFER, None, destination],
            }])
            for event in logs:
                if (event.get("removed") or event["address"].lower() != CONTRACT[method].lower()
                        or len(event["topics"]) != 3 or event["topics"][0].lower() != TRANSFER
                        or event["topics"][2].lower() != destination
                        or not cursor <= int(event["blockNumber"], 16) <= end
                        or int(event["data"], 16) != amount):
                    continue
                block = await self.rpc(method, "eth_getBlockByHash", [event["blockHash"], False])
                if block is None:
                    raise ValueError("Transfer block unavailable")
                timestamp = int(block["timestamp"], 16)
                if not row["created"] <= timestamp <= row["created"] + 2 * HOUR:
                    continue
                if self.db.claim(row, event["transactionHash"].lower(), True):
                    return True
            self.db.update("UPDATE invoices SET cursor=? WHERE id=? AND status='pending' "
                           "AND cursor<?", (end + 1, row["id"], end + 1))
            cursor = end + 1
        return False
