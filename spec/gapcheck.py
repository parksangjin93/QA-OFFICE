import re,sys
from datetime import datetime
p=sys.argv[1]
L=re.split(r"\r\n|\r|\n", open(p,"rb").read().decode("utf-8","replace"))
prev=None; gaps=[]; per={}
for i,ln in enumerate(L,1):
    m=re.match(r"(\d\d:\d\d:\d\d\.\d+) \|",ln)
    if not m: continue
    t=datetime.strptime(m.group(1),"%H:%M:%S.%f")
    per[m.group(1)[:5]]=per.get(m.group(1)[:5],0)+1
    if prev and (t-prev[1]).total_seconds()>20: gaps.append((prev[0],i,round((t-prev[1]).total_seconds(),1)))
    prev=(i,t)
print("gaps>20s:",gaps); print("lines/min:",per)
