# -*- coding: utf-8 -*-
"""可视化布局调节层（测试版启用；保存的布局在正式版同样自动生效）。

工作方式：
1. 设置对话框完成原有自适应布局后，把每个标签页内由布局管理的控件
   「脱离布局」转为页面内绝对坐标，保留初始位置与尺寸；
2. 测试版中，鼠标拖动控件边缘 / 四角可自由拉伸宽高，拖动控件主体可移动；
   拖动时自动比对同页其余控件的左边 / 中线 / 右边与上边 / 中线 / 下边，
   一旦对齐即吸附并在页面上绘制竖直 / 水平虚线定位线；
3. 每个页面右下角提供「确认保存本页布局」与「恢复本页默认」，确认后写入
   %APPDATA%\\Snipaste\\layout_design.json，正式版启动自动应用同一布局。
"""
from __future__ import annotations

import json
import os

from PySide6.QtCore import Qt, QRect, QPoint, QTimer, QEvent, QObject
from PySide6.QtGui import QColor, QCursor, QPainter, QPen
from PySide6.QtWidgets import (
    QApplication, QWidget, QLabel, QPushButton, QAbstractButton,
    QLineEdit, QComboBox, QSpinBox, QListWidget, QScrollArea,
    QHBoxLayout, QVBoxLayout, QSizePolicy,
)

_MAX = 16777215
_SNAP_TOL = 5          # 对齐吸附阈值（逻辑像素）
_EDGE_TOL = 7          # 边缘拉伸手柄感应范围
_DRAG_THRESHOLD = 3    # 超过该位移才视为拖动，保留普通点击行为
_MIN_W = 24
_MIN_H = 18

_CURSORS = {
    'nw': Qt.SizeFDiagCursor, 'se': Qt.SizeFDiagCursor,
    'ne': Qt.SizeBDiagCursor, 'sw': Qt.SizeBDiagCursor,
    'e': Qt.SizeHorCursor, 'w': Qt.SizeHorCursor,
    'n': Qt.SizeVerCursor, 's': Qt.SizeVerCursor,
    'move': Qt.SizeAllCursor,
}


# ---------------------------------------------------------------------------
# 布局配置读写
# ---------------------------------------------------------------------------
def layout_file():
    base = os.environ.get('APPDATA') or os.path.expanduser('~')
    return os.path.join(base, 'Snipaste', 'layout_design.json')


def load_layouts():
    try:
        p = layout_file()
        if os.path.isfile(p):
            with open(p, 'r', encoding='utf-8') as f:
                d = json.load(f)
            if isinstance(d, dict) and isinstance(d.get('pages'), dict):
                return d['pages']
    except Exception:
        pass
    return {}


def _write_layouts(pages):
    p = layout_file()
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'version': 1, 'pages': pages}, f,
                  ensure_ascii=False, indent=2)
        f.write('\n')
    os.replace(tmp, p)
    return p


def save_page(tab, rects, labels):
    pages = load_layouts()
    page = {}
    for key, r in rects.items():
        item = {'x': int(r.x()), 'y': int(r.y()),
                'w': int(r.width()), 'h': int(r.height())}
        if labels.get(key):
            item['label'] = labels[key]
        page[key] = item
    pages[tab] = page
    return _write_layouts(pages)


def clear_page(tab):
    pages = load_layouts()
    pages.pop(tab, None)
    return _write_layouts(pages)


# ---------------------------------------------------------------------------
# 虚线定位线覆盖层
# ---------------------------------------------------------------------------
class _GuidePainter(QWidget):
    """绘制在页面最上层、完全鼠标穿透的定位线层。"""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName('designerGuideOverlay')
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.guides = []
        self.selection = None

    def set_guides(self, guides):
        self.guides = list(guides or [])
        self.update()
        self.raise_()

    def set_selection(self, widget):
        self.selection = widget
        self.update()
        self.raise_()

    def paintEvent(self, _event):
        p = QPainter(self)
        try:
            if (self.selection is not None
                    and self.selection.parentWidget() is self.parentWidget()):
                p.setPen(QPen(QColor('#2563EB'), 1, Qt.DashLine))
                p.drawRect(self.selection.geometry().adjusted(-1, -1, 0, 0))
            if self.guides:
                p.setPen(QPen(QColor('#E11D48'), 1, Qt.DashLine))
                for orient, pos in self.guides:
                    if orient == 'v':
                        p.drawLine(pos, 0, pos, self.height())
                    else:
                        p.drawLine(0, pos, self.width(), pos)
        finally:
            p.end()


class _PageResizeFilter(QObject):
    def __init__(self, page, overlay):
        super().__init__(page)
        self.page = page
        self.overlay = overlay

    def eventFilter(self, obj, event):
        if obj is self.page and event.type() == QEvent.Resize:
            self.overlay.setGeometry(self.page.rect())
            self.overlay.raise_()
        return False


class _BarResizeFilter(QObject):
    def __init__(self, sa, reposition):
        super().__init__(sa)
        self.sa = sa
        self.reposition = reposition

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Resize, QEvent.Show):
            self.reposition()
        return False


# ---------------------------------------------------------------------------
# 页面脱离布局 + 保存布局回放
# ---------------------------------------------------------------------------
_ATOMIC = (
    QLabel, QPushButton, QAbstractButton, QLineEdit, QComboBox, QSpinBox,
    QScrollArea, QListWidget,
)


def _layout_widgets(layout, out):
    """递归收集所有由布局管理的控件（含 QGroupBox / 容器 QWidget 内部）。"""
    if layout is None:
        return
    for i in range(layout.count()):
        item = layout.itemAt(i)
        if item is None:
            continue
        w = item.widget()
        if w is not None:
            out.append((layout, w))
            if not isinstance(w, _ATOMIC) and w.layout() is not None:
                _layout_widgets(w.layout(), out)
        sub = item.layout()
        if sub is not None:
            _layout_widgets(sub, out)


def _content_bounds(page):
    rects = [w.geometry() for w in page._designer_widgets.values()]
    if not rects:
        return 320, 200
    return (max(r.right() for r in rects) + 28,
            max(r.bottom() for r in rects) + 28)


def _attach_bar(sa, page, tab):
    """在每个页面右下角放确认保存 / 恢复默认按钮。"""
    vp = sa.viewport()
    bar = QWidget(vp)
    bar.setObjectName('designerBar')
    bar.setAttribute(Qt.WA_StyledBackground, True)
    bar.setToolTip('拖动控件边缘 / 四角可自由拉伸宽高，拖动控件主体可移动；'
                   '对齐其它控件时自动显示竖直 / 水平虚线定位线；'
                   '调好本页后点击「确认保存本页」')
    bar.setStyleSheet(
        'QWidget#designerBar{background:#F8FAFF;border:1px solid #BFD0EC;'
        'border-radius:8px;}\n'
        'QLabel#designerStatus{color:#2563EB;font-size:11px;}'
    )
    lay = QHBoxLayout(bar)
    lay.setContentsMargins(8, 4, 8, 4)
    lay.setSpacing(6)
    status = QLabel('')
    status.setObjectName('designerStatus')
    lay.addWidget(status)
    btn_reset = QPushButton('恢复本页默认')
    btn_reset.setObjectName('designerResetBtn')
    btn_reset.setFixedHeight(26)
    btn_save = QPushButton('确认保存本页')
    btn_save.setObjectName('designerSaveBtn')
    btn_save.setFixedHeight(26)
    btn_save.setStyleSheet(
        'QPushButton#designerSaveBtn{background:#2563EB;color:#FFFFFF;'
        'border:1px solid #1D4ED8;border-radius:6px;padding:2px 10px;}\n'
        'QPushButton#designerSaveBtn:hover{background:#1D4ED8;}'
    )
    lay.addWidget(btn_reset)
    lay.addWidget(btn_save)

    def _flash(msg):
        status.setText(msg)
        QTimer.singleShot(2500, lambda: status.setText(''))

    def _on_save():
        rects = {k: w.geometry() for k, w in page._designer_widgets.items()}
        cw, ch = _content_bounds(page)
        page.setMinimumSize(max(320, cw), max(200, ch))
        path = save_page(tab, rects, page._designer_labels)
        _flash('已保存本页布局')

    def _on_reset():
        clear_page(tab)
        for key, w in page._designer_widgets.items():
            w.setGeometry(page._designer_rects[key])
        cw, ch = _content_bounds(page)
        page.setMinimumSize(max(320, cw), max(200, ch))
        _flash('已恢复默认')

    btn_save.clicked.connect(_on_save)
    btn_reset.clicked.connect(_on_reset)

    def _position():
        v = sa.viewport()
        bar.adjustSize()
        bar.move(max(0, v.width() - bar.width() - 10),
                 max(0, v.height() - bar.height() - 10))
        bar.raise_()

    bar._designer_position = _position
    sa._designer_bar = bar
    sa._designer_bar_filter = _BarResizeFilter(sa, _position)
    sa.installEventFilter(sa._designer_bar_filter)
    _position()
    QTimer.singleShot(0, _position)


def _activate_layouts(layout):
    """强制布局立即计算，保证脱离前拿到与正式版完全一致的几何坐标。"""
    if layout is None:
        return
    layout.activate()
    for i in range(layout.count()):
        item = layout.itemAt(i)
        if item is None:
            continue
        if item.layout() is not None:
            _activate_layouts(item.layout())
        elif item.widget() is not None:
            w = item.widget()
            if not isinstance(w, _ATOMIC) and w.layout() is not None:
                _activate_layouts(w.layout())


def _detach_page(page, tab, interactive):
    if getattr(page, '_designer_detached', False):
        return
    entries = []
    _layout_widgets(page.layout(), entries)
    if not entries:
        return
    _activate_layouts(page.layout())
    QApplication.processEvents()
    captured = []
    for lay, w in entries:
        r = QRect(w.mapTo(page, QPoint(0, 0)), w.size())
        visible = not w.isHidden()
        try:
            lay.removeWidget(w)
        except Exception:
            pass
        w.setParent(page)
        # 解除自适应阶段设置的固定宽高，否则 setGeometry 会被 min/max 钳制
        w.setMinimumSize(0, 0)
        w.setMaximumSize(_MAX, _MAX)
        w.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
        w.setGeometry(r)
        if visible:
            w.show()
        captured.append((w, r))

    # 清空原布局，避免自动重排覆盖用户手动调节的几何尺寸
    page.setLayout(QVBoxLayout())

    counters = {}
    keys = {}
    labels = {}
    rects = {}
    widgets = {}
    for w, r in captured:
        k = (type(w).__name__, w.objectName() or '')
        n = counters.get(k, 0)
        counters[k] = n + 1
        key = '%s|%s|%d' % (k[0], k[1], n)
        keys[w] = key
        if hasattr(w, 'text'):
            txt = str(w.text() or '').replace('\n', ' ').strip()
        elif hasattr(w, 'title'):
            txt = str(w.title() or '').strip()
        else:
            txt = ''
        labels[key] = txt[:48]
        rects[key] = r
        widgets[key] = w
        w.setProperty('designerKey', key)

    # 控件提升到 QGroupBox 边框之上，保证视觉层级不变
    for w, _r in captured:
        w.raise_()

    overlay = _GuidePainter(page)
    overlay.setGeometry(page.rect())
    overlay.raise_()
    page._designer_overlay = overlay
    page._designer_resize_filter = _PageResizeFilter(page, overlay)
    page.installEventFilter(page._designer_resize_filter)
    page._designer_detached = True
    page._designer_active = bool(interactive)
    page._designer_keys = keys
    page._designer_labels = labels
    page._designer_rects = rects
    page._designer_widgets = widgets
    page._designer_tab = tab

    # 回放已保存的页面布局（测试版与正式版共用）
    saved = load_layouts().get(tab, {})
    for key, box in saved.items():
        w = widgets.get(key)
        if w is None or not isinstance(box, dict):
            continue
        try:
            x, y = int(box['x']), int(box['y'])
            ww, hh = max(_MIN_W, int(box['w'])), max(_MIN_H, int(box['h']))
            r = QRect(x, y, ww, hh)
            w.setGeometry(r)
            rects[key] = r
        except Exception:
            pass

    cw, ch = _content_bounds(page)
    page.setMinimumSize(max(320, cw), max(200, ch))
    page.setMaximumSize(_MAX, _MAX)
    if interactive:
        sa = _scroll_for(page)
        if sa is not None:
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            sa.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
            _attach_bar(sa, page, tab)


def _scroll_for(page):
    p = page.parentWidget()
    while p is not None:
        if isinstance(p, QScrollArea) and p.widget() is page:
            return p
        p = p.parentWidget()
    return None


class _DialogShowFilter(QObject):
    """等待对话框首次按真实尺寸显示后再脱离布局，捕获最终几何。"""

    def __init__(self, dlg, apply_fn):
        super().__init__(dlg)
        self.dlg = dlg
        self.apply_fn = apply_fn
        self.done = False

    def eventFilter(self, obj, event):
        if obj is not self.dlg or getattr(self.dlg, '_designer_applied', False):
            return False
        if event.type() in (QEvent.Show, QEvent.ShowToParent, QEvent.Resize,
                            QEvent.Polish):
            QTimer.singleShot(0, self.apply_fn)
        return False


def setup_dialog(dlg, interactive=False):
    """在 SettingsDialog 完成原始自适应后调用；首次显示后执行脱离。"""
    pages = load_layouts()
    dlg._designer_active = bool(interactive)
    if interactive and '布局调节 Beta 版' not in dlg.windowTitle():
        dlg.setWindowTitle(dlg.windowTitle() + ' · 布局调节 Beta 版')

    def _apply():
        if getattr(dlg, '_designer_applied', False) or not dlg.isVisible():
            return
        dlg._designer_applied = True
        for i in range(dlg.tabs.count()):
            tab = dlg.tabs.tabText(i)
            p = dlg.tabs.widget(i)
            sa = p.findChild(QScrollArea) if p is not None else None
            inner = sa.widget() if sa is not None else p
            if inner is None:
                continue
            if interactive or tab in pages:
                _detach_page(inner, tab, interactive)

    dlg._designer_show_filter = _DialogShowFilter(dlg, _apply)
    dlg.installEventFilter(dlg._designer_show_filter)
    QTimer.singleShot(0, _apply)


# ---------------------------------------------------------------------------
# 拖拽 / 拉伸 / 吸附
# ---------------------------------------------------------------------------
def _handle_at(w, pos):
    x, y = pos.x(), pos.y()
    W, H = w.width(), w.height()
    tl = min(_EDGE_TOL, max(2, W // 4))
    tv = min(_EDGE_TOL, max(2, H // 4))
    left = x <= tl
    right = x >= W - tl
    top = y <= tv
    bottom = y >= H - tv
    if left and top:
        return 'nw'
    if right and top:
        return 'ne'
    if left and bottom:
        return 'sw'
    if right and bottom:
        return 'se'
    if right:
        return 'e'
    if left:
        return 'w'
    if bottom:
        return 's'
    if top:
        return 'n'
    return 'move'


def _base_lines(page, exclude):
    xs, ys = [], []
    for w in page._designer_widgets.values():
        if w is exclude:
            continue
        r = w.geometry()
        xs.extend((r.left(), r.center().x(), r.right()))
        ys.extend((r.top(), r.center().y(), r.bottom()))
    return xs, ys


def _best_snap(candidates, bases):
    best = None
    for c in candidates:
        for b in bases:
            d = b - c
            if abs(d) <= _SNAP_TOL:
                if best is None or abs(d) < abs(best[0]):
                    best = (d, b)
    return best


class _DesignerEventFilter(QObject):
    def __init__(self, app):
        super().__init__(app)
        self.drag = None
        self.clear_timer = QTimer(self)
        self.clear_timer.setSingleShot(True)
        self.clear_timer.timeout.connect(self._clear_guides)

    def _clear_guides(self):
        st = self.drag
        if st is not None and st['overlay'] is not None:
            st['overlay'].set_guides([])

    def eventFilter(self, obj, event):
        t = event.type()
        if t not in (QEvent.MouseButtonPress, QEvent.MouseMove,
                     QEvent.MouseButtonRelease, QEvent.Leave):
            return False
        if not isinstance(obj, QWidget):
            return False
        page = obj.parentWidget()
        if page is None or not getattr(page, '_designer_active', False):
            return False
        if obj is getattr(page, '_designer_overlay', None):
            return False
        key = obj.property('designerKey')
        if not key or key not in getattr(page, '_designer_widgets', {}):
            return False

        overlay = page._designer_overlay

        if t == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            pos = event.position().toPoint()
            handle = _handle_at(obj, pos)
            bx, by = _base_lines(page, obj)
            self.drag = {
                'widget': obj, 'page': page, 'overlay': overlay,
                'handle': handle, 'start_geo': obj.geometry(),
                'start_global': event.globalPosition().toPoint(),
                'base_x': bx, 'base_y': by, 'moved': False,
            }
            overlay.set_selection(obj)
            return False

        if t == QEvent.MouseMove:
            if self.drag is None or self.drag['widget'] is not obj:
                pos = event.position().toPoint()
                obj.setCursor(_CURSORS.get(_handle_at(obj, pos), Qt.ArrowCursor))
                return False
            st = self.drag
            delta = event.globalPosition().toPoint() - st['start_global']
            if not st['moved']:
                if abs(delta.x()) < _DRAG_THRESHOLD and abs(delta.y()) < _DRAG_THRESHOLD:
                    return False
                st['moved'] = True
            self._apply_drag(delta)
            event.accept()
            return True

        if t == QEvent.MouseButtonRelease:
            st = self.drag
            if st is not None and st['widget'] is obj:
                if st['moved']:
                    cw, ch = _content_bounds(page)
                    page.setMinimumSize(max(320, cw), max(200, ch))
                    self.clear_timer.start(1200)
                    event.accept()
                    return True
                self.drag = None
            return False

        if t == QEvent.Leave and (self.drag is None or self.drag['widget'] is not obj):
            obj.unsetCursor()
        return False

    def _apply_drag(self, delta):
        st = self.drag
        if st is None:
            return
        g = st['start_geo']
        h = st['handle']
        dx, dy = delta.x(), delta.y()
        x, y, w, hh = g.x(), g.y(), g.width(), g.height()
        if h == 'move':
            x += dx
            y += dy
        else:
            if 'e' in h:
                w += dx
            if 'w' in h:
                w -= dx
                x += dx
            if 's' in h:
                hh += dy
            if 'n' in h:
                hh -= dy
                y += dy
        w = max(_MIN_W, w)
        hh = max(_MIN_H, hh)

        if h == 'move':
            cx = [x, x + w // 2, x + w]
            cy = [y, y + hh // 2, y + hh]
        else:
            cx = ([x + w] if 'e' in h else [x] if 'w' in h else [])
            cy = ([y + hh] if 's' in h else [y] if 'n' in h else [])
        sx = _best_snap(cx, st['base_x']) if cx else None
        sy = _best_snap(cy, st['base_y']) if cy else None
        guides = []
        if sx is not None:
            adx = sx[0]
            if h == 'move':
                x += adx
            elif 'e' in h:
                w += adx
            elif 'w' in h:
                x += adx
                w -= adx
            for c in cx:
                for b in st['base_x']:
                    if abs(c + adx - b) <= 1:
                        guides.append(('v', b))
        if sy is not None:
            ady = sy[0]
            if h == 'move':
                y += ady
            elif 's' in h:
                hh += ady
            elif 'n' in h:
                y += ady
                hh -= ady
            for c in cy:
                for b in st['base_y']:
                    if abs(c + ady - b) <= 1:
                        guides.append(('h', b))

        st['widget'].setGeometry(QRect(x, y, max(_MIN_W, w), max(_MIN_H, hh)))
        st['overlay'].set_guides(list(dict.fromkeys(guides)))


_enabled = False


def enable(interactive=False):
    """安装全局拖拽过滤器；interactive=True 为测试版布局编辑模式。"""
    global _enabled
    app = QApplication.instance()
    if app is None:
        return
    if not getattr(app, '_snipaste_designer_installed', False):
        app._snipaste_designer_filter = _DesignerEventFilter(app)
        app.installEventFilter(app._snipaste_designer_filter)
        app._snipaste_designer_installed = True
    _enabled = interactive
