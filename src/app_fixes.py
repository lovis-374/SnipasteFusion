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
import tempfile
import time
import urllib.request

from PySide6.QtCore import (Qt, QRect, QRectF, QPoint, QPointF, QSize, QTimer,
                            QEvent, QObject)
from PySide6.QtGui import (
    QColor, QFont, QImage, QPainter, QPen, QBrush, QPixmap, QPolygonF,
    QCursor, QFontMetrics, QGuiApplication, QAction, QTransform,
    QPainterPath,
)
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QToolButton,
    QLineEdit, QComboBox, QSpinBox, QAbstractSpinBox, QAbstractScrollArea,
    QAbstractButton, QFormLayout, QGridLayout,
    QHBoxLayout, QVBoxLayout, QLayout, QSizePolicy, QScrollArea,
    QFrame, QMenu, QListWidget, QGroupBox, QScrollBar,
    QButtonGroup, QSlider, QCheckBox, QColorDialog, QInputDialog,
    QPlainTextEdit, QGraphicsDropShadowEffect, QSpacerItem,
)

UI_FONT_FAMILY = 'Microsoft YaHei UI'
UI_FONT_SIZE = 9  # 12px @ 96dpi
# 当前主控制器（用于设置页开关立即生效，如关闭截图时收起活动遮罩）
_ACTIVE_CTRL = None
LAST_GRAB_DPR = 1.0
# 最近一次截图结果的 (物理宽, 物理高, dpr)：贴图从剪贴板取图时用于恢复 dpr
LAST_CAPTURE_PIX = None
# 最近一次截图框选区左上角在虚拟桌面中的逻辑全局坐标：贴图默认落在此处
LAST_CAPTURE_POS = None
# 截图清晰度档位：2K / 4K 超清输出（Lanczos 高质量重采样 + 轻度锐化）
CAPTURE_QUALITY_DEFAULT = '2k'
QUALITY_LONG_EDGE = {'native': 0, '2k': 2560, '4k': 3840}
# 贴图玻璃虚化边框：默认开启，默认仅上边框；四边可选，虚化带按逻辑像素计宽
GLASS_SIDES = ('top', 'bottom', 'left', 'right')
GLASS_SIDES_DEFAULT = ['top']
GLASS_MARGIN = 8
GLASS_RADIUS = 6
# 旧版默认四边全开；旧配置无自定义标记时按新默认（仅上边框）处理
GLASS_OLD_DEFAULT_SIDES = ['top', 'bottom', 'left', 'right']
# 悬停浮窗禁用后，热键临时唤出停留秒数
HOVER_HOTKEY_PREVIEW_SEC = 4.0
# 任务栏左右偏移按屏幕逻辑宽度比例保存，跨电脑/DPI/字体保持一致
TASKBAR_OFFSET_SPECS = {
    'left': ('taskbar_offset_x', 'taskbar_offset_x_ratio', 96),
    'right': ('taskbar_offset_right', 'taskbar_offset_right_ratio', 220),
}
# 其余屏幕尺寸类设置按屏幕比例保存：键 -> (比例键, 轴向, 最小, 最大)
RATIO_FIELD_SPECS = {
    'hover_width': ('hover_width_ratio', 'w', 160, 1600),
    'hover_height': ('hover_height_ratio', 'h', 60, 1200),
    'settings_width': ('settings_width_ratio', 'w', 520, 4000),
    'settings_height': ('settings_height_ratio', 'h', 400, 3000),
}
# 悬停浮窗「背景单独透明」默认关闭；默认显示与 Windows 菜单栏一致的灰白背景板
HOVER_BG_TRANSPARENT_DEFAULT = False
# 「背景单独透明」关闭时默认 100% 不透明背景板；旧版默认 50% 自动迁移
HOVER_OPACITY_DEFAULT = 100
# 贴图滚轮平滑缩放动画时长（毫秒）
PIN_ZOOM_ANIM_MS = 220
# 下拉框弹出列表默认最多显示行数（超出部分上下滑动）
COMBO_MAX_ROWS = 5
# 测试可注入的屏幕缩放覆盖值；None 时按贴图所在屏幕实际 DPI 计算
PIN_SCREEN_DPR_OVERRIDE = None
# 原生 1:1 截图（未做超清放大）与超清母版签名，用于贴图 100% 显示时保持原界面锐度
LAST_CAPTURE_NATIVE = None
LAST_CAPTURE_HI_SIG = None
LAST_CAPTURE_HI_IMG = None
LAST_CAPTURE_HI_KEY = None

# 标注样式预设颜色：红、黄、蓝、黑、白（可通过颜色代码自行替换）
PRESET_ANNOTATION_COLORS = ['#FF0000', '#FFD400', '#2E7BFF', '#000000', '#FFFFFF']
OLD_ANNOTATION_COLORS = [
    '#E94242', '#FF8C00', '#FFD400', '#00C864', '#4D90FE',
    '#9B59B6', '#FFFFFF', '#1B1B1F',
]
OLD_TOOLBAR_FOLDED = ['grow', 'shrink', 'clear']
# 截图工具栏默认折叠项：椭圆 / 保存 / 取消收进最右 » 折叠面板，主条只留常用按钮
DEFAULT_TOOLBAR_FOLDED = ['ellipse', 'save', 'cancel']


def _normalized_glass_sides(value):
    """把配置中的虚化边规范化为 top/bottom/left/right 子集（保持固定顺序）。"""
    if value is None:
        return list(GLASS_SIDES_DEFAULT)
    if isinstance(value, str):
        items = re.split(r'[,;\s]+', value)
    else:
        try:
            items = list(value)
        except TypeError:
            items = []
    picked = set()
    for s in items:
        k = str(s).strip().lower()
        if k in GLASS_SIDES:
            picked.add(k)
    return [k for k in GLASS_SIDES if k in picked]


def _glass_margins(cfg=None):
    """返回贴图玻璃虚化边框 (上, 下, 左, 右) 的逻辑像素边宽。"""
    if cfg is None:
        return (0, 0, 0, 0)
    try:
        enabled = bool(cfg.get('pin_glass_border', True))
    except Exception:
        enabled = True
    if not enabled:
        return (0, 0, 0, 0)
    try:
        sides = _normalized_glass_sides(cfg.get('pin_glass_sides',
                                                GLASS_SIDES_DEFAULT))
    except Exception:
        sides = list(GLASS_SIDES_DEFAULT)
    m = GLASS_MARGIN
    return (m if 'top' in sides else 0,
            m if 'bottom' in sides else 0,
            m if 'left' in sides else 0,
            m if 'right' in sides else 0)


def _native_for_pixmap(pm):
    """若 pm 是最近一次超清截图母版，返回对应的原生 1:1 截图 QPixmap。"""
    if (LAST_CAPTURE_NATIVE is None or LAST_CAPTURE_HI_SIG is None
            or pm is None or pm.isNull()):
        return None
    hi_w, hi_h = LAST_CAPTURE_HI_SIG[0], LAST_CAPTURE_HI_SIG[1]
    if (pm.width(), pm.height()) != (hi_w, hi_h):
        return None
    if LAST_CAPTURE_HI_KEY is not None and pm.cacheKey() == LAST_CAPTURE_HI_KEY:
        return LAST_CAPTURE_NATIVE
    if LAST_CAPTURE_HI_IMG is not None:
        try:
            cur = pm.toImage().convertToFormat(QImage.Format_ARGB32)
            ref = LAST_CAPTURE_HI_IMG.convertToFormat(QImage.Format_ARGB32)
            if cur == ref:
                return LAST_CAPTURE_NATIVE
        except Exception:
            return None
    return None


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


_AURA_QSS = None
_AURA_MARK = '/* snipaste-aura */'


def _ui_check_asset():
    """生成勾选框用的白色对勾 PNG（一次生成，进程内复用）。"""
    path = os.path.join(tempfile.gettempdir(), 'SnipasteFusion_check.png')
    try:
        if not os.path.exists(path) or os.path.getsize(path) < 64:
            img = QImage(16, 16, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(QColor('#FFFFFF'), 2.0, Qt.SolidLine, Qt.RoundCap,
                       Qt.RoundJoin)
            p.setPen(pen)
            p.drawPolyline(QPolygonF([QPointF(3.2, 8.3), QPointF(6.6, 11.6),
                                      QPointF(12.8, 4.6)]))
            p.end()
            if not img.save(path, 'PNG'):
                return None
        return path.replace('\\', '/')
    except Exception:
        return None



def _ui_radio_asset():
    """生成单选选中态的蓝色圆点 PNG，保证外层圆环为正圆且有实心内点。"""
    path = os.path.join(tempfile.gettempdir(), 'SnipasteFusion_radio.png')
    try:
        if not os.path.exists(path) or os.path.getsize(path) < 64:
            img = QImage(16, 16, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#2F6FED'))
            p.drawEllipse(QRectF(3.5, 3.5, 9.0, 9.0))
            p.end()
            if not img.save(path, 'PNG'):
                return None
        return path.replace('\\', '/')
    except Exception:
        return None


def _ui_arrow_asset(up=False):
    """生成下拉框 / 数值框用的小箭头 PNG（上下各一份，进程内复用）。"""
    name = 'SnipasteFusion_arrow_up.png' if up else 'SnipasteFusion_arrow_down.png'
    path = os.path.join(tempfile.gettempdir(), name)
    try:
        if not os.path.exists(path) or os.path.getsize(path) < 48:
            img = QImage(16, 16, QImage.Format_ARGB32)
            img.fill(Qt.transparent)
            p = QPainter(img)
            p.setRenderHint(QPainter.Antialiasing, True)
            pen = QPen(QColor('#5B6B84'), 1.8, Qt.SolidLine, Qt.RoundCap,
                       Qt.RoundJoin)
            p.setPen(pen)
            if up:
                pts = [QPointF(3.5, 10.0), QPointF(8.0, 5.5),
                       QPointF(12.5, 10.0)]
            else:
                pts = [QPointF(3.5, 6.0), QPointF(8.0, 10.5),
                       QPointF(12.5, 6.0)]
            p.drawPolyline(QPolygonF(pts))
            p.end()
            if not img.save(path, 'PNG'):
                return None
        return path.replace('\\', '/')
    except Exception:
        return None


def _theme_qss():
    """现代浅色卡片式界面样式，追加在原主题之后统一圆角 / 配色 / 间距。

    保留原主题的 SpinBox 箭头图片规则，仅补全视觉层级与选中态对勾，
    避免文字、按钮与输入框互相遮挡。
    """
    global _AURA_QSS
    if _AURA_QSS is not None:
        return _AURA_QSS
    check = _ui_check_asset()
    check_rule = (' image: url("%s");' % check) if check else ''
    dot = _ui_radio_asset()
    dot_rule = (' image: url("%s");' % dot) if dot else ''
    arr_down = _ui_arrow_asset(False)
    arr_up = _ui_arrow_asset(True)
    qss = r"""
QDialog#settingsDialog { background:#EEF3FA; }
QDialog#settingsDialog QTabWidget { background:transparent; }
QTabWidget::pane { border:1px solid #DCE5F2; border-radius:11px; background:#FFFFFF; }
QTabBar { background:transparent; }
QTabBar::tab { background:transparent; color:#5B6B84; padding:8px 15px;
   margin:0 3px 8px 0; border:1px solid transparent; border-radius:8px;
   font-weight:500; }
QTabBar::tab:hover { background:#E3ECFA; color:#1D4ED8; }
QTabBar::tab:selected { background:#FFFFFF; color:#1D4ED8;
   border:1px solid #D6E2F5; border-bottom:2px solid #2F6FED; font-weight:600; }
QGroupBox { background:#FFFFFF; border:1px solid #E1E8F3; border-radius:11px;
   margin-top:18px; padding:24px 16px 16px 16px; color:#334155; }
QGroupBox::title { subcontrol-origin:margin; subcontrol-position:top left;
   left:14px; padding:0 8px; color:#1D4ED8; background:#FFFFFF; font-weight:600; }
QLabel { color:#334155; }
QPushButton { background:#FFFFFF; color:#243044; border:1px solid #CFDAEA;
   border-radius:8px; padding:5px 12px; min-height:22px; font-size:12px;
   font-weight:500; text-align:center; }
QPushButton:hover { background:#F1F6FF; border-color:#8FB5F8; color:#1D4ED8; }
QPushButton:pressed { background:#E0EBFF; border-color:#5B8DF0; }
QPushButton:focus { border-color:#4C86F5; }
QPushButton:disabled { background:#F4F6FA; color:#A0AEC0;
   border-color:#E2E8F0; }
QLineEdit, QComboBox, QListWidget { background:#FFFFFF; color:#243044;
   border:1px solid #CFDAEA; border-radius:8px; padding:0px 10px;
   min-height:20px; selection-background-color:#BFDBFE;
   selection-color:#1E3A8A; }
QLineEdit:hover, QComboBox:hover, QListWidget:hover { border-color:#AFC2DF; }
QLineEdit:focus, QComboBox:focus, QListWidget:focus { border:1px solid #4C86F5; }
QComboBox { padding:0px 30px 0px 10px; }
QComboBox QLineEdit { background:transparent; border:none; padding:0; }
QComboBox::drop-down { subcontrol-origin:border; subcontrol-position:top right;
   width:26px; border:none; border-left:1px solid #E3EAF5;
   border-top-right-radius:7px; border-bottom-right-radius:7px;
   background:#F5F8FD; }
QComboBox::drop-down:hover { background:#E3EDFF; }
QComboBox::drop-down:pressed { background:#CFE0FF; }
QComboBox::down-arrow { image:url("__ARROW_DOWN__"); width:11px; height:11px; }
QComboBox QAbstractItemView { background:#FFFFFF; color:#243044;
   border:1px solid #CFDAEA; border-radius:8px; padding:4px;
   outline:0; selection-background-color:#EAF2FF; selection-color:#1D4ED8; }
QComboBox QAbstractItemView::item { min-height:28px; padding:2px 8px;
   border-radius:6px; color:#243044; }
QComboBox QAbstractItemView::item:hover { background:#F3F7FF; color:#1D4ED8; }
QComboBox QAbstractItemView::item:selected { background:#EAF2FF; color:#1D4ED8; }
QSpinBox { border:1px solid #CFDAEA; border-radius:8px;
   padding:0px 26px 0px 10px; min-height:20px; }
QSpinBox:hover { border-color:#AFC2DF; }
QSpinBox:focus { border-color:#4C86F5; }
QSpinBox::up-button, QSpinBox::down-button { width:18px; margin:0;
   background:#F5F8FD; subcontrol-origin:border; }
QSpinBox::up-button { subcontrol-position:top right; border:none;
   border-left:1px solid #E3EAF5; border-top-right-radius:7px; }
QSpinBox::down-button { subcontrol-position:bottom right; border:none;
   border-left:1px solid #E3EAF5; border-bottom-right-radius:7px; }
QSpinBox::up-button:hover, QSpinBox::down-button:hover { background:#E3EDFF; }
QSpinBox::up-button:pressed, QSpinBox::down-button:pressed { background:#CFE0FF; }
QSpinBox::up-arrow { image:url("__ARROW_UP__"); width:9px; height:9px; }
QSpinBox::down-arrow { image:url("__ARROW_DOWN__"); width:9px; height:9px; }
QCheckBox { spacing:8px; padding:2px 0; color:#334155; }
QCheckBox::indicator { width:16px; height:16px; border:1px solid #C3CFE0;
   border-radius:4px; background:#FFFFFF; }
QCheckBox::indicator:hover { border-color:#5D8FF2; background:#F2F7FF; }
QCheckBox::indicator:checked { border:1px solid #2F6FED; background:#2F6FED;__CHECK__ }
QCheckBox::indicator:checked:hover { border-color:#1D4ED8; background:#1D4ED8; }
QCheckBox::indicator:disabled { background:#F1F4F9; border-color:#DCE3EE; }
QCheckBox:disabled { color:#94A3B8; }
QRadioButton { spacing:8px; padding:4px 8px 4px 0; color:#334155;
   font-weight:500; }
QRadioButton:checked { color:#1D4ED8; font-weight:600; }
QRadioButton::indicator { width:16px; height:16px; border:2px solid #C3CFE0;
   border-radius:10px; background:#FFFFFF; }
QRadioButton::indicator:hover { border-color:#5D8FF2; background:#F2F7FF; }
QRadioButton::indicator:checked { border:2px solid #2F6FED; background:#FFFFFF;__RADIO__ }
QRadioButton::indicator:checked:hover { border-color:#1D4ED8; background:#FFFFFF; }
QRadioButton::indicator:disabled { background:#F1F4F9; border-color:#DCE3EE; }
QRadioButton:disabled { color:#94A3B8; }
QListWidget { padding:4px; outline:0; }
QListWidget::item { padding:6px 8px; border-radius:6px; margin:1px 0; }
QListWidget::item:hover { background:#F3F7FF; }
QListWidget::item:selected { background:#E8F1FF; color:#1D4ED8; }
QScrollBar:vertical { background:transparent; width:10px; margin:2px 1px 2px 0; }
QScrollBar::handle:vertical { background:#C6D2E4; border-radius:4px;
   min-height:36px; margin:0 1px; }
QScrollBar::handle:vertical:hover { background:#9FB4D4; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0;
   background:transparent; border:none; }
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background:transparent; }
QScrollBar:horizontal { background:transparent; height:10px; margin:0 2px 1px 2px; }
QScrollBar::handle:horizontal { background:#C6D2E4; border-radius:4px;
   min-width:36px; margin:1px 0; }
QScrollBar::handle:horizontal:hover { background:#9FB4D4; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width:0;
   background:transparent; border:none; }
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal { background:transparent; }
QMenu { background:#FFFFFF; border:1px solid #DCE5F2; border-radius:9px; padding:6px; }
QMenu::item { padding:6px 24px 6px 12px; border-radius:6px; color:#243044; }
QMenu::item:selected { background:#EEF5FF; color:#1D4ED8; }
QMenu::separator { height:1px; background:#E6EDF7; margin:5px 8px; }
QToolTip { background:#1E293B; color:#F8FAFC; border:1px solid #1E293B;
   padding:5px 8px; }
QPushButton[layoutChoice="true"] { text-align:center; border-radius:8px;
   padding:5px 11px; }
QPushButton[layoutChoice="true"]:checked { background:#EAF2FF; color:#1D4ED8;
   border:1px solid #7AA7F7; font-weight:600; }
QPushButton[sourceId] { background:#FFFFFF; color:#3C4657;
   border:1px solid #D5DFEE; border-radius:8px; padding:5px 10px;
   font-weight:500; }
QPushButton[sourceId]:hover { background:#F3F7FF; border-color:#8FB5F8;
   color:#1D4ED8; }
QPushButton[sourceId]:checked { background:#EAF2FF; color:#1D4ED8;
   border:1px solid #4C86F5; font-weight:600; }
QPushButton#probeBtn { background:#2F6FED; color:#FFFFFF; border:1px solid #2F6FED;
   border-radius:8px; font-weight:600; }
QPushButton#probeBtn:hover { background:#245FD4; border-color:#245FD4; color:#FFFFFF; }
QPushButton#probeBtn:disabled { background:#F1F4F9; color:#A0AEC0;
   border-color:#E2E8F0; }
QPushButton[hotkeyCapture="true"] { text-align:center; padding:5px 11px;
   min-width:110px; }
QPushButton[hotkeyCapture="true"]:checked { background:#EAF2FF;
   border:1px solid #4C86F5; color:#1D4ED8; font-weight:600; }
QPushButton[hotkeyRestore="true"] { text-align:center; padding:5px 11px; }
QPushButton[leftText="true"] { text-align:center; }
QPushButton[compactButton="true"] { padding:4px 10px; }
QPushButton[miniReset="true"] { padding:4px 9px; color:#1D4ED8;
   background:#F7FAFF; border-color:#CBDCF7; font-weight:500; }
QPushButton[miniReset="true"]:hover { background:#EAF2FF;
   border-color:#7AA7F7; color:#1D4ED8; }
QPushButton[miniReset="true"]:pressed { background:#DCE8FF; }

/* 任务栏/悬停/关于/自选页统一使用 #taskbarPage 作用域，覆盖旧页面级规则 */
#taskbarPage { background:#FFFFFF; }
#taskbarPage QGroupBox { background:#FFFFFF; border:1px solid #E1E8F3;
   border-radius:11px; margin-top:18px; padding:24px 16px 16px 16px; }
#taskbarPage QGroupBox::title { left:14px; padding:0 8px; color:#1D4ED8;
   background:#FFFFFF; font-weight:600; }
#taskbarPage QPushButton { background:#FFFFFF; color:#243044;
   border:1px solid #CFDAEA; border-radius:8px; padding:5px 12px;
   min-height:22px; font-size:12px; font-weight:500; text-align:center; }
#taskbarPage QPushButton:hover { background:#F1F6FF; border-color:#8FB5F8;
   color:#1D4ED8; }
#taskbarPage QPushButton:pressed { background:#E0EBFF; border-color:#5B8DF0; }
#taskbarPage QPushButton:focus { border-color:#4C86F5; }
#taskbarPage QPushButton:disabled { background:#F4F6FA; color:#A0AEC0;
   border-color:#E2E8F0; }
#taskbarPage QComboBox, #taskbarPage QLineEdit { background:#FFFFFF;
   color:#243044; border:1px solid #CFDAEA; border-radius:8px;
   padding:0px 10px; min-height:20px; }
#taskbarPage QComboBox { padding:0px 30px 0px 10px; }
#taskbarPage QComboBox QLineEdit { background:transparent; border:none; padding:0; }
#taskbarPage QComboBox:hover, #taskbarPage QLineEdit:hover { border-color:#AFC2DF; }
#taskbarPage QComboBox:focus, #taskbarPage QLineEdit:focus { border-color:#4C86F5; }
#taskbarPage QComboBox::drop-down { subcontrol-origin:border;
   subcontrol-position:top right; width:26px; border:none;
   border-left:1px solid #E3EAF5; border-top-right-radius:7px;
   border-bottom-right-radius:7px; background:#F5F8FD; }
#taskbarPage QComboBox::drop-down:hover { background:#E3EDFF; }
#taskbarPage QComboBox::down-arrow { image:url("__ARROW_DOWN__");
   width:11px; height:11px; }
#taskbarPage QSpinBox { background:#FFFFFF; color:#243044;
   border:1px solid #CFDAEA; border-radius:8px; padding:0px 26px 0px 10px;
   min-height:20px; min-width:84px; }
#taskbarPage QPushButton[miniReset="true"] { padding:4px 9px; color:#1D4ED8;
   background:#F7FAFF; border-color:#CBDCF7; }
#taskbarPage QSpinBox:hover { border-color:#AFC2DF; }
#taskbarPage QSpinBox:focus { border-color:#4C86F5; }
#taskbarPage QPushButton[layoutChoice="true"] { text-align:center;
   min-height:22px; padding:5px 11px; border-radius:8px; }
#taskbarPage QPushButton[layoutChoice="true"]:checked { background:#EAF2FF;
   color:#1D4ED8; border:1px solid #7AA7F7; font-weight:600; }
#taskbarPage QPushButton[sourceId] { background:#FFFFFF; color:#3C4657;
   border:1px solid #D5DFEE; border-radius:8px; padding:5px 10px;
   font-weight:500; text-align:center; }
#taskbarPage QPushButton[sourceId]:hover { background:#F3F7FF;
   border-color:#8FB5F8; color:#1D4ED8; }
#taskbarPage QPushButton[sourceId]:checked { background:#EAF2FF; color:#1D4ED8;
   border:1px solid #4C86F5; font-weight:600; }
#taskbarPage QPushButton#probeBtn { background:#2F6FED; color:#FFFFFF;
   border:1px solid #2F6FED; border-radius:8px; font-weight:600;
   text-align:center; }
#taskbarPage QPushButton#probeBtn:hover { background:#245FD4;
   border-color:#245FD4; color:#FFFFFF; }
#taskbarPage QPushButton#probeBtn:disabled { background:#F1F4F9; color:#A0AEC0;
   border-color:#E2E8F0; }
#taskbarPage QPushButton[hotkeyCapture="true"] { text-align:center;
   padding:5px 11px; min-width:110px; }
#taskbarPage QPushButton[hotkeyCapture="true"]:checked { background:#EAF2FF;
   border:1px solid #4C86F5; color:#1D4ED8; font-weight:600; }
#taskbarPage QPushButton[hotkeyRestore="true"] { text-align:center;
   padding:5px 11px; }
""".replace('__CHECK__', check_rule).replace('__RADIO__', dot_rule) \
    .replace('__ARROW_DOWN__', arr_down or '').replace('__ARROW_UP__', arr_up or '')
    _AURA_QSS = '\n%s\n%s' % (_AURA_MARK, qss)
    return _AURA_QSS


def _apply_theme(widget):
    """给使用局部样式表的窗口追加统一主题（不重复追加）。"""
    if widget is None:
        return
    cur = widget.styleSheet() or ''
    if _AURA_MARK in cur:
        return
    widget.setStyleSheet(cur + _theme_qss())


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
    cur = app.styleSheet() or ''
    if extra.strip() not in cur:
        cur += extra
    if _AURA_MARK not in cur:
        cur += _theme_qss()
    app.setStyleSheet(cur)
    if not getattr(app, '_snipaste_ui_filter_installed', False):
        app._snipaste_ui_filter = _UiAdaptiveFilter(app)
        app.installEventFilter(app._snipaste_ui_filter)
        app._snipaste_ui_filter_installed = True
    if not getattr(app, '_snipaste_input_filter_installed', False):
        app._snipaste_input_filter = _InputPolishFilter(app)
        app.installEventFilter(app._snipaste_input_filter)
        app._snipaste_input_filter_installed = True
    if not getattr(app, '_snipaste_text_center_filter_installed', False):
        app._snipaste_text_center_filter = _InputTextCenterFilter(app)
        app.installEventFilter(app._snipaste_text_center_filter)
        app._snipaste_text_center_filter_installed = True


# ---------------------------------------------------------------------------
# 全中文美化调色板：替换系统原生 QColorDialog，并在截图启动时自动收起
# ---------------------------------------------------------------------------
_COLOR_DIALOG_ZH = {
    '&Basic colors': '基本颜色',
    '&Custom colors': '自定义颜色',
    '&Pick Screen Color': '屏幕取色',
    '&Add to Custom Colors': '添加到自定义颜色',
    'Hu&e:': '色相 (H)：',
    '&Sat:': '饱和度 (S)：',
    '&Val:': '亮度 (V)：',
    '&Red:': '红色 (R)：',
    '&Green:': '绿色 (G)：',
    'Bl&ue:': '蓝色 (B)：',
    'A&lpha channel:': '透明度 (A)：',
    '&HTML:': '十六进制：',
    'OK': '确定',
    'Cancel': '取消',
}
_COLOR_DIALOG_QSS = r"""
QColorDialog { background:#EEF3FA; }
QColorDialog QLabel { color:#334155; }
QColorDialog QPushButton { background:#FFFFFF; color:#243044;
   border:1px solid #CFDAEA; border-radius:8px; padding:5px 12px;
   min-height:24px; font-size:12px; }
QColorDialog QPushButton:hover { background:#F1F6FF; border-color:#8FB5F8;
   color:#1D4ED8; }
QColorDialog QPushButton:default { background:#2F6FED; color:#FFFFFF;
   border:1px solid #2F6FED; font-weight:600; }
QColorDialog QPushButton:default:hover { background:#245FD4; color:#FFFFFF; }
QColorDialog QLineEdit, QColorDialog QSpinBox { background:#FFFFFF;
   color:#243044; border:1px solid #CFDAEA; border-radius:7px;
   padding:3px 8px; min-height:22px; selection-background-color:#BFDBFE; }
QColorDialog QLineEdit:focus, QColorDialog QSpinBox:focus {
   border:1px solid #4C86F5; }
"""
_ACTIVE_COLOR_DIALOGS = []


def _system_menu_color():
    """读取 Windows 系统菜单背景色（COLOR_MENU），用于默认跟随系统主题。"""
    try:
        v = ctypes.windll.user32.GetSysColor(4)
        return '#%02X%02X%02X' % (v & 0xFF, (v >> 8) & 0xFF, (v >> 16) & 0xFF)
    except Exception:
        return '#F0F0F0'


def _pin_menu_qss(cfg):
    """按设置项 pin_menu_bg 生成贴图右键菜单样式（auto = 跟随 Windows 菜单色）。"""
    val = str(cfg.get('pin_menu_bg', 'auto') or 'auto').strip() if cfg else 'auto'
    bg = (val if re.fullmatch(r'#[0-9A-Fa-f]{6}', val)
          else _system_menu_color())
    try:
        r, g, b = (int(bg[1:3], 16), int(bg[3:5], 16), int(bg[5:7], 16))
    except Exception:
        bg, r, g, b = '#F0F0F0', 240, 240, 240
    dark = (0.299 * r + 0.587 * g + 0.114 * b) < 140
    fg = '#F3F6FB' if dark else '#243044'
    sel = '#3B5B8C' if dark else '#E3EDFF'
    sel_fg = '#FFFFFF' if dark else '#1D4ED8'
    border = '#556170' if dark else '#CBD5E5'
    sep = '#5A6575' if dark else '#E2E8F0'
    return (
        'QMenu{background:%s;color:%s;border:1px solid %s;'
        'border-radius:9px;padding:6px;}'
        'QMenu::item{padding:6px 24px 6px 12px;border-radius:6px;color:%s;}'
        'QMenu::item:selected{background:%s;color:%s;}'
        'QMenu::separator{height:1px;background:%s;margin:5px 8px;}'
        % (bg, fg, border, fg, sel, sel_fg, sep))


class _FusionColorDialog(QColorDialog):
    """非原生、全中文、与设置窗口同风格的调色板。"""

    def __init__(self, initial=Qt.white, parent=None):
        super().__init__(initial, parent)
        self.setOption(QColorDialog.DontUseNativeDialog, True)
        self.setWindowTitle('选择颜色')
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self.setStyleSheet(_theme_qss() + _COLOR_DIALOG_QSS)
        for w in self.findChildren(QWidget):
            txt = w.text() if hasattr(w, 'text') else ''
            zh = _COLOR_DIALOG_ZH.get(txt)
            if zh and hasattr(w, 'setText'):
                w.setText(zh)
            if isinstance(w, QLabel) and zh == '透明度 (A)：':
                w.hide()
        if self not in _ACTIVE_COLOR_DIALOGS:
            _ACTIVE_COLOR_DIALOGS.append(self)

    def done(self, result):
        try:
            _ACTIVE_COLOR_DIALOGS.remove(self)
        except ValueError:
            pass
        super().done(result)

    def closeEvent(self, e):
        try:
            _ACTIVE_COLOR_DIALOGS.remove(self)
        except ValueError:
            pass
        super().closeEvent(e)


def _close_active_color_dialogs():
    """启动截图前关闭所有调色板，释放模态输入抓取，避免遮罩无法框选。"""
    for dlg in list(_ACTIVE_COLOR_DIALOGS):
        try:
            dlg.reject()
        except Exception:
            try:
                dlg.close()
            except Exception:
                pass
    _ACTIVE_COLOR_DIALOGS.clear()


def _patch_color_dialog():
    """全局替换 QColorDialog.getColor：所有设置颜色入口统一使用中文调色板。"""
    def _fusion_get_color(initial=Qt.white, parent=None, title='',
                          options=QColorDialog.ColorDialogOptions()):
        init = initial if isinstance(initial, QColor) else QColor(initial)
        dlg = _FusionColorDialog(init, parent)
        dlg.setWindowTitle(title if title and title != '选择颜色' else '选择颜色')
        try:
            dlg.setOptions(options)
        except Exception:
            pass
        dlg.setOption(QColorDialog.DontUseNativeDialog, True)
        try:
            if dlg.exec() == QColorDialog.Accepted:
                return dlg.selectedColor()
            return QColor()
        finally:
            try:
                _ACTIVE_COLOR_DIALOGS.remove(dlg)
            except ValueError:
                pass
            dlg.deleteLater()

    QColorDialog.getColor = staticmethod(_fusion_get_color)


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
    # 截图工具栏默认折叠项：椭圆 / 保存 / 取消收进 » 折叠面板
    config_mod.DEFAULTS['toolbar_folded'] = list(DEFAULT_TOOLBAR_FOLDED)
    # 虚线框选：默认不勾选，开启后矩形 / 椭圆按虚线绘制
    config_mod.DEFAULTS.setdefault('annotation_dashed', False)
    # 标注样式预设颜色：红、黄、蓝、黑、白 5 个，可输入颜色代码替换
    config_mod.DEFAULTS['annotation_colors'] = list(PRESET_ANNOTATION_COLORS)
    config_mod.ANNOTATION_COLORS_DEFAULT = list(PRESET_ANNOTATION_COLORS)
    config_mod.DEFAULTS['annotation_color'] = PRESET_ANNOTATION_COLORS[0]
    # 截图清晰度档位（默认 2K 超清）；纯文字转图片贴图开关默认关闭
    config_mod.DEFAULTS.setdefault('capture_quality', CAPTURE_QUALITY_DEFAULT)
    config_mod.DEFAULTS.setdefault('text_to_image_pin', False)
    # 贴图玻璃虚化边框：默认开启，默认仅上边框虚化
    config_mod.DEFAULTS.setdefault('pin_glass_border', True)
    config_mod.DEFAULTS.setdefault('pin_glass_sides', list(GLASS_SIDES_DEFAULT))
    config_mod.DEFAULTS.setdefault('pin_glass_sides_custom', False)
    # 贴图滚轮缩放基准：cursor = 鼠标所在点（默认）；topleft = 贴图左上角
    config_mod.DEFAULTS.setdefault('pin_zoom_anchor', 'cursor')
    # 任务栏左右偏移的屏幕宽度比例（跨电脑、跨缩放一致）
    config_mod.DEFAULTS.setdefault('taskbar_offset_x_ratio', None)
    config_mod.DEFAULTS.setdefault('taskbar_offset_right_ratio', None)
    config_mod.DEFAULTS.setdefault('hover_hotkey_preview_sec',
                                   HOVER_HOTKEY_PREVIEW_SEC)
    # 尺寸类设置的屏幕比例键；悬停浮窗「背景单独透明」默认关闭
    for _spec in RATIO_FIELD_SPECS.values():
        config_mod.DEFAULTS.setdefault(_spec[0], None)
    config_mod.DEFAULTS.setdefault('hover_bg_transparent',
                                   HOVER_BG_TRANSPARENT_DEFAULT)
    config_mod.DEFAULTS['hover_opacity'] = HOVER_OPACITY_DEFAULT
    config_mod.DEFAULTS.setdefault('hover_opacity_custom', False)
    # 截图 / 贴图总开关：默认开启，关闭后热键与托盘入口立即失效，配置持久化
    config_mod.DEFAULTS.setdefault('capture_enabled', True)
    config_mod.DEFAULTS.setdefault('pin_enabled', True)
    # 贴图右键菜单背景色：auto = 跟随 Windows 系统菜单色，可自定义十六进制颜色
    config_mod.DEFAULTS.setdefault('pin_menu_bg', 'auto')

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
        if key in RATIO_FIELD_SPECS:
            spec = RATIO_FIELD_SPECS[key]
            ratio = self.data.get(spec[0])
            if isinstance(ratio, (int, float)) and ratio > 0:
                return max(spec[2], min(spec[3], int(round(
                    float(ratio) * _screen_dim(spec[1])))))
            try:
                return max(spec[2], min(spec[3], int(v)))
            except (TypeError, ValueError):
                return v
        if key == 'hover_opacity':
            # 旧版默认整窗 50% 透明导致背景看起来「未开启透明也透明」；
            # 未手动改过不透明度的旧配置迁移为 100% 灰白背景板
            if (not bool(self.data.get('hover_opacity_custom', False))
                    and v == 50):
                return HOVER_OPACITY_DEFAULT
            return v
        if key == 'toolbar_folded':
            if list(v or []) == OLD_TOOLBAR_FOLDED:
                # 旧版默认折叠项迁移为当前默认（椭圆 / 保存 / 取消收进折叠面板）
                return list(DEFAULT_TOOLBAR_FOLDED)
            # 历史版本曾把默认折叠项置空；为空时同样按当前默认处理
            if not list(v or []):
                return list(DEFAULT_TOOLBAR_FOLDED)
            return list(v or [])
        if key == 'annotation_colors':
            cols = list(v or [])
            norm = [str(c).strip().upper() for c in cols
                    if re.fullmatch(r'#[0-9A-Fa-f]{6}', str(c).strip())]
            if not norm or [c.upper() for c in norm] == OLD_ANNOTATION_COLORS:
                return list(PRESET_ANNOTATION_COLORS)
            return norm[:5]
        if key == 'annotation_color' and str(v or '').upper() == '#E94242':
            return PRESET_ANNOTATION_COLORS[0]
        if key == 'pin_glass_sides':
            sides = _normalized_glass_sides(
                v if v is not None else GLASS_SIDES_DEFAULT)
            # 旧版默认四边全开：未在设置页手动改过时迁移为新默认（仅上边框）
            if (sides == GLASS_OLD_DEFAULT_SIDES
                    and not bool(self.data.get('pin_glass_sides_custom', False))):
                return list(GLASS_SIDES_DEFAULT)
            return sides
        return v

    config_mod.Config.get = cfg_get

    orig_cfg_set = config_mod.Config.set

    def cfg_set(self, key, value, notify=True):
        if key in RATIO_FIELD_SPECS:
            spec = RATIO_FIELD_SPECS[key]
            try:
                px = int(round(float(value)))
            except (TypeError, ValueError):
                return orig_cfg_set(self, key, value, notify)
            px, ratio = _ratio_clamped(spec, px)
            self.data[spec[0]] = ratio
            if self.data.get(key) == px:
                self.save()
                if notify:
                    self.changed.emit(key, px)
                return None
            return orig_cfg_set(self, key, px, notify)
        if key in ('taskbar_offset_x', 'taskbar_offset_right'):
            try:
                px = max(0, int(value))
            except (TypeError, ValueError):
                px = 0
            ratio_key = TASKBAR_OFFSET_SPECS[
                'left' if key == 'taskbar_offset_x' else 'right'][1]
            width = max(1, _current_screen_width())
            self.data[ratio_key] = round(px / float(width), 6)
            if self.data.get(key) == px:
                self.save()
                if notify:
                    self.changed.emit(key, px)
                return None
            return orig_cfg_set(self, key, px, notify)
        if key == 'pin_glass_sides':
            # 用户在设置页改动过后，不再按旧版默认值迁移
            self.data['pin_glass_sides_custom'] = True
        if key == 'hover_opacity':
            # 用户在设置页改动过不透明度后，按实际值生效（含手动设回 50%）
            self.data['hover_opacity_custom'] = True
        return orig_cfg_set(self, key, value, notify)

    config_mod.Config.set = cfg_set

    orig_cfg_update = config_mod.Config.update

    def cfg_update(self, mapping):
        """批量更新：尺寸类设置同样折算并保存屏幕比例（如设置窗口 _save_size）。"""
        if not mapping:
            return orig_cfg_update(self, mapping)
        m = dict(mapping)
        for key, spec in RATIO_FIELD_SPECS.items():
            if key not in m:
                continue
            try:
                px = int(round(float(m[key])))
            except (TypeError, ValueError):
                m.pop(key, None)
                continue
            px, ratio = _ratio_clamped(spec, px)
            m[key] = px
            self.data[spec[0]] = ratio
        return orig_cfg_update(self, m)

    config_mod.Config.update = cfg_update

    orig_capture = main_mod.Controller.capture

    def capture(self, *args, **kwargs):
        _cfg = getattr(self, 'cfg', None)
        if _cfg is not None and not bool(_cfg.get('capture_enabled', True)):
            win = getattr(self, 'capture_win', None)
            if win is not None and win.isVisible():
                try:
                    win.close()
                except Exception:
                    pass
            return None
        # 调色板处于模态时会截获鼠标输入，导致截图遮罩无法框选；先自动收起
        _close_active_color_dialogs()
        return orig_capture(self, *args, **kwargs)

    main_mod.Controller.capture = capture

    orig_pin_clip = main_mod.Controller.pin_clipboard

    def pin_clipboard(self, *args, **kwargs):
        _cfg = getattr(self, 'cfg', None)
        if _cfg is not None and not bool(_cfg.get('pin_enabled', True)):
            return None
        return orig_pin_clip(self, *args, **kwargs)

    main_mod.Controller.pin_clipboard = pin_clipboard

    orig_run = main_mod.run

    def run(argv=None):
        enable_dpi_awareness()
        return orig_run(argv)

    main_mod.run = run

    orig_ctrl_init = main_mod.Controller.__init__
    orig_open_settings = main_mod.Controller.open_settings

    global _ACTIVE_CTRL

    def ctrl_init(self, app, *args, **kwargs):
        init_app_style(app)
        _ACTIVE_CTRL = self
        ret = orig_ctrl_init(self, app, *args, **kwargs)
        # 屏幕分辨率 / DPI / 多显示器变化后自动重新贴底，避免任务栏滞留屏外
        dock = getattr(self, 'dock', None)
        if dock is not None and app is not None:
            def _on_screen_change(*_a, d=dock):
                try:
                    d.reanchor()
                except Exception:
                    pass
            scr = app.primaryScreen()
            if scr is not None:
                try:
                    scr.geometryChanged.connect(_on_screen_change)
                except Exception:
                    pass
            for sig in ('screenAdded', 'screenRemoved'):
                try:
                    getattr(app, sig).connect(_on_screen_change)
                except Exception:
                    pass
        # 第二十轮：启动空闲时后台预热设置窗口，托盘左键 / 右键菜单进入
        # 「选项设置」时只需 show()，不再等待 1~3 秒的控件树构建。
        # 若预热后配置发生变化则自动丢弃旧窗，下次按需重建，保证数据最新。
        QTimer.singleShot(1200, lambda c=self: _prewarm_settings(c))
        return ret

    def _prewarm_settings(ctl):
        if getattr(ctl, 'settings_win', None) is not None:
            return
        try:
            import app.settings_dialog as sd
            win = sd.SettingsDialog(
                ctl.cfg, ctl.stocks, ctl.updater, hotkeys=ctl.hotkeys)
            win.previewRequested.connect(
                lambda: ctl.dock.preview_hover(6))
            ctl.settings_win = win
            ctl._settings_prewarm_snapshot = dict(ctl.cfg.data)
            ctl._settings_prewarmed = True
        except Exception:
            pass

    def open_settings(self, *args, **kwargs):
        if getattr(self, '_settings_prewarmed', False):
            self._settings_prewarmed = False
            if (self.settings_win is not None
                    and dict(self.cfg.data)
                    != getattr(self, '_settings_prewarm_snapshot', None)):
                try:
                    self.settings_win.close()
                except Exception:
                    pass
                self.settings_win = None
        return orig_open_settings(self, *args, **kwargs)

    main_mod.Controller.__init__ = ctrl_init
    main_mod.Controller.open_settings = open_settings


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
        # 仅右键菜单打开时暂缓置顶，避免盖住菜单；其他弹出层（悬停浮窗、
        # 调色板等）不应阻断任务栏 Z 序重申，否则任务栏会被其他窗口盖住。
        app = QApplication.instance()
        popup = app.activePopupWidget() if app is not None else None
        if isinstance(popup, QMenu):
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


def _current_screen_width(widget=None):
    """当前主屏（或控件所在屏）的 Qt 逻辑宽度。"""
    app = QApplication.instance()
    screen = None
    try:
        if widget is not None and widget.screen() is not None:
            screen = widget.screen()
    except Exception:
        screen = None
    if screen is None and app is not None:
        screen = app.primaryScreen()
    try:
        return max(1, int(screen.geometry().width())) if screen is not None else 1920
    except Exception:
        return 1920


def _screen_dim(axis='w', widget=None):
    """当前屏幕逻辑宽 / 高（用于把尺寸类设置换算成比例）。"""
    app = QApplication.instance()
    screen = None
    try:
        if widget is not None and widget.screen() is not None:
            screen = widget.screen()
    except Exception:
        screen = None
    if screen is None and app is not None:
        try:
            screen = app.primaryScreen()
        except Exception:
            screen = None
    try:
        g = screen.geometry() if screen is not None else None
    except Exception:
        g = None
    if g is None:
        return 1920 if axis == 'w' else 1080
    val = g.width() if axis == 'w' else g.height()
    return max(1, int(val))


def _ratio_clamped(spec, value):
    """把像素值限制在规格范围内并折算为屏幕比例（保留 6 位小数）。"""
    key, axis, lo, hi = spec
    try:
        px = int(round(float(value)))
    except (TypeError, ValueError):
        px = lo
    px = max(lo, min(hi, px))
    return px, round(px / float(_screen_dim(axis)), 6)


def _taskbar_offset_px(cfg, side, width, persist=True):
    """读取任务栏左侧/右侧距边缘的逻辑像素。

    优先按保存的「屏幕逻辑宽度比例」换算，这样在不同分辨率、不同系统缩放
    （100%/125%/150%…）与字体大小下，距边缘的相对位置比例保持一致；
    旧配置没有比例时按当前屏幕宽度折算一次并写回。
    """
    px_key, ratio_key, default = TASKBAR_OFFSET_SPECS[side]
    width = max(1, int(width))
    try:
        ratio = cfg.get(ratio_key)
    except Exception:
        ratio = None
    if ratio is not None:
        try:
            return max(0, int(round(float(ratio) * width)))
        except (TypeError, ValueError):
            pass
    try:
        px = max(0, int(cfg.get(px_key, default)))
    except (TypeError, ValueError):
        px = default
    if persist:
        try:
            cfg.set(ratio_key, round(px / float(width), 6), notify=False)
        except Exception:
            pass
    return px


def patch_taskbar_dock():
    import app.taskbar_dock as dock_mod

    # ---- 右键菜单精简：移除「关闭窗口」「退出」两个入口 ----
    # 注意：变量名不能与下方既有 show_menu 补丁共用（同一作用域的闭包单元
    # 会被重新绑定导致自环），这里统一使用 _r12 后缀。
    orig_show_menu_r12 = dock_mod.TaskbarDock._show_menu
    _BLOCKED_MENU_TEXTS = ('关闭窗口', '退出')

    def show_menu_r12(self, *args, **kwargs):
        orig_qmenu_r12 = dock_mod.QMenu

        class _FilteredMenu(orig_qmenu_r12):
            """临时代理：构建本菜单时拦截被移除的菜单项。"""

            def addAction(self, *a, **k):
                try:
                    for x in a[:2]:
                        txt = None
                        if isinstance(x, str):
                            txt = x
                        elif hasattr(x, 'text'):
                            try:
                                txt = x.text()
                            except Exception:
                                txt = None
                        if isinstance(txt, str) and txt.strip() in _BLOCKED_MENU_TEXTS:
                            return None
                except Exception:
                    pass
                return super().addAction(*a, **k)

        dock_mod.QMenu = _FilteredMenu
        try:
            return orig_show_menu_r12(self, *args, **kwargs)
        finally:
            dock_mod.QMenu = orig_qmenu_r12

    dock_mod.TaskbarDock._show_menu = show_menu_r12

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
        width = max(1, s.width())
        if right_side:
            offset = _taskbar_offset_px(self.cfg, 'right', width)
            x = s.right() - self.width() - offset
        else:
            offset = _taskbar_offset_px(self.cfg, 'left', width)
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

    # 第十五轮：任务栏偶发消失自愈。Windows 在全屏切换、Explorer 重启、
    # 锁屏恢复后可能隐藏或降级 Qt.Tool 置顶窗口；只要任务栏开关仍为开启，
    # 每次重贴底 / 重申 Z 序 / 应用样式时都自动恢复可见并重启保活定时器。
    orig_ensure_topmost = dock_mod.TaskbarDock._ensure_topmost
    orig_apply_style = dock_mod.TaskbarDock.apply_style

    def _dock_visible(d):
        try:
            return bool(d.isVisible())
        except Exception:
            return True

    def _dock_revive(d):
        try:
            d.show()
            d.raise_()
        except Exception:
            pass

    def ensure_topmost(self):
        enabled = bool(self.cfg.get('taskbar_enabled', True))
        if enabled and not _dock_visible(self):
            _dock_revive(self)
        try:
            return orig_ensure_topmost(self)
        finally:
            if enabled and not _dock_visible(self):
                _dock_revive(self)

    def apply_style(self):
        res = orig_apply_style(self)
        # 修复原程序样式表运算符优先级 bug：
        # 'QWidget{background:%s;}' % 'transparent' if transparent else bg
        # 在非透明时把整段 QSS 替换成纯颜色字符串，导致自定义背景色无反应。
        try:
            bg = str(self.cfg.get('taskbar_bg', 'transparent'))
            if bg.lower() != 'transparent':
                self.setStyleSheet(
                    'QWidget{background:%s;} QLabel{background:transparent;}' % bg)
        except Exception:
            pass
        if bool(self.cfg.get('taskbar_enabled', True)):
            if not _dock_visible(self):
                _dock_revive(self)
            else:
                try:
                    self.raise_()
                except Exception:
                    pass
            for t in ('reanchor_timer', 'topmost_timer', 'hover_timer'):
                timer = getattr(self, t, None)
                if timer is not None:
                    try:
                        if not timer.isActive():
                            timer.start()
                    except Exception:
                        pass
        return res

    def reanchor_guarded(self):
        if bool(self.cfg.get('taskbar_enabled', True)) and not _dock_visible(self):
            _dock_revive(self)
        return reanchor(self)

    dock_mod.QMenu = _MenuWithReset
    dock_mod.TaskbarDock._show_menu = show_menu
    dock_mod.TaskbarDock._ensure_topmost = ensure_topmost
    dock_mod.TaskbarDock.apply_style = apply_style
    dock_mod.TaskbarDock.refresh_text = refresh_text
    dock_mod.TaskbarDock.reanchor = reanchor_guarded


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


def _mouse_left_button_down():
    """当前物理鼠标左键是否仍处于按下状态（原生拖动结束检测）。"""
    if sys.platform == 'win32':
        try:
            return bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)
        except Exception:
            pass
    try:
        return bool(QApplication.mouseButtons() & Qt.LeftButton)
    except Exception:
        return False


def patch_hover_popup():
    import app.hover_popup as hp

    orig_init = hp.HoverQuotePopup.__init__

    def popup_init(self, cfg):
        orig_init(self, cfg)
        # 始终启用透明窗口属性：圆角与「背景单独透明」开关可实时切换而无需重建窗口
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        try:
            self.scroll.viewport().setObjectName('hoverScrollViewport')
        except Exception:
            pass
        self._drag_origin = None
        self._drag_start = None
        self._drag_moved = False
        self._native_drag = False
        poll = QTimer(self)
        poll.setInterval(30)
        poll.timeout.connect(self._poll_native_drag)
        self._drag_poll = poll
        app = QApplication.instance()
        if app is not None:
            app.setProperty('snipaste_config', cfg)
            # 应用级过滤：覆盖 set_rows 动态新建的子控件，避免拖拽中途失效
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

    def end_native_drag(self):
        """原生拖动结束：归位到屏幕范围内并按比例记忆位置。"""
        poll = getattr(self, '_drag_poll', None)
        if poll is not None:
            poll.stop()
        self._native_drag = False
        origin = getattr(self, '_drag_origin', None)
        if origin is not None and self.pos() != origin:
            g = _hover_screen_geometry(self)
            x = max(g.left(), min(self.x(), g.right() - self.width()))
            y = max(g.top(), min(self.y(), g.bottom() - self.height()))
            if (x, y) != (self.x(), self.y()):
                self.move(x, y)
            self._drag_moved = True
            _save_hover_ratio(self)
        self._drag_start = None
        self._drag_origin = None
        self._drag_moved = False

    def poll_native_drag(self):
        if not getattr(self, '_native_drag', False):
            poll = getattr(self, '_drag_poll', None)
            if poll is not None:
                poll.stop()
            return
        if _mouse_left_button_down():
            return
        end_native_drag(self)

    def eventFilter(self, obj, event):
        if obj is not self and not (isinstance(obj, QWidget)
                                    and self.isAncestorOf(obj)):
            return False
        if isinstance(obj, QScrollBar):
            return False
        t = event.type()
        if getattr(self, '_native_drag', False):
            if t == QEvent.MouseMove:
                return True
            if t == QEvent.MouseButtonRelease:
                end_native_drag(self)
                return True
            return super(hp.HoverQuotePopup, self).eventFilter(obj, event)
        if t == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            if obj is self or isinstance(obj, QWidget):
                self.raise_()
                self._drag_start = event.globalPosition().toPoint()
                self._drag_origin = self.pos()
                self._drag_moved = False
                # 优先交给系统原生拖动（DWM 逐帧移动，无阻塞不丢帧）；
                # 平台不支持时回退到手动移动。
                started = False
                wh = self.windowHandle()
                if wh is not None:
                    poll = getattr(self, '_drag_poll', None)
                    if poll is not None:
                        poll.start()
                    try:
                        started = bool(wh.startSystemMove())
                    except Exception:
                        started = False
                if started:
                    self._native_drag = True
                    return True
                poll = getattr(self, '_drag_poll', None)
                if poll is not None:
                    poll.stop()
                # 回退：抓取鼠标，拖动时即使光标短暂离开浮窗也持续收到事件
                try:
                    self.grabMouse()
                except Exception:
                    pass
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
            if self.pos() != self._drag_origin:
                self._drag_moved = True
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

    # ---- 悬停浮窗：背景单独透明（文字自动加阴影），默认关闭 ----
    orig_apply_style = hp.HoverQuotePopup.apply_style
    orig_set_rows = hp.HoverQuotePopup.set_rows

    def _hover_shadow(popup):
        enabled = bool(getattr(popup, '_bg_transparent', False))
        for lb in list(getattr(popup, '_pool', []) or []):
            eff = lb.graphicsEffect()
            if enabled and not lb.isHidden():
                if not isinstance(eff, QGraphicsDropShadowEffect):
                    eff = QGraphicsDropShadowEffect(lb)
                    eff.setBlurRadius(5.0)
                    eff.setOffset(0.0, 1.0)
                    eff.setColor(QColor(0, 0, 0, 170))
                    lb.setGraphicsEffect(eff)
            elif eff is not None:
                lb.setGraphicsEffect(None)

    def apply_style(self):
        transparent = bool(self.cfg.get('hover_bg_transparent',
                                        HOVER_BG_TRANSPARENT_DEFAULT))
        self._bg_transparent = transparent
        orig_apply_style(self)
        try:
            opacity = max(0, min(100, int(self.cfg.get(
                'hover_opacity', HOVER_OPACITY_DEFAULT))))
        except (TypeError, ValueError):
            opacity = HOVER_OPACITY_DEFAULT
        bg = QColor(str(getattr(self, '_bg', '#F0F0F0') or '#F0F0F0'))
        if not bg.isValid():
            bg = QColor('#F0F0F0')
        lum = 0.299 * bg.red() + 0.587 * bg.green() + 0.114 * bg.blue()
        dark = lum < 128
        border = ('rgba(255,255,255,80)' if dark
                  else 'rgba(100,116,139,90)')
        handle = ('rgba(255,255,255,160)' if dark
                  else 'rgba(100,116,139,150)')
        # 分层窗口按像素 alpha 命中：浮窗本体、滚动视口与页面都铺同一底色，
        # 且 alpha 至少为 2，既保证「背景单独透明」时视觉透明，
        # 又保证任意位置（含背景空白处）都能点击拖动而不穿透到桌面。
        # 未开启透明时默认 alpha=255，显示与 Windows 菜单栏一致的灰白色背景板。
        alpha = 2 if transparent else max(2, round(255 * opacity / 100.0))
        rgba = 'rgba(%d,%d,%d,%d)' % (bg.red(), bg.green(), bg.blue(), alpha)
        self.setStyleSheet(
            'QWidget#hoverPopup{background:%s;'
            'border:1px solid %s;border-radius:8px;}'
            'QScrollArea#hoverScroll{background:%s;border:none;}'
            'QWidget#hoverScrollViewport{background:%s;}'
            'QWidget#hoverPage{background:%s;}'
            'QLabel{background:transparent;}'
            'QScrollBar:vertical{background:transparent;width:6px;margin:0;}'
            'QScrollBar::handle:vertical{background:%s;border-radius:3px;'
            'min-height:16px;}'
            'QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0;}'
            'QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{'
            'background:transparent;}'
            % (rgba, border, rgba, rgba, rgba, handle))
        # 整窗不透明度固定 100%：背景板透明度由底色 alpha 控制，文字始终清晰，
        # 不会因旧版「整窗 50% 透明」让默认背景看起来透明。
        self.setWindowOpacity(1.0)
        _hover_shadow(self)

    def set_rows(self, rows):
        orig_set_rows(self, rows)
        if getattr(self, '_bg_transparent', False):
            _hover_shadow(self)

    hp.HoverQuotePopup.__init__ = popup_init
    hp.HoverQuotePopup.apply_style = apply_style
    hp.HoverQuotePopup.set_rows = set_rows
    hp.HoverQuotePopup.place = place
    hp.HoverQuotePopup.eventFilter = eventFilter
    hp.HoverQuotePopup.end_native_drag = end_native_drag
    hp.HoverQuotePopup._poll_native_drag = poll_native_drag

    # 拖动期间禁止任务栏定时隐藏/重新定位浮窗，避免「拖着拖着停住」
    import app.taskbar_dock as dock_mod
    orig_tick = dock_mod.TaskbarDock._hover_tick
    orig_place_hover = dock_mod.TaskbarDock._place_hover
    orig_toggle_hover = dock_mod.TaskbarDock.toggle_hover
    orig_hide_hover = dock_mod.TaskbarDock._hide_hover

    def _stop_transient(dock):
        dock._hover_transient_until = 0
        tm = getattr(dock, '_hover_transient_timer', None)
        if tm is not None:
            try:
                tm.stop()
            except Exception:
                pass

    def _preview_seconds(dock):
        try:
            v = float(dock.cfg.get('hover_hotkey_preview_sec',
                                   HOVER_HOTKEY_PREVIEW_SEC))
        except (TypeError, ValueError):
            v = HOVER_HOTKEY_PREVIEW_SEC
        return max(1.0, min(60.0, v))

    def _on_transient_timeout(dock):
        p = getattr(dock, 'hover_popup', None)
        if p is not None and getattr(p, '_drag_start', None) is not None:
            tm = getattr(dock, '_hover_transient_timer', None)
            if tm is not None:
                tm.start(250)
            return
        hide_hover(dock)

    def hide_hover(self):
        _stop_transient(self)
        return orig_hide_hover(self)

    def toggle_hover(self):
        """全局热键显示/隐藏悬停浮窗。

        启用自动悬停时：显示后固定，直到再按一次热键；
        关闭「启用」后：热键仍可唤出浮窗，但只短暂停留数秒（默认 4 秒）后
        自动消失，不再永久钉在桌面。
        """
        p = getattr(self, 'hover_popup', None)
        if p is None:
            return orig_toggle_hover(self)
        if p.isVisible():
            self._hide_hover()
            return
        enabled = bool(self.cfg.get('hover_enabled', True))
        _stop_transient(self)
        self._hover_force_until = 0
        p.apply_style()
        if enabled:
            self._hover_hotkey_pinned = True
            self._place_hover()
            return
        self._hover_hotkey_pinned = False
        sec = _preview_seconds(self)
        self._hover_transient_until = time.monotonic() + sec
        tm = getattr(self, '_hover_transient_timer', None)
        if tm is None:
            tm = QTimer(self)
            tm.setSingleShot(True)
            tm.timeout.connect(lambda d=self: _on_transient_timeout(d))
            self._hover_transient_timer = tm
        tm.start(max(300, int(sec * 1000)))
        self._place_hover()

    def hover_tick(self):
        p = getattr(self, 'hover_popup', None)
        if p is not None and getattr(p, '_drag_start', None) is not None:
            return
        until = getattr(self, '_hover_transient_until', 0) or 0
        if until:
            if time.monotonic() < until:
                return
            self._hide_hover()
            return
        return orig_tick(self)

    def place_hover(self):
        p = getattr(self, 'hover_popup', None)
        if p is not None and getattr(p, '_drag_start', None) is not None:
            return
        # 每次浮窗显示前重读配置刷新样式：背景颜色 / 背景单独透明等
        # 修改后立即生效，无需重启程序
        if p is not None:
            try:
                p.apply_style()
            except Exception:
                pass
        return orig_place_hover(self)

    dock_mod.TaskbarDock._hide_hover = hide_hover
    dock_mod.TaskbarDock.toggle_hover = toggle_hover
    dock_mod.TaskbarDock._hover_tick = hover_tick
    dock_mod.TaskbarDock._place_hover = place_hover


# ---------------------------------------------------------------------------
# 问题 3：删除 ＋框选 / －框选，折叠面板改为点击固定展开第三行
# ---------------------------------------------------------------------------
def patch_capture():
    import app.capture as cap

    cap.CaptureOverlay.BAR_QSS = (
        str(cap.CaptureOverlay.BAR_QSS)
        + '\nQToolButton#dashedBtn{min-width:44px;padding:2px 4px;font-size:11px;}'
        + 'QToolButton#dashedBtn:checked{background:#4D90FE;color:white;}\n')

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

        # 虚线样式：默认不勾选，矩形 / 椭圆等圈选类绘制虚线边框
        self.btn_dashed = QToolButton(sb)
        self.btn_dashed.setObjectName('dashedBtn')
        self.btn_dashed.setText('┄ 虚线')
        self.btn_dashed.setCheckable(True)
        self.btn_dashed.setChecked(bool(getattr(self, 'dashed', False)))
        self.btn_dashed.setToolTip('虚线边框矩形 / 椭圆（默认不勾选，再次点击取消）')
        self.btn_dashed.toggled.connect(self._set_dashed)
        hw.addWidget(self.btn_dashed)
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

    def _set_dashed(self, checked):
        self.dashed = bool(checked)
        self.cfg.set('annotation_dashed', self.dashed)

    def _draw_draft(self, p):
        """草稿虚线/实线与最终标注保持一致。"""
        it = self._draft
        if not it:
            return
        t = it.get('type')
        dashed = bool(it.get('dashed', False)) and t in ('rect', 'ellipse')
        style = Qt.DashLine if dashed else Qt.SolidLine
        pen = QPen(QColor(it.get('color', '#E94242')),
                   it.get('width', 3), style, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(QBrush(QColor(it.get('color', '#E94242')))
                   if it.get('filled', False) and t in ('rect', 'ellipse')
                   else QBrush(Qt.NoBrush))
        if t in ('pen', 'mosaic'):
            pts = it.get('points', [])
            if len(pts) > 1:
                p.drawPolyline(QPolygonF([QPointF(x) for x in pts]))
        elif t == 'rect':
            p.drawRect(QRect(it['a'], it['b']).normalized())
        elif t == 'ellipse':
            p.drawEllipse(QRect(it['a'], it['b']).normalized())
        elif t == 'arrow':
            self._draw_arrow(p, it['a'], it['b'])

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
        """自定义颜色：中文置顶调色板，避免被全屏置顶截图遮罩压在底层。"""
        initial = QColor(getattr(self, 'color', PRESET_ANNOTATION_COLORS[0]))
        dlg = _FusionColorDialog(initial)
        dlg.setWindowTitle('选择标注颜色')
        dlg.setWindowFlags(dlg.windowFlags() | Qt.WindowStaysOnTopHint)
        dlg.raise_()
        dlg.activateWindow()
        try:
            if dlg.exec() == QColorDialog.Accepted:
                c = dlg.selectedColor()
                if c.isValid():
                    self._set_annotation_color(c.name())
        finally:
            try:
                _ACTIVE_COLOR_DIALOGS.remove(dlg)
            except ValueError:
                pass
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
        item = orig_new_item(self, pos)
        if isinstance(item, dict) and item.get('type') in ('rect', 'ellipse'):
            item['dashed'] = bool(getattr(self, 'dashed', False))
        return item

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
    cap.CaptureOverlay._set_dashed = _set_dashed
    cap.CaptureOverlay._draw_draft = _draw_draft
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
    orig_on_cfg_changed = cap.CaptureOverlay._on_cfg_changed

    def overlay_init(self, cfg, virtual_geometry):
        _close_active_color_dialogs()
        orig_init(self, cfg, virtual_geometry)
        self.dashed = bool(self.cfg.get('annotation_dashed', False))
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

    def on_cfg_changed(self, key, value):
        res = orig_on_cfg_changed(self, key, value)
        if key == 'annotation_dashed':
            self.dashed = bool(value)
            b = getattr(self, 'btn_dashed', None)
            if b is not None:
                b.blockSignals(True)
                b.setChecked(bool(value))
                b.blockSignals(False)
        return res

    cap.CaptureOverlay.__init__ = overlay_init
    cap.CaptureOverlay._on_cfg_changed = on_cfg_changed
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

    def _paint_vector(self, p, it):
        """绘制一个矢量标注项（矩形 / 椭圆 / 箭头 / 画笔 / 文字）。"""
        typ = it.get('type')
        if typ == 'mosaic':
            return
        style = (Qt.DashLine
                 if bool(it.get('dashed', False)) and typ in ('rect', 'ellipse')
                 else Qt.SolidLine)
        p.setPen(QPen(QColor(it.get('color', '#E94242')),
                      it.get('width', 3), style,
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

    def _render_annotations(self):
        """按添加顺序逐项合成：后用的效果覆盖在前一项合成结果之上。

        马赛克对其下方已合成的底图 + 标注整体做像素化（先框选再马赛克时，
        框选也会被马赛克化并保留在块状结果中）；之后添加的矢量标注直接画在
        马赛克之上。先马赛克后框选同理。
        """
        dpr = getattr(self, 'dpr', 1.0)
        self.annotation.fill(Qt.transparent)
        p = QPainter(self.annotation)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.scale(dpr, dpr)
        for it in self.items:
            if it.get('type') == 'mosaic':
                self._paint_mosaic(p, it)
            else:
                self._paint_vector(p, it)
        p.end()

    def _mosaic_composite(self):
        """把底图与当前标注层合成后整体像素化为马赛克（物理像素 1:1）。"""
        dpr = getattr(self, 'dpr', 1.0)
        w, h = self.annotation.width(), self.annotation.height()
        base = self.base.toImage().convertToFormat(QImage.Format_ARGB32)
        base.setDevicePixelRatio(1.0)
        if base.size() != self.annotation.size():
            base = base.scaled(w, h, Qt.IgnoreAspectRatio,
                               Qt.SmoothTransformation)
        comp = base.copy()
        cp = QPainter(comp)
        cp.drawImage(0, 0, self.annotation)
        cp.end()
        block = max(2, int(self.mosaic_block * dpr))
        small = comp.scaled(max(1, w // block), max(1, h // block),
                            Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        small.setDevicePixelRatio(1.0)
        out = small.scaled(w, h, Qt.IgnoreAspectRatio, Qt.FastTransformation)
        out.setDevicePixelRatio(1.0)
        return out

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
        tmp = self._mosaic_composite()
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
        global LAST_CAPTURE_NATIVE, LAST_CAPTURE_HI_SIG
        global LAST_CAPTURE_HI_IMG, LAST_CAPTURE_HI_KEY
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
            # 保留原生 1:1 截图：贴图以 100% 显示时按屏幕物理像素 1:1 直出，
            # 避免超清母版缩回屏幕分辨率时二次插值导致发虚。
            native = out.copy()
            native.setDevicePixelRatio(dpr)
            LAST_CAPTURE_NATIVE = QPixmap.fromImage(native)
            LAST_CAPTURE_HI_SIG = (tw, th, ss)
            LAST_CAPTURE_HI_IMG = hi.copy()
            pix = QPixmap.fromImage(hi)
            LAST_CAPTURE_HI_KEY = pix.cacheKey()
            return pix
        out.setDevicePixelRatio(dpr)
        LAST_CAPTURE_PIX = (ow, oh, dpr)
        LAST_CAPTURE_NATIVE = None
        LAST_CAPTURE_HI_SIG = None
        LAST_CAPTURE_HI_IMG = None
        LAST_CAPTURE_HI_KEY = None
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
    cap.CaptureOverlay._paint_vector = _paint_vector
    cap.CaptureOverlay._mosaic_composite = _mosaic_composite
    cap.CaptureOverlay._paint_mosaic = _paint_mosaic
    cap.CaptureOverlay._draw_arrow = _draw_arrow
    cap.CaptureOverlay._draw_magnifier = _draw_magnifier
    cap.CaptureOverlay.paintEvent = paintEvent
    cap.CaptureOverlay.result_pixmap = result_pixmap


# ---------------------------------------------------------------------------
# 问题 1 / 2 / 5：所有窗口的弹性、不可压缩布局
# ---------------------------------------------------------------------------
_MAX = 16777215
# 内容较长、需要完整显示文本的输入框所属标题
_LONG_TEXT_LABELS = ('保存文件夹', '文件名规则', '文件夹', '路径', '地址', '命名规则', '更新地址')
# 右侧无其它控件时，备注小字可用最小宽度（让关键内容保持同一行）
_HINT_MIN_WIDTH = 440


def _input_compact_height(w):
    """按当前字体计算紧凑输入框高度，文字不裁切且随系统缩放等比变化。"""
    line = w.fontMetrics().height()
    return max(28, min(36, line + 12))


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


def _fit_control_width(w, cap=360):
    """按最长选项 + 少量余量收紧控件宽度，文字水平/垂直居中。"""
    if w is None:
        return
    fm = w.fontMetrics()
    if isinstance(w, QComboBox):
        longest = max([fm.horizontalAdvance(w.itemText(i))
                       for i in range(w.count())] or [0])
        need = max(110, min(380, longest + 72))
    elif isinstance(w, QSpinBox):
        longest = max(fm.horizontalAdvance(str(w.value())),
                      fm.horizontalAdvance('100 %'))
        need = max(96, min(140, longest + 52))
    elif isinstance(w, QLineEdit):
        longest = max(fm.horizontalAdvance(w.text() or ''),
                      fm.horizontalAdvance(w.placeholderText() or ''))
        need = max(110, min(cap, longest + 28))
    elif isinstance(w, QPushButton):
        if w.objectName() in ('colorSwatch', 'liveColorPicker',
                              'solidBtn', 'dashedBtn'):
            return
        if (w.parentWidget() is not None
                and w.parentWidget().objectName() == 'arrangeSplit'):
            return
        if 0 < w.maximumWidth() < _MAX and w.maximumWidth() == w.minimumWidth():
            return
        need = max(72, min(260, fm.horizontalAdvance(w.text() or '') + 24))
    else:
        return
    w.setMinimumWidth(need)
    w.setMaximumWidth(need)
    w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    if isinstance(w, (QLineEdit, QComboBox, QSpinBox)):
        ch = _input_compact_height(w)
        w.setMinimumHeight(ch)
        w.setMaximumHeight(ch)
    if hasattr(w, 'setAlignment'):
        w.setAlignment(Qt.AlignCenter)


def _center_input_lineedit(w):
    """把 SpinBox / ComboBox 内部文本区几何校正到可见区域正中心。

    Qt 默认按内容边距计算内部 QLineEdit，上下 padding 会把它整体下移；
    这里扣除上下按键 / 下拉箭头占位后直接对齐内部文本区，实现真正的
    「上下居中、左右水平居中」，且不改变按键与下拉行为。
    """
    if not isinstance(w, (QSpinBox, QComboBox)):
        return
    le = w.lineEdit() if isinstance(w, QComboBox) else w.findChild(QLineEdit)
    if le is None:
        return
    le.setAlignment(Qt.AlignCenter)
    h = w.height()
    reserve = 30 if isinstance(w, QComboBox) else 26
    lw = w.width() - 1 - reserve
    if h < 8 or lw < 8:
        return
    geom = QRect(1, 0, lw, h)
    if le.geometry() != geom:
        le.setGeometry(geom)


def _center_input_text(root):
    """所有输入框文字按实际可见文本区水平/垂直居中。

    QSpinBox 的上下按键、QComboBox 的下拉箭头不计入可见文本区，
    因此先校正内部 QLineEdit 几何再居中，不改变下拉 5 项与选择行为。
    """
    if root is None:
        return
    for w in root.findChildren(QSpinBox):
        w.setAlignment(Qt.AlignCenter)
        le = w.findChild(QLineEdit)
        if le is not None:
            le.setAlignment(Qt.AlignCenter)
        _center_input_lineedit(w)
    for w in root.findChildren(QLineEdit):
        if w.objectName() == 'qt_spinbox_lineedit':
            continue
        if bool(w.property('r19LeftAlign')):
            w.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            continue
        par = w.parentWidget()
        if not isinstance(par, (QSpinBox, QComboBox)):
            w.setAlignment(Qt.AlignCenter)
    for w in root.findChildren(QComboBox):
        was_editable = w.isEditable()
        if not was_editable:
            w.setEditable(True)
            w.setInsertPolicy(QComboBox.NoInsert)
        le = w.lineEdit()
        if le is not None:
            if not was_editable:
                le.setReadOnly(True)
            le.setAlignment(Qt.AlignCenter)
        _center_input_lineedit(w)


def _align_output_rows(root):
    """截图-输出：保存文件夹与文件名规则输入框沿同一网格线对齐、同宽同高。"""
    out = next((g for g in root.findChildren(QGroupBox)
                if g.title().startswith('输出（')), None)
    if out is None:
        return
    lay = out.layout()
    if not isinstance(lay, QFormLayout):
        return
    rows = []
    for r in range(lay.rowCount()):
        li = lay.itemAt(r, QFormLayout.LabelRole)
        fi = lay.itemAt(r, QFormLayout.FieldRole)
        lw = li.widget() if li is not None else None
        fw = fi.widget() if fi is not None else None
        if isinstance(lw, QLabel) and lw.text() in ('保存文件夹', '文件名规则'):
            le = fw.findChild(QLineEdit) if fw is not None else None
            if le is not None:
                rows.append((lw, fw, le))
    if len(rows) < 2:
        return
    fm = rows[0][2].fontMetrics()
    need = max(fm.horizontalAdvance(le.text() or '') for _l, _f, le in rows)
    sa = next((s for s in root.findChildren(QScrollArea) if s.isVisible()), None)
    avail = (sa.viewport().width() if sa is not None else root.width()) or 900
    out_w = min(max(300, min(520, need + 40)), max(180, avail - 260))
    ch = _input_compact_height(rows[0][2])
    for lw, fw, le in rows:
        hl = fw.layout()
        if isinstance(hl, QHBoxLayout):
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(8)
            for k in range(hl.count()):
                b = hl.itemAt(k).widget()
                if isinstance(b, QPushButton):
                    b.setMinimumHeight(ch)
                    b.setMaximumHeight(ch)
        le.setMinimumWidth(out_w)
        le.setMaximumWidth(out_w)
        le.setMinimumHeight(ch)
        le.setMaximumHeight(ch)
        # 第十九轮：保存文件夹输入框按左侧对齐，文件名规则保持居中
        left_align = lw.text() == '保存文件夹'
        le.setProperty('r19LeftAlign', left_align)
        le.setAlignment(Qt.AlignLeft | Qt.AlignVCenter
                        if left_align else Qt.AlignCenter)
        le.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        fw.setMinimumHeight(ch)
        fw.setMaximumHeight(ch)
        lw.setMinimumHeight(ch)
        lw.setMaximumHeight(ch)
        lw.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    lay.setVerticalSpacing(12)


def _adapt_arrange_grid(root, avail):
    """窄窗口下收紧「排列方式」网格间距与标签列，保证右边框完整显示。"""
    g = next((l for l in root.findChildren(QGridLayout)
              if l.objectName() == 'r13ArrangeGrid'), None)
    if g is None:
        return
    tight = avail < 840
    g.setHorizontalSpacing(4 if tight else 8)
    indent = 16 if tight else 24
    lbl_w = 48 if tight else 60
    g.setColumnMinimumWidth(0, indent)
    g.setColumnMinimumWidth(1, lbl_w)
    g.setColumnMinimumWidth(4, lbl_w)
    for w in root.findChildren(QLabel):
        if bool(w.property('arrangeColorLabel')) or bool(
                w.property('arrangeOpacityLabel')):
            w.setFixedWidth(lbl_w)


def _tighten_settings_layouts(root):
    """设置页统一：标题与控件垂直中心对齐、控件紧凑居中、列宽按内容收紧。"""
    if root is None:
        return
    # 备注小字与长文本输入框的最小宽度必须随可见视口收缩，
    # 否则窄窗口下内容最小宽度大于视口，右侧边框线会被窗口裁掉
    sa = next((s for s in root.findChildren(QScrollArea) if s.isVisible()), None)
    # 顶层窗口刚 Resize 时内层视口可能尚未同步收缩，取两者较小值避免窄窗口误判
    avail = min(sa.viewport().width() if sa is not None else root.width(),
                max(320, root.width() - 24)) or 900
    hint_min_w = max(180, min(_HINT_MIN_WIDTH, avail - 320))
    long_min_w = max(180, min(320, avail - 240))
    _adapt_arrange_grid(root, avail)
    for lay in root.findChildren(QLayout):
        if isinstance(lay, QFormLayout):
            # 所有行标题与对应控件保持同一水平中心线；控件本身不拉宽，
            # 多余空间留在表单右侧，避免标题与输入框之间出现巨大空隙。
            lay.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lay.setFieldGrowthPolicy(QFormLayout.FieldsStayAtSizeHint)
            lay.setHorizontalSpacing(12)
            lay.setVerticalSpacing(8)
            name_label = getattr(root, 'lbl_name', None)
            name_min_w = (max(hint_min_w,
                              name_label.fontMetrics().horizontalAdvance(
                                  '可用：$yyyy-MM-dd_HH-mm-ss$ / $date$ / $time$ / $timestamp$') + 24)
                          if name_label is not None else hint_min_w)
            for r in range(lay.rowCount()):
                li = lay.itemAt(r, QFormLayout.LabelRole)
                fi = lay.itemAt(r, QFormLayout.FieldRole)
                lw = li.widget() if li is not None else None
                fw = fi.widget() if fi is not None else None
                label_text = lw.text() if isinstance(lw, QLabel) else ''
                if isinstance(lw, QLabel):
                    natural = lw.fontMetrics().horizontalAdvance(
                        lw.text() or '')
                    lw.setMinimumWidth(natural + 4)
                    lw.setMaximumWidth(natural + 8)
                    # QFormLayout 的标签单元格高度只取标签自身高度；把标题高度
                    # 抬到与同行控件一致，文字再垂直居中，才能真正同一水平中心线
                    if isinstance(fw, (QLineEdit, QComboBox, QSpinBox)):
                        lw.setMinimumHeight(_input_compact_height(fw))
                    elif isinstance(fw, (QCheckBox, QPushButton, QAbstractButton)):
                        lw.setMinimumHeight(max(22, _true_size_hint_height(fw)))
                    # 多行说明（如悬停浮窗「说明」）：标题与首行小字顶对齐，
                    # 避免小字垂直居中后首行比标题低半行
                    multiline_note = (isinstance(fw, QLabel)
                                      and fw.wordWrap()
                                      and _true_size_hint_height(fw) > 24)
                    lw.setAlignment(Qt.AlignLeft | (
                        Qt.AlignTop if multiline_note else Qt.AlignVCenter))
                    lw.setWordWrap(False)
                    lw.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                if isinstance(fw, (QLineEdit, QComboBox, QSpinBox,
                                   QPushButton)):
                    _fit_control_width(fw)
                elif isinstance(fw, QLabel):
                    # 右侧无其它控件时拉长备注小字，让关键内容尽量同一行
                    is_note = (fw is name_label
                               or bool(fw.property('hint'))
                               or bool(label_text))
                    fw.setMinimumWidth(
                        name_min_w if fw is name_label
                        else (hint_min_w if is_note else 0))
                    fw.setMaximumWidth(_MAX)
                    fw.setWordWrap(True)
                    need_h = _true_size_hint_height(fw) + 2
                    fw.setAlignment(Qt.AlignLeft | (
                        Qt.AlignTop if need_h > 24 else Qt.AlignVCenter))
                    fw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                    _ensure_height(fw, need_h, _MAX)
                # 第十五轮：长文本输入框（文件夹地址 / 命名规则）加长显示
                if (fw is not None and isinstance(fw, QWidget)
                        and any(k in label_text for k in _LONG_TEXT_LABELS)):
                    for le in fw.findChildren(QLineEdit):
                        if le.objectName() == 'qt_spinbox_lineedit':
                            continue
                        le.setMinimumWidth(long_min_w)
                        le.setMaximumWidth(_MAX)
                        le.setSizePolicy(QSizePolicy.Expanding,
                                         QSizePolicy.Fixed)
                        ch = _input_compact_height(le)
                        le.setMinimumHeight(ch)
                        le.setMaximumHeight(ch)
                        hb = le.parentWidget().layout() if le.parentWidget() else None
                        if isinstance(hb, QHBoxLayout):
                            for idx in range(hb.count()):
                                if hb.itemAt(idx).widget() is le:
                                    hb.setStretch(idx, 1)
                                    break
        elif isinstance(lay, QGridLayout):
            if lay.objectName() in ('r13MergedGrid', 'r13ArrangeGrid',
                                    'mergedCbGrid'):
                continue
            rows, cols = lay.rowCount(), lay.columnCount()
            if rows < 1 or cols < 2 or cols > 8:
                continue
            skip = False
            col_hints = [[] for _ in range(cols)]
            for idx in range(lay.count()):
                it = lay.itemAt(idx)
                if it is None:
                    continue
                try:
                    _r, c, rs, cs = lay.getItemPosition(idx)
                except Exception:
                    skip = True
                    break
                if rs != 1 or cs != 1 or c >= cols:
                    continue
                w = it.widget()
                if w is None:
                    continue
                if isinstance(w, (QListWidget, QScrollArea)):
                    skip = True
                    break
                if (isinstance(w, QFrame) and not isinstance(w, QLabel)
                        and w.width() > 200):
                    skip = True
                    break
                if isinstance(w, QLabel) and bool(w.property('hint')):
                    continue
                col_hints[c].append(w.sizeHint().width())
                align = it.alignment()
                horiz = align & Qt.AlignHorizontal_Mask
                it.setAlignment((horiz or Qt.AlignLeft) | Qt.AlignVCenter)
            if skip:
                continue
            lay.setHorizontalSpacing(12)
            for c in range(cols):
                if col_hints[c]:
                    need = max(col_hints[c]) + 4
                    lay.setColumnMinimumWidth(c, need)
                if not bool(lay.property('r14Tight')):
                    lay.setColumnStretch(c, 1)
            # 末尾补一个高拉伸空列吸收多余宽度，保证各列紧凑且标题与控件间距最小
            if not bool(lay.property('r14Tight')):
                lay.addItem(QSpacerItem(0, 0, QSizePolicy.Expanding,
                                        QSizePolicy.Minimum), 0, cols)
                lay.setColumnStretch(cols, 100)
                lay.setProperty('r14Tight', True)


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
                    if isinstance(fw, QLineEdit):
                        fw.setSizePolicy(QSizePolicy.Expanding,
                                         QSizePolicy.Fixed)
                        _ensure_height(fw)
                    elif isinstance(fw, QComboBox):
                        fw.setMaxVisibleItems(COMBO_MAX_ROWS)
                        fw.setMaximumWidth(300)
                        fw.setSizePolicy(QSizePolicy.Fixed,
                                         QSizePolicy.Fixed)
                        _ensure_height(fw)
                    elif isinstance(fw, QSpinBox):
                        fw.setMaximumWidth(124)
                        fw.setSizePolicy(QSizePolicy.Fixed,
                                         QSizePolicy.Fixed)
                        _ensure_height(fw)
                    if isinstance(fw, QLabel) and fw.wordWrap():
                        fw.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        elif isinstance(lay, QGridLayout):
            if (lay.objectName() in ('r13MergedGrid', 'r13ArrangeGrid')
                    or bool(lay.property('r14Tight'))):
                continue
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
            if bool(w.property('mergedHint')) or bool(w.property('mergedTitle')):
                continue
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
            # 自定义显示顺序列表固定 150px（约 6 行，内部滚动）
            parent_obj = w.parentWidget().objectName() if w.parentWidget() else ''
            if w.objectName() == 'lst_hover_order':
                # 第十九轮：列表滑动区左栏缩窄，右栏上下排布显示字段 / 条目
                w.setMinimumWidth(240)
                w.setMaximumWidth(300)
                w.setMinimumHeight(150)
                w.setMaximumHeight(150)
                w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            elif parent_obj == 'symbolPanel':
                # 候选 / 自选列表：允许随面板收缩，底边框始终完整可见
                if w.minimumHeight() > 120:
                    w.setMinimumHeight(120)
                w.setMaximumHeight(_MAX)
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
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
            if isinstance(w, QComboBox):
                w.setMaxVisibleItems(COMBO_MAX_ROWS)
            if isinstance(w, (QLineEdit, QComboBox, QSpinBox)):
                par_lay = w.parentWidget().layout() if w.parentWidget() else None
                if isinstance(w, QSpinBox):
                    # 所有数值输入框统一紧凑宽度，不拉成整行
                    if w.maximumWidth() > 124:
                        w.setMaximumWidth(124)
                    w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                elif isinstance(w, QLineEdit) or not isinstance(par_lay, QFormLayout):
                    w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                else:
                    # 表单里的下拉框保持自然宽度，不拉成整行
                    w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                    w.setMaximumWidth(300)
            else:
                w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
            if isinstance(w, (QLineEdit, QComboBox, QSpinBox)):
                # 第十五轮：输入框高度统一紧凑，和标题中心对齐、行距合适
                ch = _input_compact_height(w)
                w.setMinimumHeight(ch)
                w.setMaximumHeight(ch)
            else:
                cmh = w.property('compactMinH') if compact else None
                if isinstance(cmh, (int, float)) and cmh > 0:
                    _ensure_height(w, int(cmh), _MAX)
                else:
                    _ensure_height(w, w.sizeHint().height() if compact
                                   else _true_size_hint_height(w), _MAX)
        elif isinstance(w, QGroupBox):
            w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)

    for sa in widget.findChildren(QScrollArea):
        inner = sa.widget()
        sa.setWidgetResizable(True)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        sa.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        if inner is not None:
            inner.setMinimumWidth(0)
            inner.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    if widget.objectName() == 'settingsDialog' or getattr(
            widget, '_r14_settings', False):
        _tighten_settings_layouts(widget)
        _sa = next((s for s in widget.findChildren(QScrollArea)
                    if s.isVisible()), None)
        _avail = min(_sa.viewport().width() if _sa is not None
                     else widget.width(),
                     max(320, widget.width() - 24)) or 900
        _adapt_general_row(widget, _avail)
        _adapt_general_migration(widget)
        _align_output_rows(widget)
        _align_taskbar_appearance(widget)
        for g in widget.findChildren(QGroupBox):
            f = getattr(g, '_r13_hint_filter', None)
            if f is not None:
                f.refresh()
    _center_input_text(widget)
    try:
        widget.updateGeometry()
    except Exception:
        pass


_UI_ADAPT_EVENTS = frozenset(
    [QEvent.Resize, QEvent.Show, QEvent.FontChange]
    + ([QEvent.ApplicationFontChange]
       if hasattr(QEvent, 'ApplicationFontChange') else []))


class _UiAdaptiveFilter(QObject):
    """全局窗口缩放适配：覆盖设置、股票管理、悬停浮窗等所有顶层窗口。

    第二十轮：托盘进入设置要求快速响应。原来每次事件都构造事件集合并同步
    重排整棵控件树，构造期间会被触发数十次；这里改为常量事件集合 + 同一
    顶层窗口合并到下一事件循环执行一次，显著降低打开设置窗口的延迟。
    """

    def __init__(self, app):
        super().__init__(app)
        self.app = app

    def eventFilter(self, obj, event):
        if event.type() not in _UI_ADAPT_EVENTS:
            return False
        if not isinstance(obj, QWidget) or not obj.isWindow() or obj.isHidden():
            return False
        if event.type() == QEvent.Resize:
            if not getattr(obj, '_ui_adapting', False):
                obj._ui_adapting = True
                try:
                    _adapt_layout(obj)
                finally:
                    obj._ui_adapting = False
            return False
        if getattr(obj, '_ui_adapting', False) or getattr(
                obj, '_ui_adapt_queued', False):
            return False
        obj._ui_adapt_queued = True
        QTimer.singleShot(0, lambda w=obj: self._apply(w))
        return False

    def _apply(self, obj):
        obj._ui_adapt_queued = False
        if obj.isHidden():
            return
        obj._ui_adapting = True
        try:
            _adapt_layout(obj)
        finally:
            obj._ui_adapting = False


class _InputTextCenterFilter(QObject):
    """全局输入框文本区居中：Resize / Polish / Show 后校正内部 QLineEdit 几何。"""

    def eventFilter(self, obj, event):
        if (isinstance(obj, (QSpinBox, QComboBox))
                and event.type() in (QEvent.Resize, QEvent.Polish, QEvent.Show)):
            if not getattr(obj, '_r17_center_queued', False):
                obj._r17_center_queued = True
                QTimer.singleShot(0, self._apply)
        return False

    def _apply(self):
        app = QApplication.instance()
        if app is None:
            return
        for w in app.allWidgets():
            if not getattr(w, '_r17_center_queued', False):
                continue
            w._r17_center_queued = False
            if w.isVisible() and isinstance(w, (QSpinBox, QComboBox)):
                _center_input_lineedit(w)


class _InputPolishFilter(QObject):
    """全局输入框行为：滚轮不误改数值（转给页面滚动），下拉框默认显示 5 行。"""

    def eventFilter(self, obj, event):
        t = event.type()
        if t == QEvent.Wheel:
            if not isinstance(obj, QWidget):
                return False
            tgt = obj if isinstance(obj, (QAbstractSpinBox, QComboBox)) else None
            if tgt is None:
                p = obj.parentWidget()
                win = obj.window()
                while p is not None and p is not win:
                    if isinstance(p, (QAbstractSpinBox, QComboBox)):
                        tgt = p
                        break
                    p = p.parentWidget()
            if tgt is None:
                return False
            if isinstance(tgt, QComboBox):
                view = tgt.view()
                if view is not None and view.isVisible():
                    return False
            # 滚轮不改数值，转交给最近的滚动区域，页面照常上下滚动
            sa = obj.parentWidget()
            while sa is not None and not isinstance(sa, QAbstractScrollArea):
                sa = sa.parentWidget()
            if sa is not None:
                try:
                    QApplication.sendEvent(sa.viewport(), event)
                except Exception:
                    pass
            event.accept()
            return True
        if t in (QEvent.Polish, QEvent.Show) and isinstance(obj, QComboBox):
            if obj.maxVisibleItems() != COMBO_MAX_ROWS:
                obj.setMaxVisibleItems(COMBO_MAX_ROWS)
        return False


def _inject_extra_settings(dlg):
    """在既有设置页表单中追加：截图/贴图总开关、清晰度档位、文字转图片等。"""
    for g in dlg.findChildren(QGroupBox):
        lay = g.layout()
        if not isinstance(lay, QFormLayout):
            continue
        if g.title() == '截图行为' and getattr(dlg, 'cb_capture_enabled', None) is None:
            chk = QCheckBox('开启截图功能（关闭后 ALT+A 与托盘截图立即失效，重启后沿用）')
            chk.setObjectName('captureEnabled')
            chk.setToolTip('关闭后不再启动截图遮罩；设置自动保存，关机重启后保持上次选择')
            chk.setChecked(bool(dlg.cfg.get('capture_enabled', True)))

            def _on_capture_enabled(v, d=dlg):
                d.cfg.set('capture_enabled', bool(v))
                if not v:
                    ctrl = _ACTIVE_CTRL
                    if ctrl is not None:
                        win = getattr(ctrl, 'capture_win', None)
                        if win is not None and win.isVisible():
                            try:
                                win.close()
                            except Exception:
                                pass

            chk.toggled.connect(_on_capture_enabled)
            lay.insertRow(0, '截图开关', chk)
            dlg.cb_capture_enabled = chk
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
        elif g.title() == '贴图窗口':
            if getattr(dlg, 'cb_pin_enabled', None) is None:
                chk = QCheckBox('开启贴图功能（关闭后 ALT+S 与截图标注入口立即失效，重启后沿用）')
                chk.setObjectName('pinEnabled')
                chk.setToolTip('关闭后不再创建新贴图；设置自动保存，关机重启后保持上次选择')
                chk.setChecked(bool(dlg.cfg.get('pin_enabled', True)))
                chk.toggled.connect(
                    lambda v, d=dlg: d.cfg.set('pin_enabled', bool(v)))
                lay.insertRow(0, '贴图开关', chk)
                dlg.cb_pin_enabled = chk
            if getattr(dlg, 'cb_text_to_image', None) is None:
                chk = QCheckBox('复制纯文字时转成白底文字图片贴图（默认关闭）')
                chk.setObjectName('textToImagePin')
                chk.setToolTip('开启后 ALT+S 贴图：剪贴板是纯文字时生成白色背景文字图片，'
                               '并贴在最近一次截图框选区的位置')
                chk.setChecked(bool(dlg.cfg.get('text_to_image_pin', False)))
                chk.toggled.connect(
                    lambda v, d=dlg: d.cfg.set('text_to_image_pin', bool(v)))
                lay.addRow('文字转图片', chk)
                dlg.cb_text_to_image = chk
            if getattr(dlg, 'cb_pin_glass', None) is None:
                glass = QCheckBox('开启玻璃虚化边框（默认开启，默认仅上边框）')
                glass.setObjectName('pinGlassBorder')
                glass.setToolTip('在贴图图片边缘增加一圈轻微虚化的玻璃边框（默认仅上边框），'
                                 '让贴图与底层界面明显区分开；可分别选择上/下/左/右')
                glass.setChecked(bool(dlg.cfg.get('pin_glass_border', True)))
                lay.addRow('玻璃边框', glass)

                sides_row = QWidget()
                sides_row.setObjectName('pinGlassSides')
                hl = QHBoxLayout(sides_row)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(12)
                cur_sides = _normalized_glass_sides(
                    dlg.cfg.get('pin_glass_sides', GLASS_SIDES_DEFAULT))
                boxes = {}
                for key, text in (('top', '上'), ('bottom', '下'),
                                  ('left', '左'), ('right', '右')):
                    sb = QCheckBox(text)
                    sb.setObjectName('pinGlassSide_' + key)
                    sb.setChecked(key in cur_sides)
                    boxes[key] = sb
                    hl.addWidget(sb)
                hl.addStretch(1)
                lay.addRow('虚化边', sides_row)

                def _sync_sides(d=dlg, bs=boxes):
                    d.cfg.set('pin_glass_sides',
                              [k for k in GLASS_SIDES if bs[k].isChecked()])

                for sb in boxes.values():
                    sb.toggled.connect(lambda _v: _sync_sides())

                def _on_glass(v, d=dlg, bs=boxes):
                    d.cfg.set('pin_glass_border', bool(v))
                    for sb in bs.values():
                        sb.setEnabled(bool(v))

                glass.toggled.connect(_on_glass)
                for sb in boxes.values():
                    sb.setEnabled(bool(glass.isChecked()))
                dlg.cb_pin_glass = glass
                dlg.pin_glass_sides = boxes
                dlg.pin_glass_sides_row = sides_row
            if getattr(dlg, 'cb_pin_zoom_anchor', None) is None:
                cb = QComboBox()
                cb.setObjectName('cbPinZoomAnchor')
                cb.addItem('以鼠标所在点为基准（默认）', 'cursor')
                cb.addItem('以贴图左上角为基准', 'topleft')
                try:
                    cur = str(dlg.cfg.get('pin_zoom_anchor', 'cursor') or 'cursor')
                except Exception:
                    cur = 'cursor'
                idx = cb.findData(cur)
                cb.setCurrentIndex(idx if idx >= 0 else 0)
                cb.setToolTip('滚轮缩放贴图时：默认保持鼠标所指的内容位置不动；'
                              '可选择改为以贴图左上角为基准缩放')
                cb.currentIndexChanged.connect(
                    lambda _i, c=cb, d=dlg: d.cfg.set(
                        'pin_zoom_anchor', str(c.currentData() or 'cursor')))
                lay.addRow('滚轮缩放基准', cb)
                dlg.cb_pin_zoom_anchor = cb
            if getattr(dlg, 'btn_pin_menu_bg', None) is None:
                wrap = QWidget()
                wrap.setObjectName('pinMenuBgRow')
                hl = QHBoxLayout(wrap)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(8)
                btn = QPushButton()
                btn.setObjectName('btnPinMenuBg')
                btn.setToolTip('点击设置贴图上单击右键弹出菜单的背景色（默认跟随 Windows 菜单色）')
                btn.setProperty('compactButton', True)
                rb = QPushButton('恢复默认')
                rb.setObjectName('btnPinMenuBgReset')
                rb.setToolTip('恢复贴图右键菜单背景色为跟随 Windows 系统菜单色')
                rb.setProperty('compactButton', True)
                rb.setProperty('miniReset', True)

                def _sync_pin_bg(d=dlg, b=btn):
                    val = str(d.cfg.get('pin_menu_bg', 'auto') or 'auto')
                    if val.lower() == 'auto':
                        b.setText('跟随系统菜单')
                        b.setStyleSheet('')
                    else:
                        b.setText(val.upper())
                        b.setStyleSheet('background:%s;color:#111;' % val)

                def _pick_pin_bg(_c=False, d=dlg, b=btn, s=_sync_pin_bg):
                    cur = str(d.cfg.get('pin_menu_bg', 'auto') or 'auto')
                    init = QColor(cur) if cur.startswith('#') else QColor(_system_menu_color())
                    c = QColorDialog.getColor(init, d, '选择贴图右键菜单背景色')
                    if c.isValid():
                        d.cfg.set('pin_menu_bg', c.name().upper())
                        s()

                def _reset_pin_bg(_c=False, d=dlg, b=btn, s=_sync_pin_bg):
                    d.cfg.set('pin_menu_bg', 'auto')
                    s()

                btn.clicked.connect(_pick_pin_bg)
                rb.clicked.connect(_reset_pin_bg)
                _sync_pin_bg()
                hl.addWidget(btn)
                hl.addWidget(rb)
                hl.addStretch(1)
                lay.addRow('菜单背景色', wrap)
                dlg.btn_pin_menu_bg = btn
                dlg.btn_pin_menu_bg_reset = rb

    _setup_taskbar_controls(dlg)
    _setup_color_resets(dlg)


def _setup_taskbar_controls(dlg):
    """任务栏设置页：显示位置「恢复默认 / 顶格对齐」与颜色「恢复」按钮。"""
    def _find_row(lay, widget):
        for r in range(lay.rowCount()):
            it = lay.itemAt(r, QFormLayout.FieldRole)
            if it is not None and it.widget() is widget:
                return r
        return -1

    def _drop(w):
        """从界面立即摘除旧控件，避免 deleteLater 前仍以默认几何遮挡内容。"""
        if w is not None:
            w.hide()
            w.setParent(None)
            w.deleteLater()

    def _button(text, obj_name, tip, slot, mini=False):
        btn = QPushButton(text)
        btn.setObjectName(obj_name)
        btn.setToolTip(tip)
        btn.setProperty('compactButton', True)
        if mini:
            btn.setProperty('miniReset', True)
        btn.clicked.connect(slot)
        return btn

    # 显示位置：SpinBox 后依次为「恢复默认」；左侧再加「顶格对齐」
    for side, attr, label in (('left', 'sp_left_offset', '左侧距边缘'),
                              ('right', 'sp_side_offset', '右侧距边缘')):
        sp = getattr(dlg, attr, None)
        if sp is None or getattr(dlg, 'btn_%s_reset' % side, None) is not None:
            continue
        row = sp.parentWidget()
        lay = row.layout() if row is not None else None
        if lay is None:
            continue
        lay.setSpacing(6)
        sp.setMinimumWidth(84)
        sp.setMaximumWidth(104)
        sp.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        px_key, _ratio_key, default = TASKBAR_OFFSET_SPECS[side]

        def _reset(_checked=False, d=dlg, key=px_key, val=default, a=attr):
            sp2 = getattr(d, a, None)
            if sp2 is not None:
                sp2.blockSignals(True)
                sp2.setValue(int(val))
                sp2.blockSignals(False)
            d.cfg.set(key, int(val))

        btn = _button('恢复默认', 'btn%sOffsetReset' % side.title(),
                      '恢复%s为默认 %d px（按屏幕宽度比例保存）' % (label, default),
                      _reset)
        idx = lay.indexOf(sp)
        lay.insertWidget(idx + 1 if idx >= 0 else lay.count(), btn)
        setattr(dlg, 'btn_%s_reset' % side, btn)
        if side == 'left':
            def _flush(_checked=False, d=dlg):
                try:
                    b = (getattr(d, 'side_buttons', None) or {}).get('left')
                    if b is not None and not b.isChecked():
                        b.click()
                except Exception:
                    pass
                d.cfg.set('taskbar_side', 'left')
                d.cfg.set('taskbar_offset_x', 0)
                sp2 = getattr(d, 'sp_left_offset', None)
                if sp2 is not None:
                    sp2.blockSignals(True)
                    sp2.setValue(0)
                    sp2.blockSignals(False)

            flush = _button('顶格对齐', 'btnLeftFlush',
                            '将任务栏窗口贴紧屏幕左边缘显示（左侧距边缘 = 0）',
                            _flush)
            lay.insertWidget(lay.indexOf(btn) + 1, flush)
            dlg.btn_left_flush = flush

    # 窗口背景颜色 / 文字颜色：各自独立「恢复」按钮，移除旧合并按钮
    btn_bg = getattr(dlg, 'btn_bg', None)
    btn_fg = getattr(dlg, 'btn_fg', None)
    if (btn_bg is not None and btn_fg is not None
            and getattr(dlg, 'btn_bg_reset', None) is None):
        group = btn_bg.parentWidget()
        form = group.layout() if group is not None else None
        if isinstance(form, QFormLayout):
            for r in range(form.rowCount() - 1, -1, -1):
                it = form.itemAt(r, QFormLayout.FieldRole)
                w = it.widget() if it is not None else None
                if isinstance(w, QPushButton) and '恢复透明背景' in w.text():
                    taken = form.takeRow(r)
                    for part in (taken.labelItem, taken.fieldItem):
                        if part is not None:
                            _drop(part.widget())

            def _reset_bg(_checked=False, d=dlg):
                d.cfg.set('taskbar_bg', 'transparent')
                d.btn_bg.setText('透明（Windows 菜单栏颜色）')
                d.btn_bg.setStyleSheet('')

            def _reset_fg(_checked=False, d=dlg):
                for key in ('taskbar_fg', 'net_color_up', 'net_color_down'):
                    d.cfg.set(key, 'auto')
                d.btn_fg.setText('自动（跟随任务栏明暗）')

            def _wrap(field, extra):
                r = _find_row(form, field)
                if r < 0:
                    return
                taken = form.takeRow(r)
                label_w = taken.labelItem.widget() if taken.labelItem is not None else None
                title = label_w.text() if label_w is not None else ''
                box = QWidget()
                hl = QHBoxLayout(box)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(8)
                field.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
                hl.addWidget(field)
                hl.addWidget(extra)
                hl.addStretch(1)
                form.insertRow(r, title, box)
                _drop(label_w)

            bg_reset = _button('恢复默认', 'btnTaskbarBgReset',
                               '恢复窗口背景为默认透明（跟随 Windows 菜单栏颜色）',
                               _reset_bg, mini=True)
            fg_reset = _button('恢复默认', 'btnTaskbarFgReset',
                               '恢复文字颜色为默认自动（跟随任务栏明暗）',
                               _reset_fg, mini=True)
            _wrap(btn_bg, bg_reset)
            _wrap(btn_fg, fg_reset)
            dlg.btn_bg_reset = bg_reset
            dlg.btn_fg_reset = fg_reset

    # 设置菜单栏背景：原有「恢复 Windows 11 默认」统一为「恢复默认」按钮
    menubg = getattr(dlg, 'btn_menubg', None)
    if menubg is not None:
        box = menubg.parentWidget()
        lay_mb = box.layout() if box is not None else None
        if lay_mb is not None:
            for b in box.findChildren(QPushButton):
                if b is not menubg and ('恢复' in (b.text() or '') or
                                        'Windows' in (b.text() or '')):
                    b.setText('恢复默认')
                    b.setObjectName('btnMenuBgReset')
                    b.setToolTip('恢复菜单栏背景为默认 #F0F0F0')
                    b.setProperty('compactButton', True)
                    b.setProperty('miniReset', True)
                    try:
                        b.style().unpolish(b)
                        b.style().polish(b)
                        b.update()
                    except Exception:
                        pass
                    dlg.btn_menubg_reset = b
                    break

    # 排列方式：拆分原「恢复两侧默认」为 4 个独立「恢复默认」（左右文字颜色 / 不透明度）
    def _rebuild_arrange(d):
        for grp in d.findChildren(QGroupBox):
            if grp.objectName() != 'arrangeGroup' or getattr(grp, '_r11_split', False):
                continue
            outer = grp.layout()
            if not isinstance(outer, QVBoxLayout):
                continue
            grid = None
            for i in range(outer.count()):
                if isinstance(outer.itemAt(i).layout(), QGridLayout):
                    grid = outer.itemAt(i).layout()
                    break
            if grid is None:
                continue

            def cell(r, c):
                it = grid.itemAtPosition(r, c)
                return it.widget() if it is not None else None

            parts = {
                'll': cell(0, 0), 'rl': cell(1, 0),
                'lv': cell(0, 1), 'lh': cell(0, 2),
                'rv': cell(1, 1), 'rh': cell(1, 2),
                'lc': cell(0, 3), 'ls': cell(0, 4),
                'rc': cell(1, 3), 'rs': cell(1, 4),
            }
            if not all(parts.values()):
                continue
            grp._r11_split = True
            combined = None
            for i in range(grid.count()):
                w = grid.itemAt(i).widget()
                if isinstance(w, QPushButton) and '恢复两侧默认' in (w.text() or ''):
                    combined = w
                    break
            for i in reversed(range(grid.count())):
                grid.takeAt(i)
            outer.removeItem(grid)
            grid.setParent(None)
            grid.deleteLater()
            _drop(combined)

            box = QWidget()
            box.setObjectName('arrangeSplit')
            g = QGridLayout(box)
            g.setObjectName('r13ArrangeGrid')
            g.setContentsMargins(2, 4, 0, 0)
            g.setHorizontalSpacing(8)
            g.setVerticalSpacing(8)

            def _spacer():
                return QSpacerItem(0, 0, QSizePolicy.Expanding,
                                   QSizePolicy.Minimum)

            fm = parts['lv'].fontMetrics()
            # 「文字颜色」比上一行侧名缩进两个汉字宽度，后面的按钮整体前移
            indent = max(22, fm.horizontalAdvance('中文'))
            lb_color_w = max(48, fm.horizontalAdvance('文字颜色') + 6)
            lb_op_w = max(48, fm.horizontalAdvance('不透明度') + 6)
            # 全部按钮（布局 / 文字颜色 / 恢复默认）统一宽度，保证文字完整可读
            btn_w = max(114, parts['lc'].fontMetrics().horizontalAdvance(
                '自动（跟随任务栏）') + 24)
            for c, w in ((0, indent), (1, lb_color_w), (4, lb_op_w)):
                g.setColumnMinimumWidth(c, w)
            for c in range(7):
                g.setColumnStretch(c, 0)
            g.setColumnStretch(7, 1)

            for b in (parts['lv'], parts['lh'], parts['rv'], parts['rh'],
                      parts['lc'], parts['rc']):
                b.setFixedWidth(btn_w)
                b.setProperty('compactButton', True)

            sides = (
                ('Left', parts['ll'], parts['lv'], parts['lh'],
                 parts['lc'], parts['ls'], 'left_color', 'left_opacity',
                 '左侧网速', 0),
                ('Right', parts['rl'], parts['rv'], parts['rh'],
                 parts['rc'], parts['rs'], 'right_color', 'right_opacity',
                 '右侧股票期货', 2),
            )
            for tag, side_lbl, vbtn, hbtn, color_btn, spin, color_key, \
                    op_key, side_name, row in sides:
                # 侧名跨前两列；布局按钮与下方文字颜色按钮同列、同宽
                side_lbl.setWordWrap(False)
                g.addWidget(side_lbl, row, 0, 1, 2,
                            Qt.AlignLeft | Qt.AlignVCenter)
                g.addWidget(vbtn, row, 2, 1, 1, Qt.AlignVCenter)
                g.addWidget(hbtn, row, 3, 1, 1, Qt.AlignVCenter)
                g.addItem(_spacer(), row, 7)

                # 颜色行：缩进两字 -> 文字颜色 -> 颜色按钮 / 恢复默认 -> 不透明度
                lb_c = QLabel('文字颜色')
                lb_c.setProperty('arrangeColorLabel', True)
                lb_c.setFixedWidth(lb_color_w)
                g.addWidget(lb_c, row + 1, 1, 1, 1, Qt.AlignVCenter)
                g.addWidget(color_btn, row + 1, 2, 1, 1, Qt.AlignVCenter)

                def _rc(_c=False, dd=d, k=color_key):
                    dd.cfg.set(k, 'auto')

                rc = _button('恢复默认', 'btn%sColorReset' % tag,
                             '恢复%s文字颜色为默认自动（跟随任务栏明暗）' % side_name,
                             _rc, mini=True)
                rc.setFixedWidth(btn_w)
                g.addWidget(rc, row + 1, 3, 1, 1, Qt.AlignVCenter)

                lb_o = QLabel('不透明度')
                lb_o.setProperty('arrangeOpacityLabel', True)
                lb_o.setFixedWidth(lb_op_w)
                g.addWidget(lb_o, row + 1, 4, 1, 1, Qt.AlignVCenter)
                spin.setFixedWidth(84)
                g.addWidget(spin, row + 1, 5, 1, 1, Qt.AlignVCenter)

                def _ro(_c=False, dd=d, k=op_key):
                    dd.cfg.set(k, 100)

                ro = _button('恢复默认', 'btn%sOpacityReset' % tag,
                             '恢复%s不透明度为默认 100%%' % side_name,
                             _ro, mini=True)
                ro.setFixedWidth(btn_w)
                g.addWidget(ro, row + 1, 6, 1, 1, Qt.AlignVCenter)
                g.addItem(_spacer(), row + 1, 7)
                setattr(d, 'btn_%s_color_reset' % tag.lower(), rc)
                setattr(d, 'btn_%s_opacity_reset' % tag.lower(), ro)

            outer.insertWidget(1, box)

    _rebuild_arrange(dlg)

    # 按当前屏幕宽度把已保存的比例换算成有效像素展示（不改用户配置）
    width = _current_screen_width()
    for side, attr in (('left', 'sp_left_offset'), ('right', 'sp_side_offset')):
        sp = getattr(dlg, attr, None)
        if sp is None:
            continue
        try:
            eff = _taskbar_offset_px(dlg.cfg, side, width, persist=False)
            sp.blockSignals(True)
            sp.setValue(eff)
            sp.blockSignals(False)
        except Exception:
            pass


def _setup_color_resets(dlg):
    """每个带颜色 / 透明度的选项后各配独立「恢复默认」按钮，拆分原组合按钮。"""
    import app.config as cfg_mod

    def _reset_btn(name, tip, slot):
        b = QPushButton('恢复默认')
        b.setObjectName(name)
        b.setToolTip(tip)
        b.setProperty('compactButton', True)
        b.setProperty('miniReset', True)
        b.clicked.connect(slot)
        return b

    def _form_row_wrap(field, btn):
        if field is None:
            return False
        parent = field.parentWidget()
        form = parent.layout() if parent is not None else None
        if not isinstance(form, QFormLayout):
            return False
        row = -1
        for r in range(form.rowCount()):
            it = form.itemAt(r, QFormLayout.FieldRole)
            if it is not None and it.widget() is field:
                row = r
                break
        if row < 0:
            return False
        taken = form.takeRow(row)
        label_w = (taken.labelItem.widget()
                   if taken.labelItem is not None else None)
        title = label_w.text() if label_w is not None else ''
        box = QWidget()
        hl = QHBoxLayout(box)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(8)
        field.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        field.setMaximumWidth(260)
        hl.addWidget(field)
        hl.addWidget(btn)
        hl.addStretch(1)
        form.insertRow(row, title, box)
        if label_w is not None:
            label_w.hide()
            label_w.setParent(None)
            label_w.deleteLater()
        return True

    def _set(key, value):
        return lambda _c=False, d=dlg, k=key, v=value: d.cfg.set(k, v)

    def _layout_containing(root, target, depth=0):
        """在嵌套布局树里找到直接持有 target 的那个布局。"""
        if root is None or depth > 10:
            return None
        try:
            if root.indexOf(target) >= 0:
                return root
        except Exception:
            pass
        for i in range(root.count()):
            it = root.itemAt(i)
            sub = it.layout() if it is not None else None
            if sub is not None:
                got = _layout_containing(sub, target, depth + 1)
                if got is not None:
                    return got
        return None

    added = {}

    # 截图 → 标注样式 → 默认颜色
    ann = getattr(dlg, 'btn_ann_color', None)
    if ann is not None and getattr(dlg, 'btn_ann_color_reset', None) is None:
        b = _reset_btn('btnAnnColorReset', '恢复截图标注默认颜色为红色 #FF0000',
                       _set('annotation_color', PRESET_ANNOTATION_COLORS[0]))
        if _form_row_wrap(ann, b):
            dlg.btn_ann_color_reset = b
            added['annotation_color'] = b

    # 网速监控 → 上行 / 下行文字颜色
    for attr, key, name, tip in (
            ('btn_netup', 'net_color_up', 'btnNetUpReset',
             '恢复上行网速文字颜色为默认自动（跟随任务栏）'),
            ('btn_netdown', 'net_color_down', 'btnNetDownReset',
             '恢复下行网速文字颜色为默认自动（跟随任务栏）')):
        w = getattr(dlg, attr, None)
        if w is not None and getattr(dlg, attr + '_reset', None) is None:
            b = _reset_btn(name, tip, _set(key, 'auto'))
            if _form_row_wrap(w, b):
                setattr(dlg, attr + '_reset', b)
                added[key] = b

    # 任务栏 → 文字颜色：股票 / 期货各 4 项颜色，每项独立「恢复默认」
    specs = (
        ('股票名称：', 'stock_name_color', 'btnStockNameReset',
         '恢复股票名称颜色为默认自动（跟随任务栏明暗）'),
        ('股票上涨：', 'stock_up_color', 'btnStockUpReset',
         '恢复股票上涨颜色为默认 #FF4040'),
        ('股票下跌：', 'stock_down_color', 'btnStockDownReset',
         '恢复股票下跌颜色为默认 #00C864'),
        ('股票平盘：', 'stock_flat_color', 'btnStockFlatReset',
         '恢复股票平盘颜色为默认（跟随右侧文字颜色）'),
        ('期货名称：', 'futures_name_color', 'btnFuturesNameReset',
         '恢复期货名称颜色为默认自动（跟随任务栏明暗）'),
        ('期货上涨：', 'futures_up_color', 'btnFuturesUpReset',
         '恢复期货上涨颜色为默认 #FF7A3D'),
        ('期货下跌：', 'futures_down_color', 'btnFuturesDownReset',
         '恢复期货下跌颜色为默认 #20C55E'),
        ('期货平盘：', 'futures_flat_color', 'btnFuturesFlatReset',
         '恢复期货平盘颜色为默认（跟随右侧文字颜色）'),
    )
    color_btns = [b for b in dlg.findChildren(QPushButton)
                  if '点击自定义颜色' in (b.toolTip() or '')
                  or '点击可独立改色' in (b.toolTip() or '')]
    for prefix, key, name, tip in specs:
        btn = next((b for b in color_btns
                    if (b.toolTip() or '').startswith(prefix)), None)
        if btn is None or getattr(dlg, name, None) is not None:
            continue
        if key.endswith('_flat_color'):
            def slot(_c=False, d=dlg, k=key):
                d.cfg.set(k, str(d.cfg.get('right_color', 'auto')))
        else:
            val = cfg_mod.DEFAULTS.get(key, 'auto')
            slot = _set(key, val)
        rb = _reset_btn(name, tip, slot)
        rb.setMaximumWidth(96)
        root = btn.parentWidget().layout() if btn.parentWidget() else None
        lay = _layout_containing(root, btn)
        if lay is not None:
            if isinstance(lay, QVBoxLayout):
                lay.setSpacing(max(4, lay.spacing()))
                lay.addWidget(rb, 0, Qt.AlignHCenter)
            else:
                lay.addWidget(rb)
            setattr(dlg, name, rb)
            added[key] = rb

    # 原「名称色恢复自动 / 平盘恢复跟随右侧色」组合按钮拆分后移除
    removed = []
    for b in list(dlg.findChildren(QPushButton)):
        t = b.text() or ''
        if t in ('名称色恢复自动', '平盘恢复跟随右侧色'):
            lay = b.parentWidget().layout() if b.parentWidget() else None
            if lay is not None:
                lay.removeWidget(b)
            b.hide()
            b.setParent(None)
            b.deleteLater()
            removed.append(t)
    dlg._color_resets = added
    dlg._combined_resets_removed = removed


class _MergedHintFilter(QObject):
    """显示条目/字段合并区的小字按窗口宽度换行，高度稳定不累积。

    第十五轮修复：原实现在每次 Resize 时基于当前 minimumHeight 再叠加
    sizeHint，造成说明标签高度每轮 +2px 无限增长，整块空白被越拉越长。
    这里先清零高度约束再计算绝对高度，并只在宽度真正变化时刷新，
    彻底切断「高度变化 → Resize → 再次抬高」的反馈循环。
    """

    def __init__(self, group, hints, cb_grids=None, base_col_w=120,
                 vertical=True):
        super().__init__(group)
        self.group = group
        self.hints = list(hints)
        self.cb_grids = list(cb_grids or [])
        self._base_col_w = base_col_w
        self._vertical = vertical
        self._busy = False
        self._queued = False
        self._last_width = -1
        QTimer.singleShot(0, self._queued_refresh)

    def _queued_refresh(self):
        self._queued = False
        self.refresh()

    def refresh(self):
        if self._busy:
            return
        self._busy = True
        try:
            gw = max(320, self.group.width())
            # 向上找到滚动视口，四列按当前可用宽度自适应收紧
            p = self.group.parentWidget()
            while p is not None and not isinstance(p, QScrollArea):
                p = p.parentWidget()
            avail = (p.viewport().width() if p is not None else gw) or gw
            cap = min(self._base_col_w, 150)
            col_w = max(96, min(cap, (avail - 300) // 4))
            if self._vertical:
                # 第二十轮：左栏上下排布字段 / 条目，右栏为收窄的股票列表
                section_w = max(220, (gw - 320) // 2)
            else:
                section_w = max(150, (gw - 16 - 28 - 1) // 2)
            max_w = min(max(160, section_w - 16), 2 * col_w + 28)
            for grid in self.cb_grids:
                for c in range(2):
                    if grid.columnMinimumWidth(c) != col_w:
                        grid.setColumnMinimumWidth(c, col_w)
            self._last_width = gw
            for lb in self.hints:
                lb.setMinimumWidth(0)
                lb.setMaximumWidth(max_w)
                # 先清零，再按最大宽度计算绝对高度，杜绝逐次累加
                lb.setMinimumHeight(0)
                lb.setMaximumHeight(_MAX)
                hfw = (lb.heightForWidth(max_w)
                       if hasattr(lb, 'heightForWidth') else 0)
                base = _true_size_hint_height(lb)
                need = max(hfw + 2 if hfw > 0 else 0, base)
                # 说明文字最多 3 行，限制上限避免极端字体 / DPI 下异常拉长
                need = max(0, min(int(need), 96))
                if need > 0:
                    lb.setMinimumHeight(need)
        finally:
            self._busy = False

    def eventFilter(self, obj, event):
        if (obj is self.group and event.type() == QEvent.Resize
                and not self._queued and self.group.width() != self._last_width):
            self._queued = True
            QTimer.singleShot(0, self._queued_refresh)
        return False


def _merge_hover_index_field_groups(page):
    """第十九轮：列表滑动与排序、显示字段、显示条目合并到同一区域。

    左栏：列表滑动与排序（股票列表宽度收窄）；右栏上下排布「显示字段」与
    「显示条目」，中间以一条横线分隔，整块随视口自适应、完整同屏不遮挡。
    """
    gi = next((g for g in page.findChildren(QGroupBox)
               if g.title().startswith('显示条目')), None)
    gf = next((g for g in page.findChildren(QGroupBox)
               if g.title().startswith('显示字段')), None)
    gl = next((g for g in page.findChildren(QGroupBox)
               if g.title().startswith('列表滑动与排序')), None)
    if gi is None or gf is None or gl is None or getattr(gi, '_r13_merged', False):
        return
    gi._r13_merged = True

    def _items(g):
        lay = g.layout()
        out = []
        if lay is None:
            return out
        for i in range(lay.count()):
            it = lay.itemAt(i)
            if it is not None and it.widget() is not None:
                out.append(it.widget())
        return out

    left_items = _items(gi)    # 显示条目
    right_items = _items(gf)   # 显示字段
    # 先摘出所有控件，保留原有信号连接与 self.hover_*_checks 映射
    for w in left_items + right_items:
        w.setParent(None)
    parent_lay = gf.parentWidget().layout() if gf.parentWidget() else None
    if parent_lay is not None:
        parent_lay.removeWidget(gf)
    gf.hide()
    gf.setParent(None)
    gi._r13_old_field_group = gf

    # 把原「显示条目 / 显示字段」分组摘出，复用为右栏宿主
    host_lay = gi.parentWidget().layout() if gi.parentWidget() else None
    if host_lay is not None:
        host_lay.removeWidget(gi)

    # 摘出「列表滑动与排序」原有内容，稍后放入左栏
    list_lay = gl.layout()
    list_items = []
    if list_lay is not None:
        while list_lay.count():
            it = list_lay.takeAt(0)
            if it.widget() is not None:
                list_items.append(it.widget())
            elif it.layout() is not None:
                list_items.append(it.layout())

    # 第十七轮：删除马赛克标注的冗余文字（标题括号说明、长说明前半句、
    # 指数代码后缀），让左右两块更紧凑并完整同屏显示。
    all_cbs = [w for w in right_items + left_items if isinstance(w, QCheckBox)]
    for w in right_items + left_items:
        if isinstance(w, QCheckBox):
            txt = w.text() or ''
            m = re.match(r'^(.+?)\s{2,}\[[^\]]+\]\s*$', txt)
            if m:
                w.setToolTip(txt)
                w.setText(m.group(1))

    # 两块共用同一套虚拟网格列宽，四列复选框一一对齐、不绘制网格线
    _cb_fm = all_cbs[0].fontMetrics() if all_cbs else QLabel().fontMetrics()
    _col_w = max(
        [_cb_fm.horizontalAdvance(cb.text() or '') + 48 for cb in all_cbs]
        or [120])
    _col_w = max(120, min(150, _col_w))
    hints = []
    cb_grids = []
    btns = [next((w for w in lst if isinstance(w, QPushButton)), None)
            for lst in (right_items, left_items)]
    btn_w = max([b.fontMetrics().horizontalAdvance(b.text() or '') + 28
                 for b in btns if b is not None] or [150])
    btn_w = max(150, min(190, btn_w))

    def _section(items, title, obj_name, btn):
        sec = QWidget(gi)
        sl = QVBoxLayout(sec)
        # 右侧预留 12px 空白，保证小字按窗口宽度换行时不贴边、不溢出
        sl.setContentsMargins(0, 0, 12, 0)
        sl.setSpacing(8)
        t = QLabel(title)
        t.setObjectName(obj_name + 'Title')
        t.setProperty('hint', True)
        t.setProperty('mergedTitle', True)
        t.setStyleSheet('color:#2563EB;font-size:12px;font-weight:600;')
        t.setWordWrap(False)
        sl.addWidget(t)
        for w in items:
            if isinstance(w, (QCheckBox, QPushButton)):
                continue
            txt = w.text() or ''
            if obj_name == 'hoverField':
                txt = txt.replace(
                    '四列按虚拟网格线左对齐排列，窗口内不会绘制任何网格线；', '')
            else:
                txt = txt.replace('指数优先由新浪/腾讯补齐。', '').rstrip('；')
                if txt.endswith('指数行情与任务栏股票共用行情源'):
                    txt += '。'
            w.setText(txt)
            w.setProperty('hint', True)
            w.setProperty('mergedHint', True)
            w.setStyleSheet('color:#6B7280;font-size:11px;')
            w.setMinimumWidth(0)
            w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            w.setWordWrap(True)
            w.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            hints.append(w)
            sl.addWidget(w)
        cb_grid = QGridLayout()
        cb_grid.setObjectName('mergedCbGrid')
        cb_grid.setContentsMargins(0, 0, 0, 0)
        cb_grid.setHorizontalSpacing(24)
        cb_grid.setVerticalSpacing(10)
        for c in range(2):
            cb_grid.setColumnMinimumWidth(c, _col_w)
            cb_grid.setColumnStretch(c, 0)
        for i, cb in enumerate(w for w in items if isinstance(w, QCheckBox)):
            cb_grid.addWidget(cb, i // 2, i % 2)
        cb_grids.append(cb_grid)
        cb_wrap = QWidget()
        cb_hl = QHBoxLayout(cb_wrap)
        cb_hl.setContentsMargins(0, 0, 0, 0)
        cb_hl.setSpacing(0)
        cb_hl.addLayout(cb_grid)
        cb_hl.addStretch(1)
        sl.addWidget(cb_wrap)
        if btn is not None:
            btn.setProperty('compactButton', True)
            btn.setMinimumWidth(btn_w)
            btn.setMaximumWidth(btn_w)
            btn.setMinimumHeight(28)
            btn.setMaximumHeight(28)
            btn.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            bwrap = QWidget()
            bh = QHBoxLayout(bwrap)
            bh.setContentsMargins(0, 4, 0, 0)
            bh.setSpacing(0)
            bh.addWidget(btn)
            bh.addStretch(1)
            sl.addWidget(bwrap)
        sl.addStretch(1)
        return sec

    # 右栏：上「显示字段」、下「显示条目」，中间一条横线分隔
    old_lay = gi.layout()
    while old_lay.count():
        old_lay.takeAt(0)
    old_lay.setObjectName('r13MergedGrid')
    old_lay.setContentsMargins(0, 0, 0, 0)
    old_lay.setSpacing(0)
    gi.setTitle('')
    gi.setObjectName('r19FieldIndexHost')
    gi.setStyleSheet(
        'QGroupBox#r19FieldIndexHost{border:none;margin:0;padding:0;}')
    gi.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    inner_v = QVBoxLayout()
    inner_v.setContentsMargins(0, 0, 0, 0)
    inner_v.setSpacing(10)
    inner_v.addWidget(_section(right_items, '显示字段', 'hoverField', btns[0]))
    hsep = QFrame()
    hsep.setFrameShape(QFrame.HLine)
    hsep.setFrameShadow(QFrame.Plain)
    hsep.setFixedHeight(1)
    hsep.setStyleSheet('color:#E6EAF1;background:#E6EAF1;')
    inner_v.addWidget(hsep)
    inner_v.addWidget(_section(left_items, '显示条目', 'hoverIndex', btns[1]))
    cols = max(1, old_lay.columnCount())
    old_lay.addLayout(inner_v, 0, 0, 1, cols)

    # 左栏：保留「列表滑动与排序」原有内容，股票列表框选宽度收窄
    left_wrap = QWidget(gl)
    lv = QVBoxLayout(left_wrap)
    lv.setContentsMargins(0, 0, 0, 0)
    lv.setSpacing(10)
    for it in list_items:
        if isinstance(it, QLayout):
            lv.addLayout(it)
        else:
            # 窄窗口下允许长勾选说明换行，避免撑大整页导致右侧边框裁切
            if isinstance(it, QCheckBox):
                txt = it.text() or ''
                if len(txt) > 24 and '（' in txt and '\n' not in txt:
                    txt = txt.replace('（', '\n（', 1)
                    it.setText(txt)
                it.setMinimumWidth(0)
            elif isinstance(it, QLabel):
                it.setMinimumWidth(0)
                it.setWordWrap(True)
            lv.addWidget(it)
    lst = next((w for w in list_items if isinstance(w, QListWidget)), None)
    if lst is not None:
        lst.setObjectName('lst_hover_order')
        lst.setMinimumWidth(240)
        lst.setMaximumWidth(300)
        lst.setMinimumHeight(150)
        lst.setMaximumHeight(150)
        lst.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)

    # 第二十轮：左右两块对调——左「显示字段 / 显示条目」，右「列表滑动与排序」
    row = QWidget(gl)
    rh = QHBoxLayout(row)
    rh.setContentsMargins(0, 0, 0, 0)
    rh.setSpacing(24)
    gi.setMinimumWidth(280)
    gi.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    left_wrap.setMinimumWidth(248)
    left_wrap.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Minimum)
    rh.addWidget(gi, 0)
    vsep = QFrame()
    vsep.setFrameShape(QFrame.VLine)
    vsep.setFrameShadow(QFrame.Plain)
    vsep.setFixedWidth(1)
    vsep.setStyleSheet('color:#E6EAF1;background:#E6EAF1;')
    rh.addWidget(vsep)
    rh.addWidget(left_wrap, 0)
    rh.addStretch(1)
    if list_lay is not None:
        list_lay.setContentsMargins(10, 10, 10, 10)
        list_lay.setSpacing(8)
        list_lay.addWidget(row)

    gi._r13_hint_filter = _MergedHintFilter(
        gl, hints, cb_grids, _col_w, vertical=True)
    gl.installEventFilter(gi._r13_hint_filter)


def _rearrange_general_page(dlg):
    """第十九轮：常规页「配置迁移」移到「全局热键」右侧同一行。"""
    for inner in dlg.findChildren(QWidget):
        v = inner.layout()
        if not isinstance(v, QVBoxLayout) or v.objectName() == 'r19GeneralDone':
            continue
        hk = next((w for w in inner.findChildren(QGroupBox)
                   if w.objectName() == 'hotkeyGroup'), None)
        mig = next((w for w in inner.findChildren(QGroupBox)
                    if w.title().startswith('配置迁移')), None)
        if (hk is None or mig is None
                or hk.parentWidget() is not inner
                or mig.parentWidget() is not inner):
            continue
        idx_hk = idx_mig = -1
        for i in range(v.count()):
            it = v.itemAt(i)
            if it.widget() is hk:
                idx_hk = i
            elif it.widget() is mig:
                idx_mig = i
        if idx_hk < 0 or idx_mig < 0:
            continue
        v.removeWidget(hk)
        v.removeWidget(mig)
        row = QWidget(inner)
        row.setObjectName('r19GeneralRow')
        rh = QHBoxLayout(row)
        rh.setContentsMargins(0, 0, 0, 0)
        rh.setSpacing(12)
        rh.addWidget(hk, 1)
        rh.addWidget(mig, 1)
        v.insertWidget(min(idx_hk, idx_mig), row)
        v.setObjectName('r19GeneralDone')
        break


def _adapt_general_row(root, avail):
    """窄窗口下收紧常规页「全局热键 + 配置迁移」并排行，避免右侧边框被裁切。"""
    row = root.findChild(QWidget, 'r19GeneralRow')
    if row is None:
        return
    rh = row.layout()
    if not isinstance(rh, QHBoxLayout):
        return
    hk = row.findChild(QGroupBox, 'hotkeyGroup')
    mig = next((g for g in row.findChildren(QGroupBox)
                if g.title().startswith('配置迁移')), None)
    if hk is None or mig is None:
        return
    tight = avail < 900
    if not hasattr(hk, '_r19_full_title'):
        hk._r19_full_title = hk.title()
        mig._r19_full_title = mig.title()
    hk.setTitle('全局热键' if tight else hk._r19_full_title)
    mig.setTitle('配置迁移' if tight else mig._r19_full_title)
    gl = hk.layout()
    if isinstance(gl, QGridLayout):
        if not hasattr(gl, '_r19_orig_col_min'):
            gl._r19_orig_col_min = [gl.columnMinimumWidth(c)
                                    for c in range(gl.columnCount())]
        orig = gl._r19_orig_col_min
        caps = (76, 108, 60, 0)
        gl.setHorizontalSpacing(6 if tight else 12)
        for c, v in enumerate(orig):
            gl.setColumnMinimumWidth(
                c, min(v, caps[c]) if tight and c < len(caps) else v)
    rh.setSpacing(6 if tight else 12)
    for lb in mig.findChildren(QLabel):
        if lb.wordWrap() and not bool(lb.property('r20MigNote')):
            lb.setMinimumWidth(0)
            lb.setMaximumWidth(max(180, (avail - 460) // 2) if tight else _MAX)


def _align_taskbar_appearance(root):
    """第二十轮：任务栏-窗口外观，标题与控件中心对齐，颜色两行同宽同列居中。"""
    grp = next((g for g in root.findChildren(QGroupBox)
                if '窗口外观' in g.title()), None)
    if grp is None:
        return
    form = grp.layout()
    if not isinstance(form, QFormLayout):
        return
    color_rows = []
    for r in range(form.rowCount()):
        li = form.itemAt(r, QFormLayout.LabelRole)
        fi = form.itemAt(r, QFormLayout.FieldRole)
        lw = li.widget() if li is not None else None
        fw = fi.widget() if fi is not None else None
        if (isinstance(lw, QLabel) and isinstance(fw, QWidget)
                and isinstance(fw.layout(), QHBoxLayout)):
            btns = [fw.layout().itemAt(i).widget()
                    for i in range(fw.layout().count())]
            btns = [b for b in btns if isinstance(b, QPushButton)]
            if len(btns) == 2:
                color_rows.append((lw.text() or '', lw, fw, btns))
    target = [(lw, fw, btns) for title, lw, fw, btns in color_rows
              if title in ('窗口背景颜色', '文字颜色')]
    if len(target) == 2:
        fm_main = target[0][2][0].fontMetrics()
        fm_reset = target[0][2][1].fontMetrics()
        main_w = max(fm_main.horizontalAdvance(b.text() or '') + 28
                     for _, _, bs in target for b in bs[:1])
        main_w = max(190, min(240, main_w))
        reset_w = max(92, fm_reset.horizontalAdvance('恢复默认') + 28)
        row_h = 30
        for _lw, fw, btns in target:
            hl = fw.layout()
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(8)
            for b, w in zip(btns, (main_w, reset_w)):
                b.setProperty('compactButton', True)
                b.setMinimumWidth(w)
                b.setMaximumWidth(w)
                b.setMinimumHeight(row_h)
                b.setMaximumHeight(row_h)
                b.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
                if 'text-align:center' not in (b.styleSheet() or ''):
                    b.setStyleSheet((b.styleSheet() or '') +
                                    'text-align:center;')
            fw.setMinimumHeight(row_h)
            fw.setMaximumHeight(row_h)
            fw.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
    # 表单所有行：标题高度抬到与同行控件一致并垂直居中，中心线完全水平
    for r in range(form.rowCount()):
        li = form.itemAt(r, QFormLayout.LabelRole)
        fi = form.itemAt(r, QFormLayout.FieldRole)
        lw = li.widget() if li is not None else None
        fw = fi.widget() if fi is not None else None
        if isinstance(lw, QLabel) and fw is not None:
            h = max(fw.minimumHeight(), fw.sizeHint().height(),
                    _true_size_hint_height(fw))
            lw.setMinimumHeight(h)
            lw.setMaximumHeight(h)
            lw.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lw.setWordWrap(False)
            lw.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)


def _adapt_general_migration(root):
    """第二十轮：常规页「打开配置文件目录」移入配置迁移按钮下方，三按钮同宽对齐。"""
    open_dir = next((b for b in root.findChildren(QPushButton)
                     if '打开配置文件目录' in (b.text() or '')), None)
    mig = next((g for g in root.findChildren(QGroupBox)
                if g.title().startswith('配置迁移')), None)
    if open_dir is None or mig is None:
        return
    mig_lay = mig.layout()
    if not isinstance(mig_lay, QVBoxLayout):
        return
    note = next((lb for lb in mig.findChildren(QLabel)
                 if '导出内容含全部' in (lb.text() or '')), None)
    # 找到原有的两个配置迁移按钮所在行容器
    btn_box = None
    for i in range(mig_lay.count()):
        it = mig_lay.itemAt(i)
        lay = it.layout() if it is not None else None
        if isinstance(lay, QHBoxLayout):
            bs = [lay.itemAt(j).widget() for j in range(lay.count())]
            bs = [b for b in bs if isinstance(b, QPushButton)]
            if len(bs) >= 2:
                btn_box = it
                break
    if btn_box is None and not bool(getattr(mig, '_r20_mig_done', False)):
        return
    # 若尚未迁移，把按钮行容器转为 2 列网格，第三按钮放在左下
    if not bool(getattr(mig, '_r20_mig_done', False)):
        if btn_box is None:
            return
        old_lay = btn_box.layout()
        btns = [old_lay.itemAt(j).widget() for j in range(old_lay.count())]
        btns = [b for b in btns if isinstance(b, QPushButton)]
        while old_lay.count():
            old_lay.takeAt(0)
        mig_lay.removeItem(btn_box)
        grid = QGridLayout()
        grid.setObjectName('r20MigButtonGrid')
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(10)
        for c, b in enumerate(btns[:2]):
            grid.addWidget(b, 0, c, Qt.AlignLeft | Qt.AlignVCenter)
        grid.addWidget(open_dir, 1, 0, Qt.AlignLeft | Qt.AlignVCenter)
        mig_lay.insertLayout(0, grid)
        mig_lay.setSpacing(12)
        for r in range(grid.rowCount()):
            grid.setRowStretch(r, 0)
        # 多余垂直空间由末尾弹性项吸收，避免网格行距被整体拉伸
        mig_lay.addStretch(1)
        mig._r20_mig_btn_grid = grid
        mig._r20_mig_done = True

    grid = getattr(mig, '_r20_mig_btn_grid', None)
    if grid is None:
        return
    # 统一适配可能被全局网格收紧覆盖的间距，保证备注宽度始终精确匹配
    grid.setHorizontalSpacing(8)
    grid.setVerticalSpacing(10)
    # 三个按钮同宽、同高、文字水平垂直居中，左右列沿网格线对齐
    fm = grid.itemAtPosition(0, 0).widget().fontMetrics()
    bw = max(fm.horizontalAdvance(b.text() or '') + 28
             for b in (grid.itemAtPosition(r, c).widget()
                       for r, c in ((0, 0), (0, 1), (1, 0)))
             if b is not None)
    bw = max(119, min(180, bw))
    bh = 34
    for r, c in ((0, 0), (0, 1), (1, 0)):
        w = grid.itemAtPosition(r, c).widget()
        if w is None:
            continue
        w.setProperty('compactButton', True)
        w.setMinimumWidth(bw)
        w.setMaximumWidth(bw)
        w.setMinimumHeight(bh)
        w.setMaximumHeight(bh)
        w.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        if 'text-align:center' not in (w.styleSheet() or ''):
            w.setStyleSheet((w.styleSheet() or '') + 'text-align:center;')
    for c in (0, 1):
        grid.setColumnMinimumWidth(c, bw)
        grid.setColumnStretch(c, 0)
    grid.setColumnStretch(2, 1)
    # 备注宽度 = 上面两个按钮宽度 + 中间间隔，且与按钮保持合适间距
    if note is not None:
        note.setProperty('r20MigNote', True)
        note.setMinimumWidth(2 * bw + grid.horizontalSpacing())
        note.setMaximumWidth(2 * bw + grid.horizontalSpacing())
        note.setWordWrap(True)
        note.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        note.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Minimum)
        note.setMinimumHeight(0)
        note.setMaximumHeight(_MAX)
        need = note.heightForWidth(2 * bw + grid.horizontalSpacing())
        _ensure_height(note, max(need + 2, _true_size_hint_height(note)), _MAX)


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

    def _reset_hover_appearance(self):
        """恢复悬停浮窗外观默认（尺寸 / 不透明度 / 字号 / 行间隔），不含颜色。"""
        for k, v in (('hover_width', 250), ('hover_height', 120),
                     ('hover_opacity', HOVER_OPACITY_DEFAULT),
                     ('hover_font_size', 8),
                     ('hover_row_spacing', 0),
                     ('hover_bg_transparent', HOVER_BG_TRANSPARENT_DEFAULT)):
            self.cfg.set(k, v)

    def hover_page(self):
        page = orig_hover(self)
        _merge_hover_index_field_groups(page)

        app_group = next((g for g in page.findChildren(QGroupBox)
                          if g.title().startswith('浮窗外观')), None)
        if app_group is not None and not getattr(app_group, '_r11_done', False):
            grid = app_group.layout()
            if isinstance(grid, QGridLayout):
                app_group._r11_done = True

                def _mini(name, tip, slot):
                    b = QPushButton('恢复默认')
                    b.setObjectName(name)
                    b.setToolTip(tip)
                    b.setProperty('compactButton', True)
                    b.setProperty('miniReset', True)
                    b.clicked.connect(slot)
                    return b

                # 背景颜色 / 文字颜色：各自独立「恢复默认」
                for r, c, key, name, tip in (
                        (0, 3, 'hover_bg', 'btnHoverBgReset',
                         '恢复浮窗背景颜色为默认（跟随右键菜单背景）'),
                        (1, 3, 'hover_fg', 'btnHoverFgReset',
                         '恢复浮窗文字颜色为默认（跟随右键菜单文字颜色）')):
                    it = grid.itemAtPosition(r, c)
                    btn = it.widget() if it is not None else None
                    if btn is None:
                        continue
                    grid.removeWidget(btn)
                    box = QWidget()
                    hl = QHBoxLayout(box)
                    hl.setContentsMargins(0, 0, 0, 0)
                    hl.setSpacing(6)
                    btn.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
                    hl.addWidget(btn)
                    rb = _mini(name, tip,
                               lambda _c=False, d=self, k=key: d.cfg.set(k, 'auto'))
                    hl.addWidget(rb)
                    hl.addStretch(1)
                    grid.addWidget(box, r, c)
                    setattr(self, name, rb)

                # 原组合「恢复默认外观」拆分为只重置非颜色外观
                old_btn = next((b for b in page.findChildren(QPushButton)
                                if (b.text() or '').startswith('恢复默认外观')),
                               None)
                if old_btn is not None:
                    old_lay = (old_btn.parentWidget().layout()
                               if old_btn.parentWidget() else None)
                    if old_lay is not None:
                        new_btn = QPushButton('恢复默认外观（尺寸 / 不透明度 / 字号）')
                        new_btn.setObjectName('btnHoverAppearanceReset')
                        new_btn.setToolTip('恢复浮窗宽度 / 高度 / 不透明度 / 字号 / 行间隔为默认值；'
                                           '背景与文字颜色由各自「恢复默认」按钮单独控制')
                        new_btn.setProperty('compactButton', True)
                        new_btn.clicked.connect(
                            lambda _c=False, d=self: _reset_hover_appearance(d))
                        old_lay.replaceWidget(old_btn, new_btn)
                        old_btn.hide()
                        old_btn.setParent(None)
                        old_btn.deleteLater()
                        self.btn_hover_appearance_reset = new_btn

                # 背景单独透明开关：置于按钮行之后、说明文字之前
                note, note_row = None, grid.rowCount()
                for r in range(grid.rowCount() - 1, -1, -1):
                    it = grid.itemAtPosition(r, 0)
                    w = it.widget() if it is not None else None
                    if isinstance(w, QLabel) and '浮窗底边' in (w.text() or ''):
                        note, note_row = w, r
                        break
                if note is not None:
                    grid.removeWidget(note)
                chk = QCheckBox('背景单独透明（默认关闭）')
                chk.setMinimumWidth(0)
                chk.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                chk.setObjectName('hoverBgTransparent')
                chk.setChecked(bool(self.cfg.get('hover_bg_transparent',
                                                 HOVER_BG_TRANSPARENT_DEFAULT)))
                chk.setToolTip('关闭（默认）：显示与 Windows 菜单栏一致的灰白色背景板，'
                               '不透明度仅作用于背景板；开启：仅背景透明并给文字加阴影。'
                               '两种状态下浮窗任意位置均可按住拖动')
                chk.toggled.connect(
                    lambda v, d=self: d.cfg.set('hover_bg_transparent', bool(v)))
                grid.addWidget(chk, note_row, 0, 1, 5)
                bg_hint = QLabel('关闭时显示与 Windows 菜单栏一致的灰白背景板；'
                                 '开启后仅背景透明、文字自动加阴影；两种状态均可在浮窗任意位置按住拖动。')
                bg_hint.setProperty('hint', True)
                bg_hint.setWordWrap(True)
                bg_hint.setMinimumWidth(0)
                bg_hint.setStyleSheet('color:#6B7280;font-size:11px;')
                grid.addWidget(bg_hint, note_row + 1, 0, 1, 5)
                if note is not None:
                    grid.addWidget(note, note_row + 2, 0, 1, 5)
                self.cb_hover_bg_transparent = chk

                # 「恢复浮窗默认位置」按钮与说明：移入浮窗外观区（透明开关之后）
                pos_row = QWidget()
                ph = QHBoxLayout(pos_row)
                ph.setContentsMargins(0, 0, 0, 0)
                ph.setSpacing(8)
                pbtn = QPushButton('恢复浮窗默认位置')
                pbtn.setObjectName('btnHoverPosReset')
                pbtn.setProperty('compactButton', True)
                pbtn.setToolTip('恢复浮窗到任务栏上方的默认位置；'
                                '位置按屏幕比例保存，跨电脑保持一致')
                pbtn.clicked.connect(lambda: (
                    self.cfg.set('hover_pos_ratio_x', None),
                    self.cfg.set('hover_pos_ratio_y', None)))
                ph.addWidget(pbtn)
                ptip = QLabel('浮窗可用鼠标左键在任意位置（含背景空白处）按住拖动，'
                              '松开自动记忆；位置按屏幕比例保存，跨电脑保持一致。')
                ptip.setProperty('hint', True)
                ptip.setWordWrap(True)
                ptip.setStyleSheet('color:#6B7280;font-size:11px;')
                ph.addWidget(ptip, 1)
                grid.addWidget(pos_row,
                               note_row + 3 if note is not None else note_row + 2,
                               0, 1, 5)
                self.btn_hover_pos_reset = pbtn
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
            lambda: self.cfg.set(
                'update_url', self.ed_update_url.text().strip()))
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
            '支持矩形、椭圆、箭头、画笔、马赛克与文字标注（按使用顺序叠加：后用者覆盖在前者之上；先框选再马赛克时，马赛克作用于底图与框选的合成结果），撤销 / 重做 / 清空；'
            '标注栏提供 5 个快捷颜色（可在「标注样式」中直接输入颜色代码替换）与自定义按钮，'
            '右侧实时取色区域随鼠标移动自动显示光标处颜色，在截图区域任意处点击右键即可固定该处颜色并显示十六进制色值，'
            '左键单击「已固定」即可应用该颜色绘制矩形、椭圆、文字等标注；'
            '文字工具在截图画布内直接输入并随截图一起复制；支持三档粗细、1-15px 滑杆与实心填充，'
            '实心按钮旁新增默认不勾选的「虚线」按钮，矩形 / 椭圆圈选可绘制虚线边框；'
            '所有调色板改为全中文美化界面，打开截图时会自动收起调色板，不再出现无法框选的问题；'
            '点击最右 » 固定展开或收起折叠工具栏，截图后可直接复制、保存或进入贴图。<br><br>'
            '<b>贴图</b>：将剪贴板图片快速贴到桌面，默认出现在截图框选区左上角（即截图原位置）；'
            '截图贴图按框选范围同等大小显示、原始像素 1:1 不插值，清晰度与截图一致；'
            '默认为贴图增加一圈轻微虚化的玻璃边框（默认仅开启上边框，上 / 下 / 左 / 右可分别勾选或整体关闭），'
            '让贴图窗口与底层界面一眼区分；'
            '可在「选项设置 → 贴图」开启「文字转图片」自定义功能（默认关闭），'
            '开启后复制纯文字再贴图会生成白底文字图片并贴在截图位置；'
            '支持置顶、滚轮缩放、实际大小、旋转与透明度调节；'
            '滚轮缩放采用多帧缓动平滑过渡并锁定母版来源，连续滚轮以当前比例重算锚点，'
            '位置与尺寸同帧更新，不再出现瞬间变形与跳图。<br><br>'
            '<b>超清截图</b>：Per-Monitor DPI 感知下按物理像素抓屏，'
            '并在「选项设置 → 截图 → 截图清晰度」提供原生 1:1 / 2K 超清 / 4K 超清三档，'
            '2K / 4K 使用 Lanczos 高质量重采样与轻度锐化，消除高分屏缩放模糊；'
            '各档均保持贴图逻辑尺寸等于框选范围；开启 4K 超清后，贴图按 100% 显示时'
            '自动使用原生 1:1 像素直出，与底图原界面逐像素一致、不发虚，放大查看时才调用超清母版。<br><br>'
            '<b>左下角网速与行情栏</b>：实时显示上传 / 下载网速、CPU 与内存占用，'
            '以及自选股票、指数、ETF 与国内期货报价（涨红跌绿）；'
            '支持多行情源手动切换、一键连通性检测与故障自动切换，'
            '可自定义刷新间隔、列宽、颜色、透明度与排列方式；右键菜单可快速增删标的与调整显示设置。<br><br>'
            '<b>悬停行情浮窗</b>：鼠标停在左下角显示区域静止或连击即可唤出四大指数与自选标的，'
            '支持列表滚动、自定义显示顺序与字段、深色背景自动反转文字色；'
            '「显示字段」与「显示条目」合并到同一区域（左字段、右条目）左右排布，'
            '中间小字按窗口宽度换行并预留空间，不发生溢出裁切；'
            '浮窗可用系统原生拖动流畅移动到任意位置并自动记忆（背景空白处同样可按住拖动），'
            '也可在浮窗外观区或左下角右键菜单「显示设置」恢复默认位置；'
            '「背景单独透明」默认关闭，此时显示与 Windows 菜单栏一致的灰白色实底板，'
            '不透明度仅作用于背景板；开启后仅背景透明、文字自动加阴影，'
            '两种状态下浮窗任意位置均可按住拖动，背景颜色修改后立即生效；'
            '关闭「启用」后按快捷键仍可短暂唤出浮窗数秒，随后自动消失。<br><br>'
            '<b>自选管理</b>：在「股票 / 期货」页按名称、代码或拼音 / 首字母实时联想，'
            '支持精确到具体期货合约，增删与上下排序后立即生效、无需重启。<br><br>'
            '<b>跨电脑一致性</b>：高 DPI 感知与统一字体、逻辑像素布局，'
            '选项设置窗口可自由调节大小，所有前置标题与对应勾选框、输入框保持同一水平中心线；'
            '按钮与输入框按选项最长文本加余量收紧宽度并上下网格线对齐，文字水平垂直居中，不折叠不遮挡；'
            '各窗口缩放不挤压文字与按钮；任务栏左右距边缘、悬停浮窗位置、悬停浮窗宽高、'
            '选项设置窗口宽高均按屏幕比例保存与换算，更换电脑、分辨率或系统缩放 / 字体后相对位置与比例保持一致；'
            '任务栏「显示位置」左右各有「恢复默认」（左 96 / 右 220），左侧另有「顶格对齐」按钮一键贴紧屏幕左边缘；'
            '所有颜色与不透明度选项均配独立「恢复默认」按钮，排列方式左右两侧的颜色与不透明度各自独立设置与恢复；'
            '排列方式两行「文字颜色」缩进两字、后续按钮整体前移且所有按钮统一宽度沿网格对齐；'
            '输入框统一圆角样式，下拉框默认显示 5 项、多余项可上下滑动，鼠标滚轮不再误改数值而只滚动页面；'
            '输入框高度紧凑合适、与前置标题同一水平中心线对齐且行距舒适，文件夹地址与命名规则等长文本输入框自动加长完整显示，'
            '命名预览的示例与可用占位符各自保持同一行；'
            '「显示条目 / 显示字段」四列按同一虚拟网格线一一对齐、不绘网格线，说明高度稳定不再随窗口缩放无限拉长；'
            '所有输入框文字按实际可见文本区（扣除上下按键与下拉箭头）水平垂直居中；'
            '截图-输出中保存文件夹与文件名规则输入框同宽同高、沿网格线对齐且与标题中心对齐，保存文件夹内文字左侧对齐；'
            '截图行为与贴图窗口顶部各增设总开关（默认开启，关闭立即生效且重启后沿用）；'
            '显示字段 / 显示条目合并区精简冗余文字、两块紧凑同屏且两个恢复默认按钮保持同一水平线；'
            '所有输入框内部文本区校正到真实可见区正中心（上下居中、左右水平居中）；'
            '贴图右键菜单可设置背景色（默认跟随系统菜单色），移除鼠标穿透 / 放大 / 缩小，'
            '新增旋转 180°、水平对称与垂直对称；'
            '设置窗口任意缩放时所有分组边框线完整显示不被裁切；'
            '左下角任务栏加入隐藏自愈与屏幕变化自动重贴底，避免偶发消失；'
            '悬停浮窗「列表滑动与排序」收窄股票列表框选，左栏上下排布「显示字段」与「显示条目」并共用虚拟网格列宽、中间横线分隔，全部同屏不遮挡；'
            '常规页「配置迁移」移到「全局热键」右侧同一行，「打开配置文件目录」置于配置迁移按钮下方，三按钮同宽沿网格线对齐，备注宽度与两按钮及间隔一致；'
            '任务栏窗口外观标题与控件中心对齐、颜色两行按钮同宽同列居中；'
            '多行说明与前置标题首行顶对齐；'
            '托盘左键 / 右键菜单进入选项设置后台预热，快速响应。<br><br>'
            '<b>快捷操作</b>：默认 ALT+A 截图、ALT+S 贴图、ALT+H 悬停行情、ALT+T 任务栏显隐（均可自定义）；'
            '贴图滚轮默认以鼠标所在点为基准缩放（可在贴图设置改为以左上角为基准）；'
            '截图工具栏默认将「椭圆 / 保存 / 取消」收进最右 » 折叠面板（可在截图页自行调整）；'
            '单进程单托盘运行，支持开机自启、配置导入导出与在线检查更新。'
        )
        desc.setTextFormat(Qt.RichText)
        desc.setWordWrap(True)
        desc.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        v.addWidget(desc)
        v.addStretch()
        return w

    def update_name_preview(self):
        """命名预览：示例与可用占位符各自完整同一行，绝不省略/裁切。"""
        if not hasattr(self, 'lbl_name'):
            return
        full = getattr(self, '_namerule_preview_text', '')
        if full:
            full = full.replace('　可用：', '\n可用：')
            if self.lbl_name.text() != full:
                self.lbl_name.setText(full)
        self.lbl_name.setWordWrap(True)
        self.lbl_name.setMinimumWidth(max(
            _HINT_MIN_WIDTH,
            self.lbl_name.fontMetrics().horizontalAdvance(
                '可用：$yyyy-MM-dd_HH-mm-ss$ / $date$ / $time$ / $timestamp$') + 24))
        self.lbl_name.setMaximumWidth(_MAX)
        self.lbl_name.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        _ensure_height(self.lbl_name, _true_size_hint_height(self.lbl_name) + 2, _MAX)

    def refresh_namerule_preview(self):
        orig_refresh(self)
        if hasattr(self, 'lbl_name'):
            self._namerule_preview_text = self.lbl_name.text()
            update_name_preview(self)

    def dialog_init(self, config, stocks, updater, parent=None, hotkeys=None):
        orig_init(self, config, stocks, updater, parent, hotkeys)
        self.setObjectName('settingsDialog')
        _apply_theme(self)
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
            _apply_theme(page)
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
            page._r14_settings = True
            old = self.tabs.widget(stock_idx)
            self.tabs.removeTab(stock_idx)
            self.tabs.insertTab(stock_idx, host, '股票 / 期货')
            if old is not None:
                old.deleteLater()
        if hasattr(self, 'lbl_name'):
            self._namerule_preview_text = self.lbl_name.text()
        _inject_extra_settings(self)
        _rearrange_general_page(self)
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

    玻璃虚化边框：在图片边缘外侧增加一圈轻微虚化的玻璃边框（默认开启，上下左右
    可各自开关），让贴图窗口与底层界面明显区分；图片本体仍与框选范围 1:1。

    超清 4K/2K 贴图清晰度：超清母版物理像素是屏幕显示像素的数倍，100% 显示时
    改用随截图保存的原生 1:1 像素直出（不重采样），放大时才使用超清母版，
    避免「4K 母版缩回屏幕分辨率反而发虚」。
    """
    import app.pinboard as pb

    orig_pin = pb.PinManager.pin

    def pin(self, pixmap, pos=None):
        # 贴图总开关关闭时，停止一切新贴图（热键 / 托盘 / 截图标注入口）
        _cfg = getattr(self, 'cfg', None)
        if _cfg is not None and not bool(_cfg.get('pin_enabled', True)):
            return None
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
        # 玻璃虚化边框在窗口左侧/上侧扩展边宽，窗口原点需相应外移，
        # 保证图片本体仍精确落在截图框选位置。
        if pos is not None:
            mt, _mb, ml, _mr = _glass_margins(getattr(self, 'cfg', None))
            if ml or mt:
                pos = QPoint(pos.x() - ml, pos.y() - mt)
        win = orig_pin(self, pixmap, pos)
        if win is not None:
            # __init__ 内已经 refresh 过一次；窗口归位后按实际所在屏幕的
            # 缩放比例再刷新一次，保证多显示器不同 DPI 下也是 1:1 清晰。
            try:
                sd_now = _screen_dpr(win)
                if abs(sd_now - float(getattr(win, '_pin_sd', sd_now))) > 1e-3:
                    win._refresh()
            except Exception:
                pass
        return win

    pb.PinManager.pin = pin

    def _screen_dpr(win):
        if PIN_SCREEN_DPR_OVERRIDE is not None:
            return float(PIN_SCREEN_DPR_OVERRIDE)
        scr = None
        try:
            scr = QGuiApplication.screenAt(win.frameGeometry().center())
        except Exception:
            scr = None
        if scr is None:
            try:
                scr = QGuiApplication.primaryScreen()
            except Exception:
                scr = None
        try:
            return float(scr.devicePixelRatio()) if scr is not None else 1.0
        except Exception:
            return 1.0

    class _HiDpiPixLabel(QLabel):
        """按物理像素 1:1 直绘图像，并在四周按需绘制玻璃虚化边框。

        Qt6 的 QLabel::setPixmap 会把 dpr=1.5 的 900x450 图转成 dpr=1.0 的
        600x300 图再放大回 900x450，产生插值模糊；这里保留原始物理像素，
        用 QPainter::drawPixmap(target, pm, src)（src 为设备像素矩形）绘制，
        可在与图像同 dpr 的屏幕上做到 1:1 无重采样。
        """

        def __init__(self, parent=None):
            super().__init__(parent)
            self._pin_pm = QPixmap()
            self._glass_bg = QPixmap()
            # (上, 下, 左, 右) 玻璃虚化边宽，逻辑像素
            self._margins = (0, 0, 0, 0)
            # 图片本体的逻辑尺寸（不含虚化边）
            self._img_size = QSize()

        def set_pin_pixmap(self, pm, margins=None, img_size=None, glass_bg=None):
            self._pin_pm = pm
            if margins is not None:
                self._margins = tuple(margins)
            if img_size is not None:
                if isinstance(img_size, QSize):
                    self._img_size = QSize(img_size)
                else:
                    try:
                        iw, ih = img_size
                    except Exception:
                        iw, ih = img_size.width(), img_size.height()
                    self._img_size = QSize(int(iw), int(ih))
            self._glass_bg = glass_bg if glass_bg is not None else QPixmap()
            self.update()

        def _glass_path(self, W, H):
            """按启用虚化的边生成外轮廓：仅开启的边所在角才倒圆角。

            例如默认仅开启上边框时，顶部两角圆角、底部两角保持直角，
            图片本体四周也不会被多余裁切。
            """
            mt, mb, ml, mr = self._margins
            r = min(GLASS_RADIUS, W / 2.0, H / 2.0)
            tl = r if (mt or ml) else 0.0
            tr = r if (mt or mr) else 0.0
            br = r if (mb or mr) else 0.0
            bl = r if (mb or ml) else 0.0
            x0, y0, x1, y1 = 0.5, 0.5, W - 0.5, H - 0.5
            path = QPainterPath()
            path.moveTo(x0 + tl, y0)
            path.lineTo(x1 - tr, y0)
            if tr:
                path.quadTo(x1, y0, x1, y0 + tr)
            path.lineTo(x1, y1 - br)
            if br:
                path.quadTo(x1, y1, x1 - br, y1)
            path.lineTo(x0 + bl, y1)
            if bl:
                path.quadTo(x0, y1, x0, y1 - bl)
            path.lineTo(x0, y0 + tl)
            if tl:
                path.quadTo(x0, y0, x0 + tl, y0)
            path.closeSubpath()
            return path

        def _glass_outline_path(self, W, H):
            """玻璃外圈高光描边：只画在启用虚化的边上，不覆盖图片本体边缘。"""
            mt, mb, ml, mr = self._margins
            r = min(GLASS_RADIUS, W / 2.0, H / 2.0)
            tl = r if (mt or ml) else 0.0
            tr = r if (mt or mr) else 0.0
            br = r if (mb or mr) else 0.0
            bl = r if (mb or ml) else 0.0
            x0, y0, x1, y1 = 0.5, 0.5, W - 0.5, H - 0.5
            path = QPainterPath()
            if mt:
                path.moveTo(x0 + tl, y0)
                path.lineTo(x1 - tr, y0)
            if tr:
                path.moveTo(x1 - tr, y0)
                path.quadTo(x1, y0, x1, y0 + tr)
            if mr:
                path.moveTo(x1, y0 + tr)
                path.lineTo(x1, y1 - br)
            if br:
                path.moveTo(x1, y1 - br)
                path.quadTo(x1, y1, x1 - br, y1)
            if mb:
                path.moveTo(x1 - br, y1)
                path.lineTo(x0 + bl, y1)
            if bl:
                path.moveTo(x0 + bl, y1)
                path.quadTo(x0, y1, x0, y1 - bl)
            if ml:
                path.moveTo(x0, y1 - bl)
                path.lineTo(x0, y0 + tl)
            if tl:
                path.moveTo(x0, y0 + tl)
                path.quadTo(x0, y0, x0 + tl, y0)
            return path

        def paintEvent(self, e):
            pm = self._pin_pm
            if pm.isNull():
                return
            p = QPainter(self)
            p.setRenderHint(QPainter.Antialiasing, True)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            W, H = self.width(), self.height()
            mt, mb, ml, mr = self._margins
            has_glass = bool(mt or mb or ml or mr) and not self._glass_bg.isNull()
            path = self._glass_path(W, H) if has_glass else None
            if has_glass:
                p.save()
                p.setClipPath(path)
                bg = self._glass_bg
                p.drawPixmap(QRectF(0, 0, W, H), bg,
                             QRectF(0, 0, bg.width(), bg.height()))
                # 淡淡的玻璃高光蒙层
                p.fillRect(QRectF(0, 0, W, H), QColor(255, 255, 255, 20))
                p.restore()
            # 图像本体：物理像素 1:1 直绘，不重采样
            p.drawPixmap(QRectF(ml, mt, W - ml - mr, H - mt - mb), pm,
                         QRectF(0, 0, pm.width(), pm.height()))
            if has_glass:
                # 外圈玻璃高光描边
                pen = QPen(QColor(255, 255, 255, 125))
                pen.setWidthF(1.0)
                p.setPen(pen)
                p.setBrush(Qt.NoBrush)
                p.drawPath(self._glass_outline_path(W, H))
                # 图像与虚化边之间的细分界线，只画在开启的边上
                inner = QPen(QColor(0, 0, 0, 70))
                inner.setWidthF(1.0)
                p.setPen(inner)
                if mt:
                    p.drawLine(QPointF(ml, mt - 0.5), QPointF(W - mr, mt - 0.5))
                if mb:
                    p.drawLine(QPointF(ml, H - mb + 0.5),
                               QPointF(W - mr, H - mb + 0.5))
                if ml:
                    p.drawLine(QPointF(ml - 0.5, mt), QPointF(ml - 0.5, H - mb))
                if mr:
                    p.drawLine(QPointF(W - mr + 0.5, mt),
                               QPointF(W - mr + 0.5, H - mb))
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
        sx = -1 if getattr(self, 'flip_h', False) else 1
        sy = -1 if getattr(self, 'flip_v', False) else 1
        xform = QTransform().rotate(getattr(self, 'angle', 0)).scale(sx, sy)
        pm = self.src
        if self.angle or sx < 0 or sy < 0:
            pm = pm.transformed(xform, Qt.SmoothTransformation)
        dpr = pm.devicePixelRatio() or 1.0
        # 逻辑尺寸 = 设备像素 / dpr，scale=1 时正好等于截图框选范围
        lw = pm.width() / dpr
        lh = pm.height() / dpr
        w = max(16, int(round(lw * self.scale)))
        h = max(16, int(round(lh * self.scale)))
        sd = _screen_dpr(self)
        self._pin_sd = sd
        tw = max(1, round(w * sd))
        th = max(1, round(h * sd))
        # 原生截图（无超清放大）用于 100% 及缩小显示；放大时用超清母版
        native = getattr(self, '_native_pm', None)
        if native is None:
            native = _native_for_pixmap(getattr(self, 'src', None))
        if native is not None and (self.angle or sx < 0 or sy < 0):
            native = native.transformed(xform, Qt.SmoothTransformation)
        # 平滑缩放全程锁定同一母版来源：动画中和动画结束都不在原生图 / 超清
        # 母版之间切换，彻底消除跨 100% 或结束瞬间的跳图与清晰度突变。
        locked = getattr(self, '_zoom_base', None)
        if locked is not None:
            base = locked
        elif native is not None and self.scale <= 1.0 + 1e-6:
            base = native
        else:
            base = pm
        # 直接由 scale 计算目标物理像素，避免「先取整逻辑尺寸再乘 dpr」的
        # 二次取整造成 1px 比例抖动； IgnoreAspectRatio 使图像与标签严格同尺寸。
        tw = max(1, int(round(lw * self.scale * sd)))
        th = max(1, int(round(lh * self.scale * sd)))
        w = max(1, int(round(tw / sd)))
        h = max(1, int(round(th / sd)))
        if abs(base.width() - tw) <= 1 and abs(base.height() - th) <= 1:
            shown = QPixmap(base)  # 1:1 原像素：无任何重采样
        else:
            shown = base.scaled(tw, th, Qt.IgnoreAspectRatio,
                                Qt.SmoothTransformation)
        mt, mb, ml, mr = _glass_margins(getattr(self, 'cfg', None))
        LW, LH = ml + w + mr, mt + h + mb
        glass_bg = QPixmap()
        if mt or mb or ml or mr:
            # 贴图边缘的玻璃虚化：缩小再放大得到柔和虚化背景；
            # 用 1/16 中间图与快速缩小，保证逐帧动画不丢帧。
            lpw = max(1, round(LW * sd))
            lph = max(1, round(LH * sd))
            sw = max(1, lpw // 16)
            sh = max(1, lph // 16)
            small = shown.scaled(sw, sh, Qt.IgnoreAspectRatio,
                                 Qt.FastTransformation)
            glass_bg = small.scaled(lpw, lph, Qt.IgnoreAspectRatio,
                                    Qt.SmoothTransformation)
            glass_bg.setDevicePixelRatio(sd)
        shown.setDevicePixelRatio(sd)
        label = _setup_label(self)
        label.set_pin_pixmap(shown, (mt, mb, ml, mr), (w, h), glass_bg)
        label.setFixedSize(LW, LH)
        self.adjustSize()
        self.update()

    pb.PinWindow._refresh = _refresh

    # ---- 贴图右键菜单：可配置背景色，删除鼠标穿透/放大/缩小，
    #      新增旋转 180°、水平对称、垂直对称 ----
    def _rotate_pin(self, delta):
        # 仅累加角度，由 _refresh 统一对 src 与超清母版做同一变换，避免双重旋转
        self.angle = (int(getattr(self, 'angle', 0)) + int(delta)) % 360
        self._zoom_base = None
        self._refresh()

    def _flip_pin(self, axis):
        if axis == 'h':
            self.flip_h = not bool(getattr(self, 'flip_h', False))
        else:
            self.flip_v = not bool(getattr(self, 'flip_v', False))
        self._zoom_base = None
        self._refresh()

    def _pin_menu(self):
        m = QMenu(self)
        cfg = getattr(self, 'cfg', None)
        m.setStyleSheet(_pin_menu_qss(cfg))

        def add(text, fn, check=None):
            a = QAction(text, self)
            a.triggered.connect(fn)
            if check is not None:
                a.setCheckable(True)
                a.setChecked(bool(check))
            m.addAction(a)
            return a

        add('置顶', lambda: self._toggle('topmost'),
            getattr(self, 'topmost', False))
        m.addSeparator()
        add('实际大小', lambda: self._zoom(1.0 / max(0.1, self.scale)))
        add('旋转 90°', lambda: self._rotate_pin(90))
        add('旋转 180°', lambda: self._rotate_pin(180))
        add('水平对称', lambda: self._flip_pin('h'))
        add('垂直对称', lambda: self._flip_pin('v'))
        m.addSeparator()
        add('不透明度 +', lambda: self._opacity(0.1))
        add('不透明度 -', lambda: self._opacity(-0.1))
        m.addSeparator()
        add('复制到剪贴板',
            lambda: QGuiApplication.clipboard().setPixmap(
                self.label.pixmap() if getattr(self, 'label', None) is not None
                and not self.label.pixmap().isNull() else self.src))
        add('保存图片...', self._save)
        m.addSeparator()
        add('关闭贴图 (Esc)', self.close_me)
        m.exec(QCursor.pos())

    pb.PinWindow._rotate_pin = _rotate_pin
    pb.PinWindow._flip_pin = _flip_pin
    pb.PinWindow._menu = _pin_menu

    # ---- 贴图滚轮平滑缩放：默认以鼠标所在点缩放，可选贴图左上角 ----
    def _zoom_frame(self, scale):
        """按同一比例一次性完成定位与内容刷新，杜绝「先变形再跳位」的两帧跳动。"""
        self.scale = scale
        anchor = getattr(self, '_zoom_anchor', None)
        if anchor is not None:
            gp, content, s0 = anchor
            if s0 > 0:
                try:
                    mt, _mb, ml, _mr = _glass_margins(self.cfg)
                except Exception:
                    mt = ml = 0
                f = scale / s0
                nx = gp.x() - (content.x() * f + ml)
                ny = gp.y() - (content.y() * f + mt)
                self.move(int(round(nx)), int(round(ny)))
        self._refresh()

    def _zoom_tick(self):
        t0 = getattr(self, '_zoom_t0', 0.0)
        dur = max(0.01, PIN_ZOOM_ANIM_MS / 1000.0)
        t = min(1.0, (time.monotonic() - t0) / dur)
        eased = 1.0 - (1.0 - t) ** 3
        s = (self._zoom_from
             + (self._zoom_target - self._zoom_from) * eased)
        if t >= 1.0:
            s = self._zoom_target
            tm = getattr(self, '_zoom_timer', None)
            if tm is not None:
                tm.stop()
        self._zoom_frame(s)
        if t >= 1.0:
            # 保持 _zoom_base 不变，动画结束不再切换母版，杜绝末帧跳图
            self._zoom_anchor = None
            self._zoom_active = False

    def _zoom_finish(self):
        """立即完成平滑缩放（测试与极端场景下使用）。"""
        tm = getattr(self, '_zoom_timer', None)
        if tm is not None:
            tm.stop()
        target = getattr(self, '_zoom_target', None)
        if target is not None:
            self._zoom_frame(float(target))
        self._zoom_anchor = None
        self._zoom_active = False

    def wheel_event(self, e):
        delta = e.angleDelta().y()
        if delta == 0:
            return
        try:
            step = float(self.cfg.get('pin_zoom_step', 0.1))
        except (TypeError, ValueError):
            step = 0.1
        cur = float(getattr(self, '_zoom_target',
                            getattr(self, 'scale', 1.0) or 1.0))
        target = max(0.1, min(8.0,
                              cur * (1.0 + step if delta > 0 else 1.0 - step)))
        self._zoom_target = target
        # 连续滚轮时以「当前实际比例」为新动画起点与锚点基准，
        # 避免用旧起点换算新局部坐标导致窗口瞬间跳动。
        start_scale = float(getattr(self, 'scale', 1.0) or 1.0)
        self._zoom_start_scale = start_scale
        self._zoom_from = start_scale
        src = getattr(self, 'src', None)
        native = getattr(self, '_native_pm', None)
        if native is None:
            native = _native_for_pixmap(src)
        if self.angle and native is not None:
            native = native.transformed(QTransform().rotate(self.angle),
                                        Qt.SmoothTransformation)
        if not getattr(self, '_zoom_active', False):
            # 首次滚轮锁定母版：以「当前比例」而非目标比例选择，保证首帧与
            # 当前画面一致；后续整段手势（含动画结束）都沿用同一母版。
            if start_scale > 1.0 + 1e-6:
                self._zoom_base = src if src is not None else native
            else:
                self._zoom_base = native if native is not None else src
        anchor_tl = str(self.cfg.get('pin_zoom_anchor', 'cursor')) == 'topleft'
        if anchor_tl:
            self._zoom_anchor = None
        else:
            gp = QCursor.pos()
            local = self.mapFromGlobal(gp)
            try:
                mt, _mb, ml, _mr = _glass_margins(self.cfg)
            except Exception:
                mt = ml = 0
            content = local - QPoint(ml, mt)
            self._zoom_anchor = (gp, content, start_scale)
        tm = getattr(self, '_zoom_timer', None)
        if tm is None:
            tm = QTimer(self)
            tm.setInterval(16)
            tm.timeout.connect(self._zoom_tick)
            self._zoom_timer = tm
        self._zoom_t0 = time.monotonic()
        self._zoom_active = True
        if not tm.isActive():
            tm.start()
        e.accept()

    pb.PinWindow._zoom_frame = _zoom_frame
    pb.PinWindow._zoom_tick = _zoom_tick
    pb.PinWindow._zoom_finish = _zoom_finish
    pb.PinWindow.wheelEvent = wheel_event


def apply_all():
    """在导入 app.main 之前调用一次即可生效。"""
    _patch_color_dialog()
    patch_winapi()
    patch_monitor()
    patch_taskbar_dock()
    patch_hover_popup()
    patch_capture()
    patch_pinboard()
    patch_settings_dialog()
    patch_main()
