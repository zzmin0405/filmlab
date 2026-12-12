
"""Local foreground matting: no image is ever passed to the model downloader."""
from functools import lru_cache
from pathlib import Path
import hashlib
import os
import shutil
import sys
import tempfile
from urllib.request import urlopen

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from engine import SRGB

MODEL_URL='https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx'
MODEL_SHA256='309c8469258dda742793dce0ebea8e6dd393174f89934733ecc8b14c76f4ddd8'
MODEL_DIR=Path(os.environ.get('LOCALAPPDATA',str(Path.home()))) / 'FilmLab' / 'models'
MODEL_PATH=MODEL_DIR/'u2netp.onnx'


def ensure_model():
    if MODEL_PATH.is_file() and hashlib.sha256(MODEL_PATH.read_bytes()).hexdigest()==MODEL_SHA256:
        return MODEL_PATH
    # No photo, filename, edits, API key, or telemetry is included in this request.
    with urlopen(MODEL_URL,timeout=25) as response:
        data=response.read(8_000_000)
    if hashlib.sha256(data).hexdigest()!=MODEL_SHA256:
        raise ValueError('모델 체크섬이 맞지 않아요. 다시 시도해주세요.')
    MODEL_DIR.mkdir(parents=True,exist_ok=True)
    path=None
    try:
        with tempfile.NamedTemporaryFile(dir=MODEL_DIR,suffix='.download',delete=False) as f:
            path=Path(f.name);f.write(data)
        os.replace(path,MODEL_PATH)
    finally:
        if path:path.unlink(missing_ok=True)
    return MODEL_PATH


@lru_cache(maxsize=1)
def cpu_session():
    try: import onnxruntime as ort
    except ImportError as err:
        raise RuntimeError('ONNX Runtime이 없어요. FilmLab 폴더의 setup-cutout.cmd를 한 번 실행하세요.') from err
    opts=ort.SessionOptions()
    opts.intra_op_num_threads=min(4,os.cpu_count() or 1)
    opts.inter_op_num_threads=1
    return ort.InferenceSession(str(ensure_model()),sess_options=opts,providers=['CPUExecutionProvider'])


def predict_mask(photo):
    session=cpu_session()
    rgb=photo.convert('RGB').resize((320,320),Image.Resampling.LANCZOS)
    a=np.asarray(rgb,dtype=np.float32)
    a/=max(1.,float(a.max()))
    mean=np.array((.485,.456,.406),dtype=np.float32)
    std=np.array((.229,.224,.225),dtype=np.float32)
    tensor=np.ascontiguousarray(((a-mean)/std).transpose(2,0,1)[None])
    response=session.run([session.get_outputs()[0].name],{session.get_inputs()[0].name:tensor})[0][0,0]
    lo,hi=float(response.min()),float(response.max())
    if not np.isfinite(response).all() or hi-lo<.0001:
        raise ValueError('피사체 경계를 찾지 못했어요. 배경과 피사체가 뚜렷한 사진으로 시도해보세요.')
    alpha=np.round(np.clip((response-lo)/(hi-lo),0,1)*255).astype('uint8')
    return Image.fromarray(alpha).resize(photo.size,Image.Resampling.LANCZOS)


def prepare_cutout(source,settings,render_full):
    full=render_full(source,settings)
    preview=full.copy()
    preview.thumbnail((1150,1150),Image.Resampling.LANCZOS)
    return full,preview,predict_mask(preview)


def paint_stroke(mask,old,new,radius,keep):
    color=255 if keep else 0
    draw=ImageDraw.Draw(mask)
    x,y=new
    if old is not None:draw.line((*old,x,y),fill=color,width=max(1,round(radius*2)))
    draw.ellipse((x-radius,y-radius,x+radius,y+radius),fill=color)


def with_alpha(photo,alpha,feather=0):
    if feather:alpha=alpha.filter(ImageFilter.GaussianBlur(feather))
    if alpha.size!=photo.size:alpha=alpha.resize(photo.size,Image.Resampling.LANCZOS)
    cut=photo.convert('RGBA')
    cut.putalpha(alpha)
    return cut


def save_transparent(photo,alpha,feather,path):
    path=Path(path)
    if path.suffix.lower()!='.png':raise ValueError('투명 출력은 .png 확장자가 필요해요.')
    if path.exists():raise FileExistsError('이름이 같은 파일이 있어요. 다른 이름으로 저장하세요.')
    cut=with_alpha(photo,alpha,feather)
    temp=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,suffix='.tmp',delete=False) as f:
            temp=Path(f.name);cut.save(f,format='PNG',icc_profile=SRGB,compress_level=4)
        try:os.link(temp,path)
        except FileExistsError:raise
        except OSError:
            with temp.open('rb') as src,path.open('xb') as out:shutil.copyfileobj(src,out)
    finally:
        if temp:temp.unlink(missing_ok=True)
    return path


if __name__=='__main__':
    if sys.argv[1:]!=['--prepare']:raise SystemExit('Usage: python cutout.py --prepare')
    session=cpu_session()
    print('FilmLab cutout is ready:',session.get_providers()[0])
