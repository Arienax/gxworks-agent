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
| GX Works3 `.gx3` · iQ-F / iQ-R などの認識済み機種 | LD、ST、Inline ST、宣言、FBD の部分接続を読み取り、対応する LD/ST を編集し、ST の移行を検証 | ローカルの CPU・言語メニューに従って作成。FX5U/R04CPU で一連の工程を実測し、L04HCPU/R16NCCPU で Ladder の作成を確認。 | コンパイル済み FX5U/R04CPU プロジェクトを Simulator3 で読み取り専用サンプリング |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

<a name="offline-gxw"></a>

### 既存プロジェクトのオフライン処理

プロジェクト解析、ソース編集、コード生成、意味解析は GX Works2 未インストール環境でも動作します。オフライン編集では未知のレコードを保持し、ソースごとの編集可能範囲を返します。新規ネイティブ `.gxw` の作成には互換性のあるローカルインストールが必要です。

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

GX Works3 には専用の MCP ファイル処理があります。Web の通常のプロジェクト作成は引き続き GX Works2 用です。オフラインでの確認と検証にメーカー製ソフトウェアは不要です。ソース版の MCP 専用環境で 7z 形式の `.gx3` を読み取る場合は、[requirements/web.txt](requirements/web.txt) に記載の `py7zr` をインストールしてください。ローカルでのネイティブ操作には Windows、GX Works3、`PlcAi.GxWorks3Adapter.exe` が必要です。現在のリリースパッケージには同アダプターが未同梱です。[build_gxworks3_adapter.ps1](tools/build_gxworks3_adapter.ps1) でビルドするか、`GXWORKS3_ADAPTER_EXE` で既存の互換アダプターを指定します。

**CPU の対応範囲。** 新規作成時にローカルの GX Works3 から CPU カタログを取得してキャッシュし、選択した CPU で利用できる言語を照会します。Core の検証は iQ-F の FX5U、FX5UC、FX5UJ、FX5S や、iQ-R の R04CPU などを対象にします。GX Works3 `1.128.0.1` での一連の実測は FX5U と R04CPU が主な対象で、新規作成、コンパイル、保存、コールド再オープンを確認しています。L04HCPU と R16NCCPU では Ladder のネイティブ新規作成を確認しました。Simulator3 のサンプリングは FX5U と R04CPU が対象です。

1. **確認と lint。** `inspect_gx3_project` に `path` または `data_base64` を渡します。`include_declarations=true` でラベル表と構造体のフィールドを読み取れます。`read_gx3_source` に `gx3_ref` と、一覧の `source_id` を `source` として渡します。`trace_gx3_device` と `lint_gx3_project` でデバイス書き込み、二重コイル、書き込み競合、スキャン順序による遅延を確認できます。FBD は部分的な接続を読み取れます。汎用 FBD 図の編集とヘッドレスでの SFC 新規作成は未対応です。
2. **検証と移行。** `validate_gx3_st` は ST と Inline ST を検証します。`source_plc_model` を指定すると、マニュアルに基づく **FX3 → FX5** と **Q/L → iQ-R** の ST 移行診断と修正案を取得できます。`validate_gx3_ladder` は FX5U と R04CPU の構造化ラングを検証します。
3. **`local` モードでの LD、ST、コメント編集。** `create_gx3_project(initial_rungs=...)` でラングを新規作成し、`edit_gx3_project` の `ld_rungs` で `replace` または `append` を指定して置換・追加できます。入れ子の直列・並列接点、比較、並列出力、応用命令、`OUT_T`、`OUT_C`、ラングコメントに対応します。条件が空の場合は `SM400` を使います。対応する ST、既存 Inline ST の本文、オペランドを編集でき、`device_comments` でデバイスコメントを追加・更新できます。削除時は `null` を指定します。
4. **宣言と ST POU の作成。** FX5U と R04CPU では GX Works3 `1.128.0.1` の `edit_gx3_project` でユーザー定義構造体（`structs`）、デバイス割付付きグローバルラベル（`global_labels`）、既存 ST Program の `VAR` ローカルラベル（`local_labels`）を編集し、ST Program、FB、Function（`new_pous`）を新規作成できます。新規 FB では `VAR_INPUT`、`VAR_OUTPUT`、`VAR_IN_OUT` を宣言できます。新規 Function は `VAR_INPUT` に対応し、`return_type` に対応する基本型を指定します。
5. **`local` モードでのコンパイルと納品。** `compile_gx3_project` で隔離コピーをコンパイルし、既定でプログラムをチェックしてコールド再オープンします。`save_output_path` に新しい `.gx3` の絶対パスを指定して出力し、`gx3_ref` で保存した結果を読み戻します。`export_xml=true` でコンパイル時とコールド再オープン時にプロジェクト XML を出力し、各段階の結果とバイト数を返します。納品ファイルはコンパイル済みの `.gx3` です。[GX Works3 の手順](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

![GXW と GX3 のワークフロー。GXW の版レビューと任意のローカルコンパイル、GX3 の内容確認、検証、編集、コンパイル、結果確認を表示](resources/assets/feature-workflow-ja.png)

<a name="diagnostics"></a>

## 診断とシミュレーション

| 用途 | 内容 |
| --- | --- |
| GX Works2 スナップショットと CSV | `list_gxworks2_sessions` で開いているウィンドウを検出し、`read_gxworks2_snapshot` で読み取り専用コピーを取得。`inspect_gxworks2_csv_files` は指定 CPU で出力 CSV を読み取ります。いずれも Agent プロジェクト未選択のまま `source_ref` を取得可能です。 |
| GX Works2 ネイティブソース診断 | `read_native_device_assignments` でコンパイラー割付アドレスを取得、`compare_native_compiled_code` で保存済みコードと再コンパイル結果を比較、`locate_native_code_steps` でステップ位置をソース候補へ対応付けます（特定不能箇所は `unresolved`）。 |
| Ladder バージョンテスト | 設定済みシミュレーションバックエンド上で、バージョン紐づくテスト計画・刺激・アサーションを実行します。 |
| Simulator2 ライブ波形 | `connect_simulator` と `start_simulator_trace` で起動中ターゲットから型付き信号を読み取り専用でサンプリングし、同梱タイムラインで表示します（シナリオ入力は計画用途で、サンプリング自体は読み取り専用）。 |
| Simulator3 隔離サンプリング | `read_gx3_simulator_devices` でコンパイル済み FX5U/R04CPU 隔離コピーをサンプリングします（1 回 1～64 アドレス、D は符号なし 16 ビットワード、M/Y/SM はビット。完了後に `simulation.stopped` を確認）。 |
| Web 実機監視 | FX3U と FX5U を MX Component と設定済みの論理局経由で読み取り専用監視できます。操作者の承認はプロジェクトの版、アドレス範囲、有効期限に紐づきます。 |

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

- **公開ソースリポジトリ**：ルートの `knowledge/`、`resources/knowledge/` および非公開マニュアル資料は含まれません。配布可能なテンプレートは `src/gxw/templates/` に収録されており、FX3U 参照プロジェクトや CPU 別の Ladder/FBD アーカイブを含みます。[ソース公開方針](publication/README.md)
- **実行リリースパッケージ**：レビュー済みの実行時知識と独自事例（`knowledge/`）、命令リソース（`resources/instructions/mitsubishi/`）、テンプレート（`gxw/templates/`）を同梱し、メーカー PDF や未加工マニュアル索引は除外しています。[配布リソースの準備](docs/guides/runtime-owner-store-production.md#packaging-boundary)
- **ソース版での同梱知識利用**：パッケージ内の `knowledge/` をソースの `resources/knowledge/` に、`resources/instructions/mitsubishi/` を同名ディレクトリにコピーします。Full パッケージをビルドする際は `--resource-root` で実行時リソースを、`--dsh-source` または `GXWORKS_DSH_SOURCE` で DSH ランタイムを指定してください。[リリースビルダー](scripts/build_release.py)

<a name="rag"></a>

## 参考資料とライセンス

Core は CPU 別の命令知識、エンジニアリング事例、決定論的な検証ルールを利用します。設計詳細、対応ワークフロー、ツール引数は[知識の構成と配布ガイド](docs/guides/runtime-owner-store-production.md)および [MCP ツールカタログ](skills/gxworks-mcp-router/references/tool-catalog.md)を参照してください。

![GX Works2 の GXW 向け知識検索と生成の流れ。CPU 別の検索、プログラム生成、Core による検証を表示](resources/assets/feature-rag-ja.png)

仕様書ベースで生成する場合は、`get_project_spec` を確認のうえ `draft_revision` を `expected_revision` として `changes` と共に `update_project_spec` へ送信し、更新差分をユーザーに提示して明示承認を得た後、最新の `expected_revision` と `user_confirmed=true` で `confirm_project_spec` を呼び出します。詳細は[仕様確定の手順](skills/gxworks-mcp-router/references/workflows.md#规格文档)を参照してください。

実機への試運転前に、生成ロジックを実際の CPU、配線、運転モード、機械動作範囲と照合し、対応する GX エディターで検証したうえでメーカー製ソフトウェアから書き込んでください。非常停止、安全インターロック、オーバートラベル保護は独立したハードウェア安全回路または安全システムで実装してください。

オリジナルの作者は [Arienax](https://github.com/Arienax) です。コントリビューターが権利を持つソースコードには [AGPL-3.0](LICENSE) が適用されます。[ライセンス範囲](LICENSE-SCOPE.md)、[第三者の権利表記](THIRD_PARTY_NOTICES.md)、[NOTICE](NOTICE) も参照してください。[コントリビューション](CONTRIBUTING.md) · [Issue](https://github.com/Arienax/gxworks-agent/issues)
