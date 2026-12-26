![GXWorks Agent](resources/assets/banner-ja.png)

# GXWorks Agent

[English](README.md) · [简体中文](README.zh-CN.md) · **日本語**

GXWorks Agent は三菱電機 PLC 向けのエンジニアリングツールチェーンです。MCP 経由で任意のモデルを接続できるほか、GX Works2 プロジェクトには内蔵の Web ワークベンチも利用できます。CPU 別の技術知識、決定論的な意味検証、バージョン管理された成果物、GX Works2 / GX Works3 のオフラインおよびネイティブ操作を統合しています。

[クイックスタート](#quick-start) · [対応機能](#capabilities) · [GX Works2](#gxworks2) · [GX Works3](#gxworks3) · [診断とシミュレーション](#diagnostics)

<a name="quick-start"></a>

## クイックスタート

[リリースページ](https://github.com/Arienax/gxworks-agent/releases/latest)から MCP の ZIP をダウンロードし、Windows 10/11 x64 上で展開してください。配布ファイルはリリースごとに異なります。Full 版がない場合は、Web ワークベンチを[ソースから起動](#source-setup)できます。どちらのビルドも Python を同梱し、システムへの Node.js のインストールは不要です。

| パッケージ | 主な用途 | 起動コマンド |
| --- | --- | --- |
| `GXWorks-Agent-MCP-windows-x64.zip` | Codex、Claude Desktop、DeepSeek Harness などの MCP クライアント接続 | `gxworks-agent-mcp.exe --mode local` |
| `GXWorks-Agent-Full-windows-x64.zip` | Full 版（配布時のみ） — 実行時リソースを共有して Web ワークベンチと MCP を併用 | `GXWorks-Agent-Launcher.exe` / `gxworks-agent-mcp.exe` |

<a name="mcp"></a>

### MCP

クライアントに stdio サーバーを登録し、コマンドに `gxworks-agent-mcp.exe` のフルパス、引数に `--mode local` を指定します。以下の PowerShell コマンドは順に起動、実行環境チェック、Codex への自動登録を行います。

```powershell
.\gxworks-agent-mcp.exe --mode local
.\gxworks-agent-mcp.exe --mode local --check
.\gxworks-agent-mcp.exe --install-codex
```

既定では短い初期説明と個別のツール名を使います。毎回すべてのツール定義をモデルに送るクライアントでは、`--tool-mode compact` で必要な定義を検索し、読み取りと変更を分けて呼び出せます。すでに遅延読み込みに対応する場合は既定のまま使えます。[モードの選び方と測定結果](docs/mcp-discovery.md)（中国語）

| モード | 動作 |
| --- | --- |
| `local` | 既定モード。独立した書き込み可能なワークスペースを使用します（保存先指定は `--mode local --workspace PATH`）。 |
| `service` | 起動中の Web ワークベンチに接続し、プロジェクトと承認フローを共有します。 |
| `standalone` | `--workspace PATH --project PROJECT_ID` で保存済みスナップショットを読み取り専用で開きます（`--workspace` 単独指定でも互換モードとして選択されます）。 |

短縮オプションはそれぞれ `--local`、`--service`、`--standalone` です。`local` モードでは `list_projects` と `select_project(project_id=...)` で既存プロジェクトを選択するか、`create_project` で対象 CPU と言語を指定して新規作成します（GX Works2 の既定は Ladder）。DeepSeek Harness では [dsh-gxworks プラグイン](https://github.com/Arienax/dsh-gxworks)を併用できます。

DeepSeek Harness では [dsh-gxworks npm パッケージ](https://www.npmjs.com/package/dsh-gxworks)を利用できます。Windows x64 用 MCP ランタイムと GX Works3 アダプターを同梱しています。初回展開時に旧版ランタイムの削除を試みます。使用中のディレクトリは残る場合があります。

<a name="web"></a>

### Web ワークベンチ

Full パッケージの `GXWorks-Agent-Launcher.exe` を起動してポートを選択します。Direct 生成や Design レビューを使う場合は **設定 → モデル → モデル API** でモデルを登録してください。プロジェクトの閲覧、差分確認、成果物のエクスポートはモデル呼び出しなしで動作します。

Full パッケージには `dsh-runtime/` が同梱されており、Web 上での Ladder Design、単一プラン分析、Direct 生成および後続編集に利用されます。Web に保存したモデル設定をそのまま使用し、DSH Desktop、別個の DSH アカウント、システム Node.js は不要です。ST、FBD、SFC はそれぞれのモデル経路を使用します。ソース環境での準備は[コントリビューションガイド](CONTRIBUTING.md#development-environment)を参照してください。

![Web ワークベンチの画面。プロジェクト一覧、新規タスク、FX3U のラダー図、デバイスコメントを表示](resources/assets/web-workbench-ja.png)

<a name="capabilities"></a>

## 対応機能

![GX Works2 と GX Works3 の構成、Simulator2 の回帰テストと監視、Simulator3 のシナリオテスト](resources/assets/feature-architecture-ja.png)

| プラットフォームと CPU | オフライン読み書きと検証 | ネイティブ操作 | シミュレーション・監視 |
| --- | --- | --- | --- |
| GX Works2 `.gxw` · プログラマブル FX / Q / L | Ladder、ST、FBD、SFC のオフライン解析・編集・検証 | Windows の画面操作で CSV 交換とコンパイルが可能。ソース編集と検証はオフラインでも実行可能。 | Simulator2 で Ladder の版ごとに回帰テストを実行。段階的な入力、期待値の照合、波形の再生、デバイスのリアルタイム監視に対応 |
| GX Works3 `.gx3` · プログラム可能な非安全系 iQ-F / iQ-R CPU 21 機種 | LD ラングの基本生成、LD・ST・Inline ST の読み取りと編集、FBD/LD フリーキャンバスの読み取りと[機種別の編集](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入)、静的検証 | PLCopen XML による拡張 LD、ST、構造体、ラベル、POU の編集。コンパイル、保存、コールド再オープン | 全 21 機種でローカル Simulator3 の起動時サンプリングと、I/O カバレッジ付きの多段入力シナリオ |

<a name="gxworks2"></a>

## GX Works2 · `.gxw`

MCP の `local` と `service` では、候補の保存、プロジェクトの編集、ネイティブ操作に `request_key` を指定できます。再接続後に元のプロジェクトを選び、同じキーで `get_operation_status` を呼び出すと、提案、実行ジョブ、保存した版を確認できます。[GX2 と GX3 の処理結果の確認方法](docs/engineering-requests.md)（中国語）

`engineering_delivery` で保存、コンパイル、コールド再オープン、動作検証の結果を個別に確認できます。GX2 では保存した版に対応する Simulator2 の実行記録を選択できます。GX3 ではコンパイル後の出力に対して Simulator3 の各シナリオを実行し、修正後に同じ条件で再検証できます。[判定と再検証の例](docs/engineering-delivery.md)（中国語）

<a name="offline-gxw"></a>

### 既存プロジェクトのオフライン処理

プロジェクト解析、ソース編集、コード生成、意味解析は GX Works2 未インストール環境でも動作します。 オフライン編集は未知のレコードを保持し、編集可能な範囲を返します。互換性のある Ladder と FBD テンプレートで新規プロジェクトを作成できます。

Web ワークベンチでは GXW のインポート手順が共通化され、異なる言語の POU の切り替えと差分確認ができます。

1. **インポート**：Web の会話欄に `.gxw` をドロップするか **GXW をインポート** を選びます。MCP `local` モードでは `inspect_gxw_project` で構成を確認してから `import_gxw_project` で取り込みます（通常の Program が複数ある場合は `program` を明示）。
2. **複数 POU の切り替え編集**：同一プロジェクト内で Ladder/FBD Program、ST FB、ST FUNCTION を切り替えて編集できます。MCP では `read_gxw_source` で編集モデルを読み取り、`edit_gxw_project` に `version_id` を指定してソース・宣言・コメントをまとめて更新します。
3. **差分確認と保存**：ソースごとに差分を確認して新バージョンを保存します（`save_policy="draft"` は診断を残して継続、`checked` は新規エラーをブロック）。保存後は `program.gxw` をダウンロードして作業を続けられます。

<a name="ladder"></a>
<a name="st"></a>
<a name="fbd"></a>

| 言語 | 主な GXW 編集機能 |
| --- | --- |
| Ladder | 命令、ネットワーク、オペランド、ラベル、コメントを編集。ネットワークごとの未解析箇所とインスタンスごとの FB 端子割り付けを確認。ラベルを使うシンプルプロジェクトでは `edit_gxw_project` でラダー FB を作成し、複数インスタンスの BOOL 端子を接続可能 |
| ST | Program、FB、FUNCTION の本文と宣言の編集、インターフェース変更時の呼び出し元チェック |
| FBD | ネットワーク、オブジェクト、配線、FB インスタンスを編集。`create_fbd_candidate` で宣言と本体を含む ST FB をオフライン作成（`create_st_fb`）。保存済みプロジェクトには空の FBD FB を登録可能（`create_fb`） |
| SFC | 対応するチャート、ステップ、移行条件、アクション、子ソース、プロジェクト登録の編集 |

![GX Works2 の GXW 編集例。ラダー図、ST ソース、FBD ネットワーク、SFC チャートを表示](resources/assets/feature-languages-ja.png)

新規 Ladder や FBD は対応テンプレートから作成できます。新規 ST や SFC は GX Works2 で作成して保存した GXW を取り込むか、生成したソースを使用します。[4 言語ワークフロー](skills/gxworks-mcp-router/references/workflows.md#四语言生成与已有源码修改)

<a name="native-session"></a>

### GX Works2 とのローカル連携

オフライン編集、生成、検証には GX Works2 のインストールが不要です。ライセンス済みの GX Works2 では、Windows の画面を通じた CSV 交換と CompileInspector によるコンパイルが可能です。廃止したバックグラウンド COM とプロセスメモリ操作は CAPABILITY_UNSUPPORTED を返します。

互換性レポートはインストール、署名、COM 登録、利用可能なプロバイダーを示します。同名の MCP ツールも使用できます。

```powershell
.\gxworks-agent-mcp.exe inspect_native_environment
.\gxworks-agent-mcp.exe configure_native_environment --installation 'D:\GXWorks2'
```

[ネイティブ機能](docs/NATIVE-CAPABILITIES.md) · [インターフェースの来歴](docs/INTERFACE-PROVENANCE.md) · [相互運用の原則](docs/INTEROPERABILITY.md)

<a name="gxworks3"></a>

## GX Works3 · `.gx3`

GX Works3 のプロジェクトファイルと Simulator3 は専用の MCP ツールで扱います。Web の通常のプロジェクト作成には GX Works2 を使います。オフラインの確認は 7z 形式の `.gx3` にも対応します。ネイティブ操作には Windows とローカルの GX Works3 が必要です。Windows リリースには `PlcAi.GxWorks3Adapter.exe` が同梱されています。ソース版では[アダプターのビルドスクリプト](tools/build_gxworks3_adapter.ps1)を使うか、`GXWORKS3_ADAPTER_EXE` でアダプターを指定します。

GX Works3 COM はローカルに登録された TypeLib を使用します。第三者による統合の許諾は未確認です。詳細は [GX Works3 インターフェースの来歴](docs/INTERFACE-PROVENANCE.md#gx-works3-registered-typelib)を参照してください。

**CPU の対応範囲。** GX Works3 用ツールは、**プログラム可能な非安全系 CPU 21 機種**で LD・ST の作成、コンパイル、保存、コールド再オープン、Simulator3 によるシミュレーションに対応します。iQ-F は FX5S、FX5U、FX5UC、FX5UJ の 4 機種です。FX5UC は作成メニュー、保存後、オンラインのいずれも FX5U として扱われます。iQ-R は標準型 8 機種、Ethernet 内蔵型 5 機種、プロセス型 4 機種の計 17 機種です。[対応機種一覧と手順](skills/gxworks-mcp-router/references/workflows.md#gx-works3-编写与交付)

**バージョン別の検証結果。** 未検証の GX Works3 バージョンでも、LD と宣言のインポート、FBD/LD の作成、ST のライブ編集を試せます。`GXW3.exe` のファイルバージョン `1.128.0.1` で、上記 21 機種すべての動作を GX Works3 上で確認しました。`1.130.0.1` でも FX5U と R04CPU で LD のコンパイル、コールド再オープン、Simulator3 によるシミュレーションを確認しました。[インポートと検証の詳細](docs/NATIVE-CAPABILITIES.md#gx-works3-ladder-and-declaration-imports)

1. **確認と静的検査。** `inspect_gx3_project(include_declarations=true)` と `read_gx3_source` でプログラム、ラベル、構造体フィールドを読み、`trace_gx3_device` でデバイスの使用箇所を確認します。`lint_gx3_project` の産業制御向け 6 ルールは、分岐間のインターロックの非対称、起動時にしか働かないモードインターロック、ガードのないリセット、同一スキャン内の連鎖的な状態遷移、ワードペアの重複、未使用 I/O を検査します。書き込み競合とスキャン順序の問題も報告します。
2. **LD の検証と作成。** `validate_gx3_ladder` は CPU ごとに事前検証し、`write_path` を返します。基本ラングはオフラインで生成します。全命令向けの作成経路では GX Works3 の PLCopen XML `bodyMLD` を使い、浮動小数点・文字列比較、割込みポインタ、分岐ごとの条件、Inline ST の新規作成、宣言済み FB インスタンスやユーザー定義 Function の呼び出し（`fb_call`、`fun_call`）などを扱います。利用可能な命令とオペランドは CPU とプロジェクト設定に従います。
3. **プログラムと宣言の編集。** `local` モードの `create_gx3_project(initial_rungs=...)` でラングを作成します。`edit_gx3_project` では LD ラングの置換・追加、ST と既存 Inline ST の編集、構造体、グローバル・ローカルラベル、ST Program、FB、Function の作成ができます。ラングコメントは LD の行ステートメントとして、デバイスコメントは専用テーブルに保存します。新規 FB/FUN はコンパイル前にスキャンプログラムから呼び出します。
4. **移行とコンパイル。** `validate_gx3_st` は ST と Inline ST を検証します。`source_plc_model` を指定すると FX3 → FX5、Q/L → iQ-R の移行診断も取得できます。`local` の `compile_gx3_project` は隔離コピーをコンパイルし、既定でプログラムチェックを実行してコールド再オープンします。`save_output_path` に新しい `.gx3` の絶対パスを指定して保存します。`export_xml=true` でプロジェクト XML も出力できます。

   保存時に `request_key` を指定すると、入力のコピーと結果がローカルに保存されます。再接続後は同じキーで `get_gx3_compile_status` を呼び出してください。[コンパイル結果の確認方法](docs/gx3-compile-requests.md)（中国語）

5. **FBD/LD フリーキャンバスの作成。** `author_gx3_fbd` は CPU 機種に応じてブロックカタログを選択します。検証済みの標準ライブラリのブロック名は FX5U と R04CPU が各 45 種類、FX5UJ と R04ENCPU が各 6 種類です。残りの 17 機種では、このツールは書き込みを拒否します。保存済みのプロジェクトは引き続きオフラインで読み取れます。

**対応範囲の制限。** SFCPU と PSFCPU の 8 機種は保護された空のプロジェクトを作成できます。以降の編集、コンパイル、検証は GX Works3 の GUI で行います。リモートヘッド RJ72GF15-T2 の標準、SR、LR の 3 機種はパラメータ専用です。CPU・ユニットパラメータは読み取り専用です。ヘッドレスでの SFC 生成は未対応です。FBD/LD フリーキャンバスで利用できる公式ブロックとデータ型は [CPU 別の検証結果](docs/gx3-fbd-canvas.md#21-款非安全-cpu-的自由画布准入)を参照してください。空の FBD/LD プロジェクトはローカルの CPU メニューに従って作成します。

![GXW の版レビューと Simulator2 のテスト、GX3 のコンパイルと Simulator3 のシナリオテスト](resources/assets/feature-workflow-ja.png)

## 電子カムの診断と調整

[RD77GF4 の GX3 には `create_gx3_cam_project`、QD77MS2/4/16 の PCW には `create_pcw_project`](docs/pcw-creation.md) を使います。カム未登録のテンプレートから複数のカムを作成したり、既存のプロジェクトのコピーに空き番号で追加したりできます。パルス座標、形式 101 の CSV、基準点からの制約付きサンプリングに対応し、軸パラメータも同時に設定できます。

[Simple Motion の設定](docs/motion-project.md)は新規作成時の `motion` と既存ファイルの編集で共通です。`inspect_motion_project` で内容を確認し、`configure_motion_project` で同一機種のドライブ設定の取り込み、マーク検出、位置決めデータ、ブロック始動、同期制御の設定を行い、別ファイルに保存できます。

`diagnose_cam_curve` で形式 101 の座標 CSV、QD77MS の PCW、RD77GF4 を含む GX3 を読み取れます。`adjust_cam_curve` は同じ形式の新しいファイルに出力します。点数を指定する場合は `point_count`、同期区間と基準点を保ちながら候補の中から最小点数を求める場合は `sampling.strategy="constrained"` を使います。

`output_policy="preview"` ではファイルを作成せずに結果を確認できます。制限値を指定すると、既定では検査に合格した場合に出力します。[追従切断の計算例と MCP の呼び出し方](docs/flying-shear-sampling.md)（中国語）

<a name="diagnostics"></a>

## 診断とシミュレーション

| 用途 | 内容 |
| --- | --- |
| GX Works2 スナップショットと CSV | `list_gxworks2_sessions` で開いているウィンドウを検出し、`read_gxworks2_snapshot` で読み取り専用コピーを取得。`inspect_gxworks2_csv_files` は指定 CPU で出力 CSV を読み取ります。いずれも Agent プロジェクト未選択のまま `source_ref` を取得可能です。 |
| 開いているエディターの編集 | `--mode local` で GX Works2 の ST と単純な LD、および GX Works3 の ST を扱えます。読み戻しで確認した変更はエディターに残り、保存は操作者が行います。[書き込み範囲と実測結果](docs/NATIVE-CAPABILITIES.md#active-window-editing) |
| GX Works2 ネイティブソース診断 | 画面で開いた GX Works2 プロジェクトのコンパイル結果は CompileInspector で確認できます。旧バックグラウンドのアドレス割付・コード比較・位置照会は CAPABILITY_UNSUPPORTED を返します。 |
| Simulator2 自動テスト | Web ワークベンチで現在有効な Ladder の版に対してテスト計画を作成または生成します。承認後、プログラムとコメントを取り込んで Simulator2 を起動し、許可されたデバイスに順に値を書き込み、応答を待って期待値と不変条件を検証します。結果と波形は版ごとに保存し、タイムラインで再生できます。 |
| Simulator2 のローカル MCP 書き込みとテスト | GX Works2 でシミュレーションを開始し、`connect_simulator` で `target_ref` を取得します。`--mode local` で `write_simulator_devices` による書き込みと読み戻し、または `run_simulator_scenario` による書き込み・待機・読み取り・期待値の照合を実行します。`steps` または `prepare_simulator_scenario` の計画を使えます。[実行例とゲートウェイ更新](simulator_gateway/README.md#local-mcp) |
| Simulator2 の計画作成と監視 | `prepare_simulator_scenario` は計画を作成します。`read_simulator_devices` は現在値を読み、`start_simulator_trace` は読み取り専用で監視します。テスト後も接続は維持されます。次のスキャンで値が上書きされる場合があります。 |
| Simulator3 起動時の読み取り専用サンプリング | `read_gx3_simulator_devices` で全 21 機種のコンパイル済み隔離コピーを起動時にサンプリングします。1 回に重複しない 1～64 アドレスを読み取り、D は符号なし 16 ビットワード、M/Y/SM はビットです。`simulation.stopped` と `native_diagnostic` を確認します。 |
| Simulator3 多段入力シナリオ | `local` で `run_gx3_simulator_scenario` を使い、全 21 機種の隔離コピーに 1～32 ステップの入力、待機、読み取り、期待値の比較を実行します。`coverage` はプログラムの X 入力に与えた刺激と Y 出力の観測範囲を報告します。 |
| Web 実機監視 | FX3U と FX5U を MX Component と設定済みの論理局経由で読み取り専用監視できます。操作者の承認はプロジェクトの版、アドレス範囲、有効期限に紐づきます。 |

Simulator2 のテストでは対象 CPU に応じて書き込み先のデバイスと値の範囲を検証します。`run_gx3_simulator_scenario` は Simulator3 への書き込みごとに、セッションの所有権、シミュレーションの稼働状態、接続先のシミュレーターの CPU 型式を確認します。テスト結果は実行したケースに対するものです。実機 I/O、ハードウェアのタイミング、パルス波形は別途検証が必要です。

![GX Works2 と GX Works3 の編集、処理結果の確認、シミュレーションの操作一覧](resources/assets/feature-functions-ja.png)

<a name="source-setup"></a>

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

MCP ツールの開発時は、クライアントのローカル起動引数に `--dev` を追加すると、[ホットリロード](docs/mcp-development.md)（中国語）が有効になります。直接モードとコンパクトモードのどちらでも、ソースの変更後に stdio 接続、選択中のプロジェクト、固定したバージョンを維持できます。

- 公開ソースと実行パッケージには基本命令仕様とネイティブプロジェクトのテンプレートが含まれます。公式マニュアルの検索とページ参照には、下記の内蔵カタログを使います。[ソース公開方針](publication/README.md)
- Full パッケージのビルドでは、`--dsh-source` または `GXWORKS_DSH_SOURCE` で DeepSeek Harness ランタイムを指定します。[リリースビルダー](scripts/build_release.py)

<a name="rag"></a>

## 参考資料とライセンス

`dl.mitsubishielectric.com` の PDF への直接リンクを含む**三菱電機公式マニュアル 89 冊分のカタログメタデータ**を内蔵しています。メーカーの PDF 原本とオフラインの本文索引は含まれません。`search_plc_manual` はメタデータに対する BM25、中国語・英語の用語対応、世代間の用語対応を使って節と PDF ページ番号を返します。`read_official_manual_pages` は同梱の `pypdfium2` を使い、公式 PDF を必要に応じて取得してローカルにキャッシュし、指定ページから本文を抽出、または PNG を生成します。キャッシュ済み PDF のページはオフラインで参照できます。[公式マニュアルの参照手順](skills/gxworks-mcp-router/SKILL.md#官方手册定位与生成上下文) · [MCP ツールカタログ](skills/gxworks-mcp-router/references/tool-catalog.md)

![内蔵カタログから公式 PDF のローカルキャッシュへ進み、指定ページを参照する手順](resources/assets/feature-rag-ja.png)

仕様書ベースで生成する場合は、`get_project_spec` を確認のうえ `draft_revision` を `expected_revision` として `changes` と共に `update_project_spec` へ送信し、更新差分をユーザーに提示して明示承認を得た後、最新の `expected_revision` と `user_confirmed=true` で `confirm_project_spec` を呼び出します。詳細は[仕様確定の手順](skills/gxworks-mcp-router/references/workflows.md#规格文档)を参照してください。

実機への試運転前に、生成ロジックを実際の CPU、配線、運転モード、機械動作範囲と照合し、対応する GX エディターで検証したうえでメーカー製ソフトウェアから書き込んでください。非常停止、安全インターロック、オーバートラベル保護は独立したハードウェア安全回路または安全システムで実装してください。

原作者は [Arienax](https://github.com/Arienax) です。[AGPL-3.0-only](LICENSE) に加え、明示された部分には[第 7 条に基づく追加条項](ADDITIONAL-TERMS.md)が適用されます。[適用範囲](LICENSE-SCOPE.md)、[第三者の権利表記](THIRD_PARTY_NOTICES.md)、[NOTICE](NOTICE) をご覧ください。[貢献ガイド](CONTRIBUTING.md) · [Issue](https://github.com/Arienax/gxworks-agent/issues)

---

## ☕ コーヒーで応援

GXWorks Agent が作業時間の短縮に役立ったら、コーヒー一杯分のご支援をいただけるとうれしいです。[Afdian（愛発電）](https://ifdian.net/a/arienax) から、または下のコードを WeChat で読み取って応援できます。

<img src="resources/assets/wechat-reward.jpg" width="320" alt="WeChat の支援用コード">

## 商用ライセンス

AGPL と適用される追加条項に従う商用利用に別途の許諾は不要です。別条件での再配布や OEM 組み込みをご希望の場合は Arienax（[Arienax1226@gmail.com](mailto:Arienax1226@gmail.com)）までお問い合わせください。
