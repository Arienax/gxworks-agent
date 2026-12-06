# Copyright 2026 Arienax
# Licensed under the GNU Affero General Public License v3.0. See LICENSE for the license terms.

"""Generate the README banner and feature figures as PNG files.

The figures use a flat engineering-software style (light panels, thin borders,
square corners) and are drawn as SVG in three languages (zh-CN, en, ja), then
rasterised with a headless Chromium-based browser (Microsoft Edge or Chrome).
The banner is composed from two real assets instead of drawn interface parts:
``resources/assets/logo.svg`` supplies the product mark, and the workbench
window is the screenshot captured by ``tools/capture_readme_ui_shots.py``.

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

    def code(self, x, y, segments, size=12.5):
        spans = ''.join(f'<tspan fill="{color}">{escape(part)}</tspan>' for part, color in segments)
        self.add(f'<text x="{x}" y="{y}" font-family="{MONO}" font-size="{size}" xml:space="preserve">{spans}</text>')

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


def place_ladder(c, x, y, w, h, lang):
    """Place the real ladder inside a slot, keeping the renderer's own aspect ratio."""
    inner, (natural_w, natural_h) = ladder_markup(lang, 1100, 360)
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


def ui_shot(c, x, y, w, h):
    """Place the captured workbench window in the banner, scaled to the slot."""
    path = ASSETS / ('web-workbench' + SUFFIX[c.lang] + '.png')
    if not path.is_file():
        raise SystemExit(f'Missing {path.name}; run tools/capture_readme_ui_shots.py first.')
    width, height = png_size(path)
    data = base64.b64encode(path.read_bytes()).decode('ascii')
    c.add(f'<svg x="{x}" y="{y}" width="{w}" height="{h}" viewBox="0 0 {width} {height}">'
          f'<image x="0" y="0" width="{width}" height="{height}" '
          f'href="data:image/png;base64,{data}"/></svg>')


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
    c.text(132, 105, 'MCP Server  ·  Web Workbench', 13, SOFT, 400, mono=True)
    c.text(62, 196, 'GXWorks Agent', 46, INK, 600)
    c.text(64, 234, pick(('面向三菱 PLC 工程的 MCP 工具服务与 AI 工作台',
                          'MCP engineering tools and an AI workbench',
                          '三菱 PLC 向け MCP ツールサービスと AI ワークベンチ'), lang), 19, INK, 400, maxw=520)
    lines(c, 64, 261, pick((
        ('读取工程上下文 · 生成与审阅程序 · 驱动 GX Works2 / GX Works3 本地工程与诊断',),
        ('Read project context · generate and review programs', 'Run local engineering and diagnostics in GX Works2 / GX Works3'),
        ('プロジェクト情報の読み取り · プログラムの生成とレビュー', 'GX Works2 / GX Works3 でのローカル操作と診断'),
    ), lang), 14, 19, maxw=552)
    x = 64
    for chip, w in (('Ladder / ST / FBD / SFC', 161),
                    ('GX Works2 1.576A+ · GX Works3', 198),
                    ('FX / Q / L / iQ-F / iQ-R', 162)):
        c.rect(x, 299, w, 26, '#ffffff', LINE, 1, 2)
        c.text(x + w / 2, 316.5, chip, 11.5, INK, 400, 'middle', maxw=w - 12)
        x += w + 8
    c.text(64, 380, 'AGPL-3.0  ·  Windows 10/11 x64  ·  github.com/Arienax/gxworks-agent', 12, SOFT, mono=True)

    # the real workbench window, captured by tools/capture_readme_ui_shots.py
    wx, wy, ww, wh = 632, 38, 584, 365
    c.rect(wx + 4, wy + 5, ww, wh, '#000000', None, opacity=0.07)
    ui_shot(c, wx, wy, ww, wh)
    c.rect(wx, wy, ww, wh, 'none', '#9aa3ac')
    return c


# -------------------------------------------------------------- architecture
def feature_architecture(lang):
    c = Canvas(lang, 1200, 553, 'architecture')
    frame(c, *pick((
        ('系统架构', 'GXWorks Agent · 按 CPU 组织的知识、静态校验与工程交付'),
        ('System architecture', 'GXWorks Agent · CPU-scoped knowledge, static checks and project delivery'),
        ('システム構成', 'GXWorks Agent · CPU 別の技術知識、静的検証、プロジェクトの納品'),
    ), lang))

    client_top, client_height = 91, 82
    web, mcp = 40, 388
    block(c, web, client_top, 324, client_height,
          pick(('Web 工作台', 'Web workbench', 'Web ワークベンチ'), lang), BLUE)
    lines(c, web + 15, client_top + 49, pick((
        ('.gxw 工程与版本管理', '浏览器内生成、审阅、导出与实机只读监控'),
        ('.gxw projects and versions', 'Generate, review, export · read-only PLC view'),
        ('.gxw プロジェクトと版管理', '生成、レビュー、出力、実機の読み取り専用監視'),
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
            (('本地 GX Works2 集成', '1.576A+ 本地集成 · 新建、编译、程序检查与保存', '支持 1.576A 及之后版本（实测版本横跨 2018–2026 年）'),
             ('Local GX Works2 integration', '1.576A+ · create, compile, check and save projects', 'Supports 1.576A and later · tested releases span 2018–2026'),
             ('GX Works2 とのローカル連携', '1.576A+ · プロジェクトの作成、コンパイル、チェック、保存', '1.576A 以降に対応（実測した版は 2018–2026 年にわたる）')),
            (('持续可见会话', '1.635M · 交互式 ST / FBD', '按实际 CPU、界面语言和操作判定'),
             ('Persistent visible sessions', '1.635M · interactive ST / FBD', 'Availability depends on CPU, UI language and operation'),
             ('継続可視セッション', '1.635M · 対話型 ST / FBD', 'CPU、UI 言語、操作ごとに利用可否を判定')),
        ), (
            ('已登记 CPU 的实时信号只读采样', '波形时间轴与回放'),
            ('Read-only live signal traces for registered CPUs', 'Waveform timeline and replay'),
            ('登録済み CPU の実行中の信号を読み取り専用で採取', '波形タイムラインと再生'),
        )),
        (615, TEAL, 'GX Works3 · .gx3', 'GX Simulator3', (
            (('离线读写与校验', 'LD / ST / Inline ST 读写 · FBD 局部连线读取', '结构化梯级 · FX3 → FX5 与 Q/L → iQ-R 的 ST 迁移检查'),
             ('Offline editing and checks', 'LD / ST / Inline ST editing and partial FBD readback', 'Structured rungs and ST migration checks for FX3 → FX5 and Q/L → iQ-R'),
             ('オフライン編集と検証', 'LD / ST / Inline ST の編集と FBD の部分接続の読み取り', '構造化ラングと FX3 → FX5、Q/L → iQ-R の ST 移行検証')),
            (('本地编写与编译', '动态目录选型 · 编译、保存、冷重开与可选 XML', 'FX5U / R04CPU 支持结构体、标签与 ST Program / FB / Function'),
             ('Local authoring and compilation', 'Dynamic CPU catalog · compile, save, cold reopen and optional XML', 'FX5U / R04CPU · structures, labels and ST Program / FB / Function'),
             ('ローカルでの作成とコンパイル', '動的な CPU 一覧 · コンパイル、保存、コールド再オープン、任意の XML 出力', 'FX5U / R04CPU · 構造体、ラベル、ST Program / FB / Function')),
            (('MCP 文件交付', '写入与编译使用 local 模式', '可发布为新的 .gx3 文件'),
             ('MCP file delivery', 'File writing and compilation use local mode', 'Publish as a new .gx3 file'),
             ('MCP でのファイル納品', '書き込みとコンパイルは local モードで実行', '新しい .gx3 ファイルとして出力可能')),
        ), (
            ('对已编译工程的隔离副本只读采样', 'FX5U / R04CPU · D 字、M / Y / SM 位'),
            ('Read-only sampling from an isolated compiled copy', 'FX5U / R04CPU · D words, M / Y / SM bits'),
            ('コンパイル済みプロジェクトの隔離コピーを読み取り専用で採取', 'FX5U / R04CPU · D ワード、M / Y / SM ビット'),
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
    '(*lcd control*)',
    'useLcd := 1;',
    'backLight := 1;',
    '(*live bit monitor*)',
    'IF I_liveBit = 1 THEN;',
    'END_IF;',
    '(*Reset flag*)',
    'IF Q_resetNewFlag = 1THEN;',
    '    Q_resetNewFlag := 0;',
    'END_IF;',
    '(*Authorisation statements*)',
)


def place_capture(c, x, y, w, h, name, crop):
    """Fit the selected screenshot region inside the pane without further clipping."""
    path = ASSETS / (name + '.png')
    if not path.is_file():
        raise SystemExit(f'Missing {path.name}; run tools/capture_readme_ui_shots.py --panel first.')
    width, height = png_size(path)
    data = base64.b64encode(path.read_bytes()).decode('ascii')
    left, top, crop_w, crop_h = crop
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


def feature_languages(lang):
    c = Canvas(lang, 1200, 920, 'languages')
    frame(c, *pick((('Ladder · ST · FBD · SFC 编辑能力',
                     'GX Works2 · .gxw · 四种语言共用离线流程：读取 → 编辑 → 预览差异 → 保存版本'),
                    ('Ladder · ST · FBD · SFC editing',
                     'GX Works2 · .gxw · One offline workflow: read → edit → preview diff → save a version'),
                    ('Ladder · ST · FBD · SFC の編集機能',
                     'GX Works2 · .gxw · 4 言語共通のオフライン処理：読み取り → 編集 → 差分確認 → 版保存')), lang))
    kinds = pick((('梯形图', '结构化文本', '功能块图', '顺序功能图'),
                  ('Ladder Diagram', 'Structured Text', 'Function Block Diagram', 'Sequential Function Chart'),
                  ('ラダー図', '構造化テキスト', 'ファンクションブロック図', 'シーケンシャルファンクションチャート')), lang)
    # Ladder: the product's own rendering of a real program
    ix, iy, iw, ih = pane(c, 30, 88, 560, 330, 'MAIN [PRG]', kinds[0], lang)
    place_ladder(c, ix + 8, iy + 8, iw - 16, ih - 16, lang)
    # ST: real source text from an English sample project
    ix, iy, iw, ih = pane(c, 610, 88, 560, 330, 'BoxID [PRG]', kinds[1], lang)
    for index, line in enumerate(ST_SAMPLE):
        c.text(ix + 54, iy + 40 + index * 22, str(index + 1), 11, SOFT, 400, 'end', True)
        c.code(ix + 66, iy + 40 + index * 22, ((line, BLUE if line.startswith('(*') else INK),), 12)
    # FBD: two complete networks from the captured Q13UDV project.
    ix, iy, iw, ih = pane(c, 30, 430, 560, 460, 'ExFB [FBD]', kinds[2], lang)
    place_capture(c, ix + 12, iy + 12, iw - 24, ih - 24, 'language-fbd-fb-panel', (95, 505, 930, 785))
    # SFC: keep the entire chart and its return branch in view.
    ix, iy, iw, ih = pane(c, 610, 430, 560, 460, 'Block [SFC]', kinds[3], lang)
    place_capture(c, ix + 12, iy + 12, iw - 24, ih - 24, 'language-sfc2-panel', (470, 218, 345, 1342))
    return c


# ------------------------------------------------------------------ workflow
def feature_workflow(lang):
    c = Canvas(lang, 1200, 504, 'workflow')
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
            ((('可选显式原生操作', 'compile → save → reopen'),
              ('Optional native run', 'compile → save → reopen'),
              ('任意のネイティブ実行', 'compile → save → reopen')),
             ('execute_native_engineering', 'plan.mode="background"')),
            ((('核对版本与交付结果', '查看离线版本和各阶段状态'),
              ('Check version & delivery', 'Review version and outcomes'),
              ('版と納品結果の確認', '保存済み版と工程結果を確認')),
             ('gx_compile · public_check', 'native_save · cold_reopen')),
        ), (
            ('保存符合条件时会自动尝试原生交付。可直接查看离线版本，或走虚线对已有版本执行原生操作（plan.schema_version=1）。',
             'Eligible saves attempt native delivery. Review the version directly or take the dashed native path (plan.schema_version=1).',
             '条件を満たすと保存時にネイティブ処理を試行します。版を直接確認するか、破線の処理へ進みます（plan.schema_version=1）。'),
            ('本机环境检测与配置 · inspect_native_environment / configure_native_environment',
             'Local setup tools · inspect_native_environment / configure_native_environment',
             'ローカル環境の確認と設定 · inspect_native_environment / configure_native_environment'),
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
            ((('新建或编辑', '梯级、ST、标签与 POU'),
              ('Create or edit', 'Rungs, ST, labels and POUs'),
              ('作成または編集', 'ラング、ST、ラベル、POU')),
             ('create_gx3_project', 'edit_gx3_project')),
            ((('原生编译', '可选发布与 XML 导出'),
              ('Compile natively', 'Optional save and XML export'),
              ('ネイティブコンパイル', 'ファイルと XML の出力は任意')),
             ('compile_gx3_project', 'save_output_path')),
            ((('复核结果', '按返回的引用复核'),
              ('Review result', 'Review returned reference'),
              ('結果の確認', '返された参照で結果を確認')),
             ('gx3_ref',)),
        ), (
            ('写文件与编译使用 MCP local。原生阶段需要本机 GX Works3 和单独构建的适配器。',
             'File output and compilation use MCP local. Native stages require GX Works3 and a separately built adapter.',
             'ファイル出力とコンパイルは MCP local を使用します。ネイティブ操作には GX Works3 と別途ビルドしたアダプターが必要です。'),
            ('检查覆盖与设备追踪入口：lint_gx3_project / trace_gx3_device',
             'Check coverage and trace device writes · lint_gx3_project / trace_gx3_device',
             '検査範囲とデバイス書き込みの確認 · lint_gx3_project / trace_gx3_device'),
        ), None),
    )

    for y, color, platform, steps, notes, optional in workflows:
        block(c, 30, y, 1140, 190, platform, color)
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


# ----------------------------------------------------------------------- RAG
def feature_rag(lang):
    c = Canvas(lang, 1200, 500, 'rag')
    frame(c, *pick((('GX Works2 · .gxw 知识检索与生成', '多路检索按 CPU 隔离并局部融合；检索结果先投影为紧凑上下文，生成的程序再经 Core 规则校验'),
                    ('GX Works2 · .gxw knowledge retrieval and generation', 'Multi-route retrieval isolated per CPU and fused per domain; compact projections feed the model, Core rules check the output'),
                    ('GX Works2 · .gxw の知識検索と生成', 'CPU ごとに分離した多経路検索とドメイン内融合。コンパクトな投影をモデルへ渡し、出力は Core 規則で検証')), lang))
    block(c, 30, 96, 170, 196, pick(('查询', 'Query', 'クエリ'), lang), ORANGE)
    lines(c, 44, 146, pick((('工程问题', '所选 CPU', 'FX / Q / L', '程序类型'), ('Engineering question', 'Selected CPU', 'FX / Q / L', 'Program type'),
                            ('エンジニアリング質問', '選択した CPU', 'FX / Q / L', 'プログラム種別')), lang), 13, 30, INK, 145)
    routes = pick(((('实体路由', '指令 / 软元件精确匹配'), ('BM25 全文检索', 'SQLite FTS5'), ('Dense / LSA 向量', '分词覆盖门控')),
                   (('Entity routing', 'Exact instruction / device'), ('BM25 full-text', 'SQLite FTS5'), ('Dense / LSA vectors', 'Token-coverage gating')),
                   (('実体ルーティング', '命令・デバイスの完全一致'), ('BM25 全文検索', 'SQLite FTS5'), ('Dense / LSA ベクトル', 'トークン被覆ゲート'))), lang)
    for i, (title, sub) in enumerate(routes):
        ry = 96 + i * 70
        block(c, 250, ry, 230, 56, title, TEAL)
        c.text(262, ry + 44, sub, 12.5, MUTED, mono=(i == 1), maxw=210)
        c.wire([(200, 194), (225, 194), (225, ry + 28), (250, ry + 28)], WIRE, 1.3)
        c.wire([(480, ry + 28), (530, ry + 28)], WIRE, 1.3)
    block(c, 530, 96, 190, 196, pick(('域内局部 RRF', 'Domain-local RRF', 'ドメイン内 RRF'), lang), BLUE)
    c.text(544, 150, 'k = 60.0', 16, INK, 600, mono=True)
    lines(c, 544, 182, pick((('域命名空间隔离', '实体精确匹配优先', '域内相对得分', '确定性 ID 仲裁'),
                             ('Domain namespaces', 'Exact entity first', 'Domain-relative score', 'Deterministic tie-break'),
                             ('ドメイン名前空間', '完全一致を優先', 'ドメイン内の相対スコア', '決定的な ID 調停')), lang), 12.5, 26, MUTED, 170)
    block(c, 770, 96, 180, 84, pick(('技术投影', 'Technical projection', '技術プロジェクション'), lang), BLUE)
    c.text(782, 140, 'model_context', 12, BLUE, 600, mono=True)
    c.text(782, 164, pick(('引脚规格 · 时序约束', 'Pins · timing limits', 'ピン仕様 · タイミング'), lang), 12.5, MUTED, maxw=160)
    block(c, 990, 96, 180, 84, pick(('客户端模型', 'Client model', 'クライアントモデル'), lang), SOFT)
    c.text(1002, 140, pick(('规划与生成候选', 'Plans and drafts', '計画と候補生成'), lang), 12.5, MUTED, maxw=160)
    c.text(1002, 164, pick(('MCP / Direct', 'MCP / Direct', 'MCP / Direct'), lang), 12, MUTED, mono=True)
    block(c, 770, 208, 180, 84, pick(('Core 规则校验', 'Core validation', 'Core 検証'), lang), GREEN)
    c.text(782, 252, 'instruction_constraints', 11.5, GREEN, 600, mono=True, maxw=160)
    c.text(782, 276, pick(('CPU 白名单 · 位宽 · 互斥', 'CPU list · bit width', 'CPU 可否 · ビット幅'), lang), 12.5, MUTED, maxw=160)
    block(c, 990, 208, 180, 84, pick(('版本化产物', 'Versioned artifacts', '版付き成果物'), lang), ORANGE)
    c.text(1002, 252, pick(('诊断 · 候选 · 版本', 'Diagnostics · versions', '診断 · 候補 · 版'), lang), 12.5, MUTED, maxw=160)
    c.text(1002, 276, 'program.gxw', 12, MUTED, mono=True)
    c.wire([(720, 138), (770, 138)], WIRE, 1.3)
    c.wire([(950, 138), (990, 138)], WIRE, 1.3)
    c.wire([(1080, 180), (1080, 194), (860, 194), (860, 208)], WIRE, 1.3)
    c.wire([(950, 250), (990, 250)], WIRE, 1.3)

    sy = 330
    block(c, 30, sy, 1140, 146, pick(('知识存储（发布包不含厂商手册 PDF 原文及原始索引）', 'Knowledge storage (no vendor manual PDFs or raw indexes are shipped)',
                                      'ナレッジストア（ベンダーマニュアル PDF と元インデックスは同梱しません）'), lang), SOFT)
    stores = pick((
        (('文本池', 'exact_search_storage', ('SHA-256 去重池化，按型号保留独立行', 'FTS5 视图挂接，BM25 统计与未压缩一致')),
         ('事实库', 'OwnerDefinitionStore', ('owner-field-row-v3 · fact_field_codec', '启动只读身份头，命中后 hydrate_owner')),
         ('检索器', 'knowledge.retriever', ('实体 · BM25 · Dense/LSA 统一入口', '跨库检索使用域命名空间'))),
        (('Text pool', 'exact_search_storage', ('SHA-256 dedup, per-model binding rows', 'FTS5 views keep BM25 statistics identical')),
         ('Fact store', 'OwnerDefinitionStore', ('owner-field-row-v3 · fact_field_codec', 'Identity headers first, hydrate on hit')),
         ('Retriever', 'knowledge.retriever', ('One entry: entity · BM25 · Dense/LSA', 'Domain namespaces across stores'))),
        (('テキストプール', 'exact_search_storage', ('SHA-256 重複排除、型式別の行を保持', 'FTS5 ビューで BM25 統計を維持')),
         ('事実ストア', 'OwnerDefinitionStore', ('owner-field-row-v3 · fact_field_codec', '起動時は識別ヘッダのみ、命中時に展開')),
         ('リトリーバ', 'knowledge.retriever', ('実体 · BM25 · Dense/LSA の統一入口', 'ストア横断はドメイン名前空間で分離')))), lang)
    for i, (title, module, items) in enumerate(stores):
        bx = 46 + i * 374
        c.rect(bx, sy + 38, 358, 94, PANEL, LIGHT)
        c.text(bx + 12, sy + 60, title, 13, INK, 600)
        c.text(bx + 346, sy + 60, module, 11.5, BLUE, 400, 'end', True)
        lines(c, bx + 12, sy + 86, items, 12.5, 22, MUTED, 334)
    c.wire([(365, sy), (365, 292)], WIRE, 1.3)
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
            ('生成上下文与检索', '按 CPU 取得指令事实与工程范例'),
            ('Context and retrieval', 'Retrieve CPU-scoped instruction facts and examples'),
            ('生成コンテキストと検索', 'CPU に応じた命令知識とエンジニアリング事例を検索'),
        ), ('get_generation_context · search_plc_manual',)),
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
            ('GXW 后台编译', '对已保存版本隔离编译、保存与冷重开'),
            ('GXW background build', 'Compile, save and cold-reopen a saved version in isolation'),
            ('GXW のバックグラウンド処理', '保存済み版を隔離環境でコンパイル、保存、再オープン'),
        ), ('execute_native_engineering · plan.mode="background"',)),
        (ORANGE, (
            ('GXW 持续可见会话', '1.635M 下编辑 ST / FBD 并查询会话状态'),
            ('GXW visible sessions', 'Edit ST / FBD on 1.635M and query session state'),
            ('GXW の継続可視セッション', '1.635M で ST / FBD を編集し、セッション状態を確認'),
        ), ('execute_native_engineering · plan.mode="live"', 'get_native_engineering_session')),
        (ORANGE, (
            ('GXW 源码级诊断', '定位步号、查询分配地址、比对编译产物'),
            ('GXW source diagnostics', 'Map code steps, query addresses and compare compiled code'),
            ('GXW のソース診断', 'ステップ位置と割付アドレスを確認し、コンパイル結果を比較'),
        ), ('locate_native_code_steps · compare_native_compiled_code', 'read_native_device_assignments')),
        (TEAL, (
            ('GX3 盘点与 lint', '读取源码，追踪软元件写入并检查写冲突'),
            ('GX3 inspection and lint', 'Read source, trace device writes and check for conflicts'),
            ('GX3 の確認と lint', 'ソースを読み、デバイス書き込みと競合を確認'),
        ), ('inspect_gx3_project · read_gx3_source', 'trace_gx3_device · lint_gx3_project')),
        (TEAL, (
            ('GX3 校验与编辑', '校验 LD 与 ST 迁移，local 模式新建或编辑'),
            ('GX3 validation and editing', 'Check LD and ST migration. Create or edit in local mode.'),
            ('GX3 の検証と編集', 'LD と ST 移行を検証し、local モードで作成・編集'),
        ), ('validate_gx3_ladder · validate_gx3_st', 'create_gx3_project · edit_gx3_project')),
        (TEAL, (
            ('GX3 声明与 ST POU', 'FX5U / R04CPU · 结构体、标签与 ST POU'),
            ('GX3 declarations and POUs', 'FX5U / R04CPU · structures, labels and ST POUs'),
            ('GX3 の宣言と ST POU', 'FX5U / R04CPU · 構造体、ラベル、ST POU'),
        ), ('edit_gx3_project', 'structs · global_labels · local_labels · new_pous')),
        (TEAL, (
            ('GX3 编译交付', 'local 模式编译、冷重开，可选发布与 XML 导出'),
            ('GX3 compile and deliver', 'Local compile and cold reopen. Optional publish and XML.'),
            ('GX3 のコンパイルと納品', 'local でコンパイル・再オープン。ファイルと XML の出力は任意'),
        ), ('compile_gx3_project', 'save_output_path · export_xml')),
        (GREEN, (
            ('Simulator2 实时波形', '对已运行目标的类型化信号只读采样'),
            ('Simulator2 live traces', 'Sample typed signals from a running target read-only'),
            ('Simulator2 のライブ波形', '起動済みターゲットの型付き信号を読み取り専用で採取'),
        ), ('connect_simulator · start_simulator_trace',)),
        (GREEN, (
            ('Simulator3 采样', '对已编译的 FX5U / R04CPU 隔离副本只读采样'),
            ('Simulator3 sampling', 'Read an isolated compiled FX5U / R04CPU copy'),
            ('Simulator3 のサンプリング', 'コンパイル済み FX5U / R04CPU の隔離コピーから読み取り'),
        ), ('read_gx3_simulator_devices',)),
    )
    left, table_width, top, row_height = 30, 1140, 120, 44
    c = Canvas(lang, 1200, top + row_height * len(rows) + 26, 'functions')
    frame(c, *pick((
        ('功能一览', 'GX Works2 与 GX Works3 的常用 MCP 工具'),
        ('Function overview', 'Common MCP tools for GX Works2 and GX Works3'),
        ('機能一覧', 'GX Works2 と GX Works3 の主な MCP ツール'),
    ), lang))
    columns = ((left, 233), (263, 425), (688, 482))
    headers = pick((
        ('功能', '用途', 'MCP 工具与参数'),
        ('Capability', 'Use', 'MCP tools and arguments'),
        ('機能', '用途', 'MCP ツールと引数'),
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
