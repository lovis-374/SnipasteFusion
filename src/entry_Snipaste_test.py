# -*- coding: utf-8 -*-
"""SnipasteFusion 2.1.0-fusion-ui 布局调节测试版入口。

与正式版唯一的区别：LAYOUT_DESIGNER_MODE = True，
开启选项设置各页面的可视化拖拽 / 对齐虚线 / 逐页确认保存；
其余功能、配置键与行为与正式版完全一致。
"""
import importlib
import os
import sys

BASE = (sys._MEIPASS if getattr(sys, 'frozen', False)
        else os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

fixes = importlib.import_module('app.fixes')
fixes.LAYOUT_DESIGNER_MODE = True
fixes.enable_dpi_awareness()
fixes.apply_all()

main = importlib.import_module('app.main')
sys.exit(main.run(sys.argv))
