from dataclasses import dataclass, field, replace
from functools import lru_cache
import hashlib
import io
import math
import os
from pathlib import Path
import shutil
import tempfile

from crop_tools import FULL, crop_pixels
from color_match import apply_match
from film_effects import apply_film_effects
from film_negative import NEGATIVES, build_negative_looks, develop_negative, meter_scene
from film_stocks import apply_film_stock, build_film_stocks
from film_texture import grain_film, soften_film
from sony_lens import parse_sony_lens, sony_lens_correct

import cv2
import numpy as np
import rawpy
from PIL import Image, ImageCms, ImageFilter, ImageOps

RAW_EXT = {'.arw', '.dng', '.nef', '.cr2', '.cr3', '.raf', '.rw2', '.orf'}
EXT = RAW_EXT | {'.jpg', '.jpeg', '.png', '.tif', '.tiff'}
SRGB = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()

@dataclass
class Settings:
    exposure: float = 0
    temp: float = 0
    tint: float = 0
    contrast: float = 0
    highlights: float = 0
    shadows: float = 0
    whites: float = 0
    blacks: float = 0
    saturation: float = 0
    texture: float = 0
    clarity: float = 0
    fade: float = 0
    softness: float = 0
    grain: float = 0
    grain_size: float = 25
    look: str = 'None'
    profile: str = 'Standard'
    mixer: dict = field(default_factory=dict)
    curve: tuple = (0,25,50,75,100)
    rotation: float = 0
    vertical: float = 0
    horizontal: float = 0
    crop_box: tuple = FULL
    crop_ratio: str = 'Free'
    lens_auto: bool = True
    halation: float = 0
    halation_radius: float = 25
    halation_threshold: float = 85
    halation_hue: float = 25
    bloom: float = 0
    bloom_radius: float = 40
    highlight_rolloff: float = 0
    auto_before: dict | None = None
    color_match: dict | None = None
    match_strength: float = 100

COLORS = {'빨강':0, '주황':30, '노랑':60, '초록':120, '청록':180, '파랑':224, '보라':270, '마젠타':320}
NEUTRAL_CURVE=(0,25,50,75,100)
AUTO_TONE_KEYS=('exposure','contrast','highlights','shadows')

@dataclass(frozen=True)
class ExportOptions:
    mode: str = 'Original'
    crop: str = 'Keep'
    quality: int = 95
    sharpen: bool = False
    lossless: bool = False
    resize: str = 'Preset'
    width: int = 0
    height: int = 0
    upscale: bool = False
    subsampling: int = 0

EXPORT_SUFFIX={'Original':'FilmLab','IG1080':'IG1080','IGMobile':'IG1440','IGWeb':'IGweb','DCWebP':'DC'}
CROP_RATIOS={'4:5':(4,5),'3:4':(3,4),'1:1':(1,1),'3:2':(3,2)}
DC_FILE_LIMIT=20_000_000
OUTPUT_EDGE_LIMIT=12000
OUTPUT_AREA_LIMIT=50_000_000
RESIZE_FIELDS={'Preset':(), 'Width':('width',), 'Height':('height',),
               'Long':('width',), 'Fit':('width','height'), 'Exact':('width','height')}

def source_dimensions(path):
    if Path(path).suffix.lower() in RAW_EXT:
        with rawpy.imread(os.fspath(path)) as raw:
            s=raw.sizes
            return (s.height,s.width) if s.flip in (5,6) else (s.width,s.height)
    with Image.open(path) as im:
        return (im.height,im.width) if im.getexif().get(274,1) in (5,6,7,8) else im.size

def export_geometry(size,options):
    w,h=size
    if not export_settings_valid(options):
        raise ValueError('내보내기 설정을 확인하세요.')
    if options.resize=='Exact':
        target=options.width/options.height
        if w/h>target:cw,ch=max(1,round(h*target)),h
        else:cw,ch=w,max(1,round(w/target))
    elif options.crop in CROP_RATIOS:
        rw,rh=CROP_RATIOS[options.crop]
        # An integer ratio keeps 4:5 and 3:4 exact without distorting the photo.
        units=max(1,min(w//rw,h//rh))
        cw,ch=min(w,units*rw),min(h,units*rh)
    else:
        cw,ch=w,h
    x,y=(w-cw)//2,(h-ch)//2
    kind=options.resize
    limit=float('inf') if options.upscale else 1
    if kind=='Width':factor=min(limit,options.width/cw)
    elif kind=='Height':factor=min(limit,options.height/ch)
    elif kind=='Long':factor=min(limit,options.width/max(cw,ch))
    elif kind=='Fit':factor=min(limit,options.width/cw,options.height/ch)
    elif kind=='Exact':
        if limit==1 and (options.width>cw or options.height>ch):
            raise ValueError('원본보다 큰 고정 크기예요. 확대 허용을 켜거나 픽셀 수를 줄여주세요.')
        width,height=options.width,options.height
        factor=None
    elif options.mode=='IG1080':factor=min(1,1080/cw)
    elif options.mode=='IGMobile':factor=min(1,1440/cw)
    elif options.mode=='IGWeb':factor=min(1,1440/min(cw,ch),2160/cw)
    else:factor=1
    if factor is not None:
        width,height=max(1,round(cw*factor)),max(1,round(ch*factor))
    if kind!='Preset' and (max(width,height)>OUTPUT_EDGE_LIMIT or width*height>OUTPUT_AREA_LIMIT):
        raise ValueError('맞춤 크기는 한 변 12,000px, 총 5,000만 픽셀까지 가능해요.')
    return (x,y,x+cw,y+ch),(width,height)

def export_settings_valid(options):
    return (options.mode in EXPORT_SUFFIX and options.crop in {'Keep',*CROP_RATIOS}
            and type(options.quality) is int and 1<=options.quality<=100
            and options.subsampling in (0,1,2)
            and options.resize in RESIZE_FIELDS
            and all(type(getattr(options,k)) is int and 1<=getattr(options,k)<=OUTPUT_EDGE_LIMIT
                    for k in RESIZE_FIELDS[options.resize]))

def geometry_map(size,s):
    w,h=size
    if max(abs(s.rotation),abs(s.vertical),abs(s.horizontal))<.001 or min(w,h)<4:
        return None,(w,h)
    right,bottom=w-1,h-1
    cx,cy=right/2,bottom/2
    v=float(np.clip(s.vertical,-50,50))*.0038
    u=float(np.clip(s.horizontal,-50,50))*.0038
    angle=float(np.clip(s.rotation,-45,45))
    src=np.float32([[0,0],[right,0],[right,bottom],[0,bottom]])
    dst=np.float32([[-v*cx,-u*cy],[right+v*cx,u*cy],
                     [right-v*cx,bottom-u*cy],[v*cx,bottom+u*cy]])
    project=cv2.getPerspectiveTransform(src,dst)
    affine=cv2.getRotationMatrix2D((cx,cy),-angle,1)
    matrix=np.vstack([affine,[0,0,1]])@project
    polygon=cv2.perspectiveTransform(src[None,:,:],matrix)[0].astype(np.float32)
    def fits(scale):
        dx,dy=cx*scale,cy*scale
        return all(cv2.pointPolygonTest(polygon,(xx,yy),False)>=0
                   for xx in (cx-dx,cx+dx) for yy in (cy-dy,cy+dy))
    lo,hi=0.,1.
    for _ in range(21):
        mid=(lo+hi)/2
        if fits(mid):lo=mid
        else:hi=mid
    # Inset by two pixels so interpolation never samples a black exterior edge.
    nw,nh=max(2,math.floor(right*lo)-2),max(2,math.floor(bottom*lo)-2)
    crop=np.array([[1,0,(nw-1)/2-cx],[0,1,(nh-1)/2-cy],[0,0,1]],dtype=np.float64)
    return crop@matrix,(nw,nh)

def prepare_edit_linear(path,settings):
    linear=load_linear(path)
    if settings.lens_auto:
        linear=sony_lens_correct(linear,parse_sony_lens(path))
    return apply_geometry(linear,settings)


def apply_geometry(linear,s):
    h,w=linear.shape[:2];mat,size=geometry_map((w,h),s)
    if mat is None:return linear
    return cv2.warpPerspective(linear,mat,size,flags=cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)

def guide_adjustment(dx,dy,axis):
    if math.hypot(dx,dy)<20:return None
    slope=(math.degrees(math.atan2(dy,dx))+90)%180-90
    if axis=='Vertical':
        slope=(slope+180)%180-90
    if abs(slope)>45:return None
    return -round(slope,2)

def estimate_alignment(linear):
    img=fast_preview(linear,edge=820)
    h,w=img.shape[:2]
    if min(h,w)<65:return None
    # Tone-map for edge detection only; the RAW is never changed by detection.
    gray=cv2.cvtColor(np.clip(srgb_encode(img)*255,0,255).astype(np.uint8),cv2.COLOR_RGB2GRAY)
    gray=cv2.createCLAHE(clipLimit=2.0,tileGridSize=(8,8)).apply(gray)
    edges=cv2.Canny(cv2.GaussianBlur(gray,(3,3),.7),52,136)
    lines=cv2.HoughLinesP(edges,1,np.pi/360,threshold=37,minLineLength=max(35,int(min(h,w)*.135)),
                           maxLineGap=max(5,int(min(h,w)*.025)))
    if lines is None:return None
    candidates=[]
    for x1,y1,x2,y2 in lines[:,0,:]:
        dx,dy=int(x2)-int(x1),int(y2)-int(y1)
        length=math.hypot(dx,dy)
        deg=math.degrees(math.atan2(dy,dx))
        tilt=(deg+45)%90-45
        if abs(tilt)>12:continue
        axis=0 if abs(dx)>=abs(dy) else 1
        pos=((y1+y2)/(2*h) if axis==0 else (x1+x2)/(2*w))
        candidates.append((tilt,min(length,min(h,w)*.55),axis,int(pos*9)))
    if len(candidates)<3:return None
    # Treat nearby parallel lines as one vote so repeated edges don't dominate.
    bins={}
    for tilt,length,axis,position in candidates:
        key=(axis,position,round(tilt/2))
        if key not in bins or length>bins[key][1]:bins[key]=(tilt,length,axis,position)
    votes=list(bins.values())
    best=max(votes,key=lambda v:sum(z[1] for z in votes if abs(z[0]-v[0])<=1.6))
    cluster=[v for v in votes if abs(v[0]-best[0])<=1.6]
    if len(cluster)<3 or len({(v[2],v[3]) for v in cluster})<3:return None
    strength=sum(v[1] for v in cluster)/sum(v[1] for v in votes)
    if strength<.53:return None
    tilt=sum(v[0]*v[1] for v in cluster)/sum(v[1] for v in cluster)
    return 0.0 if abs(tilt)<.25 else round(-tilt,2)

def auto_tone(linear,settings,tone=None):
    """Suggest slider values without changing the selected look, profile, or geometry."""
    sample=fast_preview(linear,edge=500)
    base=replace(settings,**dict.fromkeys(AUTO_TONE_KEYS,0),grain=0)
    def levels(state):
        rgb=render(sample,state,tone=tone).astype(np.float32)/255
        y=cv2.transform(rgb,np.array([[.2126,.7152,.0722]],np.float32))
        return np.percentile(y,(8,15,55,90,97,99.5))
    low,shadow,mid,high,peak,extreme=levels(base)
    if extreme-low<.015 and (mid<.02 or mid>.98):
        return dict.fromkeys(AUTO_TONE_KEYS,0)
    ev=0.0
    if mid<.40:
        # A dark median by itself doesn't mean underexposure. Measure the brightest
        # useful parts as well, and check actual FilmLab output with the selected profile.
        if extreme>.94 or peak>.88: cap=.15
        elif peak>.75:cap=.35
        elif peak>.61:cap=.55
        elif peak<.60 and high<.51:cap=1.25
        else:cap=.75
        target_mid=mid+min(.14,max(.025,(.45-mid)*.50))
        peak_guard=min(.94,max(.79,peak+.055))
        left,right=0.,cap
        for i in range(4):
            trial=right if i==0 else (left+right)/2
            _,_,m,_,p,x=levels(replace(base,exposure=trial))
            if m<=target_mid and p<=peak_guard and x<=max(.975,extreme+.004):
                left=trial
                if i==0:break
            else:right=trial
        ev=math.floor((left+1e-8)*20)/20
    elif mid>.61 and high>.78:
        target=.70 if low>.63 else .57
        ev=max(-.65 if low>.63 else -1.50,min(0.,2.2*math.log2(target/max(mid,.06))))
        ev=round(ev*20)/20
    low,shadow,mid,high,peak,extreme=levels(replace(base,exposure=ev))
    span=high-shadow
    contrast=round(float(np.clip((.57-span)*67,-18,22))) if abs(.57-span)>.065 else 0
    if contrast>0 and mid<.43:
        contrast=round(contrast*float(np.clip((mid-.23)/.20,0,1)))
    highlights=round(-float(np.clip((peak-.79)*185,0,45))) if peak>.84 else 0
    if extreme>.975:highlights=min(highlights,-25)
    shadows=round(float(np.clip((.23-shadow)*143,0,30))) if shadow<.20 and mid<.57 else 0
    if shadow<.065 and peak>.78:shadows=min(shadows,14)
    return {'exposure':ev,'contrast':contrast,'highlights':highlights,'shadows':shadows}

PRESETS = {
    '기본 현상': Settings(),
    '은은한 35mm': Settings(temp=4, contrast=-8, highlights=-14, shadows=7,
                           saturation=-8, fade=5, softness=26, grain=17, grain_size=26, look='Soft'),
    '따뜻한 컬러필름': Settings(temp=8, tint=1, contrast=-6, highlights=-16,
                              saturation=-5, fade=7, softness=19, grain=25, grain_size=31, look='Warm'),
    '흑백 필름': Settings(contrast=12, highlights=-13, shadows=10,
                         fade=6, softness=17, grain=29, grain_size=35, look='Mono'),
}

FUJI_RECIPES = {
    "Reggie’s Portra": Settings(exposure=.15,temp=8,tint=3,
                               contrast=-8,highlights=-14,shadows=12,saturation=5,
                               fade=3,softness=15,grain=14,grain_size=21,look='FujiPortra'),
    'Kodak Gold 200': Settings(exposure=.55,temp=16,tint=2,
                               contrast=0,highlights=-24,shadows=-10,saturation=11,
                               fade=3,softness=25,grain=30,grain_size=23,look='FujiGold'),
    'Agathe의 ACROS Ye': Settings(temp=3,tint=4,contrast=14,highlights=-8,shadows=-34,
                                  fade=1,grain=19,grain_size=50,look='FujiAcros'),
}

LEICA_LOOKS = {
    'Leica · Classic': Settings(temp=8,contrast=15,highlights=-9,shadows=-6,
                                saturation=-15,fade=4,softness=16,grain=12,grain_size=25,
                                look='LeicaClassic',curve=(2,21,50,79,99)),
    'Leica · Chrome': Settings(temp=-1,contrast=8,highlights=-10,saturation=-24,
                               softness=9,look='LeicaChrome',curve=(0,24,51,77,100),
                               mixer={'노랑':(0,-10,0),'파랑':(0,-12,-2)}),
    'Leica · Teal': Settings(temp=-6,tint=-2,contrast=5,highlights=-11,saturation=-12,
                             look='LeicaTeal',curve=(0,24,50,76,99),
                             mixer={'파랑':(-26,4,-4),'초록':(13,-12,-1)}),
}

# Slugs are also the stable look IDs stored in per-photo edit history.
CLIPABAY_NAMES = {
    'warm_film': '웜 필름', 'teal_and_orange': '틸 & 오렌지',
    'cool_morning': '서늘한 아침', 'golden_hour': '골든 아워',
    'faded_matte': '페이드 매트', 'forest_moody': '무디 포레스트',
    'classic_bw': '클래식 흑백', 'noir_bw': '누아르 흑백',
    'vintage_70s': '빈티지 70s', 'bleach_bypass': '블리치 바이패스',
    'clean_punch': '클린 펀치', 'night_blue': '나이트 블루',
    'soft_pastel': '소프트 파스텔', 'neon_night': '네온 나이트',
    'rich_slide': '리치 슬라이드', 'sepia': '세피아',
}
CLIPABAY_LOOKS = {name: Settings(look=slug) for slug, name in CLIPABAY_NAMES.items()}
FILM_STOCKS = build_film_stocks(Settings)
NEGATIVE_LOOKS = build_negative_looks(Settings)


@lru_cache(maxsize=4)
def clipabay_filter(slug):
    """Load the publisher's display-space RGB cube, red index varying fastest."""
    with np.load(Path(__file__).with_name('assets') / 'clipabay.npz', allow_pickle=False) as pack:
        cube = pack[slug]
    return ImageFilter.Color3DLUT(cube.shape[0], cube.reshape(-1, 3))


def load_linear(path, edge=None, half=None):
    path = Path(path)
    if path.suffix.lower() not in EXT:
        raise ValueError('지원하지 않는 확장자예요.')
    if path.suffix.lower() in RAW_EXT:
        with rawpy.imread(os.fspath(path)) as raw:
            a = raw.postprocess(use_camera_wb=True, output_color=rawpy.ColorSpace.sRGB,
                                half_size=bool(edge) if half is None else half, no_auto_bright=True,
                                gamma=(1, 1), output_bps=16)
        if edge and max(a.shape[:2]) > edge:
            ratio = edge / max(a.shape[:2])
            a = cv2.resize(a, (round(a.shape[1]*ratio), round(a.shape[0]*ratio)), interpolation=cv2.INTER_AREA)
        return a.astype(np.float32) / 65535
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im)
        icc = im.info.get('icc_profile')
        im = im.convert('RGB')
        if icc:
            try:
                import io
                im = ImageCms.profileToProfile(im, ImageCms.ImageCmsProfile(io.BytesIO(icc)),
                                               ImageCms.createProfile('sRGB'), outputMode='RGB')
            except (OSError, ValueError, ImageCms.PyCMSError):
                pass
        if edge:
            im.thumbnail((edge, edge), Image.Resampling.LANCZOS)
        a = np.asarray(im, dtype=np.float32) / 255
    return np.where(a <= .04045, a / 12.92, ((a + .055) / 1.055) ** 2.4)

def fast_preview(full, edge=1700):
    h, w = full.shape[:2]
    k = min(1.0, edge/max(h,w))
    return cv2.resize(full, (max(1, round(w*k)), max(1, round(h*k))), interpolation=cv2.INTER_AREA) if k < 1 else full

def srgb_encode(a):
    return np.where(a <= .0031308, a*12.92, 1.055*np.power(np.maximum(a,0),1/2.4)-.055)

def embedded_rgb(raw):
    try:
        thumb=raw.extract_thumb()
        if thumb.format==rawpy.ThumbFormat.JPEG:
            with Image.open(io.BytesIO(thumb.data)) as im:
                im=im.convert('RGB')
                im.thumbnail((480,480),Image.Resampling.BILINEAR)
                return np.asarray(im,dtype=np.float32)/255
        a=np.asarray(thumb.data)
        return fast_preview(a,edge=480).astype(np.float32)/255 if a.ndim==3 and a.shape[2]==3 else None
    except (rawpy.LibRawError,OSError,ValueError):
        return None

def photo_tile(path,size=(44,35)):
    path=Path(path)
    if path.suffix.lower() in RAW_EXT:
        with rawpy.imread(os.fspath(path)) as raw:
            a=embedded_rgb(raw)
            flip=raw.sizes.flip
        if a is not None:
            im=Image.fromarray((np.clip(a,0,1)*255+.5).astype(np.uint8))
            if flip in (5,6) and im.width>im.height:
                im=im.transpose(Image.Transpose.ROTATE_90 if flip==5 else Image.Transpose.ROTATE_270)
            elif flip==3:
                im=im.transpose(Image.Transpose.ROTATE_180)
        else:im=Image.fromarray(render(load_linear(path,edge=max(240,*size)),Settings()))
    else:
        with Image.open(path) as source:
            source.draft('RGB',(max(size)*2,)*2)
            im=ImageOps.exif_transpose(source)
            im.thumbnail(size,Image.Resampling.LANCZOS)
            im=im.convert('RGB')
    pad=Image.new('RGB',size,'#181a1e')
    im.thumbnail(pad.size,Image.Resampling.LANCZOS)
    pad.paste(im,((pad.width-im.width)//2,(pad.height-im.height)//2))
    return pad

def standard_lut(linear, embedded=None):
    # Use camera JPEG for tonal statistics only, never as the rendered photograph.
    axis=np.linspace(0,1,2049)
    fixed=np.interp(axis,[0,.08,.25,.5,.75,1],[0,.095,.33,.61,.84,1])
    if embedded is None:return fixed.astype(np.float32)
    h,w=linear.shape[:2]; jh,jw=embedded.shape[:2]
    ratio=lambda h,w:max(h,w)/max(1,min(h,w))
    if abs(np.log(ratio(h,w)/ratio(jh,jw)))>.24:return fixed.astype(np.float32)
    small=fast_preview(linear,edge=480)
    weights=np.array([[.2126,.7152,.0722]],np.float32)
    source=cv2.transform(srgb_encode(small),weights)
    target=cv2.transform(embedded,weights)
    rank=[3,12,28,50,72,88,96,99]
    xs=np.percentile(source,rank)
    ys=np.percentile(target,rank)
    if xs[-1]-xs[0]<.035 or ys[-1]-ys[0]<.055:
        return fixed.astype(np.float32)
    xs=np.concatenate(([0],xs,[1]))
    mapped=np.clip(ys*.85+xs[1:-1]*.15, xs[1:-1]-.12, xs[1:-1]+.34)
    mapped=np.maximum.accumulate(np.clip(mapped,0,.973))
    ys=np.concatenate(([0],mapped,[1]))
    keep=np.r_[True,(np.diff(xs)>.004)]
    keep[1:-1]&=xs[1:-1]<.996
    keep[-1]=True
    xx=xs[keep]; yy=ys[keep]
    # A short smoothing pass prevents visible changes in slope across percentile anchors.
    lut=np.interp(axis,xx,yy)
    lut=np.convolve(np.pad(lut,12,mode='edge'), np.ones(25)/25, mode='valid')
    lut[0]=0;lut[-1]=1
    return np.maximum.accumulate(lut).astype(np.float32)

def reference_lut(path,linear=None):
    if Path(path).suffix.lower() not in RAW_EXT:return None
    with rawpy.imread(os.fspath(path)) as raw:
        embedded=embedded_rgb(raw)
    if linear is None:linear=load_linear(path,edge=1700)
    return standard_lut(linear,embedded)

def apply_standard_color(a,lut):
    # Scale chroma around the remapped luma, with a small color lift and gamut protection.
    y=cv2.transform(a,np.array([[.2126,.7152,.0722]],np.float32))
    yc=np.clip(y,0,1)
    target=lut[(yc*2048+.5).astype(np.int32)]
    ratio=np.clip((target+.045)/(yc+.045),.70,2.1)*1.045
    a-=y[:,:,None];a*=ratio[:,:,None]
    red,green,blue=a[:,:,0],a[:,:,1],a[:,:,2]
    hi=np.maximum(np.maximum(np.maximum(red,green),blue),1e-5)
    lo=np.maximum(-np.minimum(np.minimum(red,green),blue),1e-5)
    limiter=np.minimum(1,np.minimum((1-target)/hi,target/lo))
    a*=limiter[:,:,None];a+=target[:,:,None]
    return a

def _grain_field(h, w, settings, seed):
    px = max(.8, (.75 + settings.grain_size/45) * max(h,w)/1700)
    rng = np.random.default_rng(seed)
    if px <= 1.02:
        return rng.standard_normal((h,w), dtype=np.float32)
    gh, gw = max(2, int(h/px)), max(2, int(w/px))
    return cv2.resize(rng.standard_normal((gh,gw), dtype=np.float32), (w,h),
                      interpolation=cv2.INTER_LINEAR) * 1.25

def _clipabay(pixels,look):
    return np.array(Image.fromarray(pixels).filter(clipabay_filter(look)))

def render(linear, s, seed=127, tone=None, output_sharpen=False, aligned=False):
    if not aligned:linear=apply_geometry(linear,s)
    negative = s.look in NEGATIVES
    if negative:
        # 미리보기는 전체를 그린 뒤 자르고, 내보내기와 1:1은 이미 자른 배열이 들어온다.
        sample = linear
        if not aligned and s.crop_box!=FULL:
            h,w=linear.shape[:2]
            x,y,r,b=crop_pixels((w,h),s.crop_box,CROP_RATIOS.get(s.crop_ratio))
            sample=linear[y:b,x:r]
        scene=meter_scene(sample,tone if s.profile=='Standard' else None)
        if scene.glow < 1:
            s=replace(s,halation=s.halation*scene.glow,bloom=s.bloom*scene.glow)
    a = np.maximum(linear * (2.0 ** s.exposure), 0)
    a *= np.array([2**(s.temp/175 + s.tint/320), 2**(-s.tint/185),
                   2**(-s.temp/175+s.tint/320)], dtype=np.float32)
    if negative:
        a=develop_negative(a,s.look,scene)
    else:
        a = srgb_encode(a)
        if tone is not None and s.profile=='Standard':
            a=apply_standard_color(a,tone)
    q = cv2.transform(a, np.array([[.2126,.7152,.0722]],np.float32))
    np.clip(q, 0, 1, out=q)
    shadow_mask = (1-q)**2*np.sqrt(q)
    light_mask = q*q*(.35+.65*q)
    a += (shadow_mask*(s.shadows*.005) + light_mask*(s.highlights*.0027))[:,:,None]
    del shadow_mask, light_mask
    if s.whites or s.blacks:
        white=np.maximum(0,(q-.55)/.45)**1.4
        black=np.maximum(0,(.40-q)/.40)**1.3
        a += (white*s.whites*.0019 + black*s.blacks*.0019)[:,:,None]
        del white, black
    a += (((q-.5) * (1 - np.abs(q-.5))) * (s.contrast*.008))[:,:,None]
    if s.look in {'Mono','FujiAcros'}:
        weights = [[.37,.57,.06]] if s.look=='FujiAcros' else [[.31,.52,.17]]
        m = cv2.transform(a,np.array(weights,np.float32))
        a[:] = m[:,:,None]
        del m
        if s.look=='FujiAcros':
            a[:,:,0] -= .005*(1-q)
            a[:,:,2] += .005*(1-q)
    else:
        if s.saturation:
            l2 = cv2.transform(a,np.array([[.2126,.7152,.0722]],np.float32))
            factor = max(0, 1 + s.saturation/100)
            a *= factor
            a += (l2 * (1-factor))[:,:,None]
            del l2
        if s.look == 'Soft':
            a[:,:,1] -= (.004 * (1-q))
            a[:,:,2] -= (.014 * q)
        if s.look == 'Warm':
            a[:,:,0] += (.014*q)
            a[:,:,2] -= (.019*q)
        if s.look in {'FujiPortra','FujiGold'}:
            gold=s.look=='FujiGold'
            green=np.maximum(a[:,:,1]-a[:,:,0],0)
            blue=np.maximum(a[:,:,2]-.5*(a[:,:,0]+a[:,:,1]),0)
            a[:,:,0] += green*(.15 if gold else .10) + q*(.013 if gold else .005)
            a[:,:,1] -= green*(.10 if gold else .07)
            a[:,:,2] -= blue*(.13 if gold else .07) + q*(.020 if gold else .009)
            del green, blue
        if s.look=='LeicaClassic':
            a[:,:,0]+=.008*q
            a[:,:,2]-=.011*q
        if s.look=='LeicaTeal':
            cool=.023*(1-q)*np.sqrt(q)
            a[:,:,0]-=cool*.95
            a[:,:,1]+=cool*.60
            a[:,:,2]+=cool*.82
            del cool
    a=apply_film_stock(a,s.look)
    if s.fade:
        a += (s.fade * .0020 * (1-q)**2)[:,:,None]
    if s.mixer and s.look not in {'Mono','FujiAcros'}:
        a=apply_mixer(a,s.mixer)
    if tuple(s.curve)!=NEUTRAL_CURVE:
        a=apply_curve(a,s.curve)
    if s.texture or s.clarity:
        y=cv2.transform(a,np.array([[.2126,.7152,.0722]],np.float32))
        bump=np.zeros(y.shape,np.float32)
        scale=max(a.shape[:2])/1700
        if s.texture:
            bump+=(y-cv2.GaussianBlur(y,(0,0),max(.4,1.3*scale)))*(s.texture*.011)
        if s.clarity:
            mask=np.clip(1-np.abs(y-.52)*1.9,0,1)
            bump+=(y-cv2.GaussianBlur(y,(0,0),max(.6,4.2*scale)))*mask*(s.clarity*.009)
        a+=bump[:,:,None]
        del y, bump
    effects=bool(s.halation or s.bloom or s.highlight_rolloff)
    clipabay=s.look in CLIPABAY_NAMES
    frame=a
    frame_luma=q
    if (effects or negative) and not aligned and s.crop_box!=FULL:
        # 편집 화면은 나중에 자르므로, 프레임 밖 광원이 안으로 번지지 않게 한다.
        h,w=a.shape[:2]
        x,y,r,b=crop_pixels((w,h),s.crop_box,CROP_RATIOS.get(s.crop_ratio))
        frame=a[y:b,x:r]
        frame_luma=q[y:b,x:r]
    scale=max(frame.shape[:2])/1700
    if negative:
        soften_film(frame,s.softness,scale)
    elif s.softness:
        sigma=max(.26, (.45+s.softness*.018)*scale)
        blur=cv2.GaussianBlur(frame,(0,0),sigma)
        mix=min(.92, s.softness*.013)
        cv2.addWeighted(frame,1-mix,blur,mix,0,dst=frame)
        del blur
    if effects:
        if clipabay:
            # 흑백 LUT를 포함해 룩의 색을 먼저 만든 뒤 광원에 붉은 번짐을 더한다.
            pixels=(np.clip(a,0,1)*255+.5).astype(np.uint8)
            np.multiply(_clipabay(pixels,s.look),1/255,out=a,dtype=np.float32)
            del pixels
        apply_film_effects(frame,s,scale)
    if output_sharpen:
        # A light, final-size pass before grain, so edge sharpening does not amplify the grain.
        blur=cv2.GaussianBlur(a,(0,0),.65)
        cv2.addWeighted(a,1.14,blur,-.14,0,dst=a)
        del blur
    if negative:
        grain_film(frame,s.grain,s.grain_size,scale,seed)
    elif s.grain:
        h,w=frame.shape[:2]
        field=_grain_field(h,w,s,seed)
        weight = .44 + .56*np.clip(1-np.abs(frame_luma-.46)*1.5,0,1)
        frame += (field * weight * (s.grain*.00062))[:,:,None]
    pixels = (np.clip(a,0,1)*255+.5).astype(np.uint8)
    if clipabay and not effects:
        pixels = _clipabay(pixels,s.look)
    if s.color_match and s.match_strength:
        return apply_match(pixels,s.color_match,s.match_strength)
    return pixels

def apply_mixer(rgb, mixer):
    clean={k:np.clip(np.asarray(v,dtype=np.float32),-100,100) for k,v in mixer.items()
           if k in COLORS and isinstance(v,(tuple,list)) and len(v)==3 and any(v)}
    if not clean:return rgb
    blocks=max(1,(len(rgb)+767)//768)
    for region in np.array_split(rgb,blocks):
        hls=cv2.cvtColor(np.clip(region,0,1),cv2.COLOR_RGB2HLS)
        hue=hls[:,:,0]; light=hls[:,:,1]; sat=hls[:,:,2]
        dh=np.zeros_like(hue);dl=np.zeros_like(hue);ds=np.zeros_like(hue)
        for name,(hh,ss,ll) in clean.items():
            center=COLORS[name]; d=np.abs(hue-center);d=np.minimum(d,360-d)
            width=47 if name in {'초록','청록','파랑'} else 35
            w=np.maximum(0,1-d/width)**1.3 * np.clip(sat*4,0,1)
            dh+=w*hh*.43;ds+=w*ss*.01;dl+=w*ll*.0021
        hls[:,:,0]=(hue+dh)%360
        hls[:,:,1]=np.clip(light+dl,0,1)
        hls[:,:,2]=np.clip(sat*(1+ds),0,1)
        region[:]=cv2.cvtColor(hls,cv2.COLOR_HLS2RGB)
    return rgb

def curve_lut(points):
    try:v=np.maximum.accumulate(np.clip(np.asarray(points,dtype=np.float32),0,100))/100
    except (TypeError,ValueError):v=np.asarray(NEUTRAL_CURVE,dtype=np.float32)/100
    if v.shape!=(5,):v=np.asarray(NEUTRAL_CURVE,dtype=np.float32)/100
    slopes=np.diff(v)*4
    tangents=np.zeros(5,np.float32)
    tangents[0],tangents[-1]=slopes[0],slopes[-1]
    for i in range(1,4):
        a,b=slopes[i-1:i+1]
        tangents[i]=2*a*b/(a+b) if a>0 and b>0 else 0
    u=np.linspace(0,4,2049)
    j=np.minimum(u.astype(np.int32),3); t=u-j
    out=(2*t**3-3*t*t+1)*v[j]+(t**3-2*t*t+t)*tangents[j]/4
    out+=(-2*t**3+3*t*t)*v[j+1]+(t**3-t*t)*tangents[j+1]/4
    return np.clip(out,0,1).astype(np.float32)

def apply_curve(a,points):
    y=cv2.transform(a,np.array([[.2126,.7152,.0722]],np.float32))
    idx=np.clip((y*2048+.5).astype(np.int32),0,2048)
    a+=(curve_lut(points)[idx]-y)[:,:,None]
    return a

def seed_for(path):
    return int.from_bytes(hashlib.sha256(Path(path).name.lower().encode()).digest()[:4],'little')

def export_one(src, output, settings, options=None):
    src, output = Path(src), Path(output)
    options=options or ExportOptions()
    if not export_settings_valid(options):raise ValueError('지원하지 않는 내보내기 설정이에요.')
    webp=options.mode=='DCWebP'
    if output.suffix.lower() not in ({'.webp'} if webp else {'.jpg','.jpeg'}):
        raise ValueError('내보내기 형식과 파일 확장자가 달라요.')
    if src.resolve() == output.resolve() or output.exists():
        raise FileExistsError('원본 또는 기존 파일은 덮어쓰지 않아요.')
    tone=reference_lut(src) if settings.profile=='Standard' else None
    linear=prepare_edit_linear(src,settings)
    h,w=linear.shape[:2]
    x,y,a,b=crop_pixels((w,h),settings.crop_box,CROP_RATIOS.get(settings.crop_ratio))
    if (x,y,a,b)!=(0,0,w,h):linear=linear[y:b,x:a]
    h,w=linear.shape[:2]
    box,shape=export_geometry((w,h),options)
    if box!=(0,0,w,h):
        x0,y0,x1,y1=box
        linear=linear[y0:y1,x0:x1]
    if shape!=(linear.shape[1],linear.shape[0]):
        linear=cv2.resize(linear,shape,interpolation=cv2.INTER_CUBIC if shape[0]>linear.shape[1] or shape[1]>linear.shape[0] else cv2.INTER_AREA)
    pixels=render(linear,settings,seed_for(src),tone,output_sharpen=options.sharpen,aligned=True)
    output.parent.mkdir(parents=True,exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=output.parent,suffix='.tmp',delete=False) as handle:
            temp=Path(handle.name)
            image=Image.fromarray(pixels)
            if webp:
                image.save(handle,format='WEBP',quality=options.quality,method=4,
                           lossless=options.lossless,icc_profile=SRGB)
            else:
                image.save(handle,format='JPEG',quality=options.quality,subsampling=options.subsampling,
                           optimize=options.mode!='Original',icc_profile=SRGB)
        if webp and temp.stat().st_size>DC_FILE_LIMIT:
            raise ValueError('디시인사이드의 파일당 20MB 한도를 넘어요. 무손실을 끄거나 품질을 낮춰 다시 내보내세요.')
        try:
            os.link(temp,output)
        except FileExistsError:
            raise
        except OSError:
            with temp.open('rb') as data, output.open('xb') as out:
                shutil.copyfileobj(data,out)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)
    return output

def output_name(path, directory, options=None):
    options=options or ExportOptions()
    mode=options.mode
    ext='.webp' if mode=='DCWebP' else '.jpg'
    suffix=EXPORT_SUFFIX[mode]
    if options.resize!='Preset':
        suffix=f'{options.width}x{options.height}' if options.resize=='Exact' else 'Custom'
        if mode=='DCWebP':suffix='DC-'+suffix
    base = Path(directory) / (Path(path).stem+'-'+suffix+ext)
    out=base
    i=2
    while out.exists():
        out = base.with_stem(base.stem+'-'+str(i))
        i+=1
    return out
