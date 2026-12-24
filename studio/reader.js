(()=> {
  'use strict';
  const $=s=>document.querySelector(s), $$=s=>Array.from(document.querySelectorAll(s));
  const decode=s=>Uint8Array.fromBase64?Uint8Array.fromBase64(s):Uint8Array.from(atob(s),c=>c.charCodeAt(0));
  const files=new Map();
  for(const link of $$('a[download][href^="data:"]')){
    const [type,b64]=link.getAttribute('href').split(',');
    if(!files.has(link.download))files.set(link.download,URL.createObjectURL(new Blob([decode(b64)],{type:type.slice(5).split(';')[0]})));
    link.href=files.get(link.download);
  }
  const nav=$('nav'),menu=$('#menu');
  function switchMenu(open){menu.setAttribute('aria-expanded',String(open));nav.classList.toggle('expanded',open)}
  menu.onclick=()=>switchMenu(!nav.classList.contains('expanded'));
  $('header').addEventListener('click',e=>{if(e.target.closest('a'))switchMenu(false)});
  document.addEventListener('keydown',e=>{if(e.key==='Escape'&&nav.classList.contains('expanded')){switchMenu(false);menu.focus()}});
  const links=$$('nav a');
  function highlight(){
    const current=links.filter(a=>$(a.hash).getBoundingClientRect().top<innerHeight*.4).at(-1);
    links.forEach(a=>a===current?a.setAttribute('aria-current','location'):a.removeAttribute('aria-current'));
  }
  addEventListener('scroll',highlight,{passive:true});highlight();
})();

// The two lanes are encoded in one file so scrubbing cannot desynchronize them.
// On narrow screens, wrap the second half of each video frame below the first.
(()=>{
 const root=document.querySelector('#isle'),volume=root.querySelector('#mix-volume');
 const $=q=>root.querySelector(q),video=$('#calls-video'),wrap=$('#compare-crossing');
 const mobile=matchMedia('(max-width:680px)'),reduce=matchMedia('(prefers-reduced-motion: reduce)');
 const slider=$('#cross-range'),toggle=$('#cross-toggle'),replay=$('#cross-restart'),bottom=$('#fused-half'),ctx=bottom.getContext('2d');
 const choices=Array.from(root.querySelectorAll('button[data-example]')),full=Number(wrap.dataset.duration);
 const starts=choices.map(button=>Number(button.dataset.start));
 let active=-1,started=false,visible=false,wantsPlay=!reduce.matches,done=false,manual=false;
 const useFrameCallback='requestVideoFrameCallback' in video;
 const cover=new Image();
 const refreshBottom=()=>{
  if(!mobile.matches)return;
  const src=video.readyState>=2&&started?video:cover;
  const w=src.videoWidth||src.naturalWidth,h=src.videoHeight||src.naturalHeight;
  if(w&&h)ctx.drawImage(src,w*14/27,0,w*13/27,h,0,0,bottom.width,bottom.height);
 };
 const update=(now=video.currentTime)=>{
  const selected=Math.max(0,starts.filter(t=>now+.0001>=t).length-1);
  if(active!==selected){
   active=selected;
   wrap.querySelectorAll('[data-timing]').forEach((el,i)=>el.hidden=i!==active);
   choices.forEach((b,i)=>b.setAttribute('aria-pressed',String(i===active)));
   wrap.dataset.example=choices[active].querySelector('span').textContent;
   wrap.dataset.calls=choices[active].dataset.count;
   volume.hidden=wrap.dataset.example!=='Music';
   if(volume.hidden)mute(true);
  }
  slider.value=Math.round(now/full*1200);
  slider.setAttribute('aria-valuetext',choices[active].getAttribute('aria-label')+', '+now.toFixed(1)+' seconds');
  const status=done?'ended':video.paused?'paused':'playing';
  if(wrap.dataset.status!==status){
   wrap.dataset.status=status;
   const title=status==='playing'?'Pause comparison':status==='ended'?'Replay comparison':'Play comparison';
   toggle.setAttribute('aria-label',title);toggle.title=title;
  }
 };
 function animate(_,meta){
  if(!video.seeking&&started&&!done){refreshBottom();update(meta?.mediaTime??video.currentTime)}
  if(useFrameCallback)video.requestVideoFrameCallback(animate);
  else if(!video.paused)requestAnimationFrame(animate);
 }
 if(useFrameCallback)video.requestVideoFrameCallback(animate);
 function mute(yes){
  video.muted=yes;volume.textContent=yes?'Hear mix':'Mute';
  volume.setAttribute('aria-pressed',String(!yes))
 }
 volume.onclick=()=>{
  manual=true;
  if(!video.muted){mute(true);return}
  seek(starts[active]);mute(false);play()
 };
 function play(){
  if(done||video.ended)video.currentTime=0;
  wantsPlay=true;started=true;done=false;
  video.play().catch(e=>{if(e.name!=='AbortError'){wantsPlay=false;update()}});
 }
 function pause(){wantsPlay=false;video.pause();update()}
 const seek=t=>{
  started=true;done=t>=full;
  video.currentTime=Math.min(full,t);
  update(t);
 };
 const restart=()=>{manual=true;seek(0);play()};
 const flip=()=>{manual=true;if(video.paused||done)play();else pause()};
 toggle.onclick=flip;replay.onclick=restart;$('.case-movie').onclick=flip;
 choices.forEach((b,i)=>{b.onclick=()=>{manual=true;seek(starts[i]);if(!reduce.matches)play();else pause()}});
 slider.oninput=()=>{const target=Number(slider.value)*full/1200;manual=true;pause();seek(target)};
 video.addEventListener('play',()=>{update();if(!useFrameCallback)requestAnimationFrame(animate)});
 video.addEventListener('pause',()=>update());
 video.addEventListener('ended',()=>{done=true;wantsPlay=false;refreshBottom();update(full)});
 video.addEventListener('seeked',()=>{refreshBottom();update()});
 video.addEventListener('error',()=>{wrap.dataset.status='error';video.controls=true});
 function sync(){
  if(document.hidden||!visible){video.pause();return}
  if(wantsPlay&&video.paused&&!done)play();
 }
 new IntersectionObserver(([entry])=>{
   visible=entry.isIntersecting&&entry.intersectionRatio>=.42;
   sync();
 },{threshold:[0,.42]}).observe($('.case-movie'));
 reduce.addEventListener('change',e=>{if(e.matches)pause();else if(!manual){wantsPlay=true;sync()}});
 mobile.addEventListener('change',refreshBottom);
 document.addEventListener('visibilitychange',sync);
 cover.onload=refreshBottom;cover.src=video.poster;
 update(0);
})();

(()=>{
 const box=document.querySelector('#nano-film'),clips=[...box.querySelectorAll('video')];
 const rows=Array.from(box.querySelectorAll('[data-movie]')),panels=[...box.querySelectorAll('.nano-film')];
 // A film is a scene and the model that made it. Changing the scene keeps the model.
 let scene=0,take=0
 function choose(nextScene,nextTake,play,focus){
  scene=nextScene;take=nextTake
  rows.forEach((row,i)=>row.setAttribute('aria-pressed',String(i===scene)))
  for(const p of panels){
   const v=p.querySelector('video')
   p.hidden=Number(p.dataset.scene)!==scene||Number(p.dataset.take)!==take
   if(p.hidden){v.pause();continue}
   if(focus)p.querySelector(focus).focus({preventScroll:true})
   if(play){v.currentTime=0;v.play().catch(()=>{})}
  }
 }
 rows.forEach((row,i)=>row.addEventListener('click',()=>choose(i,take,true)))
 for(const p of panels){
  for(const b of p.querySelectorAll('[data-pick]'))b.addEventListener('click',()=>{if(Number(b.dataset.pick)!==take)choose(scene,Number(b.dataset.pick),true,'[data-pick="'+b.dataset.pick+'"]')})
  for(const b of p.querySelectorAll('[data-step]'))b.addEventListener('click',()=>choose((scene+Number(b.dataset.step)+rows.length)%rows.length,take,true,'[data-step="'+b.dataset.step+'"]'))
 }
 const openFilm=()=>{
  const p=panels.find(p=>p.id===location.hash.slice(1))
  if(!p)return
  choose(Number(p.dataset.scene),Number(p.dataset.take),false)
  box.scrollIntoView({block:'start',behavior:'instant'})
 }
 openFilm()
 window.addEventListener('hashchange',openFilm)
 for(const jump of box.querySelectorAll('.nano-seek')){
  const v=jump.closest('.nano-film').querySelector('video')
  jump.onclick=()=>{
   seen.add(v)
   v.pause()
   v.currentTime=Number(jump.dataset.at)
  }
 }
 const seen=new WeakSet(),reduce=matchMedia('(prefers-reduced-motion: reduce)');
 const io=new IntersectionObserver(entries=>{
   for(const entry of entries){
    const v=entry.target;
    if(!entry.isIntersecting&&!v.matches(':fullscreen'))v.pause();
    if(entry.intersectionRatio>.75&&!seen.has(v)){
     seen.add(v);
     if(!reduce.matches&&v.paused&&!v.currentTime)v.play().catch(()=>{});
    }
   }
 },{threshold:[0,.76]})
 for(const v of [...clips,document.querySelector('#blender-film video')].filter(Boolean)){
  const live=v.closest('#blender-film')
  const tools=v.parentElement.closest('.nano-film,#blender-film').querySelector('.film-tools'),btn=tools.querySelector('.film-switch'),slider=tools.querySelector('input'),zoom=tools.querySelector('.film-zoom'),time=tools.querySelector('output');
  const toggle=()=>v.paused?v.play().catch(()=>{}):v.pause();
  const show=()=>{
   const run=!v.paused&&!v.ended;
   btn.setAttribute('aria-label',(run?'Pause':v.ended?'Replay':'Play')+(live?' Lujiazui':' both films'));
   btn.dataset.playing=String(run);
   if(Number.isFinite(v.duration))slider.value=String(1000*v.currentTime/v.duration);
   const seconds=Math.floor(v.currentTime);
   time.textContent=Math.floor(seconds/60)+':'+String(seconds%60).padStart(2,'0');
   slider.setAttribute('aria-valuetext',time.textContent);
  };
  for(const kind of ['play','pause','ended','timeupdate','loadedmetadata'])v.addEventListener(kind,show);
  btn.onclick=toggle;
  v.onclick=()=>{if(!v.controls)toggle()};
  v.controls=false;show();
  if(!live){v.preload='metadata';tools.hidden=false;io.observe(v)}
  else{
   const sound=tools.querySelector('.film-sound')
   const cc=tools.querySelector('.film-cc'),captions=v.textTracks[0]
   let captionChoice=false
   // The three-way film already shows the spoken words in its top bar.
   // Offer larger captions on request.
   const setCaptions=()=>{
    if(!captions){cc.hidden=true;return}
    const show=captionChoice
    captions.mode=show?'showing':'hidden'
    cc.setAttribute('aria-pressed',String(show))
   }
   cc.onclick=()=>{captionChoice=cc.getAttribute('aria-pressed')!=='true';setCaptions()}
   const soundState=()=>{
    setCaptions()
    sound.dataset.muted=String(v.muted)
    sound.setAttribute('aria-label',v.muted?'Unmute':'Mute')
   }
   sound.onclick=()=>{v.muted=!v.muted}
   v.addEventListener('volumechange',soundState)
   v.addEventListener('loadedmetadata',setCaptions)
   soundState()
  }
  slider.oninput=()=>{if(Number.isFinite(v.duration)){v.pause();v.currentTime=v.duration*Number(slider.value)/1000;show()}};
  zoom.hidden=!v.requestFullscreen&&!v.webkitEnterFullscreen;
  zoom.onclick=()=>{if(v.requestFullscreen)v.requestFullscreen().catch(()=>{});else v.webkitEnterFullscreen()};
  v.addEventListener('fullscreenchange',()=>{v.controls=document.fullscreenElement===v});
  v.addEventListener('error',()=>{v.controls=true;tools.hidden=true});
 }
 const root=document.getElementById('live-edit');
 if(!root)return;
 const f=q=>root.querySelector(q),range=f('input'),data=JSON.parse(f('#live-steps').textContent);
 const max=Math.ceil(Math.max(...data.flatMap(r=>[r.on,r.off])));
 function jump(i){
  range.value=String(Math.min(data.length,Math.max(0,i)));
  const n=+range.value,r=data[n-1]||{on:0,off:0,command:'Original scene before the first edit.'};
  const cmd=n?'“'+r.command+'”':r.command;
  f('output').textContent=String(n).padStart(2,'0');f('.live-command').textContent=cmd;
  range.setAttribute('aria-valuetext','Step '+n+' of 20. '+cmd);
  f('.live-frame img').style.transform='translate('+(-100*(n%3)/3)+'%,'+(-100*Math.floor(n/3)/7)+'%)';
  f('#live-prev').disabled=n===0;f('#live-next').disabled=n===data.length;
  for(const arm of ['off','on']){
   f('.'+arm+' strong').textContent=r[arm].toFixed(2)+' s';
   f('.'+arm+' i').style.width=(100*r[arm]/max)+'%';
  }
 }
 range.oninput=()=>jump(+range.value);
 for(const [button,add] of [['#live-prev',-1],['#live-next',1]])f(button).onclick=()=>jump(+range.value+add);
 jump(+range.value);
})();

(()=>{
 const clip=document.querySelector('#blender-film video'),play=document.querySelector('.sky-play')
 if(!clip||!play)return
 const tools=document.querySelector('#blender-film .film-tools')
 const show=()=>{clip.controls=false;tools.hidden=true;play.hidden=false}
 show()
 play.addEventListener('click',()=>{
  play.hidden=true
  tools.hidden=false
  tools.querySelector('.film-switch').focus({preventScroll:true})
  clip.play().catch(()=>{if(!clip.error)show()})
 })
 clip.addEventListener('error',()=>{clip.controls=true;play.hidden=true})
 clip.addEventListener('ended',()=>{
  const focus=document.activeElement===clip||tools.contains(document.activeElement)
  if(document.fullscreenElement===clip)document.exitFullscreen().catch(()=>{})
  clip.load()
  show()
  if(focus)play.focus({preventScroll:true})
 })
 new IntersectionObserver(([e])=>{
  if(!e.isIntersecting&&!clip.matches(':fullscreen')&&!clip.webkitDisplayingFullscreen&&document.pictureInPictureElement!==clip)clip.pause()
 }).observe(clip)
 const session=document.getElementById('live-session')
 function deepLink(){
  const target=document.getElementById(location.hash.slice(1))
  const extras=document.getElementById('real-time')
  if(!target||!extras||!extras.contains(target))return
  extras.open=true
  if(location.hash!=='#live-edit'){
   target.scrollIntoView({block:'start',behavior:'instant'})
   return
  }
  session.open=true
  document.getElementById('live-edit').scrollIntoView({block:'start',behavior:'instant'})
 }
 deepLink()
 window.addEventListener('hashchange',deepLink)
})();

// One clock for both illustrations. Static SVGs are already in the final state.
;(()=>{
 'use strict'
 const root=document.getElementById('decision')
 if(!root)return
 const $=(node,sel)=>node.querySelector(sel), all=(node,sel)=>Array.from(node.querySelectorAll(sel))
 const bar=$(root,'.fusion-player'), play=$(bar,'[data-motion-play]'),scrub=$(bar,'input')
 const tabs=all(root,'.framework-switch button'),film=$(root,'#film-view')
 const cutButtons=all(film,'[data-view]'),motion=matchMedia('(prefers-reduced-motion: reduce)')
 const narrow=matchMedia('(max-width:694px)')
 const picker=$(root,'.edit-picker'), choices=all(picker,'button'), inputName=$(picker,'[data-input-name]')
 const period=12,length=period*2, clamp=n=>Math.min(1,Math.max(0,n)),ease=v=>v*v*(3-2*v)
 const ramp=(t,a,b)=>ease(clamp((t-a)/(b-a)))
 const attr=(el,key,v)=>{if(el.getAttribute(key)!==String(v))el.setAttribute(key,v)}
 const alpha=(el,v)=>attr(el,'opacity',v.toFixed(3))
 const move=(el,tx,ty,z=1,angle=0)=>attr(el,'transform',`translate(${tx.toFixed(2)} ${ty.toFixed(2)}) scale(${z.toFixed(3)}) rotate(${angle.toFixed(2)})`)
 const setText=(node,text)=>{if(node.textContent!==text)node.textContent=text}
 const cues={
   separate:{request0:[1.12,1.89],pass0:[2.52,3.38],request1:[3.70,4.58],pass1:[5.21,6.21],request2:[6.53,7.53],image:[8.16,9.73]},
   fused:{request0:[1.12,1.89],pass0:[2.52,3.06],pass1:[3.69,4.23],image:[4.86,6.43]}
 }
 // The path length in the SVG is normalized for the drawn line. A packet follows its geometric length.
 function setup(lane) {
   const fused=lane.dataset.lane==='fused',clock=cues[lane.dataset.lane]
   const receipt=$(lane,'[data-receipt]'),state=$(lane,'[data-state]'),actor=$(lane,'[data-actor]'),box=$(lane,'[data-server]')
   const count=$(lane,'[data-count]'),title=$(lane,'[data-server-label]'),swatch=$(lane,'[data-input-dot]')
   const stages=all(lane,'[data-stage]').map(node=>({node,mark:$(node,'[data-done]'),art:$(node,'[data-art]'),scan:$(node,'[data-scan]'),ring:$(node,'[data-focus]')}))
   const calls=all(lane,'[data-call]').map(n=>[$(n,'circle'),$(n,'text')])
   const wires=$(lane,'[data-lines]'),badges=$(lane,'[data-badges]')
   const paths=all(lane,'[data-leg]').map(path=>{
     const key=path.dataset.leg,token=$(lane,'[data-token="'+key+'"]')
     return {key,path,token,distance:path.getTotalLength(),interval:clock[key]}
   })
   return (t,mobile,example,second)=>{
     const assembled=second?1:ramp(t,.10,1.02)
     const sent=Object.keys(clock).filter(k=>k.startsWith('request')&&t>=clock[k][0]).length
     const total=sent
     setText(count,total===1?'1 tool call':total+' tool calls')
     attr(swatch,'fill',second?'#e88b32':example?'#72adca':'#91ad63')
     if(fused)setText(title,'SoL-Studio MCP Server'+(second?(mobile?' · Same script':' · Reusing the same script'):''))
     attr(receipt,'data-revision',second?2:1)
     const end=[clock.pass0[0],clock.pass1[0],clock.image[0]]
     const starts=[clock.request0[1],fused?clock.pass0[1]:clock.request1[1],fused?clock.pass1[1]:clock.request2[1]]
     const handoff=example?['Frames','Film']:['Asset','Scene']
     let status=second?(fused?'Script linked':'Input changed'):(fused?'Linking skills':'Input changed'),accent='#5b6a63',agentLight=0
     if(fused){
       alpha(box,assembled)
       move(box,0,(1-assembled)*3)
       const wireOpacity=second?1:ramp(t,.47,1.12)
       alpha(wires,wireOpacity)
       alpha(badges,wireOpacity)
     }
     paths.forEach(({path,key,token,distance,interval:[a,b]})=>{
       const phase=clamp((t-a)/(b-a)),progress=phase*phase*(3-2*phase)
       const live=t>=a&&t<b,req=key.startsWith('request'),id=+key.slice(-1)
       alpha(path,live?1:1-ramp(t,b,b+.31))
       attr(path,'stroke-dashoffset',(1-progress).toFixed(4))
       if(live){
         if(req){
           status=fused?'Calling look()':'Calling '+(example?['Blender','FFmpeg','delivery'][id]:['Skill A','Skill B','Skill C'][id])
           accent=fused?'#507916':'#96582e'
           agentLight=1-progress
         }else if(key==='image'){
           status='Returning image'
           accent='#336b88'
         }else{
           status=handoff[id]+(fused?' → '+(example?['FFmpeg','delivery'][id]:['Skill B','Skill C'][id]):' → Agent')
           accent=fused?'#507916':'#336b88'
         }
       }
       if(token){
         attr(token,'data-revision',second?2:1)
         alpha(token,live?Math.min(1,phase*6,(1-phase)*6):0)
         if(live){
           const pt=path.getPointAtLength(progress*distance)
           const scale=req?(mobile?.85:1):fused?(mobile?.48:.86):.91
           move(token,pt.x,pt.y,scale*(.66+.34*Math.sin(Math.PI*phase)))
         }
       }
       if(req&&!fused){
         const [circle,num]=calls[id]
         setText(num,String(id+1))
         attr(circle,'fill',live?'#97572a':t>=b?'#f3e1cd':'#fffcf7')
         attr(circle,'stroke',live?'#97572a':'#d6b695')
         attr(num,'fill',live?'#ffffff':'#95582d')
       }
     })
     if(!fused){
       for(let i=0;i<2;i++){
         if(t>=clock['pass'+i][1]&&t<clock['request'+(i+1)][0]){
           agentLight=.95
           status='Next call'
         }
       }
     }
     stages.forEach(({node,mark,ring,art,scan},i)=>{
       const start=starts[i],finish=end[i],p=ramp(t,start-.12,start+.16)-ramp(t,finish-.03,finish+.22)
       // The previous result remains in each dependent stage until that operation reruns.
       attr(node,'data-revision',t>=(start+finish)/2?(second?2:1):(second?1:0))
       const join=fused?1-assembled:0
       const lift=fused?Math.sin(Math.PI*assembled):0
       const rise=ramp(t,finish-.06,finish+.18)
       if(t>=start&&t<finish){
         status=second&&i===0?(example?'Re-rendering':'Updating asset'):(example?['Rendering shot','Assembling film','Checking cuts']:['Creating asset','Building scene','Rendering view'])[i]
         accent=fused?'#507916':'#96582e'
       }
       // Illuminate a fresh image as the operation executes.
       const drawn=ramp(t,start,finish)
       const span=mobile?56:70
       const left=(mobile?(fused?74:80):139)/2-span/2
       alpha(art,.78+.22*drawn)
       alpha(scan,Math.sin(Math.PI*drawn)*.95)
       move(scan,left+drawn*span,0)
       alpha(mark,rise)
       move(mark,0,0,.6+.4*rise)
       alpha(ring,p)
       alpha(node,(fused?.87:.74)+(fused?.13:.26)*ramp(t,start-.18,start+.09))
       // All three pages settle together. The folded corners remain visible inside the server.
       move(node,join*(mobile?[-7,2,6]:[-71,-19,14])[i],join*12-6*lift-2*p,1+.023*p-.105*join,join*[-7.5,4.6,7.5][i])
     })
     const [a,b]=clock.image, done=t>=b
     const x=Number(receipt.dataset.center)
     const launchX=Math.min(Number(receipt.dataset.end),(mobile?342:760)-(example?(mobile?102:121):50))
     const travel=ramp(t,a+.15,b-.09),grow=ramp(t,a,a+.38)
     const exact=done?1:grow*(.72+.28*travel)
     move(receipt,(launchX-x)*(1-travel),-11*(1-grow),exact)
     alpha(receipt,grow)
     if(done){
       status=second?'New preview':'Preview returned'
       accent='#336b88'
       agentLight=1-ramp(t,b,b+.35)
     }
     attr($(actor,'rect'),'fill',agentLight>.1?(done?'#dfedf5':fused?'#e1f0cb':'#fae8d3'):'#f4f7f5')
     move(actor,0,0,1+.04*agentLight)
     if(mobile)status=status.replace('Calling delivery','Call delivery').replace('Frames → FFmpeg','To FFmpeg').replace('Film → delivery','To delivery')
     setText(state,status)
     attr(state,'fill',accent)
   }
 }
 let example=false,requested=!motion.matches,screen=false,t=motion.matches?length:0
 let previous=0,frame=0,current=[],printing=false
 function select(){
   const visible=$(root,example?'#film-view':'#framework-view')
   const svg=$(visible,narrow.matches?'.compact-path':'.wide-path')
   current=all(svg,'[data-lane]').map(setup)
   paint()
 }
 function paint(){
   const second=t>=period
   for(const update of current)update(t-(second?period:0),narrow.matches,example,second)
   const labels=example?['Daylight','Sunset']:['Sage','Amber']
   setText(inputName,example?'Agent changes the light in shot 3':'Agent changes the cube color')
   attr(picker,'data-scene',example?'film':'cube')
   choices.forEach((button,i)=>{
     attr(button,'aria-pressed',String(i===Number(second)))
     setText($(button,'span'),labels[i])
   })
   const value=Math.round(t*100)
   scrub.value=String(value)
   scrub.style.setProperty('--pos',value/length+'%')
   attr(scrub,'aria-valuetext','Edit '+(second?2:1)+', '+Math.round((t%period|| (t===length?period:0))*100/period)+'%')
 }
 function tick(now){
   if(previous)t=(t+Math.min(100,now-previous)/1000)%length
   previous=now
   paint()
   frame=requestAnimationFrame(tick)
 }
 function sync(){
   if(frame)cancelAnimationFrame(frame)
   previous=frame=0
   const playing=requested&&screen&&!document.hidden&&!printing
   if(playing)frame=requestAnimationFrame(tick)
   const name=requested?'Pause':'Play'
   setText(play,name)
   attr(play,'aria-label',name+' animation')
   bar.dataset.motion=requested?'playing':'paused'
 }
 function restart(run){
   requested=run
   t=run?0:length
   paint()
   sync()
 }
 play.addEventListener('click',()=>{
   requested=!requested
   if(requested&&t>=length-.01){t=0;paint()}
   sync()
 })
 $(bar,'[data-motion-restart]').addEventListener('click',()=>restart(true))
 scrub.addEventListener('input',()=>{
   requested=false
   t=Number(scrub.value)/100
   paint()
   sync()
 })
 for(const button of choices)button.addEventListener('click',()=>{
   const offset=button.dataset.edit==='2'?period:0
   requested=!motion.matches
   t=offset+(requested?0:period-.01)
   paint()
   sync()
 })
 for(const tab of tabs)tab.addEventListener('click',()=>{
   const next=tab.getAttribute('aria-controls')==='film-view'
   if(next===example)return
   example=next
   for(const item of tabs){
     attr(item,'aria-pressed',String(item===tab))
     document.getElementById(item.getAttribute('aria-controls')).hidden=item!==tab
   }
   t=requested?0:length
   select()
   sync()
 })
 const captions={both:'One image with four frames from the revised film',in:'The last frame of shot 2 and the first frame of shot 3',out:'The last frame of shot 3 and the first frame of shot 4'}
 for(const button of cutButtons)button.addEventListener('click',()=>{
   const key=button.dataset.view
   for(const b of cutButtons)attr(b,'aria-pressed',String(b===button))
   for(const sample of all(film,'[data-sample]'))sample.style.display=sample.dataset.sample===key?'':'none'
   setText($(film,'.cut-note'),captions[key])
   // Keep the chosen frames in view. Replay returns to the start with this selection.
   requested=false
   t=t<period?period-.01:length
   paint()
   sync()
 })
 narrow.addEventListener('change',select)
 motion.addEventListener('change',()=>restart(!motion.matches))
 document.addEventListener('visibilitychange',sync)
 window.addEventListener('beforeprint',()=>{
   printing=true
   sync()
   for(const lane of all(root,'[data-lane]'))setup(lane)(period,!!lane.closest('.compact-path'),!!lane.closest('#film-view'),true)
 })
 window.addEventListener('afterprint',()=>{printing=false;select();sync()})
 bar.hidden=picker.hidden=false
 select()
 sync()
 const observer=new IntersectionObserver(([entry])=>{
   screen=entry.isIntersecting&&entry.intersectionRatio>=.20
   sync()
 },{threshold:[0,.2]})
 observer.observe(root)
})();


(()=>{
 const root=document.querySelector('#voice-feedback')
 if(!root)return
 const traces=JSON.parse(root.querySelector('#wait-recordings').textContent)
 const tabs=[...root.querySelectorAll('.wait-tabs button')]
 const slider=root.querySelector('input'),clock=root.querySelector('output'),play=root.querySelector('.wait-play')
 const panes=[...root.querySelectorAll('.wait-lane')].map(el=>({
   el,arm:el.dataset.arm, images:[...el.querySelectorAll('img')],view:el.querySelector('.wait-window'),badge:el.querySelector('.wait-state'),time:el.querySelector('.wait-name span')
 }))
 const seconds=n=>n.toFixed(2)+' s'
 let index=0,frame=0,audio=null,playing=false,generation=0
 function draw(t,speaking=false){
  const current=traces[index]
  slider.value=Math.ceil(t*1000)
  clock.textContent=speaking?'Speaking':seconds(t)
  const states=[]
  for(const lane of panes){
   const ready=t>=current[lane.arm].wait
   const img=index+Number(ready)
   if(lane.el.dataset.image!==String(img)){
    lane.el.dataset.image=img
    lane.images.forEach((image,k)=>image.hidden=k!==img)
   }
   lane.el.dataset.ready=String(ready)
   const status=ready?'Preview ready':'Previous view'
   if(status!==lane.badge.textContent){
    lane.badge.textContent=status
    lane.view.setAttribute('aria-label',status)
   }
   states.push(status)
  }
  slider.setAttribute('aria-valuetext',clock.textContent+'. Fusion off, '+states[0]+'. Fusion on, '+states[1])
 }
 function stop(){
  generation++
  cancelAnimationFrame(frame)
  if(audio){audio.onended=null;audio.pause();audio=null}
  playing=false
  play.dataset.playing='false'
  play.querySelector('span').textContent='Replay'
  play.setAttribute('aria-label','Replay the recorded voice command and both waits')
 }
 function compare(){
  stop()
  draw(traces[index].on.wait)
 }
 function choose(i){
  index=i
  const t=traces[index]
  tabs.forEach((button,k)=>button.setAttribute('aria-pressed',String(k===i)))
  root.querySelector('.wait-quote span').textContent='“'+t.spoken+'”'
  for(const lane of panes)lane.time.textContent=seconds(t[lane.arm].wait)
  slider.max=Math.ceil(t.off.wait*1000)
  root.style.setProperty('--fraction',t.on.wait/t.off.wait)
  root.querySelector('.wait-result').textContent='Fusion returns the same preview '+(t.off.wait-t.on.wait).toFixed(2)+' seconds sooner.'
  compare()
 }
 function start(){
  if(playing){compare();return}
  const t=traces[index],sequence=++generation
  playing=true
  play.dataset.playing='true'
  play.querySelector('span').textContent='Reset'
  play.setAttribute('aria-label','Reset to the first updated preview')
  draw(0,true)
  audio=new Audio(t.audio)
  // The paired timer begins at the last audio sample in each recording.
  const wait=()=>{
   if(sequence!==generation)return
   const start=performance.now()
   const tick=now=>{
    const elapsed=Math.max(0,(now-start)/1000)
    if(elapsed>=t.off.wait){draw(t.off.wait);stop();return}
    draw(elapsed)
    frame=requestAnimationFrame(tick)
   }
   tick(start)
  }
  audio.onended=wait
  audio.play().catch(wait)
 }
 tabs.forEach((button,k)=>button.onclick=()=>choose(k))
 slider.oninput=()=>{stop();draw(+slider.value/1000)}
 root.querySelector('.wait-pin').onclick=compare
 play.onclick=start
 const reset=()=>{if(playing)compare()}
 new IntersectionObserver(([entry])=>{if(!entry.isIntersecting)reset()}).observe(root)
 document.addEventListener('visibilitychange',()=>{if(document.hidden)reset()})
 choose(0)
})();

(()=>{
 const openFor=hash=>{
   if(!hash||hash.length<2)return;
   const target=document.getElementById(hash.substring(1));
   const details=target?.closest('details.evidence');
   if(!details)return;
   for(let parent=details;parent;parent=parent.parentElement?.closest('details.evidence')){
     parent.open=true;
   }
   return target;
 };
 const visit=()=>{const target=openFor(location.hash);if(target)requestAnimationFrame(()=>target.scrollIntoView({block:'start',behavior:'instant'}))};
 document.addEventListener('click',e=>{
   const hash=e.target.closest('a[href^="#"]')?.hash;
   openFor(hash);
 },true);
 addEventListener('hashchange',visit);visit();
})();

(()=>{
 const f=document.querySelector('#scene-film');
 if(!f)return;
 const video=f.querySelector('video'),replay=f.querySelector('.film-replay'),play=f.querySelector('.film-play');
 // Show native controls only once the viewer reaches for the film.
 video.controls=false;video.tabIndex=0;play.hidden=false;
 const reveal=()=>{if(!finished)video.controls=true};
 for(const type of ['pointermove','pointerdown','focus'])video.addEventListener(type,reveal);
 const reduced=matchMedia('(prefers-reduced-motion:reduce)');
 let inFocus=false,onScreen=false,manualPause=false,autoPause=false,finished=false;
 const start=()=>video.play().catch(()=>{ /* Native controls remain available. */ });
 const stop=()=>{if(!video.paused){autoPause=true;video.pause()}};
 const showMap=active=>{
   const transferFocus=active&&document.activeElement===video;
   finished=active;
   replay.hidden=!active;
   if(transferFocus)replay.focus({preventScroll:true});
   video.controls=!active;
   video.tabIndex=active?-1:0;
   video.setAttribute('aria-hidden',String(active));
 };
 const restart=()=>{
   manualPause=false;
   showMap(false);
   video.currentTime=0;
   start();
 };
 play.onclick=()=>{play.hidden=true;video.controls=true;video.focus({preventScroll:true});video.play().catch(()=>{video.controls=false;play.hidden=false})};
 replay.onclick=()=>{restart();video.focus({preventScroll:true})};
 video.addEventListener('ended',()=>showMap(true));
 video.addEventListener('pause',()=>{manualPause=!autoPause;autoPause=false});
 video.addEventListener('play',()=>{play.hidden=true;manualPause=false;if(finished)showMap(false)});
 const sync=()=>{
   if(document.hidden||!onScreen){if(!video.matches(':fullscreen'))stop();return}
   if(!inFocus){stop()}
   else if(!finished&&!video.ended&&!manualPause&&!reduced.matches)start();
 };
 // Keep the roadmap still while the viewer is reading the skill comparison above.
 const nearMiddle=()=>{
   const r=video.getBoundingClientRect();
   // Let the next illustration play when the reader has scrolled past the film.
   return r.top<=.53*innerHeight&&r.bottom>=.43*innerHeight;
 };
 function checkFocus(){
   if(!onScreen)return;
   const next=nearMiddle();
   if(next!==inFocus){inFocus=next;sync()}
 }
 window.addEventListener('scroll',checkFocus,{passive:true});
 window.addEventListener('resize',checkFocus);
 new IntersectionObserver(([e])=>{
   onScreen=e.intersectionRatio>=.45;inFocus=onScreen&&nearMiddle();sync();
 },{threshold:[0,.45]}).observe(video);
 reduced.addEventListener('change',()=>{if(reduced.matches)stop()});
 document.addEventListener('visibilitychange',sync);
})();

(()=>{
 const f=document.getElementById('skill-examples')
 if(!f)return
 const videos=[...f.querySelectorAll('video')],toggle=f.querySelector('.eg-motion')
 const film=document.querySelector('#scene-film video')
 const reduced=matchMedia('(prefers-reduced-motion:reduce)')
 let active=0,onScreen=false,requested=!reduced.matches,epoch=0
 function status(running){
  toggle.dataset.running=String(running)
  toggle.setAttribute('aria-label',(running?'Pause':'Play')+' skill comparison')
 }
 function sync(){
  const id=++epoch
  const v=videos[active]
  if(!onScreen||document.hidden||!requested||(film&&!film.paused)){
   v.pause();status(false);return
  }
  v.muted=true
  status(true)
  v.play().catch(()=>{if(id===epoch){requested=false;sync()}})
 }
 for(const v of videos)v.addEventListener('ended',()=>{
  if(v!==videos[active])return
  v.hidden=true
  v.currentTime=0
  active=(active+1)%videos.length
  videos[active].hidden=false
  sync()
 })
 toggle.hidden=false
 toggle.onclick=()=>{
  // A user can press play before the first visibility update after scrolling.
  const bounds=f.getBoundingClientRect()
  onScreen=bounds.bottom>0&&bounds.top<innerHeight
  requested=toggle.dataset.running!=='true'
  if(requested&&film&&!film.paused)film.pause()
  sync()
 }
 if(film)for(const event of ['play','pause','ended'])film.addEventListener(event,sync)
 new IntersectionObserver(entries=>{
  const entry=entries[entries.length-1]
  const visible=entry.isIntersecting&&entry.intersectionRatio>=.12
  if(visible!==onScreen){onScreen=visible;sync()}
 },{threshold:[0,.12]}).observe(f)
 reduced.addEventListener('change',()=>{requested=!reduced.matches;sync()})
 document.addEventListener('visibilitychange',sync)
})()

;(()=>{
 for(const button of document.querySelectorAll('button[data-guide]')){
  const dialog=document.getElementById(button.getAttribute('aria-controls'));
  button.addEventListener('click',()=>{dialog.showModal();dialog.scrollTop=0});
  dialog.querySelector('button').addEventListener('click',()=>dialog.close());
  dialog.addEventListener('click',e=>{
    if(e.target!==dialog)return;
    const r=dialog.getBoundingClientRect();
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)dialog.close();
  });
 }
})();

(()=>{
 const root=document.getElementById('benchmark-coverage')
 if(!root)return
 const list=q=>Array.from(root.querySelectorAll(q))
 const nav=list('.bench-domain'),picks=list('.bench-pick'),rows=list('.bench-row')
 const panels=list('.bench-item')
 const narrow=matchMedia('(max-width:760px)')
 const counter=root.querySelector('#bench-position')
 let current=0
 function select(n,focus=false){
  const j=(n+picks.length)%picks.length
  const pick=picks[j],parent=pick.closest('.bench-row')
  if(j!==current){
   panels[current].hidden=true
   picks[current].setAttribute('aria-pressed','false')
   picks[current].tabIndex=-1
   rows.forEach((row,k)=>{
     const selected=row===parent
     row.dataset.current=String(selected)
     nav[k].setAttribute('aria-pressed',String(selected))
   })
   current=j
   panels[j].hidden=false
   pick.setAttribute('aria-pressed','true');pick.tabIndex=0
   counter.textContent=String(j+1).padStart(2,'0')+' / '+picks.length
  }
  if(focus)pick.focus({preventScroll:true})
 }
 nav.forEach(btn=>btn.onclick=()=>select(+btn.dataset.first))
 picks.forEach((btn,i)=>{
   btn.onclick=()=>select(i)
   btn.onkeydown=e=>{
    const line=btn.parentElement,items=Array.from(line.children),col=items.indexOf(btn)
    const offset=e.key==='ArrowUp'?-1:1
    if(e.key==='ArrowLeft'||e.key==='ArrowRight')select(current+(e.key==='ArrowLeft'?-1:1),true)
    else if(e.key==='Home'||e.key==='End')select(e.key==='Home'?0:picks.length-1,true)
    else if(e.key==='ArrowUp'||e.key==='ArrowDown'){
      if(narrow.matches){
       const step=getComputedStyle(line).gridTemplateColumns.split(' ').length
       select(current+step*offset,true)
      }else{
       const dest=rows[(rows.indexOf(line.parentElement)+offset+rows.length)%rows.length]
       const other=dest.querySelectorAll('.bench-pick')
       select(+other[Math.min(other.length-1,col)].dataset.index,true)
      }
    }else return
    e.preventDefault()
   }
 })
 list('[data-shift]').forEach(btn=>btn.onclick=()=>select(current+Number(btn.dataset.shift)))
})();

(()=>{
 const root=document.getElementById('transitions')
 if(!root)return
 const scopes=[...root.querySelectorAll('[data-panel]')]
 const clients=root.querySelectorAll('[data-client]')
 for(const button of clients)button.addEventListener('click',()=>{
  for(const option of clients){
   if(option.dataset.family!==button.dataset.family)continue
   const active=option.dataset.client===button.dataset.client
   option.setAttribute('aria-pressed',String(active))
   document.getElementById(option.getAttribute('aria-controls')).hidden=!active
  }
 })
 let harness='native'
 function activate(tab,focus=false){
  harness=tab.dataset.harness
  for(const option of tab.parentElement.querySelectorAll('[role=tab]')){
   const active=tab===option
   option.setAttribute('aria-selected',String(active));option.tabIndex=active?0:-1
   document.getElementById(option.getAttribute('aria-controls')).hidden=!active
  }
  if(focus)tab.focus()
 }
 for(const button of scopes)button.addEventListener('click',()=>{
  for(const option of scopes){
   option.setAttribute('aria-pressed',String(button===option))
   document.getElementById(option.dataset.panel).hidden=button!==option
  }
  const panel=document.getElementById(button.dataset.panel)
  activate(panel.querySelector('[data-harness="'+harness+'"]')||panel.querySelector('[role=tab]'))
 })
 for(const group of root.querySelectorAll('[role=tablist]')){
  const tabs=[...group.querySelectorAll('[role=tab]')]
  tabs.forEach((tab,i)=>{
   tab.addEventListener('click',()=>activate(tab))
   tab.addEventListener('keydown',e=>{
    const to={ArrowLeft:(i+tabs.length-1)%tabs.length,ArrowRight:(i+1)%tabs.length,Home:0,End:tabs.length-1}[e.key]
    if(to===undefined)return
    e.preventDefault();activate(tabs[to],true)
   })
  })
 }
})();

// The theoretical model and the measured Blender series have different units and baselines.
// This renderer also produces the static SVGs used by the Markdown article.
;(function(){
'use strict'
const ink='#243730',native='#527283',fused='#558408',pale='#e7f1d7',muted='#56665f',grid='#dce4df',copper='#a25327'
const f=x=>+x.toFixed(4)
const round=x=>String(f(x))
const line=(x1,y1,x2,y2,stroke,width=1,extra='')=>`<line x1="${f(x1)}" y1="${f(y1)}" x2="${f(x2)}" y2="${f(y2)}" stroke="${stroke}" stroke-width="${width}" ${extra}/>`
const circle=(x,y,r,stroke,fill='white',width=1.8)=>`<circle cx="${f(x)}" cy="${f(y)}" r="${r}" stroke="${stroke}" stroke-width="${width}" fill="${fill}"/>`
const text=(x,y,s,color=ink,anchor='start',size=14,weight=475,attrs='')=>`<text x="${f(x)}" y="${f(y)}" text-anchor="${anchor}" fill="${color}" font-size="${size}" font-weight="${weight}" ${attrs}>${s}</text>`
const halo='paint-order="stroke" stroke="#fff" stroke-width="5" stroke-linejoin="round"'
const path=(coords,attrs)=>'<path d="M'+coords.map(([x,y])=>f(x)+' '+f(y)).join('L')+'" '+attrs+'/>'
const fmt=(v,model)=>model?round(v):'$'+v.toFixed(4)
function plot({model,values,setup=1,rate=.75,width=760}){
 const w=Math.max(260,width),small=w<570,mini=w<365
 const n=model?12:values.length
 const data=model?Array.from({length:n+1},(_,i)=>[i,setup+rate*i]):[[0,0],...values]
 const last=data[n],left=small?(model?28:46):(model?40:53),right=w-(small?10:139)
 const top=small?49:32,bottom=small?251:283,h=bottom+(small?56:61)
 const step=model?Math.ceil(Math.max(...last)/4):.02,hi=model?step*4:.1
 const X=i=>left+i*(right-left)/n,Y=v=>bottom-(bottom-top)*v/hi
 const labels=model?['Native tools','Skill Fusion']:['Separate calls','Action Fusion']
 const title=model?'Cumulative cost in relative units':'Mean cumulative model cost (USD)'
 const tick=small?(model?3:5):(model?2:2)
 const eq=model&&rate<1?setup/(1-rate):null
 const cross=model&&setup>0&&eq!=null&&eq<=n+1e-8?Math.min(n,eq):null
 const gap=last[0]-last[1],saving=Math.abs(100*gap/last[0]).toFixed(1)
 const caption=model?(setup===0?(rate===1?'Equal cost at every revision':rate<1?'Lower cost from the first revision':'Higher cost from the first revision'):cross==null?'No break-even within 12 revisions':Math.abs(cross-Math.round(cross))<1e-6?'Break-even at revision '+Math.round(cross):'Lower cost from revision '+Math.ceil(cross)):saving+'% lower after '+n+' edits'
 const describe=title+'. '+caption+'. '+labels.map((s,j)=>s+' '+fmt(last[j],model)).join(', ')+'.'
 let g=''
 if(small){
   for(const j of [0,1]){
     const x=j?w-3:1,c=j?fused:native,anchor=j?'end':'start'
     g+=text(x,14,labels[j],c,anchor,mini?12:13,610)
     g+=text(x,34,fmt(last[j],model),c,anchor,16,665)
   }
 }
 for(let i=0;i<=(model?4:5);i++){
    const v=i*step,y=Y(v)
    g+=line(left,y,right,y,i===0?'#a6b5ad':grid,1,i?'stroke-dasharray="2 4"':'')
    g+=text(left-9,y+4,model?round(v):v?'$'+v.toFixed(2):'$0',muted,'end',small?11.5:13)
 }
 for(let i=0;i<=n;i++){
    g+=line(X(i),bottom,X(i),bottom+(i%tick===0?5:2),'#adbbb4')
    if(i%tick===0)g+=text(X(i),bottom+21,i,muted,'middle',small?12:13)
 }
 g+=text((left+right)/2,h-6,model?'Number of revisions':'Number of edits',muted,'middle',small?12.5:14,550)
 const trace=j=>data.map((d,i)=>[X(i),Y(d[j])])
 if(!model)g+=path(trace(0).concat(trace(1).reverse()),'fill="'+pale+'"')
 else{
   const end=cross==null?n:cross
   if(setup>0||rate>1)g+=path([[left,Y(0)],[X(end),Y(end)],[X(end),Y(setup+rate*end)],[left,Y(setup)]],'fill="#faecde"')
   if(rate<1&&(cross!=null||setup===0))g+=path([[X(cross||0),Y(cross||0)],[right,Y(last[0])],[right,Y(last[1])]],'fill="'+pale+'"')
 }
 const yFinal=last.map(Y),ys=yFinal.slice()
 if(!small){
   if(Math.abs(ys[0]-ys[1])<48){
     const upper=ys[0]<=ys[1]?0:1
     ys[upper]=Math.max(25,(ys[0]+ys[1])/2-24)
     ys[1-upper]=ys[upper]+48
   }
   ys.forEach((y,j)=>{
     const c=j?fused:native
     g+=line(right+4,yFinal[j],right+16,y,c,1.15)
     g+=text(right+23,y-4,labels[j],c,'start',13.8,570)
     g+=text(right+23,y+18,fmt(last[j],model),c,'start',19,665)
   })
 }
 if(model&&cross!=null)g+=line(X(cross),Y(cross),X(cross),bottom,muted,1.1,'stroke-dasharray="3 4"')
 for(const j of [0,1]){
   const c=j?fused:native
   g+=path(trace(j),`fill="none" stroke="${c}" stroke-width="${j?3.1:2.55}" stroke-linecap="round" stroke-linejoin="round" ${j?'':'stroke-dasharray="6 5"'}`)
   for(const [i,[x,y]] of trace(j).entries()){
     if(i===0||i===n)g+=circle(x,y,4,'white',c,1.4)
     else if(!model)g+=circle(x,y,small?1.35:1.8,c,c,.4)
   }
 }
 if(model&&cross!==null){
   const x=X(cross),y=Y(cross),spaceAbove=y-top
   const high=spaceAbove>(small?54:70),label=small?'Break-even':'Break-even point'
   const tx=high?Math.max(x, left+(small?43:65)):Math.min(x,right-(small?43:65))
   const ty=high?y-(small?49:67):y+61
   g+=line(x,y,tx,ty+(high?8:-16),muted,1.1)
   g+=text(tx,ty,label,ink,'middle',small?12:14,610,halo)
   g+=circle(x,y,5.3,ink,'white',2)+circle(x,y,1.7,ink,ink,.1)
 }
 if(model&&setup>0&&!small&&(cross==null||cross>=2.8))g+=text(left+2,Y(setup)-16,'Setup',copper,'start',12.8,550,halo)
 const svg=`<svg xmlns="http://www.w3.org/2000/svg" role="img" aria-label="${describe}" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" font-family="Geist, Helvetica, Arial, sans-serif" style="font-variant-numeric:tabular-nums"><title>Model cost over edits</title>${g}<g data-hair="" visibility="hidden"></g></svg>`
 return {svg,caption,model,labels,data,left,right,top,bottom,X,Y,n,h,w}
}
if(typeof module!=='undefined'&&module.exports){module.exports=plot;return}
for(const fig of document.querySelectorAll('figure[data-cost-plot]')){
 const qs=s=>fig.querySelector(s),area=qs('.cost-area'),tip=qs('.cost-tip'),status=qs('.cost-status'),chart=qs('.cost-graphic')
 const model=fig.dataset.costPlot==='model'
 const values=model?null:JSON.parse(fig.dataset.values)
 const sliders=Array.from(fig.querySelectorAll('.cost-settings input'))
 let state,current
 function hide(){
   tip.hidden=true
   const hair=qs('[data-hair]')
   if(hair)hair.setAttribute('visibility','hidden')
   current=null
 }
 function show(idx){
   if(idx===current)return
   const {labels,data,X,Y,top,bottom,w}=state,vs=data[idx],x=X(idx)
   current=idx
   const hair=qs('[data-hair]')
   hair.innerHTML=line(x,top,x,bottom,'#879b90',1.15,'stroke-dasharray="3 3"')+vs.map((v,i)=>circle(x,Y(v),4.5,i?fused:native,'white',2)).join('')
   hair.setAttribute('visibility','visible')
   const delta=100*(vs[0]-vs[1])/vs[0]
   const tail=idx?(Math.abs(delta)<.0001?'Equal cost':Math.abs(delta).toFixed(1)+'% '+(delta>0?'lower':'higher')):''
   const which=idx?(model?'Revision ':'Edit ')+idx:'Setup'
   tip.innerHTML='<b>'+which+'</b>'+(tail?' · '+tail:'')+labels.map((s,i)=>'<span>'+s+'<strong>'+fmt(vs[i],model)+'</strong></span>').join('')
   tip.hidden=false
   const pos=x*area.clientWidth/w
   tip.style.left=Math.max(0,Math.min(area.clientWidth-tip.offsetWidth,pos+18+tip.offsetWidth<area.clientWidth?pos+12:pos-tip.offsetWidth-12))+'px'
   tip.style.top=(vs[0]>(model?6:.05)?(bottom*area.clientWidth/w-tip.offsetHeight-5):top+1)+'px'
   area.setAttribute('aria-valuenow',idx)
   area.setAttribute('aria-valuetext',which+'. '+labels.map((s,j)=>s+' '+fmt(vs[j],model)).join(', ')+'. '+tail)
 }
 function draw(){
   const width=Math.round(area.clientWidth)
   if(!width)return
   const opts={model,width,values}
   if(model){
     opts.setup=+sliders[0].value
     opts.rate=+sliders[1].value/100
     sliders.forEach((s,i)=>{
       const label=i?s.value+'%':round(+s.value)+'×'
       s.parentElement.querySelector('output').textContent=label
       s.setAttribute('aria-valuetext',label+' the cost of a native revision')
     })
   }
   state=plot(opts)
   chart.innerHTML=state.svg
   chart.querySelector("title").remove()
   status.textContent=state.caption
   area.setAttribute('aria-valuenow',state.n)
   area.setAttribute('aria-valuetext',chart.querySelector('svg').getAttribute('aria-label'))
   hide()
 }
 const point=e=>{
   if(!state)draw()
   if(!state)return
   const {n,left,right,w}=state
   const r=area.getBoundingClientRect()
   show(Math.max(model?0:1,Math.min(n,Math.round(n*((e.clientX-r.left)*w/r.width-left)/(right-left)))))
 }
 area.addEventListener('pointermove',e=>{if(e.pointerType!=='touch')point(e)})
 area.addEventListener('pointerdown',point)
 area.addEventListener('pointerleave',e=>{if(e.pointerType!=='touch')hide()})
 area.addEventListener('blur',hide)
 area.addEventListener('keydown',e=>{
   const {n}=state, i=current==null?n:current,lo=model?0:1
   if(e.key==='Escape')return hide()
   const val={ArrowLeft:i-1,ArrowRight:i+1,ArrowUp:i+1,ArrowDown:i-1,Home:lo,End:n}[e.key]
   if(val!==undefined){e.preventDefault();show(Math.min(n,Math.max(lo,val)))}
 })
 for(const slider of sliders)slider.addEventListener('input',draw)
 if(model)qs('[data-reset-cost]').addEventListener('click',()=>{for(const s of sliders)s.value=s.defaultValue;draw()})
 draw()
 const observer=new ResizeObserver(()=>{
   if(area.clientWidth&&(!state||Math.round(area.clientWidth)!==state.w))requestAnimationFrame(draw)
 })
 observer.observe(area)
}
})();

;(function(){
'use strict'
const arms=['Native','SoL-Studio'], colors=['#486887','#527d09']
const usd=x=>'$'+x.toFixed(3), round=x=>+x.toFixed(2)
function defaultView(series){
 return ['Process diagram','Motion graphics'].every(t=>series[t].length===21)&&series['Documentary editing'].length<21?'two':'all'
}
function sample(series,task=defaultView(series)){
 const keys=task==='two'?['Motion graphics','Process diagram']:task==='all'?Object.keys(series).filter(k=>series[k].length>1):[task]
 const n=Math.min(...keys.map(k=>series[k].length))
 const rows=Array.from({length:n},(_,v)=>arms.map((_,a)=>{
   const lists=keys.map(k=>series[k][v][a])
   const sum=k=>lists.reduce((s,z)=>s+z[k],0)
   return {total:sum('total'),edits:sum('edits'),missing:sum('missing'),fail:sum('fail'),pending:sum('pending'),uncertain:sum('uncertain')}
 }))
 const stats=arms.map((_,a)=>Object.fromEntries(['missing','fail','pending','uncertain'].map(k=>[k,rows.reduce((s,r)=>s+r[a][k],0)])))
 return {keys,rows,n,stats}
}
function plot(pair,width=760,key='total'){
 const w=Math.max(258,Math.round(width)),mini=w<430,h=mini?248:298, start=mini?34:40,top=14,end=w-(mini?55:73),bottom=h-37
 const {rows,n}=pair
 const max=Math.max(...rows.flat().map(x=>x[key]),.01)
 const u=10**Math.floor(Math.log10(max/4))
 const step=u*[1,1.25,1.5,2,2.5,3,4,5,6,7.5,8,10].find(s=>s*u>=max/4)
 const ticks=Math.ceil(max/step),ceiling=ticks*step
 const x=i=>round(start+(end-start)*i/20), y=v=>round(bottom-(bottom-top)*v/ceiling)
 const txt=(X,Y,t,align='middle',c='#5a6961',bold=465,size=mini?11:13)=>`<text x="${X}" y="${Y}" font-weight="${bold}" font-size="${size}" fill="${c}" text-anchor="${align}">${t}</text>`
 const line=(x1,y1,x2,y2,c,extra='')=>`<path d="M${x1} ${y1}L${x2} ${y2}" stroke="${c}" ${extra}/>`
 let svg=`<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" font-family="Geist, Arial, sans-serif" role="img" aria-label="Model cost by edit"><desc>${key==='total'?'Cumulative cost':'Cost of edits alone'} in US dollars over ${n} versions. Native tools in blue and SoL-Studio in green.</desc>`
 for(let i=0;i<=ticks;i++){
  const v=round(step*i),yy=y(v)
  svg+=line(start,yy,end,yy,i?'#e2e7e4':'#b4c0b7')+txt(start-6,yy+4,v,'end')
 }
 if(n<21){
  const border=(x(n-1)+x(n))/2
  svg+=`<rect x="${border}" y="${top}" width="${end-border}" height="${bottom-top}" fill="#f4f6f4" opacity=".72"/>`
 }
 for(let i=0;i<=20;i++){
  svg+=line(x(i),bottom,x(i),bottom+4,'#a5b5aa')
  if(i%(mini?4:2)===0)svg+=txt(x(i),bottom+20,i+1,'middle',i<n?'#26332f':'#839288')
 }
 svg+=`<g data-hair><path stroke="#94a698" stroke-dasharray="3 3" d="M0 ${top}V${bottom}"/></g>`
 const labels=[]
 for(const [a,c] of colors.entries()){
  const points=rows.map((r,i)=>[x(i),y(r[a][key])])
  svg+=`<path data-track="${a}" d="M${points.map(p=>p.join(' ')).join('L')}" stroke="${c}" stroke-width="${a?2.8:2.4}" stroke-linecap="round" stroke-linejoin="round" fill="none" ${a?'':'stroke-dasharray="6 4"'}/>`
  points.forEach(([X,Y],i)=>svg+=`<circle data-point="${i+1}" cx="${X}" cy="${Y}" r="${i===0||i===n-1?4.1:mini?2.35:3.1}" fill="${c}" stroke="white" stroke-width="1.1"/>`)
  const [X,Y]=points.at(-1)
  labels.push({X,Y,c,v:rows.at(-1)[a][key]})
  svg+=`<circle data-cursor="${a}" cx="${X}" cy="${Y}" r="6.6" stroke="${c}" stroke-width="1.4" fill="none"/>`
 }
 labels.sort((a,b)=>a.Y-b.Y)
 const gap=mini?16:19,mid=Math.max(top+gap/2,Math.min(bottom-gap/2,(labels[0].Y+labels[1].Y)/2))
 labels.forEach(({X,Y,c,v},i)=>{
  const yy=labels[1].Y-labels[0].Y>=gap?Y:round(mid+(i?1:-1)*gap/2)
  if(Math.abs(yy-Y)>2)svg+=line(X+4,Y,X+9,yy,c)
  svg+=txt(X+10,yy+4,usd(v),'start',c,635)
 })
 svg+='</svg>'
 return {svg:svg.replace('<g data-hair>',`<g data-hair="" transform="translate(${x(n-1)} 0)">`),x,y,start,end}
}
function mount(fig){
 const records=JSON.parse(fig.dataset.revisionSeries)
 const get=s=>fig.querySelector(s)
 const projects=get('select'), include=get('input'), area=get('[data-drawing]'), ticker=get('[data-current]')
 let id=Object.keys(records)[0],pair,chart,i,key
 function select(index){
  i=Math.max(0,Math.min(pair.n-1,index))
  get('[data-hair]').setAttribute('transform','translate('+chart.x(i)+' 0)')
  const points=pair.rows[i]
  points.forEach((r,a)=>{
   const cursor=get('[data-cursor="'+a+'"]')
   cursor.setAttribute('cx',chart.x(i))
   cursor.setAttribute('cy',chart.y(r[key]))
  })
  area.setAttribute('aria-valuenow',i+1)
  area.setAttribute('aria-valuetext',`Version ${i+1}, native ${usd(points[0][key])}, SoL-Studio ${usd(points[1][key])}`)
  ticker.innerHTML=`<strong>${i?'Version '+(i+1):'First delivery'}</strong><span>Native <b>${usd(points[0][key])}</b></span><span>SoL-Studio <b>${usd(points[1][key])}</b></span>`
 }
 function draw(){
  chart=plot(pair,area.clientWidth,key)
  area.innerHTML=chart.svg
  area.setAttribute('aria-valuemax',pair.n)
  select(i)
 }
 function render(reset=true){
  pair=sample(records[id],projects.value)
  key=include.checked?'total':'edits'
  if(reset)i=pair.n-1
  const n=pair.n-1
  get('[data-set]').textContent=(id.startsWith('GPT')?'Codex CLI · Estimated USD':'Pi · Recorded USD')+' · '+n+' / 20 edits'+(pair.keys.length>1?' per project':'')
  const note=[]
  const total=k=>pair.stats[0][k]+pair.stats[1][k]
  if(pair.keys.length>1)note.push('Includes '+(pair.keys.length===3?'the documentary, motion graphic and process diagram.':'the motion graphic and process diagram.'))
  if(total('missing'))note.push(`Unpriced requests excluded from cost estimates (${pair.stats[0].missing} native, ${pair.stats[1].missing} SoL-Studio).`)
  if(total('fail'))note.push(`Outputs that failed a check remain in the totals (${pair.stats[0].fail} native, ${pair.stats[1].fail} SoL-Studio).`)
  if(total('uncertain'))note.push(`Inconclusive checks on ${pair.stats[0].uncertain} native and ${pair.stats[1].uncertain} SoL-Studio outputs.`)
  if(total('pending'))note.push('Output checks are in progress.')
  get('[data-note]').textContent=note.join(' ')
  draw()
 }
 function model(m){
  id=m
  fig.querySelectorAll('[data-model]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.model===id))
  const options=Object.keys(records[id]).filter(k=>records[id][k].length>1)
  const prev=projects.value
  projects.replaceChildren(new Option(options.length===3?'All three projects':'Both projects','all'),...(options.length===3?[new Option('Motion graphic + diagram','two')]:[]),...options.map(k=>new Option(k,k)))
  projects.value=options.includes(prev)?prev:defaultView(records[id])
  render()
 }
 fig.querySelectorAll('[data-model]').forEach(b=>b.onclick=()=>model(b.dataset.model))
 projects.onchange=()=>render()
 include.onchange=()=>render(false)
 area.onkeydown=e=>{
  const choices={Home:0,End:pair.n-1,ArrowLeft:i-1,ArrowRight:i+1}
  if(e.key in choices){e.preventDefault();select(choices[e.key])}
 }
 function point(e){
  const x=e.clientX-area.getBoundingClientRect().left
  select(Math.round((x-chart.start)/(chart.end-chart.start)*20))
 }
 area.onpointerdown=point
 area.onpointermove=e=>{if(e.pointerType==='mouse'||e.buttons)point(e)}
 model(id)
 new ResizeObserver(draw).observe(area)
}
if(typeof module!=='undefined'&&module.exports) module.exports={plot,sample}
else document.querySelectorAll('[data-revision-series]').forEach(mount)
})();

(()=>{
 const nodes=(r,s)=>Array.from(r.querySelectorAll(s))
 document.addEventListener('play',e=>{
  if(!e.target.matches?.('#cases audio,#cases video')||e.target.muted)return
  for(const player of nodes(document,'#cases audio,#cases video'))if(player!==e.target&&!player.muted)player.pause()
 },true)
 const go=()=>{
  const hash=location.hash.slice(1),target=document.getElementById(hash)
  if(!target||!target.closest('#cases'))return
  let expanded=false
  for(let parent=target;parent;parent=parent.parentElement){
   if(parent.matches('details:not([open])')){parent.open=true;expanded=true}
  }
  if(expanded)requestAnimationFrame(()=>target.scrollIntoView({block:'start',behavior:'instant'}))
 }
 go()
 window.addEventListener('hashchange',go)
})();

;(()=>{
 for(const gallery of document.querySelectorAll('.project-gallery')){
  const tabs=gallery.querySelectorAll('[data-project-view]')
  for(const tab of tabs)tab.addEventListener('click',()=>{
   for(const t of tabs){
    t.setAttribute('aria-pressed',String(t===tab))
    document.getElementById(t.getAttribute('aria-controls')).hidden=t!==tab
   }
  })
  const dialog=gallery.querySelector('dialog')
  for(const btn of gallery.querySelectorAll('.still'))btn.addEventListener('click',()=>{
   const source=btn.querySelector('img'),zoom=dialog.querySelector('img')
   zoom.src=source.src
   zoom.alt=source.alt
   dialog.showModal()
  })
  dialog.addEventListener('click',e=>{if(e.target===dialog||e.target.matches('.still-close'))dialog.close()})
 }
})()

// This demonstration never executes a command or sends a prompt off the page.
;(()=>{
 const loop=document.getElementById('agent-loop')
 if(!loop)return
 const find=s=>loop.querySelector(s), all=s=>[...loop.querySelectorAll(s)]
 const box=find('.ald'), scene=find('.ald-scene')
 const command=find('.ald-command'), menu=find('.ald-menu')
 const request=find('.ald-words'), submit=find('.ald-field button'), status=find('.ald-status span')
 const film=find('.ald-film'), clip=film.querySelector('video'), progress=find('.ald-progress')
 const play=find('[data-ald-play]'), replay=find('[data-ald-replay]')
 const wait=find('.ald-wait'), stills=all('.ald-still')
 const examples=JSON.parse(scene.dataset.examples)
 const reduced=matchMedia('(prefers-reduced-motion: reduce)')
 // The overview opens the command menu. The cases start from a typed request.
 const slashAt=700
 const marks={
  overview:{typeAt:2700,sendAt:5900,workAt:6700,backAt:7700,end:8500},
  other:{typeAt:700,sendAt:3400,workAt:4200,backAt:5200,end:6000}
 }
 let {typeAt,sendAt,workAt,backAt,end}=marks.overview
 let active='overview',example=examples.overview
 let time=0,visible=false,playing=false,raf=0,last=null,phase=''
 const clamp=n=>Math.max(0,Math.min(1,n))
 // The paired film shows Nano on the left and Nano with SoL-Studio on the right.
 function prepareFilm(){
  if(!clip.hasAttribute('src')){
   clip.muted=true
   clip.poster=clip.dataset.poster
   clip.src=clip.dataset.src
  }
 }
 function seekStart(){
  clip.pause()
  if(clip.readyState)clip.currentTime=0
  progress.style.transform='scaleX(0)'
 }
 function paint(t){
  const next=t<slashAt?'idle':t<typeAt?'slash':t<sendAt?'typing':t<workAt?'out':t<backAt?'run':t<end?'back':'done'
  if(next!==phase){
   phase=next;box.dataset.phase=phase
   const complete=phase==='done'||phase==='back'
   const video=active==='overview'
   request.textContent=t>=sendAt?example[0]:''
   command.hidden=!video||phase==='idle'
   command.textContent=phase==='slash'?'/':'/sol-studio:build'
   menu.hidden=phase!=='slash'
   submit.disabled=!['typing','done'].includes(phase)
   status.textContent={idle:'Ready',slash:'Choose a command',typing:'Typing…',out:'Calling SoL-Studio…',run:example[4],back:'Receiving the result…',done:example[5]}[phase]
   wait.hidden=complete
   wait.textContent=phase==='run'?example[4]:'Waiting for a request…'
   if(video&&t>=sendAt)prepareFilm()
   film.hidden=!video||!complete
   for(const still of stills)still.hidden=!complete||still.dataset.still!==active
  }
  if(phase==='typing'){
   const line=example[0].slice(0,Math.ceil(clamp((t-typeAt)/2450)*example[0].length))
   if(request.textContent!==line)request.textContent=line
  }
  if(phase==='out'||phase==='back'){
   const u=phase==='out'?(t-sendAt)/(workAt-sendAt):(t-backAt)/(end-backAt)
   box.style.setProperty('--pos',100*u+'%')
  }
 }
 function tick(now){
  if(last!==null)time=Math.min(end,time+Math.min(90,now-last))
  last=now;paint(time)
  if(time<end)raf=requestAnimationFrame(tick)
  else run(active==='overview')
 }
 function schedule(){
  cancelAnimationFrame(raf);last=null
  if(!visible||!playing||document.hidden){clip.pause();return}
  if(time<end){raf=requestAnimationFrame(tick);return}
  if(active==='overview'){
   if(clip.ended)seekStart()
   clip.play().catch(error=>{if(error.name!=='AbortError')run(false)})
  }
 }
 function run(flag){
  playing=flag;box.dataset.playing=String(flag)
  const result=active==='overview'&&time>=end
  play.title=result?(flag?'Pause video':'Play video'):flag?'Pause demo':time>=end?'Play demo again':'Resume demo'
  play.setAttribute('aria-label',play.title)
  film.setAttribute('aria-label',(flag&&result?'Pause':'Play')+' Cyber Harbor Bridge')
  schedule()
 }
 function start(at,manual=false){
  seekStart();phase=''
  time=reduced.matches&&!manual?end:at
  paint(time);run(time<end)
 }
 function select(id,manual=false){
  if(!Object.hasOwn(examples,id))return
  ;({typeAt,sendAt,workAt,backAt,end}=marks[id]||marks.other)
  active=id;example=examples[id]
  for(const btn of all('[data-loop]'))btn.setAttribute('aria-pressed',String(btn.dataset.loop===id))
  scene.dataset.loopView=id
  const overview=id==='overview'
  find('.ald-kind').textContent=overview?'Demo':find('[data-loop="'+id+'"] .loop-case').firstChild.textContent
  find('.ald-out span').textContent=example[1];find('.ald-back span').textContent=example[2]
  start(overview?0:typeAt,manual)
 }
 const again=()=>select(active,true)
 play.addEventListener('click',()=>{if(time>=end&&active!=='overview')again();else run(!playing)})
 replay.addEventListener('click',again)
 submit.addEventListener('click',()=>start(sendAt,true))
 find('[data-ald-command]').addEventListener('click',()=>start(typeAt,true))
 film.addEventListener('click',()=>{if(time<end){time=end;paint(end);run(true)}else run(!playing)})
 clip.addEventListener('ended',()=>{if(active==='overview'&&phase==='done')run(false)})
 clip.addEventListener('timeupdate',()=>{
  if(Number.isFinite(clip.duration))progress.style.transform='scaleX('+clip.currentTime/clip.duration+')'
 })
 for(const btn of all('[data-loop]'))btn.addEventListener('click',()=>{
  select(btn.dataset.loop)
  if(box.getBoundingClientRect().top<document.querySelector('body>header').getBoundingClientRect().bottom)loop.scrollIntoView({block:'start',behavior:reduced.matches?'instant':'smooth'})
 })
 function followHash(){const id=location.hash.slice(1);if(Object.hasOwn(examples,id)&&id!=='overview')select(id);else if(id==='agent-loop'&&active!=='overview')select('overview')}
 window.addEventListener('hashchange',followHash)
 for(const a of all('.loop-row a'))a.addEventListener('click',()=>{if(a.hash===location.hash)select(a.hash.slice(1))})
 document.addEventListener('visibilitychange',schedule)
 reduced.addEventListener('change',()=>{if(reduced.matches){time=end;paint(end);run(false)}})
 select('overview');followHash()
 if('IntersectionObserver' in window)new IntersectionObserver(([entry])=>{visible=entry.isIntersecting&&entry.intersectionRatio>.24;schedule()},{threshold:[0,.25]}).observe(box)
 else{visible=true;schedule()}
})();

;(()=>{
 for(const fig of document.querySelectorAll('.wf-compare')){
  const buttons=fig.querySelectorAll('[data-figure]')
  const panels=fig.querySelectorAll('[data-case-io]')
  for(const button of buttons)button.addEventListener('click',()=>{
   for(const b of buttons)b.setAttribute('aria-pressed',String(button===b))
   for(const panel of panels)panel.hidden=panel.id!==button.getAttribute('aria-controls')
  })
 }
})();

;(()=>{
 const cases=document.getElementById('cases')
 if(!cases)return
 const all=Array.from(cases.querySelectorAll('audio,video'))
 cases.addEventListener('play',e=>{
  for(const other of all)if(other!==e.target&&!other.paused&&(other.closest('.process-film')||e.target.closest('.process-film')))other.pause()
 },true)
 for(const panel of cases.querySelectorAll('.pf-more')){
  panel.addEventListener('toggle',()=>{if(!panel.open)panel.querySelector('video')?.pause()})
 }
 for(const el of cases.querySelectorAll('.process-film')){
  const video=el.querySelector('video'),btns=[...el.querySelectorAll('[data-start-s]')]
  let pending=null
  const sync=()=>{
   const active=video.ended?null:btns.filter(b=>Number(b.dataset.startS)<=video.currentTime+.002).at(-1)
   for(const b of btns)b.setAttribute('aria-pressed',String(b===active))
  }
  video.addEventListener('loadedmetadata',()=>{if(pending!==null){video.currentTime=pending;pending=null}})
  for(const evt of ['seeking','timeupdate','ended'])video.addEventListener(evt,sync)
  for(const b of btns)b.addEventListener('click',()=>{
   const time=Number(b.dataset.startS)
   if(video.readyState>=1)video.currentTime=time
   else pending=time
   video.play().catch(err=>{if(err.name!=='AbortError')video.focus()})
  })
 }
})()

;(() => {
  const root = document.getElementById('teaser')
  if (!root) return
  const movie = root.querySelector('video')
  const start = root.querySelector('.teaser-play')
  // Keep native controls as a fallback when scripting is unavailable.
  movie.controls = false
  start.hidden = false
  const revealControls = () => {
    start.hidden = true
    movie.controls = true
  }
  start.addEventListener('click', () => {
    revealControls()
    movie.focus({preventScroll:true})
    movie.play().catch(() => {
      if (movie.paused && !movie.error) {
        movie.controls = false
        start.hidden = false
        start.focus({preventScroll:true})
      }
    })
  })
  movie.addEventListener('play', () => {
    revealControls()
    for (const other of document.querySelectorAll('audio,video')) {
      if (other !== movie && !other.paused && !other.muted) other.pause()
    }
  })
  document.addEventListener('play', event => {
    const other = event.target
    if (!movie.paused && other instanceof HTMLMediaElement && other !== movie && !other.muted) movie.pause()
  }, true)
})()
