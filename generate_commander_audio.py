"""Generate English Commander narration with Kokoro Michael, locally or in Pages CI."""
import argparse, base64, hashlib, json, os, re, subprocess, time, unicodedata, urllib.request, urllib.parse, urllib.error, wave
from pathlib import Path
import numpy as np
from kokoro_onnx import Kokoro
BASE="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES={"kokoro-v1.0.onnx":"7d5df8ecf7d4b1878015a32686053fd0eebe2bc377234608764cc0ef3636a6c5","voices-v1.0.bin":"bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"}
def download_models(path):
    path.mkdir(parents=True,exist_ok=True)
    for name,digest in FILES.items():
        dest=path/name
        if not dest.exists() or hashlib.file_digest(dest.open("rb"),"sha256").hexdigest()!=digest:
            temp=dest.with_suffix(".tmp")
            subprocess.run(["curl","-fL","--retry","3","--max-time","300",BASE+name,"-o",str(temp)],check=True)
            if hashlib.file_digest(temp.open("rb"),"sha256").hexdigest()!=digest:
                raise RuntimeError("Model checksum failed")
            temp.replace(dest)
def slug(name): return base64.urlsafe_b64encode(name.encode("utf-8")).decode().rstrip("=")
def norm(name):
    return " ".join(re.sub(r"[^\w]+"," ","".join(c for c in unicodedata.normalize("NFKD",name).lower() if not unicodedata.combining(c))).split())
def query(name,method):
    url="https://api.scryfall.com/cards/named?"+urllib.parse.urlencode({method:name})
    for i in range(3):
        time.sleep(.15)
        try:
            req=urllib.request.Request(url,headers={"User-Agent":"SpinThePod-CommanderNarration/1.0","Accept":"application/json"})
            with urllib.request.urlopen(req,timeout=25) as resp:return json.load(resp)
        except urllib.error.HTTPError as ex:
            if ex.code==404:return None
            if ex.code not in (429,500,502,503,504) or i==2:raise
            time.sleep(2**i)
        except (TimeoutError,urllib.error.URLError):
            if i==2:raise
            time.sleep(2**i)
def card_lookup(name):
    c=query(name,"exact")
    if c is None:
        c=query(name,"fuzzy")
        if not c:raise ValueError("Scryfall not found")
        names=[v.get(k,"") for v in [c]+c.get("card_faces",[]) for k in ("name","printed_name","flavor_name") ]
        if norm(name) not in [norm(n) for n in names]:raise ValueError("Scryfall fuzzy match did not match name")
    return c
NUM={0:"zero",1:"one",2:"two",3:"three",4:"four",5:"five",6:"six",7:"seven",8:"eight",9:"nine",10:"ten",11:"eleven",12:"twelve",13:"thirteen",14:"fourteen",15:"fifteen",16:"sixteen",17:"seventeen",18:"eighteen",19:"nineteen",20:"twenty"}
COL={"W":"white","U":"blue","B":"black","R":"red","G":"green","C":"colorless","S":"snow"}
def num(n):return NUM.get(n,str(n))
def token_text(t):
    if t in COL:return COL[t]+" mana"
    if t.isdigit():return num(int(t))+" generic mana"
    if t=="X":return "X"
    if t=="T":return "tap"
    if t=="Q":return "untap"
    if t=="E":return "energy"
    if t=="P":return "two life"
    if "/" in t:return " or ".join(token_text(p) for p in t.split("/"))
    return t
def group_text(match):
    tokens=re.findall(r"\{([^}]+)\}",match.group(0))
    groups=[]
    for t in tokens:
        if groups and groups[-1][0]==t:groups[-1][1]+=1
        else:groups.append([t,1])
    parts=[]
    for t,n in groups:
        if t in COL:parts.append(num(n)+" "+COL[t]+" mana")
        elif t=="E":parts.append(num(n)+" energy")
        else:parts.append(token_text(t) if n==1 else " ".join([token_text(t)]*n))
    return " and ".join(parts)
def spoken(line):
    line=re.sub(r"(?:\{[^}]+\})+",group_text,line)
    line=re.sub(r"([+−-])([0-9]+)\s*/\s*([+−-])([0-9]+)",lambda m:("plus" if m[1]=="+" else "minus")+" "+num(int(m[2]))+" "+("plus" if m[3]=="+" else "minus")+" "+num(int(m[4])),line)
    line=re.sub(r"\b(\d+)/(\d+)\b",lambda m:num(int(m[1]))+"-"+num(int(m[2])),line)
    line=line.replace(" — ",". ").replace(" – ",". ")
    line=re.sub(r"\b(untap|tap):",lambda m:m[1].capitalize()+".",line)
    line=re.sub(r"\(([^()]*)\)",r" \1",line)
    return re.sub(r"\s+"," ",line).strip()
def double_sided(card):
    faces=card.get("card_faces",[])
    return len(faces)==2 and all(f.get("image_uris",{}).get("normal") or f.get("image_uris",{}).get("large") for f in faces)
def lines_for(card,name,face=None):
    if face is not None:
        f=card["card_faces"][face]
        display=name if face==0 else f.get("printed_name") or f["name"]
        text=f.get("oracle_text","")
        if f.get("name") and f["name"]!=display and display in (f.get("printed_name"),f.get("flavor_name")):
            text=text.replace(f["name"],display)
        return [display+"."]+[spoken(l) for l in text.splitlines() if l.strip()]
    if card.get("oracle_text") is not None:
        text=card["oracle_text"]
        if card.get("name")!=name and name in [card.get("printed_name"),card.get("flavor_name")]:
            text=text.replace(card["name"],name)
        return [name+"."]+[spoken(l) for l in text.splitlines() if l.strip()]
    lines=[]
    for f in card.get("card_faces",[]):
        lines += [f.get("name",name)+"."]+[spoken(l) for l in f.get("oracle_text","").splitlines() if l.strip()]
    return lines or [name+"."]
def batch_lookup(names):
    result={}
    for offset in range(0,len(names),70):
        batch=names[offset:offset+70]
        try:
            body=json.dumps({"identifiers":[{"name":n} for n in batch]}).encode()
            req=urllib.request.Request("https://api.scryfall.com/cards/collection",data=body,headers={"Content-Type":"application/json","User-Agent":"SpinThePod-CommanderNarration/1.0","Accept":"application/json"})
            with urllib.request.urlopen(req,timeout=40) as response:cards=json.load(response).get("data",[])
            for c in cards:
                keys=[v.get(k,"") for v in [c]+c.get("card_faces",[]) for k in ("name","printed_name","flavor_name")]
                for name in batch:
                    if norm(name) in [norm(k) for k in keys]: result[name]=c
            time.sleep(.15)
        except Exception as e: print("Batch lookup unavailable; resolving individually:",e,flush=True)
    return result
def commander_names(data):
    return sorted({d[k].strip() for cat in ("pre","b2","b3") for d in data.get(cat,[]) for k in ("commander","commander2") if isinstance(d.get(k),str) and d[k].strip()})
def main():
    p=argparse.ArgumentParser()
    p.add_argument("--decks",default="decks.json");p.add_argument("--output",default="commander-audio");p.add_argument("--models",default=".kokoro-model");p.add_argument("--only",action="append")
    a=p.parse_args()
    names=a.only or commander_names(json.loads(Path(a.decks).read_text(encoding="utf-8-sig")))
    out=Path(a.output);out.mkdir(parents=True,exist_ok=True)
    missing=[n for n in names if not (out/(slug(n)+".mp3")).is_file()]
    print(f"{len(names)} commanders; {len(missing)} new recordings",flush=True)
    if not missing:return
    models=Path(a.models);download_models(models)
    model=Kokoro(str(models/"kokoro-v1.0.onnx"),str(models/"voices-v1.0.bin"))
    failures=[]
    fetched=batch_lookup(missing)
    for i,name in enumerate(missing,1):
        try:
            card=fetched.get(name) or card_lookup(name)
            # Back first: an existing front file means both faces completed.
            for face in ([1,0] if double_sided(card) else [None]):
                stem=slug(name)+("-back" if face==1 else "")
                dest=out/(stem+".mp3")
                if dest.is_file():continue
                lines=lines_for(card,name,face)
                parts=[]
                for line in lines:
                    if not line:continue
                    samples,sr=model.create(line,voice="am_michael",speed=.96,lang="en-us")
                    if len(samples):parts += [samples,np.zeros(int(sr*.7),dtype=np.float32)]
                if not parts:raise ValueError("No audio")
                wavfile=out/(stem+".wav")
                tempfile=out/(stem+".tmp.mp3")
                with wave.open(str(wavfile),"wb") as w:
                    w.setparams((1,2,sr,0,"NONE","not compressed"))
                    w.writeframes((np.clip(np.concatenate(parts[:-1]),-1,1)*32767).astype("<i2").tobytes())
                try:
                    subprocess.run(["ffmpeg","-v","error","-y","-i",str(wavfile),"-c:a","libmp3lame","-b:a","96k",str(tempfile)],check=True)
                    tempfile.replace(dest)
                finally:wavfile.unlink(missing_ok=True);tempfile.unlink(missing_ok=True)
            print(f"[{i}/{len(missing)}] {name}",flush=True)
        except Exception as e:
            failures.append(name);print(f"::warning::{name}: {e}",flush=True)
    if failures:print(f"Missing recordings: {', '.join(failures)}",flush=True)
    print(f"Available: {sum((out/(slug(n)+'.mp3')).exists() for n in names)}/{len(names)}",flush=True)
if __name__=="__main__":main()
