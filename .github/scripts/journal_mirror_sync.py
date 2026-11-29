"""Synchronize only already-public, hash-verified files from the journal origin."""
import concurrent.futures
import hashlib
import json
import pathlib
import re
import time
import urllib.parse
import urllib.request

ROOT=pathlib.Path.cwd()
ORIGIN="https://natalya-journal-site.cheloveck4.workers.dev"
MANIFEST=ROOT/".github/journal-migration-manifest.json"
MARKER="journal-release.txt"
REQUIRED={"index.html","articles/index.html","roulette/index.html","sitemap.xml","pinterest.xml","robots.txt","CNAME"}

def get(path, limit, release="manifest"):
    url=ORIGIN+"/"+urllib.parse.quote(path,safe="/")+"?journal_mirror="+release
    req=urllib.request.Request(url,headers={"User-Agent":"NatalyaJournalMirror/1.0","Accept-Encoding":"identity","Cache-Control":"no-cache"})
    with urllib.request.urlopen(req,timeout=45) as res:
        if res.status!=200 or urllib.parse.urlsplit(res.url).netloc!=urllib.parse.urlsplit(ORIGIN).netloc:
            raise RuntimeError("Unexpected response for "+path)
        data=res.read(limit+1)
        if len(data)>limit: raise RuntimeError("Oversized response: "+path)
        return data

def sha(data):
    return hashlib.sha1(("blob "+str(len(data))+"\0").encode()+data).hexdigest()

def validate(m):
    if not re.fullmatch(r"[a-f0-9]{64}",m["release"]):raise ValueError("Invalid release")
    if not 1<=len(m["files"])<=20000:raise ValueError("Invalid file count")
    paths=set()
    for entry in m["files"]:
        path=entry["path"]
        p=pathlib.PurePosixPath(path)
        if (p.is_absolute() or p.as_posix()!=path or any(x.startswith(".") for x in p.parts)
                or path in (MARKER,"journal-mirror.json") or "\\" in path
                or path in paths or not re.fullmatch(r"[a-f0-9]{40}",entry["sha"])
                or not isinstance(entry["size"],int) or not 0<=entry["size"]<=25*1024**2):
            raise ValueError("Unsafe manifest entry: "+path)
        paths.add(path)
    if not REQUIRED<=paths:raise ValueError("Required website paths missing")
    if sum(e["size"] for e in m["files"])>900*1024**2:raise ValueError("Pages site size limit")
    return paths

def homepage_contract(html):
    price=re.findall(r'<h3>Экспресс-программа</h3>\s*</div>\s*<div class="price-amount">([^<]+)</div>',html)
    if len(price)!=1:raise RuntimeError('Cannot verify express-program price')
    placements=set(re.findall(r'href="https://ok\.ru/group/70000060759517"\s+data-social-click="ok"\s+data-placement="(home_menu|home_hero|home_bottom|home_footer)"',html))
    return re.sub(r'\s+','',price[0]),placements

def guard_homepage(local,incoming):
    current=homepage_contract(local.decode('utf-8')); candidate=homepage_contract(incoming.decode('utf-8'))
    required={'home_menu','home_hero','home_bottom','home_footer'}
    if current[0]!=candidate[0] or not required<=candidate[1]:
        raise RuntimeError('Journal homepage is stale: price or OK links differ. Rebuild source before mirroring.')

# VK RSS is a derived public-only export. It does not change Pinterest or the journal.
def vk_feed():
    import datetime as dt
    import email.utils
    import html
    import xml.etree.ElementTree as ET
    from html.parser import HTMLParser
    from urllib.parse import urljoin, urlsplit
    domain = "https://xn--c1ajamhiblrj0b.online"
    cutoff = dt.datetime.fromisoformat("2026-11-28T20:00:00+05:00")
    media = "http://search.yahoo.com/mrss/"
    atom = "http://www.w3.org/2005/Atom"
    content = "http://purl.org/rss/1.0/modules/content/"
    for prefix, ns in (("media", media), ("atom", atom), ("content", content)):
        ET.register_namespace(prefix, ns)
    class Article(HTMLParser):
        def __init__(self, source):
            super().__init__(convert_charrefs=True)
            self.date = self.image = self.canonical = None
            self.depth = 0
            self.body = []
            self.feed(source)
            self.close()
        def handle_starttag(self, tag, attrs):
            a = dict(attrs)
            if tag == "link" and a.get("rel") == "canonical":
                self.canonical = a.get("href")
            if tag == "meta" and a.get("property") == "og:image":
                self.image = a.get("content")
            if tag == "time" and self.date is None and a.get("datetime"):
                self.date = dt.datetime.fromisoformat(a["datetime"])
            if tag == "div" and "essay" in a.get("class", "").split():
                self.depth = 1
                return
            if not self.depth:
                return
            if tag == "div":
                self.depth += 1
            if tag in {"p","h2","h3","h4","ul","ol","li","strong","em","b","i","blockquote","br"}:
                self.body.append("<"+tag+">")
            elif tag == "a":
                url = urljoin(domain+"/", a.get("href",""))
                if urlsplit(url).scheme in {"https","http"}:
                    self.body.append('<a href="'+html.escape(url,quote=True)+'">')
                else:
                    self.body.append("<a>")
        def handle_endtag(self, tag):
            if not self.depth:
                return
            if tag == "div":
                self.depth -= 1
            elif tag in {"p","h2","h3","h4","ul","ol","li","strong","em","b","i","blockquote","a"}:
                self.body.append("</"+tag+">")
        def handle_data(self, data):
            if self.depth:
                self.body.append(html.escape(data))
    root = ET.Element("rss", version="2.0")
    channel = ET.SubElement(root,"channel")
    for tag,value in (("title","Наталья Чернова — Записки нутрициолога"),("link",domain+"/articles/index.html"),("description","Новые опубликованные материалы авторского журнала"),("language","ru")):
        ET.SubElement(channel,tag).text=value
    ET.SubElement(channel,"{"+atom+"}link",href=domain+"/vk.xml",rel="self",type="application/rss+xml")
    selected = []
    seen = set()
    for record in json.loads((ROOT/"assets/journal-index.json").read_text(encoding="utf-8")):
        path = record["path"]
        if not re.fullmatch(r"/articles/[a-z0-9-]+\.html",path):
            continue
        article = Article((ROOT/path.lstrip("/")).read_text(encoding="utf-8"))
        if article.date is None or article.date.tzinfo is None:
            continue
        if article.date < cutoff or article.date > dt.datetime.now(dt.timezone.utc):
            continue
        link = domain+path
        if article.canonical != link or link in seen or not article.body:
            raise RuntimeError("Invalid VK feed article: "+path)
        image = urljoin(domain+"/",article.image or "")
        img = urlsplit(image)
        if img.scheme!="https" or img.netloc!=urlsplit(domain).netloc or not re.fullmatch(r"/images/[A-Za-z0-9_./-]+\.(?:jpg|jpeg|png)",img.path) or ".." in img.path.split("/"):
            raise RuntimeError("Invalid VK image: "+path)
        image_file = ROOT/img.path.lstrip("/")
        if not image_file.is_file():
            raise RuntimeError("Missing VK image: "+path)
        body = "".join(article.body)
        markup = '<p><img src="'+html.escape(image,quote=True)+'" alt="'+html.escape(record["title"],quote=True)+'"/></p>'+body
        mime = "image/png" if img.path.endswith(".png") else "image/jpeg"
        item=ET.Element("item")
        for tag,value in (("title",record["title"]),("link",link),("description",markup),("pubDate",email.utils.format_datetime(article.date.astimezone(dt.timezone.utc),usegmt=True))):
            ET.SubElement(item,tag).text=value
        ET.SubElement(item,"guid",isPermaLink="true").text=link
        ET.SubElement(item,"{"+content+"}encoded").text=markup
        ET.SubElement(item,"enclosure",url=image,type=mime,length=str(image_file.stat().st_size))
        ET.SubElement(item,"{"+media+"}content",url=image,type=mime,medium="image")
        selected.append((article.date,link,item))
        seen.add(link)
    for _,_,item in sorted(selected,key=lambda x:(x[0],x[1]),reverse=True)[:30]:
        channel.append(item)
    ET.indent(root)
    data = ET.tostring(root, encoding="utf-8", xml_declaration=True)+b"\n"
    check=ET.fromstring(data)
    if len(check.findall("channel/item")) != min(30,len(selected)):
        raise RuntimeError("VK feed validation failed")
    (ROOT/"vk.xml").write_bytes(data)
    print("VK RSS: verified published articles",min(30,len(selected)))

def sync():
    old=json.loads(MANIFEST.read_text())
    oldpaths=validate(old)
    current=json.loads(get("journal-mirror.json",8*1024**2))
    paths=validate(current)
    release=current["release"]
    def marker():
        if get(MARKER,128,release).decode().strip()!=release:raise RuntimeError("Source release changed")
    def copy(entry):
        path=entry["path"]; dest=ROOT/path
        if dest.exists() and sha(dest.read_bytes())==entry["sha"]:return "reused"
        for attempt in range(3):
            try:
                data=get(path,entry["size"],release)
                if len(data)!=entry["size"] or sha(data)!=entry["sha"]:raise RuntimeError("Hash mismatch: "+path)
                dest.parent.mkdir(parents=True,exist_ok=True)
                dest.write_bytes(data)
                return "copied"
            except Exception:
                if attempt==2:raise
                time.sleep(2**attempt)
    marker()
    # Check before touching any tracked site file. The public homepage may
    # have a newer owner-approved price or social links than the source.
    home=next(e for e in current["files"] if e["path"]=="index.html")
    incoming=get("index.html",home["size"],release)
    if len(incoming)!=home["size"] or sha(incoming)!=home["sha"]:
        raise RuntimeError("Homepage preflight hash mismatch")
    guard_homepage((ROOT/"index.html").read_bytes(), incoming)
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(copy,current["files"]))
    marker()
    for entry in current["files"]:
        if sha((ROOT/entry["path"]).read_bytes())!=entry["sha"]:raise RuntimeError("Final verification failed")
    if (ROOT/"CNAME").read_text().strip()!="xn--c1ajamhiblrj0b.online":raise RuntimeError("Unexpected domain")
    for path in oldpaths-paths:
        (ROOT/path).unlink(missing_ok=True)
    vk_feed()
    (ROOT/MARKER).write_text(release+"\n")
    (ROOT/".nojekyll").touch()
    MANIFEST.write_text(json.dumps(current,ensure_ascii=False,indent=1)+"\n")
    print("Verified",len(results),"files; copied",results.count("copied"),"reused",results.count("reused"),"release",release)

if __name__=="__main__":sync()

# 2026-11-28: sync owner-authorized recipe photo repair.

# 2026-11-28: immediately sync complete restored recipe photo archive.
