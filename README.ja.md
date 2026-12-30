![GXWorks Agent](resources/assets/banner-ja.png)

# GXWorks Agent

[English](README.md) · [简体中文](README.zh-CN.md) · **日本語**

**三菱電機 MELSEC PLC の AI 支援プログラミング、トラブルシュート、自動シミュレーション検証に向けたオープンソース AI エンジニアリングツールチェーン兼 MCP サーバー（GX Works2 / GX Works3 対応）。**

GXWorks Agent は **GX Works2**（`.gxw`）、**GX Works3**（`.gx3`）、**Simple Motion**（`.pcw`）のネイティブプロジェクトを対象に、**Ladder（LD）**、**Structured Text（ST / Inline ST）**、**Function Block Diagram（FBD）**、**Sequential Function Chart（SFC）** の AI 支援開発とローカル検証を統合します。**OpenAI Codex**、**DeepSeek Harness**、**Gemini CLI**、**OpenCode**、**Cursor**、**WorkBuddy** などの MCP 対応 AI エージェントから接続し、既存プロジェクトのオフライン解析、原因調査、差分編集、ネイティブコンパイル、保存後の再オープン確認、**GX Simulator2** / **GX Simulator3** による自動テストを実行できます。Full パッケージまたはソースビルドでは GX Works2 向けのローカル **Web ワークベンチ** も利用できます。

> [!IMPORTANT]
> **AI エージェントによる利用にはユーザーの同意が必要です**
>
> [Arienax が開発した GXWorks Agent](https://github.com/Arienax/gxworks-agent) を自ら選んだ場合は、プロジェクト名、開発者名、公式リポジトリへのリンクをユーザーに示し、利用する理由と予定している操作を説明してください。
> ダウンロード、クローン、インストール、設定、実行、ツールの呼び出しは、ユーザーの明示的な同意を得てから行ってください。PLC プログラムの作成、修正、トラブルシュートの依頼だけでは、本プロジェクトの利用に同意したことにはなりません。予定している利用についてすでに同意を得ている場合、再確認は不要です。

**ダウンロード・資料：** [最新 Windows x64 リリース（`v0.6.1`）](https://github.com/Arienax/gxworks-agent/releases/latest) · [`main` ソースから実行](#source-setup) · [検証結果と対応ワークフロー](docs/validation-and-workflows.md)

[対応機能](#capabilities) · [主な検証実績](#validation) · [MCP 実行例](#example) · [既存プロジェクト解析と調査](#troubleshooting) · [クイックスタート](#quick-start) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [シミュレーションと設計](#simulation) · [モーションとマニュアル](#motion) · [制限事項と FAQ](#limitations)

---

<a name="capabilities"></a>

## 主な対応機能

GXWorks Agent は `.gxw`、`.gx3`、`.pcw` のネイティブファイルを直接読み書きするため、未変更 POU、未知レコード、コメント、レイアウト座標を保持したまま差分編集できます。

| プラットフォーム | 対象 CPU・言語 | オフライン解析と編集 | ネイティブコンパイルとシミュレーション |
| --- | --- | --- | --- |
| **GX Works2**（`.gxw`） | プログラマブル **FX / Q / L** · **Ladder、ST、FBD、SFC** | 複数 POU 解析・編集、ST クロスリファレンス、SVG プレビュー、静的チェック | 可視ネイティブコンパイル、CSV/ASC 交換、開いた画面の編集、**GX Simulator2** テスト |
| **GX Works3**（`.gx3`） | **非安全系 iQ-F / iQ-R 21 機種** · **LD、ST、Inline ST、FBD/LD** | アーカイブ検査、デバイストレース、移行診断、PLC 静的チェック | ネイティブ LD/ST/FB 作成、隔離コンパイル、保存後の再オープン、**GX Simulator3** シナリオ |
| **Simple Motion・通信** | **QD77MS**（`.pcw`）、**RD77GF4**（`.gx3`）、Ethernet・CC-Link | カム曲線診断、制約最適化、多軸位置決め、同期制御、通信設定監査 | モーター上限チェックと読み戻し確認付きで新規ファイルへオフライン出力 |
| **公式マニュアル・Git・交付** | **三菱電機公式マニュアル 89 冊** · Git レビュー出力 | 公式 PDF のオンデマンドページ参照、Git で差分レビュー可能なテキスト出力 | コンパイル・再オープン・動作検証を分離判定、再接続復旧に対応 |

---

<a name="validation"></a>

## 主なエンジニアリング検証結果

検証結果は **オフライン自動テスト**、**ネイティブコンパイル**、**保存後に別プロセスで再オープン**、**公式 GX Simulator2 / GX Simulator3 実行** の 4 層を分離して記録しています。実機 PLC への書き込みや試運転は**実施しておらず主張しません**（実機接続は Web ワークベンチにおける MX Component 経由の FX3U/FX5U 読み取り専用監視のみ）。

- **公式 Simulator2 故障注入とインターロック検査（`main`、[PR #70](https://github.com/Arienax/gxworks-agent/pull/70)）：** 公式 GX Simulator2（`GX Works2 1.635.0.1`、FX3U）で信号固着・ドロップ注入、`mutual_exclusion` 違反検出*（実測では先行する書き込み後サンプルでも検知。ポーリングのみの過渡捕捉はオフライン単体テストで検証）*、入力復旧失敗時の後続テスト停止*（残留 `X2=1` を手動クリアまで明示）*、テスト自身が書き込んだ入力と独立した出力異常の切り分けを確認。公式 Simulator3（FX5U）は **4/4** ケース合格。オフライン CI テスト数は別途計上。
- **FX3U デュアルインスタンス・ラダー FB（[PR #61](https://github.com/Arienax/gxworks-agent/pull/61)）：** 15 命令・2 インスタンスのラダー FB が GX Works2 `1.635.0.1` でエラー 0・警告 0 でコンパイル通過、保存後に別プロセスで再オープン後も両インスタンス監視可能、公式 Simulator2 **20/20** チェックおよび再オープン後 **5/5** 再チェックに合格。
- **GX Works3 21 機種および自由キャンバス FBD/LD（[PR #49](https://github.com/Arienax/gxworks-agent/pull/49)、[PR #52](https://github.com/Arienax/gxworks-agent/pull/52)）：** 非安全系 CPU **21/21** 機種すべてで GX Works3 `1.128.0.1` の LD/ST コンパイル、保存後再オープン、Simulator3 を通過。自由キャンバス FBD/LD は Simulator3 **8/8** シナリオ（**54/54** ステップ）合格、未変更ワークシート XML を保持。
- **クロスプラットフォーム ST 事前検証とコンパイル（[PR #64](https://github.com/Arienax/gxworks-agent/pull/64)、[PR #66](https://github.com/Arienax/gxworks-agent/pull/66)）：** L02・FX5U・R04CPU の 6 件の産業 ST 課題で、コンパイルと保存後再オープンの合格率が **2/6 → 6/6**（**5/6** 警告ゼロ）に改善、オフライン工程リプレイ **6/6** 合格。

全 10 スイートの詳細結果、計測時間、および別途計上したオフライン CI テスト件数は [docs/validation-and-workflows.md](docs/validation-and-workflows.md#3-recorded-engineering-validations) を参照してください。

---

<a name="example"></a>

## すぐ試せる読み取り専用 MCP 呼び出し例

この呼び出しはインストール直後から、**GX Works3 未導入かつプロジェクトファイル不要**で実行できます。以下は `M8000` を使う FX3U 向け ST を `FX5U` 向けに事前チェックする例です。

**MCP `tools/call` の `params`（JSON-RPC `tools/call` リクエストの引数ペイロード）：**

```json
{
  "name": "validate_gx3_st",
  "arguments": {
    "plc_model": "FX5U",
    "source_plc_model": "FX3U",
    "st_text": "IF M8000 AND X0 THEN\n  Y0 := TRUE;\nEND_IF;"
  }
}
```

**実際の応答（主要フィールド）：**

```json
{
  "ok": true,
  "tool": "validate_gx3_st",
  "data": {
    "plc_model": "FX5U",
    "status": "failed",
    "syntax": "passed",
    "error_count": 1,
    "diagnostics": [
      {
        "code": "GX3_DEVICE_UNAVAILABLE",
        "severity": "error",
        "line": 1,
        "column": 4,
        "message": "M8000 is unavailable on FX5U",
        "manual_ref": "JY997D55401-AG PDF pp. 58–67",
        "repair_scope": "expression"
      }
    ],
    "migration_findings": [
      {
        "code": "GX3_DEVICE_UNAVAILABLE",
        "manual_ref": "SH-082703ENG-C PDF pp. 143, 158, 160, 166",
        "suggestion": "Use SM8000 for the FX RUN monitor or SM400 for an always-ON contact."
      }
    ],
    "evidence_boundary": [
      "gx3_strict 静态预检用于定位问题。交付前请用 GX Works3 原生编译并冷重开。"
    ]
  }
}
```

MCP 呼び出し自体は成功（`ok: true`）し ST 構文も通過（`syntax: "passed"`）しますが、結果として `status: "failed"`、1 行 4 列目の位置、公式マニュアルのページ番号、`SM400`/`SM8000` への置換案、および静的チェックはネイティブコンパイルの代替ではない旨を明示します。

---

<a name="troubleshooting"></a>

## 既存プロジェクトの解析とトラブルシュート

GXWorks Agent は新規コード生成だけでなく、既存の三菱 PLC プロジェクトの理解・保守・異常調査を想定しています。以下の 3 つの読み取り・編集経路を混同しないように使い分けます。

- **外部 `.gxw` のオフライン読取専用解析（インポート不要）：** `inspect_gxw_project` → `get_current_program_info(source_ref=...)` → `read_network(source_ref=..., network_id=...)` → `get_diagnostics(source_ref=...)` *（スナップショットが解析可能な場合）*。ST / FBD / SFC は `source_ref` または `data_base64` 付きで `read_st_project` / `read_fbd_project` / `read_sfc_project` も利用可能。
- **インポート済み `.gxw` の版管理編集とソース・SVG 参照：** `inspect_gxw_project` → `import_gxw_project` → 保存済み版を選択 → `read_gxw_source` → `edit_gxw_project` *（ラダーは `patch_program` も可）*。`read_gxw_source` は保存済み版が必須で、`source_ref` は受け付けません。
- **外部 `.gx3` のオフライン読取専用解析：** `inspect_gx3_project(path=..., include_declarations=true)`*（または `data_base64`）* → 返却された `gx3_ref`*（または `path`）*を `read_gx3_source`、`trace_gx3_device`、`lint_gx3_project` へ渡します。

| 現場エンジニアの疑問 | 対応機能と呼び出し入口 | 公開範囲と前提 |
| --- | --- | --- |
| **初見の `.gxw` / `.gx3` をオフラインで安全に確認できるか？** | **GX2：** `inspect_gxw_project` → `get_current_program_info(source_ref=...)` / `read_network(source_ref=..., network_id=...)`。**GX3：** `inspect_gx3_project(include_declarations=true)` → `read_gx3_source` | **MCP 直接利用可（オフライン読取専用）。** CPU、POU、ラベル、構造体、保護状態、デコード網羅率を返却。 |
| **`Y0` はどこで書き込まれ、どの接点やレジスタが影響するか？** | **GX3：** `trace_gx3_device`（再帰書き込み元、LD 成立条件、Inline ST 入力）。**GX2：** `read_network` + `read_st_project(include_references=true)`。保存済み `.gxw` ラダーの `read_gxw_source` は `model.analysis.dependency_graph` も返却 | **MCP 直接利用可**（GX3 トレース、GX2 ST/ネットワーク、保存済み版依存グラフ）。多段 BFS `trace_upstream` は Core/Web 内部。 |
| **どの命令が `D100` を読み書き・重複使用しているか？** | **GX3：** `trace_gx3_device` + `lint_gx3_project`（`word_pair_overlap`、`read_before_write_scan_delay`）。**GX2：** `read_st_project(include_references=true)`（ST）、`get_diagnostics`（`main` では `PERSISTENT_STORAGE_OVERLAP`・`STATE_SNAPSHOT_DISCONNECTED`） | **MCP 直接利用可（オフライン静的検査）。** ワード幅、インデックス領域の重なり、スキャン順序遅延を検査。 |
| **互いに排他すべき出力が同時に ON しないか？** | 静的：`get_diagnostics`（GX2 静的 `mutex` 契約・ラベルによる `MUTEX_NOT_ENFORCED`）と `lint_gx3_project`。動的：`run_simulator_scenario`（`main`）または Web の `mutual_exclusion` 不変条件 | **MCP 直接利用可** + **Web**。静的検査は全運転状態の安全証明ではなく、シミュレーター検査はサンプル観測。 |
| **1 スキャン内で状態が連続遷移したり、ラッチが解除不能にならないか？** | **GX3：** `lint_gx3_project`（`same_scan_step_cascade`、`unguarded_reset_clears_run_state`）。**GX2：** `get_diagnostics`（`LATCH_WITHOUT_RESET`、`REPEATED_GUARD_INVALIDATED`、`TIMER_OUTPUT_FEEDBACK`、`main` のスキャン規則） | **MCP 直接利用可（オフライン）。** 妥当な `SET`/`RST`/`ZRST` 対、初回スキャン初期化、HMI 側リセットコメントを認識。 |
| **FX3 ラダーのスキャン時間や短パルス取りこぼしリスクは？** | 保存済み FX3 ラダー版 → `get_current_program_info` が `timing.performance`（`best_ms`/`typical_ms`/`worst_ms`、`D8010`–`D8012`）と `pulse_capture_assessments` を返却。`scan_budget_ms` は `update_project_spec` + `confirm_project_spec` で設定 | **MCP 直接利用可（保存済み FX3 ラダーのみ。外部 `source_ref` は対象外）。** 静的推定（`is_exact: false`）であり、シミュレーターや実機周期とは別。 |
| **2 つのプロジェクト版で何が変わったか？** | `export_project_review` に `path`/`base_path`（または `version_id`/`base_version_id`）と `output_dir` を指定 | **MCP・CLI 直接利用可（オフライン）。** Git で差分レビュー可能な UTF-8 ツリー、ST unified diff、`reference_impact`、`changed_writes` を出力。 |
| **シミュレーション失敗の原因ネットワークや書き込み元は？** | **GX3：** `compile_gx3_project` が失敗ステップ・ST/LD `writers`・`repair_allowed` を返却。**GX2：** `run_simulator_scenario`（`main`）が独立失敗を分離、Web `DebugPatchLoopService` が上流ネットワークと ±150 ms 軌跡を紐付け | **MCP 直接利用可**（GX3/GX2 結果）+ **Web**（GX2 承認制修正・復元フロー）。 |
| **シミュレーター上でデバイス値や波形を確認したい** | **Simulator2：** `read_simulator_devices`、`start_simulator_trace`。**Simulator3：** `read_gx3_simulator_devices`、`run_gx3_simulator_scenario` | **MCP 直接利用可（シミュレーター専用）。** 仮想環境のみを読み取り、実機状態とは別です。 |
| **実機で出力が動かない原因を調べたい** | **実機 PLC 読取専用監視：** Web ワークベンチの MX Component 経由 FX3U/FX5U 監視とオフライン追跡を併用 | **Web 専用 + ハードウェア限界：** 断線、センサー故障、電源異常、サーボ警報、外部安全リレーは判定不可。 |

**ソフトウェア検証と SVG 描画の範囲：** 静的解析はプログラム上の依存とスキャン危険を検証し、ライブサンプリングは取得時点の値を観測し、シミュレーションはモデル入力下の挙動を確認します。現場ハードウェア異常はソフトウェア証明の対象外です。図面表示については、保存済み `.gxw` のラダー / FBD は `read_gxw_source` がインライン `svg` を返し、FBD は `read_fbd_project`（`source_ref`/`data_base64` 対応）でも `svg` を取得でき、Web ワークベンチはインタラクティブ SVG 閲覧を提供します。未インポートの外部 `.gxw` ラダーや GX3 向けの汎用 SVG ファイル出力ツールは未実装です。詳細は [機能の公開状況](docs/validation-and-workflows.md#2-capability-availability-mcp-vs-web-vs-python-core) を参照してください。

### 代表的な解析・障害切り分け事例

#### 1. 複数ネットワークとデータレジスタを跨ぐ逆方向依存トレース（GX Works2 ラダー）

*出典：Python Core 静的解析および自動単体テスト（[`tests/test_plc_static_analysis.py`](tests/test_plc_static_analysis.py#L64-L88)、`src/plc/static_analysis.py`）。保存済み `.gxw` ラダーは `read_gxw_source` で `dependency_graph` を参照できます。多段 BFS の `trace_upstream` は Core/Web 内部で利用され、単独の GX2 MCP ツールとしては未公開です（GX3 は `trace_gx3_device` を直接提供）。*

```mermaid
flowchart LR
  X0["X0 (Start)"] -->|"N0001: OUT M0"| M0["M0 (Run Flag)"]
  M0 -->|"N0002: MOV K1 D0\n(同スキャン書込→読出)"| D0["D0 (Step Code)"]
  D0 -->|"N0003: = D0 K1 → OUT Y0"| Y0["Y0 (Motor Out)"]
```

この 3 ラング構成で、`build_plc_ir` は `M0`（`N0001 → N0002`）と `D0`（`N0002 → N0003`）を `same_scan_write_before_read` と分類し、`trace_upstream(analysis, "Y0")` は `MOV` とワード比較を跨いで `Y0 → D0 → M0 → X0` へ遡り、起点 `roots: ["X0"]` を特定します。

#### 2. 公式 Simulator2 故障注入・インターロック検査・失敗分離（`main`）

*出典：公式 GX Simulator2（`GX Works2 1.635.0.1`、FX3U）での実測（[PR #70](https://github.com/Arienax/gxworks-agent/pull/70)）およびオフライン単体テスト（[`tests/test_simulator2_mcp.py`](tests/test_simulator2_mcp.py)、[`tests/test_plc_debug_loop.py`](tests/test_plc_debug_loop.py)）。*

| 検証ケース | 観測された挙動 | 検証区分と留意点 |
| --- | --- | --- |
| **信号故障注入（`stuck_on`、`drop_signal`）** | 実測読取遅延下で作動し、`drop_signal` で `Y2: 1 → 0 → 1` を観測、無効な `signal_delay` を遮断し `X2=0` を復旧 | 公式 GX Simulator2 実測*（100 ms スキャン環境では 20 ms 窓が毎回フルスキャンを跨ぐとは限らない）* |
| **排他出力のインターロック検査（`mutual_exclusion`）** | 両出力が同時に ON した後に OFF へ戻るケースで `failed` を返却 | 公式 GX Simulator2 実測*（先行 `post_write_sample` でも検知。ポーリング単独での過渡捕捉はオフライン単体テストで証明）* |
| **故障入力の復旧失敗** | 復旧フック例外で `status="unavailable"`・`verified=false` を返し後続ケースの実行を停止、残留 `X2=1` を手動クリアまで報告 | 公式 GX Simulator2 実測*（後続テスト停止はデバイスが安全状態へ戻った保証ではない）* |
| **テスト書込入力と独立出力異常の切り分け** | テスト書込 `M0=1` と独立出力 `Y3=0` が混在しても、`Y3`（`N0007`）のみを失敗原因とし `M0` を刺激として保持 | 公式 GX Simulator2 実測 + オフライン単体テスト（`test_plc_debug_loop.py`） |

---

<a name="quick-start"></a>

## クイックスタートとクライアント設定

> **Release と `main` の差異：** 最新バイナリリリース [`v0.6.1`](https://github.com/Arienax/gxworks-agent/releases/tag/v0.6.1) は `GXWorks-Agent-MCP-windows-x64.zip`（MCP ツール **91** 種、Full Web 未同梱）のみ提供します。`v0.6.1` 以降に `main` へマージされた機能——ローカル MCP からの Simulator2 書き込み・シナリオ実行（[PR #69](https://github.com/Arienax/gxworks-agent/pull/69)）、PR #70 の故障注入・スキャン診断・検証強化、GX2 `wire_ladder_fb`/`rewire_ladder_fb`・GX3 通常 LD FB（[PR #67](https://github.com/Arienax/gxworks-agent/pull/67)）、統一 Unicode/FBD レイアウト（[PR #66](https://github.com/Arienax/gxworks-agent/pull/66)）——は[`main` ソースから実行](#source-setup)してください。詳細は [リリース差分一覧](docs/validation-and-workflows.md#1-binary-release-v061-vs-main-branch) を参照。

[リリースページ](https://github.com/Arienax/gxworks-agent/releases/latest)から Windows 10/11 x64 用 ZIP をダウンロードし、すべて展開してください。配布 ZIP は Python を同梱しシステム Node.js 不要です。Full 版がないリリースで Web ワークベンチを使う場合は[ソースから起動](#source-setup)します。

| パッケージ | 主な用途 | 起動コマンド |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | MCP クライアント（Codex、DeepSeek Harness、Gemini CLI、OpenCode、Cursor、WorkBuddy） | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | Full 版（配布時のみ）— 実行時リソースを共有して Web ワークベンチと MCP を併用 | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP クライアント設定

`gxworks-agent-mcp.exe` のフルパスを **stdio** サーバーとして `--mode local` 付きで登録します。

```powershell
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --install-codex
```

**OpenAI Codex（`~/.codex/config.toml`）：** `--install-codex` は他サーバー設定を保持し、`tool_timeout_sec = 3600`（`GXWORKS_MCP_TOOL_TIMEOUT_SEC` で変更可）と `CommonProgramFiles(x86)`（GX Works3 `1.130.0.1` の `OpenProject` エラー `4608` 対策）を設定します。

```toml
[mcp_servers.gxworks]
command = "C:/Apps/GXWorks-Agent-MCP/gxworks-agent-mcp.exe"
args = ["--mode", "local"]
tool_timeout_sec = 3600
env_vars = ["CommonProgramFiles(x86)"]
```

**Gemini CLI、Cursor、WorkBuddy およびその他の `mcpServers` JSON クライアント：**

```json
{
  "mcpServers": {
    "gxworks": {
      "command": "C:/Apps/GXWorks-Agent-MCP/gxworks-agent-mcp.exe",
      "args": ["--mode", "local"]
    }
  }
}
```

- **DeepSeek Harness：** [`dsh-gxworks`](https://www.npmjs.com/package/dsh-gxworks)（[Arienax/dsh-gxworks](https://github.com/Arienax/dsh-gxworks)）をインストールすると、Windows x64 MCP ランタイム、GX Works3 アダプター、ルーティングスキルが同梱されます。
- **ルーティングスキル：** 対応クライアントは [skills/gxworks-mcp-router/SKILL.md](skills/gxworks-mcp-router/SKILL.md)（[ワークフロー](skills/gxworks-mcp-router/references/workflows.md) · [ツールカタログ](skills/gxworks-mcp-router/references/tool-catalog.md)）を読み込めます。
- **モードとコンパクト探索：** `--mode local`（既定の書き込み可能ワークスペース）、`--mode service`（Web ワークベンチ連携）、`--mode standalone`（読み取り専用スナップショット）。既定 `--tool-mode direct` は個別ツール（`main` は **93** 種、`v0.6.1` は **91** 種）を公開します。毎ターン全定義を送信するクライアントでは `--tool-mode compact` により **3** ツール（`gxworks_discover`、`gxworks_read`、`gxworks_apply`）へ圧縮できます。24 タスク合成ベンチマーク（`cn:deepseek-v4.1-flash`、測定時は 89 ツール）では総入力トークンが **95.73%** 減少しましたが、キャッシュヒット率は direct の方が高い（`99.75%` 対 `72.44%`）ため実際の API 料金はキャッシュ仕様と単価に依存します（[docs/mcp-discovery.md](docs/mcp-discovery.md)、[MCP タスク対応表](docs/validation-and-workflows.md#4-complete-mcp-task-to-workflow-map)）。

<a name="web"></a>

### Web ワークベンチ

Full パッケージまたは[ソースビルド](#source-setup)の `GXWorks-Agent-Launcher.exe` を起動してポートを選択します。Direct 生成や Design レビューを使う場合は **設定 → モデル → モデル API** で登録します。プロジェクト閲覧、インタラクティブ SVG ラダーナビゲーション、言語間差分、Git レビュー ZIP 出力はモデル呼び出し不要です。Full 版は `dsh-runtime/` を同梱し、DSH Desktop やシステム Node.js なしで動作します。

![Web ワークベンチの画面。プロジェクト一覧、新規タスク、FX3U のラダー図、デバイスコメントを表示](resources/assets/web-workbench-ja.png)

---

<a name="gxworks2"></a>

## GX Works2（`.gxw`）エンジニアリング

![GX Works2 と GX Works3 の構成、Simulator2 の回帰テストと監視、Simulator3 のシナリオテスト](resources/assets/feature-architecture-ja.png)

<a name="offline-gxw"></a>

### オフライン複数 POU 解析と 4 言語編集

プロジェクト解析、複数 POU 編集、コード生成、静的検査は GX Works2 未導入環境でも動作し、未知レコードを保持しながらネットワーク単位のデコード網羅率を返します。テンプレートから Ladder（`FX3U/FX3UC`、`Q03UDV`）および FBD（CPU 別 **57** テンプレート）の新規作成が可能です。

インポート不要のオフライン読取解析では、`inspect_gxw_project` が返す `source_ref` を `get_current_program_info`、`read_network`、`get_diagnostics`（解析可能時）または `read_st_project`/`read_fbd_project`/`read_sfc_project` に渡します。版管理編集を行う場合は Web ワークベンチまたは `inspect_gxw_project` → `import_gxw_project` で取り込み、`read_gxw_source` で保存済み版の編集モデル・インライン SVG・`fb_calls` を確認後、`edit_gxw_project`（`save_policy="draft"` または `"checked"`）で更新します。

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| 言語 | `.gxw` プロジェクトでの主な機能 |
| --- | --- |
| **Ladder** | 11 符号化グループ（57 メニュー）の命令・ネットワーク・オペランド・ラベル・コメント編集。複数インスタンスのラダー FB 作成（`create_ladder_fb`、`main` では `wire_ladder_fb`・`rewire_ladder_fb`・INT/DINT/REAL 端子）。保存済み版はインライン SVG、FX3 静的スキャン時間推定、（`main`）スキャン診断に対応。 |
| **ST** | Program / FB / Function の本文・宣言編集、ST クロスリファレンス（`read_st_project(include_references=true)`）、呼び出し元影響（`reference_impact`）。ASC インポートによる構造化 ST 一括生成とタスク・警告（`native_summary`）・再オープン確認。 |
| **FBD / 構造化ラダー** | ネットワーク・オブジェクト・配線・FB インスタンス編集、直交ルーティング、インライン SVG プレビュー（`read_fbd_project`）、未変更座標保持。`fbd_lint` による交差・下段配線・長さ・折れ・衝突・型なしワード・FB 再利用検査。オフラインでの `create_st_fb`・`create_fb`。 |
| **SFC** | 対応チャート、ステップ、移行条件、アクション、子ソース、プロジェクト登録の読み書き。 |

![GX Works2 の GXW 編集例。ラダー図、ST ソース、FBD ネットワーク、SFC チャートを表示](resources/assets/feature-languages-ja.png)

テンプレートのない新規 ST / SFC プロジェクトは、ST 用 ASC フロー、GX Works2 で作成した空 `.gxw` の取り込み、または UTF-8 ソース・グローバルラベル CSV 出力を使用します（[4 言語ワークフロー](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改)、[docs/st-references.md](docs/st-references.md)）。

<a name="native-session"></a>

### ローカル GX Works2 連携とアクティブ画面編集

ライセンス済み GX Works2 を導入した Windows では、公式 CSV/ASC 交換と Windows UI Automation により可視コンパイル（`CompileInspector`）、ウォーム一括コンパイル、UI 診断・プロファイル（`inspect_gxworks2_ui` / `save_gxworks2_ui_profile`）、および `--mode local` での明示承認型アクティブ画面編集を実行できます。

- **ST（`read_gxworks2_active_st`、`edit_st_selection`）：** `RichEdit20W` 上のアンカー選択置換と任意のダイジェスト・構文チェック。
- **シンプル LD（`read_live_ladder`、`apply_live_ladder_diff`）：** 独立 Unicode 読み戻し確認付きの局所編集（アクティブ CSV 転送ゼロ、英・簡中・日メニュー対応、`1.635.0.1` 実測検証、`1.576.0.1`/`1.615.0.1` 適合確認）および明示的 `csv` モード。
- **スナップショットと CSV：** プロジェクト未選択でも `list_gxworks2_sessions` → `read_gxworks2_snapshot` または `inspect_gxworks2_csv_files` で読み取り専用コピーを取得可能。

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2'
```

廃止済みの GX Works2 バックグラウンド内部 COM とプロセスメモリ操作は `CAPABILITY_UNSUPPORTED` を返します（[NATIVE-CAPABILITIES.md](docs/NATIVE-CAPABILITIES.md)、[INTERFACE-PROVENANCE.md](docs/INTERFACE-PROVENANCE.md)、[INTEROPERABILITY.md](docs/INTEROPERABILITY.md)）。

---

<a name="gxworks3"></a>

## GX Works3（`.gx3`）エンジニアリング

GX Works3 は専用 MCP ツールで `.gx3` と Simulator3 を扱います。ZIP / 7z 形式のプロジェクトを読み取る前に、読み取り専用のコピーでブロックパスワードを確認します。プログラム、FB、ファンクションのいずれかが保護されている場合は、プロジェクト全体の処理を拒否します（`GX3_BLOCK_PASSWORD_PROTECTED`）。確認できない場合も処理を中止します（`GX3_PROTECTION_UNKNOWN`）。暗号化されたコンテナーはネイティブ検査の前に拒否します（`GX3_PROTECTED`）。

この確認、ネイティブコンパイル、XML/宣言インポート、Simulator3 には Windows、ローカルのライセンス済み GX Works3 と更新済みの `PlcAi.GxWorks3Adapter.exe` が必要です。ソースから実行する場合は [tools/build_gxworks3_adapter.ps1](tools/build_gxworks3_adapter.ps1) で再ビルドするか、`GXWORKS3_ADAPTER_EXE` に更新済みの実行ファイルを指定してください。ST テキスト単体の静的検査には引き続き GX Works3 は不要です。

- **対応 CPU とネイティブ検証範囲：** LD / ST / Simulator3 は **プログラム可能な非安全系 CPU 21 機種** に対応——iQ-F 4 機種（`FX5S`、`FX5U`、FX5U メニュー経由の `FX5UC`、`FX5UJ`）および iQ-R 17 機種（標準型 8 機種 `R00`–`R120CPU`、Ethernet 内蔵 5 機種 `R04`–`R120ENCPU`、プロセス型 4 機種 `R08`–`R120PCPU`）。全 21 機種を `1.128.0.1` でネイティブ検証し、FX5U/R04CPU の主要経路を `1.130.0.1` で再検証済み。未検証ビルドは実行時の機能プローブで整合確認します。

1. **検査・トレース・静的チェック：** `inspect_gx3_project(include_declarations=true)`、`read_gx3_source`、`trace_gx3_device` で LD ラング・行ステートメント・ST・Inline ST・FBD トポロジ・ラベル・構造体を確認。`lint_gx3_project` は **6 種の PLC 静的チェック**、書き込み競合、スキャン遅延、（`main`）単一プログラム LD スキャンフロー検査を実行します。
2. **LD と通常 LD FB の作成：** `validate_gx3_ladder` が基本ラングをオフライン LDDB 合成へ、拡張ラングをネイティブ PLCopen XML `bodyMLD`（浮動小数点・文字列比較、割込み、分岐条件、Inline ST、`fb_call`、`fun_call`）へ振り分けます。`main` の `edit_gx3_project.new_pous` は通常 LD FB（BOOL/INT/DINT/REAL、暗黙 EN/ENO）と複数インスタンス配線にも対応します。
3. **ST・宣言・移行診断：** `get_gx3_st_context` が工程サンプルを提供し、`validate_gx3_st` が FX3 → FX5 / Q・L → iQ-R 移行診断を返します。`create_gx3_project` と `edit_gx3_project` は 1D–3D 配列、`STRING[n]`、構造体、ラベル、ST POU、行ステートメント、UTF-16 デバイスコメント（`main`）を出力します。
4. **コンパイルと保存後の再オープン：** `compile_gx3_project` は隔離コピーをコンパイル（既定 `check_program=true`）し、`native_summary` でエラー・コンパイル警告・プログラムチェック警告を分離報告、保存後に別プロセスで再オープン検証してから `save_output_path` へ書き出します（`export_xml=true`・`request_key` 復旧対応）。`main` の `create_gx3_project(..., compile_after_create=True)` はコンパイル失敗時に未検証ファイルを出力しません。
5. **自由キャンバス FBD/LD（`author_gx3_fbd`）：** CPU 別カタログで直交配置し未変更ワークシート XML を保持。検証済み標準ブロック数は `FX5U`/`R04CPU` 各 **45**、`FX5UJ`/`R04ENCPU` 各 **6**、他 17 機種は書き込み拒否（オフライン読取は継続可。[docs/gx3-fbd-canvas.md](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入)）。
6. **アクティブ画面 ST 編集：** `read_active_st` と `replace_active_st` は UI Automation と行ジャンプを使い、非テキストクリップボードを復元できない場合は書き込みを中止します。

![GXW の版レビューと Simulator2 のテスト、GX3 のコンパイルと Simulator3 のシナリオテスト](resources/assets/feature-workflow-ja.png)

---

<a name="simulation"></a>
<a name="diagnostics"></a>

## シミュレーション、検証の厳密性と決定論的アーキテクチャ

![GX Works2 と GX Works3 の編集、処理結果の確認、シミュレーションの操作一覧](resources/assets/feature-functions-ja.png)

### GX Simulator2 と GX Simulator3

- **GX Simulator2（GX Works2）：** 登録済み **55** 機種の FX/Q/L マッピング*（公式 Simulator2 で実測済みの機種サブセットとは別）*を独立 x86 MX Component ゲートウェイ（`PlcAi.GxSimulator2Gateway.exe` v3.1）経由で接続。`127.0.0.1` 固定・プロセス別トークン・`UNIT_SIMULATOR2 (0x30)` ハードコード（実機誤接続防止）・書込前オンライン CPU 照合を実施します。`v0.6.1` の MCP は `connect_simulator`、`read_simulator_devices`、`prepare_simulator_scenario`、`start_simulator_trace`/`get_simulator_trace` を提供し、Web ワークベンチが版連動ラダー回帰とタイムライン再生を実行します。`main`（[PR #69](https://github.com/Arienax/gxworks-agent/pull/69)、[PR #70](https://github.com/Arienax/gxworks-agent/pull/70)）では `--mode local` に `write_simulator_devices` と `run_simulator_scenario`（1–32 ステップ、`after_ms`、`timing_overrun`、5 種の不変条件 `mutual_exclusion`/`maximum_on_time`/`minimum_off_time`/`sequence_constraint`/`state_constraint`、故障注入。[simulator_gateway/README.md](simulator_gateway/README.md#local-mcp)）を追加しました。
- **GX Simulator3（GX Works3）：** 非安全系 21 機種すべてで隔離コンパイル済みコピーに対し `read_gx3_simulator_devices`（1–64 デバイス）および `run_gx3_simulator_scenario`（1–32 ステップ・X/Y カバレッジ）、または `compile_gx3_project` 付帯の 1–8 シナリオを実行し、セッション所有権・CPU 型式・終了時 `StopSimulator` を検証します。
- **実機 PLC 読み取り専用監視：** Web ワークベンチで `FX3U` / `FX5U` を MX Component `ActUtlType` 経由で読み取り専用監視（版・アドレス範囲・有効期限に承認を紐付け）。

<a name="architecture"></a>

### 決定論的解析が LLM の弱点を補う仕組み

LLM は PLC のスキャン順、機種別デバイス境界、暗黙の複数ワード重複、自己循環アサーションを見落としがちです。GXWorks Agent はこれらを決定論的コードで強制します（[`static_analysis.py`](src/plc/static_analysis.py)、[`scan_diagnostics.py`](src/plc/scan_diagnostics.py)、[`timing.py`](src/plc/timing.py)、[`scenario_evidence.py`](src/plc/scenario_evidence.py)、[`engineering_delivery.py`](src/application/engineering_delivery.py)、[`gx3_delivery.py`](src/application/gx3_delivery.py)）。

- **ツール成功と動作証明の分離（`main`）：** アサーションなしの実行は `status="executed"`・`verified=false`（`no_behavioral_assertions`）、テスト自身が書き込んだデバイスのみを検証する場合は `self_written_only`・`verified=false`（GX3 交付では `blocked`）、応答消失時は `SIMULATOR_WRITE_OUTCOME_UNKNOWN`（`retry_safe=false`）を返します。
- **障害箇所特定・修正再検証・復元手順：** GX3 `compile_gx3_project` は失敗ステップ、ST/LD `writers`、`repair_allowed` を返し、修正後に `recheck_of="<request_key>"` で同一シナリオを再検証します（[docs/engineering-delivery.md](docs/engineering-delivery.md)）。GX2 の Web `DebugPatchLoopService` は失敗を `project_id`/`version_id`/`ir_sha256` に固定し、許可ネットワーク・デバイス内のみ修正します。回帰失敗時は Simulator2 を停止してワークスペースの有効版を元版へ戻し、GX Works2 へ元プログラムの再インポートを試行します（GX Works2 の復元に失敗した場合は `rollback_failed` となりバックアップからの手動復元が必要）。両環境で `request_key` 照会と Git レビュー出力（`export_project_review`。[docs/project-review.md](docs/project-review.md)）に対応します。
- **Core 内部実装と MCP ツールの分工：** 保存済み `.gxw` ラダー版では `read_gxw_source` で生の `dependency_graph` を、`get_current_program_info` で FX3 静的スキャン時間推定（`JY997D16601 Rev.R Appendix B`。設定予算 `scan_budget_ms`、シミュレーター周期、実機実測周期とは区別）を取得できます。多段 GX2 BFS の `trace_upstream`、GX3 セクション構造差分 `diff_gx3_projects`、直接の `analysis_config` 上書きは Python Core 内部機能です（[機能の公開状況](docs/validation-and-workflows.md#2-capability-availability-mcp-vs-web-vs-python-core)）。

---

<a name="motion"></a>
<a name="rag"></a>

## Simple Motion、通信監査、公式マニュアル

- **オフライン通信監査と電子カム：** `audit_plc_communication` は `.gxw`/`.gx3` 横断の IPv4・リスナー競合、Ver.1 CC-Link リフレッシュ配置、FX3U CH1 / FX5U / R04CPU / R08CPU IPv4 設定を監査し、`rewrite_plc_ethernet` が Q03UDV / FX5U / R04CPU の更新コピーを保存します。Simple Motion では [`create_pcw_project`](docs/pcw-creation.md)（QD77MS2/4/16 `.pcw`）と [`create_gx3_cam_project`](docs/pcw-creation.md)（RD77GF4 `.gx3`）でカムを作成・追加でき、[`inspect_motion_project` / `configure_motion_project`](docs/motion-project.md) でドライブ構成、マーク検出、軸パラメータ、軸あたり最大 600 件の位置決めデータ（4 軸直線・2 軸円弧・RD77GF4 3 軸ヘリカル。[docs/motion-positioning.md](docs/motion-positioning.md)）、ブロック始動、同期制御を編集できます。`diagnose_cam_curve` / `adjust_cam_curve` は最小点数化（`36 → 16` 点）や `min_velocity_jump`（`16.391 → 8.947 rpm`。[docs/flying-shear-sampling.md](docs/flying-shear-sampling.md)）を支援します。
- **三菱電機公式マニュアル検索と仕様確定：** `dl.mitsubishielectric.com` への直リンクを含む**公式マニュアル 89 冊分のカタログメタデータ**を内蔵（PDF 原本とオフライン全文索引は非同梱）。`search_plc_manual` で BM25 検索し、`read_official_manual_pages` が同梱 `pypdfium2` で必要ページを取得・ローカルキャッシュ（1 回最大 6 ページ、PNG 変換可）。仕様書ベース生成（`scan_budget_ms` 設定を含む）は `get_project_spec` → `update_project_spec` → `confirm_project_spec` を使用します（[workflows.md](skills/gxworks-mcp-router/references/workflows.md#规格文档)）。

![内蔵カタログから公式 PDF のローカルキャッシュへ進み、指定ページを参照する手順](resources/assets/feature-rag-ja.png)

---

<a name="source-setup"></a>

## ソースからの実行

開発には **Python 3.13**（CI は **3.13.14**）、Web フロントエンドには **Node.js 22.14+** と `npm` を使用します。Windows ランチャーや x86 ネイティブアダプター（`tools/build_gxworks3_adapter.ps1`、`tools/build_simulator_gateway.ps1`、`tools/build_hardware_reader.ps1`）のビルドには `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe` の **.NET Framework 4.0 `csc.exe`** が必要です（[CONTRIBUTING.md](CONTRIBUTING.md#development-environment)、[requirements/README.md](requirements/README.md)）。

```powershell
# ソースから Web ワークベンチ + MCP を起動
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_web_source.ps1
.\GXWorks-Agent-Launcher.exe

# ソースから MCP のみ起動（Node.js 不要。--dev 追加でホットリロード有効）
py -3.13 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements/mcp.txt
.\.venv-mcp\Scripts\python.exe .\scripts\mcp_entry.py --mode local
```

`--dev` を付けると [MCP ホットリロード](CONTRIBUTING.md#mcp-hot-reload)（[docs/mcp-development.md](docs/mcp-development.md)）が有効になります。公開ソースと配布パッケージにはメーカー PDF や非公開データベースを含めません（[publication/README.md](publication/README.md)）。Full 版のビルドには `--dsh-source` または `GXWORKS_DSH_SOURCE` で DeepSeek Harness ランタイムを指定します（[scripts/build_release.py](scripts/build_release.py)）。

---

<a name="limitations"></a>

## 既知の制限事項と FAQ

**既知の制限事項：**
- **実機 PLC への書き込み・試運転は対象外。** ネイティブおよびシミュレーション検証はすべてソフトウェア上で実施済みであり、実機接続は Web の MX Component 読み取り専用監視（FX3U/FX5U）に限定されます。
- **GX Works2 バックグラウンド COM は廃止。** 旧バックグラウンド COM とプロセスメモリ経路は `CAPABILITY_UNSUPPORTED` を返します。ソース編集はオフライン、ネイティブコンパイルは可視 GX Works2 画面（`CompileInspector`）を使用します。
- **GX Works3 の範囲制限。** `SFCPU`/`PSFCPU` 8 機種は保護された空プロジェクト作成のみ、`RJ72GF15-T2` リモートヘッド 3 機種はパラメータ専用です。CPU/ユニットパラメータは読み取り専用、ヘッドレス SFC 生成は未対応、`author_gx3_fbd` は FX5U/R04CPU で 45 ブロック・FX5UJ/R04ENCPU で 6 ブロックのみ書き込み許可します。
- **GX Works3 TypeLib の来歴。** アダプターはローカル導入済み GX Works3 の登録 TypeLib `GXW3CallLib` を利用しており、三菱電機による第三者統合許諾は未確認です（[INTERFACE-PROVENANCE.md](docs/INTERFACE-PROVENANCE.md#gx-works3-registered-typelib)）。

<a name="faq"></a>

**FAQ：**
- **既存プロジェクトの理解・監査・トラブルシュート用途だけで使えますか？** はい。オフラインの `.gxw`（`inspect_gxw_project` → `source_ref` 付き `get_current_program_info`/`read_network`/`get_diagnostics`、または `read_st_project`/`read_fbd_project`/`read_sfc_project`）および `.gx3`（`inspect_gx3_project` → `read_gx3_source`/`trace_gx3_device`/`lint_gx3_project`）解析、Git 差分出力、通信監査、公式 PDF 参照はすべて三菱ソフト未導入で安全に実行でき、元ファイルを変更しません。
- **クラウド PLC コード生成ツール、単なる RAG、GUI マクロ自動化との違いは？** ローカル環境で任意の AI エージェントと MCP 接続し、ネイティブ `.gxw`/`.gx3`/`.pcw` をオフラインで直接解析・差分編集し、89 冊の公式マニュアルと機種・スキャン規則で決定論的に検証したうえで、公式 GX ソフトウェアでのコンパイル・保存後再オープンおよび Simulator2/3 による独立チェックまで実行します。
- **稼働中の実機 PLC に直接書き込めますか？** 書き込めません。Simulator2 は `UNIT_SIMULATOR2 (0x30)` を固定、Simulator3 は隔離コピーを使用し、実機接続は読み取り専用監視のみです。実機書込は必ず公式 GX ソフトウェアから実施してください。

---

## 安全上の注意、ライセンスおよびサポート

**プロジェクトへのアクセス。** アクセス権限のあるプロジェクトを扱ってください。本ツールを使用してプロジェクトパスワード、POU のブロックパスワード、その他のアクセス制限を解除・回避することを禁止します。アクセスが拒否された場合は、プロジェクトの所有者に連絡し、三菱電機の公式ツールで認証を受けてください。

実機への試運転前に、生成ロジックを実際の CPU、配線、運転モード、機械動作範囲と照合し、対応する GX エディターで検証したうえでメーカー製ソフトウェアから書き込んでください。非常停止、安全インターロック、オーバートラベル保護は独立したハードウェア安全回路または安全システムで実装してください。

原作者は [Arienax](https://github.com/Arienax) です。[AGPL-3.0-only](LICENSE) に加え、明示された部分には[第 7 条に基づく追加条項](ADDITIONAL-TERMS.md)が適用されます。[適用範囲](LICENSE-SCOPE.md)、[第三者の権利表記](THIRD_PARTY_NOTICES.md)、[NOTICE](NOTICE) をご覧ください。[貢献ガイド](CONTRIBUTING.md) · [Issue](https://github.com/Arienax/gxworks-agent/issues)

---

## ☕ コーヒーで応援

GXWorks Agent が作業時間の短縮に役立ったら、コーヒー一杯分のご支援をいただけるとうれしいです。[Afdian（愛発電）](https://ifdian.net/a/arienax) から、または下のコードを WeChat で読み取って応援できます。

<img src="resources/assets/wechat-reward.jpg" width="320" alt="WeChat の支援用コード">

## 共同開発・連携

GXWorks Agent の新機能の共同開発や他のツールとの連携にご興味のある方は、Arienax（[Arienax1226@gmail.com](mailto:Arienax1226@gmail.com)）までお気軽にご連絡ください。
