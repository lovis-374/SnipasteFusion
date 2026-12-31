# -*- coding: utf-8 -*-
"""SnipasteFusion v2.0.0-fusion -> v2.1.0-ui 跨电脑界面一致性修复层。

本模块以「运行时补丁」方式覆盖 v2.0.0-fusion 的 5 处缺陷，保持其余功能、
配置键与配置文件格式完全兼容（只新增 1 个可选配置键 taskbar_bottom_margin）。

对应修复：
  1. 选项设置自适应：解除固定宽度、QFormLayout 标签列保护、长备注自动换行、
     按钮/输入框随窗口等比伸缩，窗口缩放后不挤压不遮挡。
  2. 任务栏定位：彻底改为 Qt 逻辑屏幕坐标，不再混用 Win32 物理像素矩形；
     keep_topmost 只调 Z 序不改变几何，消除换电脑偏移与跳屏。
  3. 截图折叠面板：删除「＋框选 / －框选」按钮与功能，取消 hover 定时展开，
     改为点击 » 固定展开第三行、再点击收起，整体工具栏位置固定不跳动。
  4. 截图清晰度：Per-Monitor DPI Awareness + 物理像素 QPixmap/devicePixelRatio，
     底图与标注按 1:1 物理像素绘制，消除高分屏模糊。
  5. 跨电脑比例一致：统一 DPI 舍入策略、应用字体与 Fusion 样式，全部界面
     使用逻辑 px 与统一字体度量，不随系统缩放/字体变化而错位。
  6. 全窗口抗压缩：所有顶层窗口的 QLabel 说明、QListWidget 选择框、输入框与
     按钮均禁止被滚动区垂直压扁，窗口任意缩放均完整清晰显示。
  7. 框选底图稳定：整幅底图仅按 1:1 物理像素绘制一次，选区内不再重复绘制，
     消除高 DPI 下拖动框选时底图亚像素漂移，同时保持高清。
"""
from __future__ import annotations

import ctypes
import json
import os
import re
import sys
import urllib.request

from PySide6.QtCore import (Qt, QRect, QRectF, QPoint, QPointF, QSize, QTimer,
                            QEvent, QObject)
from PySide6.QtGui import (
    QColor, QFont, QImage, QPainter, QPen, QBrush, QPixmap, QPolygonF,
    QCursor, QFontMetrics, QGuiApplication, QAction, QTransform,
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QToolButton,
    QLineEdit, QComboBox, QSpinBox, QAbstractButton, QFormLayout, QGridLayout,
    QHBoxLayout, QVBoxLayout, QLayout, QSizePolicy, QScrollArea,
    QFrame, QMenu, QListWidget, QGroupBox, QScrollBar,
    QButtonGroup, QSlider, QCheckBox, QColorDialog, QInputDialog,
    QPlainTextEdit,
)

UI_FONT_FAMILY = 'Microsoft YaHei UI'
UI_FONT_SIZE = 9  # 12px @ 96dpi
LAST_GRAB_DPR = 1.0
# 最近一次截图结果的 (物理宽, 物理高, dpr)：贴图从剪贴板取图时用于恢复 dpr
LAST_CAPTURE_PIX = None
# 最近一次截图框选区左上角在虚拟桌面中的逻辑全局坐标：贴图默认落在此处
LAST_CAPTURE_POS = None
# 截图清晰度档位：2K / 4K 超清输出（Lanczos 高质量重采样 + 轻度锐化）
CAPTURE_QUALITY_DEFAULT = '2k'
QUALITY_LONG_EDGE = {'native': 0, '2k': 2560, '4k': 3840}
# 标注样式预设颜色：红、黄、蓝、黑、白（可通过颜色代码自行替换）
PRESET_ANNOTATION_COLORS = ['#FF0000', '#FFD400', '#2E7BFF', '#000000', '#FFFFFF']
OLD_ANNOTATION_COLORS = [
    '#E94242', '#FF8C00', '#FFD400', '#00C864', '#4D90FE',
    '#9B59B6', '#FFFFFF', '#1B1B1F',
]
OLD_TOOLBAR_FOLDED = ['grow', 'shrink', 'clear']


# ---------------------------------------------------------------------------
# 问题 4 / 5：DPI 感知、统一字体与缩放策略
# ---------------------------------------------------------------------------
def enable_dpi_awareness():
    """必须在 QApplication 创建前调用。"""
    os.environ['QT_ENABLE_HIGHDPI_SCALING'] = '1'
    os.environ['QT_SCALE_FACTOR_ROUNDING_POLICY'] = 'PassThrough'
    if sys.platform == 'win32':
        try:
            # Per-Monitor DPI Awareness V2：ImageGrab 与各屏 GetWindowRect 均返回
            # 真实物理像素，Qt 按逻辑像素布局，两者可以通过 dpr 精确换算。
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass
    try:
        QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
            Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    except Exception:
        pass


def init_app_style(app):
    """在 QApplication 创建后、Controller 创建前统一字体与应用样式。"""
    try:
        app.setStyle('Fusion')
    except Exception:
        pass
    font = QFont(UI_FONT_FAMILY, UI_FONT_SIZE)
    font.setHintingPreference(QFont.PreferDefaultHinting)
    app.setFont(font)
    app.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    extra = (
        '\nQWidget, QLabel, QPushButton, QToolButton, QLineEdit, QComboBox, '
        'QSpinBox, QCheckBox, QRadioButton, QMenu {'
        ' font-family: "Microsoft YaHei UI"; font-size: 12px; }\n'
    )
    if extra.strip() not in app.styleSheet():
        app.setStyleSheet((app.styleSheet() or '') + extra)
    if not getattr(app, '_snipaste_ui_filter_installed', False):
        app._snipaste_ui_filter = _UiAdaptiveFilter(app)
        app.installEventFilter(app._snipaste_ui_filter)
        app._snipaste_ui_filter_installed = True


def _text_to_pin_pixmap(text):
    """把纯文字渲染为白色背景图片（按屏幕 dpr 输出物理像素，贴图清晰不糊）。"""
    screen = QGuiApplication.primaryScreen()
    dpr = screen.devicePixelRatio() if screen else 1.0
    dpr = dpr or 1.0
    font = QFont(UI_FONT_FAMILY, 11)
    fm = QFontMetrics(font)
    max_w, pad, line_h = 460, 16, fm.height() + 6
    lines = []
    for para in text.replace('\r\n', '\n').split('\n'):
        cur = ''
        for ch in para:
            if cur and fm.horizontalAdvance(cur + ch) > max_w:
                lines.append(cur)
                cur = ch
            else:
                cur += ch
        lines.append(cur)
    if not lines:
        lines = ['']
    lw = max(180, min(max_w + 2 * pad,
                      max(fm.horizontalAdvance(x) for x in lines) + 2 * pad))
    lh = line_h * len(lines) + 2 * pad
    img = QImage(max(1, round(lw * dpr)), max(1, round(lh * dpr)),
                 QImage.Format_ARGB32)
    img.fill(QColor('#FFFFFF'))
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setRenderHint(QPainter.TextAntialiasing, True)
    p.scale(dpr, dpr)
    p.setFont(font)
    p.setPen(QColor('#1B1B1F'))
    y = pad + fm.ascent()
    for line in lines:
        p.drawText(QPointF(pad, y), line)
        y += line_h
    p.setPen(QPen(QColor('#D8DCE3'), 1))
    p.drawRect(QRectF(0.5, 0.5, lw - 1, lh - 1))
    p.end()
    img.setDevicePixelRatio(dpr)
    return QPixmap.fromImage(img)


def patch_main():
    import app.main as main_mod
    import app.config as config_mod

    config_mod.APP_VERSION = '2.1.0-fusion-ui'
    config_mod.DEFAULTS.setdefault('taskbar_bottom_margin', 0)
    # 悬停浮窗自定义位置以屏幕逻辑坐标比例保存，跨电脑/分辨率/缩放一致
    config_mod.DEFAULTS.setdefault('hover_pos_ratio_x', None)
    config_mod.DEFAULTS.setdefault('hover_pos_ratio_y', None)
    # 截图工具栏默认全部不收进折叠面板
    config_mod.DEFAULTS['toolbar_folded'] = []
    # 标注样式预设颜色：红、黄、蓝、黑、白 5 个，可输入颜色代码替换
    config_mod.DEFAULTS['annotation_colors'] = list(PRESET_ANNOTATION_COLORS)
    config_mod.ANNOTATION_COLORS_DEFAULT = list(PRESET_ANNOTATION_COLORS)
    config_mod.DEFAULTS['annotation_color'] = PRESET_ANNOTATION_COLORS[0]
    # 截图清晰度档位（默认 2K 超清）；纯文字转图片贴图开关默认关闭
    config_mod.DEFAULTS.setdefault('capture_quality', CAPTURE_QUALITY_DEFAULT)
    config_mod.DEFAULTS.setdefault('text_to_image_pin', False)

    orig_pin_clipboard = main_mod.Controller.pin_clipboard

    def pin_clipboard(self):
        """ALT+S：图片贴图；开启自定义开关后，纯文字剪贴板转白底文字图片。"""
        cb = QGuiApplication.clipboard()
        pix = cb.pixmap()
        if pix.isNull():
            img = cb.image()
            if not img.isNull():
                pix = QPixmap.fromImage(img)
        if pix.isNull() and bool(self.cfg.get('text_to_image_pin', False)):
            txt = (cb.text() or '').strip()
            if txt:
                pix = _text_to_pin_pixmap(txt)
        if pix.isNull():
            return self._balloon('Snipaste', '剪贴板中没有图片，请先按 ALT+A 截图。')
        return self.pins.pin(pix)

    main_mod.Controller.pin_clipboard = pin_clipboard

    # 兼容旧配置：旧版固定折叠项归零；旧版 8 色默认归一化为新 5 色；
    # 用户自定义的颜色列表保留前 5 个，保证与 5 个预设色按钮一一对应。
    orig_cfg_get = config_mod.Config.get

    def cfg_get(self, key, default=None):
        v = orig_cfg_get(self, key, default)
        if key == 'toolbar_folded' and list(v or []) == OLD_TOOLBAR_FOLDED:
            return []
        if key == 'annotation_colors':
            cols = list(v or [])
            norm = [str(c).strip().upper() for c in cols
                    if re.fullmatch(r'#[0-9A-Fa-f]{6}', str(c).strip())]
            if not norm or [c.upper() for c in norm] == OLD_ANNOTATION_COLORS:
                return list(PRESET_ANNOTATION_COLORS)
            return norm[:5]
        if key == 'annotation_color' and str(v or '').upper() == '#E94242':
            return PRESET_ANNOTATION_COLORS[0]
        return v

    config_mod.Config.get = cfg_get

    orig_run = main_mod.run

    def run(argv=None):
        enable_dpi_awareness()
        return orig_run(argv)

    main_mod.run = run

    orig_ctrl_init = main_mod.Controller.__init__

    def ctrl_init(self, app, *args, **kwargs):
        init_app_style(app)
        return orig_ctrl_init(self, app, *args, **kwargs)

    main_mod.Controller.__init__ = ctrl_init


# ---------------------------------------------------------------------------
# 问题 2：任务栏坐标统一为 Qt 逻辑坐标，禁止 Win32 SetWindowPos 改几何
# ---------------------------------------------------------------------------
def patch_winapi():
    import app.winapi as winapi_mod

    SWP_NOSIZE = 0x0001
    SWP_NOMOVE = 0x0002
    SWP_NOACTIVATE = 0x0010
    SWP_SHOWWINDOW = 0x0040

    def keep_topmost(hwnd, x=0, y=0, w=0, h=0):
        """只重申 HWND_TOPMOST Z 序，忽略来自 Qt 的逻辑坐标参数。

        原实现把 Qt 逻辑坐标直接传给 Win32 SetWindowPos，在 125%/150% DPI
        电脑上导致窗口被放到 1.25/1.5 倍位置，随后 120ms 定时器又用 Qt 逻辑
        坐标 move 回来，形成持续的「跳屏」。位置统一由 Qt move() 管理。
        """
        if not hwnd:
            return False
        # 右键菜单 / 颜色对话框等弹出层打开时，不重复把任务栏压到最上层，
        # 否则会把弹出层盖住或令其瞬间失去焦点，表现为「右键没反应」。
        app = QApplication.instance()
        if app is not None and app.activePopupWidget() is not None:
            return True
        try:
            winapi_mod.user32.SetWindowPos.argtypes = [
                winapi_mod.wintypes.HWND, winapi_mod.wintypes.HWND,
                ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                winapi_mod.wintypes.UINT,
            ]
            return bool(winapi_mod.user32.SetWindowPos(
                winapi_mod.wintypes.HWND(hwnd),
                winapi_mod.wintypes.HWND(-1),  # HWND_TOPMOST
                0, 0, 0, 0,
                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE | SWP_SHOWWINDOW,
            ))
        except Exception:
            return False

    winapi_mod.keep_topmost = keep_topmost

    # 悬停浮窗与右键菜单背景色默认跟随 Windows 系统菜单颜色（浅色/深色自动切换）
    import app.config as cfg_mod
    import app.taskbar_dock as dock_mod

    def _sys_color(index, fallback):
        try:
            v = ctypes.windll.user32.GetSysColor(index)
            return '#%02X%02X%02X' % (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)
        except Exception:
            return fallback

    menu_bg = _sys_color(4, '#F0F0F0')   # COLOR_MENU
    menu_fg = _sys_color(7, '#000000')   # COLOR_MENUTEXT
    cfg_mod.DEFAULTS['menu_bg'] = menu_bg
    cfg_mod.DEFAULTS['menu_fg'] = menu_fg
    dock_mod.MENU_DEFAULT_BG = menu_bg
    dock_mod.MENU_DEFAULT_FG = menu_fg

    orig_cfg_get = cfg_mod.Config.get

    def cfg_get(self, key, default=None):
        v = orig_cfg_get(self, key, default)
        # 旧版固定默认色视为「跟随系统」，用户自定义的其他颜色不受影响
        if key == 'menu_bg' and v == '#F9F9F9':
            return _sys_color(4, v)
        if key == 'menu_fg' and v == '#1B1B1F':
            return _sys_color(7, v)
        return v

    cfg_mod.Config.get = cfg_get


def _logical_taskbar_height(widget=None):
    """以 Qt 逻辑像素计算任务栏高度（跨 DPI / 不同电脑稳定）。"""
    app = QApplication.instance()
    screen = widget.screen() if (widget is not None and widget.screen()) else (
        app.primaryScreen() if app else None)
    if screen is None:
        return 40
    return max(24, min(48, screen.geometry().height()
                       - screen.availableGeometry().height()))


def patch_taskbar_dock():
    import app.taskbar_dock as dock_mod

    def refresh_text(self):
        h = _logical_taskbar_height(self)
        cells, rows, colw = self._cells_spec()
        self._apply_cells(cells, rows, colw, h)
        total = sum(colw)
        self.content.setFixedSize(total, h)
        w = total + 12
        if getattr(self, '_last_size', None) != (w, h):
            self.setFixedSize(w, h)
            self._last_size = (w, h)
        self._update_tooltip()
        self.reanchor()

    def reanchor(self):
        """基于主屏逻辑坐标 + 配置偏移定位，不读取 Win32 物理任务栏矩形。

        x 由「左侧距边缘 / 右侧距边缘」固定逻辑像素决定，不受开始按钮、
        搜索框、小组件、任务栏高度或系统 DPI 影响；y 固定贴屏幕底边。
        """
        app = QApplication.instance()
        screen = self.screen() if self.screen() else (
            app.primaryScreen() if app else None)
        if screen is None:
            return
        s = screen.geometry()  # 逻辑坐标
        right_side = str(self.cfg.get('taskbar_side', 'left')) == 'right'
        if right_side:
            offset = max(0, int(self.cfg.get('taskbar_offset_right', 220)))
            x = s.right() - self.width() - offset
        else:
            offset = max(0, int(self.cfg.get('taskbar_offset_x', 96)))
            x = s.left() + offset
        x = max(s.left(), min(x, s.right() - self.width()))

        margin = max(0, int(self.cfg.get('taskbar_bottom_margin', 0)))
        y = s.bottom() - self.height() - margin
        y = max(s.top(), min(y, s.bottom() - self.height()))

        pos = self.pos()
        if pos.x() != x or pos.y() != y:
            self.move(x, y)
        # 仅重申 Z 序，不改几何
        self._ensure_topmost()

    def reset_hover_position():
        cfg = QApplication.instance().property('snipaste_config')
        if cfg is not None:
            cfg.set('hover_pos_ratio_x', None)
            cfg.set('hover_pos_ratio_y', None)

    class _MenuWithReset(QMenu):
        """在左下角右键菜单「显示设置」中注入恢复浮窗默认位置入口。

        PySide6 中 QMenu.addMenu(QMenu) 返回的是 QAction（不是 QMenu），
        直接对返回值调用 .title() 会抛 AttributeError 导致整个右键菜单
        创建失败、点击右键毫无反应。这里同时兼容 QMenu 与 QAction 两种返回值。
        """

        def addMenu(self, *args, **kwargs):
            ret = super().addMenu(*args, **kwargs)
            sub = ret if isinstance(ret, QMenu) else (
                ret.menu() if isinstance(ret, QAction) else None)
            title = sub.title() if sub is not None else ''
            if title != '显示设置' and isinstance(ret, QMenu):
                title = ret.title()
            if sub is not None and title == '显示设置' and not getattr(
                    sub, '_hover_reset_added', False):
                sub._hover_reset_added = True
                act = sub.addAction('恢复悬停浮窗默认位置')
                act.triggered.connect(reset_hover_position)
            return ret

    orig_show_menu = dock_mod.TaskbarDock._show_menu

    def show_menu(self, *args, **kwargs):
        """保证 _menu_open 在任何异常下都能复位，避免右键永久失效。"""
        try:
            return orig_show_menu(self, *args, **kwargs)
        finally:
            self._menu_open = False

    dock_mod.QMenu = _MenuWithReset
    dock_mod.TaskbarDock._show_menu = show_menu
    dock_mod.TaskbarDock.refresh_text = refresh_text
    dock_mod.TaskbarDock.reanchor = reanchor


# ---------------------------------------------------------------------------
# 问题 2：悬停浮窗可拖拽定位、保存比例位置、可恢复默认位置
# ---------------------------------------------------------------------------
def _hover_screen_geometry(widget):
    app = QApplication.instance()
    screen = widget.screen() if (widget is not None and widget.screen()) else (
        app.primaryScreen() if app else None)
    return screen.geometry() if screen is not None else QRect(0, 0, 1920, 1080)


def _save_hover_ratio(widget):
    g = _hover_screen_geometry(widget)
    rx = (widget.x() - g.left()) / max(1, g.width())
    ry = (widget.y() - g.top()) / max(1, g.height())
    widget.cfg.set('hover_pos_ratio_x', round(rx, 6))
    widget.cfg.set('hover_pos_ratio_y', round(ry, 6))


def patch_hover_popup():
    import app.hover_popup as hp

    orig_init = hp.HoverQuotePopup.__init__

    def popup_init(self, cfg):
        orig_init(self, cfg)
        self._drag_origin = None
        self._drag_start = None
        self._drag_moved = False
        app = QApplication.instance()
        if app is not None:
            app.setProperty('snipaste_config', cfg)
        # 应用级过滤：覆盖 set_rows 动态新建的子控件，避免拖拽中途失效
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self)

    def place(self, dock):
        """默认：底边贴左下角显示区上边缘、左边与显示区对齐；
        若已拖拽，则按保存的屏幕逻辑比例定位，跨电脑完全一致。"""
        if getattr(self, '_drag_start', None) is not None:
            return
        g = _hover_screen_geometry(self)
        rx = self.cfg.get('hover_pos_ratio_x')
        ry = self.cfg.get('hover_pos_ratio_y')
        if isinstance(rx, (int, float)) and isinstance(ry, (int, float)):
            x = g.left() + round(float(rx) * g.width())
            y = g.top() + round(float(ry) * g.height())
        else:
            right_side = str(self.cfg.get('taskbar_side', 'left')) == 'right'
            x = (dock.x() + dock.width() - self.width() if right_side
                 else dock.x())
            bottom = g.bottom() - _logical_taskbar_height(self)
            y = bottom - self.height()
        x = max(g.left(), min(x, g.right() - self.width()))
        y = max(g.top(), min(y, g.bottom() - self.height()))
        self.move(x, y)

    def eventFilter(self, obj, event):
        if obj is not self and not (isinstance(obj, QWidget)
                                    and self.isAncestorOf(obj)):
            return False
        if isinstance(obj, QScrollBar):
            return False
        t = event.type()
        if t == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if obj is self or isinstance(obj, QWidget):
                # 抓取鼠标：拖动时即使光标短暂离开浮窗也持续收到移动事件
                try:
                    self.grabMouse()
                except Exception:
                    pass
                self.raise_()
                self._drag_start = event.globalPosition().toPoint()
                self._drag_origin = self.pos()
                self._drag_moved = False
                return True
        elif t == QEvent.MouseMove and self._drag_start is not None:
            delta = event.globalPosition().toPoint() - self._drag_start
            if delta.manhattanLength() > 3:
                self._drag_moved = True
                g = _hover_screen_geometry(self)
                x = max(g.left(), min(self._drag_origin.x() + delta.x(),
                                      g.right() - self.width()))
                y = max(g.top(), min(self._drag_origin.y() + delta.y(),
                                     g.bottom() - self.height()))
                self.move(x, y)
            return True
        elif t == QEvent.MouseButtonRelease and self._drag_start is not None:
            if self._drag_moved:
                _save_hover_ratio(self)
            try:
                self.releaseMouse()
            except Exception:
                pass
            self._drag_start = None
            self._drag_origin = None
            self._drag_moved = False
            return True
        return super(hp.HoverQuotePopup, self).eventFilter(obj, event)

    hp.HoverQuotePopup.__init__ = popup_init
    hp.HoverQuotePopup.place = place
    hp.HoverQuotePopup.eventFilter = eventFilter

    # 拖动期间禁止任务栏定时隐藏/重新定位浮窗，避免「拖着拖着停住」
    import app.taskbar_dock as dock_mod
    orig_tick = dock_mod.TaskbarDock._hover_tick
    orig_place_hover = dock_mod.TaskbarDock._place_hover

    def hover_tick(self):
        p = getattr(self, 'hover_popup', None)
        if p is not None and getattr(p, '_drag_start', None) is not None:
            return
        return orig_tick(self)

    def place_hover(self):
        p = getattr(self, 'hover_popup', None)
        if p is not None and getattr(p, '_drag_start', None) is not None:
            return
        return orig_place_hover(self)

    dock_mod.TaskbarDock._hover_tick = hover_tick
    dock_mod.TaskbarDock._place_hover = place_hover


# ---------------------------------------------------------------------------
# 问题 3：删除 ＋框选 / －框选，折叠面板改为点击固定展开第三行
# ---------------------------------------------------------------------------
def patch_capture():
    import app.capture as cap

    # --- 移除 grow / shrink；在马赛克右侧增加「文字」按钮 ---
    cap.BUTTON_IDS = [
        'rect', 'ellipse', 'arrow', 'pen', 'mosaic', 'text', 'undo',
        'clear', 'save', 'finish', 'cancel',
    ]
    cap.BUTTON_LABELS = dict(cap.BUTTON_LABELS)
    cap.BUTTON_LABELS.pop('grow', None)
    cap.BUTTON_LABELS.pop('shrink', None)
    cap.BUTTON_LABELS['text'] = '文字'

    def _button_specs(self):
        return {
            'rect': ('tool', 'rect', '矩形标注'),
            'ellipse': ('tool', 'ellipse', '椭圆标注'),
            'arrow': ('tool', 'arrow', '箭头标注'),
            'pen': ('tool', 'pen', '涂改 / 自由画笔'),
            'mosaic': ('tool', 'mosaic', '马赛克'),
            'text': ('tool', 'text', '文字标注（快捷键 T；在截图画布内直接输入，回车/失焦保存，随截图一起复制）'),
            'undo': ('fn', self.undo, '撤销 Ctrl+Z；重做 Ctrl+Y / Ctrl+Shift+Z'),
            'clear': ('fn', self.clear_items, '清空所有标注'),
            'save': ('act', 'save', '保存 Ctrl+S'),
            'finish': ('act', 'finish', '完成：复制到剪贴板（Enter / 双击）'),
            'cancel': ('act', 'cancel', '取消 Esc'),
        }

    def _build_toolbar(self):
        specs = self._button_specs()
        folded = set(self.cfg.get('toolbar_folded') or [])
        main_ids = [i for i in cap.BUTTON_IDS if i not in folded]
        over_ids = [i for i in cap.BUTTON_IDS if i in folded]
        if not main_ids:
            main_ids = ['rect', 'finish']

        self.bar = QWidget(self)
        self.bar.setObjectName('captureBar')
        self.bar.setStyleSheet(self.BAR_QSS)

        # 点击切换展开/收起，不再使用 hover 信号与定时器
        self.btn_more = QToolButton(self.bar)
        self.btn_more.setObjectName('moreBtn')
        self.btn_more.setText('»')
        self.btn_more.setToolTip('点击展开 / 收起更多工具')
        self.btn_more.clicked.connect(self._toggle_overflow)

        self.tool_buttons = self._two_row_grid(
            self.bar, specs, main_ids, self.btn_more)
        for k, b in self.tool_buttons.items():
            b.setChecked(k == self.tool)
        self.bar.adjustSize()
        self.bar.hide()

        self.overflow = QWidget(self)
        self.overflow.setObjectName('overflowBar')
        self.overflow.setStyleSheet(self.BAR_QSS)
        self._two_row_grid(self.overflow, specs, over_ids)
        self.overflow.adjustSize()
        self.overflow.hide()

        self._build_style_bar()
        self._sync_bar_widths()

    def _toggle_overflow(self):
        """点击 »：固定展开第三行菜单栏；再次点击收起。"""
        if not self.overflow.isHidden():
            self.overflow.hide()
        else:
            self._place_overflow()
            self.overflow.show()
            self.overflow.raise_()
        self._sync_bar_widths()
        self._place_toolbar()

    def _show_overflow(self):
        self._toggle_overflow()

    def _check_hover(self):
        # 不再由鼠标悬停/定时器自动收起
        return None

    def _place_overflow(self):
        """折叠面板固定在主工具条（及样式条）正下方，成为第三行。"""
        if self.bar.isHidden():
            return
        base_y = self.bar.y() + self.bar.height() + 4
        if not self.style_bar.isHidden():
            base_y = self.style_bar.y() + self.style_bar.height() + 4
        x = max(0, min(self.bar.x(),
                       self.width() - self.overflow.width()))
        y = max(0, min(base_y,
                       self.height() - self.overflow.height()))
        self.overflow.move(x, y)

    def _place_toolbar(self):
        if self.selection.isNull():
            self.bar.hide()
            self.style_bar.hide()
            self.overflow.hide()
            return
        r = self.selection
        show_style = self.tool in cap.STYLE_TOOLS
        total_h = self.bar.height()
        if show_style:
            total_h += 4 + self.style_bar.height()
        if not self.overflow.isHidden():
            total_h += 4 + self.overflow.height()

        y = r.bottom() + 8
        if y + total_h > self.height():
            y = max(0, r.top() - total_h - 8)

        max_w = self.bar.width()
        x = max(0, min(r.right() - max_w, self.width() - max_w))
        self.bar.move(x, y)
        self.bar.show()

        if show_style:
            self.style_bar.move(x, y + self.bar.height() + 4)
            self.style_bar.show()
        else:
            self.style_bar.hide()

        if not self.overflow.isHidden():
            self._place_overflow()

    # --- 标注样式条：5 色 + 自定义 + 右侧实时取色区域 ---
    def _build_style_bar(self):
        sb = QWidget(self)
        sb.setObjectName('annotationStyleBar')
        sb.setStyleSheet(self.BAR_QSS)
        v = QVBoxLayout(sb)
        v.setContentsMargins(5, 2, 5, 2)
        v.setSpacing(2)

        hc = QHBoxLayout()
        hc.setSpacing(3)
        lb_c = QLabel('颜色')
        lb_c.setObjectName('styleLabel')
        hc.addWidget(lb_c)
        self.color_buttons = {}
        cgrp = QButtonGroup(self)
        cgrp.setExclusive(True)
        # 默认只给出 5 个颜色选项
        colors = list(self.cfg.get('annotation_colors') or [])[:5]
        for col in colors:
            col = str(col)
            b = QToolButton(sb)
            b.setObjectName('colorSwatch')
            b.setCheckable(True)
            b.setStyleSheet('background:%s;' % col)
            b.setToolTip('标注颜色 %s' % col)
            b.clicked.connect(lambda _checked=False, c=col:
                              self._set_annotation_color(c))
            cgrp.addButton(b)
            hc.addWidget(b)
            self.color_buttons[col.lower()] = b
        bc = QToolButton(sb)
        bc.setText('自定义...')
        bc.setObjectName('widthBtn')
        bc.setToolTip('自定义标注颜色（快捷键 C）')
        bc.clicked.connect(self._pick_color)
        hc.addWidget(bc)
        hc.addStretch()

        # 右侧实时取色区域：鼠标移到哪里就显示哪里底色，右键锁定并可点击应用
        picker = QToolButton(sb)
        picker.setObjectName('liveColorPicker')
        picker.setText('取色')
        picker.setToolTip('鼠标移动自动取色；在截图区域任意处右键固定该处颜色，左键单击「已固定」即可用该颜色框选矩形、椭圆、文字等标注')
        picker.setCheckable(True)
        picker.setContextMenuPolicy(Qt.CustomContextMenu)
        picker.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        picker.setMinimumWidth(110)
        picker.setMaximumHeight(22)
        self.color_picker = picker
        self._live_color = None
        self._locked_color = None
        picker.customContextMenuRequested.connect(self._lock_live_color)
        picker.clicked.connect(self._apply_locked_color)
        hc.addWidget(picker, 1)

        code = QLabel('')
        code.setObjectName('pickedColorCode')
        code.setAlignment(Qt.AlignVCenter | Qt.AlignLeft)
        code.setFixedWidth(78)
        code.setFixedHeight(20)
        code.setStyleSheet(
            'QLabel#pickedColorCode{color:#FFFFFF;font-weight:600;'
            'font-size:11px;background:transparent;}')
        f = QFont('Microsoft YaHei UI', 8)
        code.setFont(f)
        self.lb_picked_code = code
        hc.addWidget(code)
        v.addLayout(hc)

        hw = QHBoxLayout()
        hw.setSpacing(3)
        lb_w = QLabel('粗细')
        lb_w.setObjectName('styleLabel')
        hw.addWidget(lb_w)
        self.width_buttons = {}
        wgrp = QButtonGroup(self)
        wgrp.setExclusive(True)
        widths = list(self.cfg.get('annotation_widths') or [1, 3, 6])
        names = ('细', '中', '粗')[:len(widths)]
        for i, w in enumerate(widths):
            b = QToolButton(sb)
            b.setObjectName('widthBtn')
            b.setText(names[i] if i < len(names) else '%d' % int(w))
            b.setToolTip('%d px' % int(w))
            b.clicked.connect(lambda _checked=False, v=int(w):
                              self._set_annotation_width(v))
            wgrp.addButton(b)
            hw.addWidget(b)
            self.width_buttons[int(w)] = b
        self.btn_solid = QToolButton(sb)
        self.btn_solid.setObjectName('solidBtn')
        self.btn_solid.setText('■ 实心')
        self.btn_solid.setCheckable(True)
        self.btn_solid.setToolTip('实心填充矩形 / 椭圆（再次点击取消）')
        self.btn_solid.toggled.connect(self._set_filled)
        hw.addWidget(self.btn_solid)
        self._sep(hw)
        sl = QSlider(Qt.Horizontal, sb)
        sl.setObjectName('widthSlider')
        sl.setRange(1, 15)
        sl.setTracking(True)
        sl.setToolTip('拖动圆圈设定 1 - 15 px 粗细')
        sl.valueChanged.connect(self._set_annotation_width)
        self.width_slider = sl
        hw.addWidget(sl)
        lb_v = QLabel('3 px')
        lb_v.setObjectName('styleValue')
        self.lb_style_width = lb_v
        hw.addWidget(lb_v)
        hw.addStretch()
        v.addLayout(hw)

        self.style_bar = sb
        sb.adjustSize()
        sb.hide()
        self._update_style_bar()

    def _update_picker_visual(self):
        picker = getattr(self, 'color_picker', None)
        if picker is None:
            return
        col = getattr(self, '_locked_color', None) or getattr(self, '_live_color', None)
        if not col:
            return
        locked = bool(getattr(self, '_locked_color', None))
        border = '#FFFFFF' if locked else '#8A8F98'
        picker.setStyleSheet(
            'QToolButton#liveColorPicker{background:%s;border:2px solid %s;'
            'border-radius:4px;color:%s;font-size:11px;font-weight:600;'
            'padding:2px 6px;}'
            % (col, border, '#FFFFFF' if locked else '#E8EAED'))
        picker.setText('已固定' if locked else '取色')
        picker.setToolTip(
            '已固定 %s，左键应用；在截图区域任意处右键可重新固定该处颜色' % col.upper()
            if locked else '鼠标移动自动取色（当前 %s）；在截图区域任意处右键固定颜色' % col.upper())
        code = getattr(self, 'lb_picked_code', None)
        if code is not None:
            code.setText(col.upper() if locked else '')

    def _sample_color_at(self, pos):
        """按遮罩逻辑坐标从底图物理像素取色。"""
        dpr = getattr(self, 'dpr', 1.0)
        img = self.base_img
        x = max(0, min(img.width() - 1, round(pos.x() * dpr)))
        y = max(0, min(img.height() - 1, round(pos.y() * dpr)))
        return img.pixelColor(x, y).name().upper()

    def _update_live_color(self):
        """按当前鼠标位置从底图物理像素取色；固定后不再随鼠标变化。"""
        if not self.isVisible() or getattr(self, '_locked_color', None):
            return
        pos = self.mapFromGlobal(QCursor.pos())
        if not self.rect().contains(pos):
            return
        col = self._sample_color_at(pos)
        if col != getattr(self, '_live_color', None):
            self._live_color = col
            if not getattr(self, '_locked_color', None):
                self._update_picker_visual()

    def _lock_live_color(self, _pos=None, global_pos=None):
        """在截图区域任意处点击右键：取该处颜色并固定取色区域与色值。"""
        gp = global_pos if global_pos is not None else QCursor.pos()
        pos = self.mapFromGlobal(gp)
        if not self.rect().contains(pos):
            self._update_live_color()
            col = getattr(self, '_live_color', None)
            if not col:
                return
        else:
            col = self._sample_color_at(pos)
        self._live_color = col
        self._locked_color = col
        self._update_picker_visual()

    def _apply_locked_color(self, _checked=False):
        col = getattr(self, '_locked_color', None)
        if not col:
            return
        self._set_annotation_color(col)
        picker = getattr(self, 'color_picker', None)
        if picker is not None:
            picker.setChecked(True)
        # 若当前不是标注工具（如移动/重新框选），自动切回矩形，
        # 保证左键单击「已固定」后即可用该颜色框选矩形、椭圆、文字等
        if getattr(self, 'tool', None) not in cap.STYLE_TOOLS:
            self._set_tool('rect')
        self._update_picker_visual()
        self.update()

    def _init_color_timer(self):
        self._color_timer = QTimer(self)
        self._color_timer.setInterval(60)
        self._color_timer.timeout.connect(self._update_live_color)
        self._color_timer.start()

    def _pick_color(self):
        """自定义颜色：独立置顶对话框，避免被全屏置顶截图遮罩压在底层。"""
        initial = QColor(getattr(self, 'color', PRESET_ANNOTATION_COLORS[0]))
        dlg = QColorDialog(initial)
        dlg.setWindowTitle('标注颜色')
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowStaysOnTopHint)
        dlg.raise_()
        dlg.activateWindow()
        try:
            if dlg.exec() == QColorDialog.Accepted:
                c = dlg.selectedColor()
                if c.isValid():
                    self._set_annotation_color(c.name())
        finally:
            dlg.deleteLater()

    orig_new_item = cap.CaptureOverlay._new_item
    orig_check_esc = cap.CaptureOverlay._check_esc
    orig_set_tool = cap.CaptureOverlay._set_tool
    orig_do_action = cap.CaptureOverlay._do_action
    orig_key_press = cap.CaptureOverlay.keyPressEvent

    class _InlineTextEditor(QPlainTextEdit):
        """微信截图风格：在截图画布上就地输入文字，回车 / 失焦即提交为标注。"""

        def __init__(self, overlay, pos, color, size):
            super().__init__(overlay)
            self.overlay = overlay
            self._text_color = QColor(color)
            self._size = max(10, int(size))
            self._committed = False
            self._cancelled = False
            self.setObjectName('inlineTextEditor')
            self.setFrameShape(QFrame.NoFrame)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            self.setLineWrapMode(QPlainTextEdit.NoWrap)
            f = QFont(UI_FONT_FAMILY, self._size)
            self.setFont(f)
            self.setStyleSheet(
                'QPlainTextEdit#inlineTextEditor{background:transparent;'
                'border:1px dashed #FFFFFF;border-radius:2px;'
                'color:%s;padding:0px;margin:0px;'
                'selection-background-color:#4D90FE;}'
                % self._text_color.name())
            self.setPlaceholderText('输入文字')
            self.setFocusPolicy(Qt.StrongFocus)
            self.move(pos)
            self._auto_resize()
            self.textChanged.connect(self._auto_resize)
            self.show()
            self.raise_()
            self.setFocus()

        def _auto_resize(self):
            fm = QFontMetrics(self.font())
            lines = self.toPlainText().split('\n') or ['']
            need_w = max(fm.horizontalAdvance(s) for s in lines) + 18
            sel = self.overlay.selection
            max_w = max(90, sel.right() - self.x() + 16)
            w = max(90, min(need_w, max_w))
            h = max(fm.height() + 10, len(lines) * (fm.height() + 2) + 10)
            self.setFixedSize(w, h)

        def _discard(self):
            self._committed = True
            self.hide()
            self.deleteLater()
            if getattr(self.overlay, '_text_editor', None) is self:
                self.overlay._text_editor = None

        def commit(self):
            if self._committed or self._cancelled:
                return
            txt = self.toPlainText().strip('\n')
            ov = self.overlay
            if txt.strip():
                item = {
                    'type': 'text',
                    'a': QPoint(self.x(), self.y()),
                    'text': txt,
                    'color': self._text_color.name(),
                    'width': ov.pen_width,
                    'size': self._size,
                    'font': UI_FONT_FAMILY,
                }
                self._discard()
                ov.items.append(item)
                ov.redo_items.clear()
                ov._render_annotations()
                ov.update()
            else:
                self._discard()

        def keyPressEvent(self, e):
            if e.key() == Qt.Key_Escape:
                self._cancelled = True
                self._discard()
                e.accept()
                return
            if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not (
                    e.modifiers() & Qt.ShiftModifier):
                self.commit()
                e.accept()
                return
            super().keyPressEvent(e)

        def focusOutEvent(self, e):
            super().focusOutEvent(e)
            if not self._committed and not self._cancelled:
                self.commit()

    def _start_inline_text(self, pos):
        prev = getattr(self, '_text_editor', None)
        if prev is not None:
            prev.commit()
        size = max(10, int(self.pen_width) * 4)
        ed = _InlineTextEditor(self, pos, self.color.name(), size)
        self._text_editor = ed
        self._mode = 'idle'
        self.raise_()
        self.activateWindow()
        ed.setFocus()
        self.update()

    def _new_item(self, pos):
        """文字已改为画布内实时输入，不再弹出任何模态对话框。"""
        if getattr(self, 'tool', None) == 'text':
            return None
        return orig_new_item(self, pos)

    class _CaptureRightClickFilter(QObject):
        """覆盖截图遮罩及其工具栏子控件：任意处右键都固定取色区域。"""

        def __init__(self, overlay):
            super().__init__(overlay)
            self.overlay = overlay

        def eventFilter(self, obj, event):
            if event.type() == QEvent.MouseButtonPress and event.button() == Qt.RightButton:
                ov = self.overlay
                if obj is ov or (isinstance(obj, QWidget) and ov.isAncestorOf(obj)):
                    ov._lock_live_color(global_pos=event.globalPosition().toPoint())
                    return True
            return False

    def mouse_press(self, e):
        if e.button() == Qt.RightButton:
            self._lock_live_color(global_pos=e.globalPosition().toPoint())
            return
        ed = getattr(self, '_text_editor', None)
        if ed is not None:
            # 点击画布其他位置：先提交当前文字，不立即再新建输入框
            ed.commit()
            return
        if e.button() == Qt.LeftButton and getattr(self, 'tool', None) == 'text':
            pos = e.position().toPoint()
            if not (e.modifiers() & Qt.ShiftModifier) and not self.selection.isNull() \
                    and self.selection.contains(pos) \
                    and not any(w.isVisible() and w.geometry().contains(pos)
                                for w in (self.bar, self.style_bar, self.overflow)):
                self._start_inline_text(pos)
                return
        return orig_mouse_press(self, e)

    def _check_esc(self):
        # 文字编辑中按 Esc 只取消文字，不关闭整个截图界面
        if getattr(self, '_text_editor', None) is not None:
            return
        return orig_check_esc(self)

    def _set_tool(self, key):
        ed = getattr(self, '_text_editor', None)
        if ed is not None:
            ed.commit()
        return orig_set_tool(self, key)

    def _do_action(self, act):
        ed = getattr(self, '_text_editor', None)
        if ed is not None:
            ed.commit()
        return orig_do_action(self, act)

    def key_press(self, e):
        if getattr(self, '_text_editor', None) is not None and e.key() in (
                Qt.Key_Return, Qt.Key_Enter):
            self._text_editor.commit()
            return
        if getattr(self, '_text_editor', None) is not None and e.key() == Qt.Key_Escape:
            self._text_editor._cancelled = True
            self._text_editor._discard()
            return
        return orig_key_press(self, e)

    cap.CaptureOverlay._button_specs = _button_specs
    cap.CaptureOverlay._build_toolbar = _build_toolbar
    cap.CaptureOverlay._build_style_bar = _build_style_bar
    cap.CaptureOverlay._update_picker_visual = _update_picker_visual
    cap.CaptureOverlay._sample_color_at = _sample_color_at
    cap.CaptureOverlay._update_live_color = _update_live_color
    cap.CaptureOverlay._lock_live_color = _lock_live_color
    cap.CaptureOverlay._apply_locked_color = _apply_locked_color
    cap.CaptureOverlay._init_color_timer = _init_color_timer
    cap.CaptureOverlay._pick_color = _pick_color
    cap.CaptureOverlay._new_item = _new_item
    cap.CaptureOverlay._check_esc = _check_esc
    cap.CaptureOverlay._set_tool = _set_tool
    cap.CaptureOverlay._do_action = _do_action
    cap.CaptureOverlay.keyPressEvent = key_press
    cap.CaptureOverlay._start_inline_text = _start_inline_text
    cap.CaptureOverlay._InlineTextEditor = _InlineTextEditor
    cap.CaptureOverlay._toggle_overflow = _toggle_overflow
    cap.CaptureOverlay._show_overflow = _show_overflow
    cap.CaptureOverlay._check_hover = _check_hover
    cap.CaptureOverlay._place_overflow = _place_overflow
    cap.CaptureOverlay._place_toolbar = _place_toolbar

    # --- 问题 4：物理像素抓屏 + devicePixelRatio，杜绝高分屏模糊 ---
    orig_grab_desktop = cap.grab_desktop

    def grab_desktop(virtual_geometry):
        global LAST_GRAB_DPR
        from PIL import ImageGrab
        im = ImageGrab.grab(all_screens=True)
        if im.mode != 'RGB':
            im = im.convert('RGB')
        data = im.tobytes()
        qimg = QImage(data, im.width, im.height, im.width * 3,
                      QImage.Format_RGB888).copy()
        pix = QPixmap.fromImage(qimg)
        vw = max(1, virtual_geometry.width())
        vh = max(1, virtual_geometry.height())
        dpr = max(im.width / vw, im.height / vh)
        # 归一化常见 DPI 比例，避免浮点误差累积
        for candidate in (1.0, 1.25, 1.5, 1.75, 2.0, 2.5, 3.0):
            if abs(dpr - candidate) < 0.03:
                dpr = candidate
                break
        pix.setDevicePixelRatio(dpr)
        LAST_GRAB_DPR = dpr
        return pix

    cap.grab_desktop = grab_desktop

    orig_init = cap.CaptureOverlay.__init__

    def overlay_init(self, cfg, virtual_geometry):
        orig_init(self, cfg, virtual_geometry)
        self.dpr = LAST_GRAB_DPR
        if self.dpr != 1.0:
            # 标注层改为物理像素尺寸，绘制时缩放 dpr 保持逻辑坐标
            self.annotation = QImage(
                max(1, round(self.width() * self.dpr)),
                max(1, round(self.height() * self.dpr)),
                QImage.Format_ARGB32)
            self.annotation.fill(Qt.transparent)
            self.mosaic_src = self._make_mosaic_source()
        self._text_editor = None
        self._init_color_timer()
        self._right_click_filter = _CaptureRightClickFilter(self)
        app = QApplication.instance()
        if app is not None:
            app.installEventFilter(self._right_click_filter)

    orig_close_event = cap.CaptureOverlay.closeEvent

    def close_event(self, e):
        timer = getattr(self, '_color_timer', None)
        if timer is not None:
            timer.stop()
        ed = getattr(self, '_text_editor', None)
        if ed is not None:
            ed._cancelled = True
            ed._discard()
        app = QApplication.instance()
        flt = getattr(self, '_right_click_filter', None)
        if app is not None and flt is not None:
            try:
                app.removeEventFilter(flt)
            except Exception:
                pass
            self._right_click_filter = None
        return orig_close_event(self, e)

    orig_mouse_move = cap.CaptureOverlay.mouseMoveEvent
    orig_mouse_press = cap.CaptureOverlay.mousePressEvent

    def mouse_move(self, e):
        orig_mouse_move(self, e)
        self._update_live_color()

    cap.CaptureOverlay.__init__ = overlay_init
    cap.CaptureOverlay.closeEvent = close_event
    cap.CaptureOverlay.mouseMoveEvent = mouse_move
    cap.CaptureOverlay.mousePressEvent = mouse_press

    def _make_mosaic_source(self):
        dpr = getattr(self, 'dpr', 1.0)
        img = self.base.toImage().convertToFormat(QImage.Format_ARGB32)
        # 关键：base.toImage() 会继承 QPixmap 的 devicePixelRatio，
        # 若保留 dpr，QPainter 在合成蒙版时会再次缩放导致马赛克完全失效。
        img.setDevicePixelRatio(1.0)
        b = max(2, int(self.mosaic_block * dpr))
        small = img.scaled(
            max(1, img.width() // b), max(1, img.height() // b),
            Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        small.setDevicePixelRatio(1.0)
        out = small.scaled(img.size(), Qt.IgnoreAspectRatio,
                           Qt.FastTransformation)
        out.setDevicePixelRatio(1.0)
        return out

    def _draw_arrow(self, p, a, b):
        """终点 b 为箭头尖端，箭头朝 a -> b 外侧方向（微信风格实心箭头）。"""
        import math
        dx, dy = b.x() - a.x(), b.y() - a.y()
        dist = math.hypot(dx, dy)
        if dist < 1:
            return
        ang = math.atan2(dy, dx)
        head = min(18.0, max(9.0, dist * 0.35))
        spread = 0.45
        p.drawLine(QPointF(a), QPointF(b))
        w1 = QPointF(b.x() - head * math.cos(ang - spread),
                     b.y() - head * math.sin(ang - spread))
        w2 = QPointF(b.x() - head * math.cos(ang + spread),
                     b.y() - head * math.sin(ang + spread))
        old_brush = p.brush()
        p.setBrush(QBrush(p.pen().color()))
        p.drawPolygon(QPolygonF([QPointF(b), w1, w2]))
        p.setBrush(old_brush)

    def _render_annotations(self):
        dpr = getattr(self, 'dpr', 1.0)
        self.annotation.fill(Qt.transparent)
        p = QPainter(self.annotation)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(dpr, dpr)
        for it in self.items:
            typ = it.get('type')
            if typ == 'mosaic':
                self._paint_mosaic(p, it)
                continue
            p.setPen(QPen(QColor(it.get('color', '#E94242')),
                          it.get('width', 3), Qt.SolidLine,
                          Qt.RoundCap, Qt.RoundJoin))
            p.setBrush(QBrush(Qt.NoBrush) if not it.get('filled', False)
                       else QBrush(QColor(it.get('color', '#E94242'))))
            if typ == 'pen':
                pts = it.get('points', [])
                if len(pts) == 1:
                    p.drawPoint(pts[0])
                elif len(pts) > 1:
                    p.drawPolyline(QPolygonF([QPointF(x) for x in pts]))
            elif typ == 'rect':
                a, b = it['a'], it['b']
                p.drawRect(QRect(a, b).normalized())
            elif typ == 'ellipse':
                a, b = it['a'], it['b']
                p.drawEllipse(QRect(a, b).normalized())
            elif typ == 'arrow':
                self._draw_arrow(p, it['a'], it['b'])
            elif typ == 'text':
                size = max(8, int(it.get('size', 14)))
                f = QFont(it.get('font', UI_FONT_FAMILY), size)
                p.setFont(f)
                p.setBrush(Qt.NoBrush)
                fm = QFontMetrics(f)
                lh = fm.height() + 2
                ax, ay = it['a'].x() + 2, it['a'].y()
                lines = str(it['text']).split('\n')
                # 轻微阴影保证任意底色上文字清晰可读，并随截图一起导出
                p.setPen(QPen(QColor(0, 0, 0, 90), 1))
                for i, line in enumerate(lines):
                    p.drawText(QPointF(ax + 1, ay + fm.ascent() + i * lh + 1), line)
                p.setPen(QPen(QColor(it.get('color', '#E94242')), 1))
                for i, line in enumerate(lines):
                    p.drawText(QPointF(ax, ay + fm.ascent() + i * lh), line)
        p.end()

    def _paint_mosaic(self, p, it):
        dpr = getattr(self, 'dpr', 1.0)
        mask = QImage(self.annotation.size(), QImage.Format_ARGB32)
        mask.setDevicePixelRatio(1.0)
        mask.fill(Qt.transparent)
        mp = QPainter(mask)
        mp.setPen(QPen(Qt.white, it.get('width', 3) * dpr,
                       Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        pts = it.get('points', [])
        if len(pts) == 1:
            mp.drawPoint(QPointF(pts[0].x() * dpr, pts[0].y() * dpr))
        elif len(pts) > 1:
            mp.drawPolyline(QPolygonF(
                [QPointF(x.x() * dpr, x.y() * dpr) for x in pts]))
        mp.end()
        tmp = self.mosaic_src.copy()
        tmp.setDevicePixelRatio(1.0)
        tp = QPainter(tmp)
        tp.setCompositionMode(QPainter.CompositionMode_DestinationIn)
        tp.drawImage(0, 0, mask)
        tp.end()
        p.save()
        p.resetTransform()
        p.drawImage(QRect(0, 0, self.annotation.width(),
                          self.annotation.height()), tmp,
                    QRect(0, 0, tmp.width(), tmp.height()))
        p.restore()

    def paintEvent(self, e):
        dpr = getattr(self, 'dpr', 1.0)
        p = QPainter(self)
        bw, bh = self.base.width(), self.base.height()
        aw, ah = self.annotation.width(), self.annotation.height()
        p.drawPixmap(QRect(0, 0, self.width(), self.height()),
                     self.base, QRect(0, 0, bw, bh))
        if not self.selection.isNull():
            r = self.selection
            p.fillRect(QRect(0, 0, self.width(), r.top()), self.dim)
            p.fillRect(QRect(0, r.bottom() + 1, self.width(),
                             self.height() - r.bottom() - 1), self.dim)
            p.fillRect(QRect(0, r.top(), r.left(), r.height()), self.dim)
            p.fillRect(QRect(r.right() + 1, r.top(),
                             self.width() - r.right() - 1, r.height()), self.dim)
            p.save()
            p.setClipRect(r)
            # 底图已在上面整幅 1:1 绘制一次；选区内不再重复 drawPixmap，
            # 避免高 DPI 下 round(r * dpr) 与整幅映射产生亚像素错位（底图漂移）。
            p.drawImage(QRect(0, 0, self.width(), self.height()),
                        self.annotation, QRect(0, 0, aw, ah))
            if self._draft:
                self._draw_draft(p)
            p.restore()
            pen = QPen(QColor('#4D90FE'), 1, Qt.SolidLine)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawRect(r.adjusted(0, 0, -1, -1))
            p.setBrush(QBrush(QColor('#FFFFFF')))
            p.setPen(QPen(QColor('#4D90FE'), 1))
            for x, y in self._handles():
                p.drawRect(QRect(x - 3, y - 3, 6, 6))
            label = '%d × %d' % (r.width(), r.height())
            fm = QFontMetrics(QFont())
            tw = fm.horizontalAdvance(label) + 10
            ty = r.top() - 22 if r.top() > 24 else r.bottom() + 4
            p.fillRect(QRect(r.left(), ty, tw, 18),
                       QColor(20, 22, 25, 210))
            p.setPen(QColor('#E8EAED'))
            p.drawText(QRect(r.left() + 5, ty, tw, 18),
                       Qt.AlignVCenter, label)
        else:
            p.fillRect(self.rect(), self.dim)
            self._draw_guide_lines(p)
        if self._mode == 'selecting':
            self._draw_magnifier(p)
        p.end()

    def result_pixmap(self):
        dpr = getattr(self, 'dpr', 1.0)
        r = self.selection.intersected(self.rect())
        if r.width() < 1 or r.height() < 1:
            return QPixmap()
        ow = max(1, round(r.width() * dpr))
        oh = max(1, round(r.height() * dpr))
        sx = round(r.x() * dpr)
        sy = round(r.y() * dpr)
        out = QImage(ow, oh, QImage.Format_ARGB32)
        op = QPainter(out)
        op.drawPixmap(QRect(0, 0, ow, oh), self.base, QRect(sx, sy, ow, oh))
        op.drawImage(QRect(0, 0, ow, oh), self.annotation,
                     QRect(sx, sy, ow, oh))
        op.end()
        # 结果保持物理像素 1:1，但携带 dpr：Qt 侧的逻辑尺寸恰好等于框选范围，
        # 贴图窗口按逻辑尺寸显示即可做到「同等大小 + 清晰度一致」。
        global LAST_CAPTURE_PIX, LAST_CAPTURE_POS
        vg = getattr(self, 'vgeo', None)
        LAST_CAPTURE_POS = ((vg.left() + r.x(), vg.top() + r.y())
                            if vg is not None else (r.x(), r.y()))
        # 超清档位：Lanczos 高质量重采样 + 轻度锐化，消除高分屏缩放发虚。
        quality = str(self.cfg.get('capture_quality',
                                    CAPTURE_QUALITY_DEFAULT)).lower()
        target = QUALITY_LONG_EDGE.get(quality, 0)
        scale = 1.0
        if target and max(ow, oh) < target:
            scale = target / max(1, max(ow, oh))
        ss = dpr * scale
        if scale > 1.0001:
            from PIL import Image, ImageFilter
            im = Image.frombytes('RGBA', (ow, oh), bytes(out.constBits()),
                                 'raw', 'BGRA')
            tw, th = max(1, round(ow * scale)), max(1, round(oh * scale))
            im = im.resize((tw, th), Image.Resampling.LANCZOS)
            im = im.filter(ImageFilter.UnsharpMask(radius=0.8, percent=55,
                                                    threshold=2))
            hi = QImage(im.tobytes(), tw, th, tw * 4,
                        QImage.Format_RGBA8888).copy()
            hi.setDevicePixelRatio(ss)
            LAST_CAPTURE_PIX = (tw, th, ss)
            return QPixmap.fromImage(hi)
        out.setDevicePixelRatio(dpr)
        LAST_CAPTURE_PIX = (ow, oh, dpr)
        return QPixmap.fromImage(out)

    def _draw_magnifier(self, p):
        dpr = getattr(self, 'dpr', 1.0)
        z = self.zoom
        src = 18
        box = src * z
        pos = self._cursor_pos
        x = pos.x() + 22
        y = pos.y() + 22
        if x + box > self.width():
            x = pos.x() - box - 22
        if y + box + 24 > self.height():
            y = pos.y() - box - 46
        x, y = max(0, x), max(0, y)
        img = self.base_img
        ss = max(1, round(src * dpr))
        cx = round(pos.x() * dpr)
        cy = round(pos.y() * dpr)
        sx = max(0, min(img.width() - ss, cx - ss // 2))
        sy = max(0, min(img.height() - ss, cy - ss // 2))
        crop = img.copy(sx, sy, ss, ss).scaled(
            box, box, Qt.KeepAspectRatio, Qt.FastTransformation)
        p.save()
        p.setPen(QPen(QColor('#FFFFFF'), 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(QRect(x, y, box, box))
        p.drawImage(QRect(x, y, box, box), crop)
        p.setPen(QPen(QColor('#202040', 64, 64, 180), 1))
        cz = box // 2
        p.drawLine(x + cz, y, x + cz, y + box)
        p.drawLine(x, y + cz, x + box, y + cz)
        c = img.pixelColor(cx, cy) if img.valid(cx, cy) else QColor()
        info = '(%d, %d)  RGB(%d,%d,%d)  %dx' % (
            self.vgeo.left() + pos.x(), self.vgeo.top() + pos.y(),
            c.red(), c.green(), c.blue(), z)
        p.fillRect(QRect(x, y + box + 1, box, 20), QColor(20, 22, 25, 220))
        p.setPen(QColor('#E8EAED'))
        p.setFont(QFont('', 8))
        p.drawText(QRect(x + 4, y + box + 1, box - 4, 20),
                   Qt.AlignVCenter, info)
        p.restore()

    cap.CaptureOverlay._make_mosaic_source = _make_mosaic_source
    cap.CaptureOverlay._render_annotations = _render_annotations
    cap.CaptureOverlay._paint_mosaic = _paint_mosaic
    cap.CaptureOverlay._draw_arrow = _draw_arrow
    cap.CaptureOverlay._draw_magnifier = _draw_magnifier
    cap.CaptureOverlay.paintEvent = paintEvent
    cap.CaptureOverlay.result_pixmap = result_pixmap


# ---------------------------------------------------------------------------
# 问题 1 / 2 / 5：所有窗口的弹性、不可压缩布局
# ---------------------------------------------------------------------------
_MAX = 16777215


def _true_size_hint_height(w):
    """取得控件真实内容高度（排除自身 minimumHeight 对 sizeHint 的抬升）。"""
    old = w.minimumHeight()
    if old:
        w.setMinimumHeight(0)
    try:
        return w.sizeHint().height()
    finally:
        if old:
            w.setMinimumHeight(old)


def _ensure_height(w, min_h=None, max_h=None):
    """确保控件高度不被父布局压扁，且不设置会裁切内容的高度上限。"""
    if min_h is None:
        min_h = _true_size_hint_height(w)
    if min_h < 1:
        return
    if w.minimumHeight() < min_h:
        w.setMinimumHeight(min_h)
    if max_h is not None and w.maximumHeight() < max_h:
        w.setMaximumHeight(max_h)


def _adapt_layout(widget, depth=0):
    """统一控件尺寸策略：解除固定宽度、禁止垂直压缩、长说明完整换行显示。

    根因：QScrollArea + widgetResizable 会把内部页面的 minimumSizeHint 当作
    可用高度，QLabel(wordWrap) 与 QListWidget 的默认最小高度只有 1 行，
    导致说明文字被裁切、排序列表被压成一个看不见的窄条。
    这里把每个内容控件的最小高度提升到 sizeHint，让页面改由滚动条滚动，
    而不是压缩内部控件；窗口任意缩放都不会遮挡文字与按钮。
    """
    if widget is None or depth > 6:
        return
    # 先处理布局的拉伸策略与表单标签列
    for lay in widget.findChildren(QLayout):
        if isinstance(lay, QFormLayout):
            # 含多行说明的表单：字段名与首行文字顶对齐
            has_multiline = any(
                lay.itemAt(r, QFormLayout.FieldRole)
                and lay.itemAt(r, QFormLayout.FieldRole).widget()
                and isinstance(lay.itemAt(r, QFormLayout.FieldRole).widget(), QLabel)
                and lay.itemAt(r, QFormLayout.FieldRole).widget().wordWrap()
                for r in range(lay.rowCount()))
            lay.setLabelAlignment(
                Qt.AlignLeft | (Qt.AlignTop if has_multiline else Qt.AlignVCenter))
            # 输入框随窗口宽度伸展，标题列保持自然宽度不折叠、不覆盖输入框
            lay.setFieldGrowthPolicy(QFormLayout.ExpandingFieldsGrow)
            if lay.horizontalSpacing() < 10:
                lay.setHorizontalSpacing(12)
            if lay.verticalSpacing() < 5:
                lay.setVerticalSpacing(6)
            for row in range(lay.rowCount()):
                item = lay.itemAt(row, QFormLayout.LabelRole)
                if item and item.widget():
                    lb = item.widget()
                    natural = lb.sizeHint().width()
                    lb.setMinimumWidth(natural)
                    lb.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Fixed)
                    lb.setWordWrap(False)
                    _ensure_height(lb, _true_size_hint_height(lb))
                field = lay.itemAt(row, QFormLayout.FieldRole)
                if field and field.widget():
                    fw = field.widget()
                    if isinstance(fw, (QLineEdit, QComboBox, QSpinBox)):
                        fw.setSizePolicy(QSizePolicy.Expanding,
                                         QSizePolicy.Fixed)
                        _ensure_height(fw)
                    if isinstance(fw, QLabel) and fw.wordWrap():
                        fw.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        elif isinstance(lay, QGridLayout):
            cols = lay.columnCount()
            for c in range(cols):
                if lay.columnStretch(c) <= 0:
                    lay.setColumnStretch(c, 1)

    # 再逐个控件解除固定宽度 / 固定高度与垂直压缩
    name_label = getattr(widget, 'lbl_name', None)
    for w in widget.findChildren(QWidget):
        if w.objectName() in ('colorSwatch', 'liveColorPicker',
                              'pickedColorCode', 'pinPixmapLabel'):
            continue
        if isinstance(w, QLabel):
            txt = w.text() or ''
            if '鼠标移到双箭头上展开' in txt:
                w.setText(txt.replace('鼠标移到双箭头上展开',
                                      '点击最右 » 展开 / 收起'))
                txt = w.text() or ''
            if w is name_label or w.objectName() == 'lbl_name':
                # 命名预览：按当前宽度完整换行显示，高度随行数稳定自适应
                full = getattr(widget, '_namerule_preview_text', '') or txt
                if full != txt:
                    w.setText(full)
                w.setWordWrap(True)
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                w.setTextInteractionFlags(Qt.TextSelectableByMouse)
                _ensure_height(w, _true_size_hint_height(w) + 2, _MAX)
            else:
                is_hint = bool(w.property('hint')) or len(txt) > 26 or '\n' in txt
                if is_hint:
                    w.setWordWrap(True)
                    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                else:
                    w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
                # 说明文字当前宽度下需要几行就给几行，再加 2px 行距余量
                h = _true_size_hint_height(w)
                if is_hint and w.wordWrap():
                    h += 2
                _ensure_height(w, h, _MAX)
        elif isinstance(w, QListWidget):
            # 自定义显示顺序列表固定 150px（约 6 行，内部滚动）；
            # 其余列表允许随面板伸展，永不压缩到内容高度以下
            if w.objectName() == 'lst_hover_order':
                w.setMinimumHeight(150)
                w.setMaximumHeight(150)
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            else:
                need = max(180, _true_size_hint_height(w))
                _ensure_height(w, need, _MAX)
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        elif isinstance(w, (QAbstractButton, QLineEdit, QComboBox, QSpinBox)):
            # 解除 setFixedWidth 造成的挤压：保留原宽作为最小宽度，允许伸展
            compact = bool(w.property('compactButton'))
            maxw = w.maximumWidth()
            minw = w.minimumWidth()
            if 0 < maxw < _MAX and maxw == minw and not compact:
                w.setMinimumWidth(maxw)
                w.setMaximumWidth(_MAX)
            if isinstance(w, (QLineEdit, QComboBox, QSpinBox)):
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            else:
                w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            cmh = w.property('compactMinH') if compact else None
            if isinstance(cmh, (int, float)) and cmh > 0:
                _ensure_height(w, int(cmh), _MAX)
            else:
                _ensure_height(w, w.sizeHint().height() if compact
                               else _true_size_hint_height(w), _MAX)
        elif isinstance(w, QGroupBox):
            w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

    for sa in widget.findChildren(QScrollArea):
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        inner = sa.widget()
        if inner is not None:
            inner.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)


class _UiAdaptiveFilter(QObject):
    """全局窗口缩放适配：覆盖设置、股票管理、悬停浮窗等所有顶层窗口。"""

    def __init__(self, app):
        super().__init__(app)
        self.app = app

    def eventFilter(self, obj, event):
        events = {QEvent.Resize, QEvent.Show, QEvent.FontChange}
        if hasattr(QEvent, 'ApplicationFontChange'):
            events.add(QEvent.ApplicationFontChange)
        if event.type() in events:
            if isinstance(obj, QWidget) and obj.isWindow() and not obj.isHidden():
                if not getattr(obj, '_ui_adapting', False):
                    obj._ui_adapting = True
                    try:
                        _adapt_layout(obj)
                    finally:
                        obj._ui_adapting = False
        return False


def _inject_extra_settings(dlg):
    """在既有设置页表单中追加：截图清晰度档位、纯文字转图片贴图开关。"""
    for g in dlg.findChildren(QGroupBox):
        lay = g.layout()
        if not isinstance(lay, QFormLayout):
            continue
        if g.title() == '截图行为' and getattr(dlg, 'cb_capture_quality', None) is None:
            cb = QComboBox()
            cb.setObjectName('captureQuality')
            cb.addItem('原生 1:1（屏幕物理像素）', 'native')
            cb.addItem('2K 超清（长边 ≥ 2560，锐化）', '2k')
            cb.addItem('4K 超清（长边 ≥ 3840，锐化）', '4k')
            cur = str(dlg.cfg.get('capture_quality', CAPTURE_QUALITY_DEFAULT)).lower()
            idx = cb.findData(cur)
            cb.setCurrentIndex(idx if idx >= 0 else cb.findData(CAPTURE_QUALITY_DEFAULT))
            cb.currentIndexChanged.connect(
                lambda _i, c=cb, d=dlg: d.cfg.set('capture_quality', c.currentData()))
            lay.addRow('截图清晰度', cb)
            dlg.cb_capture_quality = cb
        elif g.title() == '贴图窗口' and getattr(dlg, 'cb_text_to_image', None) is None:
            chk = QCheckBox('复制纯文字时转成白底文字图片贴图（默认关闭）')
            chk.setObjectName('textToImagePin')
            chk.setToolTip('开启后 ALT+S 贴图：剪贴板是纯文字时生成白色背景文字图片，'
                           '并贴在最近一次截图框选区的位置')
            chk.setChecked(bool(dlg.cfg.get('text_to_image_pin', False)))
            chk.toggled.connect(
                lambda v, d=dlg: d.cfg.set('text_to_image_pin', bool(v)))
            lay.addRow('文字转图片', chk)
            dlg.cb_text_to_image = chk


def patch_settings_dialog():
    import app.settings_dialog as sd

    orig_init = sd.SettingsDialog.__init__
    orig_resize = sd.SettingsDialog.resizeEvent
    orig_refresh = sd.SettingsDialog._refresh_namerule_preview
    orig_hover = sd.SettingsDialog._hover
    orig_about = sd.SettingsDialog._about
    orig_set_ann_colors = sd.SettingsDialog._set_annotation_colors
    orig_sync_ann_widgets = sd.SettingsDialog._sync_annotation_widgets

    def set_annotation_colors(self):
        """预设颜色固定 5 个（红黄蓝黑白），支持直接输入十六进制颜色代码替换。"""
        parts = [p.strip() for p in re.split(r'[,;\s]+',
                                             self.ed_ann_colors.text()) if p.strip()]
        cols = []
        for p in parts:
            if not p.startswith('#'):
                p = '#' + p
            if not re.fullmatch(r'#[0-9A-Fa-f]{6}', p):
                continue
            if p.upper() not in [c.upper() for c in cols]:
                cols.append(p.upper())
            if len(cols) >= 5:
                break
        if not cols:
            cols = list(PRESET_ANNOTATION_COLORS)
        self.cfg.set('annotation_colors', cols)
        self.ed_ann_colors.setText(', '.join(cols))
        # 若默认标注色不在新预设里，自动切到第一个预设色
        cur = str(self.cfg.get('annotation_color', '')).upper()
        if cur not in [c.upper() for c in cols]:
            self.cfg.set('annotation_color', cols[0])

    def sync_annotation_widgets(self):
        orig_sync_ann_widgets(self)
        cols = list(self.cfg.get('annotation_colors') or PRESET_ANNOTATION_COLORS)[:5]
        if len(cols) < 5:
            cols = (cols + list(PRESET_ANNOTATION_COLORS))[:5]
        if hasattr(self, 'ed_ann_colors'):
            self.ed_ann_colors.setText(', '.join(cols))

    def hover_page(self):
        page = orig_hover(self)
        for g in page.findChildren(QGroupBox):
            if g.title() == '悬停显示行为':
                row = QHBoxLayout()
                btn = QPushButton('恢复浮窗默认位置')
                btn.clicked.connect(lambda: (
                    self.cfg.set('hover_pos_ratio_x', None),
                    self.cfg.set('hover_pos_ratio_y', None)))
                row.addWidget(btn)
                tip = QLabel('浮窗可用鼠标左键拖动到任意位置并自动记忆；位置按屏幕比例保存，跨电脑保持一致。可在左下角右键菜单「显示设置」中恢复默认位置。')
                tip.setProperty('hint', True)
                tip.setWordWrap(True)
                tip.setStyleSheet('color:#6B7280;font-size:11px;')
                row.addWidget(tip, 1)
                lay = g.layout()
                if isinstance(lay, QFormLayout):
                    lay.addRow(row)
                else:
                    lay.addLayout(row)
                break
        return page

    def about_page(self):
        """检查更新置于加粗名称/版本下方，以分隔线隔开，下方为功能说明。"""
        import app.config as cfg_mod
        default_url = getattr(sd, 'DEFAULT_UPDATE_URL', '')

        w = QWidget()
        w.setObjectName('taskbarPage')
        v = QVBoxLayout(w)
        v.setContentsMargins(16, 12, 18, 12)
        v.setSpacing(10)

        title = QLabel('<h2><b>%s %s</b></h2>' % (
            cfg_mod.APP_NAME, cfg_mod.APP_VERSION))
        title.setTextFormat(Qt.RichText)
        title.setWordWrap(True)
        v.addWidget(title)

        def _sep_line():
            f = QFrame()
            f.setFrameShape(QFrame.HLine)
            f.setFrameShadow(QFrame.Sunken)
            f.setStyleSheet('color:#D8DCE3;')
            return f

        v.addWidget(_sep_line())

        grp = QGroupBox('检查更新 / 在线更新（默认不自动更新；GitHub 不可达时自动尝试 Gitee 镜像）')
        fm = QFormLayout(grp)
        fm.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.ed_update_url = QLineEdit(str(self.cfg.get('update_url', default_url) or ''))
        self.ed_update_url.setMinimumWidth(320)
        self.ed_update_url.setPlaceholderText('https://github.com/owner/repo 或 owner/repo')
        self.ed_update_url.editingFinished.connect(
            lambda: self.cfg.set('update_url', self.ed_update_url.text().strip()))
        fm.addRow('更新地址', self.ed_update_url)
        self.cb_auto_update = QCheckBox('自动检查更新（默认关闭；开启后按间隔自动检查）')
        self.cb_auto_update.setChecked(bool(self.cfg.get('auto_update', False)))
        self.cb_auto_update.toggled.connect(
            lambda v: self.cfg.set('auto_update', bool(v)))
        fm.addRow('自动更新', self.cb_auto_update)
        self.sp_update_hours = sd.NoWheelSpinBox()
        self.sp_update_hours.setRange(1, 720)
        self.sp_update_hours.setSuffix(' 小时')
        self.sp_update_hours.setValue(int(self.cfg.get('update_check_hours', 6)))
        self.sp_update_hours.valueChanged.connect(
            lambda v: self.cfg.set('update_check_hours', int(v)))
        fm.addRow('检查间隔', self.sp_update_hours)

        row = QHBoxLayout()
        b_check = QPushButton('检查更新')

        def _do_check():
            if not getattr(self, 'updater', None):
                self.lb_update_status.setText('更新服务未就绪。')
                return
            self.updater.check(True)
            self.lb_update_status.setText('正在检查更新...')

        b_check.clicked.connect(_do_check)
        b_open = QPushButton('打开更新地址')
        b_open.clicked.connect(self._open_update_address)
        b_reset = QPushButton('恢复默认地址')
        b_reset.clicked.connect(lambda: self.cfg.set('update_url', default_url))
        for b in (b_check, b_open, b_reset):
            row.addWidget(b)
        row.addStretch()
        fm.addRow(row)
        self.lb_update_status = QLabel('更新地址：%s（可手动输入新地址）' % (
            self.cfg.get('update_url', default_url) or ''))
        self.lb_update_status.setWordWrap(True)
        self.lb_update_status.setStyleSheet('color:#5B6270;font-size:11px;')
        fm.addRow(self.lb_update_status)
        v.addWidget(grp)

        v.addWidget(_sep_line())

        desc = QLabel(
            '<b>功能说明</b><br><br>'
            '<b>截图与标注</b>：全屏遮罩与框选、跟随鼠标的高清放大镜；'
            '支持矩形、椭圆、箭头、画笔、马赛克与文字标注，撤销 / 重做 / 清空；'
            '标注栏提供 5 个快捷颜色（可在「标注样式」中直接输入颜色代码替换）与自定义按钮，'
            '右侧实时取色区域随鼠标移动自动显示光标处颜色，在截图区域任意处点击右键即可固定该处颜色并显示十六进制色值，'
            '左键单击「已固定」即可应用该颜色绘制矩形、椭圆、文字等标注；'
            '文字工具在截图画布内直接输入并随截图一起复制；支持三档粗细、1-15px 滑杆与实心填充；'
            '点击最右 » 固定展开或收起折叠工具栏，截图后可直接复制、保存或进入贴图。<br><br>'
            '<b>贴图</b>：将剪贴板图片快速贴到桌面，默认出现在截图框选区左上角（即截图原位置）；'
            '截图贴图按框选范围同等大小显示、原始像素 1:1 不插值，清晰度与截图一致；'
            '可在「选项设置 → 贴图」开启「文字转图片」自定义功能（默认关闭），'
            '开启后复制纯文字再贴图会生成白底文字图片并贴在截图位置；'
            '支持置顶、滚轮缩放、实际大小、旋转与透明度调节。<br><br>'
            '<b>超清截图</b>：Per-Monitor DPI 感知下按物理像素抓屏，'
            '并在「选项设置 → 截图 → 截图清晰度」提供原生 1:1 / 2K 超清 / 4K 超清三档，'
            '2K / 4K 使用 Lanczos 高质量重采样与轻度锐化，消除高分屏缩放模糊；'
            '各档均保持贴图逻辑尺寸等于框选范围。<br><br>'
            '<b>左下角网速与行情栏</b>：实时显示上传 / 下载网速、CPU 与内存占用，'
            '以及自选股票、指数、ETF 与国内期货报价（涨红跌绿）；'
            '支持多行情源手动切换、一键连通性检测与故障自动切换，'
            '可自定义刷新间隔、列宽、颜色、透明度与排列方式；右键菜单可快速增删标的与调整显示设置。<br><br>'
            '<b>悬停行情浮窗</b>：鼠标停在左下角显示区域静止或连击即可唤出四大指数与自选标的，'
            '支持列表滚动、自定义显示顺序与字段、深色背景自动反转文字色；'
            '浮窗可用鼠标左键拖动到任意位置并自动记忆，也可在左下角右键菜单「显示设置」或本页恢复默认位置。<br><br>'
            '<b>自选管理</b>：在「股票 / 期货」页按名称、代码或拼音 / 首字母实时联想，'
            '支持精确到具体期货合约，增删与上下排序后立即生效、无需重启。<br><br>'
            '<b>跨电脑一致性</b>：高 DPI 感知与统一字体、逻辑像素布局，'
            '选项设置窗口可自由调节大小，表单标题与输入框随宽度自适应不折叠遮挡；'
            '各窗口缩放不挤压文字与按钮；任务栏与悬停浮窗位置按屏幕比例定位，'
            '更换电脑或系统缩放比例后界面与位置保持一致。<br><br>'
            '<b>快捷操作</b>：默认 ALT+A 截图、ALT+S 贴图、ALT+H 悬停行情、ALT+T 任务栏显隐（均可自定义）；'
            '单进程单托盘运行，支持开机自启、配置导入导出与在线检查更新。'
        )
        desc.setTextFormat(Qt.RichText)
        desc.setWordWrap(True)
        desc.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        v.addWidget(desc)
        v.addStretch()
        return w

    def update_name_preview(self):
        """命名预览保持完整文字并随宽度换行，绝不省略/裁切。"""
        if not hasattr(self, 'lbl_name'):
            return
        full = getattr(self, '_namerule_preview_text', '')
        if full and self.lbl_name.text() != full:
            self.lbl_name.setText(full)
        self.lbl_name.setWordWrap(True)
        _ensure_height(self.lbl_name, _true_size_hint_height(self.lbl_name) + 2, _MAX)

    def refresh_namerule_preview(self):
        orig_refresh(self)
        if hasattr(self, 'lbl_name'):
            self._namerule_preview_text = self.lbl_name.text()
            update_name_preview(self)

    def dialog_init(self, config, stocks, updater, parent=None, hotkeys=None):
        orig_init(self, config, stocks, updater, parent, hotkeys)
        # 可自由调节大小：最小尺寸保留足够显示空间，同时允许拉宽/拉窄
        self.setMinimumSize(700, 520)
        self.setMaximumSize(16777215, 16777215)
        self._adapting = False
        # 截图工具栏勾选框：默认全部不勾选，并修正过期提示
        for cb in (getattr(self, 'fold_checks', None) or {}).values():
            cb.setToolTip('勾选后移到 » 折叠面板，点击最右 » 展开 / 收起；默认全部不勾选')
        # 股票 / 期货页：直接平移完整管理窗口界面替换原简版设置页
        stock_idx = next((i for i in range(self.tabs.count())
                          if '股票' in self.tabs.tabText(i)), -1)
        if stock_idx >= 0:
            from app.manager_page import SymbolManagerPage
            page = SymbolManagerPage(self.cfg, self)
            host = QWidget(self)
            hl = QVBoxLayout(host)
            hl.setContentsMargins(0, 0, 0, 0)
            sa = QScrollArea(host)
            sa.setObjectName('taskbarPage')
            sa.setWidgetResizable(True)
            sa.setFrameShape(QFrame.NoFrame)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sa.setWidget(page)
            hl.addWidget(sa)
            self._stock_page = page
            old = self.tabs.widget(stock_idx)
            self.tabs.removeTab(stock_idx)
            self.tabs.insertTab(stock_idx, host, '股票 / 期货')
            if old is not None:
                old.deleteLater()
        if hasattr(self, 'lbl_name'):
            self._namerule_preview_text = self.lbl_name.text()
        _inject_extra_settings(self)
        _adapt_layout(self)
        # QScrollArea.setWidget 会重置子控件最小尺寸，插入后再补一次适配
        if hasattr(self, '_stock_page'):
            _adapt_layout(self._stock_page)
        update_name_preview(self)

    def resizeEvent(self, e):
        orig_resize(self, e)
        if getattr(self, '_adapting', False):
            return
        self._adapting = True
        try:
            _adapt_layout(self)
            update_name_preview(self)
        finally:
            self._adapting = False

    sd.SettingsDialog.__init__ = dialog_init
    sd.SettingsDialog.resizeEvent = resizeEvent
    sd.SettingsDialog._refresh_namerule_preview = refresh_namerule_preview
    sd.SettingsDialog.update_name_preview = update_name_preview
    sd.SettingsDialog._hover = hover_page
    sd.SettingsDialog._about = about_page
    sd.SettingsDialog._set_annotation_colors = set_annotation_colors
    sd.SettingsDialog._sync_annotation_widgets = sync_annotation_widgets


# ---------------------------------------------------------------------------
# 问题 1：扩展行情数据源（同花顺 / 海豚 / 指南针 / 雪球 / 新浪备用线路）
# ---------------------------------------------------------------------------
_EXTRA_SOURCES = (
    ('ths', '同花顺', 'd.10jqka.com.cn · A股/指数/ETF + 新浪兜底'),
    ('dolphin', '海豚行情', 'web.ifzq.gtimg.cn 多线聚合 · A股/指数/ETF'),
    ('compass', '指南针行情', 'push2.eastmoney.com 多线聚合 · A股/指数/ETF'),
    ('xueqiu', '雪球', 'stock.xueqiu.com · A股/指数/ETF（需站点 Cookie）'),
    ('sina_backup', '新浪备用线路', 'hq.sinajs.cn HTTP 线路 · A股/指数/ETF + 国内期货'),
)


def _http_text(url, timeout=3, headers=None):
    hdrs = {
        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) SnipasteFusion/2.1',
        'Accept': '*/*',
    }
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
    try:
        return raw.decode('utf-8')
    except UnicodeDecodeError:
        return raw.decode('gbk', 'replace')


def patch_monitor():
    import app.monitor as mon

    sources = list(mon.QUOTE_SOURCES)
    existing = {sid for sid, _, _ in sources}
    for sid, name, desc in _EXTRA_SOURCES:
        if sid not in existing:
            sources.append((sid, name, desc))
            mon.SOURCE_NAMES[sid] = name
            mon.SOURCE_DESC[sid] = desc
    mon.QUOTE_SOURCES = tuple(sources)

    ths_headers = {'Referer': 'https://stockpage.10jqka.com.cn/'}

    def _ths_one(s):
        code = str(s.get('code', ''))
        digits = re.sub(r'\D', '', code)[-6:]
        if not digits:
            return None
        kind = s.get('kind', 'stock')
        for prefix in (('hs_', 'zs_') if digits.startswith(('0', '3')) else ('hs_',)):
            key = prefix + digits
            url = 'https://d.10jqka.com.cn/v6/line/%s/01/today.js' % key
            try:
                text = _http_text(url, timeout=3, headers=ths_headers)
                m = re.search(r'\((\{.*\})\)', text, re.S)
                if not m:
                    continue
                payload = json.loads(m.group(1))
                d = payload.get(key)
                if not isinstance(d, dict):
                    continue
                price = mon._f(d.get('11'))
                open_p = mon._f(d.get('7'))
                name = mon.decode_unicode_escapes(d.get('name') or '')
                if price > 0:
                    return mon._quote(code, kind, s.get('display_code') or digits,
                                      name, price, open_p or price)
            except Exception:
                continue
        return None

    def fetch_ths(symbols, timeout=3):
        out = {}
        for s in symbols:
            if s.get('kind') == 'futures':
                continue
            q = _ths_one(s)
            if q is not None:
                out[q['code']] = q
        if not out:
            out = mon.fetch_sina(symbols, timeout=timeout)
        return out

    def fetch_dolphin(symbols, timeout=3):
        """海豚行情：K 线/即时快照多线聚合，失败自动回退同花顺与新浪。"""
        out = {}
        for s in symbols:
            if s.get('kind') == 'futures':
                continue
            code = str(s.get('code', ''))
            try:
                url = ('https://web.ifzq.gtimg.cn/appstock/app/fqkline/get'
                       '?param=%s,day,,,1,qfq' % code)
                data = json.loads(_http_text(url, timeout=timeout))
                qt = (data.get('data') or {}).get(code, {}).get('qt') or {}
                f = qt.get(code)
                if isinstance(f, list) and len(f) > 4:
                    price = mon._f(f[3])
                    prev = mon._f(f[4])
                    if price > 0:
                        out[code] = mon._quote(
                            code, s.get('kind', 'stock'),
                            s.get('display_code') or code[2:],
                            f[1] if len(f) > 1 else '', price, prev)
            except Exception:
                continue
        if not out:
            out = fetch_ths(symbols, timeout=timeout)
        return out

    def fetch_compass(symbols, timeout=3):
        """指南针行情：东方财富主线路，失败自动回退新浪。"""
        try:
            out = mon.fetch_eastmoney(symbols, timeout=timeout)
        except Exception:
            out = {}
        if not out:
            out = mon.fetch_sina(symbols, timeout=timeout)
        return out

    _xueqiu_opener = [None]

    def _get_xueqiu_opener(timeout=3):
        if _xueqiu_opener[0] is None:
            import http.cookiejar
            cj = http.cookiejar.CookieJar()
            op = urllib.request.build_opener(
                urllib.request.HTTPCookieProcessor(cj))
            hdrs = {
                'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) '
                              'AppleWebKit/537.36 Chrome/120.0 Safari/537.36',
                'Accept': '*/*',
            }
            op.open(urllib.request.Request('https://xueqiu.com/', headers=hdrs),
                    timeout=timeout).read(512)
            _xueqiu_opener[0] = (op, hdrs)
        return _xueqiu_opener[0]

    def fetch_xueqiu(symbols, timeout=3):
        out = {}
        try:
            op, hdrs = _get_xueqiu_opener(timeout)
        except Exception:
            return out
        for s in symbols:
            if s.get('kind') == 'futures':
                continue
            code = str(s.get('code', ''))
            sym = code.upper() if code[:2].isalpha() else code
            try:
                url = 'https://stock.xueqiu.com/v5/stock/quote.json?symbol=%s' % sym
                h = dict(hdrs)
                h['Referer'] = 'https://xueqiu.com/'
                raw = op.open(urllib.request.Request(url, headers=h),
                              timeout=timeout).read().decode('utf-8', 'replace')
                d = json.loads(raw).get('data') or {}
                q = d.get('quote') or {}
                price = mon._f(q.get('current') or q.get('last_close'))
                prev = mon._f(q.get('prev_close') or q.get('last_close'))
                if price > 0:
                    out[code] = mon._quote(
                        code, s.get('kind', 'stock'),
                        s.get('display_code') or code[2:],
                        q.get('name') or '', price, prev)
            except Exception:
                _xueqiu_opener[0] = None
                continue
        return out

    def fetch_sina_backup(symbols, timeout=3):
        orig = getattr(mon, 'SINA_URL', None)
        try:
            mon.SINA_URL = 'http://hq.sinajs.cn/list='
            return mon.fetch_sina(symbols, timeout=timeout)
        finally:
            if orig is not None:
                mon.SINA_URL = orig

    mon._FETCHERS.update({
        'ths': fetch_ths,
        'dolphin': fetch_dolphin,
        'compass': fetch_compass,
        'xueqiu': fetch_xueqiu,
        'sina_backup': fetch_sina_backup,
    })


def patch_pinboard():
    """贴图窗口按截图框选的原始逻辑尺寸 1:1 显示，且不做重采样、清晰度一致。

    截图结果是「物理像素」图（150% DPI 下 600x300 的选区得到 900x450 图）。
    原实现把 pixmap.width()（设备像素）直接当逻辑尺寸使用，导致贴图窗口被放大
    dpr 倍、并被再次插值放大而发虚。这里让结果图携带 dpr，并让 PinWindow 用
    deviceIndependentSize（= 物理像素 / dpr）作为窗口逻辑尺寸；scale=1 时
    直接使用原始物理像素图，不做任何缩放，屏幕物理像素与截图物理像素一一对应。
    """
    import app.pinboard as pb

    orig_pin = pb.PinManager.pin

    def pin(self, pixmap, pos=None):
        # 贴图默认落在最近一次截图框选区的左上角（逻辑全局坐标）
        if pos is None and LAST_CAPTURE_POS is not None:
            pos = QPoint(*LAST_CAPTURE_POS)
        # ALT+S 从剪贴板贴图时，剪贴板可能丢掉 dpr；按最近一次截图结果恢复
        if (not pixmap.isNull()
                and abs(pixmap.devicePixelRatio() - 1.0) < 1e-6):
            info = LAST_CAPTURE_PIX
            if (info and info[2] > 1.0
                    and pixmap.width() == info[0]
                    and pixmap.height() == info[1]):
                pixmap.setDevicePixelRatio(info[2])
        return orig_pin(self, pixmap, pos)

    pb.PinManager.pin = pin

    class _HiDpiPixLabel(QLabel):
        """按物理像素直绘，绕过 QLabel::setPixmap 对高 DPI 图的降采样归一化。

        Qt6 的 QLabel::setPixmap 会把 dpr=1.5 的 900x450 图转成 dpr=1.0 的
        600x300 图， Paint 时再放大到 900x450 物理像素，产生插值模糊。
        这里保留原始物理像素，用 QPainter::drawPixmap(target, pm, src) 绘制，
        其中 src 为设备像素矩形，可在同 dpr 屏幕上做到 1:1 无重采样。
        """

        def __init__(self, parent=None):
            super().__init__(parent)
            self._pin_pm = QPixmap()

        def set_pin_pixmap(self, pm):
            self._pin_pm = pm
            self.update()

        def paintEvent(self, e):
            pm = self._pin_pm
            if pm.isNull():
                return
            p = QPainter(self)
            p.setRenderHint(QPainter.SmoothPixmapTransform, False)
            p.drawPixmap(QRectF(0, 0, self.width(), self.height()), pm,
                         QRectF(0, 0, pm.width(), pm.height()))
            p.end()

    def _setup_label(self):
        label = getattr(self, 'label', None)
        if isinstance(label, _HiDpiPixLabel):
            return label
        new = _HiDpiPixLabel(self)
        new.setObjectName('pinPixmapLabel')
        new.setAlignment(Qt.AlignCenter)
        lay = self.layout()
        if lay is not None and label is not None:
            lay.replaceWidget(label, new)
            label.hide()
            label.setParent(None)
            label.deleteLater()
        self.label = new
        return new

    def _refresh(self):
        pm = self.src
        if self.angle:
            pm = pm.transformed(QTransform().rotate(self.angle),
                                Qt.SmoothTransformation)
        dpr = pm.devicePixelRatio() or 1.0
        # 逻辑尺寸 = 设备像素 / dpr，scale=1 时正好等于截图框选范围
        lw = pm.width() / dpr
        lh = pm.height() / dpr
        w = max(16, int(lw * self.scale))
        h = max(16, int(lh * self.scale))
        pw = max(1, round(w * dpr))
        ph = max(1, round(h * dpr))
        if pw == pm.width() and ph == pm.height():
            shown = pm  # 1:1 原像素：无任何重采样，清晰度与截图一致
        else:
            shown = pm.scaled(pw, ph, Qt.KeepAspectRatio,
                              Qt.SmoothTransformation)
        shown.setDevicePixelRatio(dpr)
        label = _setup_label(self)
        label.set_pin_pixmap(shown)
        label.setFixedSize(w, h)
        self.adjustSize()
        self.update()

    pb.PinWindow._refresh = _refresh


def apply_all():
    """在导入 app.main 之前调用一次即可生效。"""
    patch_winapi()
    patch_monitor()
    patch_taskbar_dock()
    patch_hover_popup()
    patch_capture()
    patch_pinboard()
    patch_settings_dialog()
    patch_main()
