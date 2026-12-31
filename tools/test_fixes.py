# -*- coding: utf-8 -*-
import os, sys
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'rebuild')))

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QRect
from PySide6.QtGui import QImage, QColor

import app.fixes as fixes
fixes.enable_dpi_awareness()
app = QApplication([])
fixes.init_app_style(app)
fixes.apply_all()

import app.capture as cap
import app.config as cfg_mod
import app.settings_dialog as sd
import app.taskbar_dock as dock_mod
import app.hover_popup as hp
import app.stock_dialog as stock_dlg

cfg = cfg_mod.Config()
# 像素级基准断言按「原生 1:1」档位运行；超清档位由 verify_all.py 单独验证
cfg_mod.DEFAULTS['capture_quality'] = 'native'
cfg.set('capture_quality', 'native')
print('VERSION', cfg_mod.APP_VERSION)
print('BUTTON_IDS', cap.BUTTON_IDS)
assert 'grow' not in cap.BUTTON_IDS and 'shrink' not in cap.BUTTON_IDS
assert 'grow' not in cap.BUTTON_LABELS and 'shrink' not in cap.BUTTON_LABELS

# 测试 SettingsDialog
dlg = sd.SettingsDialog(cfg, None, None, None)
print('SETTINGS size', dlg.size(), 'min', dlg.minimumSize())
print('lbl_name', hasattr(dlg, 'lbl_name'), getattr(dlg, 'lbl_name', None) and dlg.lbl_name.text())
# 检查固定宽度控件已解除
fixed = []
for w in dlg.findChildren(__import__('PySide6.QtWidgets', fromlist=['QWidget']).QWidget):
    if w.maximumWidth() == w.minimumWidth() and 0 < w.maximumWidth() < 16777000:
        fixed.append((type(w).__name__, w.objectName(), w.maximumWidth()))
print('remaining fixed widths', fixed[:10], 'count', len(fixed))
for i in range(dlg.tabs.count()):
    dlg.tabs.setCurrentIndex(i)
    app.processEvents()
print('tabs OK', dlg.tabs.count())
dlg.resize(1100, 760)
app.processEvents()
print('after resize', dlg.size())

# 测试 TaskbarDock
dock = dock_mod.TaskbarDock(cfg)
dock.show()
app.processEvents()
print('DOCK geometry', dock.geometry(), 'screen', dock.screen().geometry())
dock.reanchor()
print('DOCK after reanchor', dock.pos(), 'size', dock.size())

# 测试 CaptureOverlay（模拟 150% DPI：物理 1920x1080 / 逻辑 1280x720）
from PIL import Image
import PIL.ImageGrab as ig
orig_grab = ig.grab
ig.grab = lambda all_screens=True: Image.new('RGB', (1920, 1080), '#336699')
cfg.set('toolbar_folded', ['clear', 'save', 'cancel'])
vgeo = QRect(0, 0, 1280, 720)
ov = cap.CaptureOverlay(cfg, vgeo)
print('OVERLAY dpr', ov.dpr, 'base', ov.base.size(),
      'base dpr', ov.base.devicePixelRatio(), 'annotation', ov.annotation.size())
assert ov.dpr == 1.5 and ov.base.width() == 1920 and ov.annotation.width() == 1920
ov.selection = QRect(100, 100, 300, 200)
ov._place_toolbar()
print('TOOLBAR', ov.bar.pos(), ov.bar.size(), 'style', ov.style_bar.isVisible(), 'overflow', ov.overflow.isVisible())
from PySide6.QtWidgets import QToolButton
print('overflow buttons', [b.text() for b in ov.overflow.findChildren(QToolButton)])
ov._toggle_overflow()
app.processEvents()
print('DIAG stylebar hidden', ov.style_bar.isHidden(), ov.style_bar.geometry(),
      'bar', ov.bar.geometry(), 'overflow', ov.overflow.geometry())
print('after toggle overflow visible', not ov.overflow.isHidden(), 'pos', ov.overflow.pos(), 'bar', ov.bar.pos())
expected_y = (ov.style_bar.y() + ov.style_bar.height() + 4
              if not ov.style_bar.isHidden() else ov.bar.y() + ov.bar.height() + 4)
assert not ov.overflow.isHidden() and ov.overflow.y() == expected_y
# 再次点击应固定在第三行且不跳
ov._place_toolbar()
print('after place_toolbar', ov.bar.pos(), ov.overflow.pos())
ov._toggle_overflow()
print('after 2nd toggle', not ov.overflow.isHidden())
assert ov.overflow.isHidden()
# 强制绘制，确认 paintEvent 在所有分支下无异常
ov.show()
app.processEvents()
pm = ov.grab()
print('grab', pm.size())
res = ov.result_pixmap()
print('result_pixmap', res.size(), 'isNull', res.isNull())
assert res.width() == 450 and res.height() == 300
ig.grab = orig_grab
print('ALL OK')
