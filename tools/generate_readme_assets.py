# Copyright 2026 Arienax
# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Generate the README banner and feature figures as PNG files.

The figures use a flat engineering-software style (light panels, thin borders,
square corners) and are drawn as SVG in three languages (zh-CN, en, ja), then
rasterised with a headless Chromium-based browser (Microsoft Edge or Chrome).
The banner embeds the entire localized Web workbench capture, including the
ladder, toolbar and comments from the same saved project.

    python tools/capture_readme_ui_shots.py [--gxw PROJECT.gxw]
    python tools/generate_readme_assets.py [--scale 2] [--keep-svg DIR]

Outputs go to ``resources/assets``. Simplified Chinese uses the bare file name
(``banner.png``); the other languages use the ``-en`` / ``-ja`` suffix.
"""
import argparse
import base64
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / 'resources' / 'assets'
LANGS = ('zh', 'en', 'ja')
SUFFIX = {'zh': '', 'en': '-en', 'ja': '-ja'}

INK, MUTED, SOFT = '#1f2328', '#59636e', '#8a939c'
LINE, LIGHT = '#8f99a3', '#d3d8dd'
PANEL, HEAD, TITLE = '#f3f4f6', '#e3e6ea', '#2e3a46'
BLUE, TEAL, GREEN, ORANGE = '#0063b1', '#00808a', '#2f8a3b', '#c76f00'
WIRE = '#4b5560'
SANS = {
    'zh': "'Microsoft YaHei UI','Microsoft YaHei','PingFang SC','Noto Sans CJK SC','Segoe UI',sans-serif",
    'en': "'Segoe UI','Helvetica Neue',Arial,'Microsoft YaHei UI',sans-serif",
    'ja': "'Yu Gothic UI','Meiryo UI','Hiragino Sans','Noto Sans CJK JP','Segoe UI',sans-serif",
}
MONO = "Consolas,'Cascadia Mono',Menlo,monospace"
WARNINGS = []


def est_width(value, size, mono=False):
    return sum(size if ord(ch) > 0x2E80 else size * (0.55 if mono else 0.54) for ch in value)


def pick(table, lang):
    return table[LANGS.index(lang)]


class Canvas:
    def __init__(self, lang, width, height, name):
        self.lang, self.w, self.h, self.name = lang, width, height, name
        self.parts = []

    def add(self, markup):
        self.parts.append(markup)

    def text(self, x, y, value, size=13, fill=INK, weight=400, anchor='start', mono=False, maxw=None):
        if maxw and est_width(value, size, mono) > maxw:
            WARNINGS.append(f'{self.name}/{self.lang}: "{value}" ~{est_width(value, size, mono):.0f}px > {maxw}px')
        family = MONO if mono else SANS[self.lang]
        self.add(f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" font-weight="{weight}" '
                 f'fill="{fill}" text-anchor="{anchor}" xml:space="preserve">{escape(value)}</text>')

    def rect(self, x, y, w, h, fill='#ffffff', stroke=LINE, sw=1, r=0, dash=None, opacity=None):
        stroke_attr = f'stroke="{stroke}" stroke-width="{sw}"' if stroke else 'stroke="none"'
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ''
        alpha = f' opacity="{opacity}"' if opacity is not None else ''
        self.add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{fill}" {stroke_attr}{dash_attr}{alpha}/>')

    def line(self, x1, y1, x2, y2, stroke=WIRE, sw=1.2, dash=None):
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ''
        self.add(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" stroke-width="{sw}"{dash_attr}/>')

    def path(self, d, stroke=WIRE, sw=1.4, fill='none'):
        self.add(f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" '
                 f'stroke-linecap="round" stroke-linejoin="round"/>')

    def wire(self, points, stroke=WIRE, sw=1.4, head=True):
        """Orthogonal connector with an optional arrow head at the last point."""
        pts = [list(p) for p in points]
        if head:
            (x1, y1), (x2, y2) = pts[-2], pts[-1]
            dx, dy = (x2 > x1) - (x2 < x1), (y2 > y1) - (y2 < y1)
            pts[-1] = [x2 - dx * 7, y2 - dy * 7]
            px, py = -dy, dx
            self.add(f'<path d="M{x2} {y2} L{x2 - dx * 8 + px * 4} {y2 - dy * 8 + py * 4} '
                     f'L{x2 - dx * 8 - px * 4} {y2 - dy * 8 - py * 4} Z" fill="{stroke}"/>')
        d = 'M' + ' L'.join(f'{x} {y}' for x, y in pts)
        self.add(f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="miter"/>')

    def check(self, x, y, color=GREEN):
        self.path(f'M{x} {y - 4} l3.5 3.5 l7 -8', color, 1.8)

    def tag(self, cx, cy, label, color=BLUE, size=12, mono=False):
        w = est_width(label, size, mono) + 18
        self.rect(cx - w / 2, cy - 10, w, 20, '#ffffff', color, 1)
        self.text(cx, cy + 4.3, label, size, color, 600, 'middle', mono)

    def render(self):
        return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{self.w}" height="{self.h}" '
                f'viewBox="0 0 {self.w} {self.h}"><rect width="{self.w}" height="{self.h}" fill="#ffffff"/>'
                + ''.join(self.parts)
                + f'<rect x="0.5" y="0.5" width="{self.w - 1}" height="{self.h - 1}" fill="none" stroke="#b7bec6"/></svg>')


def frame(c, title, subtitle):
    """Dialog-like figure header: dark title bar plus a subtitle strip."""
    c.rect(0, 0, c.w, 40, TITLE, None)
    c.text(20, 26, title, 16, '#ffffff', 600, maxw=c.w - 200)
    c.text(c.w - 20, 25, 'GXWorks Agent', 12, '#aeb8c2', 400, 'end')
    c.rect(0, 40, c.w, 30, PANEL, None)
    c.line(0, 70, c.w, 70, LIGHT, 1)
    c.text(20, 60, subtitle, 13, MUTED, maxw=c.w - 40)


def block(c, x, y, w, h, title, mark=BLUE, right=None):
    c.rect(x, y, w, h, '#ffffff', LINE)
    c.rect(x, y, w, 24, HEAD, LINE)
    c.rect(x + 9, y + 8, 8, 8, mark, None)
    c.text(x + 24, y + 16.5, title, 13, INK, 600, maxw=w - 34)
    if right:
        c.text(x + w - 10, y + 16.5, right, 11.5, MUTED, 400, 'end', True)


def lines(c, x, y, items, size=12.5, gap=20, fill=MUTED, maxw=None, mono_index=()):
    for i, item in enumerate(items):
        c.text(x, y + i * gap, item, size, BLUE if i in mono_index else fill, 400, mono=i in mono_index, maxw=maxw)


# ------------------------------------------------------------- real ladder art
LADDER_PALETTE = {'background': '#ffffff', 'stroke': '#1f2328', 'text': '#1f2328', 'annotation': '#59636e'}
LADDER_RUNGS = (
    {'rung_id': 1, 'ordered_instructions': [
        {'op': 'LD', 'args': ['X0']}, {'op': 'OR', 'args': ['Y0']},
        {'op': 'ANI', 'args': ['X1']}, {'op': 'OUT', 'args': ['Y0']}]},
    {'rung_id': 2, 'ordered_instructions': [
        {'op': 'LD', 'args': ['Y0']}, {'op': 'OUT', 'args': ['T0', 'K50']}]},
    {'rung_id': 3, 'ordered_instructions': [
        {'op': 'LD', 'args': ['T0']}, {'op': 'MOV', 'args': ['K10', 'D0']}]},
)
LADDER_COMMENTS = (
    {'X0': '启动', 'X1': '停止', 'Y0': '运行', 'T0': '延时'},
    {'X0': 'Start', 'X1': 'Stop', 'Y0': 'Run', 'T0': 'Delay'},
    {'X0': '起動', 'X1': '停止', 'Y0': '運転', 'T0': '遅延'},
)


def ladder_markup(lang, width, height):
    """Lay the sample out with the product's own GX Works2-style renderer."""
    if str(ROOT / 'src') not in sys.path:
        sys.path.insert(0, str(ROOT / 'src'))
    from rendering.ladder_svg import AdvancedSVGLadder

    program = {'device_comments': pick(LADDER_COMMENTS, lang), 'rungs': list(LADDER_RUNGS)}
    markup = AdvancedSVGLadder(width=width, height=height,
                               palette=LADDER_PALETTE).generate_ladder(json.dumps(program, ensure_ascii=False))
    found = re.search(r'<svg[^>]*?width="([\d.]+)"[^>]*?height="([\d.]+)"', markup)
    natural = (float(found.group(1)), float(found.group(2))) if found else (width, height)
    return markup[markup.index('>', markup.index('<svg')) + 1:markup.rindex('</svg>')], natural


def place_ladder(c, x, y, w, h, lang, source_width=1100):
    """Place the real ladder inside a slot, keeping the renderer's own aspect ratio."""
    inner, (natural_w, natural_h) = ladder_markup(lang, source_width, 360)
    scale = min(w / natural_w, h / natural_h)
    left = x + (w - natural_w * scale) / 2
    c.add(f'<svg x="{left:.1f}" y="{y}" width="{natural_w * scale:.1f}" '
          f'height="{natural_h * scale:.1f}" viewBox="0 0 {natural_w:.0f} {natural_h:.0f}">{inner}</svg>')


# -------------------------------------------------------------------- banner
def png_size(path):
    """Read the pixel size from a PNG header without an imaging dependency."""
    header = path.read_bytes()[:24]
    if header[:8] != b'\x89PNG\r\n\x1a\n':
        raise SystemExit(f'{path} is not a PNG file.')
    return struct.unpack('>II', header[16:24])


LOGO = ASSETS / 'logo.svg'


def brand_mark(c, x, y, size):
    """Place the product logo; the markup itself lives in resources/assets/logo.svg."""
    if not LOGO.is_file():
        raise SystemExit(f'Missing {LOGO.name}: the banner needs the product logo.')
    markup = LOGO.read_text(encoding='utf-8')
    inner = markup[markup.index('>', markup.index('<svg')) + 1:markup.rindex('</svg>')]
    inner = re.sub(r'<title[^>]*>.*?</title>', '', inner, flags=re.S)
    c.add(f'<svg x="{x}" y="{y}" width="{size}" height="{size}" viewBox="0 0 256 256">{inner}</svg>')


def banner(lang):
    c = Canvas(lang, 1280, 440, 'banner')
    c.rect(0, 0, 1280, 440, PANEL, None)
    c.rect(0, 0, 1280, 4, BLUE, None)
    brand_mark(c, 64, 60, 52)
    c.text(132, 83, pick(('三菱 PLC 工程工具链', 'Mitsubishi PLC engineering toolchain', '三菱 PLC エンジニアリングツールチェーン'), lang), 14, MUTED, 600, maxw=460)
    c.text(132, 105, pick(('MCP 服务 · Web 工作台', 'MCP server · Web workbench',
                          'MCP サーバー · Web ワークベンチ'), lang), 13, SOFT)
    c.text(62, 196, 'GXWorks Agent', 46, INK, 600)
    c.text(64, 234, pick(('面向三菱 PLC 工程的 MCP 工具服务与 AI 工作台',
                          'MCP engineering tools and an AI workbench',
                          '三菱 PLC 向け MCP ツールサービスと AI ワークベンチ'), lang), 19, INK, 400, maxw=520)
    lines(c, 64, 261, pick((
        ('GX Works2 四语言工程编辑 · GX Works3 编写与编译', 'Simulator2 版本回归测试 · Simulator3 多步场景验证'),
        ('Edit four GX Works2 languages · Author and compile GX Works3 projects', 'Simulator2 regression tests · Multi-step Simulator3 scenarios'),
        ('GX Works2 の 4 言語を編集 · GX Works3 の作成とコンパイル', 'Simulator2 の回帰テスト · Simulator3 の多段シナリオ検証'),
    ), lang), 14, 19, maxw=552)
    x = 64
    for chip, w in (('GX Works2 · .gxw', 128),
                    ('GX Works3 · .gx3', 128),
                    (pick(('89 本官方手册目录', '89 official manual entries', '公式マニュアル 89 冊の目録'), lang), 184)):
        c.rect(x, 299, w, 26, '#ffffff', LINE, 1, 2)
        c.text(x + w / 2, 316.5, chip, 11.5, INK, 400, 'middle', maxw=w - 12)
        x += w + 8
    c.text(64, 380, 'AGPL-3.0  ·  Windows 10/11 x64  ·  github.com/Arienax/gxworks-agent', 12, SOFT, mono=True)

    wx, wy, ww, wh = 608, 25, 624, 390
    c.rect(wx + 4, wy + 5, ww, wh, '#000000', None, opacity=0.07)
    place_capture(c, wx, wy, ww, wh, 'web-workbench' + SUFFIX[lang])
    c.rect(wx, wy, ww, wh, 'none', '#9aa3ac')
    return c


# -------------------------------------------------------------- architecture
def feature_architecture(lang):
    c = Canvas(lang, 1200, 553, 'architecture')
    frame(c, *pick((
        ('系统架构', 'GX Works2 按工程版本管理，GX Works3 按文件交付。两端均可按 request_key 找回操作结果。'),
        ('System architecture', 'GX Works2 versions and GX Works3 files share request recovery through request_key.'),
        ('システム構成', 'GX Works2 は版単位、GX Works3 はファイル単位で管理。どちらも request_key で処理結果を確認できます。'),
    ), lang))

    client_top, client_height = 91, 82
    web, mcp = 40, 388
    block(c, web, client_top, 324, client_height,
          pick(('Web 工作台', 'Web workbench', 'Web ワークベンチ'), lang), BLUE)
    lines(c, web + 15, client_top + 49, pick((
        ('统一 GXW 导入与跨语言差异审阅', '工程版本管理、导出及实机只读监控'),
        ('Unified GXW import and cross-language diff', 'Version, export and monitor PLCs read-only'),
        ('GXW の共通インポートと異言語差分', '版管理、出力、実機の読み取り専用監視'),
    ), lang), size=12, gap=17, maxw=294)

    mode_bottom = client_top + client_height
    block(c, mcp, client_top, 772, client_height + 14, 'MCP · stdio', TEAL)
    c.rect(mcp + 1, mode_bottom, 770, 13, PANEL, None)
    c.line(mcp, mode_bottom, mcp + 772, mode_bottom, LIGHT)
    modes = (
        ('local', ('独立可写工作区', 'Independent writable workspace', '独立した書き込み可能な作業領域')),
        ('service', ('连接运行中的 Web 工作台', 'Connect to the running workbench', '起動中の Web ワークベンチに接続')),
        ('standalone', ('读取已保存的只读快照', 'Read a saved snapshot', '保存済みスナップショットを読み取り')),
    )
    for index, (mode, summary) in enumerate(modes):
        x = mcp + index * 257
        if index:
            c.line(x, client_top + 24, x, mode_bottom, LIGHT)
        c.text(x + 15, client_top + 47, mode, 13, TEAL, 600, mono=True, maxw=227)
        c.text(x + 15, client_top + 66, pick(summary, lang), 12.5, MUTED, maxw=227)

    platforms = (
        (40, BLUE, 'GX Works2 · .gxw', 'GX Simulator2', (
            (('离线 Core', '无需安装 GX Works2', 'Ladder / ST / FBD / SFC · 解析、编辑与静态校验'),
             ('Offline Core', 'No GX Works2 installation required', 'Ladder / ST / FBD / SFC · parse, edit and check'),
             ('オフライン Core', 'GX Works2 のインストール不要', 'Ladder / ST / FBD / SFC · 解析、編集、静的検証')),
            (('本地 GX Works2 集成', 'CSV 导入导出、可见工程编译与诊断', '活动窗口中的 ST 与简单梯形图编辑'),
             ('Local GX Works2 integration', 'CSV transfer, visible project compilation and diagnostics', 'Edit ST and simple ladder logic in the active window'),
             ('GX Works2 とのローカル連携', 'CSV 入出力、開いたプロジェクトのコンパイルと診断', 'アクティブな画面で ST と単純なラダーを編集')),
            (('工程版本与操作恢复', '按原工程查询提案、执行任务与保存版本', 'get_operation_status · request_key'),
             ('Versions and recovery', 'Find the proposal, job or saved version in the original project', 'get_operation_status · request_key'),
             ('版管理と処理結果の確認', '元のプロジェクトで提案、ジョブ、保存した版を確認', 'get_operation_status · request_key')),
        ), (
            ('工作台 · Ladder 版本测试、分步写入激励、断言与轨迹回放', 'MCP · 准备场景、读取软元件与实时采样'),
            ('Workbench · Ladder regression tests, stimuli, assertions and trace replay', 'MCP · Prepare scenarios, read devices and record live traces'),
            ('ワークベンチ · ラダーの版別テスト、段階的な入力、期待値照合と波形再生', 'MCP · シナリオ作成、デバイスの読み取りとリアルタイム監視'),
        )),
        (615, TEAL, 'GX Works3 · .gx3', 'GX Simulator3', (
            (('离线读写与校验', '基础梯级合成 · LD / ST / Inline ST 检查与 6 条安全 lint', 'FBD 局部连线读取 · FX3 → FX5 与 Q/L → iQ-R 的 ST 迁移检查'),
             ('Offline editing and checks', 'Basic rung synthesis · LD / ST / Inline ST checks and 6 safety lint rules', 'Partial FBD readback · ST migration from FX3 to FX5 and Q/L to iQ-R'),
             ('オフライン編集と検証', '基本ラング生成 · LD / ST / Inline ST 検証と安全 lint 6 ルール', 'FBD の部分接続参照 · FX3 → FX5、Q/L → iQ-R の ST 移行検証')),
            (('本地编写与编译', 'PLCopen XML bodyMLD · 扩展梯级及 LD 调用 FB / FUN', '结构体、标签和 ST POU · 编译、保存、冷重开'),
             ('Local authoring and compilation', 'PLCopen XML bodyMLD · extended rungs and LD calls to FBs / FUNs', 'Structures, labels and ST POUs · compile, save and cold-reopen'),
             ('ローカルでの作成とコンパイル', 'PLCopen XML bodyMLD · 拡張ラングと LD からの FB / FUN 呼び出し', '構造体、ラベル、ST POU · コンパイル、保存、コールド再オープン')),
            (('文件发布与操作恢复', '编译时指定 save_output_path，重连后查看结果和输出路径', 'get_gx3_compile_status · request_key'),
             ('File delivery and recovery', 'Set save_output_path at compile time and recover the result by key', 'get_gx3_compile_status · request_key'),
             ('ファイルの出力と処理結果の確認', 'コンパイル時に save_output_path を指定し、再接続後に結果と出力先を確認', 'get_gx3_compile_status · request_key')),
        ), (
            ('21 款可编程非安全 CPU · iQ-F 4 款、iQ-R 17 款', '本机上电采样、多步激励、断言与 I/O 覆盖率'),
            ('21 programmable non-safety CPUs · 4 iQ-F and 17 iQ-R', 'Power-on sampling, multi-step stimuli, assertions and I/O coverage'),
            ('プログラム可能な非安全系 CPU 21 機種（iQ-F 4、iQ-R 17）', '起動時のサンプリング、段階的な入力、期待値照合と I/O カバレッジ'),
        )),
    )

    platform_top, simulator_top, width = 205, 466, 545
    for x, color, platform, simulator, rows, simulator_text in platforms:
        height = 24 + len(rows) * 66
        block(c, x, platform_top, width, height, platform, color)
        for index, row in enumerate(rows):
            y = platform_top + 24 + index * 66
            if index:
                c.line(x, y, x + width, y, LIGHT)
            label, detail, scope = pick(row, lang)
            c.text(x + 15, y + 18, label, 13, INK, 600, maxw=width - 30)
            lines(c, x + 15, y + 37, (detail, scope), gap=16, maxw=width - 30)

        center = x + width / 2
        c.wire([(center, platform_top + height), (center, simulator_top)], color, 1.6)
        block(c, x, simulator_top, width, 66, simulator, color)
        lines(c, x + 15, simulator_top + 42, pick(simulator_text, lang), gap=16, maxw=width - 30)

    c.wire([(202, mode_bottom), (202, platform_top)], BLUE, 1.6)
    rail_y = mode_bottom + 7
    c.line(500, rail_y, 885, rail_y, TEAL, 1.6)
    for x in (500, 885):
        c.wire([(x, rail_y), (x, platform_top)], TEAL, 1.6)
    return c


# ------------------------------------------------------------ four languages
ST_SAMPLE = (
    'useLcd := 1;',
    'backLight := 1;',
    '',
    'IF Q_resetNewFlag = 1 THEN',
    '    Q_resetNewFlag := 0;',
    'END_IF;',
)


def place_capture(c, x, y, w, h, name, crop=None):
    """Fit the selected screenshot region inside the pane without further clipping."""
    path = ASSETS / (name + '.png')
    if not path.is_file():
        raise SystemExit(f'Missing {path.name}; run tools/capture_readme_ui_shots.py --panel first.')
    width, height = png_size(path)
    data = base64.b64encode(path.read_bytes()).decode('ascii')
    left, top, crop_w, crop_h = crop or (0, 0, width, height)
    scale = min(w / crop_w, h / crop_h)
    shown_w, shown_h = crop_w * scale, crop_h * scale
    c.add(f'<svg x="{x + (w - shown_w) / 2}" y="{y + (h - shown_h) / 2}" '
          f'width="{shown_w}" height="{shown_h}" viewBox="{left} {top} {crop_w} {crop_h}">'
          f'<image x="0" y="0" width="{width}" height="{height}" '
          f'href="data:image/png;base64,{data}"/></svg>')


def pane(c, x, y, w, h, tab, kind, lang):
    """One language pane: a workbench-like tab header over the language view."""
    c.rect(x, y, w, h, '#ffffff', LINE)
    c.rect(x, y, w, 26, HEAD, LINE)
    tab_w = est_width(tab, 11.5, True) + 22
    c.rect(x + 6, y + 4, tab_w, 22, '#ffffff', LIGHT)
    c.text(x + 17, y + 19, tab, 11.5, INK, 600, mono=True)
    c.text(x + w - 10, y + 18, kind, 12, MUTED, 600, 'end', maxw=w - tab_w - 30)
    c.rect(x + 1, y + 27, w - 2, h - 28, '#ffffff', None)
    return (x + 1, y + 27, w - 2, h - 28)


def place_sfc(c, x, y, w, lang):
    """Draw a short localized SFC with a selection branch and a return."""
    center = x + w / 2
    left, right = center - 126, center + 126
    steps = pick((
        ('待机', '自动运行', '手动运行', '复位'),
        ('Idle', 'Automatic run', 'Manual run', 'Reset'),
        ('待機', '自動運転', '手動運転', 'リセット'),
    ), lang)
    step_positions = ((center, y + 36), (left, y + 160), (right, y + 160), (center, y + 287))
    for index, ((cx, top), label) in enumerate(zip(step_positions, steps)):
        c.rect(cx - 55, top, 110, 41, PANEL, LINE, r=2)
        if index == 0:
            c.rect(cx - 51, top + 4, 102, 33, 'none', LINE, r=1)
        c.text(cx, top + 17, f'S{index}', 12.5, INK, 600, 'middle', mono=True)
        c.text(cx, top + 32, label, 11, MUTED, 400, 'middle', maxw=94)
    c.line(center, y + 77, center, y + 106)
    c.line(left, y + 106, right, y + 106)
    for index, branch in enumerate((left, right)):
        for offset, transition in ((130, index), (226, index + 2)):
            c.line(branch - 16, y + offset, branch + 16, y + offset, WIRE, 2.5)
            c.text(branch + 23, y + offset + 4, f'T{transition}', 11.5, MUTED, mono=True)
        c.wire([(branch, y + 106), (branch, y + 160)])
        c.line(branch, y + 201, branch, y + 262)
    c.line(left, y + 262, right, y + 262)
    c.wire([(center, y + 262), (center, y + 287)])
    c.line(center - 16, y + 355, center + 16, y + 355, WIRE, 2.5)
    c.text(center + 23, y + 350, 'T4', 11.5, MUTED, mono=True)
    c.wire([(center, y + 328), (center, y + 355),
            (x + 64, y + 355), (x + 64, y + 56), (center - 55, y + 56)])


def feature_languages(lang):
    c = Canvas(lang, 1200, 920, 'languages')
    frame(c, *pick((('Ladder · ST · FBD · SFC 编辑能力',
                     'GX Works2 · .gxw · Web 统一导入 → 混合语言 POU 切换 → 跨语言差异审阅 → 保存版本'),
                    ('Ladder · ST · FBD · SFC editing',
                     'GX Works2 · .gxw · Unified Web import → mixed-language POU switching → cross-language diff → save'),
                    ('Ladder · ST · FBD · SFC の編集機能',
                     'GX Works2 · .gxw · Web 共通インポート → 異なる言語の POU 切り替え → 差分確認 → 版保存')), lang))
    kinds = pick((('梯形图', '结构化文本', '功能块图', '顺序功能图'),
                  ('Ladder Diagram', 'Structured Text', 'Function Block Diagram', 'Sequential Function Chart'),
                  ('ラダー図', '構造化テキスト', 'ファンクションブロック図', 'シーケンシャルファンクションチャート')), lang)
    # Ladder: the product's own rendering of a real program
    ix, iy, iw, ih = pane(c, 30, 88, 560, 330, 'MAIN [PRG]', kinds[0], lang)
    place_ladder(c, ix + 8, iy + 8, iw - 16, ih - 16, lang)
    # ST: a program excerpt with comments in the figure's language.
    ix, iy, iw, ih = pane(c, 610, 88, 560, 330, 'BoxID [PRG]', kinds[1], lang)
    lcd_comment, reset_comment = pick((
        ('(* 液晶屏控制 *)', '(* 清除复位标志 *)'),
        ('(* LCD control *)', '(* Clear reset flag *)'),
        ('(* 液晶画面の制御 *)', '(* リセットフラグを解除 *)'),
    ), lang)
    code = (lcd_comment, *ST_SAMPLE[:3], reset_comment, *ST_SAMPLE[3:])
    for index, line in enumerate(code):
        c.text(ix + 54, iy + 40 + index * 22, str(index + 1), 11, SOFT, 400, 'end', True)
        c.text(ix + 66, iy + 40 + index * 22, line, 12,
               BLUE if line.startswith('(*') else INK, mono=not line.startswith('(*'))
    # FBD: two complete networks from the captured Q13UDV project.
    ix, iy, iw, ih = pane(c, 30, 430, 560, 460, 'ExFB [FBD]', kinds[2], lang)
    place_capture(c, ix + 12, iy + 12, iw - 24, ih - 24, 'language-fbd-fb-panel', (95, 505, 930, 785))
    # SFC: an example with a selection branch and a return, localized throughout.
    ix, iy, iw, ih = pane(c, 610, 430, 560, 460, 'Block [SFC]', kinds[3], lang)
    place_sfc(c, ix, iy, iw, lang)
    return c


# ------------------------------------------------------------------ workflow
def feature_workflow(lang):
    c = Canvas(lang, 1200, 530, 'workflow')
    frame(c, *pick((
        ('工程流程', 'GXW 通过工程版本交付，GX3 在 MCP local 模式写入新文件'),
        ('Project workflows', 'Deliver GXW as a project version or write a new GX3 file in MCP local mode'),
        ('プロジェクトのワークフロー', 'GXW は新しい版として納品し、GX3 は MCP local モードで新規ファイルに出力'),
    ), lang))
    workflows = (
        (90, BLUE, 'GX Works2 · .gxw', (
            ((('盘点与导入', '读取 CPU，选择 POU'),
              ('Inspect and import', 'Read CPU and select POU'),
              ('確認とインポート', 'CPU を読み、POU を選択')),
             ('inspect_gxw_project', 'import_gxw_project')),
            ((('离线编辑', '联合编辑源码与声明'),
              ('Edit offline', 'Edit sources together'),
              ('オフライン編集', 'ソースと宣言を一括編集')),
             ('read_gxw_source', 'edit_gxw_project')),
            ((('审阅与保存', '审阅差异并选择策略'),
              ('Review and save', 'Review diff and policy'),
              ('レビューと保存', '差分を確認して方針を選択')),
             ('save_policy="draft"', 'save_policy="checked"')),
            ((('断线后找回版本', '查看原提案与保存结果'),
              ('Recover after reconnect', 'Find the original version'),
              ('再接続後の確認', '元の提案と保存結果を確認')),
             ('get_operation_status', 'request_key')),
            ((('工作台 · Simulator2', '按步骤写入激励并检查响应'),
              ('Web · Simulator2', 'Apply inputs and verify'),
              ('Web · Simulator2', '入力を与えて応答を検証')),
             ('Ladder', 'set · wait_for · expect')),
        ), (
            ('按 request_key 找回保存结果。需要回归测试时，为当前启用的 Ladder 版本准备计划，获批后在 Simulator2 执行。',
             'Recover the save by request_key. To test the active Ladder version, run its approved plan in Simulator2.',
             'request_key で保存結果を確認。必要に応じて、有効なラダー版の承認済みテスト計画を Simulator2 で実行します。'),
            ('测试结果和波形随版本保存。MCP 的 start_simulator_trace 独立采样，不执行测试计划。',
             'The version stores test results and traces. MCP start_simulator_trace observes a running target without running the plan.',
             '結果と波形を版ごとに保存します。MCP の start_simulator_trace はテスト計画を実行せず、稼働中の対象を監視します。'),
        ), 3),
        (294, TEAL, 'GX Works3 · .gx3', (
            ((('离线盘点', '从目录查看源码'),
              ('Inspect offline', 'Read sources from inventory'),
              ('オフライン確認', '一覧からソースを参照')),
             ('inspect_gx3_project', 'read_gx3_source')),
            ((('静态校验', '校验梯级与 ST 迁移'),
              ('Validate source', 'Check rungs and ST migration'),
              ('静的検証', 'ラングと ST 移行を検証')),
             ('validate_gx3_ladder', 'validate_gx3_st')),
            ((('新建或编辑', '基础梯级与原生 bodyMLD'),
              ('Create or edit', 'Basic rungs or bodyMLD'),
              ('作成または編集', '基本ラングとネイティブ bodyMLD')),
             ('create_gx3_project', 'edit_gx3_project')),
            ((('原生编译', '可选发布与 XML 导出'),
              ('Compile natively', 'Optional save and XML export'),
              ('ネイティブコンパイル', 'ファイルと XML の出力は任意')),
             ('compile_gx3_project', 'save_output_path')),
            ((('本机 Simulator3', '激励、断言和 I/O 覆盖率'),
              ('Local Simulator3', 'Stimuli and I/O coverage'),
              ('ローカル Simulator3', '入力刺激と I/O カバレッジ')),
             ('read_gx3_simulator_devices', 'run_gx3_simulator_scenario')),
        ), (
            ('写文件与编译使用 MCP local。Windows 发行包内置适配器，原生操作需本机 GX Works3。',
             'Use MCP local for edits and compilation. The Windows release bundles the adapter. Native operations require local GX Works3.',
             '編集とコンパイルは MCP local で実行。Windows 版はアダプター同梱。ネイティブ操作にはローカルの GX Works3 が必要。'),
            ('发布编译成品时可提供 request_key。重连后用 get_gx3_compile_status 取回结果，重新读取输出文件后再仿真。',
             'Use request_key when publishing. After reconnecting, call get_gx3_compile_status and reopen the output before simulation.',
             '保存時に request_key を指定し、再接続後は get_gx3_compile_status で結果を確認してから出力ファイルを開いてテストします。'),
            ('Simulator3 写入前核对当前进程持有会话、仿真已激活、模拟器在线 CPU 一致。',
             'Before writing, check session ownership, active simulation, and the online simulator CPU identity.',
             '書き込み前にセッション所有権、シミュレーション稼働状態、オンラインの模擬 CPU の一致を確認。'),
        ), None),
    )

    for y, color, platform, steps, notes, optional in workflows:
        block(c, 30, y, 1140, 150 + 20 * len(notes), platform, color)
        step_left, step_top, step_width, step_pitch = 40, y + 45, 208, 228
        for index, (labels, tools) in enumerate(steps):
            x = step_left + index * step_pitch
            title, detail = pick(labels, lang)
            mark = ORANGE if index == optional else color
            block(c, x, step_top, step_width, 96, title, mark)
            lines(c, x + 12, step_top + 43, tools, 12, 17, MUTED, step_width - 24, mono_index=range(len(tools)))
            c.text(x + 12, step_top + 82, detail, 12, MUTED, maxw=step_width - 24)
            connector_y = step_top + 56
            if index + 1 == optional:
                c.line(x + step_width, connector_y, x + step_pitch, connector_y, ORANGE, 1.6, '4 3')
            elif index + 1 < len(steps):
                c.wire([(x + step_width, connector_y), (x + step_pitch, connector_y)], color, 1.4)
        if optional is not None:
            center = step_left + optional * step_pitch + step_width / 2
            before, after, rail_y = center - step_pitch, center + step_pitch, y + 32
            c.wire([(before, step_top), (before, rail_y), (after, rail_y), (after, step_top)], color, 1.4)
        lines(c, 42, y + 161, tuple(pick(note, lang) for note in notes), 12.5, 17, maxw=1116)
    return c


# ------------------------------------------------------------ official manuals
def feature_rag(lang):
    c = Canvas(lang, 1200, 406, 'rag')
    frame(c, *pick((
        ('官方手册定位与 PDF 读页', '内置 89 本三菱官方手册目录元数据 · 按需本地缓存并按页读取官方 PDF'),
        ('Official manual lookup and PDF page reading', 'Built-in catalog metadata for 89 Mitsubishi official manuals · cache PDFs on demand and read selected pages'),
        ('公式マニュアルの検索と PDF ページ参照', '三菱電機公式マニュアル 89 冊のカタログメタデータを内蔵 · 公式 PDF を必要時にキャッシュし、指定ページを参照'),
    ), lang))
    steps = (
        (ORANGE, (
            ('按 CPU 查询', ('工程问题、指令、软元件或模块', '结合 CPU 型号与程序语言')),
            ('Query by CPU', ('Instruction, device or module', 'Include CPU model and language')),
            ('CPU を指定して検索', ('質問、命令、デバイス、ユニット', 'CPU 型式とプログラム言語を指定')),
        ), 'search_plc_manual'),
        (BLUE, (
            ('匹配目录元数据', ('BM25 · 中英术语 · 跨代桥接', '返回手册、章节与 PDF 页码')),
            ('Match catalog metadata', ('BM25 · Chinese/English terms', 'Cross-generation matches and pages')),
            ('カタログメタデータを照合', ('BM25 · 中国語・英語の用語', '世代間の対応 · 節と PDF ページ')),
        ), ''),
        (TEAL, (
            ('按需缓存官方 PDF', ('从手册目录中的官方直链下载', '本地缓存命中后可离线读取')),
            ('Cache official PDFs on demand', ('Download from the official link', 'Read the cached PDF offline')),
            ('公式 PDF を必要時にキャッシュ', ('カタログの公式直リンクから取得', 'キャッシュ済み PDF はオフラインで参照')),
        ), 'dl.mitsubishielectric.com'),
        (GREEN, (
            ('读取指定 PDF 页', ('提取指定页正文，可渲染 PNG', '一次读取 1–6 个 PDF 页码')),
            ('Read selected PDF pages', ('Extract text or render PNGs', 'Read 1–6 PDF pages per request')),
            ('指定した PDF ページを参照', ('本文を抽出、PNG 出力も可能', '1 回に PDF 1～6 ページ')),
        ), 'read_official_manual_pages'),
    )
    x, y, width, pitch = 30, 103, 264, 292
    for index, (color, labels, code) in enumerate(steps):
        left = x + index * pitch
        title, detail = pick(labels, lang)
        block(c, left, y, width, 142, title, color)
        if code:
            c.text(left + 14, y + 53, code, 12.5, color, 600, mono=True, maxw=width - 28)
        lines(c, left + 14, y + 85, detail, 12.5, 22, maxw=width - 28)
        if index + 1 < len(steps):
            c.wire([(left + width, y + 71), (left + pitch, y + 71)], WIRE, 1.4)

    block(c, 30, 278, 1140, 100, pick((
        '发布包与本地缓存', 'Bundled resources and local cache', '同梱リソースとローカルキャッシュ',
    ), lang), SOFT)
    lines(c, 46, 328, pick((
        ('随包提供 89 本官方手册的目录元数据与 pypdfium2 读页组件。厂商 PDF 原文与离线正文索引均不随包分发。',
         '手册页码从 1 开始，按 PDF 文件中的实际页序读取。'),
        ('The package ships catalog metadata for 89 official manuals and the pypdfium2 page reader. Vendor PDFs and offline full-text indexes are excluded.',
         'Page numbers are 1-based and follow the order in the PDF file.'),
        ('公式マニュアル 89 冊のカタログメタデータと pypdfium2 を同梱。メーカーの PDF 原本とオフライン本文索引は含まれません。',
         'PDF ファイルの先頭ページを 1 とし、ファイル内の順序で指定します。'),
    ), lang), 13, 22, maxw=1108)
    return c


# ------------------------------------------------------------ function table
def feature_functions(lang):
    rows = (
        (BLUE, (
            ('工程与版本', '发现工程并明确选择项目与版本'),
            ('Projects and versions', 'Discover and select a project and version'),
            ('プロジェクトと版管理', 'プロジェクトを検出し、対象と版を明示的に選択'),
        ), ('list_projects · select_project',)),
        (BLUE, (
            ('GXW 离线编辑', '读取已有工程，联合编辑源码、声明和注释'),
            ('Offline GXW editing', 'Edit project sources, labels and comments together'),
            ('GXW オフライン編集', '既存プロジェクトのソース、宣言、コメントを一括編集'),
        ), ('inspect_gxw_project · import_gxw_project', 'read_gxw_source · edit_gxw_project')),
        (BLUE, (
            ('官方手册定位与读页', '定位 89 本目录中的章节，缓存官方 PDF 并按页读取'),
            ('Official manual lookup', 'Find sections in the 89-manual catalog and read PDF pages'),
            ('公式マニュアルの参照', '89 冊のカタログで節を特定し、公式 PDF のページを参照'),
        ), ('search_plc_manual · read_official_manual_pages',)),
        (BLUE, (
            ('GX Works2 只读快照', '发现正在运行的窗口并读取程序快照'),
            ('GX Works2 snapshots', 'Find open windows and read program snapshots'),
            ('GX Works2 のスナップショット', '開いているウィンドウを検出し、プログラムを読み取り'),
        ), ('list_gxworks2_sessions · read_gxworks2_snapshot',)),
        (ORANGE, (
            ('GX Works2 本机配置', '检测本机环境并保存配置'),
            ('GX Works2 local setup', 'Inspect the installation and save the local profile'),
            ('GX Works2 のローカル設定', 'ローカル環境を確認して設定を保存'),
        ), ('inspect_native_environment · configure_native_environment',)),
        (ORANGE, (
            ('GX2 操作回执', '在原工程找回提案、任务或版本'),
            ('GX2 request recovery', 'Find the original proposal, job or saved version'),
            ('GX2 の処理結果', '元のプロジェクトで提案、ジョブ、保存した版を確認'),
        ), ('get_operation_status · request_key',)),
        (ORANGE, (
            ('GX Works2 活动编辑器', '在活动窗口中编辑 ST 或简单梯形图并回读'),
            ('GX Works2 active editor', 'Edit and read back ST or simple ladder logic'),
            ('GX Works2 エディター', '開いている ST または単純なラダーを編集し、読み戻して確認'),
        ), ('read_gxworks2_active_st · edit_st_selection', 'read_live_ladder · apply_live_ladder_diff')),
        (ORANGE, (
            ('GXW 程序检查', '检查当前程序并查看诊断'),
            ('GXW program checks', 'Check the current program and review diagnostics'),
            ('GXW のプログラム検証', '現在のプログラムを検証し、診断結果を確認'),
        ), ('validate_project · get_diagnostics',)),
        (TEAL, (
            ('GX3 盘点与安全 lint', '读取源码、追踪软元件并执行 6 条工控安全检查'),
            ('GX3 inspection and lint', 'Read sources, trace devices and run six safety lint rules'),
            ('GX3 の確認と安全 lint', 'ソースとデバイスを確認し、産業制御向け 6 ルールを検査'),
        ), ('inspect_gx3_project · read_gx3_source', 'trace_gx3_device · lint_gx3_project')),
        (TEAL, (
            ('GX3 校验与编辑', '基础梯级离线合成，扩展指令由原生 bodyMLD 导入'),
            ('GX3 validation and editing', 'Offline basic rungs and native bodyMLD extensions'),
            ('GX3 の検証と編集', '基本ラングはオフライン生成、拡張命令は bodyMLD で取り込み'),
        ), ('validate_gx3_ladder · validate_gx3_st', 'create_gx3_project · edit_gx3_project')),
        (TEAL, (
            ('GX3 声明、POU 与注释', '结构体、标签、ST POU、梯级行声明与软元件注释'),
            ('GX3 declarations and POUs', 'Structs, labels, ST POUs, row and device comments'),
            ('GX3 の宣言、POU、コメント', '構造体、ラベル、ST POU、行ステートメント、デバイスコメント'),
        ), ('edit_gx3_project', 'structs · global_labels · local_labels · new_pous')),
        (TEAL, (
            ('GX3 编译交付', 'local 模式编译、冷重开，可选发布与 XML 导出'),
            ('GX3 compile and deliver', 'Local compile and cold reopen. Optional publish and XML.'),
            ('GX3 のコンパイルと納品', 'local でコンパイル・再オープン。ファイルと XML の出力は任意'),
        ), ('compile_gx3_project · save_output_path', 'get_gx3_compile_status · request_key')),
        (GREEN, (
            ('Simulator2 版本测试', '在工作台执行获批的激励与断言，按版本回放轨迹'),
            ('Simulator2 regression tests', 'Run approved stimuli and assertions, then replay traces'),
            ('Simulator2 回帰テスト', '承認済みの入力と期待値を検証し、記録した波形を再生'),
        ), pick((('Web 工作台 · Ladder 仿真测试计划',),
                 ('Web workbench · Ladder test plan',),
                 ('Web ワークベンチ · ラダーのテスト計画',)), lang)),
        (GREEN, (
            ('Simulator2 场景与采样', '准备场景，或只读观察正在运行的目标'),
            ('Simulator2 plans and traces', 'Prepare a plan or sample a running target in read-only mode'),
            ('Simulator2 計画と監視', 'シナリオを作成、または稼働中の対象を読み取り専用で監視'),
        ), ('prepare_simulator_scenario', 'connect_simulator · start_simulator_trace')),
        (GREEN, (
            ('Simulator3 上电只读采样', '21 款 CPU · 隔离副本上电后采样 D 字与 M/Y/SM 位'),
            ('Simulator3 power-on sampling', 'All 21 CPUs · D words and M/Y/SM bits on isolated copies'),
            ('Simulator3 起動時サンプリング', '全 21 機種 · 隔離コピーの D ワードと M/Y/SM ビットを読み取り'),
        ), ('read_gx3_simulator_devices',)),
        (GREEN, (
            ('Simulator3 多步激励', '21 款 CPU · 本机仿真、断言与 X / Y 覆盖率'),
            ('Simulator3 stimulus scenarios', 'All 21 CPUs · local simulation, assertions and X/Y coverage'),
            ('Simulator3 多段入力シナリオ', '全 21 機種 · ローカルシミュレーション、期待値、X / Y カバレッジ'),
        ), ('run_gx3_simulator_scenario',)),
    )
    left, table_width, top, row_height = 30, 1140, 120, 44
    c = Canvas(lang, 1200, top + row_height * len(rows) + 26, 'functions')
    frame(c, *pick((
        ('功能一览', 'GX Works2 与 GX Works3 的工程编辑、请求恢复和仿真测试'),
        ('Function overview', 'Editing, request recovery and simulation in GX Works2 and GX Works3'),
        ('機能一覧', 'GX Works2 と GX Works3 の編集、処理結果の確認とシミュレーション'),
    ), lang))
    columns = ((left, 233), (263, 425), (688, 482))
    headers = pick((
        ('功能', '用途', 'MCP 工具或工作台入口'),
        ('Capability', 'Use', 'MCP tool or workbench entry point'),
        ('機能', '用途', 'MCP ツールまたはワークベンチの操作'),
    ), lang)
    c.rect(left, 88, table_width, 32, HEAD, LINE)
    for (x, width), header in zip(columns, headers):
        c.text(x + 12, 109, header, 13, INK, 600, maxw=width - 24)

    for index, (color, summary, tools) in enumerate(rows):
        y = top + index * row_height
        name, description = pick(summary, lang)
        c.rect(left, y, table_width, row_height, '#f8f9fa' if index % 2 else '#ffffff', None)
        c.rect(left, y, 3, row_height, color, None)
        c.line(left, y + row_height, left + table_width, y + row_height, LIGHT)
        c.text(columns[0][0] + 12, y + 27, name, 13, INK, 600, maxw=columns[0][1] - 24)
        c.text(columns[1][0] + 12, y + 27, description, 12.5, MUTED, maxw=columns[1][1] - 24)
        tool_baseline = y + (27 if len(tools) == 1 else 18)
        lines(c, columns[2][0] + 12, tool_baseline, tools, 12, 17,
              maxw=columns[2][1] - 24, mono_index=range(len(tools)))

    table_bottom = top + row_height * len(rows)
    for x, _ in columns[1:]:
        c.line(x, 88, x, table_bottom, LIGHT)
    c.rect(left, 88, table_width, table_bottom - 88, 'none', LINE)
    return c


FIGURES = {
    'banner': banner,
    'feature-architecture': feature_architecture,
    'feature-languages': feature_languages,
    'feature-workflow': feature_workflow,
    'feature-rag': feature_rag,
    'feature-functions': feature_functions,
}


def find_browser():
    for env_name in ('GXWORKS_README_BROWSER', 'BROWSER'):
        path = os.environ.get(env_name)
        if path and Path(path).is_file():
            return path
    for name in ('msedge', 'chrome', 'google-chrome', 'chromium'):
        found = shutil.which(name)
        if found:
            return found
    for base in (os.environ.get('ProgramFiles(x86)'), os.environ.get('ProgramFiles'), os.environ.get('LOCALAPPDATA')):
        if not base:
            continue
        for relative in ('Microsoft/Edge/Application/msedge.exe', 'Google/Chrome/Application/chrome.exe'):
            candidate = Path(base) / relative
            if candidate.is_file():
                return str(candidate)
    raise SystemExit('No Chromium-based browser found; set GXWORKS_README_BROWSER to its executable.')


def rasterise(browser, svg_path, png_path, width, height, scale):
    profile = tempfile.mkdtemp(prefix='readme-assets-')
    try:
        subprocess.run([browser, '--headless=new', '--disable-gpu', '--hide-scrollbars',
                        f'--user-data-dir={profile}', f'--force-device-scale-factor={scale}',
                        f'--window-size={width},{height}', f'--screenshot={png_path}', svg_path.as_uri()],
                       check=True, capture_output=True, timeout=120)
    finally:
        shutil.rmtree(profile, ignore_errors=True)


def shrink(png_path):
    """Reduce the PNG to an adaptive palette when Pillow is available."""
    try:
        from PIL import Image
    except ImportError:
        return
    with Image.open(png_path) as source:
        image = source.convert('RGB')
    image.quantize(256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE).save(png_path, optimize=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--scale', type=float, default=2.0, help='device scale factor (default: 2)')
    parser.add_argument('--no-shrink', action='store_true', help='skip palette reduction of the PNG files')
    parser.add_argument('--keep-svg', type=Path, help='also write the SVG sources into this folder')
    parser.add_argument('--only', nargs='*', choices=sorted(FIGURES), help='render only these figures')
    parser.add_argument('--lang', nargs='*', choices=LANGS, default=list(LANGS))
    args = parser.parse_args(argv)
    browser = find_browser()
    ASSETS.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix='readme-svg-'))
    try:
        for name in (args.only or FIGURES):
            for lang in args.lang:
                canvas = FIGURES[name](lang)
                stem = name + SUFFIX[lang]
                svg_path = work / (stem + '.svg')
                svg_path.write_text(canvas.render(), encoding='utf-8')
                if args.keep_svg:
                    args.keep_svg.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(svg_path, args.keep_svg / svg_path.name)
                png_path = ASSETS / (stem + '.png')
                rasterise(browser, svg_path, png_path, canvas.w, canvas.h, args.scale)
                if not args.no_shrink:
                    shrink(png_path)
                print('wrote', png_path.relative_to(ROOT))
    finally:
        shutil.rmtree(work, ignore_errors=True)
    for warning in WARNINGS:
        print('WARNING:', warning, file=sys.stderr)


if __name__ == '__main__':
    main()
