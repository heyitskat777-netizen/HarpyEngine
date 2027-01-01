/* Private BETA only. All seats observe the same public room. No campaign API or writes. */
function mountRehearsals(container, standalone = false) {
  const root = container.attachShadow({mode:"open"});
  const create = (tag, text = "") => {
    const el = document.createElement(tag);
    el.textContent = text;
    return el;
  };
  const css = create("style", `
    :host{display:block;font:16px/1.55 system-ui;color:#f4efdf}
    *{box-sizing:border-box}h2,h3,p{margin:.45rem 0}h2,h3{font:700 1.6rem Georgia,serif}
    small,label,strong,time{font:600 .78rem/1.5 ui-monospace,monospace;letter-spacing:.05em}
    small,strong{color:#9be2d6}header{border-block:1px solid #496b70;padding:.6rem 0}
    header,nav{display:flex;align-items:center;flex-wrap:wrap;gap:.7rem}
    select,button{font:inherit;min-height:44px;border:1px solid #59858c;color:inherit;
      background:#152b30;padding:.4rem .7rem;border-radius:4px;cursor:pointer;max-width:100%}
    select{flex:1;min-width:min(16rem,100%)}button[aria-pressed=true]{background:#a6e3d4;color:#102127}
    button[data-current=true]{box-shadow:inset 0 -4px #ffc080}
    button:focus-visible,select:focus-visible{outline:3px solid #ffc080}
    aside{background:#193036;border-left:3px solid #ffc080;padding:.6rem .9rem;margin:.75rem 0}
    section{overflow-wrap:anywhere}article{border-top:1px solid #355059;padding:.7rem 0}
    article[data-focus=true]{padding-left:.75rem;border-left:3px solid #9be2d6;background:#13292e}
    time{color:#bad2ce;float:right}p{white-space:pre-wrap}footer{color:#b8cece;font-size:.85rem}
    ol{padding:0;list-style:none}li{display:inline-block;background:#224046;margin:.15rem;padding:.25rem .55rem}
    [hidden]{display:none!important}
  `);
  const header=create("header"), list=create("select"), meta=create("p"), seats=create("nav");
  list.setAttribute("aria-label","Choose rehearsal");
  seats.setAttribute("aria-label","Follow a seat");
  header.append(create("small","PRIVATE REHEARSAL  /  RUN HISTORY"),list);
  const live=create("aside"), info=create("footer"), log=create("section"), beats=create("ol");
  live.setAttribute("role","status");
  const title=create("h2");
  root.append(css,header,title,meta,beats,seats,live,info,log);
  let runs=[], seat="", selected="", previous="";
  if(standalone) {
    const state=new URLSearchParams(location.hash.slice(1));
    selected=state.get("run")||"";seat=state.get("seat")||"";
  }
  function paint(){
    const run=runs.find(x=>x.id===list.value);
    for(const el of [title,meta,beats,seats,info,log])el.hidden=!run;
    if(!run){live.textContent="No run recorded yet. The first rehearsal will appear here.";return;}
    selected=run.id;
    if(!run.seats.some(x=>x.name===seat))seat="";
    if(standalone)location.replace("#"+new URLSearchParams({run:selected,seat}));
    title.textContent=run.title;
    meta.textContent=[run.mode,run.build,run.calls==null?"Calls unavailable":run.calls+" calls",run.usd?"$"+run.usd:"Cost pending or unavailable"].join(" · ");
    const focused=seats.contains(root.activeElement)?root.activeElement.textContent:null;
    seats.replaceChildren();
    for(const member of [{name:"",role:"Watch all"},...run.seats]){
      const b=create("button",member.name||member.role);b.type="button";
      b.setAttribute("aria-pressed",String(member.name===seat));
      b.dataset.current=String(!!member.name&&member.name===run.active);
      b.onclick=()=>{seat=member.name;paint()};seats.append(b);if(focused===b.textContent)b.focus({preventScroll:true});
    }
    const who=run.seats.find(s=>s.name===seat);
    const focus=who?[who.name,who.role,who.control].join(" · "):"All seats";
    const paused=run.status==="Running" && Date.now()-Date.parse(run.updated)>120000;
    const phase=paused?"Last signal · check runner":run.status;
    live.textContent=[phase,run.scene,run.active?(run.active===seat?"Acting now · ":"On turn · ")+run.active:"",focus].filter(Boolean).join("  /  ");
    info.textContent="Read-only · Shared room with the selected seat highlighted"+(run.updated?" · Updated "+run.updated:"");
    beats.replaceChildren();log.replaceChildren();
    let last="";
    for(const event of run.timeline){
      if(event.scene!==last&&event.intensity)beats.append(create("li",event.scene+"  "+event.intensity+"/10"));
      last=event.scene;
    }
    const lines=run.timeline.filter(x=>x.public!==x.scene);
    if(seat){const latest=lines.filter(x=>x.actor===seat).at(-1);log.append(create("p",latest?"Latest from "+seat+" · "+latest.public:"No shared action from this seat yet."));}
    log.append(create("h3",seat?"Following "+seat:"Shared transmissions"));
    if(!lines.length)log.append(create("p",run.status==="Archive"?"No dialogue excerpt available.":"Waiting for the first shared action."));
    for(const event of lines.slice().reverse()){
      const row=create("article");row.dataset.focus=String(seat===event.actor);
      row.append(create("time",event.at?event.at.slice(11,19)+" UTC":""),create("strong",event.actor+" · "+event.scene),create("p",event.public));
      log.append(row);
    }
  }
  list.onchange=()=>{seat="";paint()};
  return next=>{
    const signature=JSON.stringify(next);
    if(signature===previous)return;
    previous=signature;runs=next;list.replaceChildren();
    for(const row of runs){
      const option=create("option",row.status+" · "+row.title+" · "+(row.started?row.started.slice(0,16).replace("T"," ")+" UTC · "+row.id.slice(0,6):row.status==="Archive"?"report excerpts":"current session"));
      option.value=row.id;list.append(option);
    }
    if(runs.some(x=>x.id===selected))list.value=selected;
    paint();
  };
}
