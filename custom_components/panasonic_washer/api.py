"""Panasonic SmartLaundry API client.

参照: docs/device_spec.md(値の意味・書き込みの形)
"""
from __future__ import annotations

import asyncio
import json
import base64
import hashlib
import logging
import re
import secrets
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import unquote, urlencode

import aiohttp

from .const import (
    API_BASE,
    AUDIENCE,
    AUTH_BASE,
    CLIENT_ID,
    EPC_GET_KEYS,
    REDIRECT_URI,
    SCOPE,
    TOKEN_REFRESH_BUFFER,
)

_LOGGER = logging.getLogger(__name__)


# ─── PKCE / authorize URL helpers ─────────────────────────────────


def generate_pkce() -> tuple[str, str]:
    """Returns (code_verifier, code_challenge) for PKCE S256."""
    code_verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(code_verifier.encode()).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
    return code_verifier, code_challenge


def build_authorize_url(code_challenge: str, state: str) -> str:
    """authorize URL を構築する (DevTools で開く用)."""
    params = {
        "response_type": "code",
        "client_id": CLIENT_ID,
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPE,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "state": state,
        "audience": AUDIENCE,
    }
    return f"{AUTH_BASE}/authorize?{urlencode(params)}"


# ─── Exceptions ──────────────────────────────────────────────────


def extract_authorization_code(text: str) -> str:
    """貼り付けられた文字列から authorization code を取り出す(0.3.0).

    code だけ、`callback?code=...&state=...` の URL、`auth0://...?code=...` の URL、
    コンソールの `Failed to launch '...code=...'` の行のどれでもよい.
    """
    text = (text or "").strip().strip("'\"")
    m = re.search(r"[?&]code=([^&\s'\"]+)", text)
    if m:
        return unquote(m.group(1))
    return text


def extract_state(text: str) -> str | None:
    """貼り付けられた callback の URL の state. code だけのときや、code のない URL は None."""
    if not re.search(r"[?&]code=", text or ""):
        return None
    m = re.search(r"[?&]state=([^&\s'\"]+)", text or "")
    return unquote(m.group(1)) if m else None


# 本体から直接読むときの試行の回数と間隔
LIVE_READ_ATTEMPTS = 3
LIVE_READ_DELAY_SEC = 2


def has_state(epcs: dict[str, str]) -> bool:
    """状態の判定に要る値(0x0080・0x0121)がそろっているか. 全 60 機種の get の表にある."""
    return bool(epcs.get("0080") and epcs.get("0121"))


class PanasonicAuthError(Exception):
    """Authentication failed (token expired, refresh failed, etc.)."""


class PanasonicApiError(Exception):
    """Generic API error."""


class PanasonicUnknownResultError(PanasonicApiError):
    """書き込みを送ったが、洗濯機に届いたかどうかが分からない(時間切れ・切断・5xx・読めない応答)."""


def _params_to_value(item: dict[str, Any]) -> str | None:
    """{"id", "params": [{"value"}]} の値. ない・null なら None."""
    params = item.get("params") or []
    if params and isinstance(params[0], dict):
        return params[0].get("value")
    return None


def _is_invalid_grant(body: str) -> bool:
    try:
        data = json.loads(body)
    except ValueError:
        return False
    return isinstance(data, dict) and data.get("error") == "invalid_grant"


# ─── Time format helpers ──────────────────────────────────────────


def parse_panasonic_time(hex_str: str) -> int | None:
    """Panasonic 時間 EPC を分単位の総時間に変換.

    フォーマット: high byte = hex で「時」, low byte = hex で「分」(ECHONET Lite の
    時・分. アプリの hourAndMinutesToMinutes も両方 hex で読む. 2026-12-17 訂正:
    旧版は「時」を 10 進で読み、10 時間以上(0x0A〜)で None になっていた).
    例: 0x0302 → 3h 2m = 182 分 / 0x0021 → 0h 33m = 33 分.
    FFFF は無効値で None を返す.
    """
    if not hex_str or hex_str.upper() == "FFFF":
        return None
    if len(hex_str) != 4:
        return None
    try:
        hh = int(hex_str[0:2], 16)  # hex: "02" → 2, "0A" → 10
        mm = int(hex_str[2:4], 16)  # hex: "3A" → 58
        return hh * 60 + mm
    except ValueError:
        return None


def parse_panasonic_text(hex_str: str) -> tuple[str, str | None]:
    """洗剤/柔軟剤 EPC を UTF-16BE デコード.

    Returns: (brand, detail) — brand は銘柄名, detail は投入種別 (任意).
    """
    if not hex_str:
        return ("", None)
    try:
        raw = bytes.fromhex(hex_str).decode("utf-16-be", errors="replace")
    except ValueError:
        return ("", None)
    cleaned = raw.rstrip("\x00")
    parts = cleaned.split("\n")
    brand = parts[0].strip("\x00").strip()
    detail = parts[1].strip("\x00").strip() if len(parts) > 1 else None
    return (brand, detail)


# ─── API Client ───────────────────────────────────────────────────


class PanasonicLaundryClient:
    """Async client for Panasonic SmartLaundry cloud API."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        access_token: str,
        refresh_token: str,
        token_expires_at: datetime | None = None,
    ) -> None:
        self._session = session
        self._access_token = access_token
        self._refresh_token = refresh_token
        self._token_expires_at = token_expires_at or (
            datetime.now(timezone.utc) + timedelta(hours=23)
        )
        # 更新トークンは 1 回しか使えない(更新のたびに替わる)ので、更新は 1 つずつ行う
        self._refresh_lock = asyncio.Lock()
        # 更新した直後に呼ぶ(設定への保存用). 後の要求が失敗しても新しいトークンを失わないため
        self.on_tokens_updated: Callable[[], None] | None = None

    @property
    def access_token(self) -> str:
        return self._access_token

    @property
    def refresh_token(self) -> str:
        return self._refresh_token

    @property
    def token_expires_at(self) -> datetime:
        return self._token_expires_at

    # ─── Token management ───────────────────────────────────────

    @staticmethod
    async def exchange_code_for_tokens(
        session: aiohttp.ClientSession, code: str, code_verifier: str
    ) -> dict[str, Any]:
        """初回 authorization code → tokens 交換 (config flow で使用)."""
        payload = {
            "client_id": CLIENT_ID,
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": REDIRECT_URI,
            "code_verifier": code_verifier,
        }
        async with session.post(
            f"{AUTH_BASE}/oauth/token",
            json=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                _LOGGER.warning("Token exchange failed: %s %s", resp.status, body[:200])
                raise PanasonicAuthError(f"Token exchange failed: {resp.status}")
            return await resp.json()

    async def ensure_valid_token(self) -> None:
        """access_token が expire 前なら何もしない、近ければ refresh."""
        if self._token_is_fresh():
            return
        async with self._refresh_lock:
            # Another request may have refreshed while we waited.
            if not self._token_is_fresh():
                await self._refresh_access_token()

    def _token_is_fresh(self) -> bool:
        return datetime.now(timezone.utc) + TOKEN_REFRESH_BUFFER < self._token_expires_at

    async def _refresh_after_401(self, rejected_token: str) -> None:
        """401 の後の更新. 断られたトークンが既に替わっていれば何もしない."""
        async with self._refresh_lock:
            if self._access_token == rejected_token:
                await self._refresh_access_token()

    async def _refresh_access_token(self) -> None:
        """refresh_token で access_token を更新(_refresh_lock を取ってから呼ぶ)."""
        payload = {
            "client_id": CLIENT_ID,
            "grant_type": "refresh_token",
            "refresh_token": self._refresh_token,
        }
        async with self._session.post(
            f"{AUTH_BASE}/oauth/token",
            json=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status != 200:
                body = await resp.text()
                _LOGGER.warning(
                    "Token refresh failed: %s %s", resp.status, body[:200]
                )
                if resp.status in (401, 403) or _is_invalid_grant(body):
                    raise PanasonicAuthError(
                        "Refresh token invalidated, re-auth required"
                    )
                raise PanasonicApiError(f"Token refresh failed: {resp.status}")
            data = await resp.json()

        self._access_token = data["access_token"]
        # refresh_token が rotate される場合は新しいものを保存
        if "refresh_token" in data:
            self._refresh_token = data["refresh_token"]
        expires_in = int(data.get("expires_in", 86400))
        self._token_expires_at = datetime.now(timezone.utc) + timedelta(
            seconds=expires_in
        )
        if self.on_tokens_updated is not None:
            self.on_tokens_updated()
        _LOGGER.debug(
            "Token refreshed, expires_at=%s", self._token_expires_at.isoformat()
        )

    # ─── HTTP helpers ────────────────────────────────────────────

    def _now_timestamp(self) -> str:
        """X-Timestamp ヘッダ用の現在時刻 (JST 形式)."""
        # Panasonic API は JST 想定 (Asia/Tokyo, +0900)
        from datetime import timezone as _tz

        jst = _tz(timedelta(hours=9))
        return datetime.now(jst).strftime("%Y%m%d%H%M%S+0900")

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._access_token}",
            "Cookie": f"atkn={self._access_token}",
            "Content-Type": "application/json;charset=UTF-8",
            "X-Timestamp": self._now_timestamp(),
            "Accept": "application/json",
            "User-Agent": "Dalvik/2.1.0 (Linux; U; Android 10; sdk_gphone64_arm64 Build/QSR1.211112.001)",
            "Accept-Encoding": "gzip",
        }

    async def _api_get(
        self, path: str, extra_headers: dict[str, str] | None = None
    ) -> dict[str, Any]:
        def send() -> Any:
            return self._session.get(
                f"{API_BASE}{path}",
                headers={**self._headers(), **(extra_headers or {})},
                timeout=aiohttp.ClientTimeout(total=30),
            )

        return await self._api_request(send)

    async def _api_post(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        def send() -> Any:
            return self._session.post(
                f"{API_BASE}{path}",
                json=body,
                headers=self._headers(),
                timeout=aiohttp.ClientTimeout(total=30),
            )

        return await self._api_request(send)

    async def _api_request(self, send: Callable[[], Any]) -> dict[str, Any]:
        """要求を送る. 401 のときだけ token を更新して 1 回やり直し、なお 401 なら認証の失敗."""
        await self.ensure_valid_token()
        token = self._access_token
        async with send() as resp:
            if resp.status != 401:
                resp.raise_for_status()
                return await resp.json()
        await self._refresh_after_401(token)
        async with send() as resp:
            if resp.status == 401:
                raise PanasonicAuthError("HTTP 401 after token refresh")
            resp.raise_for_status()
            return await resp.json()

    # ─── Public API ──────────────────────────────────────────────

    async def get_devices(self) -> list[dict[str, Any]]:
        """ユーザー登録機器一覧を取得."""
        data = await self._api_get("/user/devices")
        return data.get("devices", [])

    async def get_device_info(
        self, product_number: str, com_id: str
    ) -> dict[str, Any]:
        """機種仕様(EPC リスト・コース定義など)を取得."""
        data = await self._api_get(
            f"/device/info?product_number={product_number}&com_id={com_id}"
        )
        return data

    async def get_laundry_command(
        self, product_number: str, com_id: str, course_values: list[str]
    ) -> dict[str, Any]:
        """コースごとの情報(種類・指定できる時間・遠隔で選べるか・サブモード). POST /laundry/command.

        本文はアプリと同じく、0x00D0 の値の一覧と品番・機種 ID(キャプチャ 2026-04-26).
        """
        body = {
            "cmds": [
                {"id": "00D0", "params": [{"value": v} for v in course_values]}
            ],
            "com_id": com_id,
            "product_number": product_number,
        }
        return await self._api_post("/laundry/command", body)

    async def get_status(self, appliance_id: str) -> dict[str, str]:
        """運転状況を取得 (GET /device/status を使用).

        Returns: EPC dict (id → value), 例: {"0121": "01", "00DB": "0021", ...}

        注:
        - `X-ApplianceId` ヘッダーが必須(URL parameter ではなく)
        - 本体停止時もサーバ側キャッシュを返す(200 OK、size=3000 の固定値)
        - 過去に `POST /device/control cmd_type=03` を使う設計だったが、
          本体停止時に 400 (`L2E06-018-1306`) を返すため status 取得には
          常に `GET /device/status` を採用する。
          `POST /device/control` は SET 系コマンド専用に残す.
        """
        data = await self._api_get(
            "/device/status",
            extra_headers={"X-ApplianceId": appliance_id},
        )
        epcs: dict[str, str] = {}
        for s in data.get("status", []):
            value = _params_to_value(s)
            if s.get("id") and value is not None:
                epcs[s["id"]] = value
        return epcs

    async def _read_live(
        self, appliance_id: str, keys: list[str] | None
    ) -> dict[str, str]:
        """本体に 1 回問い合わせる. 断られた・状態の値が欠けた応答は PanasonicApiError."""
        body = {
            "requests": [
                {
                    "appliance_id": appliance_id,
                    "cmd_type": "03",
                    "cmds": [{"id": k, "params": []} for k in (keys or EPC_GET_KEYS)],
                    "protocol": "echonetlite",
                    "seq_no": 1,
                }
            ]
        }
        try:
            data = await self._api_post("/device/control", body)
        except aiohttp.ClientResponseError as err:
            if err.status == 400:
                raise PanasonicApiError("live read failed: HTTP 400") from err
            raise
        epcs: dict[str, str] = {}
        for r in data.get("results") or []:
            for c in r.get("cmds") or []:
                value = _params_to_value(c)
                if c.get("id") and value is not None:
                    epcs[c["id"]] = value
        if not has_state(epcs):
            raise PanasonicApiError("live read failed: incomplete answer")
        return epcs

    async def get_status_live(
        self, appliance_id: str, keys: list[str] | None = None
    ) -> dict[str, str]:
        """本体から今の値を読む(遠隔操作の前の確認用). 取り置きの値には切り替えない.

        一時的な失敗が多いので 3 回まで試し、だめなら PanasonicApiError.
        """
        for attempt in range(LIVE_READ_ATTEMPTS):
            if attempt:
                await asyncio.sleep(LIVE_READ_DELAY_SEC)
            try:
                return await self._read_live(appliance_id, keys)
            except PanasonicApiError as err:
                last = err
        raise last

    async def get_status_force_fresh(
        self, appliance_id: str, keys: list[str] | None = None
    ) -> dict[str, str]:
        """本体に強制 RPC して新鮮な EPC 値を取得 (POST /device/control cmd_type=03).

        2026-04-27 観測:本家アプリの「手動更新」ボタンが叩いているのと同じ呼び出し.
        全 EPC を 1 リクエストで本体から取得 → サーバ cache にも反映される.

        通常の `get_status()` (GET /device/status) はサーバ cache を返すが、これは本体に
        WiFi RPC を飛ばして実時間値を取得するため、phase 遷移直後の検出に向いている.

        ただし本体に負荷がかかる(WiFi RPC ↔ 本体マイコン)ため、頻繁な呼び出しは避ける.
        coordinator は HIGH_PRECISION_THRESHOLD_MINUTES 以下の窓だけこのメソッドを使う.

        ★ 400 のフォールバック(2026-04-28 改訂):
        POST /device/control は本体電源 OFF だけでなく、**運転中でも cloud↔本体 WiFi RPC の
        一時失敗で 400 を返す**(レスポンスコード `L2E06-018-1306` =「通信エラー、リトライ推奨」).
        公式アプリの通信の記録でも 25〜80% の頻度で 400 が出ており、アプリは黙ってやり直している.

        従って 400 を「本体オフライン」と短絡せず、cached `get_status()` に **自動 fallback**.
        cached GET は 30〜60s で更新されるサーバキャッシュなので、HP モード 30s ポーリングと
        組み合わせれば実害はない(本家アプリと同等の挙動).

        Returns: EPC dict (id → value), `get_status()` と同じ形式.
        Raises:
            PanasonicAuthError: 401
            ValueError: response が予期せぬ形式の場合
            その他の 400 以外のネットワークエラー
        """
        try:
            return await self._read_live(appliance_id, keys)
        except PanasonicApiError as err:
            _LOGGER.info("%s, falling back to cached GET /device/status", err)
            return await self.get_status(appliance_id)

    async def is_appliance_alive(self, appliance_id: str) -> bool:
        """本体が稼働中かを判定 (POST /device/control cmd_type=03 で疎通確認).

        Panasonic クラウドの仕様:
        - 本体電源 ON / 待機 / 運転中 / ふんわりキープ → 通常 200 OK
          ただし cloud↔本体 WiFi RPC の一時失敗で 400 を返すことがある(`L2E06-018-1306`)
        - 本体電源 OFF / ネット切断(完全停止) → 400 Bad Request `L2E06-018-1306` を **継続的に** 返す

        ★ リトライロジック (v0.1.7):
        公式アプリの通信の記録を調べた結果、運転中でも 400 が **25〜80%** の頻度で
        発生することが判明.単発 400 で「本体停止」と判定すると誤検知が頻発するため、
        `RETRY_ATTEMPTS` 回連続で 400 が返った時のみ False を返す.1 回でも 200 が
        返れば即座に True.

        Returns:
            True: 本体生きている (1 回でも 200 を取得)
            False: 3 回連続で 400(本体完全停止と判定)
        Raises:
            その他のネットワーク・認証エラー
        """
        RETRY_ATTEMPTS = 3
        RETRY_DELAY_SEC = 2

        body = {
            "requests": [
                {
                    "appliance_id": appliance_id,
                    "cmd_type": "03",
                    "cmds": [{"id": "0090", "params": []}],  # 1 EPC だけで疎通確認
                    "protocol": "echonetlite",
                    "seq_no": 1,
                }
            ]
        }
        for attempt in range(RETRY_ATTEMPTS):
            try:
                await self._api_post("/device/control", body)
                return True  # 200 → alive 確定
            except aiohttp.ClientResponseError as err:
                if err.status != 400:
                    raise  # 401/5xx 等は通常通り上に伝播
                if attempt < RETRY_ATTEMPTS - 1:
                    _LOGGER.debug(
                        "is_appliance_alive: HTTP 400 attempt %d/%d, retrying in %ds",
                        attempt + 1,
                        RETRY_ATTEMPTS,
                        RETRY_DELAY_SEC,
                    )
                    await asyncio.sleep(RETRY_DELAY_SEC)
                    continue
                _LOGGER.info(
                    "is_appliance_alive: %d consecutive HTTP 400 → appliance offline",
                    RETRY_ATTEMPTS,
                )
                return False
        return False  # 到達不能だが型チェック対策

    async def send_write(
        self, appliance_id: str, cmds: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """書き込み(遠隔操作)を送る. POST /device/control、cmd_type = "02".

        形はアプリの a7/a・x7/k と同じ(docs/device_spec.md 第 10 章). 実機の結果は 10.5.
        get_status_force_fresh と違い、HTTP 400(L2E06-018-1306 など)でも取り置きの値に
        切り替えず、失敗として PanasonicApiError を上げる(成功と取り違えないため). 再試行もしない.

        cmds: [{"id": "00B2", "params": [{"value": "41"}]}] の形.
        送った後に時間切れ・切断・5xx・読めない応答になったら PanasonicUnknownResultError.

        Returns: 応答の JSON(results[0] の cmd_result・status_code は呼び出し側で確かめる).
        """
        body = {
            "requests": [
                {
                    "appliance_id": appliance_id,
                    "cmd_type": "02",
                    "cmds": cmds,
                    "protocol": "echonetlite",
                    "seq_no": 1,
                }
            ]
        }
        try:
            await self.ensure_valid_token()
        except (TimeoutError, aiohttp.ClientError) as err:
            raise PanasonicApiError(f"write not sent: {type(err).__name__}") from err
        url = f"{API_BASE}/device/control"
        for attempt in range(2):  # 401 のときだけ token を更新して 1 回やり直す
            token = self._access_token
            try:
                async with self._session.post(
                    url,
                    json=body,
                    headers=self._headers(),
                    timeout=aiohttp.ClientTimeout(total=30),
                ) as resp:
                    status, text = resp.status, await resp.text()
            except (TimeoutError, aiohttp.ClientError, UnicodeDecodeError) as err:
                raise PanasonicUnknownResultError(
                    f"no usable answer: {type(err).__name__}"
                ) from err
            if status == 401 and attempt == 0:
                try:
                    await self._refresh_after_401(token)
                except (TimeoutError, aiohttp.ClientError) as err:
                    raise PanasonicApiError(
                        f"write not sent: {type(err).__name__}"
                    ) from err
                continue
            try:
                data = json.loads(text)
            except ValueError:
                data = None
            if status == 401:
                raise PanasonicAuthError("HTTP 401 after token refresh")
            if status >= 400:
                # 断られた理由(code・message)を残す. 一時的な通信エラーか、形の誤りかを見分けるため.
                detail = (
                    f"{data.get('code')} {data.get('message')}"
                    if isinstance(data, dict)
                    else text[:200]
                )
                error = PanasonicUnknownResultError if status >= 500 else PanasonicApiError
                raise error(f"write rejected: HTTP {status} {detail}")
            if not isinstance(data, dict):
                raise PanasonicUnknownResultError("answer is not a JSON object")
            return data
        raise AssertionError("unreachable")

    async def get_user_info(self) -> dict[str, Any]:
        """ユーザー情報 + メッセージ一覧 (アプリホーム画面情報)."""
        # 使っていない(本文の形は未確認)
        body: dict[str, Any] = {}
        return await self._api_post("/users", body)
