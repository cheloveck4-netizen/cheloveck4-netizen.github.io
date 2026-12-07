"""Synchronize only already-public, hash-verified files from the journal origin."""
import concurrent.futures
import datetime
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
ORDER="journal-release-order.json"
RELEASE=re.compile(r"[a-f0-9]{64}")
INDEPENDENT_ROOTS={"library","media/pinterest"}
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
                or path in (MARKER,ORDER,"journal-mirror.json","pinterest-recipes.xml")
                or any(path == root or path.startswith(root + "/") for root in INDEPENDENT_ROOTS) or "\\" in path
                or path in paths or not re.fullmatch(r"[a-f0-9]{40}",entry["sha"])
                or not isinstance(entry["size"],int) or not 0<=entry["size"]<=25*1024**2):
            raise ValueError("Unsafe manifest entry: "+path)
        paths.add(path)
    if not REQUIRED<=paths:raise ValueError("Required website paths missing")
    if sum(e["size"] for e in m["files"])>900*1024**2:raise ValueError("Pages site size limit")
    return paths

def ancestry(manifest):
    order = manifest.get("order")
    if order is None:
        return None
    if (not isinstance(order, dict) or order.get("release") != manifest["release"]
            or not isinstance(order.get("ancestors"), list)):
        raise ValueError("Invalid journal release order")
    chain = order["ancestors"]
    if (any(not isinstance(item, str) or not RELEASE.fullmatch(item) for item in chain)
            or len(set(chain)) != len(chain) or manifest["release"] in chain):
        raise ValueError("Invalid journal release ancestry")
    try:
        created = datetime.datetime.fromisoformat(order["created_at"])
        if created.utcoffset() != datetime.timedelta(0):
            raise ValueError
    except (KeyError, TypeError, ValueError):
        raise ValueError("Invalid journal release date") from None
    return chain


def guard_order(old, current, expected=""):
    old_chain, new_chain = ancestry(old), ancestry(current)
    if expected and (not RELEASE.fullmatch(expected) or
                     (current["release"] != expected and expected not in (new_chain or []))):
        raise RuntimeError("Origin does not contain the requested release")
    if current["release"] == old["release"]:
        if old.get("order") != current.get("order"):
            raise RuntimeError("Release order changed under the same ID")
        return
    if new_chain is None or old["release"] not in new_chain:
        raise RuntimeError("Origin is older than or unrelated to the public journal release")
    if old_chain is not None and new_chain[:len(old_chain) + 1] != old_chain + [old["release"]]:
        raise RuntimeError("Origin history diverges from the public journal release")


def guard_local_roulette(root, old, incoming):
    """Stop a journal sync if the public roulette was edited outside its source."""
    recorded = {e["path"]: e["sha"] for e in old["files"] if e["path"].startswith("roulette/")}
    current = {p.relative_to(root).as_posix(): p for p in (root / "roulette").rglob("*")
               if p.is_file() or p.is_symlink()}
    wanted = {e["path"] for e in incoming["files"] if e["path"].startswith("roulette/")}
    if (recorded.keys() - current.keys() or recorded.keys() - wanted
            or (current.keys() - recorded.keys()) & wanted or any(
                current[name].is_symlink() or sha(current[name].read_bytes()) != digest
                for name, digest in recorded.items())):
        raise RuntimeError("Public roulette differs from the last mirrored snapshot; reconcile its source first")



def homepage_contract(html):
    price=re.findall(r'<h3>Экспресс-программа</h3>\s*</div>\s*<div class="price-amount">([^<]+)</div>',html)
    if len(price)!=1:raise RuntimeError('Cannot verify express-program price')
    placements=set(re.findall(r'href="https://ok\.ru/group/70000060759517"\s+data-social-click="ok"\s+data-placement="(home_menu|home_hero|home_bottom|home_footer)"',html))
    return re.sub(r'\s+','',price[0]),placements

def homepage_design_version(html):
    markers=re.findall(r'<meta\s+name="home-accents-build"\s+content="HOME-ACCENTS-V(\d+)-\d{4}-\d{2}-\d{2}"\s*/?>',html)
    if len(markers)>1:
        raise RuntimeError("Ambiguous homepage design version")
    return int(markers[0]) if markers else 0

def guard_roulette_placement(html):
    from html.parser import HTMLParser
    class Sections(HTMLParser):
        def __init__(self):
            super().__init__()
            self.sections=[]
            self.hero_closed=False
            self.roulette_count=0
            self.placement_ok=False
        def handle_starttag(self,tag,attrs):
            if tag!="section": return
            ident=dict(attrs).get("id","")
            if ident=="roulette-showcase":
                self.roulette_count+=1
                self.placement_ok=self.hero_closed and "top" not in self.sections
            self.sections.append(ident)
        def handle_endtag(self,tag):
            if tag=="section" and self.sections:
                if self.sections.pop()=="top": self.hero_closed=True
    parser=Sections()
    parser.feed(html)
    parser.close()
    if parser.roulette_count!=1 or not parser.placement_ok:
        raise RuntimeError("Roulette showcase must appear once after the complete homepage hero")

def check_roulette_placement_guard():
    hero='<section id="top"><section>library</section><div class="proof-line">experience</div></section>'
    roulette='<section id="roulette-showcase"></section>'
    guard_roulette_placement(hero+roulette)
    for invalid in (hero.replace('</section><div', '</section>'+roulette+'<div',1), hero, hero+roulette+roulette):
        try:
            guard_roulette_placement(invalid)
        except RuntimeError:
            continue
        raise RuntimeError("Roulette placement guard accepted invalid fixture")

def guard_homepage(local,incoming):
    local_html=local.decode('utf-8'); incoming_html=incoming.decode('utf-8')
    current=homepage_contract(local_html); candidate=homepage_contract(incoming_html)
    local_design=homepage_design_version(local_html); incoming_design=homepage_design_version(incoming_html)
    if incoming_design<local_design:
        raise RuntimeError('Journal homepage design would regress: V'+str(local_design)+' -> V'+str(incoming_design)+'. Release the canonical homepage first.')
    if incoming_design>=7:
        check_roulette_placement_guard()
        guard_roulette_placement(incoming_html)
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
    # Explicitly approved and already published MAX/OK posts which are excluded from the journal.
    extra_path = ROOT/".github/vk-extra-published.json"
    if extra_path.exists():
        for record in json.loads(extra_path.read_text(encoding="utf-8")):
            date = dt.datetime.fromisoformat(record["date"].replace("Z","+00:00"))
            if not cutoff <= date <= dt.datetime.now(dt.timezone.utc):
                continue
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}_(?:morning|evening)",record["id"]):
                raise RuntimeError("Invalid VK-only slot")
            if not re.fullmatch(r"https://ok\.ru/group/70000060759517/topic/[0-9]+",record["source"]):
                raise RuntimeError("Invalid confirmed public source")
            # Link to a standalone page, not to the editorial journal.
            slug = record["id"].replace("_","-")
            folder = ROOT/"vk-posts"
            folder.mkdir(exist_ok=True)
            image_path = next((folder/(slug+ext) for ext in (".jpg",".png",".webp") if (folder/(slug+ext)).is_file()),None)
            mime = None
            if image_path is None:
                if urlsplit(record["image"]).netloc != "i.okcdn.ru":
                    raise RuntimeError("Invalid public cover source")
                try:
                    req=urllib.request.Request(record["image"],headers={"User-Agent":"Mozilla/5.0","Accept":"image/jpeg,image/png,image/webp,image/*"})
                    with urllib.request.urlopen(req,timeout=15) as response:
                        data=response.read(5*1024*1024+1)
                    ext = ".jpg" if data[:3]==b"\xff\xd8\xff" else ".png" if data[:8]==b"\x89PNG\r\n\x1a\n" else ".webp" if data[:4]==b"RIFF" and data[8:12]==b"WEBP" else None
                    if 1000<=len(data)<=5*1024*1024 and ext:
                        image_path=folder/(slug+ext)
                        image_path.write_bytes(data)
                    else:
                        print("VK public cover not downloadable in supported format; using source image URL")
                except Exception:
                    print("VK public cover temporarily unavailable; using source image URL")
            if image_path is not None:
                image=domain+"/vk-posts/"+image_path.name
                mime={".jpg":"image/jpeg",".png":"image/png",".webp":"image/webp"}[image_path.suffix]
            else:
                image=record["image"]
            link = domain+"/vk-posts/"+slug+".html"
            if link in seen:
                raise RuntimeError("Duplicate VK-only post")
            title = html.escape(record["title"],quote=True)
            body = "".join("<p>"+re.sub(r"\*\*(.+?)\*\*",r"<strong>\1</strong>",html.escape(p)).replace("\n","<br/>")+"</p>" for p in record["text"].split("\n\n"))
            markup = '<p><img src="'+html.escape(image,quote=True)+'" alt="'+title+'"/></p>'+body
            page = '<!doctype html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>'+title+'</title><link rel="canonical" href="'+link+'"><meta property="og:title" content="'+title+'"><meta property="og:image" content="'+image+'"></head><body style="max-width:720px;margin:2rem auto;padding:1rem;font:18px/1.6 sans-serif"><main><h1>'+title+'</h1>'+markup.replace('<img ','<img style="max-width:100%;height:auto" ')+'<p>Наталья Чернова | Врач-терапевт, нутрициолог</p><p><a href="'+html.escape(record["source"],quote=True)+'">Исходная публикация</a> · <a href="'+domain+'/">Авторский сайт</a></p></main></body></html>'
            (folder/(slug+".html")).write_text(page,encoding="utf-8")
            item=ET.Element("item")
            for tag,value in (("title",record["title"]),("link",link),("description",markup),("pubDate",email.utils.format_datetime(date.astimezone(dt.timezone.utc),usegmt=True))):
                ET.SubElement(item,tag).text=value
            ET.SubElement(item,"guid",isPermaLink="true").text=link
            ET.SubElement(item,"{"+content+"}encoded").text=markup
            if image_path is not None:
                ET.SubElement(item,"enclosure",url=image,type=mime,length=str(image_path.stat().st_size))
            ET.SubElement(item,"{"+media+"}content",url=image,medium="image",**({"type":mime} if mime else {}))
            selected.append((date,link,item))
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

def sync(expected=""):
    old=json.loads(MANIFEST.read_text())
    oldpaths=validate(old)
    current=json.loads(get("journal-mirror.json",8*1024**2))
    paths=validate(current)
    guard_order(old,current,expected)
    if (ROOT / MARKER).read_text().strip() != old["release"]:
        raise RuntimeError("Public release marker disagrees with the previous manifest")
    guard_local_roulette(ROOT, old, current)
    release=current["release"]
    order_data = None
    if current.get("order") is not None:
        order_data = get(ORDER,8*1024**2,release)
        if json.loads(order_data) != current["order"]:
            raise RuntimeError("Origin order differs from its manifest")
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
    # Do not let an older journal release restore a retired channel address.
    # Check only the three navigation pages; historical articles retain their original content.
    old_max = b"https://max.ru/id450400447149_biz"
    new_max = b"https://max.ru/channel_id450400447149_biz"
    for path in ("index.html", "max.html", "media.html"):
        entry = next((e for e in current["files"] if e["path"] == path), None)
        if entry is None:
            raise RuntimeError("Missing MAX navigation page: " + path)
        data = incoming if path == "index.html" else get(path, entry["size"], release)
        if len(data) != entry["size"] or sha(data) != entry["sha"]:
            raise RuntimeError("MAX navigation preflight hash mismatch: " + path)
        if old_max in data or new_max not in data:
            raise RuntimeError("Journal MAX navigation is stale: " + path + "; rebuild canonical source")
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        results=list(pool.map(copy,current["files"]))
    marker()
    for entry in current["files"]:
        if sha((ROOT/entry["path"]).read_bytes())!=entry["sha"]:raise RuntimeError("Final verification failed")
    if (ROOT/"CNAME").read_text().strip()!="xn--c1ajamhiblrj0b.online":raise RuntimeError("Unexpected domain")
    for path in oldpaths-paths:
        (ROOT/path).unlink(missing_ok=True)
    if "vk.xml" in paths:
        import xml.etree.ElementTree as ET
        rss=ET.parse(ROOT/"vk.xml")
        ids=[i.findtext("guid") for i in rss.findall("channel/item")]
        if not ids or len(ids)!=len(set(ids)):
            raise RuntimeError("Invalid confirmed MAX VK feed")
        print("VK RSS: using independent confirmed MAX export",len(ids))
    else:
        vk_feed()
    if order_data is not None:
        (ROOT/ORDER).write_bytes(order_data)
    (ROOT/MARKER).write_text(release+"\n")
    (ROOT/".nojekyll").touch()
    MANIFEST.write_text(json.dumps(current,ensure_ascii=False,indent=1)+"\n")
    print("Verified",len(results),"files; copied",results.count("copied"),"reused",results.count("reused"),"release",release)

if __name__=="__main__":
    import os
    sync(os.environ.get("EXPECTED_JOURNAL_RELEASE", ""))

# 2026-11-28: sync owner-authorized recipe photo repair.

# 2026-11-28: immediately sync complete restored recipe photo archive.
