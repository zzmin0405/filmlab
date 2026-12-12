
"""Non-destructive cutout workspace for FilmLab."""
from pathlib import Path
import tkinter as tk
from tkinter import filedialog,ttk
from PIL import Image,ImageDraw,ImageTk

from cutout import paint_stroke,prepare_cutout,save_transparent

BG='#14161a'; PANEL='#202329'; EDGE='#32363f'; FG='#e9e9ec'; MUTED='#a4a9b5'; ACCENT='#e7ab7d'


class CutoutDialog(tk.Toplevel):
    def __init__(self,app,source,settings):
        super().__init__(app.root)
        self.app=app
        self.source=source
        self.job=None;self.save_job=None;self.timer=None;self.paint_timer=None
        self.full=self.preview=self.mask=self.base=self.current_image=None
        self.undo=[];self.previous=None;self.canvas_box=None;self.checker=None
        self.title('FilmLab · 로컬 누끼')
        self.geometry('920x685');self.minsize(650,530);self.configure(bg=PANEL)
        self.transient(app.root);self.protocol('WM_DELETE_WINDOW',self.close)
        self.view=tk.StringVar(value='Transparency')
        self.mode=tk.StringVar(value='Keep')
        self.radius=tk.IntVar(value=22)
        self.feather=tk.DoubleVar(value=0)
        self.hint=tk.StringVar(value='사진은 보내지 않아요. 처음에만 약 4.6MB 모델 파일을 받아요.')
        top=tk.Frame(self,bg=PANEL,padx=14,pady=10);top.pack(fill='x')
        app.label(top,'배경 제거',size=14,bold=True).pack(side='left')
        app.label(top,source.name,fg=MUTED).pack(side='left',padx=12)
        self.save_button=ttk.Button(top,text='투명 PNG 저장',style='Action.TButton',command=self.save)
        self.save_button.pack(side='right')
        self.save_button.state(['disabled'])
        bottom=tk.Frame(self,bg=PANEL,padx=14,pady=9);bottom.pack(side='bottom',fill='x')
        app.label(bottom,variable=self.hint,fg=MUTED).pack(side='left',fill='x',expand=True)
        self.tools=tk.Frame(self,bg=PANEL,padx=12,pady=5);self.tools.pack(side='bottom',fill='x')
        for label,value in [('살리기','Keep'),('지우기','Erase')]:
            tk.Radiobutton(self.tools,text=label,value=value,variable=self.mode,indicatoron=False,
                           bg=EDGE,fg=FG,selectcolor='#674b3a',activebackground=EDGE,activeforeground=FG,
                           highlightcolor=ACCENT,highlightbackground=PANEL,bd=0,padx=9,pady=6).pack(side='left',padx=2)
        app.label(self.tools,'브러시').pack(side='left',padx=(8,4))
        ttk.Spinbox(self.tools,from_=3,to=180,increment=1,width=4,textvariable=self.radius).pack(side='left')
        app.label(self.tools,'경계 부드럽게').pack(side='left',padx=(9,4))
        ttk.Spinbox(self.tools,from_=0,to=8,increment=.5,width=4,textvariable=self.feather,
                    command=self.draw).pack(side='left')
        ttk.Button(self.tools,text='실행 취소',command=self.undo_stroke).pack(side='right',padx=2)
        ttk.Button(self.tools,text='자동 결과로',command=self.reset_mask).pack(side='right',padx=2)
        modes=tk.Frame(self,bg=PANEL,padx=12,pady=4);modes.pack(side='bottom',fill='x')
        for label,value in [('투명 결과','Transparency'),('배경 제거 전','Original'),('마스크 보기','Mask')]:
            tk.Radiobutton(modes,text=label,value=value,variable=self.view,command=self.draw,
                           indicatoron=False,bg=EDGE,fg=FG,selectcolor='#674b3a',activebackground=EDGE,
                           activeforeground=FG,highlightcolor=ACCENT,highlightbackground=PANEL,
                           bd=0,padx=8,pady=5).pack(side='left',padx=2)
        self.canvas=tk.Canvas(self,bg='#101115',highlightthickness=0)
        self.canvas.pack(fill='both',expand=True)
        self.canvas.bind('<Configure>',lambda e:self.draw())
        self.canvas.bind('<ButtonPress-1>',self.press)
        self.canvas.bind('<B1-Motion>',self.stroke)
        self.canvas.bind('<ButtonRelease-1>',self.release)
        self.canvas.bind('<Motion>',self.cursor)
        self.canvas.bind('<Leave>',lambda e:self.canvas.delete('cursor'))
        self.bind('<Control-z>',lambda e:self.undo_stroke())
        self.bind('<Escape>',lambda e:self.close())
        self.feather_trace=self.feather.trace_add('write',lambda *_:self.queue_draw())
        self.job=app.cutout_pool.submit(prepare_cutout,source,settings,app.render_native)
        self.timer=self.after(40,self.poll)
        self.grab_set()

    def queue_draw(self):
        if self.paint_timer is None:self.paint_timer=self.after(18,self.draw)

    def feather_amount(self):
        try:return max(0,min(8,float(self.feather.get())))
        except (ValueError,tk.TclError):return 0

    def radius_amount(self):
        try:return max(3,min(180,int(self.radius.get())))
        except (ValueError,tk.TclError):return 22

    def poll(self):
        self.timer=None
        if self.job and self.job.done():
            task=self.job;self.job=None
            try:
                self.full,self.preview,self.base=task.result()
                self.mask=self.base.copy()
                coverage=self.mask.histogram()
                fg=sum(coverage[160:])/max(1,self.mask.width*self.mask.height)
                self.hint.set('경계가 애매하면 살리기/지우기로 고친 뒤 저장하세요.' if .03<fg<.94 else
                              '경계가 불확실해요. 마스크 보기에서 확인하고 브러시로 수정하세요.')
                self.save_button.state(['!disabled'])
            except Exception as err:self.hint.set(str(err))
            self.draw()
        if self.save_job and self.save_job.done():
            task=self.save_job;self.save_job=None
            self.save_button.state(['!disabled'])
            try:
                dest=task.result()
                self.hint.set(f'저장 완료 · {self.full.width} × {self.full.height} · {dest.name}')
                self.app.last_output=dest.parent
                self.app.folder_button.pack(side='right')
                self.app.status.set(f'투명 PNG 저장 · {dest.name}')
            except Exception as err:self.hint.set('PNG 저장 실패: '+str(err))
        if self.job or self.save_job:self.timer=self.after(45,self.poll)

    def draw(self):
        if self.paint_timer:
            self.after_cancel(self.paint_timer);self.paint_timer=None
        c=self.canvas;c.delete('all')
        w,h=c.winfo_width(),c.winfo_height()
        if self.mask is None:
            c.create_text(w//2,h//2,text='PC에서 누끼 계산 중…' if self.job else '마스크를 준비하지 못했어요',
                          fill=MUTED,font=('Malgun Gothic',14));return
        scale=min(max(1,w-24)/self.preview.width,max(1,h-24)/self.preview.height)
        sw,sh=max(1,round(self.preview.width*scale)),max(1,round(self.preview.height*scale))
        x,y=(w-sw)//2,(h-sh)//2
        self.canvas_box=(x,y,sw,sh)
        mode=self.view.get()
        if mode=='Original':tile=self.preview.resize((sw,sh),Image.Resampling.BILINEAR)
        elif mode=='Mask':tile=self.mask.resize((sw,sh),Image.Resampling.BILINEAR)
        else:
            if self.checker is None or self.checker.size!=(sw,sh):
                self.checker=Image.new('RGB',(sw,sh),'#555861')
                pen=ImageDraw.Draw(self.checker)
                for yy in range(0,sh,16):
                    for xx in range(0,sw,16):
                        if (xx//16+yy//16)%2:pen.rectangle((xx,yy,xx+15,yy+15),fill='#353842')
            tile=self.checker.copy()
            alpha=self.mask
            if self.feather_amount():
                from PIL import ImageFilter
                alpha=alpha.filter(ImageFilter.GaussianBlur(self.feather_amount()))
            fg=self.preview.resize((sw,sh),Image.Resampling.BILINEAR)
            tile.paste(fg,(0,0),alpha.resize((sw,sh),Image.Resampling.BILINEAR))
        self.current_image=ImageTk.PhotoImage(tile)
        c.create_image(x,y,image=self.current_image,anchor='nw')

    def coordinates(self,e):
        if self.canvas_box is None or self.mask is None or self.view.get()=='Original' or self.save_job:return
        x,y,w,h=self.canvas_box
        if not (x<=e.x<x+w and y<=e.y<y+h):return
        return ((e.x-x)*self.mask.width/w,(e.y-y)*self.mask.height/h,
                self.radius_amount()*self.mask.width/w)

    def cursor(self,e):
        self.canvas.delete('cursor')
        if self.coordinates(e):
            radius=self.radius_amount()
            self.canvas.create_oval(e.x-radius,e.y-radius,e.x+radius,e.y+radius,
                                   outline=ACCENT if self.mode.get()=='Keep' else '#f77785',width=2,tags='cursor')

    def press(self,e):
        if not self.coordinates(e):return
        self.canvas.focus_set()
        self.undo.append(self.mask.copy())
        self.undo=self.undo[-16:]
        self.previous=None
        self.stroke(e)

    def stroke(self,e):
        coords=self.coordinates(e)
        if not coords:
            self.previous=None
            return
        x,y,r=coords
        paint_stroke(self.mask,self.previous,(x,y),r,self.mode.get()=='Keep')
        self.previous=(x,y)
        self.queue_draw()

    def release(self,e):
        self.previous=None
        self.draw();self.cursor(e)

    def undo_stroke(self):
        if self.undo and not self.save_job:
            self.mask=self.undo.pop();self.draw()
        return 'break'

    def reset_mask(self):
        if self.base is not None and not self.save_job:
            self.undo.append(self.mask.copy());self.undo=self.undo[-16:]
            self.mask=self.base.copy();self.draw()

    def save(self):
        if self.mask is None or self.save_job:return
        parent=Path.home()/'Pictures' if self.source==self.app.cutout_sample else self.source.parent
        path=filedialog.asksaveasfilename(parent=self,title='투명 PNG 저장',defaultextension='.png',
                                           initialdir=parent if parent.is_dir() else Path.home(),
                                           initialfile=self.source.stem+'-Cutout.png',
                                           filetypes=[('투명 PNG','*.png')])
        if path:self.start_save(Path(path))

    def start_save(self,path):
        if self.mask is None or self.save_job:return
        self.save_button.state(['disabled'])
        self.hint.set('구도 보정을 반영한 최대 해상도 투명 PNG를 저장하는 중…')
        self.save_job=self.app.cutout_pool.submit(save_transparent,self.full,self.mask.copy(),self.feather_amount(),path)
        if not self.timer:self.timer=self.after(45,self.poll)

    def close(self):
        if self.save_job and not self.save_job.done():
            self.hint.set('저장이 끝난 뒤 창을 닫아주세요.');return
        if self.timer:self.after_cancel(self.timer)
        if self.paint_timer:self.after_cancel(self.paint_timer)
        if self.job:self.job.cancel()
        self.feather.trace_remove('write',self.feather_trace)
        self.grab_release()
        self.destroy()
        self.current_image=None
        self.app.cutout_dialog=None
        for name in ('view','mode','radius','feather','hint'):
            setattr(self,name,None)
