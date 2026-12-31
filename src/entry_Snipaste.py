# -*- coding: utf-8 -*-
"""SnipasteFusion 2.1.0-fusion-ui 修复版唯一入口。

先加载跨电脑界面一致性修复层，再运行原版主控制器；
除已修复的 5 个问题外，全部功能、配置键与行为与 v2.0.0-fusion 一致。
"""
import importlib
import os
import sys

BASE = (sys._MEIPASS if getattr(sys, 'frozen', False)
        else os.path.dirname(os.path.abspath(__file__)))
if BASE not in sys.path:
    sys.path.insert(0, BASE)

fixes = importlib.import_module('app.fixes')
fixes.enable_dpi_awareness()
fixes.apply_all()

main = importlib.import_module('app.main')
sys.exit(main.run(sys.argv))
