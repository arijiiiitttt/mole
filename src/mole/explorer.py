"""`mole explore` — one self-contained HTML file: interactive part graph, search, part cards.

No network, no libraries: a tiny force layout + SVG in vanilla JS. Data is embedded as JSON.
"""
from __future__ import annotations

import json
from typing import Dict, List

from .core import Project, file_role, part_file_order

PAGE = r"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>mole · __TITLE__</title>
<style>
:root{--bg:#fbfaf8;--fg:#2b2622;--mut:#7a6f66;--card:#fff;--line:#d9d2ca;--acc:#a8693a;--edge:#b9b0a6}
@media (prefers-color-scheme:dark){:root{--bg:#1b1815;--fg:#ece6df;--mut:#a39a90;--card:#26221e;--line:#3a342e;--acc:#d9955d;--edge:#5b534b}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 system-ui,sans-serif;background:var(--bg);color:var(--fg);display:flex;height:100vh}
#main{flex:1;position:relative;min-width:0}#bar{position:absolute;top:10px;left:10px;right:10px;display:flex;gap:8px;z-index:2}
#q{flex:1;max-width:380px;padding:8px 10px;border:1px solid var(--line);border-radius:8px;background:var(--card);color:var(--fg)}
#hint{color:var(--mut);align-self:center;font-size:12px}svg{width:100%;height:100%;cursor:grab}svg:active{cursor:grabbing}
#side{width:380px;max-width:42vw;border-left:1px solid var(--line);background:var(--card);overflow:auto;padding:16px}
h1{font-size:16px;margin:0 0 4px}h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--mut);margin:16px 0 6px}
.mut{color:var(--mut)}.chip{display:inline-block;border:1px solid var(--line);border-radius:99px;padding:1px 8px;margin:2px 4px 2px 0;font-size:12px;cursor:pointer}
code{background:var(--bg);padding:1px 5px;border-radius:4px;font-size:12px}.f{padding:3px 0;border-bottom:1px dashed var(--line);word-break:break-all}
.node{cursor:pointer}.node circle{stroke:var(--bg);stroke-width:1.5}.node.sel circle{stroke:var(--acc);stroke-width:3}.dim{opacity:.12}
text{fill:var(--fg);font-size:10px;pointer-events:none}.edge{stroke:var(--edge);fill:none;stroke-width:1}
</style></head><body>
<div id="main"><div id="bar"><input id="q" placeholder="search parts, files, symbols…  (Enter)"><span id="hint">drag · scroll to zoom · click a part</span></div>
<svg id="g"><g id="vp"></g></svg></div><div id="side"><h1>__TITLE__</h1><div class="mut" id="sum"></div>
<h2>How to use</h2><div class="mut">Circles are parts (size = tokens, arrows = “depends on”). Click one for its card; search highlights matching parts.</div></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const D=JSON.parse(document.getElementById('data').textContent);
const NS='http://www.w3.org/2000/svg',svg=document.getElementById('g'),vp=document.getElementById('vp'),side=document.getElementById('side');
const el=(t,a={},p)=>{const e=document.createElementNS(NS,t);for(const k in a)e.setAttribute(k,a[k]);if(p)p.appendChild(e);return e};
const h=(t,a={},...kids)=>{const e=document.createElement(t);for(const k in a){if(k==='text')e.textContent=a[k];else if(k==='on')for(const ev in a.on)e.addEventListener(ev,a.on[ev]);else e.setAttribute(k,a[k])}kids.forEach(c=>c&&e.appendChild(c));return e};
document.getElementById('sum').textContent=D.summary;
const idx={};D.parts.forEach((p,i)=>{idx[p.id]=i;p.x=Math.cos(i*2.399)*(60+i*3);p.y=Math.sin(i*2.399)*(60+i*3);p.vx=p.vy=0;p.r=6+Math.min(26,Math.sqrt(p.tokens)/9)});
const hue=s=>{let x=0;for(const c of s)x=(x*31+c.charCodeAt(0))%360;return x};
const E=D.edges.filter(e=>e[0] in idx&&e[1] in idx);
const N=D.parts.length,iters=N>400?120:300;
for(let it=0;it<iters;it++){const a=1-it/iters;
 for(let i=0;i<N;i++){const p=D.parts[i];for(let j=i+1;j<N;j++){const q=D.parts[j];let dx=p.x-q.x,dy=p.y-q.y,d2=dx*dx+dy*dy+.01;if(d2>90000)continue;const f=1800*a/d2,d=Math.sqrt(d2);p.vx+=dx/d*f;p.vy+=dy/d*f;q.vx-=dx/d*f;q.vy-=dy/d*f}}
 for(const [s,t,w] of E){const p=D.parts[idx[s]],q=D.parts[idx[t]];const dx=q.x-p.x,dy=q.y-p.y,d=Math.sqrt(dx*dx+dy*dy)+.01,f=(d-90)*.02*Math.min(2,1+w/10);p.vx+=dx/d*f;p.vy+=dy/d*f;q.vx-=dx/d*f;q.vy-=dy/d*f}
 for(const p of D.parts){p.vx-=p.x*.004;p.vy-=p.y*.004;p.x+=p.vx*.5;p.y+=p.vy*.5;p.vx*=.6;p.vy*=.6}}
const defs=el('defs',{},vp);const mk=el('marker',{id:'ar',viewBox:'0 0 10 10',refX:10,refY:5,markerWidth:5,markerHeight:5,orient:'auto'},defs);el('path',{d:'M0 0L10 5L0 10z',fill:'#999'},mk);
const eg=el('g',{},vp),ng=el('g',{},vp),lines=[];
for(const [s,t,w] of E){const p=D.parts[idx[s]],q=D.parts[idx[t]];lines.push([el('line',{class:'edge','marker-end':'url(#ar)','stroke-width':Math.min(3,.6+w/8)},eg),p,q,s,t])}
const nodes={};
D.parts.forEach(p=>{const g=el('g',{class:'node'},ng);el('circle',{r:p.r,fill:`hsl(${hue(p.name.split('.')[0])} 45% 55%)`},g);
 const t=el('text',{y:p.r+10,'text-anchor':'middle'},g);t.textContent=p.id+' '+p.name.slice(0,18);g.addEventListener('click',()=>show(p.id));nodes[p.id]={g,p}});
function draw(){for(const [l,p,q] of lines){const dx=q.x-p.x,dy=q.y-p.y,d=Math.sqrt(dx*dx+dy*dy)+.01;l.setAttribute('x1',p.x+dx/d*p.r);l.setAttribute('y1',p.y+dy/d*p.r);l.setAttribute('x2',q.x-dx/d*(q.r+3));l.setAttribute('y2',q.y-dy/d*(q.r+3))}
 for(const k in nodes){const {g,p}=nodes[k];g.setAttribute('transform',`translate(${p.x},${p.y})`)}}draw();
let xs=D.parts.map(p=>p.x),ys=D.parts.map(p=>p.y),pad=60;
let vb={x:Math.min(...xs)-pad,y:Math.min(...ys)-pad,w:Math.max(...xs)-Math.min(...xs)+2*pad,h:Math.max(...ys)-Math.min(...ys)+2*pad};
const setVB=()=>svg.setAttribute('viewBox',`${vb.x} ${vb.y} ${vb.w} ${vb.h}`);
function fit(){const r=svg.getBoundingClientRect(),k=r.width/Math.max(1,r.height);if(vb.w/vb.h<k){const nw=vb.h*k;vb.x-=(nw-vb.w)/2;vb.w=nw}else{const nh=vb.w/k;vb.y-=(nh-vb.h)/2;vb.h=nh}setVB()}fit();
svg.addEventListener('wheel',e=>{e.preventDefault();const r=svg.getBoundingClientRect(),k=e.deltaY>0?1.12:.89,mx=vb.x+(e.clientX-r.left)/r.width*vb.w,my=vb.y+(e.clientY-r.top)/r.height*vb.h;vb={x:mx-(mx-vb.x)*k,y:my-(my-vb.y)*k,w:vb.w*k,h:vb.h*k};setVB()},{passive:false});
let drag=null;svg.addEventListener('mousedown',e=>{drag=[e.clientX,e.clientY]});window.addEventListener('mouseup',()=>drag=null);
window.addEventListener('mousemove',e=>{if(!drag)return;const r=svg.getBoundingClientRect();vb.x-=(e.clientX-drag[0])/r.width*vb.w;vb.y-=(e.clientY-drag[1])/r.height*vb.h;drag=[e.clientX,e.clientY];setVB()});
function chips(ids){const d=h('div');ids.forEach(i=>d.appendChild(h('span',{class:'chip',text:i+' '+D.parts[idx[i]].name,on:{click:()=>show(i)}})));if(!ids.length)d.appendChild(h('span',{class:'mut',text:'none'}));return d}
function show(id){const p=D.parts[idx[id]];for(const k in nodes)nodes[k].g.classList.toggle('sel',k===id);
 side.replaceChildren(h('h1',{text:p.id+' · '+p.name}),h('div',{class:'mut',text:p.purpose}),
 h('div',{},h('span',{class:'mut',text:p.files.length+' files · '+p.lines.toLocaleString()+' lines · ~'+p.tokens.toLocaleString()+' tokens'})),
 h('h2',{text:'Keywords'}),h('div',{},...p.keywords.map(k=>h('span',{class:'chip',text:k,on:{click:()=>{q.value=k;find()}}}))),
 h('h2',{text:'Depends on'}),chips(p.deps),h('h2',{text:'Used by'}),chips(p.used),
 h('h2',{text:'Files (reading order)'}),...p.files.map(f=>h('div',{class:'f'},h('code',{text:f.path}),h('span',{class:'mut',text:' '+f.role+(f.syms?' · '+f.syms:'')}))),
 h('h2',{text:'Use it'}),h('div',{},h('code',{text:'mole pack '+p.id+' --budget 8000'})),h('div',{},h('code',{text:'mole show '+p.id})))}
const q=document.getElementById('q');
function find(){const w=q.value.toLowerCase().split(/\s+/).filter(Boolean);for(const k in nodes){const ok=!w.length||w.every(x=>D.parts[idx[k]].t.includes(x));nodes[k].g.classList.toggle('dim',!ok)}
 for(const [l,,,s,t] of lines)l.classList.toggle('dim',w.length&&(nodes[s].g.classList.contains('dim')||nodes[t].g.classList.contains('dim')))}
q.addEventListener('input',find);q.addEventListener('keydown',e=>{if(e.key==='Enter'){const m=D.parts.find(p=>!nodes[p.id].g.classList.contains('dim'));if(m&&q.value)show(m.id)}});
window.addEventListener('resize',fit);
</script></body></html>
"""


def render_explorer(proj: Project) -> str:
    parts: List[Dict] = []
    for p in proj.parts:
        files = []
        for fp in part_file_order(proj, p)[:60]:
            f = proj.files[fp]
            syms = ", ".join(s.name for s in f.symbols if not s.parent and not s.name.startswith("_"))[:60]
            files.append({"path": fp, "role": file_role(proj, fp), "syms": syms})
        blob = " ".join([p.name, p.purpose] + p.keywords + [f["path"] + " " + f["syms"] for f in files]).lower()[:5000]
        parts.append({"id": p.id, "name": p.name, "tokens": p.tokens, "lines": p.lines, "purpose": p.purpose,
                      "keywords": p.keywords, "deps": sorted(p.depends_on), "used": sorted(p.used_by),
                      "files": files, "t": blob})
    edges = [[p.id, q, len(links)] for p in proj.parts for q, links in p.depends_on.items()]
    tot = sum(f.tokens for f in proj.files.values())
    data = {"parts": parts, "edges": edges,
            "summary": f"{len(proj.files):,} files · ~{tot:,} tokens · {len(proj.parts)} parts"}
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return PAGE.replace("__TITLE__", proj.root.name.replace("<", "").replace("&", "")).replace("__DATA__", payload)
