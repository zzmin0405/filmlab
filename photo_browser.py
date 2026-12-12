"""사진 편집과 독립된 폴더 목록과 선별 표시."""

from bisect import bisect_left
from pathlib import Path
import json
import tkinter as tk
from tkinter import ttk

FILTERS = {'전체': None, '선택': 'pick', '제외': 'reject', '미분류': ''}
MARKS = {'pick': '✓', 'reject': '×', '': '○'}


def read_flags(file):
    try:
        data = json.loads(file.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    return {Path(key): value for key, value in data.items() if value in ('pick', 'reject')}


def write_flags(file, flags):
    file.parent.mkdir(parents=True, exist_ok=True)
    temp = file.with_suffix('.pending')
    temp.write_text(json.dumps({str(p): flag for p, flag in flags.items()}, ensure_ascii=False),
                    encoding='utf-8')
    temp.replace(file)


class PhotoBrowser(tk.Frame):
    def __init__(self, parent, app, panel, accent, muted):
        super().__init__(parent, bg=panel, width=204, padx=8, pady=9)
        self.pack_propagate(False)
        self.app = app
        self.visible = []
        self.by_path = {}
        self.picks = set()
        self.filter = tk.StringVar(value='전체')
        self.advance = tk.BooleanVar(value=False)
        self.counts = tk.StringVar()

        header = tk.Frame(self, bg=panel)
        header.pack(fill='x', pady=(0, 7))
        app.label(header, '사진 목록', bold=True, size=10).pack(side='left')
        self.grid_button = ttk.Button(header, text='격자 보기  G', style='Small.TButton',
                                      command=app.open_gallery)
        self.grid_button.pack(side='right')
        bar = tk.Frame(self, bg=panel)
        bar.pack(fill='x', pady=(0, 5))
        for i, name in enumerate(FILTERS):
            bar.columnconfigure(i, weight=1, uniform='filters')
            tk.Radiobutton(bar, text=name, variable=self.filter, value=name, indicatoron=False,
                           command=app.filter_list, selectcolor='#644533', bg='#32363f', fg='#f4f1ec',
                           activebackground='#454a56', activeforeground=accent, bd=0,
                           font=('Malgun Gothic', 9), padx=0, pady=5,
                           highlightthickness=1, highlightbackground=panel,
                           highlightcolor=accent).grid(row=0, column=i, sticky='ew')
        app.label(self, variable=self.counts, fg=muted, size=8).pack(fill='x', pady=(0, 5))

        footer = tk.Frame(self, bg=panel)
        footer.pack(side='bottom', fill='x', pady=(8, 0))
        actions = tk.Frame(footer, bg=panel)
        actions.pack(fill='x')
        self.mark_buttons = []
        for col, (label, flag) in enumerate((('선택 P', 'pick'), ('제외 X', 'reject'), ('해제 U', ''))):
            actions.columnconfigure(col, weight=1, uniform='marks')
            button = ttk.Button(actions, text=label, width=5, style='Small.TButton',
                                command=lambda f=flag: self.mark_current(f))
            button.grid(row=0, column=col, padx=1, sticky='ew')
            self.mark_buttons.append(button)
        tk.Checkbutton(footer, text='표시 후 다음 사진으로', variable=self.advance, bg=panel,
                       fg=muted, activebackground=panel, activeforeground=accent, selectcolor='#34363e',
                       font=('Malgun Gothic', 9), highlightthickness=0).pack(anchor='w', pady=4)
        self.tone_button = ttk.Button(footer, text='선택 사진에 색감 적용', command=app.sync_picks)
        self.tone_button.pack(fill='x', pady=(0, 4))
        self.undo_button = ttk.Button(footer, text='일괄 적용 되돌리기', style='Small.TButton',
                                     command=app.undo_sync)
        self.export_button = ttk.Button(footer, style='Action.TButton', command=app.export_picks)
        self.export_button.pack(fill='x')

        box = tk.Frame(self, bg=panel)
        box.pack(fill='both', expand=True)
        self.tree = ttk.Treeview(box, columns=('mark',), show='tree', selectmode='browse',
                                 style='Film.Treeview')
        self.tree.column('#0', width=143, minwidth=75, stretch=True)
        self.tree.column('mark', width=27, minwidth=24, stretch=False, anchor='center')
        self.tree.tag_configure('pick', foreground='#ffca94')
        self.tree.tag_configure('reject', foreground='#898e99')
        scroll = ttk.Scrollbar(box, command=self.tree.yview)
        scroll.pack(side='right', fill='y')
        def view_range(first, last):
            scroll.set(first, last)
            app.load_visible_tiles(float(first), float(last))
        self.tree.configure(yscrollcommand=view_range)
        self.tree.pack(side='left', fill='both', expand=True)
        self.tree.bind('<<TreeviewSelect>>', app.select)
        self.tree.bind('<Button-1>', self.click_mark)
        self.empty = app.label(box, '해당 사진이 없어요', fg=muted, bg='#1b1d22')
        for key in ('p', 'x', 'u', 'g', 'Left', 'Right'):
            app.root.bind('<KeyPress-'+key+'>', self.shortcut)
        self.update_buttons()

    def set_files(self, files, target):
        self.by_path = {p: i for i, p in enumerate(files)}
        self.picks = {p for p in files if self.app.flags.get(p) == 'pick'}
        self.filter.set('전체')
        self.rebuild(target)

    def rebuild(self, target):
        app = self.app
        flag = FILTERS[self.filter.get()]
        self.visible = [i for i, p in enumerate(app.files)
                        if flag is None or app.flags.get(p, '') == flag]
        self.tree.delete(*self.tree.get_children())
        for i in self.visible:
            self.tree.insert('', 'end', iid=str(i), text=app.files[i].name,
                             image=app.tiles.get(i) or '', **self.row_mark(i))
        self.focus_visible(target)
        self.update_buttons()
        app.load_visible_tiles(*self.tree.yview())

    def focus_visible(self, target):
        if self.visible:
            self.empty.place_forget()
            index = self.by_path.get(target, 0)
            pos = min(bisect_left(self.visible, index), len(self.visible)-1)
            self.focus_row(self.visible[pos])
        else:
            self.empty.place(relx=.5, rely=.45, anchor='center')

    def row_mark(self, i):
        flag = self.app.flags.get(self.app.files[i], '')
        return dict(values=(MARKS[flag],), tags=(flag,) if flag else ())

    def update_marks(self, changed):
        for p in changed:
            if self.app.flags.get(p) == 'pick':
                self.picks.add(p)
            else:
                self.picks.discard(p)
        flag = FILTERS[self.filter.get()]
        for p in changed:
            i = self.by_path[p]
            if flag is None:
                self.tree.item(str(i), **self.row_mark(i))
                continue
            # 연속 선별 중에는 변경한 행만 추가·제거해 스크롤과 썸네일을 유지한다.
            pos = bisect_left(self.visible, i)
            if self.app.flags.get(p, '') == flag:
                self.visible.insert(pos, i)
                self.tree.insert('', pos, iid=str(i), text=p.name,
                                 image=self.app.tiles.get(i) or '', **self.row_mark(i))
            elif self.tree.exists(str(i)):
                self.visible.pop(pos)
                self.tree.delete(str(i))
        if flag is not None:
            self.focus_visible(self.app.source)
            self.app.load_visible_tiles(*self.tree.yview())
        self.update_buttons()

    def update_buttons(self):
        app = self.app
        count = len(self.picks)
        self.counts.set(f'{len(self.visible)} / {len(app.files)}장 표시    ·    선택 {count}장')
        self.grid_button.configure(state='normal' if app.files else 'disabled')
        for button in self.mark_buttons:
            button.configure(state='normal' if self.visible else 'disabled')
        ready = app.linear is not None and count > int(app.source in self.picks)
        self.tone_button.configure(state='normal' if ready else 'disabled')
        self.export_button.configure(text=f'선택 {count}장 내보내기',
                                     state='normal' if count and not app.export_job else 'disabled')
        if app.sync_history:
            self.undo_button.pack(fill='x', before=self.export_button, pady=(0, 4))
        else:
            self.undo_button.pack_forget()

    def focus_row(self, i):
        iid = str(i)
        self.tree.selection_set(iid)
        self.tree.focus(iid)
        self.tree.see(iid)
        self.app.begin(self.app.files[i])

    def click_mark(self, event):
        iid = self.tree.identify_row(event.y)
        if iid and self.tree.identify_column(event.x) == '#1':
            path = self.app.files[int(iid)]
            self.app.set_flags([path], '' if path in self.picks else 'pick')
            return 'break'

    def move(self, step):
        i = self.by_path.get(self.app.source)
        if i is None or not self.tree.exists(str(i)):
            return
        pos = bisect_left(self.visible, i) + step
        if 0 <= pos < len(self.visible):
            self.focus_row(self.visible[pos])

    def mark_current(self, flag):
        path = self.app.source
        if not self.tree.exists(str(self.by_path.get(path))):
            return
        self.app.set_flags([path], flag)
        if self.advance.get() and self.app.source == path:
            self.move(1)

    def shortcut(self, event):
        if event.state & 0x0d or self.app.crop_draft is not None:
            return
        kind = event.widget.winfo_class()
        if kind in ('Entry', 'TEntry', 'TSpinbox', 'TCombobox', 'Text'):
            return
        if event.keysym == 'g':
            self.app.open_gallery()
        elif event.keysym in ('Left', 'Right'):
            if self.app.native_image is not None or kind in ('Scale', 'TScale'):
                return
            self.move(-1 if event.keysym == 'Left' else 1)
        else:
            self.mark_current({'p': 'pick', 'x': 'reject', 'u': ''}[event.keysym])
        return 'break'
