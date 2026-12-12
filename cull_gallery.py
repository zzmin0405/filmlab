"""한 폴더의 원본 미리보기를 보고 사진별 선택 표시를 정리하는 창."""

from collections import Counter, OrderedDict
from concurrent.futures import ThreadPoolExecutor
import tkinter as tk
from tkinter import ttk

from PIL import Image, ImageTk

from engine import photo_tile


BG = '#14161a'
PANEL = '#202329'
EDGE = '#32363f'
FG = '#e9e9ec'
MUTED = '#a4a9b5'
ACCENT = '#e7ab7d'
FILTERS = {'all': '전체', 'pick': '선택', 'reject': '제외', '': '미분류'}
COLORS = {'pick': '#9ddbb7', 'reject': '#f2a6a6', '': MUTED}
COLS, ROWS = 4, 3
PAGE = COLS * ROWS


class CullGallery(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app.root)
        self.app = app
        self.title('FilmLab · 사진 선별')
        self.transient(app.root)
        self.configure(bg=BG, padx=14, pady=10)
        width = min(928, self.winfo_screenwidth()-40)
        height = min(714, self.winfo_screenheight()-85)
        x = max(0, app.root.winfo_rootx() + (app.root.winfo_width()-width)//2)
        y = max(0, app.root.winfo_rooty() + (app.root.winfo_height()-height)//2)
        self.geometry(f'{width}x{height}+{x}+{y}')
        self.minsize(805, 575)
        self.protocol('WM_DELETE_WINDOW', self.destroy)
        self.bind('<KeyPress>', self._key)
        self.mode = 'all'
        self.index = self.anchor = 0
        self.jobs = {}
        self.cache = OrderedDict()
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='FilmLab-cull')
        self.timer = None
        self._layout()
        self._reload(app.source)
        self.grab_set()
        self.focus_set()

    def _layout(self):
        top = tk.Frame(self, bg=BG)
        top.pack(fill='x')
        tk.Label(top, text='사진 선별', bg=BG, fg=FG, font=('Malgun Gothic', 14, 'bold')).pack(side='left')
        tk.Label(top, text='원본 미리보기  ·  제외해도 파일은 남아요', bg=BG, fg=MUTED).pack(side='left', padx=12)
        self.export_button = ttk.Button(top, command=self.export, style='Action.TButton')
        self.export_button.pack(side='right')

        nav = tk.Frame(self, bg=BG)
        nav.pack(fill='x', pady=(9, 4))
        self.filters = {}
        for key in FILTERS:
            button = tk.Button(nav, bg=EDGE, fg=FG, activebackground='#674b3a', activeforeground=FG,
                               relief='flat', bd=0, padx=12, pady=5, cursor='hand2',
                               command=lambda k=key: self.filter_by(k))
            button.pack(side='left', padx=(0, 4))
            self.filters[key] = button
        self.next = ttk.Button(nav, text='다음 ›', style='Small.TButton', command=lambda: self.turn(1))
        self.next.pack(side='right')
        self.page = tk.Label(nav, bg=BG, fg=FG, width=13)
        self.page.pack(side='right')
        self.prev = ttk.Button(nav, text='‹ 이전', style='Small.TButton', command=lambda: self.turn(-1))
        self.prev.pack(side='right')

        grid = tk.Frame(self, bg=BG)
        grid.pack(fill='both', expand=True)
        for x in range(COLS):
            grid.columnconfigure(x, weight=1, uniform='col')
        for y in range(ROWS):
            grid.rowconfigure(y, weight=1, uniform='row')
        self.cards = []
        for i in range(PAGE):
            card = tk.Canvas(grid, bg=PANEL, width=1, height=1, bd=0, highlightthickness=0)
            card.tile = card.tile_key = None
            card.grid(row=i//COLS, column=i%COLS, sticky='nsew', padx=3, pady=3)
            card.bind('<Configure>', lambda e, j=i: self._draw(j))
            card.bind('<Button-1>', lambda e, j=i: self.toggle(j, bool(e.state & 1)))
            # 선별 직후 카드가 이동한 필터에서는 더블클릭으로 다음 사진까지 바뀌지 않게 한다.
            card.bind('<Double-Button-1>', lambda e, j=i: self.toggle(j) if self.mode == 'all' else 'break')
            self.cards.append(card)
        self.empty = tk.Label(grid, bg=BG, fg=MUTED, font=('Malgun Gothic', 11))

        row = tk.Frame(self, bg=BG)
        row.pack(fill='x', pady=(5, 6))
        self.current = tk.Label(row, bg=BG, fg=ACCENT, anchor='w', width=1)
        self.current.pack(side='left', fill='x', expand=True)
        self.all_button = ttk.Button(row, text='이 페이지 전체 선택', style='Small.TButton', command=self.check_page)
        self.all_button.pack(side='right')
        self.clear_button = ttk.Button(row, text='이 페이지 선택 해제', style='Small.TButton', command=self.clear)
        self.clear_button.pack(side='right', padx=5)

        bar = tk.Frame(self, bg=PANEL, padx=9, pady=7)
        bar.pack(fill='x')
        tk.Label(bar, bg=PANEL, fg=FG, text='현재 사진', width=10).pack(side='left')
        self.actions = []
        for flag, hotkey in (('pick', 'P'), ('reject', 'X'), ('', 'U')):
            button = ttk.Button(bar, text=f'{FILTERS[flag]}  {hotkey}', command=lambda f=flag: self.mark(f))
            button.pack(side='left', padx=3)
            self.actions.append(button)
        ttk.Button(bar, text='닫기', command=self.destroy).pack(side='right')
        self.edit_button = ttk.Button(bar, text='현재 사진 편집', command=self.edit)
        self.edit_button.pack(side='right', padx=5)
        tk.Label(self, bg=BG, fg=MUTED, anchor='w', text=(
            '클릭·Space 선택 전환  /  Shift+클릭 범위 선택  /  Ctrl+A 페이지 전체 선택  /  방향키 이동  /  Enter 편집'
        )).pack(fill='x', pady=(6, 0))

    def _reload(self, focus=None, keep_anchor=False):
        files, flags = self.app.files, self.app.flags
        counts = Counter(flags.get(p, '') for p in files)
        counts['all'] = len(files)
        for key, button in self.filters.items():
            button.configure(text=f'{FILTERS[key]}  {counts[key]}',
                             bg='#674b3a' if key == self.mode else EDGE,
                             fg='#fff4e9' if key == self.mode else MUTED)
        self.update_export_button(counts['pick'])
        self.filtered = files if self.mode == 'all' else [p for p in files if flags.get(p, '') == self.mode]
        index = self.index
        if focus is not None and (index >= len(self.filtered) or self.filtered[index] != focus):
            if focus in self.filtered:
                index = self.filtered.index(focus)
        self._show(index, keep_anchor)

    def update_export_button(self, count=None):
        if count is None:
            count = len(self.app.picked_paths())
        busy = getattr(self.app, 'export_job', None) is not None
        self.export_button.configure(text='내보내는 중…' if busy else f'폴더에서 선택한 {count}장 내보내기',
                                     state='normal' if count and not busy else 'disabled')

    def _show(self, index, keep_anchor=False):
        self.index = max(0, min(index, len(self.filtered)-1))
        self.offset = self.index // PAGE * PAGE
        self.visible = self.filtered[self.offset:self.offset+PAGE]
        if not keep_anchor or self.anchor not in range(self.offset, self.offset+len(self.visible)):
            self.anchor = self.index
        pages = (len(self.filtered)+PAGE-1)//PAGE
        self.page.configure(text=f'{self.index//PAGE+1 if pages else 0} / {pages} 쪽')
        self.prev.configure(state='normal' if self.offset else 'disabled')
        self.next.configure(state='normal' if self.offset+PAGE < len(self.filtered) else 'disabled')
        for button in [self.edit_button, self.all_button, *self.actions]:
            button.configure(state='normal' if self.visible else 'disabled')
        any_picks = any(self.app.flags.get(p) == 'pick' for p in self.visible)
        self.clear_button.configure(state='normal' if any_picks else 'disabled')
        if self.visible:
            self.empty.place_forget()
        else:
            self.empty.configure(text=f'{FILTERS[self.mode]} 사진이 없어요.')
            self.empty.place(relx=.5, rely=.5, anchor='center')
        # 이전 페이지에서 작업을 시작한 파일만 끝까지 읽고, 대기 중인 요청은 버린다.
        for path, job in list(self.jobs.items()):
            if path not in self.visible and job.cancel():
                del self.jobs[path]
        for path in self.visible:
            if path in self.cache:
                self.cache.move_to_end(path)
            elif path not in self.jobs:
                self.jobs[path] = self.pool.submit(photo_tile, path, size=(185, 116))
        if self.jobs and self.timer is None:
            self.timer = self.after(30, self._poll)
        self._paint()

    def _poll(self):
        self.timer = None
        for path, job in list(self.jobs.items()):
            if not job.done():
                continue
            del self.jobs[path]
            if path not in self.visible:
                continue
            try:
                image = job.result()
            except Exception:
                image = None
            self.cache[path] = image
            if len(self.cache) > PAGE * 3:
                self.cache.popitem(last=False)
            self._draw(self.visible.index(path))
        if self.jobs:
            self.timer = self.after(35, self._poll)

    def _draw(self, i):
        card = self.cards[i]
        card.delete('all')
        if i >= len(self.visible):
            card.tile = card.tile_key = None
            card.configure(bg=BG, cursor='')
            return
        card.configure(bg=PANEL, cursor='hand2')
        path = self.visible[i]
        flag = self.app.flags.get(path, '')
        checked = flag == 'pick'
        w, h = card.winfo_width(), card.winfo_height()
        image = self.cache.get(path)
        if image is None:
            card.tile = card.tile_key = None
            text = '미리보기 없음' if path in self.cache else '읽는 중…'
            card.create_text(w//2, (h-26)//2, text=text, fill=MUTED)
        else:
            fit = (max(1, min(w-8, image.width)), max(1, min(h-33, image.height)))
            if card.tile_key != (path, fit):
                if fit != image.size:
                    image = image.copy()
                    image.thumbnail(fit, Image.Resampling.BILINEAR)
                card.tile = ImageTk.PhotoImage(image, master=self)
                card.tile_key = (path, fit)
            card.create_image(w//2, (h-26)//2, image=card.tile)
        card.create_rectangle(0, h-27, w, h, fill='#523c2f' if checked else PANEL, outline='')
        card.create_text(10, h-14, anchor='w', text=path.name if len(path.name)<=19 else path.name[:9]+'…'+path.name[-8:],
                         fill=FG, font=('Malgun Gothic', 9))
        if flag:
            card.create_rectangle(w-48, 7, w-7, 29, fill=BG, outline='')
            card.create_text(w-27, 18, text=FILTERS[flag], fill=COLORS[flag], font=('Malgun Gothic', 9, 'bold'))
        card.create_rectangle(8, 8, 26, 26, fill=ACCENT if checked else BG, outline=ACCENT if checked else MUTED)
        if checked:
            card.create_line(12, 17, 16, 21, 23, 13, width=2, fill=BG)
        current = self.index == self.offset+i
        card.create_rectangle(1, 1, w-1, h-1, width=2, outline=ACCENT if current else EDGE)

    def _paint(self):
        for i in range(PAGE):
            self._draw(i)
        name = self.filtered[self.index].name if self.visible else ''
        self.current.configure(text=f'현재  {name[:60]}' if name else '')
        self.focus_set()

    def filter_by(self, mode):
        self.mode = mode
        self.index = 0
        self._reload()

    def turn(self, delta):
        start = self.offset + PAGE * delta
        if 0 <= start < len(self.filtered):
            self._show(start)

    def toggle(self, i, extend=False):
        if not 0 <= i < len(self.visible):
            return
        self.index = self.offset+i
        if extend:
            a, b = sorted((self.anchor, self.index))
            self.mark('pick', self.filtered[a:b+1])
        else:
            self.anchor = self.index
            self.mark('' if self.app.flags.get(self.visible[i]) == 'pick' else 'pick')

    def check_page(self):
        self.mark('pick', self.visible)

    def clear(self):
        self.mark('', [p for p in self.visible if self.app.flags.get(p) == 'pick'])

    def mark(self, flag, targets=None):
        if not self.visible:
            return
        current = self.filtered[self.index]
        targets = [current] if targets is None else targets
        changes = [p for p in targets if self.app.flags.get(p, '') != flag]
        if changes:
            self.app.set_flags(changes, flag)
            self._reload(current, keep_anchor=self.mode == 'all')
        else:
            self._paint()

    def edit(self):
        if self.visible:
            path = self.filtered[self.index]
            self.destroy()
            self.app.go_to_photo(path)

    def export(self):
        if any(self.app.flags.get(p) == 'pick' for p in self.app.files):
            self.destroy()
            self.app.export_picks()

    def _key(self, event):
        key = event.keysym.lower()
        if key in ('space', 'return', 'kp_enter') and event.widget is not self:
            return
        if event.state & 4:
            if key == 'a':
                self.check_page()
            return 'break'
        if key == 'escape':
            self.destroy()
        elif key in ('return', 'kp_enter'):
            self.edit()
        elif key == 'space':
            self.toggle(self.index-self.offset)
        elif key in ('p', 'x', 'u'):
            self.mark({'p': 'pick', 'x': 'reject', 'u': ''}[key])
        elif key in ('prior', 'next'):
            self.turn(1 if key == 'next' else -1)
        elif key in ('left', 'right', 'up', 'down') and self.filtered:
            delta = {'left': -1, 'right': 1, 'up': -COLS, 'down': COLS}[key]
            index = min(len(self.filtered)-1, max(0, self.index+delta))
            if index//PAGE != self.index//PAGE:
                self._show(index)
            else:
                self.index = index
                self._paint()
        else:
            return
        return 'break'

    def destroy(self):
        if self.pool is None:
            return
        if self.timer is not None:
            self.after_cancel(self.timer)
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.pool = None
        self.jobs.clear()
        self.cache.clear()
        for card in self.cards:
            card.tile = None
        self.app.gallery = None
        super().destroy()

    close = destroy
