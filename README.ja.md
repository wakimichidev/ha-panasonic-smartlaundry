# Panasonic SmartLaundry(スマホで洗濯)for Home Assistant

[English](README.md) | **日本語**

[![Validate](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/validate.yml/badge.svg)](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/validate.yml)
[![Tests](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/tests.yml/badge.svg)](https://github.com/wakimichidev/ha-panasonic-smartlaundry/actions/workflows/tests.yml)
[![HACS Custom](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz/)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

アプリ「**スマホで洗濯**」に登録した Panasonic の洗濯機・洗濯乾燥機を、[Home Assistant](https://www.home-assistant.io/) に取り込む
**非公式**のカスタム統合です。Panasonic のクラウドから、工程・コース・残り時間・扉・乾燥フィルター掃除のお知らせ・洗剤タンク・
異常コードなどを読み、アプリと同じ遠隔操作を送れます。

> [!WARNING]
> **非公式です。** Panasonic が作ったもの・認めたものではなく、サポートもありません。公式アプリと同じクラウドの API を使っていて、
> その使い方はアプリとその通信を読んで調べました。Panasonic が予告なく変えたり止めたりすることがあり、使うことがサービスの規約に
> 反するおそれもあります。自分のアカウントと自分の洗濯機だけで、自己責任で使ってください。

## できること

- 🧺 アプリに出る状態: 工程(洗い中・すすぎ中・脱水中・乾燥中・ふんわりキープ中 …)、コース、残り時間
- 🔔 **乾燥フィルター掃除のお知らせ**を二値センサーで(自動化で通知しやすい)
- 🚪 扉・チャイルドロック・予約・異常コード(U11・H21・F01 の形)・洗剤と柔軟剤のタンク
- ▶️ 遠隔のスタート・終了時刻の予約・予約キャンセル(洗濯機の **遠隔** ボタンのランプが点いている間だけ。[遠隔操作](#遠隔操作)を参照)
- 🗂️ **機種ごとの表は、Panasonic の機種情報から起動のときに作る**ので、1 機種の決め打ちではなく、その機種の項目・コース名・
  書き込める項目に合わせて動きます。アプリの一覧の全 60 機種の機種情報で試験しています
- ⏱️ 待機中は 5 分、運転中は 3 分ごと。コースを選んで待っている間と、工程の終わり際は 30 秒ごとに読みます

## 対応機種

アプリの対応機種の一覧にある全機種(2026 年 12 月時点で 142 品番・60 機種)。**実機で使っているのは NA-VX9800L だけ**で、ほかの
機種は機種情報による試験だけです。動いた・動かなかったの報告を歓迎します(品番を添えて issue を立ててください)。

| 種類 | 機種 |
|---|---|
| ドラム式(GUI) | NA-VX9800・VX9900・VX900A・VX900B・LX129A〜F |
| ドラム式(液晶) | NA-VG1200〜VG2900・LX127A〜F・SD10UA・SD10UB・SLX12F |
| 縦型 | NA-FA8K〜FA12V(各世代)・F8AKE〜F10AKE・FW10K1・FW10K2 |

## 入れ方

### HACS(カスタムリポジトリ)

1. HACS → 右上の ⋮ → **カスタムリポジトリ**
2. `https://github.com/wakimichidev/ha-panasonic-smartlaundry` を種類 **統合(Integration)** で追加
3. **Panasonic SmartLaundry (スマホで洗濯)** をインストールして、Home Assistant を再起動

### 手で入れる

`custom_components/panasonic_washer/` を Home Assistant の `config/custom_components/` に写して、再起動します。

Home Assistant 2024.4 以降が要ります。

## 設定(ログイン)

アプリのログインはアプリ専用の戻り先しか受け付けないので、1 か所だけ手作業があり、**パソコンの Chrome**(Chromium 系のブラウザ)が
要ります。洗濯機は先に「スマホで洗濯」アプリに登録しておいてください。

1. 設定 → デバイスとサービス → **統合を追加** → **Panasonic SmartLaundry**。出てくるダイアログは閉じない(**Authorize URL** が出ます)
2. その URL を Chrome で開き、F12 →「**ネットワーク**」タブ →「**ログを保持**」にチェック。種類のフィルタは「**すべて**」にする
3. CLUB Panasonic の**メールアドレス**とパスワードでログイン(reCAPTCHA は普通に通過)
4. ログインの後、画面は回ったまま止まるか、エラーになります。これで正常です
5. ネットワークの一覧の末尾にある、状態が「**(キャンセル)**」の赤い行 `callback?code=...` を右クリック →「コピー」→「**URL をコピー**」
6. ダイアログに URL をそのまま貼って送信(統合が code を取り出します)。code は **1 分ほど**で切れるので急いでください

パスワードを入力するのは Panasonic のページだけです。Home Assistant は、アクセストークンと更新トークンを設定エントリに保存します。
ログインが切れたら、同じ手順での再ログインを求められます。

> [!IMPORTANT]
> 同じログイン(更新トークン)を、ほかのスクリプトや統合で同時に使わないでください。Panasonic は更新のたびに更新トークンを
> 入れ替えるので、1 つのトークンを 2 か所で使うと、互いにログインを切ってしまいます。

## エンティティ

洗濯機 1 台が 1 つのデバイスです。エンティティ ID は洗濯機の名前から付きます(例: `sensor.washer_phase`)。その機種にない項目の
エンティティは作りません。

| エンティティ | 中身 |
|---|---|
| `sensor` 運転状態 | `power_off` / `course_selected` / `running` / `fluffy_keep` / `filter_alarm` / `reserved` / `unknown` |
| `sensor` 動作フェーズ | 今していること(洗い中・すすぎ中・乾燥中・ふんわりキープ中・フィルター掃除のお知らせ …) |
| `sensor` コース | 選んであるコース(例:「洗濯〜乾燥 おまかせ」)。洗い・すすぎ・脱水・乾燥の時間やナノイーなどは属性に |
| `sensor` 残り時間 | 運転が終わるまでの分 |
| `sensor` 現フェーズ残り/(予測) | 今の工程の残りの分。予測の方は読み取りの間も 1 分ごとに減る |
| `sensor` 運転の段階 | アプリが使う運転の段階(運転中・洗い、運転終了・ふんわりキープ完了 …) |
| `sensor` 洗剤/柔軟剤 | 自動投入の銘柄と種類。投入モードと投入量は属性に |
| `sensor` 異常コード | `なし`、または本体に出るコード(U11・H21・F01 …) |
| `sensor` 無線モジュールのソフト版・最終ポーリング日時 | 診断用 |
| `binary_sensor` 運転中 | 運転中とふんわりキープ中に on |
| `binary_sensor` 乾燥フィルター掃除 | **乾燥フィルターの掃除**を求めている間 on |
| `binary_sensor` 扉 | 扉の開閉。**電源が入っている間だけ**分かる |
| `binary_sensor` 遠隔操作 ON | 洗濯機の遠隔のランプが点いている間 on |
| `binary_sensor` 異常・チャイルドロック・予約 | 名前のとおり |
| `binary_sensor` 洗剤/柔軟剤タンク残量少 | 自動投入タンクの残量(ドラム式。縦型は残量を知らせない) |
| `button` 今すぐ更新 | 洗濯機から新しい値を読む |
| `button` 遠隔スタート・予約する・予約キャンセル(NA-VX9800 以外の機種には遠隔一時停止・遠隔停止も) | 遠隔操作(下を参照) |
| `select` 遠隔操作のコース | 遠隔スタート・予約で送るコース(既定は洗濯機で選んであるコース) |
| `time` 予約の終了時刻 | 予約の運転を**終わらせたい**時刻 |

ダッシュボードのカードの例([button-card](https://github.com/custom-cards/button-card) が要ります)は [docs/dashboard_card.yaml](docs/dashboard_card.yaml) にあります。

## 遠隔操作

> [!NOTE]
> **NA-VX9800L で試しました(2026-12-17)。** 終了時刻の予約・予約キャンセル・コースつきのスタートは動きます。
> **一時停止・停止は洗濯機に断られます**(HTTP 400 `L3E11-018-1302`。運転の前も運転中も)。公式アプリにもない操作です。
> このため NA-VX9800 ではこの 2 つのボタンを作りません(0.3.1)。ほかの機種では作りますが、試していません。
> 詳しくは [docs/device_spec.md](docs/device_spec.md) の 10.5。

- 洗濯機が受け付けるのは、**遠隔** ボタンを押してランプが点いている間だけです。それ以外のときは、遠隔操作のボタンは押せません。
  洗濯物を入れて扉を閉めるのは人で、ランプが現場での安全の関門になっています。
- 送る前に洗濯機の値を読み直し、電源が入っている・扉が閉まっている・遠隔操作が許可されている・コースを選んである、のどれかが
  欠けていれば送らずに止めます。
- **遠隔スタート**は、アプリと同じく「遠隔操作のコース」のコースを一緒に送ります。洗濯機で一時停止しているときに押すと再開します。
- 洗濯機で停止すると、遠隔操作の許可が切れます。もう一度 **遠隔** ボタンを押すと、遠隔のボタンが使えます。
- **予約する**は終了時刻の予約を送ります。終了時刻は、今からそのコースの最短の時間以降(10 分単位)、24 時間以内です。
  時刻が今日はもう過ぎていれば翌日になります。
- 洗濯機に断られたら理由を表示し、やり直しはしません。
- 別のプロジェクトの実機の記録([1404423/ha-panasonic-laundry](https://github.com/1404423/ha-panasonic-laundry))では、洗濯機で選んだ
  コースのままのスタートは動き、**違うコース**での予約は断られています。最初に試すときは、「遠隔操作のコース」を洗濯機と同じにしてください。
- 遠隔で選べるコースと指定できる時間は Panasonic のコース情報から取り、これは**登録した品番**でしか返りません。電源の入・切は遠隔ではできません。

## 機種への対応のしかた

起動のときに、その機種の機種情報(`device/info`)とコース情報(`laundry/command`)を Panasonic から取り、Home Assistant に保存します
(`.storage/panasonic_washer.profile.<entry_id>`)。取れなければ、前回の保存 → 同梱の NA-VX9800 の表 → 共通の最小の表(遠隔操作なし)
の順で使います。表示名は、その機種のサーバーの名前が NA-VX9800 と同じ意味のときは統合の日本語の名前を、違えばその機種の名前を使います。

サービス `panasonic_washer.fetch_model_profiles` は、一覧のほかの機種の機種情報を `/config/panasonic_washer_profiles/` に取ります
(読み取りだけ、2 秒間隔)。開発用で、普段は使いません。

## 制限

- **1 つの Panasonic アカウントにつき洗濯機 1 台**。同じアカウントを 2 回設定すると、2 つが更新トークンを取り合います。
- 電源が切れている間、扉は「閉」のまま止まります。運転が終わった後に扉を開けても見えません。
- 強制の読み取り(今すぐ更新・工程の終わり際)は、HTTP 400 `L2E06-018-1306` でよく失敗します。そのときは Panasonic が持っている
  直前の値を使います。公式アプリも同じです。
- 工程の値 20(ファーム更新中)・28(データダウンロード中)は名前は出ますが、運転状態は `unknown` になります。
- NA-VX9800 では、一時停止・停止は遠隔ではできません([遠隔操作](#遠隔操作)を参照)。

## 資料

- [docs/device_spec.md](docs/device_spec.md) — 値の意味、状態の判定、遠隔操作の要求、全 60 機種の調査
- [CHANGELOG.md](CHANGELOG.md)

## 開発

```
python3 tests/run_all.py
```

試験は Home Assistant を小さな代わりの部品に置き換えるので、追加のパッケージは要りません。`tests/test_all_models.py` は全機種の
機種情報(`tests/fixtures_model_infos_20261217.json.gz`)を統合に通します。

## 関連するプロジェクト

- [1404423/ha-panasonic-laundry](https://github.com/1404423/ha-panasonic-laundry) — 同じアプリ向けの別の統合(HACS の既定のストアにある)。
  状態、洗濯機のコース履歴からの予約、スタート。NA-LX127C で試験
- [obynio/panasonic-smart-laundry](https://github.com/obynio/panasonic-smart-laundry) — 読み取りだけ。ログインに captcha が入ってから休止中

## ライセンス

[MIT](LICENSE)。Panasonic・「スマホで洗濯」・各製品名は、それぞれの権利者の商標です。このプロジェクトは Panasonic と関係ありません。
