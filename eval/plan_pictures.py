"""Lines up the known rooms of "skv4" (drawn on redrawn plans) with the original pictures of CubiCasa5K, by their walls.

    python eval/plan_pictures.py <folder>

<folder> needs val.jsonl and test.jsonl (Hugging Face Tristan12138/cubicasa5k-skv4), img/<id>.png and big.json, a list of id to path in
v1nz/cubicasa5k-yolo. It fetches the wall labels and writes dev.json (from val) and new.json (from test). Plans whose walls match worse than
0.72, or that skv4 does not call watertight, are left out. Both data sets are for non-commercial use, so nothing of them is in this repository.
"""
import json,cv2,numpy as np,urllib.request,ssl,certifi
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor,ThreadPoolExecutor
import sys
P=Path(sys.argv[1] if len(sys.argv)>1 else "data/research/plans")

def one(r):
    i=r["id"].split("/")[1]; f=P/"img"/f"{i}.png"; l=P/"lab"/f"{i}.txt"
    if not f.exists() or not l.exists() or not r["watertight"]: return None
    H,W=cv2.imread(str(f),0).shape
    polys=[np.array(t[1:],float).reshape(-1,2) for t in (x.split() for x in l.read_text().splitlines()) if t and t[0]=="0" and len(t)>6]
    if len(polys)<4: return None
    A=np.zeros((260,260),np.float32)
    for w in r["gt"]["walls"]: cv2.line(A,*[tuple(int(round(v/4)) for v in w[e]) for e in ("start","end")],1,2)
    ys,xs=np.nonzero(A); y0,y1,x0,x1=ys.min(),ys.max()+1,xs.min(),xs.max()+1; T=cv2.GaussianBlur(A[y0:y1,x0:x1],(0,0),1)
    def at(k):                  # k: big pixels for one pixel of T
        B=np.zeros((int(H/k)+12,int(W/k)+12),np.float32)
        for p in polys: cv2.fillPoly(B,[np.round(p*[W/k,H/k]+4).astype(np.int32)],1)
        if B.shape[0]<T.shape[0] or B.shape[1]<T.shape[1]: return -1,(0,0),k
        S=cv2.matchTemplate(cv2.GaussianBlur(B,(0,0),1)+np.random.default_rng(0).normal(0,.01,B.shape).astype(np.float32),T,cv2.TM_CCOEFF_NORMED); _,v,_,p=cv2.minMaxLoc(S); return v,p,k
    m=max(W,H)/256; best=max((at(k) for k in np.arange(.3*m,1.05*m,.01*m)),key=lambda x:x[0]); best=max([at(k) for k in np.arange(best[2]-.01*m,best[2]+.0101*m,.002*m)]+[best],key=lambda x:x[0])
    v,(x,y),k=best; go=lambda q:[round(float((q[0]/4-x0+x-4)*k),1),round(float((q[1]/4-y0+y-4)*k),1)]
    return {"id":i,"match":round(float(v),3),"rooms":[{"label":q["label"],"polygon":[go(p) for p in q["polygon"]]} for q in r["gt"]["rooms"]]}

if __name__=="__main__":
    c=ssl.create_default_context(cafile=certifi.where()); big=json.load(open(P/"big.json")); (P/"lab").mkdir(exist_ok=True)
    for n in ("val","test"):
        rows=[json.loads(l) for l in open(P/f"{n}.jsonl",encoding="utf-8")]
        def get(r):
            i=r["id"].split("/")[1]; o=P/"lab"/f"{i}.txt"
            if i in big and not o.exists(): o.write_bytes(urllib.request.urlopen(f"https://huggingface.co/datasets/v1nz/cubicasa5k-yolo/resolve/main/{big[i].replace('images/','labels/').replace('.png','.txt')}",context=c,timeout=60).read())
        with ThreadPoolExecutor(6) as t: list(t.map(get,rows))
        with ProcessPoolExecutor(7) as pool: out=[x for x in pool.map(one,rows,chunksize=8) if x]
        good=[x for x in out if x["match"]>=.72 and len(x["rooms"])>=2]; print(n,len(rows),len(out),len(good),np.percentile([x["match"] for x in out],[1,5,20,50]))
        json.dump(good,open(P/f"{'dev' if n=='val' else 'new'}.json","w"))
