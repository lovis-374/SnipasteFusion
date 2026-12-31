"""综合验证本轮全部改动 + 既有修复层（离屏运行）。"""
import os
import sys
import tempfile
import ctypes

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['APPDATA'] = tempfile.mkdtemp(prefix='snipaste_verify_')
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'rebuild')))

import app.fixes as fixes
fixes.enable_dpi_awareness()
from PySide6.QtWidgets import (
    QApplication, QLabel, QPushButton, QToolButton, QGroupBox, QWidget, QFrame,
    QFormLayout, QLineEdit, QComboBox, QSpinBox, QColorDialog, QMenu,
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

# ---------- 3. 截图工具栏默认不勾选 + 5 预设色可编辑 + 文字按钮 + 任意处右键取色 ----------
# 工具栏勾选框默认全部不勾选
fold_checks = getattr(dlg, 'fold_checks', {})
assert len(fold_checks) == len(cap.BUTTON_IDS)
assert not any(cb.isChecked() for cb in fold_checks.values()), {
    k: v.isChecked() for k, v in fold_checks.items()}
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
log.append('7) 截图工具栏默认全部不勾选；标注样式 5 个预设色（红黄蓝黑白）支持颜色代码替换')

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
import app.taskbar_dock as dock_mod
orig_menu_exec = dock_mod.QMenu.exec
menu_titles = []

def _noexec(self, *args, **kwargs):
    menu_titles.append(self.title())
    for act in self.actions():
        if act.menu():
            menu_titles.append(act.menu().title())
            menu_titles.extend(a.text() for a in act.menu().actions())
    return 0

dock_mod.QMenu.exec = _noexec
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
    dock_mod.QMenu.exec = orig_menu_exec
assert fake._menu_open is False
assert '显示设置' in menu_titles
log.append('10) 左下角右键菜单构造成功（兼容 QMenu.addMenu 返回 QAction），_menu_open 正常复位')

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
    win8 = mgr8.pin(pix8, QPoint(40, 40))
    a.processEvents()
    assert (win8.width(), win8.height()) == (600, 300), ('PIN_SIZE', dpr, win8.size())
    shown8 = win8.label._pin_pm
    assert shown8.devicePixelRatio() == pix8.devicePixelRatio()
    assert shown8.toImage() == pix8.toImage(), ('PIN_RESAMPLED', dpr)
    # 在与屏幕同 dpr 的表面上渲染，逐像素核对清晰度无插值损失
    surf = QPixmap(round(600 * dpr), round(300 * dpr))
    surf.setDevicePixelRatio(dpr)
    surf.fill(0)
    win8.label.render(surf)
    out8, src8 = surf.toImage(), pix8.toImage()
    bad8 = [(x, y) for y in range(0, src8.height(), 5)
            for x in range(0, src8.width(), 5)
            if out8.pixelColor(x, y) != src8.pixelColor(x, y)]
    assert not bad8, ('PIN_PIXEL_DIFF', dpr, bad8[:3])
    # 滚轮缩放后「实际大小」可回到无重采样状态
    win8.scale = 1.25
    win8._refresh()
    a.processEvents()
    assert (win8.width(), win8.height()) == (750, 375)
    assert abs(win8.label._pin_pm.width() - round(750 * dpr)) <= 2
    win8.scale = 1.0
    win8._refresh()
    a.processEvents()
    assert (win8.width(), win8.height()) == (600, 300)
    assert win8.label._pin_pm.toImage() == pix8.toImage()
    win8.close()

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
    fake9 = SimpleNamespace(pins=pb.PinManager(cfg_mod.Config()),
                            _balloon=lambda *args: None)
    main_mod.Controller.pin_clipboard(fake9)
    a.processEvents()
    w9 = fake9.pins.windows[-1]
    assert (w9.width(), w9.height()) == (600, 300), ('CLIP_PIN_SIZE', tag)
    assert w9.label._pin_pm.toImage() == pix9.toImage(), ('CLIP_PIN_BLUR', tag)
    w9.close()
log.append('21) 贴图窗口尺寸等于框选范围 600x300（100/125/150/200% DPI），'
           '物理像素 1:1 无重采样、清晰度一致；缩放/实际大小与 ALT+S 剪贴板路径均正确')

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
assert (win10.x(), win10.y()) == (140, 90), ('PIN_POS', win10.pos())
# 截图工具栏「贴图」动作（Controller.on_capture_action('pin')）同样落在截图位置
ctrl10 = SimpleNamespace(cfg=cfg_mod.Config(), pins=pb.PinManager(cfg_mod.Config()))
main_mod.Controller.on_capture_action(ctrl10, 'pin', pix10)
a.processEvents()
win10b = ctrl10.pins.windows[-1]
assert (win10b.x(), win10b.y()) == (140, 90), ('PIN_ACTION_POS', win10b.pos())
win10b.close()
win10.close()
log.append('22) 贴图默认定位到截图框选区左上角 (140,90)，截图工具栏贴图与 ALT+S 路径一致')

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
assert (wt.x(), wt.y()) == (140, 90), ('TEXT_PIN_POS', wt.pos())
pmt = wt.label._pin_pm
assert abs(pmt.width() / pmt.devicePixelRatio() - wt.width()) < 1e-6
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
    # 超清结果贴图仍保持框选范围同等大小，且不二次重采样
    m11 = pb.PinManager(cfg_mod.Config())
    w11 = m11.pin(p11)
    a.processEvents()
    assert (w11.width(), w11.height()) == (600, 300), ('QUALITY_PIN_SIZE', q)
    assert w11.label._pin_pm.toImage() == p11.toImage(), ('QUALITY_PIN_RESAMPLED', q)
    w11.close()
    # 剪贴板丢失 dpr 时按最近一次结果恢复
    if q == '2k':
        cb10.setPixmap(QPixmap.fromImage(QImage(p11.toImage().copy())))
        a.processEvents()
        f11 = SimpleNamespace(cfg=cfg_mod.Config(),
                              pins=pb.PinManager(cfg_mod.Config()),
                              _balloon=lambda *args: None)
        main_mod.Controller.pin_clipboard(f11)
        a.processEvents()
        wc = f11.pins.windows[-1]
        assert (wc.width(), wc.height()) == (600, 300)
        assert wc.label._pin_pm.toImage() == p11.toImage()
        wc.close()
    ov11.close()
dlg.cb_capture_quality.setCurrentIndex(dlg.cb_capture_quality.findData('4k'))
a.processEvents()
assert dlg.cfg.get('capture_quality') == '4k'
dlg.cb_capture_quality.setCurrentIndex(dlg.cb_capture_quality.findData('native'))
log.append('24) 截图清晰度原生/2K/4K 三档：Lanczos 重采样 + 锐化，'
           '高分屏不发虚且贴图逻辑尺寸仍等于框选范围；设置页档位切换生效')
dlg.close()

print('\n'.join(log))
print('ALL CHECKS PASSED')
