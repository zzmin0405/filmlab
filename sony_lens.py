
"""Read and apply the Sony correction records carried by the ARW TIFF directories.

Tag assignment and fixed-point units can be cross-checked against ExifTool and
darktable's public metadata documentation/source. No external profile is used.
"""
from dataclasses import dataclass
from pathlib import Path
import math
import struct

import cv2
import numpy as np

_ARRAY_TAGS=(0x7037,0x7035,0x7032)
_SONY_MAGIC={b'II': '<', b'MM': '>'}


@dataclass(frozen=True)
class SonyLens:
    distortion: tuple[int,...]
    red: tuple[int,...]
    blue: tuple[int,...]
    vignette: tuple[int,...]


def parse_sony_lens(path) -> SonyLens|None:
    path=Path(path)
    if path.suffix.lower()!='.arw':
        return None
    try:
        with path.open('rb') as fh:
            size=path.stat().st_size
            def read(pos,length):
                if pos<0 or length<0 or pos+length>size:raise ValueError('invalid TIFF offset')
                fh.seek(pos)
                data=fh.read(length)
                if len(data)!=length:raise ValueError('truncated TIFF')
                return data

            head=read(0,8)
            order=_SONY_MAGIC.get(head[:2])
            if not order or struct.unpack_from(order+'H',head,2)[0]!=42:return None
            pending=[struct.unpack_from(order+'I',head,4)[0]]
            visited=set()
            sony=False
            available=None
            while pending and len(visited)<24:
                pos=pending.pop(0)
                if pos in visited or pos<8:continue
                visited.add(pos)
                n=struct.unpack(order+'H',read(pos,2))[0]
                if n>512:continue
                directory=read(pos+2,12*n+4)
                entries={}
                for i in range(n):
                    j=i*12
                    tag,kind,count=struct.unpack_from(order+'HHI',directory,j)
                    entries[tag]=(kind,count,directory[j+8:j+12])
                next_ifd=struct.unpack_from(order+'I',directory,12*n)[0]
                if next_ifd:pending.append(next_ifd)

                def values(tag,kind,width,max_count):
                    entry=entries.get(tag)
                    if not entry or entry[0]!=kind or not 1<=entry[1]<=max_count:return None
                    length=entry[1]*width
                    if length<=4:return entry[2][:length]
                    pointer=struct.unpack(order+'I',entry[2])[0]
                    return read(pointer,length)

                make=values(0x010f,2,1,32)
                if make and make.strip(b'\0 ').upper()==b'SONY':sony=True
                for ptr in (0x014a,0x8769):
                    payload=values(ptr,4,4,12)
                    if payload:pending.extend(x[0] for x in struct.iter_unpack(order+'I',payload))
                data=[]
                for tag in _ARRAY_TAGS:
                    record=values(tag,8,2,64)
                    if not record:break
                    data.append(tuple(x[0] for x in struct.iter_unpack(order+'h',record)))
                if len(data)==3:
                    distortion,ca,vig=data
                    n=distortion[0]
                    if (2<=n<=16 and ca[0]==2*n and vig[0]==n
                        and len(distortion)>=n+1 and len(ca)>=2*n+1 and len(vig)>=n+1):
                        d=distortion[1:n+1];c=ca[1:2*n+1];v=vig[1:n+1]
                        if all(abs(t)<8192 for t in d) and all(abs(t)<4096 for t in c) and all(-500<=t<=16000 for t in v):
                            if any(d+c+v):available=SonyLens(d,c[:n],c[n:],v)
                if sony and available is not None:return available
    except (OSError,ValueError,struct.error):
        return None
    return None


def sony_lens_correct(linear,profile):
    """Inverse radial resampling plus linear-light gain; leaves input untouched."""
    h,w=linear.shape[:2]
    if profile is None or min(w,h)<4 or max(w,h)>=32767:return linear
    lens_steps=(np.arange(len(profile.distortion),dtype=np.float64)+.5)/(len(profile.distortion)-1)
    ratio_g=1+np.asarray(profile.distortion,dtype=np.float64)/16384
    spectral=(1+np.asarray(profile.red)/2097152,np.ones_like(ratio_g),1+np.asarray(profile.blue)/2097152)
    ratios=[ratio_g*factor for factor in spectral]
    brightness=2**(2**(np.asarray(profile.vignette,dtype=np.float64)/8192)-1)
    sample=np.linspace(0,1,257)
    # A common conservative scale prevents any channel sampling outside the image.
    field_scale=max(1.,*(float(np.max(np.interp(sample,lens_steps,factor))) for factor in ratios))
    mid_x=(w-1)/2
    mid_y=(h-1)/2
    diag=math.hypot(mid_x,mid_y)
    x=(np.arange(w,dtype=np.float32)[None,:]-mid_x)/field_scale
    out=np.empty_like(linear)
    for channel,curve in enumerate(ratios):
        plane=np.ascontiguousarray(linear[:,:,channel])
        for start in range(0,h,160):
            end=min(h,start+160)
            y=(np.arange(start,end,dtype=np.float32)[:,None]-mid_y)/field_scale
            r=np.hypot(x,y)/diag
            factor=np.interp(r,lens_steps,curve).astype('float32')
            xx=(mid_x+x*factor).astype('float32',copy=False)
            yy=(mid_y+y*factor).astype('float32',copy=False)
            gain=np.interp(r*factor,lens_steps,brightness).astype('float32')
            section=cv2.remap(plane,xx,yy,cv2.INTER_LINEAR,borderMode=cv2.BORDER_REPLICATE)
            out[start:end,:,channel]=section*gain
    return out
