"""综合验证本轮全部改动 + 既有修复层（离屏运行）。"""
import os
import sys
import tempfile
import ctypes
import time

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='snipaste_verify_')
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'rebuild')))

import app.fixes as fixes
fixes.enable_dpi_awareness()
from PySide6.QtWidgets import (
    QApplication, QLabel, QPushButton, QToolButton, QGroupBox, QWidget, QFrame,
    QFormLayout, QLineEdit, QComboBox, QSpinBox, QAbstractSpinBox,
    QScrollArea, QSlider, QColorDialog, QMenu, QGraphicsDropShadowEffect,
    QCheckBox, QHBoxLayout, QLayout, QListWidget,
)
from PySide6.QtCore import QRect, QPoint, QPointF, QEvent, Qt
from PySide6.QtGui import (
    QMouseEvent, QKeyEvent, QWheelEvent, QCursor, QColor, QFont,
    QPixmap, QImage, QPainter, QGuiApplication,
)
from PIL import Image, ImageDraw
import PIL.ImageGrab as ig

a = QApplication([])
fixes.init_app_style(a)
fixes.apply_all()

import app.config as cfg_mod
import app.settings_dialog as sd
import app.monitor as mon
import app.hover_popup as hp
import app.capture as cap

cfg = cfg_mod.Config()
# 像素级基准断言按「原生 1:1」档位运行；2K/4K 超清档位在第 15 节单独验证
cfg_mod.DEFAULTS['capture_quality'] = 'native'
cfg.set('capture_quality', 'native')
log = []

# ---------- 1. 股票/期货完整管理页 + 数据源 ----------
sources = [sid for sid, _, _ in mon.QUOTE_SOURCES]
assert all(s in sources for s in ('sina', 'tencent', 'eastmoney', 'ths', 'dolphin', 'compass')), sources
log.append('1) 行情数据源 %d 个: %s' % (len(sources), ','.join(sources)))

dlg = sd.SettingsDialog(cfg, None, None, None)
dlg.show()
assert dlg.tabs.count() == 8, dlg.tabs.count()
stock_idx = next(i for i in range(dlg.tabs.count()) if '股票' in dlg.tabs.tabText(i))
dlg.tabs.setCurrentIndex(stock_idx)
dlg.resize(900, 760)
a.processEvents()
page = dlg._stock_page
assert hasattr(page, 'btn_probe') and len(page.source_buttons) == len(sources)
assert not any('打开完整管理窗口' in b.text()
               for i in range(dlg.tabs.count())
               for b in dlg.tabs.widget(i).findChildren(QPushButton))
assert not any('窗口设置' in g.title() for g in page.findChildren(QGroupBox))
log.append('2) 股票/期货页已替换完整管理页，无重复的窗口设置板块')

# 候选/自选面板边框与内容无溢出
panels = [f for f in page.findChildren(QFrame) if f.objectName() == 'symbolPanel']
assert len(panels) == 2
for p in panels:
    for ch in p.findChildren(QWidget):
        if ch.isVisible():
            r = ch.geometry()
            assert r.left() >= 0 and r.top() >= 0, ('OVERFLOW', ch.objectName())
            assert r.right() <= p.width() + 2 and r.bottom() <= p.height() + 2, (
                'OVERFLOW', ch.objectName(), r, p.geometry())
log.append('3) 候选/自选双面板边框与内容严格贴合，无溢出')

# 显示设置：4 按钮/行 + 右侧较大检查按钮 + 行间距充足
for b in page.source_buttons:
    assert b.objectName() == 'sourceBtn' and b.isCheckable()
rows = {}
for b in page.source_buttons:
    rows.setdefault(b.geometry().y(), []).append(b.geometry().x())
assert len(rows) == 2 and all(len(x) == 4 for x in rows.values()), rows
assert page.btn_probe.height() >= 44 and page.btn_probe.width() >= 130
assert page.btn_probe.geometry().left() > max(
    b.geometry().right() for b in page.source_buttons), '检查按钮与数据源重叠'
spin_r = page.spin.geometry()
src_first = page.source_buttons[0].geometry()
assert spin_r.bottom() + 30 < src_first.top(), ('刷新间隔与数据源重叠', spin_r, src_first)
page._select_source('ths')
assert cfg.get('quote_source') == 'ths'
log.append('4) 显示设置间隔充足；数据源 4 按钮/行 + 右侧较大「检查行情源」，切换生效')

# ---------- 2. 悬停浮窗默认跟随 Windows 菜单色 / 拖拽不中断 ----------
syscol = ctypes.windll.user32.GetSysColor(4)
expect_bg = '#%02X%02X%02X' % (syscol & 255, (syscol >> 8) & 255, (syscol >> 16) & 255)
assert cfg.get('menu_bg').upper() == expect_bg, (cfg.get('menu_bg'), expect_bg)
screen = a.primaryScreen().geometry()
dock = QWidget()
dock.setGeometry(96, screen.bottom() - 48, 67, 48)
pop = hp.HoverQuotePopup(cfg)
pop.place(dock)
tbh = fixes._logical_taskbar_height(pop)
assert pop.x() == dock.x(), (pop.x(), dock.x())
assert pop.y() + pop.height() == screen.bottom() - tbh
assert pop._bg.upper() == expect_bg, (pop._bg, expect_bg)
cfg.set('hover_bg', '#222222')
pop.apply_style()
bg = QColor(pop._bg).lightness()
fg = QColor(pop._fg).lightness()
assert bg < 60 and fg > 200, (bg, fg)
cfg.set('hover_bg', 'auto')
pop.apply_style()
assert pop._bg.upper() == expect_bg
log.append('5) 悬停浮窗默认跟随 Windows 菜单背景色 %s，深色背景文字自动反转' % expect_bg)

pop.show()
pop.move(100, 100)
pop.eventFilter(pop, QMouseEvent(QEvent.MouseButtonPress, QPoint(10, 10), QPoint(110, 110),
                                 Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
assert pop._drag_start is not None and pop.mouseGrabber() is pop
pop.eventFilter(pop, QMouseEvent(QEvent.MouseMove, QPoint(90, 60), QPoint(190, 160),
                                 Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
moved = pop.pos()
pop.place(dock)
assert pop.pos() == moved, ('拖动期间被重置', pop.pos(), moved)
pop.eventFilter(pop, QMouseEvent(QEvent.MouseButtonRelease, QPoint(90, 60), QPoint(190, 160),
                                 Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
assert pop.mouseGrabber() is None or pop.mouseGrabber() is not pop
assert cfg.get('hover_pos_ratio_x') is not None
cfg.set('hover_pos_ratio_x', None)
cfg.set('hover_pos_ratio_y', None)
pop3 = hp.HoverQuotePopup(cfg)
pop3.place(dock)
assert pop3.x() == dock.x() and pop3.y() + pop3.height() == screen.bottom() - tbh
log.append('6) 悬停浮窗拖拽鼠标抓取 + 定时刷新防重置 + 恢复默认位置通过')

dlg.tabs.setCurrentIndex(6)
dlg.resize(900, 760)
a.processEvents()
assert any('恢复浮窗默认' in b.text() for b in dlg.findChildren(QPushButton))

# ---------- 3. 截图工具栏默认折叠项（椭圆 / 保存 / 取消）+ 5 预设色可编辑 + 文字按钮 + 任意处右键取色 ----------
# 工具栏勾选框默认：椭圆 / 保存 / 取消勾选（收进 » 折叠面板），其余不勾选
fold_checks = getattr(dlg, 'fold_checks', {})
assert len(fold_checks) == len(cap.BUTTON_IDS)
_checked3 = {k for k, v in fold_checks.items() if v.isChecked()}
assert _checked3 == {'ellipse', 'save', 'cancel'}, _checked3
# 标注样式预设颜色：红 黄 蓝 黑 白，可输入颜色代码替换
cap_idx = next(i for i in range(dlg.tabs.count()) if '截图' in dlg.tabs.tabText(i))
dlg.tabs.setCurrentIndex(cap_idx)
a.processEvents()
assert dlg.ed_ann_colors.text().upper() == ', '.join(fixes.PRESET_ANNOTATION_COLORS)
dlg.ed_ann_colors.setText('#FF0000, #FFD400, #2E7BFF, #000000, #FFFFFF')
dlg._set_annotation_colors()
assert cfg.get('annotation_colors') == fixes.PRESET_ANNOTATION_COLORS
dlg.ed_ann_colors.setText('#FF1122, #00CC00, #0000FF, #000000, #FFFFFF; #123456')
dlg._set_annotation_colors()
assert cfg.get('annotation_colors') == ['#FF1122', '#00CC00', '#0000FF', '#000000', '#FFFFFF']
dlg.ed_ann_colors.setText(', '.join(fixes.PRESET_ANNOTATION_COLORS))
dlg._set_annotation_colors()
cfg.set('annotation_color', '#FF0000')
log.append('7) 截图工具栏默认「椭圆 / 保存 / 取消」收进折叠面板；标注样式 5 个预设色（红黄蓝黑白）支持颜色代码替换')

im = Image.new('RGB', (1280, 720), '#123456')
d = ImageDraw.Draw(im)
d.rectangle([100, 100, 300, 300], fill='#AB12CD')
d.rectangle([400, 100, 600, 300], fill='#00FF88')
ig.grab = lambda all_screens=True: im
ov = cap.CaptureOverlay(cfg, QRect(0, 0, 1280, 720))
ov.selection = QRect(60, 60, 600, 300)
ov.tool = 'rect'
ov._place_toolbar()
ov.show()
a.processEvents()
swatches = [b for b in ov.style_bar.findChildren(QToolButton) if b.objectName() == 'colorSwatch']
assert len(swatches) == 5, len(swatches)
# 马赛克右侧紧邻「文字」按钮
btn_ids = list(cap.BUTTON_IDS)
assert btn_ids[btn_ids.index('mosaic') + 1] == 'text'
assert 'text' in ov.tool_buttons and ov.tool_buttons['text'].text() == '文字'
assert ov.tool_buttons['text'].isCheckable()
log.append('8) 截图工具栏马赛克右侧新增「文字」按钮，沿用当前标注颜色与粗细')

# 任意处右键固定取色：通过应用级右键事件过滤触发
QCursor.setPos(ov.mapToGlobal(QPoint(200, 200)))
ov._update_live_color()
assert ov._live_color.upper() == '#AB12CD'
ev = QMouseEvent(QEvent.MouseButtonPress, QPoint(200, 200),
                 ov.mapToGlobal(QPoint(200, 200)),
                 Qt.RightButton, Qt.RightButton, Qt.NoModifier)
assert ov._right_click_filter.eventFilter(ov, ev) is True
assert ov._locked_color.upper() == '#AB12CD'
assert ov.lb_picked_code.text() == '#AB12CD'
assert 'color:#FFFFFF' in ov.lb_picked_code.styleSheet()
QCursor.setPos(ov.mapToGlobal(QPoint(500, 200)))
ov._update_live_color()
assert ov._locked_color.upper() == '#AB12CD' and ov.lb_picked_code.text() == '#AB12CD'
ov._apply_locked_color()
assert str(cfg.get('annotation_color', '')).lower() == '#ab12cd'
# 再在截图区域其他任意处右键，重新固定到新位置颜色
ev2 = QMouseEvent(QEvent.MouseButtonPress, QPoint(500, 200),
                  ov.mapToGlobal(QPoint(500, 200)),
                  Qt.RightButton, Qt.RightButton, Qt.NoModifier)
assert ov._right_click_filter.eventFilter(ov, ev2) is True
assert ov._locked_color.upper() == '#00FF88' and ov.lb_picked_code.text() == '#00FF88'
# 自定义颜色对话框必须置顶，不被截图遮罩压在底层
captured = []
orig_qcolor_exec = QColorDialog.exec

def _check_color_exec(self, *args, **kwargs):
    captured.append(bool(self.windowFlags() & Qt.WindowStaysOnTopHint))
    return QColorDialog.Rejected

QColorDialog.exec = _check_color_exec
try:
    ov._pick_color()
finally:
    QColorDialog.exec = orig_qcolor_exec
assert captured == [True], captured
log.append('9) 截图任意处右键固定取色并显示白色色值；自定义颜色对话框置顶可见')
assert ov.bar.x() >= 0 and ov.bar.y() >= 0 and ov.bar.x() + ov.bar.width() <= 1280
ov.close()

# ---------- 3b. 左下角右键菜单不再因 addMenu 返回值而崩溃 ----------
# 用纯 Python Mock 替换 QMenu：PySide6 对「类创建后追加的 exec 属性」在
# 动态子类实例上不生效，直接以 Mock 记录菜单构建过程（生产代码不依赖 exec 补丁）。
import app.taskbar_dock as dock_mod
_qmenu_backup3b = dock_mod.QMenu
menu_titles = []

class _MockMenu3b:
    def __init__(self, *args, **kwargs):
        self._title = args[0] if args and isinstance(args[0], str) else ''
    def title(self):
        return self._title
    def setStyleSheet(self, *args, **kwargs):
        pass
    def addAction(self, x, *args, **kwargs):
        menu_titles.append(getattr(x, 'text', lambda: '')())
        return x
    def addMenu(self, m, *args, **kwargs):
        menu_titles.append(m.title() if hasattr(m, 'title') else '')
        return m
    def exec(self, *args, **kwargs):
        return 0

dock_mod.QMenu = _MockMenu3b
try:
    fake = QWidget()
    fake.cfg = cfg
    fake._menu_open = False
    fake._hide_hover = lambda: None
    fake._pick_bg = lambda *a: None
    fake._pick_menu_bg = lambda *a: None
    class _Sig:
        def emit(self, *args, **kwargs):
            pass
    fake.requestSettings = _Sig()
    fake.requestExit = _Sig()
    dock_mod.TaskbarDock._show_menu(fake, QPoint(0, 0))
finally:
    dock_mod.QMenu = _qmenu_backup3b
assert fake._menu_open is False
assert '显示设置' in menu_titles
assert '关闭窗口' not in menu_titles and '退出' not in menu_titles
log.append('10) 左下角右键菜单构造成功（兼容 QMenu.addMenu 返回 QAction），_menu_open 正常复位；'
           '「关闭窗口 / 退出」已从右键菜单移除')

# ---------- 4. 关于页 ----------
dlg.tabs.setCurrentIndex(7)
dlg.resize(900, 760)
a.processEvents()
assert dlg.ed_update_url.text() == str(cfg.get('update_url', ''))
assert hasattr(dlg, 'cb_auto_update') and hasattr(dlg, 'lb_update_status')
labels = [lb.text() for lb in dlg.findChildren(QLabel)]
assert not any('移植自' in t for t in labels)
assert any('功能说明' in t for t in labels)
log.append('11) 关于页检查更新置顶 + 分隔线 + 功能说明')

# ---------- 5. 全窗口抗压缩 / 字体变化 / 缩放一致性 ----------
for font_delta in (0, 2):
    if font_delta:
        f = QFont(a.font())
        f.setPointSize(f.pointSize() + font_delta)
        a.setFont(f)
        a.processEvents()
    for idx in range(dlg.tabs.count()):
        dlg.tabs.setCurrentIndex(idx)
        for w, h in ((800, 600), (1100, 760), (680, 520)):
            dlg.resize(w, h)
            a.processEvents()
            bad = []
            for lb in dlg.findChildren(QLabel):
                if lb.isVisible() and lb.height() + 2 < fixes._true_size_hint_height(lb):
                    bad.append((lb.text()[:20], lb.height(), fixes._true_size_hint_height(lb)))
            assert not bad, ('CLIPPED', font_delta, idx, (w, h), bad[:3])
            # 表单标题与输入框不折叠覆盖，输入框随窗口宽度伸展
            for lay in dlg.findChildren(QFormLayout):
                if not lay.parentWidget() or not lay.parentWidget().isVisible():
                    continue
                for r in range(lay.rowCount()):
                    li = lay.itemAt(r, QFormLayout.LabelRole)
                    fi = lay.itemAt(r, QFormLayout.FieldRole)
                    if li and fi and li.widget() and fi.widget():
                        lw, fw = li.widget(), fi.widget()
                        if isinstance(lw, QLabel) and isinstance(fw, (QLineEdit, QComboBox, QSpinBox)):
                            lr, fr = lw.geometry(), fw.geometry()
                            assert not (lr.right() > fr.left() and lr.left() < fr.right()
                                        and lr.bottom() > fr.top() and lr.top() < fr.bottom()), (
                                'FORM_OVERLAP', font_delta, idx, (w, h), lw.text()[:20])
                            assert not lw.wordWrap(), ('LABEL_FOLDED', lw.text()[:20])
    if font_delta:
        f = QFont(a.font())
        f.setPointSize(f.pointSize() - font_delta)
        a.setFont(f)
        a.processEvents()
log.append('12) 全部 8 个设置页在 680/800/1100 宽度与 +2pt 字体下无文字裁切、表单标题与输入框不折叠覆盖')

# ---------- 6. 150% DPI 框选底图零漂移 ----------
QCursor.setPos(0, 0)
im2 = Image.new('RGB', (1920, 1080), '#204060')
d2 = ImageDraw.Draw(im2)
for x in range(0, 1920, 3):
    d2.line([(x, 0), (x, 1080)], fill=(x % 255, 80, 160))
for y in range(0, 1080, 5):
    d2.line([(0, y), (1920, y)], fill=(60, y % 255, 200))
ig.grab = lambda all_screens=True: im2
cfg2 = cfg_mod.Config()
ov2 = cap.CaptureOverlay(cfg2, QRect(0, 0, 1280, 720))
ov2.dim = QColor(0, 0, 0, 0)
ov2.show()
a.processEvents()
ov2.selection = QRect()
ov2.update()
a.processEvents()
img0 = ov2.grab().toImage()
for x, y, w, h in ((100, 100, 300, 200), (101, 101, 297, 198), (137, 143, 211, 157)):
    ov2.selection = QRect(x, y, w, h)
    ov2.update()
    a.processEvents()
    img1 = ov2.grab().toImage()
    diff = sum(1 for dy in range(y + 8, y + h - 8)
               for dx in range(x + 8, x + w - 8)
               if img0.pixelColor(dx, dy) != img1.pixelColor(dx, dy))
    assert diff == 0, ('DRIFT', (x, y, w, h), diff)
log.append('13) 150% DPI 框选底图零漂移（3 组选区差异均 0 像素）')
ov2.close()

# ---------- 7. 微信式画布内文字标注，随截图一起复制 ----------
ig.grab = lambda all_screens=True: im
cfg3 = cfg_mod.Config()
ov3 = cap.CaptureOverlay(cfg3, QRect(0, 0, 1280, 720))
ov3.selection = QRect(60, 60, 600, 300)
ov3.tool = 'text'
ov3._set_annotation_color('#AB12CD')
ov3._place_toolbar()
ov3.show()
a.processEvents()
press = QMouseEvent(QEvent.MouseButtonPress, QPoint(200, 200),
                    ov3.mapToGlobal(QPoint(200, 200)),
                    Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
ov3.mousePressEvent(press)
ed = ov3._text_editor
assert ed is not None, 'inline text editor not created'
assert ov3._mode == 'idle'
ed.setPlainText('微信文字测试')
ed.commit()
a.processEvents()
assert ov3._text_editor is None
assert len(ov3.items) == 1 and ov3.items[0]['type'] == 'text'
assert ov3.items[0]['text'] == '微信文字测试'
assert ov3.items[0]['color'].lower() == '#ab12cd'
# 标注层与导出结果都包含文字像素
pix = ov3.result_pixmap()
assert not pix.isNull()
out_img = pix.toImage()
r = ov3.selection
sx, sy = 200 - r.x(), 200 - r.y()
found = any(out_img.pixelColor(sx + dx, sy + dy).red() > 120
            and out_img.pixelColor(sx + dx, sy + dy).green() < 80
            for dx in range(0, 110) for dy in range(0, 30))
assert found, 'text pixels missing from copied screenshot'
# 回车提交、Esc 取消不关闭截图
ov3.mousePressEvent(press)
ed = ov3._text_editor
ed.setPlainText('回车提交')
key = QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier)
ed.keyPressEvent(key)
assert len(ov3.items) == 2 and ov3.items[1]['text'] == '回车提交'
ov3.mousePressEvent(press)
ed = ov3._text_editor
ed.setPlainText('不应保留')
esc = QKeyEvent(QEvent.KeyPress, Qt.Key_Escape, Qt.NoModifier)
ed.keyPressEvent(esc)
assert len(ov3.items) == 2 and ov3.isVisible()
log.append('14) 文字按钮改为微信式画布内输入，回车/失焦提交，文字留存于标注层与复制截图')
ov3.close()

# ---------- 8. 已固定取色按钮左键应用颜色到矩形/椭圆/文字 ----------
ig.grab = lambda all_screens=True: im
cfg4 = cfg_mod.Config()
ov4 = cap.CaptureOverlay(cfg4, QRect(0, 0, 1280, 720))
ov4.selection = QRect(60, 60, 600, 300)
ov4._place_toolbar()
ov4.show()
a.processEvents()
ov4._lock_live_color(global_pos=ov4.mapToGlobal(QPoint(200, 200)))
assert ov4._locked_color.upper() == '#AB12CD'
ov4.tool = 'move'
QCursor.setPos(ov4.mapToGlobal(QPoint(10, 10)))
ov4.color_picker.click()
a.processEvents()
assert ov4.color.name().lower() == '#ab12cd'
assert ov4.tool == 'rect'
for t in ('rect', 'ellipse'):
    ov4.tool = t
    item = ov4._new_item(QPoint(150, 150))
    assert item and item['color'].lower() == '#ab12cd', (t, item)
ov4.tool = 'text'
ov4.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPoint(240, 180),
                                ov4.mapToGlobal(QPoint(240, 180)),
                                Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
assert ov4._text_editor is not None
ov4._text_editor.setPlainText('取色文字')
ov4._text_editor.commit()
assert ov4.items[-1]['color'].lower() == '#ab12cd'
log.append('15) 左键单击「已固定」按钮应用取色颜色，矩形/椭圆/文字标注均使用该颜色')
ov4.close()

# ---------- 9. 刷新间隔输入框禁用滚轮调节 ----------
import app.manager_page as mp
page = mp.SymbolManagerPage(cfg, None)
page.show()
a.processEvents()
before = page.spin.value()
wh = QWheelEvent(QPointF(10, 10), page.spin.mapToGlobal(QPoint(10, 10)),
                 QPoint(0, 0), QPoint(0, -120), Qt.NoButton, Qt.NoModifier,
                 Qt.NoScrollPhase, False)
page.spin.wheelEvent(wh)
assert page.spin.value() == before, ('wheel changed value', before, page.spin.value())
page.spin.setValue(9)
assert page.spin.value() == 9
page.spin.stepUp()
assert page.spin.value() == 10
log.append('16) 刷新间隔输入框禁用鼠标滚轮调值，点击/输入仍可正常调整')
page.close()

# ---------- 10. 马赛克在 100% / 150% DPI 均生效 ----------
import math
for dpr, tile in ((1.0, 6), (1.5, 9)):
    w, h = round(1280 * dpr), round(720 * dpr)
    mos = Image.new('RGB', (w, h), '#123456')
    md = ImageDraw.Draw(mos)
    for x in range(0, w, tile):
        md.rectangle([x, round(100 * dpr), x + tile // 2, round(300 * dpr)],
                     fill=(x % 255, 200, 80))
    ig.grab = lambda all_screens=True: mos
    cfg5 = cfg_mod.Config()
    fixes.LAST_GRAB_DPR = dpr
    ov5 = cap.CaptureOverlay(cfg5, QRect(0, 0, 1280, 720))
    assert ov5.mosaic_src.devicePixelRatio() == 1.0
    assert ov5.annotation.devicePixelRatio() == 1.0
    ov5.selection = QRect(60, 60, 600, 300)
    ov5.tool = 'mosaic'
    ov5._place_toolbar()
    ov5.show()
    a.processEvents()

    def _press(pt):
        ov5.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(pt),
                                        ov5.mapToGlobal(pt),
                                        Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))

    def _move(pt):
        ov5.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(pt), QPointF(),
                                       Qt.NoButton, Qt.LeftButton, Qt.NoModifier))

    def _rel(pt):
        ov5.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(pt),
                                          ov5.mapToGlobal(pt),
                                          Qt.LeftButton, Qt.NoButton, Qt.NoModifier))

    _press(QPoint(200, 200))
    _move(QPoint(260, 200))
    _move(QPoint(260, 240))
    _rel(QPoint(260, 240))
    a.processEvents()
    assert len(ov5.items) == 1 and ov5.items[0]['type'] == 'mosaic'
    base_img = ov5.base.toImage()
    out_img5 = ov5.result_pixmap().toImage()
    r = ov5.selection
    diff = sum(
        1 for y in range(round(190 * dpr), round(250 * dpr), 2)
        for x in range(round(190 * dpr), round(270 * dpr), 2)
        if out_img5.pixelColor(x - round(r.x() * dpr),
                               y - round(r.y() * dpr)) != base_img.pixelColor(x, y))
    assert diff > 100, ('MOSAIC_FAIL', dpr, diff)
    ov5.close()
log.append('17) 马赛克在 100% / 150% DPI 下正常模糊并随截图复制（高分屏 dpr 归一化修复）')

# ---------- 11. 箭头尖端落在拖拽终点并朝外 ----------
ig.grab = lambda all_screens=True: im
fixes.LAST_GRAB_DPR = 1.0
ov6 = cap.CaptureOverlay(cfg_mod.Config(), QRect(0, 0, 1280, 720))
ov6.selection = QRect(0, 0, 1280, 720)
ov6.tool = 'arrow'
ov6._set_annotation_color('#FF0000')
ov6.show()
a.processEvents()

for a0, b0 in ((QPoint(100, 100), QPoint(300, 100)),
               (QPoint(300, 300), QPoint(120, 400)),
               (QPoint(200, 400), QPoint(400, 200)),
               (QPoint(400, 120), QPoint(260, 320))):
    ov6.items.clear()
    ov6._render_annotations()
    ov6.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(a0),
                                    ov6.mapToGlobal(a0),
                                    Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
    ov6.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(b0), QPointF(),
                                   Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    ov6.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(b0),
                                      ov6.mapToGlobal(b0),
                                      Qt.LeftButton, Qt.NoButton, Qt.NoModifier))
    a.processEvents()
    ang = math.atan2(b0.y() - a0.y(), b0.x() - a0.x())

    def _colored(x, y):
        c = ov6.annotation.pixelColor(round(x), round(y))
        return c.alpha() > 0 and c.red() > 200 and c.green() < 80

    assert _colored(b0.x(), b0.y()), ('ARROW_TIP_MISSING', a0, b0)
    assert not _colored(b0.x() + 12 * math.cos(ang),
                        b0.y() + 12 * math.sin(ang)), ('ARROW_OUTWARD_FAIL', a0, b0)
    assert _colored(b0.x() - 8 * math.cos(ang),
                    b0.y() - 8 * math.sin(ang)), ('ARROW_WING_FAIL', a0, b0)
log.append('18) 箭头尖端落在拖拽终点且朝外（4 个方向逐一验证）')
ov6.close()

# ---------- 12. 跨系统缩放 / 字体变化的抗压缩复检 ----------
for font_delta in (0, 3):
    if font_delta:
        f = QFont(a.font())
        f.setPointSize(f.pointSize() + font_delta)
        a.setFont(f)
        a.processEvents()
    for idx in range(dlg.tabs.count()):
        dlg.tabs.setCurrentIndex(idx)
        dlg.resize(760, 720)
        a.processEvents()
        for lb in dlg.findChildren(QLabel):
            if lb.isVisible() and lb.height() + 2 < fixes._true_size_hint_height(lb):
                raise AssertionError(('CLIPPED', font_delta, idx, lb.text()[:20]))
        for lay in dlg.findChildren(QFormLayout):
            if not lay.parentWidget() or not lay.parentWidget().isVisible():
                continue
            for row in range(lay.rowCount()):
                li = lay.itemAt(row, QFormLayout.LabelRole)
                fi = lay.itemAt(row, QFormLayout.FieldRole)
                if li and fi and li.widget() and fi.widget():
                    lw, fw = li.widget(), fi.widget()
                    if isinstance(lw, QLabel) and isinstance(fw, (QLineEdit, QComboBox, QSpinBox)):
                        lr, fr = lw.geometry(), fw.geometry()
                        assert not (lr.right() > fr.left() and lr.left() < fr.right()
                                    and lr.bottom() > fr.top() and lr.top() < fr.bottom()), \
                            ('FORM_OVERLAP', font_delta, idx, lw.text()[:20])
                        assert not lw.wordWrap(), ('LABEL_FOLDED', font_delta, lw.text()[:20])
    if font_delta:
        f = QFont(a.font())
        f.setPointSize(f.pointSize() - font_delta)
        a.setFont(f)
        a.processEvents()
log.append('19) 跨缩放/字体（默认与 +3pt）全窗口抗压缩、无裁切折叠覆盖复检通过')

# ---------- 13. 125% / 150% / 200% 缩放 + 大字体：工具栏与管理页不越界 ----------
f = QFont(a.font())
f.setPointSize(f.pointSize() + 3)
a.setFont(f)
a.processEvents()
for dpr in (1.0, 1.25, 1.5, 2.0):
    w, h = round(1280 * dpr), round(720 * dpr)
    im3 = Image.new('RGB', (w, h), '#123456')
    ig.grab = lambda all_screens=True: im3
    fixes.LAST_GRAB_DPR = dpr
    ov7 = cap.CaptureOverlay(cfg_mod.Config(), QRect(0, 0, 1280, 720))
    ov7.selection = QRect(60, 60, 600, 300)
    ov7.tool = 'rect'
    ov7._place_toolbar()
    ov7.show()
    a.processEvents()
    assert ov7.bar.x() >= 0 and ov7.bar.y() >= 0 \
        and ov7.bar.x() + ov7.bar.width() <= 1280
    assert ov7.style_bar.x() >= 0 \
        and ov7.style_bar.y() + ov7.style_bar.height() <= 720
    pix7 = ov7.result_pixmap()
    assert pix7.width() == round(600 * dpr) and pix7.height() == round(300 * dpr)
    ov7.close()
    page7 = mp.SymbolManagerPage(cfg_mod.Config(), None)
    page7.show()
    page7.resize(760, 720)
    a.processEvents()
    assert page7.spin.width() >= 96
    page7.close()
f = QFont(a.font())
f.setPointSize(f.pointSize() - 3)
a.setFont(f)
a.processEvents()
log.append('20) 100/125/150/200% 缩放 + 大字体：截图工具栏/样式条与管理页均不越界错位')

# ---------- 14. 贴图：窗口尺寸等于框选范围，物理像素 1:1、清晰度一致 ----------
import app.pinboard as pb
import app.main as main_mod
from types import SimpleNamespace

for dpr in (1.0, 1.25, 1.5, 2.0):
    vw, vh = round(1280 * dpr), round(720 * dpr)
    im8 = Image.new('RGB', (vw, vh))
    p8 = im8.load()
    for yy in range(0, vh, 7):
        for xx in range(0, vw, 7):
            c = ((xx * 5) % 256, (yy * 9) % 256, ((xx + yy) * 3) % 256)
            for dy in range(7):
                for dx in range(7):
                    if yy + dy < vh and xx + dx < vw:
                        p8[xx + dx, yy + dy] = c
    ig.grab = lambda all_screens=True: im8
    ov8 = cap.CaptureOverlay(cfg_mod.Config(), QRect(0, 0, 1280, 720))
    ov8.selection = QRect(60, 60, 600, 300)
    ov8.show()
    a.processEvents()
    pix8 = ov8.result_pixmap()
    ov8.close()
    assert pix8.width() == round(600 * dpr) and pix8.height() == round(300 * dpr)
    assert abs(pix8.devicePixelRatio() - dpr) < 1e-6
    assert abs(pix8.width() / pix8.devicePixelRatio() - 600) < 1e-6

    mgr8 = pb.PinManager(cfg_mod.Config())
    fixes.PIN_SCREEN_DPR_OVERRIDE = dpr
    win8 = mgr8.pin(pix8, QPoint(40, 40))
    a.processEvents()
    mt8, mb8, ml8, mr8 = win8.label._margins
    # 新默认：仅开启上边框虚化（8px），左右下无虚化带
    assert (mt8, mb8, ml8, mr8) == (8, 0, 0, 0), ('GLASS_DEFAULT_MARGINS', dpr,
                                                  win8.label._margins)
    # 窗口 = 图片本体 600x300 + 上方 8px 玻璃虚化边框
    assert (win8.width(), win8.height()) == (600 + ml8 + mr8, 300 + mt8 + mb8), \
        ('PIN_SIZE', dpr, win8.size())
    assert (win8.x() + ml8, win8.y() + mt8) == (40, 40), ('PIN_IMG_POS', dpr)
    shown8 = win8.label._pin_pm
    assert abs(shown8.devicePixelRatio() - dpr) < 1e-6
    assert shown8.toImage() == pix8.toImage(), ('PIN_RESAMPLED', dpr)
    # 在与屏幕同 dpr 的表面上渲染整窗，图片本体区域逐像素核对无插值损失
    surf = QPixmap(round((600 + ml8 + mr8) * dpr), round((300 + mt8 + mb8) * dpr))
    surf.setDevicePixelRatio(dpr)
    surf.fill(0)
    win8.label.render(surf)
    out8, src8 = surf.toImage(), pix8.toImage()
    bad8 = [(x, y) for y in range(0, src8.height(), 5)
            for x in range(0, src8.width(), 5)
            if out8.pixelColor(x + round(ml8 * dpr), y + round(mt8 * dpr))
            != src8.pixelColor(x, y)]
    assert not bad8, ('PIN_PIXEL_DIFF', dpr, bad8[:3])
    # 玻璃虚化边框：不透明、且沿边有虚化过渡（不是单色硬边）
    edge8 = [out8.pixelColor(x, round(2 * dpr)).rgb()
             for x in range(round(ml8 * dpr) + 2, round((ml8 + 400) * dpr), 13)]
    assert len(set(edge8)) > 3, ('GLASS_NOT_BLURRED', dpr, len(set(edge8)))
    assert out8.pixelColor(round(2 * dpr), round(2 * dpr)).alpha() > 200, \
        ('GLASS_NOT_OPAQUE', dpr)
    # 滚轮缩放后「实际大小」可回到无重采样状态
    win8.scale = 1.25
    win8._refresh()
    a.processEvents()
    assert (win8.label._img_size.width(), win8.label._img_size.height()) == (750, 375)
    assert (win8.width(), win8.height()) == (750 + ml8 + mr8, 375 + mt8 + mb8)
    assert abs(win8.label._pin_pm.width() - round(750 * dpr)) <= 2
    win8.scale = 1.0
    win8._refresh()
    a.processEvents()
    assert (win8.label._img_size.width(), win8.label._img_size.height()) == (600, 300)
    assert win8.label._pin_pm.toImage() == pix8.toImage()
    win8.close()
fixes.PIN_SCREEN_DPR_OVERRIDE = None

# ALT+S 剪贴板贴图路径：剪贴板保留 dpr 与丢失 dpr 两种情况
_dpr = 1.5
ig.grab = lambda all_screens=True: Image.new('RGB', (1920, 1080), '#334455')
ov9 = cap.CaptureOverlay(cfg_mod.Config(), QRect(0, 0, 1280, 720))
ov9.selection = QRect(60, 60, 600, 300)
ov9.show()
a.processEvents()
pix9 = ov9.result_pixmap()
ov9.close()
cb9 = QGuiApplication.clipboard()
for tag, pm9 in (
        ('clip-dpr', pix9),
        ('clip-no-dpr', QPixmap.fromImage(QImage(pix9.toImage().copy())))):
    cb9.setPixmap(pm9)
    a.processEvents()
    fixes.PIN_SCREEN_DPR_OVERRIDE = 1.5
    fake9 = SimpleNamespace(pins=pb.PinManager(cfg_mod.Config()),
                            _balloon=lambda *args: None)
    main_mod.Controller.pin_clipboard(fake9)
    a.processEvents()
    w9 = fake9.pins.windows[-1]
    mt9, mb9, ml9, mr9 = w9.label._margins
    assert (w9.label._img_size.width(), w9.label._img_size.height()) == (600, 300), \
        ('CLIP_PIN_SIZE', tag)
    assert (w9.width(), w9.height()) == (600 + ml9 + mr9, 300 + mt9 + mb9)
    assert w9.label._pin_pm.toImage() == pix9.toImage(), ('CLIP_PIN_BLUR', tag)
    w9.close()
fixes.PIN_SCREEN_DPR_OVERRIDE = None
log.append('21) 贴图图片本体尺寸等于框选范围 600x300 且物理像素 1:1 无重采样'
           '（100/125/150/200% DPI）；默认仅上边框 8px 玻璃虚化边框可开关且虚化过渡明显；'
           '缩放/实际大小与 ALT+S 剪贴板路径均正确')

# ---------- 15. 贴图默认出现在截图框选区左上角 ----------
ig.grab = lambda all_screens=True: Image.new('RGB', (1280, 720), '#225577')
ov10 = cap.CaptureOverlay(cfg_mod.Config(), QRect(0, 0, 1280, 720))
ov10.selection = QRect(140, 90, 600, 300)
ov10.show()
a.processEvents()
pix10 = ov10.result_pixmap()
ov10.close()
assert fixes.LAST_CAPTURE_POS == (140, 90), ('CAPTURE_POS', fixes.LAST_CAPTURE_POS)
mgr10 = pb.PinManager(cfg_mod.Config())
win10 = mgr10.pin(pix10)   # 不传 pos：应自动落在截图位置
a.processEvents()
mt10, mb10, ml10, mr10 = win10.label._margins
# 窗口原点因玻璃边框外移，图片本体左上角仍精确落在截图位置 (140,90)
assert (win10.x() + ml10, win10.y() + mt10) == (140, 90), ('PIN_POS', win10.pos())
# 截图工具栏「贴图」动作（Controller.on_capture_action('pin')）同样落在截图位置
ctrl10 = SimpleNamespace(cfg=cfg_mod.Config(), pins=pb.PinManager(cfg_mod.Config()))
main_mod.Controller.on_capture_action(ctrl10, 'pin', pix10)
a.processEvents()
win10b = ctrl10.pins.windows[-1]
assert (win10b.x() + ml10, win10b.y() + mt10) == (140, 90), \
    ('PIN_ACTION_POS', win10b.pos())
win10b.close()
win10.close()
log.append('22) 贴图图片本体默认定位到截图框选区左上角 (140,90)，'
           '截图工具栏贴图与 ALT+S 路径一致')

# ---------- 16. 纯文字转白底文字图片（自定义开关，默认关闭） ----------
cb10 = QGuiApplication.clipboard()
cb10.setText('这是一段复制的纯文字\n第二行文字 ABC 123')
a.processEvents()
fake10 = SimpleNamespace(cfg=cfg_mod.Config(),
                         pins=pb.PinManager(cfg_mod.Config()),
                         _balloon=lambda *args: None)
assert not fake10.cfg.get('text_to_image_pin', False), 'TEXT_TO_IMAGE_DEFAULT_ON'
main_mod.Controller.pin_clipboard(fake10)
a.processEvents()
assert not fake10.pins.windows, 'TEXT_TO_IMAGE_SHOULD_BE_OFF'
fake10.cfg.set('text_to_image_pin', True)
main_mod.Controller.pin_clipboard(fake10)
a.processEvents()
assert len(fake10.pins.windows) == 1
wt = fake10.pins.windows[-1]
mtt, mbt, mlt, mrt = wt.label._margins
assert (wt.x() + mlt, wt.y() + mtt) == (140, 90), ('TEXT_PIN_POS', wt.pos())
pmt = wt.label._pin_pm
assert abs(pmt.width() / pmt.devicePixelRatio()
           - wt.label._img_size.width()) < 1e-6
assert pmt.toImage().pixelColor(2, 2).red() > 240 and \
       pmt.toImage().pixelColor(2, 2).green() > 240 and \
       pmt.toImage().pixelColor(2, 2).blue() > 240, 'TEXT_BG_NOT_WHITE'
dark = sum(1 for y in range(0, pmt.height(), 3) for x in range(0, pmt.width(), 3)
           if pmt.toImage().pixelColor(x, y).red() < 100)
assert dark > 20, ('TEXT_NOT_RENDERED', dark)
wt.close()
# 设置页开关存在且能写配置
assert dlg.cb_text_to_image is not None and not dlg.cb_text_to_image.isChecked()
dlg.cb_text_to_image.setChecked(True)
a.processEvents()
assert dlg.cfg.get('text_to_image_pin', False)
dlg.cb_text_to_image.setChecked(False)
log.append('23) 纯文字转白底文字图片为可开关自定义功能（默认关闭），'
           '开启后 ALT+S 生成文字图片并贴在截图位置')

# ---------- 17. 超清 2K / 4K 截图与设置页档位 ----------
assert dlg.cb_capture_quality is not None
assert dlg.cb_capture_quality.count() == 3
ig.grab = lambda all_screens=True: Image.new('RGB', (1920, 1080), '#336699')
fixes.LAST_GRAB_DPR = 1.5
for q, target in (('native', 0), ('2k', 2560), ('4k', 3840)):
    ov11 = cap.CaptureOverlay(cfg_mod.Config(), QRect(0, 0, 1280, 720))
    ov11.cfg.set('capture_quality', q)
    ov11.selection = QRect(60, 60, 600, 300)
    ov11.show()
    a.processEvents()
    p11 = ov11.result_pixmap()
    ow0 = round(600 * 1.5)
    scale = (target / ow0) if target and ow0 < target else 1.0
    assert abs(p11.width() / p11.devicePixelRatio() - 600) < 1e-6, ('QUALITY_LOGICAL', q)
    assert abs(p11.width() - round(ow0 * scale)) <= 2, ('QUALITY_SIZE', q, p11.size())
    assert abs(p11.devicePixelRatio() - 1.5 * scale) < 1e-6, ('QUALITY_DPR', q)
    assert fixes.LAST_CAPTURE_PIX == (p11.width(), p11.height(),
                                      p11.devicePixelRatio())
    # 超清母版贴图：图片本体仍等于框选范围 600x300；100% 显示改用原生 1:1 像素，
    # 与底图原界面逐像素一致（不再因超清母版缩回屏幕分辨率而发虚）。
    fixes.PIN_SCREEN_DPR_OVERRIDE = 1.5
    m11 = pb.PinManager(cfg_mod.Config())
    w11 = m11.pin(p11)
    a.processEvents()
    mt11, mb11, ml11, mr11 = w11.label._margins
    assert (w11.label._img_size.width(), w11.label._img_size.height()) == (600, 300), \
        ('QUALITY_PIN_SIZE', q)
    assert (w11.width(), w11.height()) == (600 + ml11 + mr11, 300 + mt11 + mb11), \
        ('QUALITY_PIN_WINDOW', q, w11.size())
    shown11 = w11.label._pin_pm
    assert (shown11.width(), shown11.height()) == (900, 450), \
        ('QUALITY_PIN_SHOWN_SIZE', q, shown11.size())
    expect11 = p11 if q == 'native' else fixes.LAST_CAPTURE_NATIVE
    assert expect11 is not None and not expect11.isNull(), ('NO_NATIVE_MASTER', q)
    assert shown11.toImage() == expect11.toImage(), ('QUALITY_PIN_NOT_NATIVE', q)
    surf11 = QPixmap(round((600 + ml11 + mr11) * 1.5), round((300 + mt11 + mb11) * 1.5))
    surf11.setDevicePixelRatio(1.5)
    surf11.fill(0)
    w11.label.render(surf11)
    out11, exp11 = surf11.toImage(), expect11.toImage()
    bad11 = [(x, y) for y in range(0, exp11.height(), 7)
             for x in range(0, exp11.width(), 7)
             if out11.pixelColor(x + round(ml11 * 1.5), y + round(mt11 * 1.5))
             != exp11.pixelColor(x, y)]
    assert not bad11, ('QUALITY_PIN_BLUR', q, bad11[:3])
    # 放大到 200%：此时使用超清母版，显示尺寸符合预期
    w11.scale = 2.0
    w11._refresh()
    a.processEvents()
    assert (w11.label._img_size.width(), w11.label._img_size.height()) == (1200, 600), \
        ('QUALITY_ZOOM_SIZE', q)
    assert abs(w11.label._pin_pm.width() - 1800) <= 2, ('QUALITY_ZOOM_W', q)
    w11.close()
    # 剪贴板丢失 dpr 时按最近一次结果恢复，且同样按原生 1:1 显示
    if q == '2k':
        cb10.setPixmap(QPixmap.fromImage(QImage(p11.toImage().copy())))
        a.processEvents()
        f11 = SimpleNamespace(cfg=cfg_mod.Config(),
                              pins=pb.PinManager(cfg_mod.Config()),
                              _balloon=lambda *args: None)
        main_mod.Controller.pin_clipboard(f11)
        a.processEvents()
        wc = f11.pins.windows[-1]
        assert (wc.label._img_size.width(), wc.label._img_size.height()) == (600, 300)
        assert (wc.label._pin_pm.width(), wc.label._pin_pm.height()) == (900, 450)
        assert wc.label._pin_pm.toImage() == expect11.toImage(), 'CLIP_QUALITY_BLUR'
        wc.close()
    ov11.close()
fixes.PIN_SCREEN_DPR_OVERRIDE = None
dlg.cb_capture_quality.setCurrentIndex(dlg.cb_capture_quality.findData('4k'))
a.processEvents()
assert dlg.cfg.get('capture_quality') == '4k'
dlg.cb_capture_quality.setCurrentIndex(dlg.cb_capture_quality.findData('native'))
log.append('24) 截图清晰度原生/2K/4K 三档：Lanczos 重采样 + 锐化；超清母版贴图 100% 显示'
           '改用原生 1:1 像素直出，与底图原界面逐像素一致（4K 不再发虚），放大时使用超清母版；'
           '剪贴板路径同样清晰；设置页档位切换生效')

# ---------- 18. 贴图玻璃虚化边框：默认开启且默认仅上边框、四边可单独/多选、可关闭 ----------
assert cfg_mod.DEFAULTS.get('pin_glass_border') is True, 'GLASS_DEFAULT_OFF'
assert cfg_mod.DEFAULTS.get('pin_glass_sides') == ['top'], \
    cfg_mod.DEFAULTS.get('pin_glass_sides')
# 设置页「贴图窗口」中开关与四边复选框存在，默认仅勾选「上」且可写配置
assert dlg.cb_pin_glass is not None and dlg.cb_pin_glass.isChecked()
assert set(dlg.pin_glass_sides.keys()) == {'top', 'bottom', 'left', 'right'}
assert dlg.pin_glass_sides['top'].isChecked()
assert all(not dlg.pin_glass_sides[k].isChecked() for k in ('bottom', 'left', 'right'))
assert all(sb.isEnabled() for sb in dlg.pin_glass_sides.values())
# 旧版默认四边全开（无自定义标记）自动迁移为新默认仅上边框
dlg.cfg.data['pin_glass_sides'] = ['top', 'bottom', 'left', 'right']
dlg.cfg.data['pin_glass_sides_custom'] = False
assert dlg.cfg.get('pin_glass_sides') == ['top'], 'GLASS_LEGACY_MIGRATION'
assert fixes._glass_margins(dlg.cfg) == (8, 0, 0, 0)
dlg.cfg.data['pin_glass_sides_custom'] = True
# 只开启某一边 / 多选开启：虚化边宽与窗口尺寸随之变化，图片原点不变
im12 = Image.new('RGB', (1280, 720))
d12 = ImageDraw.Draw(im12)
for y12 in range(0, 720, 24):
    for x12 in range(0, 1280, 24):
        d12.rectangle(
            [x12, y12, x12 + 21, y12 + 21],
            fill=((x12 * 7 + y12 * 3) % 256, (x12 * 5) % 256,
                  (y12 * 11) % 256))
ig.grab = lambda all_screens=True: im12
ov12 = cap.CaptureOverlay(cfg_mod.Config(), QRect(0, 0, 1280, 720))
ov12.selection = QRect(140, 90, 600, 300)
ov12.show()
a.processEvents()
pix12 = ov12.result_pixmap()
ov12.close()
c12 = cfg_mod.Config()


def _glass_case(cfg12, sides, border, tag):
    cfg12.set('pin_glass_border', border)
    cfg12.set('pin_glass_sides', sides)
    w12 = pb.PinManager(cfg12).pin(pix12)
    a.processEvents()
    mt, mb, ml, mr = w12.label._margins
    want_mt = 8 if (border and 'top' in sides) else 0
    want_mb = 8 if (border and 'bottom' in sides) else 0
    want_ml = 8 if (border and 'left' in sides) else 0
    want_mr = 8 if (border and 'right' in sides) else 0
    assert (mt, mb, ml, mr) == (want_mt, want_mb, want_ml, want_mr), (tag, w12.label._margins)
    assert (w12.width(), w12.height()) == (600 + want_ml + want_mr,
                                           300 + want_mt + want_mb), (tag, w12.size())
    assert (w12.x() + want_ml, w12.y() + want_mt) == (140, 90), (tag, w12.pos())
    assert (w12.label._img_size.width(), w12.label._img_size.height()) == (600, 300)
    has_glass = bool(want_mt or want_mb or want_ml or want_mr)
    assert (not w12.label._glass_bg.isNull()) == has_glass, tag
    if has_glass:
        surf12 = QPixmap(w12.label.width(), w12.label.height())
        surf12.fill(0)
        w12.label.render(surf12)
        out12 = surf12.toImage()
        if tag == 'top-only':
            # 仅上边框：窗口高度 = 300 + 8，底部两角为直角且不透明
            assert (mt, mb, ml, mr) == (8, 0, 0, 0)
            assert w12.height() == 308
            assert out12.pixelColor(0, w12.label.height() - 1).alpha() > 200, \
                'GLASS_BOTTOM_CORNER_SQUARE'
            assert len({out12.pixelColor(x, 3).rgb() for x in range(20, 500, 17)}) > 3, \
                'GLASS_TOP_BLUR'
        if want_ml:
            col12 = [out12.pixelColor(2, y).rgb() for y in range(12, 280, 11)]
            assert len(set(col12)) > 3 and out12.pixelColor(2, 150).alpha() > 200, \
                ('GLASS_LEFT_BLUR', tag)
        if not has_glass:
            # 关闭后窗口即纯图片，与原始贴图像素完全一致
            assert out12.pixelColor(0, 40) == pix12.toImage().pixelColor(0, 40), \
                ('GLASS_OFF_DIFF', tag)
    w12.close()


_glass_case(c12, ['top'], True, 'top-only')
_glass_case(c12, ['top', 'bottom', 'left', 'right'], True, 'all')
_glass_case(c12, ['left'], True, 'left-only')
_glass_case(c12, ['top', 'right'], True, 'top-right')
_glass_case(c12, [], False, 'off')
# 设置页控件联动写配置：关闭总开关、只勾选「左」
dlg.cfg.set('pin_glass_border', True)
dlg.cfg.set('pin_glass_sides', ['top', 'bottom', 'left', 'right'])
dlg.cb_pin_glass.setChecked(False)
a.processEvents()
assert dlg.cfg.get('pin_glass_border') is False
assert all(not sb.isEnabled() for sb in dlg.pin_glass_sides.values())
dlg.cb_pin_glass.setChecked(True)
for k, sb in dlg.pin_glass_sides.items():
    sb.setChecked(k == 'left')
a.processEvents()
assert dlg.cfg.get('pin_glass_border') is True
assert dlg.cfg.get('pin_glass_sides') == ['left']
# 恢复为新默认仅上边框，避免影响后续
for k, sb in dlg.pin_glass_sides.items():
    sb.setChecked(k == 'top')
a.processEvents()
assert dlg.cfg.get('pin_glass_sides') == ['top']
log.append('25) 贴图玻璃虚化边框：默认开启且默认仅上边框虚化（旧版四边默认配置自动迁移），'
           '可单独/多选上/下/左/右或整体关闭；设置页复选框可写配置，虚化带明显且不改变图片本体尺寸与截图位置')
dlg.close()


# ---------- 26. 悬停浮窗：禁用后热键短暂停留自动消失；原生拖动结束保存比例 ----------
from PySide6.QtCore import QTimer, QEventLoop
import app.taskbar_dock as dock_mod

def _wait_ms(ms):
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()

d_cfg = cfg_mod.Config()
d_cfg.set('hover_hotkey_preview_sec', 1)
d_cfg.set('hover_enabled', False)
d_cfg.set('hover_pos_ratio_x', None)
d_cfg.set('hover_pos_ratio_y', None)
real_dock = dock_mod.TaskbarDock(d_cfg)
real_dock.show()
a.processEvents()
real_dock.toggle_hover()
a.processEvents()
assert real_dock.hover_popup.isVisible(), 'HOVER_OFF_HOTKEY_NO_SHOW'
assert real_dock._hover_hotkey_pinned is False, 'HOVER_OFF_HOTKEY_PINNED'
_wait_ms(450)
assert real_dock.hover_popup.isVisible(), 'HOVER_OFF_HOTKEY_TOO_EARLY'
_wait_ms(900)
assert not real_dock.hover_popup.isVisible(), 'HOVER_OFF_HOTKEY_NOT_HIDDEN'
# 再按一次热键仍能唤出，再按一次立即收起
real_dock.toggle_hover(); a.processEvents()
assert real_dock.hover_popup.isVisible()
real_dock.toggle_hover(); a.processEvents()
assert not real_dock.hover_popup.isVisible()
# 任务栏主体隐藏时，热键浮窗仍按独立定时器自动消失
real_dock.hide(); a.processEvents()
real_dock.toggle_hover(); a.processEvents()
assert real_dock.hover_popup.isVisible()
_wait_ms(1350)
assert not real_dock.hover_popup.isVisible(), 'HOVER_OFF_HIDDEN_DOCK_NOT_HIDDEN'
# 启用时热键仍为固定显示，不自动消失
d_cfg.set('hover_enabled', True)
real_dock.show(); a.processEvents()
real_dock.toggle_hover(); a.processEvents()
assert real_dock.hover_popup.isVisible() and real_dock._hover_hotkey_pinned
_wait_ms(1300)
assert real_dock.hover_popup.isVisible(), 'HOVER_ON_PINNED_HIDDEN'
real_dock.toggle_hover(); a.processEvents()
assert not real_dock.hover_popup.isVisible()

# 原生拖动结束路径：轮询到左键释放后归位并保存屏幕比例
popn = hp.HoverQuotePopup(d_cfg)
popn.show()
popn.move(120, 120)
a.processEvents()
_orig_down = fixes._mouse_left_button_down
fixes._mouse_left_button_down = lambda: False
popn._drag_start = QPoint(10, 10)
popn._drag_origin = popn.pos()
popn._drag_moved = False
popn._native_drag = True
popn.move(200, 180)
popn._poll_native_drag()
fixes._mouse_left_button_down = _orig_down
assert popn._native_drag is False and popn._drag_start is None
assert popn._drag_origin is None
assert d_cfg.get('hover_pos_ratio_x') is not None and d_cfg.get('hover_pos_ratio_y') is not None
# 拖动期间定时刷新不会把浮窗拉回原位
popn._native_drag = True
popn._drag_start = QPoint(10, 10)
before = popn.pos()
popn.place(real_dock)
real_dock._hover_tick()
assert popn.pos() == before
popn._native_drag = False
popn._drag_start = None
popn.hide()
real_dock.hide()
log.append('26) 悬停浮窗「启用」关闭后：快捷键仍能唤出浮窗并停留数秒（默认 4 秒）后自动消失，'
           '再次按快捷键可立即收起；启用时保持固定显示；拖动改由系统原生拖动（DWM 逐帧平滑），'
           '释放后按屏幕比例保存位置，拖动期间不被定时刷新拉回')

# ---------- 27. 截图标注与马赛克按顺序叠加：后用者覆盖在前者之上 ----------
im13 = Image.new('RGB', (1280, 720), '#123456')
d13 = ImageDraw.Draw(im13)
for y13 in range(0, 720, 24):
    for x13 in range(0, 1280, 24):
        d13.rectangle([x13, y13, x13 + 21, y13 + 21],
                      fill=((x13 * 7 + y13 * 3) % 256, (x13 * 5) % 256, (y13 * 11) % 256))
ig.grab = lambda all_screens=True: im13
fixes.LAST_GRAB_DPR = 1.0
cfg13 = cfg_mod.Config()
cfg13.set('capture_quality', 'native')


def _ov13_new():
    ov = cap.CaptureOverlay(cfg13, QRect(0, 0, 1280, 720))
    ov.selection = QRect(60, 60, 600, 300)
    ov.show()
    a.processEvents()
    return ov


def _draw13(ov, tool, pts, color=None, width=4):
    if color:
        ov._set_annotation_color(color)
    ov.tool = tool
    ov.pen_width = width
    q = [QPoint(*p) for p in pts]
    ov.mousePressEvent(QMouseEvent(QEvent.MouseButtonPress, QPointF(q[0]),
                                   ov.mapToGlobal(q[0]), Qt.LeftButton,
                                   Qt.LeftButton, Qt.NoModifier))
    for p in q[1:]:
        ov.mouseMoveEvent(QMouseEvent(QEvent.MouseMove, QPointF(p), QPointF(),
                                      Qt.NoButton, Qt.LeftButton, Qt.NoModifier))
    ov.mouseReleaseEvent(QMouseEvent(QEvent.MouseButtonRelease, QPointF(q[-1]),
                                     ov.mapToGlobal(q[-1]), Qt.LeftButton,
                                     Qt.NoButton, Qt.NoModifier))
    a.processEvents()


# 先红色矩形框 -> 再马赛克横穿矩形右边框 -> 最后蓝色画笔横穿马赛克
ov13 = _ov13_new()
_draw13(ov13, 'rect', [(150, 150), (400, 300)], '#FF0000')
_draw13(ov13, 'mosaic', [(100, 250), (250, 250), (450, 250)])
_draw13(ov13, 'pen', [(160, 200), (250, 200), (380, 200)], '#0066FF')
assert [it['type'] for it in ov13.items] == ['rect', 'mosaic', 'pen']
# 仅马赛克（无矩形）的对照：用于证明叠加结果并非「只对底图马赛克」
ov13_base = _ov13_new()
_draw13(ov13_base, 'mosaic', [(100, 250), (450, 250)])
base_m = ov13_base.annotation.pixelColor(400, 250)
assert base_m.alpha() > 200, ('MOSAIC_BASE_MISSING', base_m.name())
# 矩形右边框与马赛克交汇处：马赛克在顶层，作用在「底图 + 矩形」整体上（呈红色块状，
# 而不是纯红矩形盖回马赛克，也不是只剩底图马赛克）
c13 = ov13.annotation.pixelColor(400, 250)
assert c13.alpha() > 200, ('MOSAIC_ALPHA', c13.name())
assert c13.name() != base_m.name(), ('MOSAIC_ONLY_BASE', c13.name(), base_m.name())
assert c13.red() < 235 and c13.red() > base_m.red() + 40, (
    'MOSAIC_NOT_ON_RECT', c13.name(), base_m.name())
assert c13.blue() < 180, ('MOSAIC_COMPOSITE_LOOK', c13.name())
# 未被马赛克覆盖的矩形边仍是清晰红色
c13r = ov13.annotation.pixelColor(400, 170)
assert c13r.alpha() > 200 and c13r.red() > 230 and c13r.green() < 60, (
    'RECT_OUTSIDE_MOSAIC', c13r.name())
# 后画的画笔位于马赛克之上：横穿马赛克处仍为清晰蓝色
c13p = ov13.annotation.pixelColor(300, 200)
assert c13p.alpha() > 200 and c13p.blue() > 180 and c13p.red() < 80, (
    'MOSAIC_COVER_PEN', c13p.name())
# 同一行马赛克内、无矩形区域仍呈现底图马赛克块（马赛克本身生效）
c13m = ov13.annotation.pixelColor(300, 252)
assert c13m.alpha() > 200 and c13m.name() != ov13.base_img.pixelColor(300, 252).name(), (
    'MOSAIC_NOT_APPLIED', c13m.name())
# 导出结果与画布一致：马赛克块状叠加 + 画笔顶层
out13 = ov13.result_pixmap().toImage()
co13 = out13.pixelColor(400 - 60, 250 - 60)
assert co13.name() == c13.name() or (
    co13.alpha() > 200 and co13.red() < 235 and co13.red() > base_m.red() + 40), (
    'RESULT_MOSAIC_COMPOSITE', co13.name(), c13.name())
cop13 = out13.pixelColor(300 - 60, 200 - 60)
assert cop13.blue() > 180 and cop13.red() < 80, ('RESULT_PEN', cop13.name())
ov13.close()
ov13_base.close()

# 反序：先马赛克 -> 再矩形框，矩形在顶层保持清晰红色
ov13b = _ov13_new()
_draw13(ov13b, 'mosaic', [(100, 250), (450, 250)])
_draw13(ov13b, 'rect', [(150, 150), (400, 300)], '#FF0000')
assert [it['type'] for it in ov13b.items] == ['mosaic', 'rect']
c13b = ov13b.annotation.pixelColor(400, 250)
assert c13b.alpha() > 200 and c13b.red() > 230 and c13b.green() < 60, (
    'RECT_NOT_ABOVE_MOSAIC', c13b.name())
# 矩形内部未被边线覆盖处仍是马赛克
c13b_in = ov13b.annotation.pixelColor(300, 250)
src13 = '#%02X%02X%02X' % im13.getpixel((300, 250))
assert c13b_in.alpha() > 200 and c13b_in.name() != src13, (
    'MOSAIC_LOST_AFTER_RECT', c13b_in.name(), src13)
ov13b.close()
log.append('27) 截图标注与马赛克按使用顺序叠加：马赛克覆盖并像素化其下方已合成的底图+标注'
           '（先框选再马赛克，框选仍以块状保留其中），后画的矩形/画笔等位于最上层；'
           '先马赛克后框选及导出结果均一致')

# ---------- 28. 任务栏显示位置：比例定位跨电脑一致 + 左侧顶格对齐按钮 ----------
class _FakeScreen28:
    def __init__(self, w, h=1080):
        self._g = QRect(0, 0, w, h)
    def geometry(self):
        return self._g


class _FakeDock28:
    def __init__(self, cfg28, w=67, h=40, sw=1920):
        self.cfg = cfg28
        self._w, self._h, self._sw = w, h, sw
        self._pos = QPoint(-999, -999)
    def width(self):
        return self._w
    def height(self):
        return self._h
    def pos(self):
        return self._pos
    def move(self, x, y):
        self._pos = QPoint(x, y)
    def screen(self):
        return _FakeScreen28(self._sw)
    def _ensure_topmost(self):
        pass


cfg28 = cfg_mod.Config()
dlg28 = sd.SettingsDialog(cfg28, None, None, None)
# 左侧行：SpinBox -> 「恢复默认」-> 「顶格对齐」；右侧行：SpinBox -> 「恢复默认」
assert cfg_mod.DEFAULTS.get('taskbar_offset_x') == 96
assert cfg_mod.DEFAULTS.get('taskbar_offset_right') == 220
sp28 = dlg28.sp_left_offset
row28 = sp28.parentWidget().layout()
assert dlg28.btn_left_reset.text() == '恢复默认'
assert dlg28.btn_right_reset.text() == '恢复默认'
assert dlg28.btn_left_flush is not None and dlg28.btn_left_flush.text() == '顶格对齐'
assert row28.indexOf(dlg28.btn_left_reset) == row28.indexOf(sp28) + 1, 'LEFT_RESET_BTN_POS'
assert row28.indexOf(dlg28.btn_left_flush) == row28.indexOf(dlg28.btn_left_reset) + 1, (
    'FLUSH_AFTER_RESET')
row28r = dlg28.sp_side_offset.parentWidget().layout()
assert row28r.indexOf(dlg28.btn_right_reset) == row28r.indexOf(dlg28.sp_side_offset) + 1, (
    'RIGHT_RESET_BTN_POS')
# 最小窗口与 +2pt 字体下，两行控件均在行内且互不重叠
f28 = QFont(a.font())
f28.setPointSize(f28.pointSize() + 2)
a.setFont(f28)
dlg28.resize(700, 560)
dlg28.show()
a.processEvents()
for _row in (dlg28.sp_left_offset.parentWidget(), dlg28.sp_side_offset.parentWidget()):
    items28 = [w for w in _row.findChildren(QWidget) if w.parentWidget() is _row and w.isVisible()]
    for w in items28:
        g = w.geometry()
        assert g.left() >= 0 and g.right() <= _row.width(), ('OFFSET_ROW_OVERFLOW', g, _row.width())
    for i in range(len(items28)):
        for j in range(i + 1, len(items28)):
            g1, g2 = items28[i].geometry(), items28[j].geometry()
            assert not (g1.left() < g2.right() and g2.left() < g1.right()
                        and g1.top() < g2.bottom() and g2.top() < g1.bottom()), (
                'OFFSET_ROW_OVERLAP', items28[i].text() if hasattr(items28[i], 'text') else '',
                items28[j].text() if hasattr(items28[j], 'text') else '')
f28.setPointSize(f28.pointSize() - 2)
a.setFont(f28)
a.processEvents()
# 恢复默认：左 96 / 右 220，并同步写回屏幕宽度比例
w_real = a.primaryScreen().geometry().width()
dlg28.sp_left_offset.setValue(33)
dlg28.sp_side_offset.setValue(44)
a.processEvents()
dlg28.btn_left_reset.click(); a.processEvents()
assert cfg28.get('taskbar_offset_x') == 96 and dlg28.sp_left_offset.value() == 96
assert abs(cfg28.get('taskbar_offset_x_ratio') - 96.0 / w_real) < 1e-5
dlg28.btn_right_reset.click(); a.processEvents()
assert cfg28.get('taskbar_offset_right') == 220 and dlg28.sp_side_offset.value() == 220
assert abs(cfg28.get('taskbar_offset_right_ratio') - 220.0 / w_real) < 1e-5
cfg28.set('taskbar_offset_x', 96)
cfg28.set('taskbar_offset_right', 220)
# 在当前屏（离屏 800 逻辑宽）设置 96 / 220：保存为屏幕宽度比例
cfg28.set('taskbar_offset_x', 96)
cfg28.set('taskbar_offset_right', 220)
rx28 = cfg28.get('taskbar_offset_x_ratio')
rr28 = cfg28.get('taskbar_offset_right_ratio')
assert abs(rx28 - 96.0 / w_real) < 1e-5 and abs(rr28 - 220.0 / w_real) < 1e-5, (rx28, rr28)
reanchor28 = dock_mod.TaskbarDock.reanchor
# 不同分辨率/系统缩放（逻辑宽度不同）下，左右距边缘均按比例缩放
for side28, ratio28, key28 in (('left', rx28, 'taskbar_offset_x'),
                               ('right', rr28, 'taskbar_offset_right')):
    cfg28.set('taskbar_side', side28)
    for w28 in (1920, 1707, 1280, 2560, 3840):
        f28 = _FakeDock28(cfg28, w=67, sw=w28)
        reanchor28(f28)
        off28 = int(round(ratio28 * w28))
        exp_x = off28 if side28 == 'left' else w28 - 1 - 67 - off28
        assert f28.pos().x() == exp_x, ('TASKBAR_RATIO', side28, w28, f28.pos().x(), exp_x)
# 字体变大/任务栏变宽：右对齐时距右边缘比例不变（不随字体错位）
f28a = _FakeDock28(cfg28, w=67, sw=1707); reanchor28(f28a)
f28b = _FakeDock28(cfg28, w=101, sw=1707); reanchor28(f28b)
gap_a = 1707 - 1 - (f28a.pos().x() + 67)
gap_b = 1707 - 1 - (f28b.pos().x() + 101)
assert gap_a == gap_b == int(round(rr28 * 1707)), ('TASKBAR_FONT_GAP', gap_a, gap_b)
# 点击「顶格对齐」：切换为左侧并设左侧距边缘 0（比例 0），窗口贴紧屏幕左边缘
cfg28.set('taskbar_side', 'right')
cfg28.set('taskbar_offset_x', 96)
dlg28.btn_left_flush.click()
a.processEvents()
assert cfg28.get('taskbar_side') == 'left'
assert cfg28.get('taskbar_offset_x') == 0 and cfg28.get('taskbar_offset_x_ratio') == 0.0
assert dlg28.sp_left_offset.value() == 0
f28c = _FakeDock28(cfg28, w=67, sw=1707); reanchor28(f28c)
assert f28c.pos().x() == 0, ('TASKBAR_FLUSH_X', f28c.pos().x())
# SpinBox 修改仍实时写回比例
dlg28.sp_left_offset.setValue(120)
a.processEvents()
assert cfg28.get('taskbar_offset_x') == 120
assert abs(cfg28.get('taskbar_offset_x_ratio') - 120.0 / w_real) < 1e-5
# 在新屏幕宽度打开设置页时，SpinBox 显示按比例换算后的当前屏有效像素
dlg28.close()
cfg28.set('taskbar_offset_x', 96)   # 当前 800 宽屏比例为 0.12
cfg28.data['taskbar_offset_x_ratio'] = 0.0625   # 模拟此前在 1536 宽屏设置 96
dlg28b = sd.SettingsDialog(cfg28, None, None, None)
# 取整误差 1px 内
assert abs(dlg28b.sp_left_offset.value() - round(0.0625 * w_real)) <= 1, dlg28b.sp_left_offset.value()
dlg28b.close()
log.append('28) 任务栏显示位置：左侧/右侧距边缘后各加「恢复默认」（左 96 / 右 220），'
           '左侧再跟「顶格对齐」（一键切左侧并贴紧屏幕左边缘）；最小窗口 + 大字体下按钮不溢出重叠；'
           '左右距边缘按屏幕逻辑宽度比例保存，跨分辨率/系统缩放一致，字体或栏宽变化右对齐仍保持比例不错位')

# ---------- 29. 任务栏颜色按钮：背景「恢复透明背景」 + 文字「恢复文字颜色」 ----------
cfg29 = cfg_mod.Config()
dlg29 = sd.SettingsDialog(cfg29, None, None, None)
dlg29.resize(760, 640)
dlg29.show()
dlg29.tabs.setCurrentIndex(4)
a.processEvents()
assert dlg29.btn_bg_reset.text() == '恢复默认'
assert dlg29.btn_fg_reset.text() == '恢复默认'
assert dlg29.btn_bg_reset.isVisible() and dlg29.btn_fg_reset.isVisible()
# 按钮分别紧跟「窗口背景颜色」「文字颜色」控件右侧
lay_bg = dlg29.btn_bg.parentWidget().layout()
lay_fg = dlg29.btn_fg.parentWidget().layout()
assert lay_bg.indexOf(dlg29.btn_bg_reset) == lay_bg.indexOf(dlg29.btn_bg) + 1, 'BG_RESET_POS'
assert lay_fg.indexOf(dlg29.btn_fg_reset) == lay_fg.indexOf(dlg29.btn_fg) + 1, 'FG_RESET_POS'
# 旧合并按钮已移除，不再显示
old_reset = [b for b in dlg29.findChildren(QPushButton)
             if '恢复透明背景 + 自动文字颜色' in b.text() and b.isVisible()]
assert not old_reset, ('OLD_COMBINED_RESET_STILL_VISIBLE', [b.text() for b in old_reset])
# 行为：背景恢复只重置 taskbar_bg，不影响文字/网速颜色
cfg29.set('taskbar_bg', '#123456')
cfg29.set('taskbar_fg', '#ABCDEF')
cfg29.set('net_color_up', '#FF0000')
cfg29.set('net_color_down', '#00FF00')
a.processEvents()
dlg29.btn_bg_reset.click(); a.processEvents()
assert cfg29.get('taskbar_bg') == 'transparent'
assert dlg29.btn_bg.text() == '透明（Windows 菜单栏颜色）'
assert cfg29.get('taskbar_fg') == '#ABCDEF'
assert cfg29.get('net_color_up') == '#FF0000'
assert cfg29.get('net_color_down') == '#00FF00'
# 行为：文字恢复只把 taskbar_fg / 网速文字色恢复自动，不影响背景
cfg29.set('taskbar_bg', '#334455')
a.processEvents()
dlg29.btn_fg_reset.click(); a.processEvents()
assert cfg29.get('taskbar_fg') == 'auto'
assert cfg29.get('net_color_up') == 'auto'
assert cfg29.get('net_color_down') == 'auto'
assert dlg29.btn_fg.text() == '自动（跟随任务栏明暗）'
assert cfg29.get('taskbar_bg') == '#334455'
# 两个按钮在最小宽度与 +2pt 字体下不压住左侧颜色按钮/不越界
f29 = QFont(a.font())
f29.setPointSize(f29.pointSize() + 2)
a.setFont(f29)
dlg29.resize(700, 560)
a.processEvents()
for _row in (dlg29.btn_bg.parentWidget(), dlg29.btn_fg.parentWidget()):
    kids = [w for w in _row.findChildren(QWidget) if w.parentWidget() is _row and w.isVisible()]
    for w in kids:
        assert w.geometry().left() >= 0 and w.geometry().right() <= _row.width(), (
            'COLOR_ROW_OVERFLOW', w.text() if hasattr(w, 'text') else '', w.geometry(), _row.width())
    for i in range(len(kids)):
        for j in range(i + 1, len(kids)):
            g1, g2 = kids[i].geometry(), kids[j].geometry()
            assert not (g1.left() < g2.right() and g2.left() < g1.right()
                        and g1.top() < g2.bottom() and g2.top() < g1.bottom()), (
                'COLOR_ROW_OVERLAP', kids[i].text() if hasattr(kids[i], 'text') else '',
                kids[j].text() if hasattr(kids[j], 'text') else '')
f29.setPointSize(f29.pointSize() - 2)
a.setFont(f29)
a.processEvents()
dlg29.close()
log.append('29) 任务栏窗口背景颜色、文字颜色各自后接独立「恢复默认」按钮（统一 mini 样式）；'
           '背景恢复仅重置 taskbar_bg，文字恢复重置 '
           'taskbar_fg / 网速文字色为自动，最小宽度 + 大字体下按钮与颜色控件无遮挡')
dlg28.close()

# ---------- 30. 第十一轮：颜色独立恢复默认 / 排列方式拆分 / 下拉与滚轮 / 背景透明 / 比例迁移 ----------
dlg30 = sd.SettingsDialog(cfg, None, None, None)
dlg30.resize(940, 720)
dlg30.show()
a.processEvents()
b30 = {b.objectName(): b for b in dlg30.findChildren(QPushButton)}
for _n30 in ('btnAnnColorReset', 'btnNetUpReset', 'btnNetDownReset',
             'btnStockNameReset', 'btnStockUpReset', 'btnStockDownReset',
             'btnStockFlatReset', 'btnFuturesNameReset', 'btnFuturesUpReset',
             'btnFuturesDownReset', 'btnFuturesFlatReset', 'btnMenuBgReset',
             'btnTaskbarBgReset', 'btnTaskbarFgReset', 'btnHoverBgReset',
             'btnHoverFgReset'):
    assert _n30 in b30 and b30[_n30].text() == '恢复默认', _n30
assert all(t in ('名称色恢复自动', '平盘恢复跟随右侧色')
           for t in getattr(dlg30, '_combined_resets_removed', [])) and len(dlg30._combined_resets_removed) == 2
cfg30 = cfg_mod.Config()
# 用 dlg30.cfg 重新建一份干净配置测试恢复行为
dlg30b = sd.SettingsDialog(cfg30, None, None, None)
dlg30b.show(); a.processEvents()
b30b = {b.objectName(): b for b in dlg30b.findChildren(QPushButton)}
cfg30.set('stock_up_color', '#123456'); cfg30.set('stock_flat_color', '#654321')
cfg30.set('net_color_up', '#111111'); cfg30.set('annotation_color', '#00FF00')
cfg30.set('hover_bg', '#222222'); cfg30.set('taskbar_bg', '#334455')
cfg30.set('menu_bg', '#445566'); cfg30.set('right_color', '#778899')
cfg30.set('futures_flat_color', '#ABCDEF')
b30b['btnStockUpReset'].click(); b30b['btnStockFlatReset'].click()
b30b['btnNetUpReset'].click(); b30b['btnAnnColorReset'].click()
b30b['btnHoverBgReset'].click(); b30b['btnTaskbarBgReset'].click()
b30b['btnMenuBgReset'].click()
a.processEvents()
assert cfg30.get('stock_up_color') == '#FF4040'
assert str(cfg30.get('stock_flat_color')).lower() == '#778899'
assert cfg30.get('net_color_up') == 'auto'
assert str(cfg30.get('annotation_color')).upper() == '#FF0000'
assert cfg30.get('hover_bg') == 'auto'
assert cfg30.get('taskbar_bg') == 'transparent'
assert str(cfg30.get('menu_bg')).upper() == '#F0F0F0'
# 平盘恢复默认 = 跟随右侧文字颜色
b30b['btnFuturesFlatReset'].click(); a.processEvents()
assert str(cfg30.get('futures_flat_color')).lower() == '#778899'

# 排列方式：原「恢复两侧默认」拆分，左右文字颜色/不透明度 4 个独立恢复按钮
grp30 = next(g for g in dlg30b.findChildren(QGroupBox) if g.objectName() == 'arrangeGroup')
assert grp30.findChild(QWidget, 'arrangeSplit') is not None
assert not any('恢复两侧默认' in (x.text() or '') for x in grp30.findChildren(QPushButton))
for _attr in ('btn_left_color_reset', 'btn_right_color_reset',
              'btn_left_opacity_reset', 'btn_right_opacity_reset'):
    assert getattr(dlg30b, _attr).text() == '恢复默认', _attr
cfg30.set('left_color', '#333333'); cfg30.set('right_opacity', 40)
dlg30b.btn_left_color_reset.click(); dlg30b.btn_right_opacity_reset.click()
a.processEvents()
assert cfg30.get('left_color') == 'auto' and cfg30.get('right_opacity') == 100
assert cfg30.get('right_color') == '#778899'  # 恢复左侧不影响右侧

# 所有下拉框默认最多显示 5 项（多余项上下滚动）
for _i30 in range(dlg30.tabs.count()):
    dlg30.tabs.setCurrentIndex(_i30); a.processEvents()
_bad30 = [(c.objectName(), c.maxVisibleItems()) for c in dlg30.findChildren(QComboBox)
          if c.maxVisibleItems() != 5]
assert not _bad30, _bad30
# 鼠标滚轮不修改输入框 / 下拉框值，而是滚动所在设置页
dlg30.tabs.setCurrentIndex(1); a.processEvents()
_pg30 = dlg30.tabs.currentWidget()
_sa30 = _pg30.findChild(QScrollArea)
_sp30 = next(w for w in _pg30.findChildren(QAbstractSpinBox) if w.isVisible())
_cb30 = next(w for w in _pg30.findChildren(QComboBox) if w.isVisible())
_v30, _i30 = _sp30.value(), _cb30.currentIndex()
_sa30.verticalScrollBar().setValue(0)
for _w30 in (_sp30, _cb30):
    _gp30 = _w30.mapToGlobal(_w30.rect().center())
    _ev30 = QWheelEvent(QPointF(_gp30), QPointF(_gp30), QPoint(0, -120), QPoint(0, -120),
                        Qt.NoButton, Qt.NoModifier, Qt.ScrollUpdate, False)
    QApplication.sendEvent(_w30, _ev30); a.processEvents()
assert _sp30.value() == _v30 and _cb30.currentIndex() == _i30
assert _sa30.verticalScrollBar().value() > 0, 'WHEEL_SCROLL_PAGE'

# 悬停浮窗：背景单独透明默认关闭；开启后透明样式 + 文字阴影，关闭恢复
assert cfg_mod.DEFAULTS.get('hover_bg_transparent') is False
cfg30.set('hover_bg_transparent', False)
_pop30 = hp.HoverQuotePopup(cfg30)
_pop30.apply_style()
assert _pop30.graphicsEffect() is None
cfg30.set('hover_bg_transparent', True)
_pop30.apply_style()
_r12css = _pop30.styleSheet()
assert 'background:rgba(' in _r12css and ',2);' in _r12css, _r12css[:120]
assert 'hoverPopup{background:transparent' not in _r12css
_pop30.set_rows([
    {'kind': 'stock', 'name': '贵州茅台', 'code': '600519', 'price': 1500.0,
     'change': 12.0, 'change_percent': 1.25, 'valid': True},
    {'kind': 'index', 'name': '上证指数', 'code': '000001', 'price': 3000.0,
     'change': -5.0, 'change_percent': -0.2, 'valid': True}])
a.processEvents()
_sh30 = [lb for lb in getattr(_pop30, '_pool', [])
         if isinstance(lb.graphicsEffect(), QGraphicsDropShadowEffect)]
assert len(_sh30) > 0, 'HOVER_SHADOW'
cfg30.set('hover_bg_transparent', False)
_pop30.apply_style()
assert not [lb for lb in getattr(_pop30, '_pool', [])
            if isinstance(lb.graphicsEffect(), QGraphicsDropShadowEffect)]
_pop30.close()
_chk30 = getattr(dlg30b, 'cb_hover_bg_transparent', None)
assert _chk30 is not None and not _chk30.isChecked()

# 比例迁移：悬停浮窗宽高 / 设置窗口宽高 写入比例键、按当前屏逻辑尺寸换算
_w30 = a.primaryScreen().geometry().width()
_h30 = a.primaryScreen().geometry().height()
cfg30.set('hover_width', 300); cfg30.set('hover_height', 150)
cfg30.set('settings_width', 900); cfg30.set('settings_height', 700)
assert abs(cfg30.data.get('hover_width_ratio') - 300.0 / _w30) < 1e-4
assert abs(cfg30.data.get('hover_height_ratio') - 150.0 / _h30) < 1e-4
assert abs(cfg30.data.get('settings_width_ratio') - 900.0 / _w30) < 1e-4
assert abs(cfg30.data.get('settings_height_ratio') - 700.0 / _h30) < 1e-4
assert cfg30.get('hover_width') == 300 and cfg30.get('hover_height') == 150
assert cfg30.get('settings_width') == 900 and cfg30.get('settings_height') == 700
_orig_dim30 = fixes._screen_dim
try:
    fixes._screen_dim = lambda axis='w', widget=None: 3840 if axis == 'w' else 2160
    assert abs(cfg30.get('settings_width') - max(520, min(4000, round(900.0 / _w30 * 3840)))) <= 1
    assert abs(cfg30.get('settings_height') - max(400, min(3000, round(700.0 / _h30 * 2160)))) <= 1
    assert abs(cfg30.get('hover_width') - max(160, min(1600, round(300.0 / _w30 * 3840)))) <= 1
finally:
    fixes._screen_dim = _orig_dim30
# 设置窗口关闭时通过 cfg.update 批量保存尺寸，同样落盘比例键
cfg30.update({'settings_width': 880, 'settings_height': 680})
assert isinstance(cfg30.data.get('settings_width_ratio'), float)
assert cfg30.get('settings_width') == 880 and cfg30.get('settings_height') == 680
# 重新加载配置后比例仍生效
_cfg30r = cfg_mod.Config()
assert _cfg30r.get('settings_width') == 880 and _cfg30r.get('hover_width') == 300

# 股票 / 期货页：候选与当前自选列表改为无边框圆角内嵌（去掉底部重复横线）；小窗无裁切
for _lw30 in (dlg30b._stock_page.cand, dlg30b._stock_page.sel):
    assert _lw30.frameShape() == QFrame.NoFrame
    assert 'border:none' in _lw30.parentWidget().styleSheet()
for _f30 in dlg30b._stock_page.findChildren(QFrame):
    if _f30.objectName() == 'symbolPanel':
        assert _f30.minimumSizeHint().height() < 420, _f30.minimumSizeHint()

dlg30b.close(); dlg30.close()
# ---------- 31. 第十二轮：浮窗外观区恢复位置 / 透明可拖动 / 排列网格对齐 / 贴图缩放基准 / 折叠默认 / 菜单精简 ----------
cfg31 = cfg_mod.Config()
dlg31 = sd.SettingsDialog(cfg31, None, None, None)
dlg31.resize(940, 720)
dlg31.show()
a.processEvents()
_app31 = next(g for g in dlg31.findChildren(QGroupBox) if g.title().startswith('浮窗外观'))
_act31 = next(g for g in dlg31.findChildren(QGroupBox) if g.title() == '悬停显示行为')
_pbtn31 = dlg31.findChild(QPushButton, 'btnHoverPosReset')
assert _pbtn31 is not None
assert _app31.isAncestorOf(_pbtn31) and not _act31.isAncestorOf(_pbtn31)
cfg31.set('hover_pos_ratio_x', 0.5)
_pbtn31.click(); a.processEvents()
assert cfg31.get('hover_pos_ratio_x') in (None, '')
# 透明模式背景为 alpha=2 底色：视觉透明但任意位置可点击拖动
_pop31 = hp.HoverQuotePopup(cfg31)
cfg31.set('hover_bg_transparent', True)
_pop31.apply_style()
assert 'background:rgba(' in _pop31.styleSheet()
cfg31.set('hover_bg_transparent', False)
_pop31.apply_style()
_pop31.close()
# 排列方式：统一网格对齐（布局按钮 / 颜色按钮 / 不透明度框左右两行一致）
_split31 = dlg31.findChild(QWidget, 'arrangeSplit')
assert _split31 is not None
_btn31 = [b for b in _split31.findChildren(QPushButton)
          if 'Reset' not in b.objectName() and b.text() in ('垂直两行', '水平一行')]
assert len(_btn31) == 4 and len({b.width() for b in _btn31}) == 1
_cbtn31 = [b for b in _split31.findChildren(QPushButton)
           if b.objectName() == '' and (b.text().startswith('自动（跟随任务栏）')
                                        or b.text().startswith('#'))]
assert len(_cbtn31) == 2 and len({b.width() for b in _cbtn31}) == 1
def _x31(w):
    return w.mapTo(_split31, QPoint(0, 0)).x()
assert _x31(_cbtn31[0]) == _x31(_cbtn31[1]), 'COLOR_BTN_COL_ALIGN'
_spins31 = _split31.findChildren(QSpinBox)
assert len(_spins31) == 2 and _spins31[0].width() == _spins31[1].width()
assert _x31(_spins31[0]) == _x31(_spins31[1]), 'SPIN_COL_ALIGN'
# 贴图滚轮缩放基准：默认鼠标所在点，可切换左上角
assert cfg_mod.DEFAULTS.get('pin_zoom_anchor') == 'cursor'
_cb31 = dlg31.findChild(QComboBox, 'cbPinZoomAnchor')
assert _cb31 is not None and _cb31.count() == 2
import app.pinboard as _pb31
_pm31 = QPixmap(40, 30); _pm31.fill(QColor('#4488CC'))
_win31 = _pb31.PinWindow(_pm31, cfg31, QPoint(200, 200))
_win31.show(); a.processEvents()
_gp31 = QPoint(230, 220)
_orig_cursor_pos31 = fixes.QCursor.pos
fixes.QCursor.pos = staticmethod(lambda: _gp31)
try:
    _old31 = _win31.scale
    _local31 = _win31.mapFromGlobal(_gp31)
    _ev31 = QWheelEvent(QPointF(_local31), QPointF(_gp31), QPoint(0, 120),
                        QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                        Qt.ScrollUpdate, False)
    _win31.wheelEvent(_ev31); _win31._zoom_finish(); a.processEvents()
    _f31 = _win31.scale / _old31
    _exp31 = _gp31 - QPoint(int(round((_local31.x()) * _f31)),
                            int(round((_local31.y()) * _f31)))
    assert abs(_win31.x() - _exp31.x()) <= 2 and abs(_win31.y() - _exp31.y()) <= 2, \
        (_win31.pos(), _exp31)
    cfg31.set('pin_zoom_anchor', 'topleft')
    _pos31 = QPoint(_win31.x(), _win31.y())
    _win31.wheelEvent(_ev31); _win31._zoom_finish(); a.processEvents()
    assert _win31.pos() == _pos31, 'PIN_TOPLEFT_ANCHOR'
    cfg31.set('pin_zoom_anchor', 'cursor')
finally:
    fixes.QCursor.pos = _orig_cursor_pos31
    _win31.close()
# 截图工具栏默认折叠项：椭圆 / 保存 / 取消
assert list(cfg_mod.DEFAULTS.get('toolbar_folded')) == ['ellipse', 'save', 'cancel']
assert cfg31.get('toolbar_folded') == ['ellipse', 'save', 'cancel']
# 任务栏右键菜单：不再包含「关闭窗口」「退出」
import app.taskbar_dock as _dock31
_menu_texts31 = []
class _MockMenu31:
    def __init__(self, *args, **kwargs):
        self._acts = []
    def setStyleSheet(self, *args, **kwargs):
        pass
    def addAction(self, x, *args, **kwargs):
        _menu_texts31.append(getattr(x, 'text', lambda: '')())
        self._acts.append(x)
        return x
    def addMenu(self, m, *args, **kwargs):
        self._acts.append(m)
        return m
    def exec(self, *args, **kwargs):
        return 0
_dock31.QMenu = _MockMenu31
try:
    _fake31 = QWidget()
    _fake31.cfg = cfg_mod.Config()
    _fake31._menu_open = False
    _fake31._hide_hover = lambda: None
    _fake31._pick_bg = lambda *args: None
    _fake31._pick_menu_bg = lambda *args: None
    class _Sig31:
        def emit(self, *args, **kwargs):
            pass
    _fake31.requestSettings = _Sig31()
    _fake31.requestExit = _Sig31()
    _dock31.TaskbarDock._show_menu(_fake31, QPoint(0, 0))
    a.processEvents()
finally:
    pass
assert len(_menu_texts31) > 3, _menu_texts31
assert '关闭窗口' not in _menu_texts31 and '退出' not in _menu_texts31, _menu_texts31
assert '选项设置' in _menu_texts31
dlg31.close()
log.append('30) 第十一轮：所有颜色/不透明度选项各配独立「恢复默认」并拆分组合按钮与排列方式左右两侧；'
           '下拉框统一最多显示 5 项、滚轮不改数值只滚动页面；悬停浮窗新增「背景单独透明」（默认关闭，'
           '开启后透明背景 + 文字阴影）；悬停宽高与设置窗口宽高按屏幕比例保存换算，换分辨率/缩放后比例一致；'
           '股票/期货候选与自选面板改为单一圆角边框，底部重复横线不再显示')

log.append('31) 第十二轮：「恢复浮窗默认位置」移入浮窗外观区；透明模式背景为 alpha=2 底色'
           '（视觉透明且浮窗任意位置可点击拖动）；排列方式改为统一网格对齐（布局按钮、'
           '颜色按钮与不透明度框左右两行同宽同列）；贴图滚轮默认以鼠标所在点为基准缩放'
           '（贴图设置可选左上角基准）；截图工具栏默认将「椭圆 / 保存 / 取消」收进折叠面板；'
           '任务栏右键菜单移除「关闭窗口」「退出」')

# ---------- 32. 第十三轮：灰白背景板/任意位置拖动、贴图平滑缩放、条目与字段同区、
#                排列方式两字缩进与按钮统一、比例迁移复验 ----------
assert cfg_mod.DEFAULTS.get('hover_opacity') == 100, 'HOVER_OPACITY_DEFAULT'
assert cfg_mod.DEFAULTS.get('hover_bg_transparent') is False
_cfg32 = cfg_mod.Config()
assert _cfg32.get('hover_opacity') == 100
_leg32 = cfg_mod.Config(); _leg32.data['hover_opacity'] = 50
assert _leg32.get('hover_opacity') == 100, 'LEGACY_OPACITY_MIGRATION'
_leg32.set('hover_opacity', 50)
assert _leg32.get('hover_opacity') == 50
_pop32 = hp.HoverQuotePopup(_cfg32)
_pop32.setAttribute(Qt.WA_DontShowOnScreen, True)
try:
    for _tr in (False, True):
        _cfg32.set('hover_bg_transparent', _tr)
        _pop32.apply_style()
        _css32 = _pop32.styleSheet()
        _alpha32 = 2 if _tr else 255
        assert abs(_pop32.windowOpacity() - 1.0) < 1e-6
        assert _css32.count('rgba(240,240,240,%d)' % _alpha32) >= 4, _css32[:200]
        _vp32 = _pop32.scroll.viewport()
        assert _vp32.objectName() == 'hoverScrollViewport'
        _pt32 = QPointF(_vp32.rect().center().x(), 3)
        _gp32 = _vp32.mapToGlobal(_pt32.toPoint())
        QApplication.sendEvent(_vp32, QMouseEvent(
            QEvent.MouseButtonPress, _pt32, QPointF(_gp32),
            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        a.processEvents()
        assert (getattr(_pop32, '_drag_start', None) is not None
                or getattr(_pop32, '_native_drag', False)), 'BLANK_DRAG_%s' % _tr
        QApplication.sendEvent(_vp32, QMouseEvent(
            QEvent.MouseButtonRelease, _pt32, QPointF(_gp32),
            Qt.LeftButton, Qt.LeftButton, Qt.NoModifier))
        a.processEvents()
finally:
    _pop32.close()

# 贴图平滑缩放：多帧渐进、宽高比稳定、光标锚点保持、母版锁定不跳变
import app.pinboard as _pb32
_pm32 = QPixmap(400, 200); _pm32.fill(QColor('#4488CC'))
_win32 = _pb32.PinWindow(_pm32, _cfg32, QPoint(200, 200))
_win32.setAttribute(Qt.WA_DontShowOnScreen, True)
_win32.show(); a.processEvents()
_gp32 = QPoint(300, 250)
_local32 = _win32.mapFromGlobal(_gp32)
_orig_cur32 = fixes.QCursor.pos
fixes.QCursor.pos = staticmethod(lambda: _gp32)
try:
    _ev32 = QWheelEvent(QPointF(_local32), QPointF(_gp32), QPoint(0, 120),
                        QPoint(0, 120), Qt.NoButton, Qt.NoModifier,
                        Qt.ScrollUpdate, False)
    _win32.wheelEvent(_ev32)
    _sc32 = []
    for _ in range(12):
        time.sleep(0.016); a.processEvents()
        _sc32.append(round(_win32.scale, 5))
    assert len(set(_sc32)) >= 3 and _sc32[0] < _sc32[-1], _sc32
    assert all(_sc32[i] <= _sc32[i + 1] for i in range(len(_sc32) - 1)), _sc32
    assert abs(_win32.scale - 1.1) < 1e-3, _win32.scale
    assert abs(_win32.label._img_size.width() / _win32.label._img_size.height()
               - 2.0) < 0.01
    _off32 = _local32 * _win32.scale + _win32.pos()
    assert abs(_off32.x() - _gp32.x()) <= 2 and abs(_off32.y() - _gp32.y()) <= 2
finally:
    fixes.QCursor.pos = _orig_cur32
    _win32.close()

# 显示条目与显示字段同区一左一右
_dlg32 = sd.SettingsDialog(_cfg32, None, None, None)
_dlg32.setAttribute(Qt.WA_DontShowOnScreen, True)
_dlg32.resize(940, 720); _dlg32.show()
for _i32 in range(_dlg32.tabs.count()):
    if '悬停' in _dlg32.tabs.tabText(_i32):
        _dlg32.tabs.setCurrentIndex(_i32)
        break
for _ in range(3):
    a.processEvents(); time.sleep(0.02)
_gi32 = _dlg32.findChild(QGroupBox, 'r19FieldIndexHost')
assert _gi32 is not None
assert not [g for g in _dlg32.findChildren(QGroupBox)
            if g.title().startswith('显示字段')
            or g.title().startswith('显示条目')], 'FIELD_INDEX_STILL_SEPARATE'
_cbs32 = _gi32.findChildren(QCheckBox)
assert len(_cbs32) == 8, len(_cbs32)
_idx32 = [c for c in _cbs32 if '[' in (c.toolTip() or c.text())]
_fld32 = [c for c in _cbs32 if '[' not in (c.toolTip() or c.text())]
assert len(_idx32) == 4 and len(_fld32) == 4
_tf32 = _gi32.findChild(QLabel, 'hoverFieldTitle')
_ti32 = _gi32.findChild(QLabel, 'hoverIndexTitle')
assert _tf32 is not None and _ti32 is not None
assert _tf32.mapTo(_gi32, QPoint(0, 0)).y() + 30 < \
       _ti32.mapTo(_gi32, QPoint(0, 0)).y(), 'FIELD_INDEX_NOT_STACKED'
assert any(f.frameShape() == QFrame.HLine for f in _gi32.findChildren(QFrame))
assert any(isinstance(l, QHBoxLayout) and l.spacing() >= 12
               for l in _dlg32.findChildren(QLayout))
_lst32 = _dlg32.findChild(QListWidget, 'lst_hover_order')
assert _lst32 is not None and 240 <= _lst32.width() <= 300, _lst32.width()
assert _gi32.mapTo(_dlg32, QPoint(0, 0)).x() + 200 < \
       _lst32.mapTo(_dlg32, QPoint(0, 0)).x()

# 排列方式：文字颜色缩进两字，按钮整体前移且统一宽度
for _i32 in range(_dlg32.tabs.count()):
    if '任务栏' in _dlg32.tabs.tabText(_i32):
        _dlg32.tabs.setCurrentIndex(_i32)
        break
for _ in range(3):
    a.processEvents(); time.sleep(0.02)
_split32 = _dlg32.findChild(QWidget, 'arrangeSplit')
assert _split32 is not None
def _x32(w):
    return w.mapTo(_split32, QPoint(0, 0)).x()
_lbs32 = _split32.findChildren(QLabel)
_side32 = [l for l in _lbs32 if '网速' in l.text() or '股票期货' in l.text()]
_clr32 = [l for l in _lbs32 if l.text() == '文字颜色']
assert len(_side32) == 2 and len(_clr32) == 2
_ind32 = min(_x32(l) for l in _clr32) - min(_x32(l) for l in _side32)
assert 16 <= _ind32 <= 40, _ind32
_btns32 = _split32.findChildren(QPushButton)
assert len({b.width() for b in _btns32}) == 1, [b.width() for b in _btns32]
_lay32 = [b for b in _btns32 if b.text() in ('垂直两行', '水平一行')]
_col32 = [b for b in _btns32 if b.text().startswith('自动（跟随任务栏）')
          or b.text().startswith('#')]
assert len(_lay32) == 4 and len(_col32) == 2
assert _x32(_col32[0]) == _x32(_col32[1]) == _x32(_lay32[0]) == _x32(_lay32[2])
_sp32 = _split32.findChildren(QSpinBox)
assert len(_sp32) == 2 and _sp32[0].width() == _sp32[1].width()
assert _x32(_sp32[0]) == _x32(_sp32[1])

# 比例迁移复验（不同分辨率与系统缩放下相对位置比例一致）
_orig_dim32 = fixes._screen_dim
_rcfg32 = cfg_mod.Config()
try:
    fixes._screen_dim = lambda axis='w', widget=None: (
        1920 if axis == 'w' else 1080)
    _rcfg32.set('hover_width', 300)
    _rcfg32.set('hover_height', 150)
    _rcfg32.set('settings_width', 900)
    _rcfg32.set('settings_height', 700)
    _rcfg32.set('hover_pos_ratio_x', 0.21)
    _rcfg32.set('hover_pos_ratio_y', 0.37)
    for _w32, _h32 in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)):
        fixes._screen_dim = lambda axis='w', widget=None, _w=_w32, _h=_h32: (
            _w if axis == 'w' else _h)
        assert _rcfg32.get('hover_width') == max(160, min(1600,
            round(300.0 / 1920 * _w32)))
        assert _rcfg32.get('settings_width') == max(520, min(4000,
            round(900.0 / 1920 * _w32)))
        assert abs(_rcfg32.get('hover_height') - max(60, min(1200,
            round(150.0 / 1080 * _h32)))) <= 1
        assert abs(_rcfg32.get('settings_height') - max(400, min(3000,
            round(700.0 / 1080 * _h32)))) <= 1
        assert _rcfg32.get('hover_pos_ratio_x') == 0.21
        assert _rcfg32.get('hover_pos_ratio_y') == 0.37
finally:
    fixes._screen_dim = _orig_dim32
assert cfg_mod.Config().get('hover_width') == _rcfg32.get('hover_width')
_dlg32.close()

log.append('32) 第十三轮：悬停浮窗默认不开启透明时显示与 Windows 菜单栏一致的灰白背景板'
           '（不透明度默认 100% 且仅作用于背景板，旧配置 50% 自动迁移），开启单独透明后仅背景透明；'
           '两种状态下浮窗本体/滚动视口/页面均保留 alpha>=2 底色，任意位置均可按住拖动；'
           '贴图滚轮改为多帧缓动平滑缩放并锁定母版来源，位置与尺寸同帧更新、宽高比稳定、'
           '光标锚点/左上角基准均保持；「显示条目」与「显示字段」合并到同一区域（右栏上下排布）并调宽间隔；'
           '排列方式两行「文字颜色」缩进两字、后续按钮整体前移且所有按钮统一宽度沿网格对齐；'
           '尺寸、任务栏偏移与悬停位置比例在 1280x720 ~ 3840x2160 间迁移一致')

# ---------- 33. 第十四轮：字段左条目右、紧凑居中、中文调色板、平滑缩放、虚线框选 ----------
_dlg33 = sd.SettingsDialog(cfg, None, None, None)
_dlg33.setAttribute(Qt.WA_DontShowOnScreen, True)
_dlg33.resize(940, 1000)
_dlg33.show()
for _i33 in range(_dlg33.tabs.count()):
    if '悬停' in _dlg33.tabs.tabText(_i33):
        _dlg33.tabs.setCurrentIndex(_i33)
        break
for _ in range(3):
    a.processEvents(); time.sleep(0.02)
_gi33 = _dlg33.findChild(QGroupBox, 'r19FieldIndexHost')
assert _gi33 is not None
_cbs33 = _gi33.findChildren(QCheckBox)
_idx33 = [c for c in _cbs33 if '[' in (c.toolTip() or c.text())]
_fld33 = [c for c in _cbs33 if '[' not in (c.toolTip() or c.text())]
assert _gi33.findChild(QLabel, 'hoverFieldTitle').mapTo(
    _gi33, QPoint(0, 0)).y() < _gi33.findChild(
        QLabel, 'hoverIndexTitle').mapTo(_gi33, QPoint(0, 0)).y(), \
    'R19_FIELD_ABOVE_INDEX'
_hints33 = [lb for lb in _gi33.findChildren(QLabel)
            if '波动数值与幅度' in lb.text() or '共用行情源' in lb.text()]
assert len(_hints33) == 2 and all(lb.wordWrap() for lb in _hints33)
_app33 = next(g for g in _dlg33.findChildren(QGroupBox)
              if g.title().startswith('浮窗外观'))
_lay33 = _app33.layout()
_l0 = _lay33.itemAtPosition(0, 0).widget()
_s0 = _lay33.itemAtPosition(0, 1).widget()
_l2 = _lay33.itemAtPosition(0, 2).widget()
_b2 = _lay33.itemAtPosition(0, 3).widget()
assert 0 < _s0.geometry().x() - (_l0.geometry().x() + _l0.geometry().width()) <= 40
assert 0 < _b2.geometry().x() - (_l2.geometry().x() + _l2.geometry().width()) <= 40
_cd33 = fixes._FusionColorDialog(); _cd33.show(); a.processEvents()
_cdtxt33 = [w.text() for w in _cd33.findChildren(object)
            if isinstance(w, (QLabel, QPushButton)) and w.text()]
assert all(k in _cdtxt33 for k in ('基本颜色', '自定义颜色', '屏幕取色',
                                    '红色 (R)：', '十六进制：', '确定', '取消'))
assert bool(_cd33.options() & QColorDialog.DontUseNativeDialog)
fixes._close_active_color_dialogs()
assert len(fixes._ACTIVE_COLOR_DIALOGS) == 0
assert 'capture' in main_mod.Controller.capture.__qualname__
_ov33 = cap.CaptureOverlay(cfg, QRect(0, 0, 640, 480))
assert _ov33.btn_dashed.objectName() == 'dashedBtn'
assert not _ov33.btn_dashed.isChecked() and not cfg.get('annotation_dashed', False)
_ov33.btn_dashed.setChecked(True)
_ov33._set_tool('rect')
_it33 = _ov33._new_item(QPoint(40, 40))
assert isinstance(_it33, dict) and _it33.get('dashed') is True
_ov33._draft = {'type': 'rect', 'a': QPoint(10, 10), 'b': QPoint(100, 100),
                'color': '#FF0000', 'width': 3, 'dashed': True, 'filled': False}
_img33 = QImage(200, 200, QImage.Format_ARGB32); _img33.fill(Qt.transparent)
_p33 = QPainter(_img33); _ov33._draw_draft(_p33); _p33.end()
assert sum(1 for x in range(10, 101) if _img33.pixelColor(x, 10).alpha() == 0) > 10
_ov33.close()
for _i33 in range(_dlg33.tabs.count()):
    if '截图' in _dlg33.tabs.tabText(_i33) and '股票' not in _dlg33.tabs.tabText(_i33):
        _dlg33.tabs.setCurrentIndex(_i33)
        break
for _ in range(3):
    a.processEvents(); time.sleep(0.02)
_forms33 = [f for f in _dlg33.findChildren(QFormLayout)
            if f.parentWidget() and f.parentWidget().isVisible()]
assert _forms33 and all(f.labelAlignment() & Qt.AlignVCenter for f in _forms33)
assert all(f.fieldGrowthPolicy() == QFormLayout.FieldsStayAtSizeHint
           for f in _forms33)
assert 'text-align:center' in fixes._theme_qss()
_dlg33.close()

log.append('33) 第十四轮：显示字段/显示条目同区排布且小字按窗口换行并预留空间；'
           '浮窗外观与全局设置页标题与控件紧凑、垂直中心对齐、按钮输入框按最长选项加余量收紧且文字居中；'
           '调色板改为全中文非原生美化界面，打开截图时自动关闭模态调色板修复无法框选；'
           '贴图滚轮连续缩放母版锁定、锚点稳定、动画平滑无跳图；'
           '截图样式条新增默认不勾选的虚线按钮，矩形/椭圆草稿与最终标注均支持虚线；比例迁移复验通过')

print('\\n'.join(log))
print('ALL CHECKS PASSED')
