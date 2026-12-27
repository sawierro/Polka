"""Local PaddleOCR detection and Cyrillic/Latin recognition on CUDA."""
from pathlib import Path
import gpu
import re
import cv2
import numpy as np
import onnxruntime as ort

def session(path):
    options = ort.SessionOptions()
    options.intra_op_num_threads = 1
    options.enable_mem_pattern = False
    options.log_severity_level = 3
    model = ort.InferenceSession(str(path),options,providers=[
        ("CUDAExecutionProvider",{"cudnn_conv_algo_search":"HEURISTIC","cudnn_conv_use_max_workspace":"0","arena_extend_strategy":"kSameAsRequested"})])
    if model.get_providers()[0] != "CUDAExecutionProvider":
        raise RuntimeError("CUDA OCR unavailable")
    return model

class Scanner:
    def __init__(self,english=False):
        folder = Path(__file__).parent
        det = folder/"models/det.onnx"
        self.det = session(det)
        self.rec = session(folder/("models/en5.onnx" if english else "models/cyr5.onnx"))
        self.chars = [""] + self.rec.get_modelmeta().custom_metadata_map["character"].splitlines() + [" "]

    def lines(self, image):
        h,w = image.shape
        scale = 928/max(h,w)
        dw,dh = [max(32,round(s*scale/32)*32) for s in (w,h)]
        sample = cv2.resize(image,(dw,dh)).astype(np.float32)/255
        batch = (sample[None,:,:]-np.array([.485,.456,.406],np.float32)[:,None,None])/np.array([.229,.224,.225],np.float32)[:,None,None]
        mask = self.det.run(None,{self.det.get_inputs()[0].name:batch[None]})[0][0,0]
        binary = cv2.dilate((mask>.28).astype(np.uint8),np.ones((2,14),np.uint8))
        boxes = []
        for contour in cv2.findContours(binary,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[0]:
            x,y,a,b = cv2.boundingRect(contour)
            if a<7 or b<4 or b>dh*.23:
                continue
            pad = max(2,round(b*.26))
            top = max(0,round((y-pad)*h/dh))
            bottom = min(h,round((y+b+pad)*h/dh))
            margin = max(3,round(b*.34))
            left = max(0,round((x-margin)*w/dw))
            right = min(w,round((x+a+margin)*w/dw))
            boxes.append((top,left,bottom,right))
        return sorted(boxes,key=lambda box:(box[0]//12,box[1]))

    def read(self, page):
        bitmap = page.render(scale=min(2.4,2000/max(page.get_size())),grayscale=True)
        try:
            image = bitmap.to_numpy().reshape(bitmap.height,bitmap.width)
            crops = []
            for i,(y,x,b,r) in enumerate(self.lines(image)):
                width = min(2048,max(12,round((r-x)*40/(b-y))))
                crops.append((width,i,cv2.resize(image[y:b,x:r],(width,48))))
            crops.sort()
            lines = [""]*len(crops)
            for start in range(0,len(crops),12):
                subset = crops[start:start+12]
                width = max(96,(subset[-1][0]+31)//32*32)
                tensor = np.zeros((len(subset),3,48,width),np.float32)
                for j,(n,i,crop) in enumerate(subset):
                    tensor[j,:,:,:n] = crop.astype(np.float32)/127.5-1
                preds = self.rec.run(None,{self.rec.get_inputs()[0].name:tensor})[0]
                for (_,i,_),seq in zip(subset,preds.argmax(axis=2)):
                    lines[i] = "".join(self.chars[k] for j,k in enumerate(seq) if k and (not j or k!=seq[j-1]))
            return "\n".join(line.strip() for line in lines if line.strip())
        finally:
            bitmap.close()

from functools import lru_cache
import sqlite3

@lru_cache(maxsize=1)
def scanner(english):
    return Scanner(english)

@lru_cache(maxsize=1)
def page_cache():
    db = sqlite3.connect(Path(__file__).parent/"data/pages.sqlite3",timeout=30,check_same_thread=False)
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("CREATE TABLE IF NOT EXISTS pages(signature TEXT, page INTEGER, text TEXT, PRIMARY KEY(signature,page))")
    return db

@lru_cache(maxsize=2)
def identity(path,size,stamp,created,inode):
    import engine
    return engine.digest(path)

def recognize(path,page,number):
    path = Path(path)
    stat = path.stat()
    key = "lines-v3:"+identity(path,stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns,stat.st_ino)
    if " EN " in path.name:
        key += ":en5"
    cache = page_cache()
    row = cache.execute("SELECT text FROM pages WHERE signature=? AND page=?",(key,number)).fetchone()
    if row:
        return row[0]
    text = scanner(" EN " in path.name).read(page)
    if " EN " not in path.name and len(re.findall('[A-Za-z]',text))>max(12,3*len(re.findall('[А-Яа-я]',text))):
        alternative = scanner(True).read(page)
        if len(alternative)>=.85*len(text):
            text=alternative
    with cache:
        cache.execute("INSERT OR REPLACE INTO pages VALUES(?,?,?)",(key,number,text))
    return text
