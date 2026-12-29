const NS='http://www.w3.org/2000/svg',W=360,H=150,L=34,B=20,T=8,R=8;
const tip=document.createElement('div');tip.className='tip';document.querySelector('.viz-root').append(tip);
function el(parent,name,attrs,text){const e=document.createElementNS(NS,name);for(const k in attrs)e.setAttribute(k,attrs[k]);if(text!==undefined)e.textContent=text;parent.append(e);return e}
function nice(span){const p=10**Math.floor(Math.log10(span/3));return [1,2,5,10].map(x=>x*p).find(x=>span/x<=4)}
for(const box of document.querySelectorAll('.chart')){
 const run=RUNS[box.dataset.run],c=run.charts[box.dataset.chart],t=run.t;
 const legend=box.querySelector('.legend');
 if(c.series.length>1)for(const [i,s] of c.series.entries()){const w=document.createElement('span'),k=document.createElement('i');k.style.background=`var(--series-${i+1})`;w.append(k,s.name);legend.append(w)}
 const all=c.series.flatMap(s=>s.y).filter(v=>v!==null).concat(c.include);
 let low=Math.min(...all),high=Math.max(...all);if(high-low<c.least)high=low+c.least;
 const step=nice(high-low);low=Math.floor(low/step)*step;high=Math.ceil(high/step)*step;
 const x=v=>L+(v-t[0])/(t[t.length-1]-t[0]||1)*(W-L-R),y=v=>T+(high-v)/(high-low)*(H-T-B);
 const svg=el(box,'svg',{viewBox:`0 0 ${W} ${H}`,role:'img',tabindex:0,'aria-label':c.name});
 for(let v=low;v<=high+step/2;v+=step){el(svg,'line',{x1:L,x2:W-R,y1:y(v),y2:y(v),stroke:'var(--grid)'});el(svg,'text',{x:L-6,y:y(v)+4,'text-anchor':'end'},+v.toFixed(2))}
 const ts=nice(t[t.length-1]-t[0]);for(let v=Math.ceil(t[0]/ts)*ts;v<=t[t.length-1];v+=ts)el(svg,'text',{x:x(v),y:H-5,'text-anchor':'middle'},+v.toFixed(1)+' s');
 c.series.forEach((s,i)=>{let d='',pen=false;s.y.forEach((v,k)=>{if(v===null){pen=false;return}d+=(pen?'L':'M')+x(t[k]).toFixed(1)+' '+y(v).toFixed(1);pen=true});
  el(svg,'path',{d,fill:'none',stroke:`var(--series-${i+1})`,'stroke-width':2,'stroke-linejoin':'round'})});
 const hair=el(svg,'line',{y1:T,y2:H-B,stroke:'var(--text-secondary)','stroke-width':1,visibility:'hidden'});let at=0;
 const video=document.getElementById('film-'+box.dataset.run);
 function show(k,px,py){at=Math.max(0,Math.min(t.length-1,k));hair.setAttribute('x1',x(t[at]));hair.setAttribute('x2',x(t[at]));hair.setAttribute('visibility','visible');
  tip.replaceChildren();const head=document.createElement('div');head.textContent=t[at].toFixed(1)+' s';tip.append(head);
  c.series.forEach(s=>{const row=document.createElement('div'),b=document.createElement('b');b.textContent=s.y[at]===null?'none':s.y[at]+' '+c.unit;row.append(b,' '+s.name);tip.append(row)});
  tip.style.display='block';tip.style.left=Math.min(px+14,innerWidth-190)+'px';tip.style.top=(py+14)+'px'}
 function hide(){tip.style.display='none';hair.setAttribute('visibility','hidden')}
 svg.addEventListener('pointermove',e=>{const r=svg.getBoundingClientRect(),v=t[0]+((e.clientX-r.left)/r.width*W-L)/(W-L-R)*(t[t.length-1]-t[0]);
  let k=t.findIndex(q=>q>=v);show(k<0?t.length-1:k,e.clientX,e.clientY)});
 svg.addEventListener('pointerleave',hide);svg.addEventListener('blur',hide);
 svg.addEventListener('click',()=>{if(video)video.currentTime=t[at]});
 svg.addEventListener('keydown',e=>{const d={ArrowLeft:-1,ArrowRight:1}[e.key];if(!d)return;e.preventDefault();const r=svg.getBoundingClientRect();show(at+d,r.left+x(t[at])/W*r.width,r.top)});
}
