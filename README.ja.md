![GXWorks Agent](resources/assets/banner-ja.png)

# GXWorks Agent

[English](README.md) · [简体中文](README.zh-CN.md) · **日本語**

GXWorks Agent は三菱電機 PLC 向けのエンジニアリングツールチェーンです。MCP 経由で任意のモデルを接続できるほか、GX Works2 プロジェクトには内蔵の Web ワークベンチも利用できます。CPU 別の技術知識、決定論的な意味検証、バージョン管理された成果物、GX Works2 / GX Works3 のオフラインおよびネイティブ操作を統合しています。

[クイックスタート](#quick-start) · [対応機能](#capabilities) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [診断とシミュレーション](#diagnostics)

<a name="quick-start"></a>

## クイックスタート

Windows 10/11 x64 用のリリースパッケージをダウンロードし、ZIP 全体を展開してください。両パッケージとも Python ランタイムを同梱しており、システムへの Node.js インストールは不要です。[ダウンロード](https://github.com/Arienax/gxworks-agent/releases/latest)

| パッケージ | 主な用途 | 起動コマンド |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | Codex、Claude Desktop、DeepSeek Harness などの MCP クライアント接続 | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | 実行時リソースを共有して Web ワークベンチと MCP を併用 | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP

クライアントに stdio サーバーを登録し、コマンドに `gxworks-agent-mcp.exe` のフルパス、引数に `--mode local` を指定します。以下の PowerShell コマンドは順に起動、実行環境チェック、Codex への自動登録を行います。

```powershell
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --install-codex
```

| モード | 動作 |
| --- | --- |
| `local` | 既定モード。独立した書き込み可能なワークスペースを使用します（保存先指定は `--mode local --workspace PATH`）。 |
| `service` | 起動中の Web ワークベンチに接続し、プロジェクトと承認フローを共有します。 |
| `standalone` | `--workspace PATH --project PROJECT_ID` で保存済みスナップショットを読み取り専用で開きます（`--workspace` 単独指定でも互換モードとして選択されます）。 |

短縮オプションはそれぞれ `--local`、`--service`、`--standalone` です。`local` モードでは `list_projects` と `select_project(project_id=...)` で既存プロジェクトを選択するか、`create_project` で対象 CPU と言語を指定して新規作成します（GX Works2 の既定は Ladder）。DeepSeek Harness では [dsh-gxworks プラグイン](https://github.com/Arienax/dsh-gxworks)を併用できます。

DeepSeek Harness では、単一の自己完結型 npm パッケージ `dsh-gxworks@0.5.0`（約 43 MB）を利用できます。GX Works3 アダプターを含む Windows x64 MCP ランタイムを同梱しています。初回展開時に旧版のローカルランタイムディレクトリを自動削除します。使用中のディレクトリは残る場合があります。

<a name="web"></a>

### Web ワークベンチ

Full パッケージの `GXWorks-Agent-Launcher.exe` を起動してポートを選択します。Direct 生成や Design レビューを使う場合は **設定 → モデル → モデル API** でモデルを登録してください。プロジェクトの閲覧、差分確認、成果物のエクスポートはモデル呼び出しなしで動作します。

Full パッケージには `dsh-runtime/` が同梱されており、Web 上での Ladder Design、単一プラン分析、Direct 生成および後続編集に利用されます。Web に保存したモデル設定をそのまま使用し、DSH Desktop、別個の DSH アカウント、システム Node.js は不要です。ST、FBD、SFC はそれぞれのモデル経路を使用します。ソース環境での準備は[コントリビューションガイド](CONTRIBUTING.md#development-environment)を参照してください。

![Web ワークベンチの画面。プロジェクト一覧、新規タスク、FX3U のラダー図、デバイスコメントを表示](resources/assets/web-workbench-ja.png)

<a name="capabilities"></a>

## 対応機能

![GXWorks Agent の構成図。MCP と Web の入口、GX Works2 と GX Works3 のプロジェクト形式、および対応するシミュレーター](resources/assets/feature-architecture-ja.png)

| プラットフォームと CPU | オフライン読み書きと検証 | ネイティブ操作 | シミュレーション・監視 |
| --- | --- | --- | --- |
| GX Works2 `.gxw` · プログラマブル FX / Q / L | Ladder、ST、FBD、SFC のオフライン解析・編集・検証 | GX Works2 `1.576A+` とのローカル連携。継続可視 ST/FBD セッションは `1.635M` のデスクトップが対象。 | バージョン別 Ladder テストと登録済み CPU の Simulator2 読み取り専用波形 |
| GX Works3 `.gx3` · プログラム可能な非安全系 iQ-F / iQ-R CPU 21 機種 | LD ラングの基本生成、LD・ST・Inline ST の読み取りと編集、FBD の部分接続の読み取り、静的検証 | PLCopen XML による拡張 LD、ST、構造体、ラベル、POU の編集。コンパイル、保存、コールド再オープン | 全 21 機種でローカル Simulator3 の起動時サンプリングと、I/O カバレッジ付きの多段入力シナリオ |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

<a name="offline-gxw"></a>

### 既存プロジェクトのオフライン処理

プロジェクト解析、ソース編集、コード生成、意味解析は GX Works2 未インストール環境でも動作します。オフライン編集では未知のレコードを保持し、ソースごとの編集可能範囲を返します。新規ネイティブ `.gxw` の作成には互換性のあるローカルインストールが必要です。

Web ワークベンチでは GXW のインポート手順が共通化され、異なる言語の POU の切り替えと差分確認ができます。

1. **インポート**：Web の会話欄に `.gxw` をドロップするか **GXW をインポート** を選びます。MCP `local` モードでは `inspect_gxw_project` で構成を確認してから `import_gxw_project` で取り込みます（通常の Program が複数ある場合は `program` を明示）。
2. **複数 POU の切り替え編集**：同一プロジェクト内で Ladder/FBD Program、ST FB、ST FUNCTION を切り替えて編集できます。MCP では `read_gxw_source` で編集モデルを読み取り、`edit_gxw_project` に `version_id` を指定してソース・宣言・コメントをまとめて更新します。
3. **差分確認と保存**：ソースごとに差分を確認して新バージョンを保存します（`save_policy="draft"` は診断を残して継続、`checked` は新規エラーをブロック）。保存後は `program.gxw` をダウンロードして作業を続けられます。

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| 言語 | 主な GXW 編集機能 |
| --- | --- |
| Ladder | 既存の命令・ネットワーク、オペランド、ラベル、コメントの編集 |
| ST | Program、FB、FUNCTION の本文と宣言の編集、インターフェース変更時の呼び出し元チェック |
| FBD | ネットワーク、オブジェクト、配線、既存 FB インスタンスの編集。`create_fbd_candidate` の `operation="create_st_fb"` で ST FB を作成、`operation="import_library"` で対応する ST ライブラリ実装を移行（FBD ライブラリ本体は対象外） |
| SFC | 対応するチャート、ステップ、移行条件、アクション、子ソース、プロジェクト登録の編集 |

![GX Works2 の GXW 編集例。ラダー図、ST ソース、FBD ネットワーク、SFC チャートを表示](resources/assets/feature-languages-ja.png)

新規 `.gxw` 作成時、Ladder/SFC はシンプルプロジェクト、ST/FBD は構造化プロジェクトが既定です。メニュー構成は機種により異なり、FX1 はシンプル Ladder/SFC、他のプログラマブル FX は構造化 ST/FBD、Q/L はプロジェクト種別に応じてシンプル ST・構造化 Ladder にも対応します（パラメーター専用機種にはプログラム操作がありません）。詳細は[4 言語ワークフロー](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改)を参照してください。

<a name="native-session"></a>

### GX Works2 とのローカル連携

オフライン解析、編集、コード生成、検証には GX Works2 のインストールが不要です。ローカルでの `.gxw` の新規作成、コンパイル、プログラムチェック、保存は **GX Works2 1.576A 以降（`1.576A+`）** が対象です。これらの操作は **1.576A**、**1.615R**、**1.635M** で実測済みです。継続可視 ST/FBD セッションは現在、**1.635M** の対話可能な Windows デスクトップを対象とします。

ローカル ABI を、ワークスペースの COM 仕様、コンパイラーと診断インターフェース、対話型エディターの接続情報の 3 層で自動検出します。高度な診断にはローカルプロジェクトでの確認が必要な場合があります。選択した環境で利用できる機能は検出結果で確認できます。

`1.635.0.1` では、57 個のプログラマブルメニュー（Q 42、L 5、FX 10、計 69 機種）の既定で有効な CPU と言語の組み合わせ **226 件**で、新規作成、ソース作成・編集、コンパイル、プログラムチェック、保存、コールド再オープンを確認しました。[リリースノート](CHANGELOG.md)

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2' --verify-project 'D:\Projects\Sample.gxw'
```

MCP にも同名のツールがあります。`inspect_native_environment` はローカル環境を確認し、オプションで `installation` を指定できます。`configure_native_environment` は環境を設定し、`verify_project` もオプションで受け付けます。

候補保存時に条件を満たし互換ネイティブ経路が利用可能な場合、ネイティブコンパイル、公開プログラム検査、保存、コールド再オープンを自動で試みます。結果は `compilation.acceptance`（または `gx_compile`）、`public_check`、`native_save`、`cold_reopen` を個別に確認してください。参考レベルの公開検査所見のみで収まる場合は保存・再オープンを `not_run` としてオフライン `.gxw` を納品でき、コンパイル失敗時は診断付き候補を保持しつつ有効バージョンを維持します。ネイティブ `.gxw` 新規作成が利用できない環境では、Ladder CSV、ST テキストとラベル、または FBD/SFC 構造化候補を出力します。

`compile_project` は Core 成果物を生成し、`validate_project(native=true)` は保存済み `.gxw` の隔離コピーを検査して元の成果物を維持します。既存バージョンを明示的にバックグラウンドでコンパイル・保存・コールド再オープンして新バージョンとして納品するには、`execute_native_engineering` に以下を渡します。

```json
{
  "plan": {
    "schema_version": 1,
    "mode": "background",
    "commands": [
      {"operation": "compile"},
      {"operation": "save"},
      {"operation": "reopen"}
    ]
  }
}
```

継続可視セッションでは `plan.mode="live"`、`plan.schema_version=1`、`plan.commands` を使い、`plan.session_action`（`start` / `continue` / `end` / `rebind`）と `plan.session_id` でライフサイクルを管理します。間隔・リビジョン制御は `plan.controls` に指定し、状態確認には `get_native_engineering_session` を使用します。詳細は[バックグラウンド処理と可視セッションの手順](skills/gxworks-mcp-router/references/workflows.md#gxw-后台编译与持续可见编辑)を参照してください。

<a name="gxworks3"></a>

## GX Works3 · `.gx3`

GX Works3 は専用の MCP ファイル処理を使います。`local` モードの 68 ツールのうち 11 が GX Works3 専用です。Web の通常のプロジェクト作成には GX Works2 を使います。オフラインの確認は 7z 形式の `.gx3` にも対応します。ネイティブ操作には Windows とローカルの GX Works3 が必要です。Windows リリースには `PlcAi.GxWorks3Adapter.exe` が同梱されています。ソース版では[アダプターのビルドスクリプト](tools/build_gxworks3_adapter.ps1)を使うか、`GXWORKS3_ADAPTER_EXE` でアダプターを指定します。

**CPU の対応範囲。** GX Works3 `1.128.0.1` では、**プログラム可能な非安全系 CPU 21 機種**で作成、コンパイル、コールド再オープン、Simulator3 に対応します。iQ-F は FX5S、FX5U、FX5UC、FX5UJ の 4 機種です。FX5UC は作成メニュー、保存後、オンラインのいずれも FX5U として扱われます。iQ-R は標準型 8 機種、Ethernet 内蔵型 5 機種、プロセス型 4 機種の計 17 機種です。[対応機種一覧と手順](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

1. **確認と静的検査。** `inspect_gx3_project(include_declarations=true)` と `read_gx3_source` でプログラム、ラベル、構造体フィールドを読み、`trace_gx3_device` でデバイスの使用箇所を確認します。`lint_gx3_project` の産業制御向け 6 ルールは、分岐間のインターロックの非対称、起動時にしか働かないモードインターロック、ガードのないリセット、同一スキャン内の連鎖的な状態遷移、ワードペアの重複、未使用 I/O を検査します。書き込み競合とスキャン順序の問題も報告します。
2. **LD の検証と作成。** `validate_gx3_ladder` は CPU ごとに事前検証し、`write_path` を返します。基本ラングはオフラインで生成します。全命令向けの作成経路では GX Works3 の PLCopen XML `bodyMLD` を使い、浮動小数点・文字列比較、割込みポインタ、分岐ごとの条件、Inline ST の新規作成、宣言済み FB インスタンスやユーザー定義 Function の呼び出し（`fb_call`、`fun_call`）などを扱います。利用可能な命令とオペランドは CPU とプロジェクト設定に従います。
3. **プログラムと宣言の編集。** `local` モードの `create_gx3_project(initial_rungs=...)` でラングを作成します。`edit_gx3_project` では LD ラングの置換・追加、ST と既存 Inline ST の編集、構造体、グローバル・ローカルラベル、ST Program、FB、Function の作成ができます。ラングコメントは LD の行ステートメントとして、デバイスコメントは専用テーブルに保存します。新規 FB/FUN はコンパイル前にスキャンプログラムから呼び出します。
4. **移行とコンパイル。** `validate_gx3_st` は ST と Inline ST を検証します。`source_plc_model` を指定すると FX3 → FX5、Q/L → iQ-R の移行診断も取得できます。`local` の `compile_gx3_project` は隔離コピーをコンパイルし、既定でプログラムチェックを実行してコールド再オープンします。`save_output_path` に新しい `.gx3` の絶対パスを指定して保存します。`export_xml=true` でプロジェクト XML も出力できます。

**対応範囲の制限。** SFCPU と PSFCPU の 8 機種は保護された空のプロジェクトを作成できます。以降の編集、コンパイル、検証は GX Works3 の GUI で行います。リモートヘッド RJ72GF15-T2 の標準、SR、LR の 3 機種はパラメータ専用です。CPU・ユニットパラメータは読み取り専用です。ヘッドレスでの SFC 生成と汎用 FBD グラフ生成は未対応です。FBD は部分的な接続を読み取れます。空の FBD/LD プロジェクトはローカルの CPU メニューに従って作成します。

![GXW の版レビューと任意のローカルコンパイル、GX3 の内容確認、編集、コンパイル、Simulator3 のシナリオ](resources/assets/feature-workflow-ja.png)

<a name="diagnostics"></a>

## 診断とシミュレーション

| 用途 | 内容 |
| --- | --- |
| GX Works2 スナップショットと CSV | `list_gxworks2_sessions` で開いているウィンドウを検出し、`read_gxworks2_snapshot` で読み取り専用コピーを取得。`inspect_gxworks2_csv_files` は指定 CPU で出力 CSV を読み取ります。いずれも Agent プロジェクト未選択のまま `source_ref` を取得可能です。 |
| GX Works2 ネイティブソース診断 | `read_native_device_assignments` でコンパイラー割付アドレスを取得、`compare_native_compiled_code` で保存済みコードと再コンパイル結果を比較、`locate_native_code_steps` でステップ位置をソース候補へ対応付けます（特定不能箇所は `unresolved`）。 |
| Ladder バージョンテスト | 設定済みシミュレーションバックエンド上で、バージョン紐づくテスト計画・刺激・アサーションを実行します。 |
| Simulator2 ライブ波形 | `connect_simulator` と `start_simulator_trace` で起動中ターゲットから型付き信号を読み取り専用でサンプリングし、同梱タイムラインで表示します（シナリオ入力は計画用途で、サンプリング自体は読み取り専用）。 |
| Simulator3 起動時の読み取り専用サンプリング | `read_gx3_simulator_devices` で全 21 機種のコンパイル済み隔離コピーを起動時にサンプリングします。1 回に重複しない 1～64 アドレスを読み取り、D は符号なし 16 ビットワード、M/Y/SM はビットです。`simulation.stopped` と `native_diagnostic` を確認します。 |
| Simulator3 多段入力シナリオ | `local` で `run_gx3_simulator_scenario` を使い、全 21 機種の隔離コピーに 1～32 ステップの入力、待機、読み取り、期待値の比較を実行します。`coverage` はプログラムの X 入力に与えた刺激と Y 出力の観測範囲を報告します。 |
| Web 実機監視 | FX3U と FX5U を MX Component と設定済みの論理局経由で読み取り専用監視できます。操作者の承認はプロジェクトの版、アドレス範囲、有効期限に紐づきます。 |

シナリオの書き込み先はローカルの Simulator3 に限られます。書き込みのたびに、ワーカー自身が開始して所有するセッションであること、GX Works3 がシミュレーションの稼働を報告していること、通信先が対象 CPU と一致するオンラインのシミュレーターであることを確認します。コンパイルとシミュレーションは、結果に記載された範囲でソフトウェアの動作を検証します。実機 I/O、ハードウェアのタイミング、パルス波形は別途検証が必要です。

![GX Works2 と GX Works3 の主な MCP ツール。プロジェクト編集、コンパイル、診断、シミュレーターのサンプリングを一覧表示](resources/assets/feature-functions-ja.png)

## ソースからの実行とリソース配置

開発には Python **3.13**（CI は **3.13.14**）、Web フロントエンドには Node.js **22.14+** と npm を使用します。Windows ランチャーや x86 ネイティブアダプターのビルドには `%WINDIR%\Microsoft.NET\Framework\v4.0.30319\csc.exe` の **.NET Framework 4.0 C# コンパイラー**が必要です。詳細は[コントリビューションガイド](CONTRIBUTING.md#development-environment)と[依存環境](requirements/README.md)を参照してください。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_web_source.ps1
.\GXWorks-Agent-Launcher.exe
```

ソースから MCP のみを実行する場合は、`.venv-mcp` に [requirements/mcp.txt](requirements/mcp.txt) を導入して直接起動できます（Node.js 不要）：

```powershell
py -3.13 -m venv .venv-mcp
.\.venv-mcp\Scripts\python.exe -m pip install -r requirements/mcp.txt
.\.venv-mcp\Scripts\python.exe .\scripts\mcp_entry.py --mode local
```

- 公開ソースと実行パッケージには基本命令仕様とネイティブプロジェクトのテンプレートが含まれます。公式マニュアルの検索とページ参照には、下記の内蔵カタログを使います。[ソース公開方針](publication/README.md)
- Full パッケージのビルドでは、`--dsh-source` または `GXWORKS_DSH_SOURCE` で DeepSeek Harness ランタイムを指定します。[リリースビルダー](scripts/build_release.py)

<a name="rag"></a>

## 参考資料とライセンス

`dl.mitsubishielectric.com` の PDF への直接リンクを含む**三菱電機公式マニュアル 89 冊分のカタログメタデータ**を内蔵しています。メーカーの PDF 原本とオフラインの本文索引は含まれません。`search_plc_manual` はメタデータに対する BM25、中国語・英語の用語対応、世代間の用語対応を使って節と PDF ページ番号を返します。`read_official_manual_pages` は同梱の `pypdfium2` を使い、公式 PDF を必要に応じて取得してローカルにキャッシュし、指定ページから本文を抽出、または PNG を生成します。キャッシュ済み PDF のページはオフラインで参照できます。[公式マニュアルの参照手順](skills/gxworks-mcp-router/SKILL.md#官方手册定位与生成上下文) · [MCP ツールカタログ](skills/gxworks-mcp-router/references/tool-catalog.md)

![内蔵カタログから公式 PDF のローカルキャッシュへ進み、指定ページを参照する手順](resources/assets/feature-rag-ja.png)

仕様書ベースで生成する場合は、`get_project_spec` を確認のうえ `draft_revision` を `expected_revision` として `changes` と共に `update_project_spec` へ送信し、更新差分をユーザーに提示して明示承認を得た後、最新の `expected_revision` と `user_confirmed=true` で `confirm_project_spec` を呼び出します。詳細は[仕様確定の手順](skills/gxworks-mcp-router/references/workflows.md#规格文档)を参照してください。

実機への試運転前に、生成ロジックを実際の CPU、配線、運転モード、機械動作範囲と照合し、対応する GX エディターで検証したうえでメーカー製ソフトウェアから書き込んでください。非常停止、安全インターロック、オーバートラベル保護は独立したハードウェア安全回路または安全システムで実装してください。

オリジナルの作者は [Arienax](https://github.com/Arienax) です。コントリビューターが権利を持つソースコードには [AGPL-3.0](LICENSE) が適用されます。[ライセンス範囲](LICENSE-SCOPE.md)、[第三者の権利表記](THIRD_PARTY_NOTICES.md)、[NOTICE](NOTICE) も参照してください。[コントリビューション](CONTRIBUTING.md) · [Issue](https://github.com/Arienax/gxworks-agent/issues)
