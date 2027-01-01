# -*- coding: utf-8 -*-
"""选项设置 -> 股票 / 期货：完整自选管理页。

将原独立「股票 / 期货设置」完整管理窗口的界面平移到设置页内，
并在「显示设置」中补充行情数据源切换与连通性检测。
"""
from __future__ import annotations

import threading

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QPushButton, QRadioButton, QGroupBox,
    QSpinBox, QCheckBox, QFrame, QComboBox, QButtonGroup, QSizePolicy,
)

from app.catalog_data import FUTURES_CATALOG
from app.monitor import (
    search_symbols, futures_contracts, normalize_input,
    QUOTE_SOURCES, SOURCE_NAMES, SOURCE_DESC, probe_source,
)
from app.theme import STYLE, LAYOUT_BTN_QSS

HINT_QSS = 'color:#6B7280;font-size:11px;'


# 滚轮误改数值由 fixes._InputPolishFilter 全局统一拦截（含本页刷新间隔），
# 这里保留旧类名做别名，便于外部引用。
_NoWheelSpinBox = QSpinBox

SOURCE_BTN_QSS = (
    'QPushButton[sourceId]{background:#F2F4F7;color:#3C4149;'
    'border:1px solid #C9CFD8;border-radius:5px;}'
    'QPushButton[sourceId]:checked{background:#E4EDFF;color:#1A63D8;'
    'border:1px solid #4D90FE;font-weight:600;}'
    'QPushButton[sourceId]:hover{border-color:#4D90FE;}'
    'QPushButton#probeBtn{background:#E8F0FE;color:#1A63D8;'
    'border:1px solid #4D90FE;border-radius:5px;font-weight:600;}'
    'QPushButton#probeBtn:disabled{background:#F2F4F7;color:#9AA0A6;'
    'border:1px solid #D8DCE3;}'
)


class SymbolManagerPage(QWidget):
    """完整自选管理页（嵌入选项设置-股票/期货）。"""

    _candidates_ready = Signal(object)
    _contracts_ready = Signal(object)
    _probe_ready = Signal(object)

    def __init__(self, config, parent=None):
        super().__init__(parent)
        self.cfg = config
        self.setObjectName('taskbarPage')
        self._candidates = []
        self._search_seq = 0
        self._candidates_ready.connect(self._on_ready)
        self._contracts_ready.connect(self._on_contracts)
        self._probe_ready.connect(self._on_probe)
        self.setStyleSheet(STYLE + LAYOUT_BTN_QSS + SOURCE_BTN_QSS)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 12, 18, 12)
        root.setSpacing(10)

        # --- 品种类型与关键字联想 ---
        box = QGroupBox('品种类型与关键字（代码 / 名称 / 拼音，实时联想）')
        bl = QVBoxLayout(box)
        bl.setSpacing(8)
        row = QHBoxLayout()
        self.rb_stock = QRadioButton('股票 / 指数 / ETF')
        self.rb_stock.setChecked(True)
        self.rb_fut = QRadioButton('国内期货（可选具体合约）')
        row.addWidget(self.rb_stock)
        row.addWidget(self.rb_fut)
        row.addStretch()
        bl.addLayout(row)
        r2 = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText('例如：600519、贵州茅台、gzmt、平安、尿素、尿素2701、UR2705')
        self.btn_search = QPushButton('联想')
        r2.addWidget(self.edit, 1)
        r2.addWidget(self.btn_search)
        bl.addLayout(r2)
        hint = QLabel('联想已支持名称 / 代码 / 拼音及拼音首字母，并返回全部匹配结果；期货可精确到 尿素2701、尿素2705 等具体合约。')
        hint.setProperty('hint', True)
        hint.setWordWrap(True)
        hint.setStyleSheet(HINT_QSS)
        bl.addWidget(hint)
        root.addWidget(box)

        # --- 期货合约选择 ---
        self.futbox = QGroupBox('期货合约选择（先选品种，再选具体合约）')
        fl = QHBoxLayout(self.futbox)
        fl.addWidget(QLabel('品种'))
        self.cb_product = QComboBox()
        self.cb_product.addItem('（选择品种）', '')
        for _code, pref, name in FUTURES_CATALOG:
            self.cb_product.addItem(name, pref)
        fl.addWidget(self.cb_product, 1)
        fl.addWidget(QLabel('具体合约'))
        self.cb_contract = QComboBox()
        self.cb_contract.addItem('（加载中/无）', None)
        fl.addWidget(self.cb_contract, 1)
        self.btn_add_contract = QPushButton('添加该合约')
        fl.addWidget(self.btn_add_contract)
        self.futbox.setVisible(False)
        root.addWidget(self.futbox)

        # --- 候选 / 当前自选（等宽双面板，边框与内容严格贴合） ---
        pair = QHBoxLayout()
        pair.setContentsMargins(0, 0, 0, 0)
        pair.setSpacing(14)

        panel_qss = (
            'QFrame#symbolPanel{background:#FFFFFF;border:1px solid #D6DCE6;'
            'border-radius:8px;}'
            'QLabel#panelTitle{color:#2563EB;font-weight:600;padding:0 0 0 2px;}'
            'QListWidget#candList,QListWidget#selList{background:#F8FAFD;'
            'border:none;border-radius:6px;padding:2px 2px;}'
            'QListWidget#candList::item,QListWidget#selList::item{'
            'padding:5px 6px;border-radius:4px;}'
            'QListWidget#candList::item:hover,QListWidget#selList::item:hover{'
            'background:#EEF4FF;}'
            'QListWidget#candList::item:selected,QListWidget#selList::item:selected{'
            'background:#E1ECFF;color:#1D4ED8;}')

        def _panel(title):
            panel = QFrame()
            panel.setObjectName('symbolPanel')
            panel.setStyleSheet(panel_qss)
            pl = QVBoxLayout(panel)
            pl.setContentsMargins(12, 10, 12, 12)
            pl.setSpacing(8)
            t = QLabel(title)
            t.setObjectName('panelTitle')
            pl.addWidget(t)
            return panel, pl

        def _list(name, min_h):
            lw = QListWidget()
            lw.setObjectName(name)
            lw.setFrameShape(QFrame.NoFrame)
            lw.setMinimumHeight(min_h)
            lw.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            return lw

        left, ll = _panel('候选（双击添加）')
        self.cand = _list('candList', 200)
        ll.addWidget(self.cand, 1)
        pair.addWidget(left, 1)

        right, rl = _panel('当前自选（双击移除）')
        self.sel = _list('selList', 160)
        rl.addWidget(self.sel, 1)
        br = QGridLayout()
        br.setHorizontalSpacing(8)
        br.setVerticalSpacing(8)
        self.btn_add = QPushButton('添加 →')
        self.btn_del = QPushButton('← 移除')
        self.btn_up = QPushButton('上移')
        self.btn_down = QPushButton('下移')
        for b in (self.btn_add, self.btn_del, self.btn_up, self.btn_down):
            b.setProperty('compactButton', True)
            b.setProperty('compactMinH', 32)
        br.addWidget(self.btn_add, 0, 0)
        br.addWidget(self.btn_del, 0, 1)
        br.addWidget(self.btn_up, 1, 0)
        br.addWidget(self.btn_down, 1, 1)
        rl.addLayout(br)
        pair.addWidget(right, 1)
        root.addLayout(pair, 1)

        # --- 显示设置（刷新间隔 / 数据源按钮矩阵 / 连通性检测） ---
        opt = QGroupBox('显示设置')
        ol = QVBoxLayout(opt)
        ol.setContentsMargins(14, 14, 14, 14)
        ol.setSpacing(16)

        r_ref = QHBoxLayout()
        r_ref.setSpacing(12)
        r_ref.addWidget(QLabel('刷新间隔(秒)'))
        self.spin = _NoWheelSpinBox()
        self.spin.setRange(1, 600)
        self.spin.setMinimumWidth(88)
        self.spin.setMaximumWidth(110)
        self.spin.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.spin.setValue(int(self.cfg.get('stock_refresh_sec', 5)))
        self.spin.valueChanged.connect(lambda v: self.cfg.set('stock_refresh_sec', int(v)))
        r_ref.addWidget(self.spin)
        self.cb_name = QCheckBox('显示名称')
        self.cb_name.setChecked(bool(self.cfg.get('stock_show_name', True)))
        self.cb_name.toggled.connect(lambda v: self.cfg.set('stock_show_name', bool(v)))
        r_ref.addWidget(self.cb_name)
        self.cb_auto = QCheckBox('行情源不显示时自动切换')
        self.cb_auto.setChecked(bool(self.cfg.get('quote_auto_switch', True)))
        self.cb_auto.toggled.connect(lambda v: self.cfg.set('quote_auto_switch', bool(v)))
        r_ref.addWidget(self.cb_auto)
        r_ref.addStretch()
        ol.addLayout(r_ref)

        sep = QFrame()
        sep.setFixedHeight(1)
        sep.setStyleSheet('background:#E6EAF1;border:none;')
        ol.addWidget(sep)

        cur = str(self.cfg.get('quote_source', 'sina'))
        r_src = QHBoxLayout()
        r_src.setSpacing(16)
        left_col = QVBoxLayout()
        left_col.setSpacing(10)
        lbl_src = QLabel('行情数据源（点击切换）')
        left_col.addWidget(lbl_src)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(10)
        self.source_group = QButtonGroup(self)
        self.source_group.setExclusive(True)
        self.source_buttons = []
        for i, (sid, name, desc) in enumerate(QUOTE_SOURCES):
            b = QPushButton(name)
            b.setObjectName('sourceBtn')
            b.setProperty('sourceId', sid)
            b.setProperty('compactButton', True)
            b.setProperty('compactMinH', 32)
            b.setCheckable(True)
            b.setChecked(sid == cur)
            b.setMinimumWidth(96)
            b.setMinimumHeight(32)
            b.setToolTip('%s：%s' % (name, desc))
            b.clicked.connect(lambda _c=False, s=sid: self._select_source(s))
            self.source_group.addButton(b)
            grid.addWidget(b, i // 4, i % 4)
            self.source_buttons.append(b)
        left_col.addLayout(grid)
        r_src.addLayout(left_col, 1)

        right_col = QVBoxLayout()
        right_col.setAlignment(Qt.AlignVCenter)
        self.btn_probe = QPushButton('检查行情源')
        self.btn_probe.setObjectName('probeBtn')
        self.btn_probe.setProperty('compactButton', True)
        self.btn_probe.setProperty('compactMinH', 46)
        self.btn_probe.setMinimumWidth(132)
        self.btn_probe.setMinimumHeight(46)
        self.btn_probe.clicked.connect(self.probe_sources)
        right_col.addWidget(self.btn_probe)
        r_src.addLayout(right_col)
        ol.addLayout(r_src)

        self.lb_source_desc = QLabel(SOURCE_DESC.get(cur, ''))
        self.lb_source_desc.setProperty('hint', True)
        self.lb_source_desc.setWordWrap(True)
        self.lb_source_desc.setStyleSheet(HINT_QSS)
        ol.addWidget(self.lb_source_desc)
        self.lb_probe = QLabel('点击「检查行情源」可查看全部数据源的连通性与返回耗时。')
        self.lb_probe.setProperty('hint', True)
        self.lb_probe.setWordWrap(True)
        self.lb_probe.setStyleSheet(HINT_QSS)
        ol.addWidget(self.lb_probe)
        root.addWidget(opt)

        # --- 底部操作 ---
        btns = QHBoxLayout()
        btns.addStretch()
        bok = QPushButton('应用并立即生效')
        bok.clicked.connect(self.apply_changes)
        btns.addWidget(bok)
        root.addLayout(btns)

        self.cfg.changed.connect(self._on_cfg)
        self.btn_search.clicked.connect(self.do_search)
        self.edit.returnPressed.connect(self.do_search)
        self.edit.textChanged.connect(self._on_edit_changed)
        self.rb_fut.toggled.connect(self._on_kind)
        self.cb_product.currentIndexChanged.connect(self._load_contracts)
        self.btn_add_contract.clicked.connect(self._add_contract)
        self.btn_add.clicked.connect(self.add_selected)
        self.btn_del.clicked.connect(self.remove_selected)
        self.cand.itemDoubleClicked.connect(lambda _: self.add_selected())
        self.sel.itemDoubleClicked.connect(lambda _: self.remove_selected())
        self.btn_up.clicked.connect(lambda: self._move(-1))
        self.btn_down.clicked.connect(lambda: self._move(1))
        self.btn_up.setToolTip('调整任务栏显示顺序')
        self.btn_down.setToolTip('调整任务栏显示顺序')
        self.reload()
        self.do_search()

    # ---- 品种与联想 ----
    def _kind(self):
        return 'futures' if self.rb_fut.isChecked() else 'stock'

    def _on_kind(self, checked):
        self.futbox.setVisible(bool(checked))
        self.do_search()
        if checked and self.cb_product.currentIndex() > 0:
            self._load_contracts()

    def _on_edit_changed(self, _text):
        self.do_search()

    def do_search(self):
        kw = self.edit.text().strip()
        kind = self._kind()
        self._search_seq += 1
        seq = self._search_seq

        def worker():
            try:
                res = search_symbols(kw, kind)
            except Exception:
                res = []
            self._candidates_ready.emit((seq, res))

        threading.Thread(target=worker, daemon=True).start()

    def _on_ready(self, payload):
        seq, res = payload
        if seq != self._search_seq:
            return
        self._candidates = list(res or [])
        self.cand.clear()
        for s in self._candidates:
            label = '%s  %s' % (s.get('display_code') or s.get('code') or '',
                                s.get('name') or '')
            self.cand.addItem(QListWidgetItem(label.strip()))

    def _load_contracts(self, *_args):
        pref = self.cb_product.currentData()
        self.cb_contract.clear()
        if not pref:
            self.cb_contract.addItem('（请先选品种）', None)
            return
        self.cb_contract.addItem('正在加载具体合约...', None)

        def worker():
            try:
                res = futures_contracts(pref)
            except Exception:
                res = []
            self._contracts_ready.emit(res)

        threading.Thread(target=worker, daemon=True).start()

    def _on_contracts(self, contracts):
        self.cb_contract.clear()
        if not contracts:
            self.cb_contract.addItem('（无可用合约）', None)
            return
        for c in contracts:
            self.cb_contract.addItem(c.get('display_code') or c.get('code'),
                                     c)

    def _add_contract(self):
        s = self.cb_contract.currentData()
        if not isinstance(s, dict):
            return
        syms = self.cfg.get('symbols') or []
        if any(x.get('code') == s.get('code') for x in syms):
            return
        syms.append(dict(s))
        self.cfg.set('symbols', syms)
        self.reload()

    # ---- 自选增删排序 ----
    def reload(self):
        self.sel.clear()
        for s in (self.cfg.get('symbols') or []):
            label = '%s  %s' % (s.get('display_code') or s.get('code') or '',
                                s.get('name') or '')
            self.sel.addItem(QListWidgetItem(label.strip()))

    def add_selected(self):
        row = self.cand.currentRow()
        if row < 0 or row >= len(self._candidates):
            return
        s = dict(self._candidates[row])
        syms = list(self.cfg.get('symbols') or [])
        if any(x.get('code') == s.get('code') for x in syms):
            return
        syms.append(s)
        self.cfg.set('symbols', syms)
        self.reload()

    def remove_selected(self):
        row = self.sel.currentRow()
        syms = list(self.cfg.get('symbols') or [])
        if 0 <= row < len(syms):
            syms.pop(row)
            self.cfg.set('symbols', syms)
            self.reload()

    def _move(self, delta):
        row = self.sel.currentRow()
        syms = list(self.cfg.get('symbols') or [])
        target = row + delta
        if 0 <= row < len(syms) and 0 <= target < len(syms):
            syms[row], syms[target] = syms[target], syms[row]
            self.cfg.set('symbols', syms)
            self.reload()
            self.sel.setCurrentRow(target)

    def apply_changes(self):
        self.cfg.set('stock_refresh_sec', int(self.spin.value()))
        self.cfg.set('stock_show_name', bool(self.cb_name.isChecked()))
        self.cfg.set('quote_auto_switch', bool(self.cb_auto.isChecked()))
        checked = [b.property('sourceId') for b in self.source_buttons
                   if b.isChecked()]
        self.cfg.set('quote_source', checked[0] if checked else 'sina')

    # ---- 行情数据源切换与检测 ----
    def _select_source(self, sid):
        self.cfg.set('quote_source', sid)
        self.lb_source_desc.setText(SOURCE_DESC.get(sid, ''))
        for b in self.source_buttons:
            b.setChecked(b.property('sourceId') == sid)

    def probe_sources(self):
        self.btn_probe.setEnabled(False)
        self.lb_probe.setText('正在检测全部行情源，请稍候...')

        def worker():
            lines = []
            for sid, name, _desc in QUOTE_SOURCES:
                try:
                    ok, msg = probe_source(sid, timeout=3)
                except Exception as e:
                    ok, msg = False, '检测异常：%s' % e
                lines.append(('✓' if ok else '✗', name, msg))
            self._probe_ready.emit(lines)

        threading.Thread(target=worker, daemon=True).start()

    def _on_probe(self, lines):
        self.btn_probe.setEnabled(True)
        parts = ['%s %s：%s' % (mark, name, msg) for mark, name, msg in lines]
        ok_count = sum(1 for mark, _, _ in lines if mark == '✓')
        self.lb_probe.setText('可用 %d / %d：%s' % (
            ok_count, len(lines), '；'.join(parts)))

    def _on_cfg(self, key, value):
        if key == 'symbols':
            self.reload()
        elif key == 'quote_source':
            sid = str(value)
            self.lb_source_desc.setText(SOURCE_DESC.get(sid, ''))
            for b in self.source_buttons:
                b.setChecked(b.property('sourceId') == sid)
