"""遠隔操作(書き込み)の要求の組み立てと、送る前の確認.

出典は docs/device_spec.md 第 10 章(アプリ 2.12.00 の a7/a・x7/k・j6/g と、
POST /laundry/command の応答). 実機(NA-VX9800L)での結果は 10.5.
コース(遠隔で選べるか・指定できる時間・サブモード)と書き込める EPC は機種の表(profile.py)から引く.
HA に依存しない純粋な関数だけを置き、scripts/tests から直接試験できるようにする.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from .const import COURSE_TYPE_DRY, PHASE_PAUSED
from .profile import CourseInfo, ModelProfile

# 書き込みの cmd_type(アプリの enum util/i: 02 = WriteRequestResponseRequired)
CMD_TYPE_WRITE = "02"

# 0x00B2 洗濯・乾燥設定(アプリの enum util/w). 一時停止(42)・停止(43)と、41 だけを送る再開は、
# アプリにない操作で実機で通ることを確かめていないので、送らない(0.3.5、docs/device_spec.md 10.5)
OP_START = "41"

# 0x0090 ON タイマ予約設定(アプリの enum util/p)
RESERVATION_ON = "41"
RESERVATION_OFF = "42"

# 予約で指定できる最長(0x0092 の時の桁は 1 バイト. アプリの画面は翌日までなので 24 時間で切る)
MAX_RESERVATION = timedelta(hours=24)


class RemoteOperationError(Exception):
    """送る前の確認で止めたときの理由(HA の画面にそのまま出す日本語)."""


def remote_course_options(profile: ModelProfile) -> dict[str, int]:
    """HA の選択肢(表示名 → コースの値). 名前が重なる機種に備え、重なったら値を添える."""
    courses = profile.remote_courses()
    counts: dict[str, int] = {}
    for c in courses:
        counts[c.name] = counts.get(c.name, 0) + 1
    return {
        (c.name if counts[c.name] == 1 else f"{c.name} (0x{c.value:02X})"): c.value
        for c in courses
    }


def _required_value(epcs: dict[str, str], epc: str, label: str) -> str:
    """送る値のもとになる本体の今の値. 答えに欠けていたら、決め打ちで埋めずに断る(0.3.6)."""
    raw = epcs.get(epc)
    if not raw:
        raise RemoteOperationError(
            f"洗濯機の{label}(0x{epc})を読めなかったので、送りませんでした。もう一度押してください"
        )
    return raw.upper()


def _input_mode_flag(raw: str) -> str:
    """アプリと同じく、本体の今の投入モードが手動(00)なら 00、それ以外は FF(家電設定を利用)."""
    return "00" if raw == "00" else "FF"


def course_cmds(
    course: CourseInfo, epcs: dict[str, str], profile: ModelProfile
) -> dict[str, str]:
    """新しく設定するとき(isNew)にコースと一緒に送るもの(a7/a.h・l・i)."""
    if not course.app_available:
        raise RemoteOperationError(
            f"このコース(0x{course.value:02X})はアプリでも遠隔操作に選べません"
        )
    cmds: dict[str, str] = {"00D0": f"{course.value:02X}"}
    if course.related_cmd_id:
        # サブモード(わたし流プラスは 00F1). HA には選ぶ場所がないので、本体の今の値をそのまま送る
        # (アプリはアプリの画面で選んだ値を送る).
        epc = course.related_cmd_id
        cmds[epc] = _required_value(epcs, epc, "サブモード")
    if course.kind != COURSE_TYPE_DRY:
        # アプリは洗濯〜乾燥・洗濯のコースで投入モードを送る(util/c0 の 01・02). 書き込めない機種では送らない
        for epc, label in (("0132", "洗剤の投入モード"), ("0133", "柔軟剤の投入モード")):
            if profile.supports_set(epc):
                cmds[epc] = _input_mode_flag(_required_value(epcs, epc, label))
    return cmds


def check_permitted(epcs: dict[str, str]) -> None:
    """本体で遠隔操作が許可されているか."""
    if epcs.get("0100") != "01":
        raise RemoteOperationError(
            "遠隔操作が許可されていません(洗濯機で「遠隔操作」ボタンを押してください)"
        )


def check_door(epcs: dict[str, str], profile: ModelProfile) -> None:
    """扉が開いていないか. 扉の項目がある機種で読めなかったときも断る(0.3.6)."""
    if not profile.supports_get("00B0"):
        return
    if _required_value(epcs, "00B0", "扉の状態") == "41":
        raise RemoteOperationError("洗濯機の扉が開いています")


def check_not_paused(epcs: dict[str, str]) -> None:
    if epcs.get("0121") == PHASE_PAUSED:
        raise RemoteOperationError(
            "洗濯機が一時停止中です。再開は洗濯機で操作してください"
        )


def check_ready_to_start(epcs: dict[str, str], profile: ModelProfile) -> None:
    """スタート・予約の前の本体の状態の確認. だめなら RemoteOperationError."""
    if epcs.get("0080") != "30":
        raise RemoteOperationError("洗濯機の電源が入っていません")
    check_door(epcs, profile)
    check_permitted(epcs)
    check_not_paused(epcs)
    if epcs.get("0121") != "00":
        raise RemoteOperationError("コースを選んで待っている状態ではありません")


def build_start(
    course: CourseInfo, epcs: dict[str, str], profile: ModelProfile
) -> dict[str, str]:
    """いますぐスタート(isNew は常に真): 00B2 = 41 とコース一式."""
    check_ready_to_start(epcs, profile)
    # 本体が並び順に適用する場合に備え、コースを先に、開始(00B2)を最後に置く
    cmds = course_cmds(course, epcs, profile)
    cmds["00B2"] = OP_START
    return cmds


def build_cancel_reservation(epcs: dict[str, str]) -> dict[str, str]:
    """予約キャンセル(a7/a.g): 0090 = 42."""
    check_permitted(epcs)
    return {"0090": RESERVATION_OFF}


def round_up_10min(t: datetime) -> datetime:
    """アプリの a7/a.b: 分が 10 の倍数でなければ次の 10 分へ. 秒以下は 0."""
    if t.minute % 10:
        t = t.replace(minute=(t.minute // 10) * 10) + timedelta(minutes=10)
    return t.replace(second=0, microsecond=0)


def earliest_finish(course: CourseInfo, now: datetime) -> datetime:
    return round_up_10min(now + timedelta(minutes=course.specifiable_time))


def relative_time_hex(finish: datetime, now: datetime) -> str:
    """0x0092: 今から終了までの時間を、時・分それぞれ 16 進 2 桁に(q7/a.l・a7/a.a).

    アプリは今の時刻の秒・ミリ秒を終了時刻のものにそろえてから差を分で切り捨てる.
    """
    aligned_now = now.replace(second=finish.second, microsecond=finish.microsecond)
    minutes = int((finish - aligned_now).total_seconds() // 60)
    if minutes < 0:
        raise RemoteOperationError("終了時刻が過ぎています")
    hours, mins = divmod(minutes, 60)
    if hours > 0xFF:
        raise RemoteOperationError("終了時刻が遠すぎます")
    return f"{hours:02X}{mins:02X}"


def next_finish_datetime(finish_time, now: datetime) -> datetime:
    """時刻だけの指定を、今以降で最も近い日時に(過ぎていれば翌日. アプリの NextDayFlag と同じ考え)."""
    candidate = now.replace(
        hour=finish_time.hour, minute=finish_time.minute, second=0, microsecond=0
    )
    if candidate <= now:
        candidate += timedelta(days=1)
    return candidate


def build_reserve(
    course: CourseInfo,
    epcs: dict[str, str],
    finish: datetime,
    now: datetime,
    profile: ModelProfile,
) -> dict[str, str]:
    """予約(新規、isNew 真): 0092 = 今から終了まで、0090 = 41、コース一式."""
    check_ready_to_start(epcs, profile)
    if not (profile.supports_set("0090") and profile.supports_set("0092")):
        raise RemoteOperationError("この機種は予約を書き込めません")
    if course.specifiable_time == 0:
        raise RemoteOperationError("このコースは予約できません")
    earliest = earliest_finish(course, now)
    if finish < earliest:
        raise RemoteOperationError(
            f"終了時刻は {earliest:%H:%M} 以降にしてください(このコースは今から "
            f"{course.specifiable_time} 分以上先)"
        )
    if finish - now > MAX_RESERVATION:
        raise RemoteOperationError("終了時刻は 24 時間以内にしてください")
    # コースを先に、予約の時間、予約入(0090)を最後に置く
    cmds = course_cmds(course, epcs, profile)
    cmds["0092"] = relative_time_hex(finish, now)
    cmds["0090"] = RESERVATION_ON
    return cmds


def to_request_cmds(cmds: dict[str, str]) -> list[dict[str, Any]]:
    """{EPC: 値} を API の cmds の形に(ControlRequest$Request.createCmdList)."""
    return [{"id": epc, "params": [{"value": value}]} for epc, value in cmds.items()]


def check_write_result(data: dict[str, Any]) -> None:
    """書き込みの応答の確認. アプリ(z6/a$b・z6/b$d・y6/a$f)と同じく results[0].cmd_result が真なら成功.

    偽なら断られた、値がない・形が違うなら結果が分からない(本体を確かめてもらう).
    """
    results = data.get("results") or []
    first = results[0] if results and isinstance(results[0], dict) else None
    if first is None or "cmd_result" not in first:
        raise RemoteOperationError(
            "結果が分かりませんでした。洗濯機の状態を確かめてください"
        )
    if first.get("cmd_result") is not True:
        raise RemoteOperationError(
            f"洗濯機が受け付けませんでした(cmd_result={first.get('cmd_result')}, "
            f"status_code={first.get('status_code')})"
        )
