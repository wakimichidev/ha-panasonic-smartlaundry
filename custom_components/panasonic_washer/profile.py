"""機種ごとの表(プロファイル). サーバーの機種情報から作る(0.2.0).

アプリと同じく、機種ごとの値は統合の中に持たず、次の 2 つから作る(docs/device_spec.md 13 章):
- GET /device/info?product_number=..&com_id=..  取得・書き込みできる EPC、値の名前
- POST /laundry/command                          コースの種類・指定できる時間・遠隔で選べるか・サブモード

表示名は、統合が決めた共通の名前(const の PHASE_NAMES_JA・SETTING_NAMES_JA など)を優先し、
そこにない値だけサーバーの名前を使う. NA-VX9800 では 0.1.16 と同じ表示になる(scripts/tests/test_profile.py).
HA に依存しない純粋なコードだけを置く.
"""
from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .const import (
    COURSE_TYPE_DRY,
    COURSE_TYPE_WASH,
    COURSE_TYPE_WASH_DRY,
    EPC_GET_KEYS,
    INPUT_MODE_NAMES_JA,
    REMAINING_EPC_BY_COURSE_TYPE,
    SETTING_NAMES_JA,
    TRANSITION_NAMES_JA,
    course_type,
)

# /laundry/command の wash_dry_course_code(アプリの enum util/c0)
_KIND_BY_CODE = {"01": COURSE_TYPE_WASH_DRY, "02": COURSE_TYPE_WASH, "03": COURSE_TYPE_DRY}
_NAME_PREFIX = {COURSE_TYPE_WASH_DRY: "洗濯〜乾燥", COURSE_TYPE_WASH: "洗濯", COURSE_TYPE_DRY: "乾燥"}

# 統合が決めた表示名(全機種共通). サーバーの名前より優先する.
_DISPLAY_NAMES: dict[str, dict[str, str]] = {
    **SETTING_NAMES_JA,
    "0132": INPUT_MODE_NAMES_JA,
    "0133": INPUT_MODE_NAMES_JA,
    "00E2": TRANSITION_NAMES_JA,
}

BUNDLED_DIR = Path(__file__).parent / "profiles"

# NA-VX9800 のサーバーの名前(共通の表示名を決めたときの意味). 他の機種のサーバーの名前がこれと同じ意味のときだけ
# 共通の表示名を使い、意味が違えばその機種のサーバーの名前を使う(0.2.2. 例: 0x00F0 の 03 は LX129 で「衛生ケア(35 分)」).
# profiles/NA-VX9800.json から作った(起動のときにファイルを読まないよう、ここに写す).
_REFERENCE_SERVER_NAMES: dict[str, dict[str, str]] = {
    '00EC': {"41": "ふんわりキープ入", "42": "ふんわりキープ切"},
    '00F7': {"01": "あり", "02": "なし"},
    '00F4': {"00": "乾燥なし", "01": "標準", "03": "しっかり", "04": "時間指定", "05": "省エネ", "FE": "自動"},
    '00EA': {"0F": "15℃", "1E": "30℃", "28": "40℃", "3C": "60℃", "FE": "温水不使用"},
    '00EB': {"40": "風呂水給水なし", "41": "洗いのみ", "42": "すすぎのみ", "44": "洗い＋すすぎ（最終すすぎのみ）"},
    '00E4': {"A0": "高め", "FF": "自動"},
    '00F0': {"00": "なし", "01": "プレ洗浄", "02": "除菌・消臭（槽回転）", "03": "除菌・消臭（槽静止）", "04": "花粉ケア"},
    '00F1': {"00": "", "01": "お好み", "02": "仕上がりアップ", "03": "脱水のみ", "04": "音を抑える", "05": "しっかりすすぎ", "06": "すすぎ１回", "08": "しっかり乾燥", "09": "タイマー乾燥", "0A": "省エネ乾燥"},
    '00F3': {"01": "動作中", "02": "停止中"},
    '0120': {"01": "通常動作中", "02": "特殊動作中"},
    '0122': {"00": "設定なし（運転中以外）", "01": "通知許可する", "02": "通知許可しない"},
    '0123': {"00": "設定なし（運転中以外）", "01": "禁止する", "02": "禁止しない"},
    '0132': {"00": "自動投入なし（手動投入）", "01": "少なめ", "02": "標準", "03": "多め", "FF": "家電設定を利用"},
    '0133': {"00": "自動投入なし（手動投入）", "01": "少なめ", "02": "標準", "03": "多め", "FF": "家電設定を利用"},
    '00E2': {"41": "運転中・洗い工程", "42": "運転中・すすぎ工程", "43": "運転中・脱水工程", "44": "一時停止中", "45": "運転終了・洗濯のみ完了", "51": "運転終了・洗乾or乾燥のみ、ふんわりキープ設定なし　乾燥完了", "52": "運転中・乾燥・送風工程", "53": "運転終了・ふんわりキープ工程", "54": "運転終了・洗乾or乾燥のみ、ふんわりキープ設定あり　ふんわりキープ完了", "61": "運転前待機中", "E1": "運転中・プレ洗浄工程", "E2": "運転中・プレ乾燥工程", "E3": "ナノイー工程", "EF": "運転終了"},
}


def _norm(name: str) -> str:
    """名前の表記の揺れ(全角・半角、空白、括弧、中黒)を除いて比べるための形."""
    name = unicodedata.normalize("NFKC", name or "")
    return re.sub(r"[\s()・、。]", "", name)


def _tidy(name: str) -> str:
    """サーバーの名前を表示用に整える(全角の括弧を半角に、改行を除く)."""
    return name.replace("（", "(").replace("）", ")").replace("\r", "").replace("\n", " ").strip()


def _normalize_course_name(name: str) -> str:
    """サーバーのコース名の表記の揺れをそろえる(「約40 ℃」→「約40℃」、全角 Ｘ → X)."""
    return name.replace(" ℃", "℃").replace("\u3000", " ").replace("Ｘ", "X").strip()


@dataclass(frozen=True)
class CourseInfo:
    """1 コース(0x00D0 の 1 値)."""

    value: int
    name: str  # 表示名(種類の頭つき)
    kind: str | None  # wash_dry / wash / dry
    specifiable_time: int  # 分. 予約の終了時刻は「今 + これ」以降. 0 は予約できないものとして扱う
    app_available: bool  # アプリで遠隔操作に選べるか
    related_cmd_id: str  # サブモードの EPC(わたし流プラスは 00F1). なければ ""


@dataclass
class ModelProfile:
    """1 機種の表."""

    product_number: str
    com_id: str
    source: str  # server / stored / bundled / generic
    get_keys: list[str]
    set_keys: frozenset[str]
    server_names: dict[str, dict[str, str]] = field(default_factory=dict)
    courses: dict[int, CourseInfo] = field(default_factory=dict)
    laundry_setting: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)  # 保存用(device_info・laundry_command)

    # ── 作る ──

    @classmethod
    def from_server(
        cls,
        device_info: dict[str, Any],
        laundry_command: dict[str, Any] | None,
        source: str = "server",
    ) -> "ModelProfile":
        """device/info の応答(devices[0] か全体)と /laundry/command の応答から作る."""
        dev = device_info["devices"][0] if "devices" in device_info else device_info
        sc = (dev.get("supported_cmds") or [{}])[0]
        server_names: dict[str, dict[str, str]] = {}
        for cmd in sc.get("cmds") or []:
            names = {
                str(p.get("value", "")).upper(): p.get("name") or ""
                for p in cmd.get("params") or []
                if p.get("value") is not None
            }
            server_names[str(cmd.get("id", "")).upper()] = names

        # コース: /laundry/command にあればその種類・時間、なければ 0x00D0 の範囲で種類を決める
        cmd_params: dict[int, dict[str, Any]] = {}
        for info in (laundry_command or {}).get("cmd_infos") or []:
            if str(info.get("id", "")).upper() != "00D0":
                continue
            for p in info.get("params") or []:
                try:
                    cmd_params[int(p["value"], 16)] = p
                except (KeyError, ValueError, TypeError):
                    continue
        courses: dict[int, CourseInfo] = {}
        # 並び順は /laundry/command の順(アプリの一覧の順)、残りは device/info の順
        values: list[int] = list(cmd_params)
        for raw_value in server_names.get("00D0", {}):
            try:
                v = int(raw_value, 16)
            except ValueError:
                continue
            if v not in values:
                values.append(v)
        for v in values:
            base = server_names.get("00D0", {}).get(f"{v:02X}")
            p = cmd_params.get(v, {})
            kind = _KIND_BY_CODE.get(str(p.get("wash_dry_course_code", ""))) or course_type(v)
            courses[v] = CourseInfo(
                value=v,
                name=_course_display_name(base, kind, v),
                kind=kind,
                specifiable_time=int(p.get("specifiable_time") or 0),
                app_available=bool(p.get("app_available", False)),
                related_cmd_id=str(p.get("related_cmd_id") or "").upper(),
            )

        return cls(
            product_number=str(dev.get("product_number") or ""),
            com_id=str(dev.get("com_id") or ""),
            source=source,
            get_keys=[str(k).upper() for k in sc.get("get") or []] or list(EPC_GET_KEYS),
            set_keys=frozenset(str(k).upper() for k in sc.get("set") or []),
            server_names=server_names,
            courses=courses,
            laundry_setting=dict(dev.get("laundry_setting") or {}),
            raw={"device_info": dev, "laundry_command": laundry_command},
        )

    @classmethod
    def from_stored(cls, data: dict[str, Any], source: str = "stored") -> "ModelProfile":
        return cls.from_server(data["device_info"], data.get("laundry_command"), source)

    @classmethod
    def generic(cls, product_number: str = "", com_id: str = "") -> "ModelProfile":
        """機種情報が何もないとき. 読み取りは 0.1.x の 50 項目、名前は共通の表だけ、書き込みはしない."""
        return cls(
            product_number=product_number,
            com_id=com_id,
            source="generic",
            get_keys=list(EPC_GET_KEYS),
            set_keys=frozenset(),
        )

    @classmethod
    def bundled(cls, com_id: str) -> "ModelProfile | None":
        """統合に同梱した機種情報(profiles/<com_id>.json). なければ None."""
        path = BUNDLED_DIR / f"{com_id}.json"
        if not com_id or not path.is_file():
            return None
        return cls.from_stored(json.loads(path.read_text(encoding="utf-8")), "bundled")

    # ── 引く ──

    def supports_get(self, epc: str) -> bool:
        return epc.upper() in self.get_keys

    def supports_set(self, epc: str) -> bool:
        return epc.upper() in self.set_keys

    @property
    def can_write(self) -> bool:
        """遠隔操作を送ってよいか. 機種情報がない(generic)ときは送らない."""
        return self.source != "generic" and "00B2" in self.set_keys

    def value_name(self, epc: str, raw: str | None) -> str | None:
        """EPC の値の表示名. 統合の共通の名前 → サーバーの名前 → 値そのもの."""
        if raw is None:
            return None
        name = self.known_value_name(epc, raw)
        return name if name is not None else raw

    def known_value_name(self, epc: str, raw: str | None) -> str | None:
        """value_name と同じだが、どの表にもない値は None."""
        if raw is None:
            return None
        epc = epc.upper()
        key = raw.upper()
        server = self.server_names.get(epc, {}).get(key) or None
        display = _DISPLAY_NAMES.get(epc, {}).get(key)
        if display is not None:
            reference = _REFERENCE_SERVER_NAMES.get(epc, {}).get(key)
            # サーバーの名前がない・比べる元がない・同じ意味なら、共通の表示名
            if server is None or not reference or _norm(server) == _norm(reference):
                return display
        return _tidy(server) if server else None

    def course_name(self, course_id: int | None) -> str | None:
        if course_id is None:
            return None
        info = self.courses.get(course_id)
        return info.name if info else None

    def course_kind(self, course_id: int | None) -> str | None:
        info = self.courses.get(course_id) if course_id is not None else None
        return info.kind if info else course_type(course_id)

    def remaining_epc(self, course_id: int | None) -> str:
        """全体の残り時間の EPC. コースの種類で選び、この機種で読めなければ読めるものに落とす."""
        preferred = REMAINING_EPC_BY_COURSE_TYPE.get(self.course_kind(course_id) or "", "00DB")
        if self.supports_get(preferred):
            return preferred
        for epc in ("00DB", "00ED", "00DC"):
            if self.supports_get(epc):
                return epc
        return preferred

    def remote_courses(self) -> list[CourseInfo]:
        """遠隔操作で選べるコース(アプリと同じく app_available). コースを書き込めない機種は空."""
        if not self.can_write or not self.supports_set("00D0"):
            return []
        return [c for c in self.courses.values() if c.app_available]

    def remote_course(self, course_id: int | None) -> CourseInfo | None:
        if course_id is None:
            return None
        for c in self.remote_courses():
            if c.value == course_id:
                return c
        return None


# エンティティごとに読む EPC. 機種情報があり、そのどれも読めない機種ではエンティティを作らない.
# (ここにないエンティティは常に作る. NA-VX9800 はすべて読める)
ENTITY_GET_EPCS: dict[str, tuple[str, ...]] = {
    "course": ("00D0",),
    "remaining_minutes": ("00DB", "00ED", "00DC"),
    "current_phase_minutes": ("0124",),
    "remaining_predicted": ("0124",),
    "detergent": ("0130",),
    "softener": ("0131",),
    "transition": ("00E2",),
    "error_code": ("0086",),
    "firmware": ("FF01",),
    "remote_enabled": ("0100",),
    "door_open": ("00B0",),
    "abnormal": ("0088",),
    "detergent_low": ("0136",),
    "softener_low": ("0137",),
    "child_lock": ("00F9",),
    "reservation": ("0090",),
}

# 遠隔操作のエンティティごとに書き込む EPC(すべて書き込めるときだけ作る)
ENTITY_SET_EPCS: dict[str, tuple[str, ...]] = {
    "remote_start": ("00B2", "00D0"),
    "remote_pause": ("00B2",),
    "remote_stop": ("00B2",),
    "remote_reserve": ("00D0", "0090", "0092"),
    "remote_cancel_reservation": ("0090",),
    "reservation_finish": ("0090", "0092"),
}


# 実機で断られると分かった遠隔操作(機種 ID → エンティティの key). サーバーの表では書き込めるが、
# 送ると HTTP 400 L3E11-018-1302 になる(2026-12-17、docs/device_spec.md 10.5). これらは作らない.
REMOTE_REJECTED: dict[str, frozenset[str]] = {
    "NA-VX9800": frozenset({"remote_pause", "remote_stop"}),
}


def entity_supported(profile: ModelProfile, key: str) -> bool:
    """この機種でエンティティを作るか."""
    if key in REMOTE_REJECTED.get(profile.com_id, ()):
        return False
    if key in ENTITY_SET_EPCS:
        return profile.can_write and all(
            profile.supports_set(e) for e in ENTITY_SET_EPCS[key]
        )
    epcs = ENTITY_GET_EPCS.get(key)
    if not epcs or profile.source == "generic":
        return True
    return any(profile.supports_get(e) for e in epcs)


def _course_display_name(base: str | None, kind: str | None, value: int) -> str:
    """コースの表示名. 種類の頭(洗濯〜乾燥・洗濯・乾燥)を付ける. 槽洗浄・槽乾燥は付けない."""
    if not base:
        return f"コース 0x{value:02X}"
    name = _normalize_course_name(base)
    if "槽" in name or kind is None:
        return name
    return f"{_NAME_PREFIX[kind]} {name}"
