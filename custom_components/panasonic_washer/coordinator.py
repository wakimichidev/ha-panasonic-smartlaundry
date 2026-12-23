"""DataUpdateCoordinator for Panasonic SmartLaundry."""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, time, timedelta, timezone
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.update_coordinator import (
    DataUpdateCoordinator,
    UpdateFailed,
)
from homeassistant.util import dt as dt_util

from .api import (
    PanasonicApiError,
    PanasonicAuthError,
    PanasonicLaundryClient,
    PanasonicUnknownResultError,
    has_state,
    parse_panasonic_text,
    parse_panasonic_time,
)
from .const import (
    DOMAIN,
    ERROR_CODE_PREFIX,
    FLUFFY_KEEP_MAX_DURATION,
    HIGH_PRECISION_MAX_POLLS,
    HIGH_PRECISION_THRESHOLD_MINUTES,
    PHASE_NAMES,
    PHASE_PAUSED,
    PHASES_FILTER_ALARM,
    PHASES_FLUFFY_KEEP,
    PHASES_NO_HIGH_PRECISION,
    PHASES_RUNNING,
    PREDICTION_TICK_INTERVAL,
    REMOTE_RESEND_GUARD,
    SCAN_INTERVAL_COURSE_SELECTED,
    SCAN_INTERVAL_ERROR,
    SCAN_INTERVAL_HIGH_PRECISION,
    SCAN_INTERVAL_IDLE,
    SCAN_INTERVAL_RUNNING,
    STATE_COURSE_SELECTED,
    STATE_FILTER_ALARM,
    STATE_FLUFFY_KEEP,
    STATE_POWER_OFF,
    STATE_RUNNING,
    STATE_RESERVED,
    STATE_UNKNOWN,
    VERIFICATION_MODE,
)
from . import remote
from .profile import ModelProfile

_LOGGER = logging.getLogger(__name__)


def derive_state(epcs: dict[str, str]) -> str:
    """EPC dict から HA に exposure する state を導出.

    判別ルール (2026-04-27 v0.1.4 確定版, docs/device_spec.md 4 章 参照):
    主指標は `0x0080`(画面表示状態:30=ON / 31=OFF). 本家アプリの「電源オフ」
    表示はこの値そのもの. `0x00B0` は扉・蓋の開閉(41=開 / 42=閉)で運転状態では
    ないため使わない(2026-12-17 訂正).

    - `0x0121 ∈ {0x08, 0x1B}` → ふんわりキープ(独立判別、display 値に関わらず優先.
      0x1B は「ふんわりキープ＋フィルタ報知」、2026-12-15 観測)
    - `0x0080 = 0x31` → 電源オフ表示(待機/完了直後/初期、本家アプリ「電源オフ」)
    - `0x0080 = 0x30` (電源 ON 表示):
        - `0x0121 = 0x00` → コース選択完了、運転開始ボタン待ち
        - `0x0121 = 0x12` → 運転終了後のフィルタ報知(filter_alarm、2026-12-15 観測)
        - `0x0121 ∈ PHASES_RUNNING` → 通常運転中の各フェーズ(const.py)
        - `0x0121 = 0x13` → 予約の待ち(reserved、2026-12-17 観測)
        - その他(未分類) → unknown
    - 上記いずれにも該当しない → unknown
    """
    phase = epcs.get("0121", "1C")
    display = epcs.get("0080", "31")

    # ふんわりキープは phase 値で独立判別(display 値に依らず)
    if phase in PHASES_FLUFFY_KEEP:
        return STATE_FLUFFY_KEEP

    # 電源オフ表示 — 待機/完了直後/初期のすべてを含む
    if display == "31":
        return STATE_POWER_OFF

    # display = 30 (電源 ON 表示) — 何らかの動作的状態
    if display == "30":
        if phase == "00":
            return STATE_COURSE_SELECTED
        if phase == "12":
            return STATE_FILTER_ALARM
        if phase == "13":
            return STATE_RESERVED
        if phase in PHASES_RUNNING:
            return STATE_RUNNING
        # display=30 だが phase が分類不能 → 観測外パターン
        return STATE_UNKNOWN

    return STATE_UNKNOWN


def derive_phase_key(epcs: dict[str, str]) -> str:
    """0x0121 を機械可読のフェーズキーに変換."""
    phase = epcs.get("0121", "1C")
    return PHASE_NAMES.get(phase, f"unknown_{phase}")


def decode_error_code(raw: str | None) -> str | None:
    """0x0086 メーカ異常コードを本体の表示(U11・H21・F01 など)に直す.

    アプリの LaundryStateFactory.checkError と同じ読み方: 上位バイト 01=U / 02=H / 03=F、
    下位バイトを 10 進 2 桁. 上位 00 は「なし」. 実機では 0000 しか観測がない.
    """
    if not raw or len(raw) != 4:
        return None
    head = raw[:2].upper()
    if head == "00":
        return "なし"
    prefix = ERROR_CODE_PREFIX.get(head)
    try:
        number = int(raw[2:], 16)
    except ValueError:
        return None
    if prefix is None:
        return f"不明 ({raw})"
    return f"{prefix}{number:02d}"


def tri_state(raw: str | None, on: str, off: str) -> bool | None:
    """EPC の値を on/off の 2 値に. どちらでもない(未取得・不明)は None."""
    if raw is None:
        return None
    value = raw.upper()
    if value == on:
        return True
    if value == off:
        return False
    return None


def decode_ascii(raw: str | None) -> str | None:
    """hex の ASCII(FF01 無線モジュールのソフト版など)を文字列に."""
    if not raw:
        return None
    try:
        return bytes.fromhex(raw).decode("ascii").strip("\x00 ") or None
    except (ValueError, UnicodeDecodeError):
        return None


def parse_amount(raw: str | None) -> int | None:
    """自動投入量(0x0134・0x0135)を整数に. 00(未設定)は None."""
    if not raw or raw.upper() in ("00", "FF"):
        return None
    try:
        return int(raw, 16)
    except ValueError:
        return None


def derive_course_settings(
    epcs: dict[str, str], profile: ModelProfile | None = None
) -> dict[str, Any]:
    """コースの設定値を名前つきの dict に(course センサーの attribute 用)."""
    if profile is None:
        profile = ModelProfile.generic()

    def named(epc: str) -> str | None:
        return profile.value_name(epc, epcs.get(epc))

    def minutes(epc: str, auto: str, auto_label: str = "自動") -> int | str | None:
        raw = epcs.get(epc)
        if raw is None:
            return None
        if raw.upper() == auto:
            return auto_label
        if len(raw) == 2:  # 脱水時間(分)・すすぎ回数は 1 バイト
            try:
                return int(raw, 16)
            except ValueError:
                return None
        return parse_panasonic_time(raw)

    return {
        "wash_minutes": minutes("00E5", "00FF"),
        "rinse_times": minutes("00E6", "FF"),  # 1 バイトの回数(00 は脱水のみ)
        "spin_minutes": minutes("00E8", "FF"),
        "dry_minutes": minutes("00E9", "0000", "設定なし"),
        "dry_method": named("00F4"),
        "water_level": named("00E4"),
        "warm_water": named("00EA"),
        "bath_water": named("00EB"),
        "nanoe": named("00F0"),
        "my_flow_sub_mode": named("00F1"),
        "fluffy_keep_setting": named("00EC"),
        "auto_tub_cleaning": named("00F7"),
        "laundry_basket_mode": named("00F3"),
    }


class PanasonicWasherCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator that polls /device/control (cmd_type=03) periodically."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: PanasonicLaundryClient,
        appliance_id: str,
        profile: ModelProfile | None = None,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=DOMAIN,
            update_interval=SCAN_INTERVAL_IDLE,
        )
        self._entry = entry
        self.client = client
        # 機種の表(0.2.0). 取得する EPC・名前・コース・遠隔操作はここから引く
        self.profile: ModelProfile = profile or ModelProfile.generic()
        self.appliance_id = appliance_id
        self.last_state: str = STATE_UNKNOWN
        # ふんわりキープ開始時刻を記録(API はサーバキャッシュを返すため、
        # 本体停止検知できない → 時間ベースのフォールバックで idle に戻す)
        self._fluffy_keep_started_at: datetime | None = None
        # 本体停止・6 時間で打ち切ったら、0x0121 がふんわりキープ以外になるまで power_off のまま
        self._fluffy_keep_ended: bool = False
        # remaining_predicted 用 anchor: 残り時間が変化した瞬間の(時刻, 値)を記録
        self._remaining_anchor_at: datetime | None = None
        self._remaining_anchor_minutes: int | None = None
        self._last_remaining_minutes: int | None = None
        # 高精度ポーリングモード(phase 終端窓のみ ON)
        self._high_precision_active: bool = False
        # 強制取得を続けている間の(工程, 残り時間)と回数(上限 HIGH_PRECISION_MAX_POLLS)
        self._hp_key: tuple[str | None, int | None] | None = None
        self._hp_polls: int = 0
        # 遠隔操作は 1 つずつ. スタート・予約の後しばらくは次を断る(二重の送信を防ぐ)
        self._remote_lock = asyncio.Lock()
        self._remote_guard_until: datetime | None = None
        # 次回の poll を強制 fresh にする一回限りのフラグ(button.force_refresh で立つ)
        self._force_next_fetch: bool = False
        # 遠隔操作: HA で選んだコース(None なら本体で選んであるコース)と予約の終了時刻
        self.remote_course: int | None = None
        self.reservation_finish: time | None = None
        self._last_panel_course: str | None = None
        # 1 分 tick(remaining_predicted の補間用)
        self._tick_unsub = async_track_time_interval(
            hass, self._async_predict_tick, PREDICTION_TICK_INTERVAL
        )

    async def async_shutdown(self) -> None:
        """Clean up the 1-min tick listener on integration unload."""
        if self._tick_unsub is not None:
            self._tick_unsub()
            self._tick_unsub = None
        await super().async_shutdown()

    @callback
    def _async_predict_tick(self, now: datetime) -> None:
        """1 分 tick: listener 再評価 + 予測ベース HP モード自動発火.

        (1) listener 再評価: remaining_predicted sensor のクライアント側
            カウントダウンを HA に促す.
        (2) HP モード自動発火: フェーズ残り(予測値)が閾値を切ったら、
            ポーリング cadence を待たずに HP モード(30s 間隔)へ即時切替.
            ポーリング間隔(3 分)が閾値(2 分)より大きく、判定窓を踏み外す
            問題への対処.

        ふんわりキープ暴走バグ(v0.1.7.1 既修正)再発防止:
        - last_state == STATE_RUNNING でのみ発火する(FLUFFY_KEEP は除外).
        - 発火後のポーリング末尾の判定で state が RUNNING でなければ
          _high_precision_active が False に戻り解除される.

        タイマー再設定の注意: async_set_updated_data() はポーリングタイマー
        を unschedule/reschedule してしまうので 1 分 tick で呼ぶとポーリング
        が永遠に走らない(v0.1.5 初版バグ). 代わりに async_update_listeners()
        で listener 通知のみ、再ポーリングは async_request_refresh() で発火する.
        """
        if self.data is None:
            return
        self.async_update_listeners()

        # 既に HP モード中 — 二重発火しない
        if self._high_precision_active:
            return
        # FLUFFY_KEEP 含む非 RUNNING 状態は対象外(暴走バグ防止)
        if self.last_state != STATE_RUNNING:
            return
        if not self._high_precision_allowed():
            return
        # anchor 未確立 — 予測不能なので発火しない
        if (
            self._remaining_anchor_at is None
            or self._remaining_anchor_minutes is None
        ):
            return

        elapsed_min = (now - self._remaining_anchor_at).total_seconds() / 60
        predicted = self._remaining_anchor_minutes - elapsed_min

        if predicted <= HIGH_PRECISION_THRESHOLD_MINUTES:
            _LOGGER.debug(
                "HP mode auto-triggered by predicted remaining=%.1f min "
                "(anchor=%d min @ %s)",
                predicted,
                self._remaining_anchor_minutes,
                self._remaining_anchor_at.isoformat(),
            )
            self._high_precision_active = True
            self.update_interval = SCAN_INTERVAL_HIGH_PRECISION
            self.hass.async_create_task(self.async_request_refresh())

    def _high_precision_allowed(self) -> bool:
        """強制取得を続けてよい工程か、同じ値のままの回数が上限に達していないか."""
        phase = self._hp_key[0] if self._hp_key else None
        return (
            phase not in PHASES_NO_HIGH_PRECISION
            and self._hp_polls < HIGH_PRECISION_MAX_POLLS
        )

    async def async_request_force_refresh(self) -> None:
        """User-triggered forced refresh: 次回 poll で必ず POST /device/control を使う.

        button.washer_force_refresh から呼ばれる. 通常の `async_request_refresh()` は
        「ポーリング cadence を待たず即時に poll」だが、cadence 内では cache を返す.
        本メソッドは cache を bypass して本体から強制 fetch する.
        """
        self._force_next_fetch = True
        await self.async_request_refresh()

    def selected_remote_course(self, epcs: dict[str, str] | None = None) -> int | None:
        """遠隔操作で送るコース. HA で選んだものがなければ、本体で選んであるコース(選べるものなら)."""
        if self.remote_course is not None:
            return self.remote_course
        if epcs is None:
            epcs = (self.data or {}).get("raw_epcs") or {}
        raw = epcs.get("00D0")
        try:
            cid = int(raw, 16) if raw else None
        except ValueError:
            cid = None
        return cid if self.profile.remote_course(cid) is not None else None

    async def async_remote(self, action: str) -> None:
        """遠隔操作を 1 回送る. action: start / pause / stop / reserve / cancel_reservation.

        送る前に本体の値を取り直して確かめ、だめなら送らずに HomeAssistantError.
        スタート・再開・予約は、本体から直接読めたときだけ送る(サーバーの取り置きの値では送らない).
        送った後は失敗でも再試行せず、すぐ取り直す. 要求と応答は INFO で残す.
        """
        if self._remote_lock.locked():
            raise HomeAssistantError("遠隔操作を送信中です。終わるまで待ってください")
        async with self._remote_lock:
            await self._async_remote_locked(action)

    def _auth_failed(self, err: Exception) -> HomeAssistantError:
        """ボタンの処理の中では HA が再ログインを始めないので、ここで始める."""
        self._entry.async_start_reauth(self.hass)
        return HomeAssistantError(f"ログインが切れています。もう一度ログインしてください: {err}")

    async def _async_remote_locked(self, action: str) -> None:
        if not self.profile.can_write:
            raise HomeAssistantError(
                "この洗濯機の機種情報がないので、遠隔操作は送りません"
            )
        starts = action in ("start", "reserve")
        if (
            starts
            and self._remote_guard_until is not None
            and datetime.now(timezone.utc) < self._remote_guard_until
        ):
            raise HomeAssistantError(
                "送ったばかりです。洗濯機の状態を確かめてから、もう一度押してください"
            )
        read = (
            self.client.get_status_live if starts else self.client.get_status_force_fresh
        )
        try:
            epcs = await read(self.appliance_id, self.profile.get_keys)
        except PanasonicAuthError as err:
            raise self._auth_failed(err) from err
        except Exception as err:  # noqa: BLE001
            raise HomeAssistantError(
                f"洗濯機の状態を読めなかったので、送りませんでした: {err or type(err).__name__}"
            ) from err

        panel_course = epcs.get("00D0")
        if (
            starts
            and epcs.get("0121") != PHASE_PAUSED
            and self.remote_course is not None
            and self._last_panel_course is not None
            and panel_course != self._last_panel_course
        ):
            self.remote_course = None
            self._last_panel_course = panel_course
            self.async_update_listeners()
            raise HomeAssistantError(
                "洗濯機でコースが変わったので、送りませんでした。コースを確かめて、もう一度押してください"
            )

        now = dt_util.now()
        try:
            if action == "start":
                if epcs.get("0121") == "0C":
                    cmds = remote.build_resume(epcs)
                else:
                    course = self.profile.remote_course(self.selected_remote_course(epcs))
                    if course is None:
                        raise remote.RemoteOperationError("遠隔操作のコースを選んでください")
                    cmds = remote.build_start(course, epcs, self.profile)
            elif action == "pause":
                cmds = remote.build_pause(epcs)
            elif action == "stop":
                cmds = remote.build_stop(epcs)
            elif action == "cancel_reservation":
                cmds = remote.build_cancel_reservation(epcs)
            elif action == "reserve":
                course = self.profile.remote_course(self.selected_remote_course(epcs))
                if course is None:
                    raise remote.RemoteOperationError("遠隔操作のコースを選んでください")
                if self.reservation_finish is None:
                    raise remote.RemoteOperationError("予約の終了時刻を決めてください")
                finish = remote.next_finish_datetime(self.reservation_finish, now)
                cmds = remote.build_reserve(course, epcs, finish, now, self.profile)
            else:
                raise remote.RemoteOperationError(f"知らない操作です: {action}")
        except remote.RemoteOperationError as err:
            raise HomeAssistantError(str(err)) from err

        request_cmds = remote.to_request_cmds(cmds)
        _LOGGER.info("remote %s: sending cmd_type=02 cmds=%s", action, request_cmds)
        try:
            data = await self.client.send_write(self.appliance_id, request_cmds)
        except PanasonicAuthError as err:
            raise self._auth_failed(err) from err
        except PanasonicUnknownResultError as err:
            _LOGGER.warning("remote %s: result unknown: %s", action, err)
            self._guard_resend(starts)
            self._force_next_fetch = True
            await self.async_request_refresh()
            raise HomeAssistantError(
                "結果が分かりませんでした。もう一度押す前に、洗濯機の状態を確かめてください"
            ) from err
        except PanasonicApiError as err:
            _LOGGER.warning("remote %s: rejected: %s", action, err)
            self._force_next_fetch = True
            await self.async_request_refresh()
            raise HomeAssistantError(f"洗濯機が受け付けませんでした: {err}") from err
        results = data.get("results") or [{}]
        _LOGGER.info(
            "remote %s: response %s",
            action,
            {k: v for k, v in results[0].items() if k != "appliance_id"},
        )
        try:
            remote.check_write_result(data)
        except remote.RemoteOperationError as err:
            if results[0].get("cmd_result") is None:
                self._guard_resend(starts)
            self._force_next_fetch = True
            await self.async_request_refresh()
            raise HomeAssistantError(str(err)) from err

        self._guard_resend(starts)
        if starts:
            self.remote_course = None  # 次の運転は改めて選ぶ(既定は本体のコース)
        self._force_next_fetch = True
        await self.async_request_refresh()

    def _guard_resend(self, starts: bool) -> None:
        if starts:
            self._remote_guard_until = datetime.now(timezone.utc) + REMOTE_RESEND_GUARD

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch status, derive state, persist refreshed tokens.

        高精度モード(`_high_precision_active=True`)時は POST /device/control で
        本体強制 fetch、それ以外は GET /device/status(server cache).
        """
        # force fresh を使う条件:
        # - HP モード(phase 終端窓)
        # - ボタン経由の手動 force refresh が要求されている
        use_force_fresh = self._high_precision_active or self._force_next_fetch
        self._force_next_fetch = False  # 一回限り、ここで消費

        try:
            if use_force_fresh:
                epcs = await self.client.get_status_force_fresh(
                    self.appliance_id, self.profile.get_keys
                )
            else:
                epcs = await self.client.get_status(self.appliance_id)
        except PanasonicAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except PanasonicApiError as err:
            self.update_interval = SCAN_INTERVAL_ERROR
            raise UpdateFailed(str(err)) from err
        except Exception as err:  # noqa: BLE001
            self.update_interval = SCAN_INTERVAL_ERROR
            raise UpdateFailed(f"Unexpected error: {err}") from err

        if not has_state(epcs):
            # 欠けた応答を「電源オフ」と取り違えない
            self.update_interval = SCAN_INTERVAL_ERROR
            raise UpdateFailed("incomplete status (0080/0121 missing)")

        raw_state = derive_state(epcs)
        # HA で選んだ遠隔操作のコースは、本体がコース選択中でなくなったときと、
        # 本体のパネルでコースが変わったときに捨てる(古い選択で運転しないため)
        panel_course = epcs.get("00D0")
        if raw_state != STATE_COURSE_SELECTED or (
            self._last_panel_course is not None
            and panel_course != self._last_panel_course
        ):
            self.remote_course = None
        self._last_panel_course = panel_course
        now = datetime.now(timezone.utc)

        # alive check の実行可否
        # - VERIFICATION_MODE=True: 毎ポーリング(検証用、運転中/待機中の API 応答パターン記録)
        # - VERIFICATION_MODE=False: ふんわりキープ判定時のみ(通常運用、API 負担最小)
        appliance_alive: bool | None = None
        do_alive_check = VERIFICATION_MODE or (
            raw_state == STATE_FLUFFY_KEEP and not self._fluffy_keep_ended
        )
        if do_alive_check:
            try:
                appliance_alive = await self.client.is_appliance_alive(
                    self.appliance_id
                )
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("alive check failed (None): %s", err)
                appliance_alive = None  # 不明

        # ふんわりキープ判定 + タイムアウト処理
        fluffy_started_at: datetime | None = None
        if raw_state == STATE_FLUFFY_KEEP and self._fluffy_keep_ended:
            state = STATE_POWER_OFF
        elif raw_state == STATE_FLUFFY_KEEP:
            if self._fluffy_keep_started_at is None:
                self._fluffy_keep_started_at = now
            fluffy_started_at = self._fluffy_keep_started_at
            elapsed = now - self._fluffy_keep_started_at

            if appliance_alive is False:
                # 本体完全停止 (POST /device/control が 400) → power_off 扱い
                state = STATE_POWER_OFF
                self._fluffy_keep_ended = True
                self._fluffy_keep_started_at = None
                fluffy_started_at = None
            elif elapsed > FLUFFY_KEEP_MAX_DURATION:
                # 6h タイムアウト保険 (alive check が None=失敗 だった場合の fallback)
                state = STATE_POWER_OFF
                self._fluffy_keep_ended = True
                self._fluffy_keep_started_at = None
                fluffy_started_at = None
            else:
                # alive_check が True or None(不明): ふんわりキープ継続として扱う
                state = STATE_FLUFFY_KEEP
        else:
            # ふんわりキープから抜けた → リセット
            self._fluffy_keep_started_at = None
            self._fluffy_keep_ended = False
            state = raw_state

        # ─── 検証用 debug ログ(VERIFICATION_MODE 時のみ詳細出力) ──────────────
        # 1 サイクルの時系列を取って、ふんわりキープの判定を確かめる用.
        # `logger.custom_components.panasonic_washer: debug` を HA configuration.yaml に追加すると有効.
        if VERIFICATION_MODE:
            elapsed_str = (
                str(now - self._fluffy_keep_started_at)
                if self._fluffy_keep_started_at
                else "n/a"
            )
            _LOGGER.debug(
                "STATE_DERIVATION raw=%s alive=%s final=%s "
                "fluffy_elapsed=%s "
                "EPCs[00B0=%s 0121=%s 0080=%s 00DB=%s 00D0=%s 00E2=%s 0127=%s]",
                raw_state,
                appliance_alive,
                state,
                elapsed_str,
                epcs.get("00B0"),
                epcs.get("0121"),
                epcs.get("0080"),
                epcs.get("00DB"),
                epcs.get("00D0"),
                epcs.get("00E2"),
                epcs.get("0127"),
            )

        # 残り時間 anchor 更新(remaining_predicted 用、現フェーズ残り = 0x0124 を基準)
        new_phase_remaining = parse_panasonic_time(epcs.get("0124", ""))
        phase = epcs.get("0121")
        if phase == PHASE_PAUSED and new_phase_remaining is not None:
            # 一時停止中は残り時間が減らない. 再開したときに今の値から数えられるよう、基準を進めておく
            self._remaining_anchor_at = now
        if new_phase_remaining != self._last_remaining_minutes:
            if new_phase_remaining is not None:
                self._remaining_anchor_at = now
                self._remaining_anchor_minutes = new_phase_remaining
            else:
                self._remaining_anchor_at = None
                self._remaining_anchor_minutes = None
            self._last_remaining_minutes = new_phase_remaining

        hp_key = (phase, new_phase_remaining)
        if hp_key != self._hp_key:
            self._hp_key, self._hp_polls = hp_key, 0
        elif use_force_fresh and self._high_precision_active:
            self._hp_polls += 1

        # 状態に応じてポーリング間隔を切替 + 高精度モード判定
        in_polling_active = state in (STATE_RUNNING, STATE_FLUFFY_KEEP)
        # 高精度モード: STATE_RUNNING のみ対象(phase 終端の遷移検出が目的).
        # STATE_FLUFFY_KEEP は数時間続く定常状態で phase 遷移がないため、HP モードに
        # 入れると 30s ポーリング + force_fresh が無駄に発火し続ける(v0.1.7.1 修正).
        hp_eligible = (
            state == STATE_RUNNING
            and new_phase_remaining is not None
            and new_phase_remaining <= HIGH_PRECISION_THRESHOLD_MINUTES
            and self._high_precision_allowed()
        )
        if hp_eligible:
            self.update_interval = SCAN_INTERVAL_HIGH_PRECISION
            self._high_precision_active = True
        else:
            if in_polling_active:
                self.update_interval = SCAN_INTERVAL_RUNNING
            elif state == STATE_COURSE_SELECTED:
                self.update_interval = SCAN_INTERVAL_COURSE_SELECTED
            else:
                self.update_interval = SCAN_INTERVAL_IDLE
            self._high_precision_active = False

        self.last_state = state

        # 運転コース (0x00D0) と、コースの種類に応じた全体の残り時間の EPC
        try:
            course_id: int | None = int(epcs.get("00D0") or "", 16)
        except ValueError:
            course_id = None
        remaining_epc = self.profile.remaining_epc(course_id)

        # 文字列 EPC をデコード
        detergent = parse_panasonic_text(epcs.get("0130", ""))
        softener = parse_panasonic_text(epcs.get("0131", ""))

        # 遠隔操作状態 (0x0100)
        remote_raw = epcs.get("0100", "")
        if remote_raw == "01":
            remote_enabled = True
        elif remote_raw == "02":
            remote_enabled = False
        else:
            remote_enabled = None  # 未取得 or 未知の値

        return {
            "raw_epcs": epcs,
            "state": state,
            "raw_state": raw_state,  # タイムアウト前の derive_state 結果(デバッグ用)
            "phase_key": derive_phase_key(epcs),
            "phase_raw": epcs.get("0121", ""),
            "course_id": course_id,
            "course_raw": epcs.get("00D0", ""),
            "wash_time_raw": epcs.get("00E5", ""),
            "remaining_minutes": parse_panasonic_time(epcs.get(remaining_epc, "")),
            "remaining_source_epc": remaining_epc,
            "current_phase_minutes": new_phase_remaining,
            "current_phase_planned_minutes": parse_panasonic_time(epcs.get("0127", "")),
            "remaining_anchor_at": (
                self._remaining_anchor_at.isoformat()
                if self._remaining_anchor_at
                else None
            ),
            "remaining_anchor_minutes": self._remaining_anchor_minutes,
            "high_precision_active": self._high_precision_active,
            "detergent_brand": detergent[0] or None,
            "detergent_detail": detergent[1],
            "softener_brand": softener[0] or None,
            "softener_detail": softener[1],
            "remote_enabled": remote_enabled,
            "remote_raw": remote_raw,
            "is_running": state in (STATE_RUNNING, STATE_FLUFFY_KEEP),
            "is_fluffy_keep": state == STATE_FLUFFY_KEEP,
            "filter_alarm": epcs.get("0121", "") in PHASES_FILTER_ALARM,
            # 0.1.14: 扉・異常・タンク残量・チャイルドロック・予約・遷移状態・設定値
            # 扉は電源 ON(0x0080=30)のときだけ. 電源 OFF の間クラウドの値は閉(42)のまま止まる.
            "door_open": (
                tri_state(epcs.get("00B0"), "41", "42")
                if epcs.get("0080") == "30"
                else None
            ),
            "abnormal": tri_state(epcs.get("0088"), "41", "42"),
            "error_code": decode_error_code(epcs.get("0086")),
            "error_raw": epcs.get("0086"),
            "detergent_low": tri_state(epcs.get("0136"), "01", "00"),
            "softener_low": tri_state(epcs.get("0137"), "01", "00"),
            "child_lock": tri_state(epcs.get("00F9"), "01", "02"),
            "reservation": tri_state(epcs.get("0090"), "41", "42"),
            "reservation_relative_minutes": parse_panasonic_time(epcs.get("0092", "")),
            "reservation_start_relative_minutes": parse_panasonic_time(
                epcs.get("00F2", "")
            ),
            "transition_raw": epcs.get("00E2"),
            "transition": (
                self.profile.known_value_name("00E2", epcs["00E2"])
                or f"unknown ({epcs['00E2']})"
                if epcs.get("00E2")
                else None
            ),
            "operation_mode": self.profile.known_value_name("0120", epcs.get("0120")),
            "countdown_ban": self.profile.known_value_name("0123", epcs.get("0123")),
            "course_settings": derive_course_settings(epcs, self.profile),
            "detergent_mode": self.profile.known_value_name("0132", epcs.get("0132")),
            "softener_mode": self.profile.known_value_name("0133", epcs.get("0133")),
            "detergent_auto_amount": parse_amount(epcs.get("0134")),
            "softener_auto_amount": parse_amount(epcs.get("0135")),
            "firmware": decode_ascii(epcs.get("FF01")),
            "fluffy_keep_started_at": (
                fluffy_started_at.isoformat() if fluffy_started_at else None
            ),
            "appliance_alive": appliance_alive,
            "last_polled_at": now,
        }
