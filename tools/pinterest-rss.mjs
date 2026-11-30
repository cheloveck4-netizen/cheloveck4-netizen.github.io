// Offline, append-only RSS builder. Node.js >=20. No network, no paid services.
// Dry run: node tools/pinterest-rss.mjs ; write: add --write
import {readFileSync,writeFileSync,existsSync,renameSync} from "node:fs";
import {createHash} from "node:crypto";
import {fileURLToPath} from "node:url";
import {recipes} from "../roulette/data.mjs";
function appendPins(xml, manifest, catalog, inspect){
  const domain="https://xn--c1ajamhiblrj0b.online";
  const esc=x=>String(x).replace(/&/g,"&amp;").replace(/</g,"&lt;").replace(/>/g,"&gt;").replace(/"/g,"&quot;").replace(/'/g,"&apos;");
  const unesc=x=>x.replace(/&amp;/g,"&").replace(/&lt;/g,"<").replace(/&gt;/g,">").replace(/&quot;/g,'"').replace(/&apos;/g,"'");
  const field=(s,k)=>{const a=s.match(new RegExp("<"+k+"(?:\\s[^>]*)?>([^<]*)</"+k+">"));if(!a)throw Error("Missing RSS "+k);return unesc(a[1]);};
  const items=[...xml.matchAll(/<item>([\s\S]*?)<\/item>/g)].map(x=>x[1]);
  if(!xml.includes('<rss')||!xml.includes('</channel>')||!xml.includes('</rss>')||!items.length)throw Error("Unexpected RSS format");
  const guids=new Set(), links=new Set(), media=new Set(), byGuid=new Map();
  const canonical=x=>{if(typeof x!=="string"||!x.startsWith(domain+"/"))throw Error("Unclaimed destination "+x);const path=x.slice(domain.length).split(/[?#]/)[0];if(!/^\/roulette\/recipes\/[a-z0-9-]+\.html$/.test(path))throw Error("Invalid recipe path "+path);return path;};
  for(const item of items){const g=field(item,"guid"),l=canonical(field(item,"link"));const img=item.match(/<media:content url="([^"]+)"/)?.[1];if(!img||guids.has(g)||links.has(l)||media.has(img))throw Error("Duplicate/missing existing RSS identity");guids.add(g);links.add(l);media.add(img);byGuid.set(g,item);}
  const rows=new Map(catalog.map(r=>[r.id,r]));
  const seen=new Set(), additions=[];
  for(const p of manifest.pins){
    if(seen.has(p.pin))throw Error("Duplicate manifest number "+p.pin);seen.add(p.pin);
    if(!/^\d{3,}$/.test(p.pin)||p.guid!=="natalya-roulette-pin-"+p.pin)throw Error("Invalid GUID "+p.pin);
    if(guids.has(p.guid)){if(canonical(field(byGuid.get(p.guid),"link"))!==`/roulette/recipes/${p.recipe_id}.html`)throw Error("Existing GUID destination changed "+p.pin);continue;}
    if(p.review_state!=="APPROVED")continue;
    const r=rows.get(p.recipe_id);if(!r||r.status!=="approved"||p.source_status!=="approved"||p.issues?.length||p.card_category!==r.cat||p.card_minutes!==(r.timing?.total??r.prep+r.cook)||p.card_servings!==r.servings)throw Error("Review/catalog mismatch "+p.pin);
    const path=`/roulette/recipes/${r.id}.html`,image=`/media/pinterest/${p.pin}.jpg`;
    if(p.title!==r.title||p.media!==image||canonical(p.link)!==path||links.has(path)||media.has(domain+image))throw Error("Identity/duplicate mismatch "+p.pin);
    if(!p.description||p.description.length>500||!p.description.includes("https://max.ru/id450400447149_biz")||!p.description.includes(domain+"/roulette/"))throw Error("Invalid description "+p.pin);
    const time=new Date(p.pubDate);if(!p.pubDate||!Number.isFinite(time.getTime()))throw Error("Missing stable pubDate "+p.pin);
    const actual=inspect(p,path,image);if(!actual||actual.sha!==p.media_sha||actual.bytes!==p.media_bytes)throw Error("Missing/changed image or recipe page "+p.pin);
    additions.push(`    <item>\n      <title>${esc(p.title)}</title>\n      <link>${esc(p.link)}</link>\n      <guid isPermaLink="false">${esc(p.guid)}</guid>\n      <description>${esc(p.description)}</description>\n      <pubDate>${time.toUTCString()}</pubDate>\n      <enclosure url="${esc(domain+image)}" type="image/jpeg" length="${actual.bytes}" />\n      <media:content url="${esc(domain+image)}" type="image/jpeg" medium="image" />\n    </item>`);
    guids.add(p.guid);links.add(path);media.add(domain+image);
  }
  return {xml:additions.length?xml.replace(/(\s*)<\/channel>/,"\n"+additions.join("\n")+"\n  </channel>"):xml,added:additions.length,existing:items.length};
}
const root=fileURLToPath(new URL("../",import.meta.url));
const file=root+"pinterest-recipes.xml";
const xml=readFileSync(file,"utf8");
const manifest=JSON.parse(readFileSync(root+"media/pinterest-review-draft.json","utf8"));
const inspect=(p,page,image)=>{if(!existsSync(root+page.slice(1)))throw Error("Missing page "+page);const b=readFileSync(root+image.slice(1));if(b[0]!==255||b[1]!==216)throw Error("Not JPEG "+image);return {bytes:b.length,sha:createHash("sha1").update("blob "+b.length+"\0").update(b).digest("hex")};};
const result=appendPins(xml,manifest,recipes,inspect);
if(process.argv.includes("--write")&&result.added){writeFileSync(file+".tmp",result.xml);renameSync(file+".tmp",file);}
console.log(JSON.stringify({existing:result.existing,added:result.added,total:result.existing+result.added,mode:process.argv.includes("--write")?"write":"dry-run"}));
