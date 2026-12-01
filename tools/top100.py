import re, requests, html, json, sys
H={"User-Agent":"Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36","Accept-Language":"de-AT,de;q=0.9"}
for url in sys.argv[1:]:
    r=requests.get(url,headers=H,timeout=30); t=r.text
    print("==",url,r.status_code,len(t))
    seen=set()
    for m in re.finditer(r'href="(/?[a-z0-9\-]+-a(\d{6,8})\.html)[^"]*"[^>]*>(.*?)</a>',t,re.S):
        aid=m.group(2)
        if aid in seen: continue
        name=html.unescape(re.sub(r"<[^>]+>","",m.group(3))).strip()
        if len(name)<5: continue
        seen.add(aid)
        after=t[m.end():m.end()+3000]
        p=re.search(r'€\s*([\d\.]+,\d{2})',after)
        print(f"a{aid} | {name[:90]} | {p.group(1) if p else '?'} | {m.group(1)}")
