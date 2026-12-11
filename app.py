import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
import sys
import tkinter as tk
from tkinter import ttk, filedialog, messagebox

import crop_tools as cropper

import numpy as np
from PIL import Image, ImageTk
from engine import (Settings, PRESETS, FUJI_RECIPES, LEICA_LOOKS, EXT, COLORS, NEUTRAL_CURVE, curve_lut,
                    load_linear, fast_preview, reference_lut, render, seed_for, export_one, output_name,
                    ExportOptions, export_geometry, source_dimensions, CROP_RATIOS,
                    OUTPUT_EDGE_LIMIT, RESIZE_FIELDS, geometry_map, apply_geometry, estimate_alignment, guide_adjustment, auto_tone, AUTO_TONE_KEYS, photo_tile)

BG='#14161a'; PANEL='#202329'; EDGE='#32363f'; FG='#e9e9ec'; MUTED='#a4a9b5'; ACCENT='#e7ab7d'
APP_DIR=Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent
SAMPLE=APP_DIR/'Alpine-Lake.png'
LOOK_COPY_KEYS=('look','temp','tint','saturation','mixer','fade','grain','grain_size')
STATE=Path(os.getenv('LOCALAPPDATA',str(Path.home()))) / 'FilmLab' / 'edits.json'
PROFILES={'표준 컬러':'Standard','중립 RAW (기존)':'Neutral'}
EXPORT_MODES={
    '인스타 · 기본 1080':('IG1080',92,'인스타 공식 규격에 맞춰 가로 최대 1080px로 저장해요.'),
    '인스타 · 모바일 고해상도':('IGMobile',92,'가로 최대 1440px. 실제 게시 화질은 계정과 앱에 따라 달라요.'),
    '인스타 · PC 웹 고해상도':('IGWeb',92,'3:2 가로 사진은 2160×1440. 게시 품질을 비교하기 위한 모드예요.'),
    '디시 · 고화소 WebP':('DCWebP',94,'원본 해상도 유지 · 실제 WebP · 최대 20MB. 첨부 후 화질은 사이트에 따라 달라요.'),
    '최대 해상도 JPG':('Original',95,'자른 영역을 리사이즈하지 않고 sRGB JPG로 저장해요.'),
}

SIZE_MODES={'용도 기본값':'Preset','가로 지정':'Width','세로 지정':'Height',
            '긴 변 지정':'Long','최대 가로 × 세로 안에 맞춤':'Fit','정확한 가로 × 세로로 자르기':'Exact'}
JPEG_SAMPLING={'4:4:4 · 색 디테일 우선':0,'4:2:2 · 균형':1,'4:2:0 · 용량 절약':2}

class ExportDialog(tk.Toplevel):
    def __init__(self,app,srcs):
        super().__init__(app.root)
        self.app=app;self.srcs=srcs;self.preview_image=None
        self.title('FilmLab · 내보내기');self.configure(bg=PANEL)
        self.transient(app.root);self.resizable(True,False);self.minsize(525,1)
        self.mode=tk.StringVar(value=next(iter(EXPORT_MODES)))
        self.crop=tk.StringVar(value='편집 비율 유지')
        self.quality=tk.StringVar(value='92')
        self.resize=tk.StringVar(value=next(iter(SIZE_MODES)))
        self.out_width=tk.StringVar(value='2048');self.out_height=tk.StringVar(value='1536')
        self.upscale=tk.BooleanVar(value=False)
        self.jpeg_sampling=tk.StringVar(value=next(iter(JPEG_SAMPLING)))
        self.width_caption=tk.StringVar(value='가로')
        self.traces=[]

        self.sharp=tk.BooleanVar(value=False);self.lossless=tk.BooleanVar(value=False)
        self.path=tk.StringVar(value=str((Path.home()/'Pictures' if srcs[0]==SAMPLE else srcs[0].parent)/'FilmLab 내보내기'))
        self.summary=tk.StringVar();self.note=tk.StringVar()
        try:
            dims=geometry_map(source_dimensions(srcs[0]),app.settings())[1]
            settings=app.settings()
            if len(srcs)==1 and srcs[0]==app.source:
                x,y,r,b=cropper.crop_pixels(dims,settings.crop_box,CROP_RATIOS.get(settings.crop_ratio))
                dims=r-x,b-y
            self.dims=dims
        except (OSError,ValueError,RuntimeError):self.dims=None
        wrap=tk.Frame(self,bg=PANEL,padx=16,pady=13);wrap.pack(fill='both',expand=True)
        app.label(wrap,f'{len(srcs)}장 · {srcs[0].name}',bold=True,size=12).pack(fill='x',pady=(0,8))
        self.canvas=tk.Canvas(wrap,bg='#111216',height=172,highlightthickness=0)
        self.canvas.pack(fill='x',pady=(0,8))
        self.canvas.bind('<Configure>',lambda e:self.refresh())
        self.quick_row=tk.Frame(wrap,bg=PANEL);self.quick_row.pack(fill='x',pady=4)
        quick=((list(EXPORT_MODES)[0],'인스타'),(list(EXPORT_MODES)[3],'디시'),(list(EXPORT_MODES)[4],'최대 해상도'))
        for value,label in quick:
            tk.Radiobutton(self.quick_row,text=label,value=value,variable=self.mode,command=self.change_mode,
                           indicatoron=False,bg=EDGE,fg=FG,selectcolor='#644533',activebackground=EDGE,
                           activeforeground=FG,highlightbackground=PANEL,highlightcolor=ACCENT,
                           highlightthickness=1,takefocus=True,bd=0,pady=7).pack(side='left',fill='x',expand=True,padx=2)
        ratio=tk.Frame(wrap,bg=PANEL);ratio.pack(fill='x',pady=3)
        app.label(ratio,'비율').pack(side='left',padx=(0,10))
        combo=ttk.Combobox(ratio,state='readonly',textvariable=self.crop,values=['편집 비율 유지',*CROP_RATIOS])
        combo.pack(side='right',fill='x',expand=True)
        combo.bind('<<ComboboxSelected>>',lambda e:self.refresh())
        self.crop_combo=combo
        self.details_button=ttk.Button(wrap,text='상세 설정 열기',command=self.toggle_details)
        self.details_button.pack(anchor='w',pady=(5,0))
        self.details=tk.Frame(wrap,bg=PANEL)
        mode_row=tk.Frame(self.details,bg=PANEL);mode_row.pack(fill='x',pady=3)
        app.label(mode_row,'용도').pack(side='left',padx=(0,10))
        combo=ttk.Combobox(mode_row,state='readonly',textvariable=self.mode,values=list(EXPORT_MODES))
        combo.pack(side='right',fill='x',expand=True)
        combo.bind('<<ComboboxSelected>>',self.change_mode)
        size_row=tk.Frame(self.details,bg=PANEL);size_row.pack(fill='x',pady=(6,3))
        app.label(size_row,'픽셀 크기').pack(side='left',padx=(0,8))
        size_combo=ttk.Combobox(size_row,state='readonly',textvariable=self.resize,values=list(SIZE_MODES))
        size_combo.pack(side='right',fill='x',expand=True)
        self.dimension_row=tk.Frame(self.details,bg=PANEL)
        self.width_label=app.label(self.dimension_row,variable=self.width_caption)
        self.width_label.grid(row=0,column=0,padx=(0,4))
        self.width_entry=ttk.Spinbox(self.dimension_row,from_=1,to=OUTPUT_EDGE_LIMIT,textvariable=self.out_width,width=6)
        self.width_entry.grid(row=0,column=1,padx=(0,4))
        self.height_label=app.label(self.dimension_row,'세로')
        self.height_label.grid(row=0,column=2,padx=(5,4))
        self.height_entry=ttk.Spinbox(self.dimension_row,from_=1,to=OUTPUT_EDGE_LIMIT,textvariable=self.out_height,width=6)
        self.height_entry.grid(row=0,column=3,padx=(0,4))
        app.label(self.dimension_row,'px',fg=MUTED).grid(row=0,column=4)
        tk.Checkbutton(self.dimension_row,text='확대 허용',variable=self.upscale,bg=PANEL,fg=FG,
                       activebackground=PANEL,activeforeground=FG,selectcolor=EDGE,
                       highlightbackground=PANEL,highlightcolor=ACCENT).grid(row=0,column=5,padx=(8,0))
        row=tk.Frame(self.details,bg=PANEL);row.pack(fill='x',pady=5)
        self.quality_row=row
        self.quality_label=app.label(row,'JPG 품질 (1–100)')
        self.quality_label.pack(side='left',padx=(0,8))
        self.quality_entry=ttk.Spinbox(row,from_=1,to=100,textvariable=self.quality,width=4)
        self.quality_entry.pack(side='left')
        for label,var in [('약한 출력 선명도',self.sharp),('무손실 WebP',self.lossless)]:
            cb=tk.Checkbutton(row,text=label,variable=var,command=self.refresh,bg=PANEL,fg=FG,
                              activebackground=PANEL,activeforeground=FG,selectcolor=EDGE,
                              highlightbackground=PANEL,highlightcolor=ACCENT)
            cb.pack(side='left',padx=(11,0))
            if var is self.lossless:self.lossless_box=cb
        self.sampling_row=tk.Frame(self.details,bg=PANEL);self.sampling_row.pack(fill='x',pady=(0,4))
        app.label(self.sampling_row,'JPG 색 샘플링').pack(side='left',padx=(0,8))
        ttk.Combobox(self.sampling_row,state='readonly',textvariable=self.jpeg_sampling,
                      values=list(JPEG_SAMPLING)).pack(side='right',fill='x',expand=True)
        app.label(wrap,variable=self.summary,fg=ACCENT,bold=True).pack(fill='x',pady=(5,3))
        tk.Label(wrap,textvariable=self.note,wraplength=480,justify='left',
                 anchor='w',bg=PANEL,fg=MUTED,font=('Malgun Gothic',9)).pack(fill='x',pady=(0,9))
        row=tk.Frame(wrap,bg=PANEL);row.pack(fill='x',pady=4)
        ttk.Entry(row,textvariable=self.path).pack(side='left',fill='x',expand=True)
        ttk.Button(row,text='폴더 선택',command=self.choose_dir).pack(side='right',padx=(6,0))
        actions=tk.Frame(wrap,bg=PANEL);actions.pack(fill='x',pady=(10,0))
        self.render_button=ttk.Button(actions,text='내보내기',style='Action.TButton',command=self.commit)
        self.render_button.pack(side='right')
        ttk.Button(actions,text='취소',command=self.destroy).pack(side='right',padx=(0,6))
        self.bind('<Escape>',lambda e:self.destroy())
        self.change_mode()
        for var in (self.quality,self.out_width,self.out_height,self.resize,self.upscale,self.jpeg_sampling):
            self.traces.append((var,var.trace_add('write',lambda *_:self.refresh())))
        self.grab_set()

    def toggle_details(self):
        if self.details.winfo_manager():
            self.details.pack_forget();self.details_button.configure(text='상세 설정 열기');self.canvas.configure(height=172)
        else:
            self.details.pack(fill='x',after=self.details_button,pady=(4,0))
            self.details_button.configure(text='상세 설정 닫기');self.canvas.configure(height=132)

    def options(self):
        code,_,_=EXPORT_MODES[self.mode.get()]
        crop=self.crop.get()
        kind=SIZE_MODES[self.resize.get()]
        required=RESIZE_FIELDS[kind]
        lossless=code=='DCWebP' and self.lossless.get()
        def parse(var,limit,label):
            try:
                value=int(var.get())
                if 1<=value<=limit:return value
            except ValueError:pass
            raise ValueError(f'{label}에 1–{limit:,} 사이의 정수를 입력하세요.')
        return ExportOptions(code,'Keep' if kind=='Exact' or crop not in CROP_RATIOS else crop,
                             100 if lossless else parse(self.quality,100,'품질'),
                             self.sharp.get(),lossless,kind,
                             parse(self.out_width,OUTPUT_EDGE_LIMIT,'긴 변' if kind=='Long' else '가로') if 'width' in required else 0,
                             parse(self.out_height,OUTPUT_EDGE_LIMIT,'세로') if 'height' in required else 0,
                             self.upscale.get(),JPEG_SAMPLING[self.jpeg_sampling.get()])

    def change_mode(self,_=None):
        self.resize.set(next(iter(SIZE_MODES)))
        self.upscale.set(False)
        self.jpeg_sampling.set(next(iter(JPEG_SAMPLING)))
        self.quality.set(str(EXPORT_MODES[self.mode.get()][1]))
        self.refresh()

    def refresh(self):
        kind=SIZE_MODES[self.resize.get()]
        required=RESIZE_FIELDS[kind]
        self.width_caption.set('긴 변' if kind=='Long' else '가로')
        if required:
            if not self.dimension_row.winfo_manager():self.dimension_row.pack(fill='x',before=self.quality_row,pady=3)
        else:self.dimension_row.pack_forget()
        for k,label,entry in [('width',self.width_label,self.width_entry),('height',self.height_label,self.height_entry)]:
            if k in required:label.grid();entry.grid()
            else:label.grid_remove();entry.grid_remove()
        self.crop_combo.configure(state='disabled' if kind=='Exact' else 'readonly')
        dc=EXPORT_MODES[self.mode.get()][0]=='DCWebP'
        is_lossless=dc and self.lossless.get()
        self.lossless_box.configure(state='normal' if dc else 'disabled')
        self.quality_label.configure(text=('WebP 품질 (1–100)' if dc else 'JPG 품질 (1–100)'))
        self.quality_entry.state(['disabled'] if is_lossless else ['!disabled'])
        if dc:self.sampling_row.pack_forget()
        elif not self.sampling_row.winfo_manager():self.sampling_row.pack(fill='x',pady=(0,4))
        try:
            opts=self.options()
            box,size=export_geometry(self.dims,opts) if self.dims else (None,None)
        except ValueError as err:
            self.render_button.state(['disabled'])
            self.summary.set('설정을 확인해 주세요')
            self.note.set(str(err))
            return
        self.render_button.state(['!disabled'])
        fmt='무손실 WebP' if opts.lossless else f"{'WebP' if dc else 'JPG'} · 품질 {opts.quality}"
        info=EXPORT_MODES[self.mode.get()][2] if kind=='Preset' else ('실제 WebP · 파일당 20MB까지.' if dc else '선택한 크기로 sRGB JPG를 저장해요.')
        if size:
            self.summary.set(f'{size[0]} × {size[1]} px · {fmt} · sRGB'+(' · 첫 파일 기준' if len(self.srcs)>1 else ''))
            if kind=='Exact' or opts.crop!='Keep':info+=' 비율에 맞게 중앙을 잘라요.'
            source_size=(box[2]-box[0],box[3]-box[1])
            if size==source_size:info+=' 리사이즈하지 않아요.'
            elif size[0]>source_size[0] or size[1]>source_size[1]:info+=' 원본보다 확대해요.'
            if opts.mode.startswith('IG') and not .75<=size[0]/size[1]<=1.91:
                info+=' 이 비율은 인스타에서 잘릴 수 있어요.'
        else:self.summary.set(fmt)
        if len(self.srcs)>1:info+=' 개별 구도는 복사하지 않아요.'
        self.note.set(info)
        c=self.canvas;c.delete('all')
        photo=self.app.display_photo(self.app.after) if len(self.srcs)==1 else None
        w,h=c.winfo_width(),c.winfo_height()
        if w<20:return
        if photo is None:
            c.create_text(w/2,h/2,text='선택한 파일은 같은 규격으로 일괄 저장돼요.',fill=MUTED)
            return
        # Preview uses the same crop, but must not apply the upscaling constraint to its reduced pixels.
        if kind=='Exact':
            pw,ph=photo.size
            if self.dims and box:
                sw,sh=self.dims
                preview_box=tuple(round(v*(pw/sw if j%2==0 else ph/sh)) for j,v in enumerate(box))
                if preview_box[2]>preview_box[0] and preview_box[3]>preview_box[1]:
                    photo=photo.crop(preview_box)
            im=photo.copy()
        else:
            im=photo.crop(export_geometry(photo.size,replace(opts,resize='Preset'))[0]) if opts.crop!='Keep' else photo.copy()
        im.thumbnail((w-16,h-8),Image.Resampling.LANCZOS)
        iw,ih=im.size;left,top=(w-iw)//2,(h-ih)//2
        self.preview_image=ImageTk.PhotoImage(im)
        c.create_image(left,top,image=self.preview_image,anchor='nw')

    def choose_dir(self):
        p=filedialog.askdirectory(parent=self,title='내보낼 폴더 선택',initialdir=self.srcs[0].parent)
        if p:self.path.set(p)

    def commit(self):
        try:
            opts=self.options()
            if self.dims:export_geometry(self.dims,opts)
        except ValueError:
            self.refresh();return
        text=self.path.get().strip().strip('"')
        if not text:
            messagebox.showinfo('저장 폴더','저장할 폴더를 선택하세요.',parent=self);return
        folder=Path(text).expanduser()
        try:folder.mkdir(parents=True,exist_ok=True)
        except OSError as e:
            messagebox.showerror('폴더를 열 수 없어요',str(e),parent=self);return
        self.destroy()
        self.app.begin_export(self.srcs,folder,opts)

    def destroy(self):
        # Release Tk-managed objects on the UI thread, before an export worker can trigger GC.
        try:self.grab_release()
        except tk.TclError:pass
        for var,token in self.traces:var.trace_remove('write',token)
        self.traces.clear()
        super().destroy()
        if self.app.export_dialog is self:self.app.export_dialog=None
        self.preview_image=None
        for name in ('mode','crop','quality','sharp','lossless','path','summary','note','resize','out_width','out_height','upscale','jpeg_sampling','width_caption'):
            setattr(self,name,None)
SLIDERS=[
    ('기본 현상',[('exposure','노출',-3,3,.05),('contrast','대비',-75,75,1),('highlights','밝은 영역',-100,100,1),('shadows','어두운 영역',-100,100,1),('whites','흰색 계열',-100,100,1),('blacks','검정 계열',-100,100,1)]),
    ('색',[('temp','색온도',-100,100,1),('tint','색조',-100,100,1),('saturation','채도',-100,75,1)]),
    ('필름 질감',[('texture','텍스처',-60,60,1),('clarity','부분 대비',-60,60,1),('fade','암부 페이드',0,40,1),('softness','부드러움',0,70,1),('grain','그레인',0,80,1),('grain_size','입자 크기',0,100,1)]),
]

class ClickScale(tk.Scale):
    def __init__(self, master, reset, **kwargs):
        super().__init__(master, **kwargs)
        self._reset = reset
        self._first_on_thumb = False
        self._offset = 0
        self.bind('<ButtonPress-1>', self._first_press)
        self.bind('<Double-Button-1>', self._double_press)
        self.bind('<Triple-Button-1>', self._repeat_press)
        self.bind('<B1-Motion>', self._move)
        self.bind('<ButtonRelease-1>', lambda _: 'break')

    def _on_thumb(self, event):
        return self.identify(event.x, event.y) == 'slider'

    def _set_x(self, x):
        lo, hi = float(self.cget('from')), float(self.cget('to'))
        x0, _ = self.coords(lo)
        x1, _ = self.coords(hi)
        if x1 != x0:
            t = max(0.0, min(1.0, (x-x0)/(x1-x0)))
            self.set(lo+(hi-lo)*t)

    def _place(self, event, on_thumb):
        self.focus_set()
        if on_thumb:
            center, _ = self.coords()
            self._offset = event.x-center
        else:
            self._offset = 0
            self._set_x(event.x)
        return 'break'

    def _first_press(self,event):
        self._first_on_thumb = self._on_thumb(event)
        return self._place(event,self._first_on_thumb)

    def _double_press(self,event):
        on_thumb = self._on_thumb(event)
        if self._first_on_thumb and on_thumb:
            self._reset()
            self._offset = 0
            self._first_on_thumb = False
            return 'break'
        self._first_on_thumb = False
        return self._place(event,on_thumb)

    def _repeat_press(self,event):
        self._first_on_thumb = False
        return self._place(event,self._on_thumb(event))

    def _move(self,event):
        self._first_on_thumb = False
        self._set_x(event.x-self._offset)
        return 'break'

class App:
    def __init__(self, root):
        self.root=root
        root.title('FilmLab · 로컬 RAW 편집기')
        root.geometry('1320x860')
        root.minsize(940,710)
        root.configure(bg=BG)
        self.source=None; self.files=[]; self.linear=None; self.proxy=None; self.before=None; self.after=None
        self.tone=None;self.baselines={}
        self.shown_rev=-1; self.after_fast=False; self.shown_tier=-1
        self.look='None'; self.serial=0; self.rev=0; self.pending=None; self.load_job=None
        self.paint_job=None; self.export_job=None; self.save_timer=None; self.render_timer=None
        self.display_images=[]; self.drag_point=None; self.pan=(.5,.5)
        self.native_pool=ThreadPoolExecutor(1);self.native_job=None;self.native_image=None
        self.native_request=None;self.native_pan=(0,0);self.native_drag=None
        self.align_job=None;self.guide_mode=None;self.guide_start=None
        self.export_dialog=None;self.auto_job=None;self.auto_previous=None;self.auto_preview=False;self.auto_marks=set()
        self.tone_clipboard=None;self.last_output=None;self.look_job=None;self.look_images=[];self.look_tile_key=None
        self.timeline=[];self.forward=[];self.history_timer=None;self.history_key=None
        self.thumbnail_pool=ThreadPoolExecutor(2);self.thumb_jobs={};self.tiles={};self.tile_seq=0
        self.wipe_ratio=.50;self.wipe_drag=False
        self.crop_box=cropper.FULL;self.crop_ratio='Free'
        self.crop_draft=None;self.crop_drag=None;self.crop_cache={};self.crop_prev_view='after'
        self.crop_choice=tk.StringVar(value='자유')
        self.grid_lines=tk.BooleanVar(value=True);self.alignment_tip=tk.StringVar()
        self.decode_pool=ThreadPoolExecutor(1); self.view_pool=ThreadPoolExecutor(1); self.export_pool=ThreadPoolExecutor(1)
        self.silent=False
        self.status=tk.StringVar(value='폴더를 열거나 사진을 선택하세요. 모든 보정은 PC에서만 처리돼요.')
        self.title=tk.StringVar(value='사진을 열어보세요')
        self.view=tk.StringVar(value='after'); self.zoom=1.0
        self.zoom_text=tk.StringVar(value='100% 맞춤')
        self.recipe=tk.StringVar()
        self.leica=tk.StringVar()
        self.profile=tk.StringVar(value='표준 컬러')
        self.mixer={};self.curve=list(NEUTRAL_CURVE);self.curve_point=None
        self.mix_color=tk.StringVar(value='초록');self.mix_vars=[];self.mix_values=[]
        self.editor_mode=tk.StringVar(value='기본')
        self.vars={}; self.vals={}; self.sliders={};self.value_labels={}
        try: self.edits=json.loads(STATE.read_text(encoding='utf-8'))
        except (ValueError,OSError): self.edits={}
        if not isinstance(self.edits,dict): self.edits={}
        self.style(); self.layout()
        root.after(24,self.poll)
        root.protocol('WM_DELETE_WINDOW',self.close)
        root.bind('<Control-o>',lambda e:self.open_file())
        root.bind('<Control-e>',lambda e:self.export_current())
        root.bind('<Control-z>',lambda e:self.undo_edit())
        root.bind('<Control-y>',lambda e:self.redo_edit())
        root.bind('<Key-b>',lambda e:self.flip())
        root.bind('<Control-Shift-C>',lambda e:self.copy_look())
        root.bind('<Control-Shift-V>',lambda e:self.paste_look())

    def style(self):
        style=ttk.Style(self.root); style.theme_use('clam')
        style.configure('.', font=('Malgun Gothic', 9), background=PANEL, foreground=FG)
        style.configure('TButton',background=EDGE,foreground=FG,borderwidth=0,padding=(12,8),focuscolor=PANEL)
        style.map('TButton',background=[('active','#454a56'),('disabled','#282b31')])
        style.configure('Action.TButton',background=ACCENT,foreground='#1d1714')
        style.map('Action.TButton',background=[('active','#fac497'),('disabled','#706354')])
        style.configure('TCombobox',fieldbackground='#292c34',background=EDGE,foreground=FG,arrowcolor=FG,
                        bordercolor='#505661',lightcolor='#505661',darkcolor='#505661',padding=(5,3))
        style.map('TCombobox',fieldbackground=[('readonly','#292c34')],foreground=[('readonly',FG)],
                  selectbackground=[('readonly','#292c34')],selectforeground=[('readonly',FG)],
                  bordercolor=[('focus',ACCENT)],lightcolor=[('focus',ACCENT)],darkcolor=[('focus',ACCENT)])
        for name in ('TEntry','TSpinbox'):
            style.configure(name,fieldbackground='#292c34',foreground=FG,background=EDGE,arrowcolor=FG,
                            bordercolor='#505661',lightcolor='#505661',darkcolor='#505661',padding=(5,3))
            style.map(name,bordercolor=[('focus',ACCENT)],lightcolor=[('focus',ACCENT)],
                      darkcolor=[('focus',ACCENT)],fieldbackground=[('disabled','#272a30')],
                      foreground=[('disabled',MUTED)])
        # The dropdown is a separate Tk listbox, not part of the ttk field.
        for option,value in [('background','#292c34'),('foreground',FG),
                             ('selectBackground','#79543e'),('selectForeground','#fff6ee')]:
            self.root.option_add('*TCombobox*Listbox.'+option,value)
        style.configure('TButton',focusthickness=2,focuscolor=ACCENT)
        style.configure('Action.TButton',focuscolor='#42291c')
        style.configure('TSeparator',background=EDGE)
        style.configure('TScrollbar',background=EDGE,troughcolor=PANEL)
        style.configure('Film.Treeview',background='#1b1d22',fieldbackground='#1b1d22',foreground=FG,
                        borderwidth=0,rowheight=43,font=('Malgun Gothic',9))
        style.map('Film.Treeview',background=[('selected','#674b3a')],foreground=[('selected','#fff4e9')])

    def label(self, where, text=None, variable=None, fg=FG, size=9, bold=False, bg=PANEL):
        return tk.Label(where,text=text,textvariable=variable,bg=bg,fg=fg,
                        font=('Malgun Gothic',size,'bold' if bold else 'normal'),anchor='w',bd=0)

    def layout(self):
        bar=tk.Frame(self.root,bg=PANEL,padx=14,pady=9); bar.pack(side='top',fill='x')
        self.label(bar,'FilmLab',fg=ACCENT,size=16,bold=True).pack(side='left',padx=(0,18))
        for text,fn in [('폴더 열기',self.open_folder),('사진 열기',self.open_file)]:
            ttk.Button(bar,text=text,command=fn).pack(side='left',padx=3)
        self.undo_btn=ttk.Button(bar,text='↶',width=2,command=self.undo_edit)
        self.redo_btn=ttk.Button(bar,text='↷',width=2,command=self.redo_edit)
        self.undo_btn.pack(side='left',padx=(8,2));self.redo_btn.pack(side='left')
        self.history_buttons()
        self.crop_button=ttk.Button(bar,text='구도 자르기',command=self.start_crop)
        self.crop_button.pack(side='left',padx=(7,0))
        self.native_button=ttk.Button(bar,text='1:1 픽셀',command=self.toggle_native)
        self.native_button.pack(side='left',padx=(4,0))
        self.save_button=ttk.Button(bar,text='내보내기',style='Action.TButton',command=self.export_current)
        self.save_button.pack(side='right',padx=(7,0))
        self.batch_button=ttk.Button(bar,text='일괄 내보내기',command=self.export_batch)
        self.batch_button.pack(side='right')
        self.label(bar,variable=self.title,bold=True).pack(side='left',padx=14)
        bottom=tk.Frame(self.root,bg=PANEL,padx=13,pady=7);bottom.pack(side='bottom',fill='x')
        self.folder_button=ttk.Button(bottom,text='저장 폴더 열기',command=self.open_output_folder)
        self.label(bottom,variable=self.status,fg=MUTED).pack(side='left')
        body=tk.Frame(self.root,bg=BG);body.pack(fill='both',expand=True)
        left=tk.Frame(body,bg=PANEL,width=166,padx=8,pady=10);left.pack(side='left',fill='y');left.pack_propagate(False)
        self.label(left,'사진 목록',bold=True).pack(fill='x',pady=(0,8))
        filebox=tk.Frame(left,bg=PANEL);filebox.pack(fill='both',expand=True)
        self.list=ttk.Treeview(filebox,show='tree',selectmode='browse',style='Film.Treeview')
        self.list.column('#0',width=148,minwidth=110,stretch=True)
        scroll=ttk.Scrollbar(filebox,command=self.list.yview);scroll.pack(side='right',fill='y')
        def view_range(first,last):
            scroll.set(first,last)
            self.load_visible_tiles(float(first),float(last))
        self.list.configure(yscrollcommand=view_range);self.list.pack(side='left',fill='both',expand=True)
        self.list.bind('<<TreeviewSelect>>',self.select)
        right=tk.Frame(body,bg=PANEL,width=273);right.pack(side='right',fill='y');right.pack_propagate(False)
        top=tk.Frame(right,bg=PANEL,padx=9,pady=7);top.pack(fill='x')
        for name,tab in (('기본','기본'),('필름','필름'),('색상 믹서','색 믹서'),('톤 커브','커브'),('기하','기하')):
            tk.Radiobutton(top,text=tab,value=name,variable=self.editor_mode,command=self.switch_editor,
                           selectcolor='#644533',bg=EDGE,fg=FG,activebackground=EDGE,activeforeground=ACCENT,
                           indicatoron=False,bd=0,padx=6,pady=6,takefocus=True,highlightthickness=1,
                           highlightcolor=ACCENT,highlightbackground=PANEL).pack(side='left',padx=(0,2))
        controls=tk.Canvas(right,background=PANEL,highlightthickness=0);self.controls=controls
        rs=ttk.Scrollbar(right,command=controls.yview);rs.pack(side='right',fill='y')
        controls.configure(yscrollcommand=rs.set);controls.pack(fill='both',expand=True)
        panel=tk.Frame(controls,bg=PANEL,padx=13,pady=10)
        win=controls.create_window((0,0),window=panel,anchor='nw');self.controls_win=win
        controls.bind('<Configure>',lambda e:controls.itemconfigure(win,width=e.width))
        def wheel(e): controls.yview_scroll(-int(e.delta/120)*2,'units')
        self.label(panel,'톤 · RGB 히스토그램',bold=True).pack(fill='x')
        self.hist=tk.Canvas(panel,height=53,bg='#16181d',highlightthickness=0);self.hist.pack(fill='x',pady=(5,10))
        auto_row=tk.Frame(panel,bg=PANEL);auto_row.pack(fill='x',pady=(0,8))
        self.auto_tone_button=ttk.Button(auto_row,text='자동 보정',style='Action.TButton',command=self.auto_adjust)
        self.auto_tone_button.pack(side='left',fill='x',expand=True,padx=(0,5))
        self.undo_auto_button=ttk.Button(auto_row,text='자동 되돌리기',command=self.undo_auto)
        self.undo_auto_button.pack(side='right')
        self.undo_auto_button.state(['disabled'])
        self.auto_compare_button=ttk.Button(panel,text='자동 적용 전 보기',command=self.toggle_auto_preview)
        self.auto_compare_button.pack(fill='x',pady=(0,8))
        self.auto_compare_button.state(['disabled'])
        self.auto_badge=tk.StringVar(value='')
        self.label(panel,variable=self.auto_badge,fg=ACCENT).pack(fill='x')
        film=tk.Frame(controls,bg=PANEL,padx=13,pady=10)
        self.label(film,'필름 룩',bold=True,size=12).pack(fill='x',pady=(0,3))
        self.label(film,'현재 사진으로 룩을 미리 보고 고르세요.',fg=MUTED,size=8).pack(fill='x',pady=(0,8))
        self.label(film,'기본 프로필',bold=True).pack(fill='x')
        self.profiles=ttk.Combobox(film,state='readonly',textvariable=self.profile,values=list(PROFILES))
        self.profiles.pack(fill='x',pady=(3,9))
        self.profiles.bind('<<ComboboxSelected>>',self.profile_changed)
        self.label(film,'필름 프리셋',bold=True).pack(fill='x')
        presets=tk.Frame(film,bg=PANEL);presets.pack(fill='x',pady=(4,6))
        self.look_buttons=[]
        for i,name in enumerate(PRESETS):
            button=ttk.Button(presets,text=name,compound='top',command=lambda p=name:self.preset(p))
            button.grid(row=i//2,column=i%2,sticky='ew',padx=2,pady=2)
            self.look_buttons.append(button)
        presets.columnconfigure(0,weight=1); presets.columnconfigure(1,weight=1)
        self.label(film,'공개 후지 레시피 · RAW용 근사',fg=MUTED,bold=True).pack(fill='x',pady=(4,3))
        self.recipes=ttk.Combobox(film,state='readonly',textvariable=self.recipe,values=list(FUJI_RECIPES))
        self.recipes.pack(fill='x',pady=(0,5))
        self.recipes.bind('<<ComboboxSelected>>',lambda e:self.preset(self.recipe.get()))
        self.label(film,'라이카 Look 참고 · RAW용 근사',fg=MUTED,bold=True).pack(fill='x',pady=(4,3))
        self.leica_looks=ttk.Combobox(film,state='readonly',textvariable=self.leica,values=list(LEICA_LOOKS))
        self.leica_looks.pack(fill='x',pady=(0,5))
        self.leica_looks.bind('<<ComboboxSelected>>',lambda e:self.preset(self.leica.get()))
        transfer=tk.Frame(film,bg=PANEL);transfer.pack(fill='x',pady=(8,2))
        ttk.Button(transfer,text='톤 복사',command=self.copy_look).pack(side='left',fill='x',expand=True,padx=(0,4))
        ttk.Button(transfer,text='톤 붙여넣기',command=self.paste_look).pack(side='left',fill='x',expand=True)
        self.label(film,'노출·크롭은 옮기지 않아요.',fg=MUTED,size=8).pack(fill='x')
        for name,entries in SLIDERS:
            self.label(panel,name,fg=ACCENT,bold=True).pack(fill='x',pady=(6,2))
            for key,txt,lo,hi,res in entries:
                row=tk.Frame(panel,bg=PANEL);row.pack(fill='x')
                self.label(row,txt,fg=MUTED).pack(side='left')
                self.vals[key]=tk.StringVar()
                text=self.label(row,variable=self.vals[key]);text.pack(side='right');self.value_labels[key]=text
                self.vars[key]=tk.DoubleVar(value=getattr(Settings(),key))
                slider=ClickScale(panel,reset=lambda k=key:self.reset_slider(k),
                                variable=self.vars[key],from_=lo,to=hi,resolution=res,orient='horizontal',
                                showvalue=False,sliderlength=14,width=9,borderwidth=0,highlightthickness=0,
                                troughcolor='#383b45',activebackground=ACCENT,bg=PANEL,
                                command=lambda v,k=key:self.changed(k))
                slider.pack(fill='x',pady=(0,3));self.sliders[key]=slider
                self.show_value(key)
        hsl=tk.Frame(controls,bg=PANEL,padx=13,pady=10)
        self.label(hsl,'색상 믹서 · HSL',bold=True,size=12).pack(fill='x')
        self.label(hsl,'사진의 특정 색만 골라 조절',fg=MUTED).pack(fill='x',pady=(2,12))
        self.color_choice=ttk.Combobox(hsl,state='readonly',textvariable=self.mix_color,values=list(COLORS))
        self.color_choice.pack(fill='x',pady=(0,13))
        self.color_choice.bind('<<ComboboxSelected>>',lambda e:self.sync_mixer())
        for i,txt in enumerate(('색조','채도','밝기')):
            row=tk.Frame(hsl,bg=PANEL);row.pack(fill='x')
            self.label(row,txt,fg=MUTED).pack(side='left')
            value=tk.StringVar(value='0');self.mix_values.append(value)
            self.label(row,variable=value).pack(side='right')
            v=tk.DoubleVar();self.mix_vars.append(v)
            ClickScale(hsl,reset=lambda j=i:self.reset_mix(j),variable=v,from_=-100,to=100,resolution=1,
                       orient='horizontal',showvalue=False,sliderlength=14,width=9,borderwidth=0,
                       highlightthickness=0,troughcolor='#383b45',activebackground=ACCENT,bg=PANEL,
                       command=lambda val,j=i:self.mix_changed(j)).pack(fill='x',pady=(0,8))
        ttk.Button(hsl,text='색상 믹서 초기화',command=self.reset_mixer).pack(fill='x',pady=(6,0))
        curves=tk.Frame(controls,bg=PANEL,padx=13,pady=10)
        self.label(curves,'RGB 톤 커브',bold=True,size=12).pack(fill='x')
        self.label(curves,'아래부터 검정 · 그림자 · 중간톤 · 밝은톤 · 흰색',fg=MUTED,size=8).pack(fill='x',pady=(2,10))
        self.graph=tk.Canvas(curves,bg='#17191d',height=212,highlightthickness=0)
        self.graph.pack(fill='x')
        self.graph.bind('<Configure>',lambda e:self.draw_curve())
        self.graph.bind('<ButtonPress-1>',self.curve_press)
        self.graph.bind('<B1-Motion>',self.curve_move)
        self.graph.bind('<ButtonRelease-1>',lambda e:setattr(self,'curve_point',None))
        tk.Label(curves,text='점을 위로 올리면 밝아지고, 아래로 내리면 어두워져요.',wraplength=205,
                 justify='left',anchor='w',bg=PANEL,fg=MUTED,font=('Malgun Gothic',9)).pack(fill='x',pady=8)
        ttk.Button(curves,text='톤 커브 초기화',command=self.reset_curve).pack(fill='x')
        geom=tk.Frame(controls,bg=PANEL,padx=13,pady=10)
        self.label(geom,'수직·수평 보정',bold=True,size=12).pack(fill='x',pady=(0,7))
        self.auto_align_button=ttk.Button(geom,text='자동 기울기',command=self.auto_alignment)
        self.auto_align_button.pack(fill='x',pady=(0,4))
        row=tk.Frame(geom,bg=PANEL);row.pack(fill='x',pady=(0,6))
        ttk.Button(row,text='수평 기준선',command=lambda:self.arm_guide('Horizontal')).pack(side='left',fill='x',expand=True,padx=(0,3))
        ttk.Button(row,text='수직 기준선',command=lambda:self.arm_guide('Vertical')).pack(side='left',fill='x',expand=True)
        self.alignment_tip.set('기준선을 고른 뒤 사진의 지붕선·기둥을 따라 드래그하세요.')
        tk.Label(geom,textvariable=self.alignment_tip,wraplength=215,justify='left',anchor='w',
                 bg=PANEL,fg=MUTED,font=('Malgun Gothic',9)).pack(fill='x',pady=(0,10))
        for key,txt,lo,hi,res in [('rotation','회전 각도',-45,45,.05),
                                  ('vertical','수직 원근',-50,50,1),('horizontal','수평 원근',-50,50,1)]:
            row=tk.Frame(geom,bg=PANEL);row.pack(fill='x')
            self.label(row,txt,fg=MUTED).pack(side='left')
            self.vals[key]=tk.StringVar();self.label(row,variable=self.vals[key]).pack(side='right')
            self.vars[key]=tk.DoubleVar(value=0)
            slider=ClickScale(geom,reset=lambda k=key:self.reset_slider(k),variable=self.vars[key],
                              from_=lo,to=hi,resolution=res,orient='horizontal',showvalue=False,
                              sliderlength=14,width=9,borderwidth=0,highlightthickness=0,
                              troughcolor='#383b45',activebackground=ACCENT,bg=PANEL,
                              command=lambda n,k=key:self.changed(k))
            slider.pack(fill='x',pady=(0,6));self.sliders[key]=slider;self.show_value(key)
        tk.Checkbutton(geom,text='격자 보기',variable=self.grid_lines,command=self.draw,
                       bg=PANEL,fg=FG,activebackground=PANEL,activeforeground=FG,selectcolor=EDGE).pack(anchor='w')
        ttk.Button(geom,text='기하 보정 초기화',command=self.reset_geometry).pack(fill='x',pady=(4,6))
        self.label(geom,'보정 후 가장자리 빈 영역은 자동으로 잘라요.',fg=MUTED,size=8).pack(fill='x')
        self.control_panels={'기본':panel,'필름':film,'색상 믹서':hsl,'톤 커브':curves,'기하':geom}
        def bind_scroll(parent):
            parent.bind('<MouseWheel>',wheel,add='+')
            for child in parent.winfo_children():
                bind_scroll(child)
        controls.bind('<MouseWheel>',wheel,add='+')
        for section in self.control_panels.values():
            section.bind('<Configure>',lambda e:controls.configure(scrollregion=controls.bbox('all')))
            bind_scroll(section)
        middle=tk.Frame(body,bg=BG);middle.pack(side='left',fill='both',expand=True)
        modes=tk.Frame(middle,bg=BG,padx=11,pady=8);modes.pack(side='bottom',fill='x')
        for key,txt in [('after','보정'),('before','기본 현상'),('split','나란히'),('wipe','비교 슬라이더')]:
            tk.Radiobutton(modes,text=txt,value=key,variable=self.view,command=self.select_view,
                           selectcolor='#644533',bg=BG,fg=FG,activebackground=BG,activeforeground=ACCENT,
                           indicatoron=False,bd=0,padx=10,pady=6).pack(side='left',padx=(0,4))
        ttk.Button(modes,text='화면 맞춤',command=self.reset_zoom).pack(side='right')
        self.label(modes,variable=self.zoom_text,fg=MUTED,bg=BG).pack(side='right',padx=10)
        self.crop_bar=tk.Frame(middle,bg=PANEL,padx=10,pady=5)
        self.label(self.crop_bar,'구도',bold=True).pack(side='left',padx=(0,8))
        ratio=ttk.Combobox(self.crop_bar,state='readonly',width=7,textvariable=self.crop_choice,values=('자유',*CROP_RATIOS))
        ratio.pack(side='left');ratio.bind('<<ComboboxSelected>>',self.choose_crop_ratio)
        ttk.Button(self.crop_bar,text='전체 복원',command=self.reset_crop_draft).pack(side='left',padx=5)
        ttk.Button(self.crop_bar,text='적용',style='Action.TButton',command=self.accept_crop).pack(side='right')
        ttk.Button(self.crop_bar,text='취소',command=self.cancel_crop).pack(side='right',padx=5)
        self.canvas=tk.Canvas(middle,bg='#101115',highlightthickness=0);self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.bind('<ButtonPress-1>',self.drag_begin)
        self.canvas.bind('<B1-Motion>',self.drag)
        self.canvas.bind('<ButtonRelease-1>',self.drag_end)
        self.canvas.bind('<MouseWheel>',self.wheel_zoom)
        self.canvas.bind('<Escape>',lambda e:self.cancel_crop() if self.crop_draft is not None else self.escape_native())
        self.canvas.bind('<Return>',lambda e:self.accept_crop())
        for key,x,y in [('Left',-80,0),('Right',80,0),('Up',0,-80),('Down',0,80)]:
            self.canvas.bind('<'+key+'>',lambda e,dx=x,dy=y:self.pan_native(dx,dy))
        self.empty_actions=tk.Frame(self.canvas,bg='#101115')
        ttk.Button(self.empty_actions,text='사진 열기',style='Action.TButton',command=self.open_file).pack(side='left',padx=4)
        self.sample_btn=ttk.Button(self.empty_actions,text='샘플로 시작',command=self.open_sample)
        self.sample_btn.pack(side='left',padx=4)
        self.edit_state(False)

    @staticmethod
    def render_native(source,s):
        w,h=source_dimensions(source)
        if w*h>45_000_000:
            raise ValueError('4,500만 화소보다 큰 파일은 화면 맞춤으로 확인하세요.')
        tone=reference_lut(source) if s.profile=='Standard' else None
        full=apply_geometry(load_linear(source),s)
        h,w=full.shape[:2]
        x,y,r,b=cropper.crop_pixels((w,h),s.crop_box,CROP_RATIOS.get(s.crop_ratio))
        return Image.fromarray(render(full[y:b,x:r],s,seed_for(source),tone,aligned=True))

    def toggle_native(self):
        if self.native_image is not None or self.native_request is not None:
            return self.escape_native()
        if self.linear is None or self.crop_draft is not None:return
        if self.native_job and not self.native_job.done():
            self.status.set('이전 요청을 정리 중이에요. 잠시 뒤 다시 눌러주세요.');return
        if self.auto_preview:self.toggle_auto_preview()
        self.guide_mode=self.guide_start=None
        self.view.set('after')
        self.native_request=(self.serial,self.rev)
        self.native_button.configure(text='1:1 준비 취소')
        self.native_job=self.native_pool.submit(self.render_native,self.source,self.settings())
        self.status.set('1:1 실제 픽셀을 준비하는 중…')

    def drop_native(self):
        if self.native_request is None and self.native_image is None:return
        self.native_request=self.native_image=self.native_drag=None
        if self.native_job:self.native_job.cancel()
        self.native_button.configure(text='1:1 픽셀')

    def escape_native(self):
        if self.native_request is None and self.native_image is None:return
        self.drop_native();self.draw()
        self.status.set('일반 미리보기로 돌아왔어요.')
        return 'break'

    def native_box(self,w,h):
        iw,ih=self.native_image.size
        dw,dh=min(iw,max(1,w-16)),min(ih,max(1,h-16))
        x,y=self.native_pan
        x,y=max(0,min(iw-dw,round(x))),max(0,min(ih-dh,round(y)))
        return x,y,x+dw,y+dh

    def draw_native(self,w,h):
        box=self.native_box(w,h)
        self.native_pan=box[:2]
        crop=self.native_image.crop(box)
        im=ImageTk.PhotoImage(crop);self.display_images.append(im)
        self.canvas.create_image((w-crop.width)//2,(h-crop.height)//2,image=im,anchor='nw')
        self.canvas.create_rectangle(13,12,160,37,fill=PANEL,outline='')
        self.canvas.create_text(22,24,text='1:1 실제 픽셀 · 보정본',fill=FG,anchor='w',font=('Malgun Gothic',9,'bold'))

    def pan_native(self,dx,dy):
        if self.native_image is None:return
        self.native_pan=(self.native_pan[0]+dx,self.native_pan[1]+dy)
        self.draw()
        return 'break'

    def edit_state(self,ready):
        state=['!disabled'] if ready else ['disabled']
        for button in (self.crop_button,self.native_button,self.auto_tone_button,self.auto_align_button):
            button.state(state)
        self.toggle_export(ready and self.export_job is None)

    def open_sample(self):
        if not SAMPLE.is_file():
            self.status.set('체험용 샘플 파일을 찾지 못했어요.');return
        self.set_folder(SAMPLE.parent,SAMPLE)

    def open_output_folder(self):
        if self.last_output:
            try:os.startfile(self.last_output)
            except OSError:self.status.set('저장 폴더를 열지 못했어요.')

    def copy_look(self):
        if self.linear is not None:
            s=self.settings()
            self.tone_clipboard={k:getattr(s,k) for k in LOOK_COPY_KEYS}
            self.status.set('톤을 복사했어요. 다른 사진에서 톤 붙여넣기를 누르세요.')
        return 'break'

    def paste_look(self):
        if self.linear is not None and self.tone_clipboard:
            self.clear_auto()
            self.apply(replace(self.settings(),**self.tone_clipboard))
            self.changed(group='pasted_look')
            self.status.set('색감과 질감만 붙여넣었어요. 노출과 구도는 그대로예요.')
        return 'break'

    @staticmethod
    def render_look_tiles(linear,tone,source,current):
        small=fast_preview(linear,edge=132)
        tiles=[]
        for preset in PRESETS.values():
            s=replace(preset,profile=current.profile)
            im=Image.fromarray(render(small,s,seed_for(source),tone))
            im.thumbnail((94,62),Image.Resampling.LANCZOS)
            tiles.append(im)
        return tiles

    def schedule_look_tiles(self):
        if self.linear is None or self.editor_mode.get()!='필름':return
        key=(self.serial,self.profile.get())
        if self.look_tile_key==key or self.look_job:return
        self.look_job=(key,self.thumbnail_pool.submit(self.render_look_tiles,self.linear,self.tone,
                                                     self.source,self.settings()))

    def show_value(self,k):
        v=self.vars[k].get()
        self.vals[k].set(f'{v:+.2f} EV' if k=='exposure' else (f'{v:+.2f}°' if k=='rotation' else str(round(v))))

    def reset_slider(self,k):
        self.vars[k].set(getattr(Settings(),k));self.changed(k);return 'break'

    def settings(self):
        return Settings(**{k:v.get() for k,v in self.vars.items()},look=self.look,
                        profile=PROFILES.get(self.profile.get(),'Standard'),
                        mixer=dict(self.mixer),curve=tuple(self.curve),crop_box=self.crop_box,crop_ratio=self.crop_ratio)

    @staticmethod
    def restore_settings(saved):
        try:
            base=Settings(**saved)
            base=replace(base,crop_box=cropper.clean_crop(base.crop_box),
                         crop_ratio=base.crop_ratio if isinstance(base.crop_ratio,str) and base.crop_ratio in CROP_RATIOS else 'Free')
        except (TypeError,ValueError):
            return Settings()
        if 'profile' not in saved and replace(base,curve=tuple(base.curve))!=Settings():
            # Keep the visual baseline of older edited photos. An untouched older file gets Standard.
            base=replace(base,profile='Neutral')
        return base

    def apply(self,s):
        self.silent=True
        self.look=s.look
        self.crop_box=s.crop_box;self.crop_ratio=s.crop_ratio;self.crop_cache.clear()
        self.profile.set(next((k for k,v in PROFILES.items() if v==s.profile),'표준 컬러'))
        self.mixer=dict(s.mixer);self.curve=list(s.curve)
        self.recipe.set(next((k for k,v in FUJI_RECIPES.items() if v.look==s.look),''))
        self.leica.set(next((k for k,v in LEICA_LOOKS.items() if v.look==s.look),''))
        for k,v in self.vars.items():
            v.set(getattr(s,k));self.show_value(k)
        self.sync_mixer()
        self.draw_curve()
        self.silent=False

    def profile_changed(self,_=None):
        self.clear_auto()
        if self.baselines:
            self.before=self.baselines[self.settings().profile]
            if self.view.get()=='before':self.draw()
        self.changed(group='profile')

    def switch_editor(self):
        self.controls.itemconfigure(self.controls_win,window=self.control_panels[self.editor_mode.get()])
        self.controls.update_idletasks()
        self.controls.configure(scrollregion=self.controls.bbox('all'))
        self.controls.yview_moveto(0)
        self.schedule_look_tiles()
        if self.editor_mode.get()!='기하':self.guide_mode=self.guide_start=None
        self.draw()

    def sync_mixer(self):
        values=self.mixer.get(self.mix_color.get(),(0,0,0))
        for v,label,n in zip(self.mix_vars,self.mix_values,values):
            v.set(n);label.set(str(round(n)))

    def mix_changed(self,i):
        name=self.mix_color.get()
        vals=tuple(v.get() for v in self.mix_vars)
        self.mix_values[i].set(str(round(vals[i])))
        if any(vals):self.mixer[name]=vals
        else:self.mixer.pop(name,None)
        self.changed()

    def reset_mix(self,i):
        self.mix_vars[i].set(0);self.mix_changed(i)

    def reset_mixer(self):
        self.mixer={};self.sync_mixer();self.changed()

    def curve_box(self):
        return 13,12,max(1,self.graph.winfo_width()-26),max(1,self.graph.winfo_height()-25)

    def draw_curve(self):
        self.graph.delete('all')
        x,y,w,h=self.curve_box()
        if w<20 or h<20:return
        for i in range(5):
            fx=x+i*w/4;fy=y+i*h/4
            self.graph.create_line(fx,y,fx,y+h,fill=EDGE)
            self.graph.create_line(x,fy,x+w,fy,fill=EDGE)
        self.graph.create_line(x,y+h,x+w,y,fill='#545760',dash=(3,4))
        lut=curve_lut(self.curve);coords=[]
        for i in range(0,len(lut),32):
            coords.extend([x+i*w/(len(lut)-1),y+h*(1-float(lut[i]))])
        self.graph.create_line(*coords,fill=ACCENT,width=2)
        for i,v in enumerate(self.curve):
            fx=x+i*w/4;fy=y+h*(1-v/100)
            self.graph.create_oval(fx-4,fy-4,fx+4,fy+4,fill=ACCENT,outline=FG)

    def curve_press(self,e):
        x,y,w,h=self.curve_box()
        self.curve_point=round(self.bounded((e.x-x)/w,0,1)*4)
        self.curve_move(e)

    def curve_move(self,e):
        if self.curve_point is None:return
        i=self.curve_point
        x,y,w,h=self.curve_box()
        lo=self.curve[i-1] if i>0 else 0
        hi=self.curve[i+1] if i<4 else 100
        v=round(self.bounded(100*(1-(e.y-y)/h),lo,hi))
        if v!=self.curve[i]:
            self.curve[i]=v;self.draw_curve();self.changed()

    def reset_curve(self):
        self.curve=list(NEUTRAL_CURVE);self.draw_curve();self.changed()

    def preset(self,name):
        self.clear_auto()
        current=self.settings()
        s=replace((PRESETS | FUJI_RECIPES | LEICA_LOOKS)[name],profile=current.profile,
                  rotation=current.rotation,vertical=current.vertical,horizontal=current.horizontal,
                  crop_box=current.crop_box,crop_ratio=current.crop_ratio)
        self.apply(s);self.changed(group='preset')

    def clear_auto(self):
        self.auto_previous=None;self.undo_auto_button.state(['disabled'])
        self.auto_compare_button.state(['disabled'])
        self.clear_auto_preview()
        self.auto_badge.set('')
        for k in self.auto_marks:self.value_labels[k].configure(fg=FG)
        self.auto_marks.clear()

    def clear_auto_preview(self):
        self.auto_preview=False
        self.auto_compare_button.configure(text='자동 적용 전 보기')

    def toggle_auto_preview(self):
        if self.auto_previous is None or self.linear is None:return
        self.drop_native()
        self.auto_preview=not self.auto_preview
        self.auto_compare_button.configure(text='자동 적용 후 보기' if self.auto_preview else '자동 적용 전 보기')
        self.view.set('after')
        self.rev+=1;self.queue_paint(False)
        if self.auto_preview:
            self.auto_badge.set('미리보기 · 자동 적용 전')
            self.status.set('자동 보정 값만 잠시 빼고 보는 중이에요. 저장값은 그대로예요.')
        else:
            self.auto_badge.set('자동 보정 적용 · 바뀐 값 표시')
            self.status.set('자동 적용 후 화면으로 돌아왔어요.')

    def mark_auto(self,previous,values):
        for k in self.auto_marks:self.value_labels[k].configure(fg=FG)
        self.auto_marks={k for k in previous if previous[k]!=values[k]}
        for k in self.auto_marks:self.value_labels[k].configure(fg=ACCENT)
        self.auto_badge.set('자동 보정 적용 · 바뀐 값 표시')
        self.auto_compare_button.state(['!disabled'])

    def auto_adjust(self):
        if self.proxy is None or self.auto_job:return
        if self.auto_preview:self.toggle_auto_preview()
        current=self.settings()
        previous={k:getattr(current,k) for k in AUTO_TONE_KEYS}
        self.status.set('사진의 밝기와 대비를 분석하는 중…')
        self.auto_tone_button.state(['disabled'])
        self.auto_job=(self.serial,self.rev,previous,
                       self.decode_pool.submit(auto_tone,self.proxy,current,self.tone))

    def set_tone_values(self,values):
        for k,v in values.items():
            self.vars[k].set(v);self.show_value(k)
        self.changed()

    def undo_auto(self):
        if self.auto_previous is None:return
        previous=self.auto_previous;self.clear_auto()
        self.set_tone_values(previous)
        self.status.set('자동 보정 전에 쓰던 밝기 값으로 되돌렸어요.')

    def reset_geometry(self):
        self.guide_mode=self.guide_start=None
        self.alignment_tip.set('기준선을 고른 뒤 사진의 지붕선·기둥을 따라 드래그하세요.')
        for k in ('rotation','vertical','horizontal'):
            self.vars[k].set(0);self.show_value(k)
        self.changed()

    def auto_alignment(self):
        if self.proxy is None or self.align_job:return
        self.guide_mode=self.guide_start=None
        self.alignment_tip.set('사진 속 공통 기울기를 찾는 중…')
        self.auto_align_button.state(['disabled'])
        self.align_job=(self.serial,self.rev,self.decode_pool.submit(estimate_alignment,self.proxy))

    def set_rotation(self,angle):
        self.vars['rotation'].set(self.bounded(round(float(angle)*20)/20,-45,45))
        self.changed('rotation')

    def arm_guide(self,axis):
        if self.after is None:return
        if self.crop_draft is not None:self.cancel_crop()
        self.guide_mode=axis;self.guide_start=None
        self.view.set('after')
        self.alignment_tip.set('수평이 되어야 할 선을 따라 드래그하세요.' if axis=='Horizontal'
                               else '수직이 되어야 할 선을 따라 드래그하세요.')
        self.draw()

    def history_buttons(self):
        self.undo_btn.state(['!disabled'] if len(self.timeline)>1 or self.history_key else ['disabled'])
        self.redo_btn.state(['!disabled'] if self.forward else ['disabled'])

    def commit_history(self):
        if self.history_timer:
            self.root.after_cancel(self.history_timer);self.history_timer=None
        frame=self.history_key;self.history_key=None
        if frame and (not self.timeline or self.timeline[-1]!=frame[1]):
            self.timeline.append(frame[1])
            self.timeline=self.timeline[-55:]
        self.history_buttons()

    def remember_edit(self,key,state):
        previous=self.history_key
        if previous and previous[0]!=key:self.commit_history()
        if not self.history_key and self.timeline and self.timeline[-1]==state:return
        self.forward.clear()
        if self.history_timer:self.root.after_cancel(self.history_timer)
        self.history_key=(key,state)
        self.history_timer=self.root.after(260,self.commit_history)
        self.history_buttons()

    def restore_edit(self,s):
        self.clear_auto()
        self.apply(s)
        if self.baselines:
            self.before=self.baselines[self.settings().profile]
            if self.view.get()=='before':self.draw()
        self.changed(record=False)
        self.history_buttons()

    def undo_edit(self):
        if self.crop_draft is not None:return self.cancel_crop()
        self.commit_history()
        if len(self.timeline)>1:
            self.forward.append(self.timeline.pop());self.restore_edit(self.timeline[-1])
        return 'break'

    def redo_edit(self):
        if self.crop_draft is not None:return 'break'
        self.commit_history()
        if self.forward:
            self.timeline.append(self.forward.pop());self.restore_edit(self.timeline[-1])
        return 'break'

    def changed(self,key=None,group=None,record=True):
        if key:self.show_value(key)
        if self.silent or not self.source:return
        had_native=self.native_image is not None
        self.drop_native()
        if had_native:self.draw()
        if self.auto_preview:
            self.clear_auto_preview();self.auto_badge.set('자동 보정 적용 · 바뀐 값 표시')
        if key in AUTO_TONE_KEYS and self.auto_previous is not None:self.clear_auto()
        settings=self.settings()
        if record:self.remember_edit(group or key or 'detail',settings)
        self.edits[str(self.source)]=asdict(settings)
        if self.save_timer:self.root.after_cancel(self.save_timer)
        self.save_timer=self.root.after(450,self.flush)
        if self.render_timer:self.root.after_cancel(self.render_timer)
        self.rev+=1
        self.queue_paint(fast=True)
        self.render_timer=self.root.after(140,self.schedule_paint)

    def flush(self):
        self.save_timer=None
        try:
            STATE.parent.mkdir(parents=True,exist_ok=True)
            temp=STATE.with_suffix('.pending')
            temp.write_text(json.dumps(self.edits,ensure_ascii=False),encoding='utf-8')
            temp.replace(STATE)
        except OSError as e:self.status.set('보정값 저장 실패: '+str(e))

    def open_folder(self):
        p=filedialog.askdirectory(title='사진 폴더를 선택하세요')
        if p:self.set_folder(Path(p))

    def open_file(self):
        p=filedialog.askopenfilename(title='RAW 또는 이미지 열기',filetypes=[('사진',' '.join('*'+x for x in sorted(EXT))),('모든 파일','*.*')])
        if p:self.set_folder(Path(p).parent,Path(p))

    def set_folder(self,p,target=None):
        try:self.files=sorted((x for x in p.iterdir() if x.is_file() and x.suffix.lower() in EXT),key=lambda x:x.name.casefold())
        except OSError as e:messagebox.showerror('폴더 열기 실패',str(e));return
        self.tile_seq+=1
        for job in self.thumb_jobs.values():job.cancel()
        self.thumb_jobs.clear();self.tiles.clear()
        self.list.delete(*self.list.get_children())
        for n,x in enumerate(self.files):self.list.insert('','end',iid=str(n),text=x.name)
        if not self.files:
            self.status.set('폴더에 지원하는 사진 파일이 없어요.');return
        i=self.files.index(target) if target in self.files else 0
        self.list.selection_set(str(i));self.list.see(str(i));self.begin(self.files[i])
        self.load_visible_tiles(*self.list.yview())

    def select(self,_=None):
        if self.list.selection():self.begin(self.files[int(self.list.selection()[0])])

    def load_visible_tiles(self,start,stop):
        if not self.files:return
        n=len(self.files)
        begin=max(0,int(start*n)-2)
        end=min(n,max(begin+10,min(begin+30,int(stop*n)+4)))
        keep={(self.tile_seq,i) for i in range(begin,end)}
        for k,f in list(self.thumb_jobs.items()):
            if k not in keep and f.cancel():self.thumb_jobs.pop(k)
        for i in range(begin,end):
            key=(self.tile_seq,i)
            if i not in self.tiles and key not in self.thumb_jobs:
                self.thumb_jobs[key]=self.thumbnail_pool.submit(photo_tile,self.files[i])

    def begin(self,p):
        if p==self.source:return
        self.drop_native()
        self.edit_state(False)
        self.look_tile_key=None
        for button in self.look_buttons:button.configure(image='')
        self.look_images=[]
        if self.crop_draft is not None:self.cancel_crop()
        self.commit_history()
        self.source=p;self.serial+=1;self.rev+=1
        self.clear_auto()
        self.guide_mode=self.guide_start=None
        self.alignment_tip.set('기준선을 고른 뒤 사진의 지붕선·기둥을 따라 드래그하세요.')
        self.linear=self.proxy=self.before=self.after=self.tone=None;self.baselines={}
        self.pan=(.5,.5);self.zoom=1.0;self.pending=None;self.wipe_drag=False;self.wipe_ratio=.50
        self.shown_rev=-1;self.shown_tier=-1;self.after_fast=False
        if self.render_timer:
            self.root.after_cancel(self.render_timer);self.render_timer=None
        self.zoom_text.set('100% 맞춤')
        self.title.set(p.name)
        self.status.set('원본을 읽는 중… '+p.name)
        s=self.restore_settings(self.edits.get(str(p),{}))
        self.apply(s)
        self.timeline=[self.settings()];self.forward=[];self.history_buttons()
        if self.load_job:self.load_job[1].cancel()
        self.load_job=(self.serial,self.decode_pool.submit(self.read_preview,p))
        self.draw()

    @staticmethod
    def read_preview(p):
        source=load_linear(p,edge=1700)
        tone=reference_lut(p,source)
        neutral=Image.fromarray(render(source,Settings(profile='Neutral')))
        standard=Image.fromarray(render(source,Settings(),tone=tone)) if tone is not None else neutral
        return source,fast_preview(source,edge=850),tone,{'Neutral':neutral,'Standard':standard}

    def schedule_paint(self):
        self.render_timer=None
        self.queue_paint(fast=False)

    def queue_paint(self,fast):
        if self.linear is None:return
        tier=0 if fast and self.proxy is not None else 1
        arr=self.proxy if tier==0 else self.linear
        settings=self.settings()
        if self.auto_preview and self.auto_previous:settings=replace(settings,**self.auto_previous)
        self.pending=(self.serial,self.rev,tier,arr,settings,seed_for(self.source),self.tone)
        self.dispatch()

    def dispatch(self):
        if self.pending and not self.paint_job:
            serial,rev,tier,linear,s,seed,tone=self.pending;self.pending=None
            self.paint_job=(serial,rev,tier,self.view_pool.submit(render,linear,s,seed,tone))

    def poll(self):
        if self.native_job and self.native_job.done():
            task=self.native_job;self.native_job=None
            current=self.native_request==(self.serial,self.rev)
            self.native_request=None
            self.native_button.configure(text='1:1 픽셀')
            if current:
                try:
                    self.native_image=task.result()
                    iw,ih=self.native_image.size
                    cw,ch=self.canvas.winfo_width(),self.canvas.winfo_height()
                    self.native_pan=(max(0,(iw-cw+16)//2),max(0,(ih-ch+16)//2))
                    self.native_button.configure(text='1:1 닫기')
                    self.canvas.focus_set()
                    self.status.set('1:1 실제 픽셀 · 드래그/방향키로 이동 · Esc로 닫기')
                    self.draw()
                except Exception as e:self.status.set('1:1 보기를 열지 못했어요. '+str(e))
        if self.look_job and self.look_job[1].done():
            key,f=self.look_job;self.look_job=None
            if key==(self.serial,self.profile.get()):
                self.look_tile_key=key
                try:
                    self.look_images=[ImageTk.PhotoImage(img) for img in f.result()]
                    for button,im in zip(self.look_buttons,self.look_images):button.configure(image=im)
                except Exception:self.look_images=[]
        self.schedule_look_tiles()
        for (seq,i),task in list(self.thumb_jobs.items()):
            if task.done():
                del self.thumb_jobs[(seq,i)]
                if seq!=self.tile_seq or not self.list.exists(str(i)):continue
                try:
                    self.tiles[i]=ImageTk.PhotoImage(task.result())
                    self.list.item(str(i),image=self.tiles[i])
                except Exception:self.tiles[i]=None
        if self.auto_job and self.auto_job[3].done():
            serial,rev,previous,f=self.auto_job;self.auto_job=None;self.auto_tone_button.state(['!disabled'] if self.linear is not None else ['disabled'])
            if serial==self.serial and rev==self.rev:
                try:values=f.result()
                except Exception as e:self.status.set('자동 보정 실패: '+str(e))
                else:
                    if values!=previous:
                        self.auto_previous=previous
                        self.set_tone_values(values);self.undo_auto_button.state(['!disabled']);self.mark_auto(previous,values)
                        self.status.set(f"자동 보정 · 노출 {values['exposure']:+.2f} EV · 대비 {values['contrast']:+d} · 밝은/어두운 영역 적용")
                    else:self.status.set('자동 보정 · 현재 밝기 값과 같아요.')
        if self.align_job and self.align_job[2].done():
            serial,rev,f=self.align_job;self.align_job=None;self.auto_align_button.state(['!disabled'])
            if serial==self.serial and rev==self.rev:
                try:result=f.result()
                except Exception:result=None
                if result is None:
                    self.alignment_tip.set('확실한 기준선을 못 찾았어요. 직접 기준선을 그려보세요.')
                elif result==0:
                    self.alignment_tip.set('원본에 뚜렷한 기울기가 없어요. 현재 값은 그대로예요.')
                else:
                    self.set_rotation(result)
                    self.alignment_tip.set(f'자동 회전 {result:+.2f}°. 원근은 수동 조절할 수 있어요.')
        if self.load_job and self.load_job[1].done():
            serial,f=self.load_job;self.load_job=None
            if serial==self.serial:
                try:
                    self.linear,self.proxy,self.tone,self.baselines=f.result()
                    self.before=self.baselines[self.settings().profile]
                    self.after=self.before
                    self.edit_state(True)
                    self.status.set(f'{self.source.suffix.upper()[1:]} 현상 · 원본 보존 · 손잡이 더블클릭으로 항목 초기화')
                    self.draw();self.schedule_paint()
                except Exception as e:
                    self.status.set('사진을 열지 못했어요: '+str(e));self.draw()
        if self.paint_job and self.paint_job[3].done():
            serial,rev,tier,f=self.paint_job;self.paint_job=None
            can_display=(serial==self.serial and (rev,tier)>(self.shown_rev,self.shown_tier)
                         and (tier==0 or rev==self.rev))
            if can_display:
                try:
                    pixels=f.result()
                    self.after=Image.fromarray(pixels);self.after_fast=tier==0
                    self.crop_cache.clear()
                    self.shown_rev,self.shown_tier=rev,tier
                    if self.view.get()!='before':self.draw()
                    if tier==1:
                        self.draw_hist(pixels)
                        if self.export_dialog is not None:self.export_dialog.refresh()
                except Exception as e:self.status.set('미리보기 실패: '+str(e))
            self.dispatch()
        if self.export_job and self.export_job.done():
            f=self.export_job;self.export_job=None;self.toggle_export(self.linear is not None)
            try:
                made,failed=f.result()
                if made:
                    self.last_output=made[0].parent
                    self.folder_button.pack(side='right')
                    weight=sum(p.stat().st_size for p in made if p.exists())/1_000_000
                    self.status.set(f'{len(made)}장 · {weight:.2f} MB 저장 · {made[0].parent}')
                else:self.status.set('내보낸 파일이 없어요.')
                if failed:messagebox.showwarning('내보내기 확인',f'{len(made)}장 저장, {len(failed)}장 실패\n'+'\n'.join(failed[:8]))
            except Exception as e:messagebox.showerror('내보내기 실패',str(e))
        self.root.after(24 if self.load_job or self.paint_job or self.export_job or self.auto_job or self.thumb_jobs else 45,self.poll)

    def draw_hist(self,a):
        self.hist.delete('all');w=max(10,self.hist.winfo_width());h=53
        d=a[::4,::4]
        for k,color in enumerate(('#d87676','#7bb88e','#78a6e1')):
            vals=np.bincount((d[:,:,k]//4).ravel(),minlength=64)
            high=max(1,float(np.percentile(vals,98)))
            xy=[]
            for i,v in enumerate(vals):xy.extend([i*(w-1)/63,h-2-(h-5)*min(1,v/high)])
            self.hist.create_line(*xy,fill=color)

    def draw(self):
        self.canvas.delete('all'); self.display_images=[]
        w,h=self.canvas.winfo_width(),self.canvas.winfo_height()
        if w<30 or h<30:return
        if not self.after:
            self.empty_actions.place_forget()
            if self.load_job:
                self.canvas.create_text(w/2,h/2,text='RAW 미리보기 준비 중…',fill=MUTED,font=('Malgun Gothic',15))
            else:
                self.canvas.create_text(w/2,h/2-48,text='FILMLAB  /  LOCAL DARKROOM',fill=ACCENT,font=('Consolas',11,'bold'))
                self.canvas.create_text(w/2,h/2-10,text='사진을 열어보세요',fill=FG,font=('Malgun Gothic',22,'bold'))
                self.canvas.create_text(w/2,h/2+32,text='RAW · JPG   /   원본 그대로   /   오프라인',fill=MUTED,font=('Malgun Gothic',10))
                self.empty_actions.place(relx=.5,rely=.5,y=78,anchor='center')
            return
        self.empty_actions.place_forget()
        if self.native_image is not None:
            self.draw_native(w,h);return
        if self.crop_draft is not None:
            self.draw_crop(w,h);return
        before,after=self.display_photo(self.before),self.display_photo(self.after)
        mode=self.view.get()
        if mode=='split':
            self.draw_image(before,0,w//2,h,'기본 현상')
            self.draw_image(after,w//2,w-w//2,h,'보정')
            self.canvas.create_line(w//2,6,w//2,h-6,fill=EDGE)
        elif mode=='wipe':self.draw_wipe(w,h)
        else:self.draw_image(before if mode=='before' else after,0,w,h,'기본 현상' if mode=='before' else ('자동 적용 전' if self.auto_preview else '보정'))

    @staticmethod
    def bounded(value, low=0.0, high=1.0):
        return max(low,min(high,value))

    def viewport(self,photo,x,w,h,zoom=None):
        iw,ih=photo.size
        left,top=x+8,8
        aw,ah=max(1,w-16),max(1,h-16)
        scale=min(aw/iw,ah/ih)*(self.zoom if zoom is None else zoom)
        sw,sh=iw*scale,ih*scale
        ox=left + ((aw-sw)/2 if sw<=aw else -(sw-aw)*self.pan[0])
        oy=top + ((ah-sh)/2 if sh<=ah else -(sh-ah)*self.pan[1])
        return scale,left,top,aw,ah,sw,sh,ox,oy

    def active_pane(self,x):
        w,h=self.canvas.winfo_width(),self.canvas.winfo_height()
        if self.view.get()=='split':
            mid=w//2
            return (0,mid,h) if x<mid else (mid,w-mid,h)
        return 0,w,h

    def view_pixels(self,photo,x,w,h):
        interactive=self.after_fast and photo is self.display_photo(self.after)
        scale,left,top,aw,ah,sw,sh,ox,oy=self.viewport(photo,x,w,h)
        if self.zoom>1.001:
            x0,y0=max(left,round(ox)),max(top,round(oy))
            x1,y1=min(left+aw,round(ox+sw)),min(top+ah,round(oy+sh))
            bounds=(max(0,(x0-ox)/scale),max(0,(y0-oy)/scale),
                    min(photo.width,(x1-ox)/scale),min(photo.height,(y1-oy)/scale))
            shown=photo.transform((max(1,x1-x0),max(1,y1-y0)),Image.Transform.EXTENT,bounds,
                                  Image.Resampling.BILINEAR if interactive else Image.Resampling.BICUBIC)
        else:
            shown=photo.resize((max(1,round(sw)),max(1,round(sh))),
                               Image.Resampling.BILINEAR if interactive else Image.Resampling.LANCZOS)
            x0,y0=round(ox),round(oy)
        return shown,x0,y0

    def draw_wipe(self,w,h):
        a,ax,ay=self.view_pixels(self.display_photo(self.before),0,w,h)
        b,bx,by=self.view_pixels(self.display_photo(self.after),0,w,h)
        split=round(self.wipe_ratio*w)
        composite=Image.new('RGB',(w,h),'#101115')
        composite.paste(a,(ax,ay))
        composite.paste('#101115',(split,0,w,h))
        cut=max(0,split-bx)
        if cut<b.width:composite.paste(b.crop((cut,0,b.width,b.height)),(bx+cut,by))
        im=ImageTk.PhotoImage(composite);self.display_images.append(im)
        self.canvas.create_image(0,0,image=im,anchor='nw')
        self.canvas.create_line(split,0,split,h,fill=ACCENT,width=2)
        self.canvas.create_oval(split-17,h/2-17,split+17,h/2+17,fill=PANEL,outline=ACCENT,width=2)
        self.canvas.create_text(split,h/2,text='↔',fill=FG,font=('Malgun Gothic',12,'bold'))
        self.canvas.create_text(20,23,text='기본 현상',fill=FG,anchor='w',font=('Malgun Gothic',9,'bold'))
        self.canvas.create_text(w-20,23,text='보정',fill=FG,anchor='e',font=('Malgun Gothic',9,'bold'))

    def draw_image(self,photo,x,w,h,label):
        shown,x0,y0=self.view_pixels(photo,x,w,h)
        im=ImageTk.PhotoImage(shown);self.display_images.append(im)
        self.canvas.create_image(x0,y0,image=im,anchor='nw')
        if self.crop_draft is None and self.editor_mode.get()=='기하' and self.grid_lines.get():
            for i in (1,2):
                gx=x0+shown.width*i/3;gy=y0+shown.height*i/3
                self.canvas.create_line(gx,y0,gx,y0+shown.height,fill='#e1d7c9',dash=(3,4))
                self.canvas.create_line(x0,gy,x0+shown.width,gy,fill='#e1d7c9',dash=(3,4))
        self.canvas.create_rectangle(x+13,12,x+(101 if len(label)>5 else 92),35,fill='#24262c',outline='')
        self.canvas.create_text(x+21,23,text=label,fill=FG,anchor='w',font=('Malgun Gothic',8,'bold'))

    def display_photo(self,photo):
        if photo is None or self.crop_box==cropper.FULL:return photo
        key=(id(photo),self.crop_box,self.crop_ratio)
        cached=self.crop_cache.get(key)
        if cached and cached[0] is photo:return cached[1]
        box=cropper.crop_pixels(photo.size,self.crop_box,CROP_RATIOS.get(self.crop_ratio))
        if len(self.crop_cache)>3:self.crop_cache.clear()
        result=photo.crop(box)
        self.crop_cache[key]=(photo,result)
        return result

    def start_crop(self):
        if self.after is None or self.crop_draft is not None:return
        if self.auto_preview:self.toggle_auto_preview()
        self.guide_mode=self.guide_start=None
        self.crop_prev_view=self.view.get()
        self.view.set('after')
        self.crop_draft=self.crop_box
        self.crop_choice.set(self.crop_ratio if self.crop_ratio in CROP_RATIOS else '자유')
        self.crop_bar.pack(side='bottom',fill='x',before=self.canvas)
        self.crop_button.state(['disabled'])
        self.canvas.focus_set()
        self.status.set('모서리로 크기 조절 · 안쪽을 드래그해 이동 · Enter 적용 · Esc 취소')
        self.reset_zoom()

    def reset_crop_draft(self):
        if self.crop_draft is None:return
        self.crop_choice.set('자유')
        self.crop_draft=cropper.FULL;self.draw_crop_overlay()
        self.canvas.focus_set()

    def crop_aspect(self):
        ratio=CROP_RATIOS.get(self.crop_choice.get())
        return ratio[0]*self.after.height/(ratio[1]*self.after.width) if ratio else None

    def choose_crop_ratio(self,_=None):
        if self.crop_draft is None:return
        aspect=self.crop_aspect()
        if aspect:
            self.crop_draft=cropper.centered(aspect)
        self.draw_crop_overlay()
        self.canvas.focus_set()

    def finish_crop(self):
        self.crop_draft=self.crop_drag=None
        self.crop_bar.pack_forget();self.crop_button.state(['!disabled'])
        self.view.set(self.crop_prev_view)
        self.draw()

    def accept_crop(self):
        if self.crop_draft is None:return
        ratio=self.crop_choice.get() if self.crop_choice.get() in CROP_RATIOS else 'Free'
        if (self.crop_box,self.crop_ratio)!=(self.crop_draft,ratio):
            self.commit_history()
            self.crop_box,self.crop_ratio=self.crop_draft,ratio
            self.crop_cache.clear()
            self.changed(group='crop')
            self.commit_history()
        self.finish_crop()
        self.status.set('구도를 적용했어요. 원본은 그대로예요. Ctrl+Z로 되돌릴 수 있어요.')
        return 'break'

    def cancel_crop(self):
        if self.crop_draft is None:return
        self.finish_crop()
        self.status.set('자르기를 취소했어요. 기존 구도는 그대로예요.')
        return 'break'

    def crop_view(self):
        c=self.canvas
        *_,w,h,x,y=self.viewport(self.after,0,c.winfo_width(),c.winfo_height(),zoom=1)
        return round(x),round(y),max(1,round(w)),max(1,round(h))

    def draw_crop(self,w,h):
        x,y,iw,ih=self.crop_view()
        preview=self.after.resize((iw,ih),Image.Resampling.LANCZOS)
        im=ImageTk.PhotoImage(preview);self.display_images.append(im)
        self.canvas.create_image(x,y,image=im,anchor='nw')
        self.draw_crop_overlay()

    def draw_crop_overlay(self):
        c=self.canvas;tag='crop-overlay';c.delete(tag)
        x,y,w,h=self.crop_view()
        l,t,r,b=self.crop_draft
        l,t,r,b=x+l*w,y+t*h,x+r*w,y+b*h
        for box in ((x,y,x+w,t),(x,b,x+w,y+h),(x,t,l,b),(r,t,x+w,b)):
            if box[0]<box[2] and box[1]<box[3]:
                c.create_rectangle(*box,fill='#08090a',stipple='gray50',outline='',tags=tag)
        c.create_rectangle(l,t,r,b,outline='#faf1e8',width=2,tags=tag)
        for f in (1/3,2/3):
            gx,gy=l+(r-l)*f,t+(b-t)*f
            c.create_line(gx,t,gx,b,fill='#ded7d0',dash=(3,4),tags=tag)
            c.create_line(l,gy,r,gy,fill='#ded7d0',dash=(3,4),tags=tag)
        for xx,yy in ((l,t),(l,b),(r,t),(r,b)):
            c.create_rectangle(xx-4,yy-4,xx+4,yy+4,fill=ACCENT,outline='#16161a',tags=tag)

    def crop_press(self,e):
        self.canvas.focus_set()
        x,y,w,h=self.crop_view()
        u,v=(e.x-x)/w,(e.y-y)/h
        l,t,r,b=self.crop_draft
        for xx,sx in ((l,-1),(r,1)):
            for yy,sy in ((t,-1),(b,1)):
                if abs(u-xx)*w<=18 and abs(v-yy)*h<=18:
                    self.crop_drag=(self.crop_draft,u,v,(sx,sy));return
        if l<=u<=r and t<=v<=b:self.crop_drag=(self.crop_draft,u,v,None)

    def crop_move(self,e):
        if self.crop_drag is None:return
        box,u,v,corner=self.crop_drag
        x,y,w,h=self.crop_view()
        a,b=(e.x-x)/w,(e.y-y)/h
        if corner:
            sx,sy=corner
            self.crop_draft=cropper.resize(box,corner,(box[2] if sx>0 else box[0])+a-u,
                                           (box[3] if sy>0 else box[1])+b-v,self.crop_aspect())
        else:self.crop_draft=cropper.move(box,a-u,b-v)
        self.draw_crop_overlay()


    def select_view(self):
        self.drop_native()
        if self.auto_preview:
            self.clear_auto_preview()
            self.auto_badge.set('자동 보정 적용 · 바뀐 값 표시')
            self.rev+=1;self.queue_paint(False)
        self.draw()

    def flip(self):
        self.view.set('before' if self.view.get()=='after' else 'after');self.select_view()

    def drag_begin(self,e):
        if self.native_image is not None:
            self.canvas.focus_set();self.native_drag=(e.x,e.y);return
        if self.crop_draft is not None:return self.crop_press(e)
        if self.guide_mode:
            self.guide_start=(e.x,e.y)
            self.canvas.delete('alignment-guide')
            return
        if self.view.get()=='wipe':
            w=max(1,self.canvas.winfo_width())
            if self.zoom<=1 or abs(e.x-self.wipe_ratio*w)<24:
                self.wipe_drag=True;self.wipe_ratio=self.bounded(e.x/w,.04,.96);self.draw()
                return
        self.drag_point=(e.x,e.y,self.active_pane(e.x))

    def drag(self,e):
        if self.native_image is not None:
            if self.native_drag:
                x,y=self.native_drag;self.native_drag=(e.x,e.y);return self.pan_native(x-e.x,y-e.y)
            return
        if self.crop_draft is not None:return self.crop_move(e)
        if self.wipe_drag:
            self.wipe_ratio=self.bounded(e.x/max(1,self.canvas.winfo_width()),.04,.96);self.draw()
            return
        if self.guide_mode and self.guide_start:
            self.canvas.delete('alignment-guide')
            self.canvas.create_line(*self.guide_start,e.x,e.y,fill=ACCENT,width=3,tags='alignment-guide')
            return
        if not self.drag_point or self.zoom<=1 or self.after is None:return
        x,y,pane=self.drag_point;px,py=self.pan
        _,_,_,aw,ah,sw,sh,_,_=self.viewport(self.display_photo(self.before if self.view.get()=='before' else self.after),*pane)
        self.pan=(self.bounded(px-(e.x-x)/max(1,sw-aw)) if sw>aw else px,
                  self.bounded(py-(e.y-y)/max(1,sh-ah)) if sh>ah else py)
        self.drag_point=(e.x,e.y,pane);self.draw()

    def drag_end(self,e):
        self.native_drag=None
        if self.crop_draft is not None:
            self.crop_move(e);self.crop_drag=None;return
        self.drag_point=None
        self.wipe_drag=False
        if not self.guide_mode or not self.guide_start:return
        x,y=self.guide_start
        delta=guide_adjustment(e.x-x,e.y-y,self.guide_mode)
        self.guide_mode=self.guide_start=None
        self.canvas.delete('alignment-guide')
        if delta is None:
            self.alignment_tip.set('선이 너무 짧거나 방향이 달라요. 다시 기준선을 그려보세요.')
            return
        self.set_rotation(self.vars['rotation'].get()+delta)
        self.alignment_tip.set(f'기준선으로 {delta:+.2f}° 조정했어요.')

    def reset_zoom(self):
        self.drop_native()
        self.zoom=1.0;self.pan=(.5,.5);self.zoom_text.set('100% 맞춤');self.draw()

    def wheel_zoom(self,e):
        if self.after is None or not e.delta or self.native_image is not None or self.crop_draft is not None:return 'break'
        photo=self.display_photo(self.before if self.view.get()=='before' else self.after)
        pane=self.active_pane(e.x)
        scale,left,top,_,_,_,_,ox,oy=self.viewport(photo,*pane)
        next_zoom=self.bounded(self.zoom*1.23**(e.delta/120),1.0,8.0)
        if abs(next_zoom-self.zoom)<1e-6:return 'break'
        if next_zoom<=1.001:
            self.reset_zoom();return 'break'
        ix=self.bounded((e.x-ox)/scale,0,photo.width)
        iy=self.bounded((e.y-oy)/scale,0,photo.height)
        ns,_,_,aw,ah,sw,sh,_,_=self.viewport(photo,*pane,zoom=next_zoom)
        self.pan=(self.bounded((left+ix*ns-e.x)/(sw-aw)) if sw>aw else .5,
                  self.bounded((top+iy*ns-e.y)/(sh-ah)) if sh>ah else .5)
        self.zoom=next_zoom;self.zoom_text.set(f'{self.zoom:.0%} 맞춤');self.draw()
        return 'break'

    def toggle_export(self,value):
        for button in (self.save_button,self.batch_button):button.state(['!disabled'] if value else ['disabled'])

    def export_current(self):
        if not self.source or self.linear is None or self.export_job:return
        if self.crop_draft is not None:self.accept_crop()
        if self.auto_preview:self.toggle_auto_preview()
        self.export_dialog=ExportDialog(self,[self.source])
        return self.export_dialog

    def export_batch(self):
        if not self.source or self.linear is None or self.export_job:return
        srcs=filedialog.askopenfilenames(title='현재 보정값을 적용할 사진 선택',initialdir=self.source.parent,
                                         filetypes=[('사진',' '.join('*'+x for x in sorted(EXT)))])
        if not srcs:return
        if self.auto_preview:self.toggle_auto_preview()
        if self.crop_draft is not None:self.cancel_crop()
        self.export_dialog=ExportDialog(self,[Path(x) for x in srcs])
        return self.export_dialog

    def begin_export(self,srcs,dir,options=None):
        self.toggle_export(False)
        self.status.set(f'{len(srcs)}장 내보내는 중…')
        settings=self.settings()
        if len(srcs)>1 or srcs[0]!=self.source:
            settings=replace(settings,crop_box=cropper.FULL,crop_ratio='Free')
        self.export_job=self.export_pool.submit(self.export_files,srcs,dir,settings,options)

    @staticmethod
    def export_files(srcs,dir,s,options=None):
        made=[];failed=[]
        for src in srcs:
            try:made.append(export_one(src,output_name(src,dir,options),s,options))
            except Exception as e:failed.append(src.name+': '+str(e))
        return made,failed

    def close(self):
        if self.export_job and not self.export_job.done():
            if not messagebox.askyesno('내보내는 중','창을 닫으면 새 작업은 추가할 수 없어요. 닫을까요?'):return
        self.commit_history();self.flush()
        self.tiles.clear()
        for p in (self.decode_pool,self.view_pool,self.export_pool,self.thumbnail_pool,self.native_pool):p.shutdown(wait=False,cancel_futures=True)
        self.root.destroy()

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('photo',nargs='?',type=Path)
    parser.add_argument('--self-check',nargs=2,metavar=('PHOTO','REPORT'))
    a=parser.parse_args()
    if a.self_check:
        p,result=map(Path,a.self_check)
        source,_,tone,_=App.read_preview(p)
        result.write_text(json.dumps({'ok':True,'raw_size':source_dimensions(p),
                                      'preview_size':[source.shape[1],source.shape[0]],'standard':tone is not None}),
                          encoding='utf-8')
        return
    root=tk.Tk()
    ui=App(root)
    p=a.photo
    if p and p.is_file():root.after(100,lambda:ui.set_folder(p.parent,p))
    root.mainloop()

if __name__=='__main__':main()
