// Run the actual browser scripts in Node with fake media, a clock and WS.
const assert=require('node:assert/strict')
const fs=require('node:fs')
const vm=require('node:vm')
const path=require('node:path')
const read=file=>fs.readFileSync(path.join(__dirname,'../web',file),'utf8')
const shared=read('assets/link.js')

function makeClassList(el){
  const set=new Set()
  const sync=()=>{el._className=[...set].join(' ')}
  return {
    add(...cls){for(const c of cls)if(c)set.add(c);sync()},
    remove(...cls){for(const c of cls)set.delete(c);sync()},
    toggle(c,force){
      const on=force===undefined?!set.has(c):!!force
      if(on)set.add(c);else set.delete(c)
      sync()
      return on
    },
    contains(c){return set.has(c)},
    setFromString(s){set.clear();for(const c of String(s||'').split(/\s+/))if(c)set.add(c);sync()},
  }
}

function page(name,userAgent='iPhone'){
  const html=read(name+'.html')
  const code=html.split('<script>')[1].split('</script>')[0]
  const els={},events={},sockets=[],timers=new Map(),statsB=[],presetButtons=[],navButtons=[]
  let now=100,id=0
  function element(tag='div'){
    const attrs={}
    const el={
      tagName:String(tag).toUpperCase(),
      textContent:'',style:{},children:[],value:'',hidden:false,length:0,childElementCount:0,
      dataset:{},checked:false,disabled:false,title:'',type:'',placeholder:'',maxLength:0,
      _className:'',
      get className(){return this._className},
      set className(v){this.classList.setFromString(v)},
      setAttribute(k,v){attrs[k]=String(v);if(k==='id'){this.id=String(v);els[this.id]=this}if(k==='class')this.className=v;if(k.startsWith('data-'))this.dataset[k.slice(5).replace(/-([a-z])/g,(_,c)=>c.toUpperCase())]=String(v)},
      getAttribute(k){return attrs[k]??null},
      removeAttribute(k){delete attrs[k]},
      focus(){document.activeElement=this},
      add(o){this.children.push(o);this.length++},
      append(...nodes){for(const o of nodes){this.children.push(o);if(o&&o.id)els[o.id]=o;this.childElementCount=this.children.length}},
      replaceChildren(...children){this.children=children;this.childElementCount=children.length},
      get lastChild(){const self=this;return {remove:()=>{self.children.pop();self.childElementCount=self.children.length}}},
      insertAdjacentHTML(where,frag){
        const idMatch=frag.match(/id="([^"]+)"/)?.[1]
        const minMatch=frag.match(/min="([^"]+)"/)?.[1]
        const maxMatch=frag.match(/max="([^"]+)"/)?.[1]
        const stepMatch=frag.match(/step="([^"]+)"/)?.[1]
        if(this===els.stats && frag.includes('<b>')){
          statsB.push(element('b'))
        }
        if(!idMatch)return
        const child=Object.assign(element(),{
          id:idMatch,
          min:minMatch??'',max:maxMatch??'',step:stepMatch??'',
          nextElementSibling:element('output'),
          parentNode:Object.assign(element('label'),{lastElementChild:element('em')})
        })
        els[idMatch]=child
        this.children.push(child)
        this.childElementCount=this.children.length
      }
    }
    el.classList=makeClassList(el)
    return el
  }
  for(const [,eid] of html.matchAll(/id="([a-zA-Z0-9_-]+)"/g))els[eid]=element()
  for(const m of html.matchAll(/<button[^>]*data-preset="([^"]+)"[^>]*>/g)){
    const b=element('button')
    b.dataset.preset=m[1]
    presetButtons.push(b)
  }
  for(let i=0;i<3;i++)navButtons.push(element('button'))
  const listen=(k,f)=>events[k]=f
  const document={
    body:element('body'),
    activeElement:null,
    getElementById:k=>els[k],
    querySelectorAll(sel){
      if(sel==='nav button')return navButtons
      if(sel==='#presets button')return presetButtons
      if(sel==='#stats b')return statsB
      return []
    },
    createElement:element,
    addEventListener:listen,
    hidden:false
  }
  const ctx=vm.createContext({
    document,
    navigator:{userAgent},
    location:{search:'',host:'test',origin:'https://test',pathname:'/'+name,protocol:'https:'},
    history:{replaceState(){}},
    URLSearchParams,
    performance:{now:()=>now},
    addEventListener:listen,
    removeEventListener:k=>delete events[k],
    setInterval(){},
    setTimeout(fn,ms){timers.set(++id,{fn,ms});return id},
    clearTimeout:i=>timers.delete(i),
    requestAnimationFrame:()=>1,
    cancelAnimationFrame(){},
    WebSocket:class{
      constructor(url){this.url=url;this.readyState=1;this.bufferedAmount=0;this.sent=[];sockets.push(this)}
      close(){this.readyState=3}
      send(data){this.sent.push(JSON.parse(data))}
      receive(data){this.onmessage({data:JSON.stringify(data)})}
    },
    Option:class{constructor(text,value){Object.assign(this,{text,value})}}
  })
  const run=source=>vm.runInContext(source,ctx)
  new vm.Script(shared,{filename:'link.js'}).runInContext(ctx)
  const opts={filename:name+'.html'}
  if(vm.constants?.USE_MAIN_CONTEXT_DEFAULT_LOADER){
    opts.importModuleDynamically=vm.constants.USE_MAIN_CONTEXT_DEFAULT_LOADER
  }
  new vm.Script(code,opts).runInContext(ctx)
  return {html,ctx,els,events,sockets,timers,run,presetButtons,tick:t=>now+=t}
}

const baseState={
  type:'state',execute:false,labels:{button4:'音量 -'},motion:{angle:0,steer:0},
  round:1,session:{coverage:0,remaining:['fist'],suggestion:'fist',hits:{},label:'iPhone-Safari'},
  fsm:{state:'IDLE',trigger_mode:'direct',cooldown_left:0,ready_left:0,hover_progress:0},
  trigger_mode:'direct',engine:null,has_3d:false,preset:'core_12',cooldown:0.85,
  custom_gestures:[],recording:{active:false,last_result:null},ip:'192.168.31.40',ports:{http:8080,https:8443}
}

async function mobile(){
  const {html,ctx,els,events,sockets,timers,run,tick}=page('mobile','iPhone')
  const ws=sockets[0]
  assert.match(html,/value="\/assets\/gesture_recognizer\.task"/)
  assert.match(html,/chrome:\/\/flags\/#unsafely-treat-insecure-origin-as-secure/)
  els.task.value='/assets/gesture_recognizer.task'
  els.modulePath.value='/assets/vision_bundle.mjs'
  els.wasm.value='/assets/wasm'
  els.engine.value='auto'
  assert.equal(run('gravitySign'),1)
  assert.match(els.axisChip.textContent,/iOS/)
  ws.receive(baseState)
  assert.match(els.mode.textContent,/观察模式/)
  assert.equal(els.httpOrigin.textContent,'http://192.168.31.40:8080')
  assert.equal(els.fsmTop.textContent,'待机 IDLE')
  assert.ok(els.fsmTop.classList.contains('idle'))
  assert.equal(els.preview.dataset.fsm,'idle')
  assert.equal(els.presetChip.textContent,'核心 12 项')

  // Trigger mode buttons send config and reflect state.
  els.tmHover.onclick()
  assert.deepEqual(ws.sent.at(-1),{type:'config',trigger_mode:'hover_clutch',round:1,sendDropped:0})
  els.tmDirect.onclick()
  assert.deepEqual(ws.sent.at(-1),{type:'config',trigger_mode:'direct',round:1,sendDropped:0})

  // FSM badge transitions: IDLE -> hover ramp -> READY -> COOLDOWN.
  ws.receive({...baseState,trigger_mode:'hover_clutch',
    fsm:{state:'IDLE',trigger_mode:'hover_clutch',hover_progress:0.6,ready_left:0,cooldown_left:0}})
  assert.ok(els.hoverTrack.classList.contains('active'))
  assert.equal(els.hoverFill.style.width,'60.0%')
  assert.ok(els.tmHover.classList.contains('on'))
  assert.ok(!els.tmDirect.classList.contains('on'))
  ws.receive({...baseState,trigger_mode:'hover_clutch',
    fsm:{state:'READY',trigger_mode:'hover_clutch',hover_progress:1.0,ready_left:2.3,cooldown_left:0}})
  assert.ok(els.fsmTop.classList.contains('ready'))
  assert.match(els.fsmTop.textContent,/手掌已锁定/)
  assert.equal(els.preview.dataset.fsm,'ready')
  ws.receive({...baseState,trigger_mode:'direct',
    fsm:{state:'COOLDOWN',trigger_mode:'direct',hover_progress:0,ready_left:0,cooldown_left:0.7}})
  assert.ok(els.fsmTop.classList.contains('cooldown'))
  assert.match(els.fsmTop.textContent,/冷却中 0\.7s/)
  assert.equal(els.preview.dataset.fsm,'cooldown')
  assert.ok(!els.hoverTrack.classList.contains('active'))

  // Custom gesture UI: start, cancel, XSS-safe textContent, delete.
  els.customName.value='双指并拢'
  els.customBase.value=''
  els.customAction.value='ctrl+c'
  els.customRecBtn.onclick()
  assert.deepEqual(ws.sent.at(-1),{type:'custom_start',name:'双指并拢',label:'双指并拢',duration:2.5,action:'ctrl+c',round:1,sendDropped:0})
  ws.receive({...baseState,recording:{active:true,id:'custom_双指并拢',label:'双指并拢',collected:10,target:37,elapsed:0.8,duration:2.5,remaining:1.7}})
  assert.equal(els.customRecWrap.hidden,false)
  assert.match(els.customRecText.textContent,/10 \/ 37/)
  els.customRecBtn.onclick()
  assert.equal(ws.sent.at(-1).type,'custom_cancel')
  const xssLabel='<img src=x onerror=alert(1)>'
  ws.receive({...baseState,custom_gestures:[{id:'custom_xss',label:xssLabel,base_gesture:null,action:'ctrl+k',samples:20,has_3d:true,updated_at:'t1'}]})
  assert.equal(els.customCount.textContent,'1 项')
  const itemRow=els.customList.children[0]
  assert.equal(itemRow.dataset.id,'custom_xss')
  assert.equal(itemRow.children[0].children[0].textContent,xssLabel)
  const itemDelBtn=itemRow.children[1].children[1]
  itemDelBtn.onclick()
  assert.deepEqual(ws.sent.at(-1),{type:'custom_delete',id:'custom_xss',round:1,sendDropped:0})

  // Original buffer-drop, toast, receipt and hit checks.
  ws.bufferedAmount=70000
  assert.equal(els.button4.onclick(),false)
  ws.receive(baseState)
  assert.match(els.error.textContent,/发送失败/)
  assert.equal([...timers.values()].at(-1).ms,2500)
  run('active=true')
  run('motion({accelerationIncludingGravity:{x:1,y:1}})')
  assert.doesNotMatch(els.motion.textContent,/推流中/)
  ws.bufferedAmount=0
  els.button4.onclick()
  assert.equal(ws.sent.at(-1).sendDropped,2)
  assert.equal(els.toast.textContent,'')
  ws.receive({type:'receipt',name:'button4',result:'观察'})
  assert.match(els.toast.textContent,/已收到.*未改电脑音量/)
  assert.equal([...timers.values()].at(-1).ms,1500)
  ws.receive({type:'receipt',name:'button4',result:'已执行'})
  assert.match(els.toast.textContent,/已执行 音量 -/)
  ws.receive({...baseState,execute:true,hit:{id:8,name:'swipe_up'}})
  assert.match(els.mode.textContent,/执行模式/)
  assert.match(els.hit.textContent,/向上挥手/)

  // GPU -> CPU fallback in createDetector.
  const tried=[]
  ctx.fake={async createFromOptions(files,options){
    tried.push(options.baseOptions.delegate)
    if(tried.at(-1)==='GPU')throw Error()
    return {close(){},detectForVideo:()=>({landmarks:[]})}
  }}
  ctx.backend=await run('createDetector(fake,{})')
  assert.deepEqual(tried,['GPU','CPU'])

  // Test GestureRecognizer path sending world, canned, handedness, engine:'gesture_recognizer'.
  const hand21=Array.from({length:21},(_,i)=>({x:0.1+i*0.01,y:0.2+i*0.01}))
  const world21=Array.from({length:21},(_,i)=>({x:0.01*i,y:-0.01*i,z:0.002*i}))
  const grDetector={
    close(){},
    recognizeForVideo:()=>({
      landmarks:[hand21],
      worldLandmarks:[world21],
      gestures:[[{categoryName:'Open_Palm',score:0.93}]],
      handedness:[[{categoryName:'Right'}]]
    })
  }
  ctx.grDetector=grDetector
  run("detector=grDetector;detectorKind='gesture_recognizer';delegate='GPU';hasLocal3d=true")
  const requests=[]
  ctx.navigator.mediaDevices={getUserMedia:()=>new Promise(r=>requests.push(r))}
  const camera=()=>{
    const track={stopped:false,stop(){this.stopped=true},getSettings:()=>({facingMode:'user'})}
    return {track,getTracks:()=>[track],getVideoTracks:()=>[track]}
  }
  let scheduled
  Object.assign(els.video,{play:async()=>{},readyState:2,currentTime:1,videoWidth:720,videoHeight:1280,
    requestVideoFrameCallback(cb){scheduled=cb;return 1},cancelVideoFrameCallback(){scheduled=null}})
  const a=camera(),b=camera()
  const p=run('startCamera()'),q=run('startCamera()')
  requests[1](b);await q
  requests[0](a);await p
  assert.equal(a.track.stopped,true)
  assert.equal(els.video.srcObject,b)
  els.video.videoWidth=0;scheduled()
  assert.equal(ws.sent.at(-1).frameWidth,undefined)
  els.video.videoWidth=720;els.video.videoHeight=1280
  scheduled()
  tick(800);els.video.currentTime++;scheduled()
  const frame=ws.sent.at(-1)
  assert.deepEqual([frame.frameWidth,frame.frameHeight,frame.mirror,frame.delegate,frame.seq],[720,1280,true,'GPU',1])
  assert.equal(frame.engine,'gesture_recognizer')
  assert.equal(frame.handedness,'Right')
  assert.deepEqual(frame.canned,{name:'Open_Palm',score:0.93})
  assert.equal(frame.world.length,21)
  assert.equal(frame.points.length,21)
  assert.equal(frame.width,undefined)
  assert.ok(frame.infer_fps>0&&frame.infer_ms>=0&&frame.ts>0)

  // Test HandLandmarker fallback path (detectForVideo).
  ctx.hlDetector={close(){},detectForVideo:()=>({landmarks:[hand21]})}
  run("detector=hlDetector;detectorKind='hand_landmarker';delegate='CPU';hasLocal3d=false")
  els.video.currentTime++;scheduled()
  const hlFrame=ws.sent.at(-1)
  assert.equal(hlFrame.engine,'hand_landmarker')
  assert.equal(hlFrame.canned,null)
  assert.deepEqual(hlFrame.world,[])
  assert.equal(hlFrame.points.length,21)

  // Test real $load.onclick() fallback from GestureRecognizer failure -> HandLandmarker via data: module.
  run('detector=null;detectorKind=null')
  const fallbackEvents=[]
  globalThis.__mockVision={
    FilesetResolver:{forVisionTasks:async()=>({})},
    GestureRecognizer:{createFromOptions:async()=>{fallbackEvents.push('GR');throw Error('no gr model')}},
    HandLandmarker:{createFromOptions:async(_,opt)=>{fallbackEvents.push('HL:'+opt.baseOptions.modelAssetPath+':'+opt.baseOptions.delegate);return {close(){},detectForVideo:()=>({landmarks:[]})}}}
  }
  try{
    els.modulePath.value='data:text/javascript,export const FilesetResolver=globalThis.__mockVision.FilesetResolver;export const GestureRecognizer=globalThis.__mockVision.GestureRecognizer;export const HandLandmarker=globalThis.__mockVision.HandLandmarker;'
    els.task.value='/assets/gesture_recognizer.task'
    await els.load.onclick()
    assert.deepEqual(fallbackEvents,['GR','GR','HL:/assets/hand_landmarker.task:GPU'])
    assert.equal(run('detectorKind'),'hand_landmarker')
    assert.match(els.engineChip.textContent,/HandLandmarker/)
  }finally{
    delete globalThis.__mockVision
  }

  ws.readyState=3
  els.video.currentTime++;scheduled()
  assert.match(els.model.textContent,/发送失败/)
  ws.readyState=1
  for(let i=0;i<10;i++){
    ctx.document.hidden=true;events.visibilitychange()
    assert.equal(els.video.srcObject,null)
    assert.equal(scheduled,null)
    assert.equal(ws.sent.at(-1).camera_off,true)
    ctx.document.hidden=false;events.visibilitychange()
    requests.at(-1)(camera());await new Promise(setImmediate)
    assert.equal(run('previous'),-1)
    assert.ok(scheduled)
  }
  els.watch.onclick()
  assert.match(sockets.at(-1).url,/viewer/)
  assert.equal(els.video.srcObject,null)
  assert.equal(events.devicemotion,undefined)
  run('ping()')
  assert.equal(sockets.at(-1).sent.length,0)
}

async function androidGravity(){
  const ios=page('mobile','iPhone')
  const android=page('mobile','Mozilla/5.0 (Linux; Android 16; Xiaomi Pad 7 Pro) Chrome/131.0')
  assert.equal(ios.run('gravitySign'),1)
  assert.equal(android.run('gravitySign'),-1)
  assert.match(android.els.axisChip.textContent,/Android/)
  ios.sockets[0].receive(baseState)
  android.sockets[0].receive(baseState)
  ios.run('active=true');ios.run('motion({accelerationIncludingGravity:{x:2.0,y:-1.0,z:9.81}})')
  android.run('active=true');android.run('motion({accelerationIncludingGravity:{x:2.0,y:-1.0,z:9.81}})')
  const ig=ios.sockets[0].sent.at(-1).gravity
  const ag=android.sockets[0].sent.at(-1).gravity
  assert.ok(ig[0]>0 && ag[0]<0)
  assert.equal(ag[0],-ig[0])
  assert.equal(ag[1],-ig[1])
  assert.equal(ag[2],-ig[2])
}

async function dashboard(){
  const {html,els,ctx,run,sockets,presetButtons}=page('dashboard')
  assert.match(html,/data-preset="core_12"/)
  assert.match(html,/chrome:\/\/flags\/#unsafely-treat-insecure-origin-as-secure/)
  assert.equal(els.cooldown.min,'0.4')
  assert.equal(els.cooldown.max,'1.5')
  els.compare.children=[{},els.left,els.right]
  const a={label:'Safari',saved_at:'2026-12-27 12:00:00',coverage:9,web:true,
    stats:{hand_frames:50,rtt_p95_ms:20,infer_fps:18},settings:{delegate:'GPU'}}
  const b={...a,label:'TrackOSC',coverage:13,web:false,stats:{hand_frames:55},settings:{}}
  ctx.fetch=async()=>({ok:true,text:async()=>[a,b].map(x=>JSON.stringify(x)).join('\n')})
  const s={...baseState,stats:{},clients:{},ports:{http:8080,https:8443,osc:9000,json:9001,dsu:26760},
    unknown_osc:[],saved:1,enabled:['fist'],drag:[0,0],latest:{},buttons:[],logs:[],last:0,
    sensitivity:1,arrows:false,dsu:'',dragging:false}
  sockets[0].receive(s)
  await new Promise(setImmediate)
  const row=label=>{
    const cells=els.compare.children.map(c=>c.textContent)
    const index=cells.indexOf(label)
    assert.ok(index>=0)
    return cells.slice(index+1,index+3)
  }
  assert.deepEqual(row('视觉覆盖'),['9/26','13/26'])
  assert.deepEqual(row('WS RTT P95 ms'),[20,'—'])
  assert.deepEqual(row('推理模式'),['GPU','—'])
  els.left.value='0';els.right.value='1';run('compare()')
  assert.deepEqual(row('手机推理 FPS'),['—',18])
  assert.equal(els.httpOrigin.textContent,'http://192.168.31.40:8080')
  assert.ok(presetButtons.find(b=>b.dataset.preset==='core_12').classList.contains('on'))
  assert.equal(els.presetBadge.textContent,'核心 12 项')

  // FSM + trigger_mode toggle.
  els.tmHover.onclick()
  assert.deepEqual(sockets[0].sent.at(-1),{type:'config',trigger_mode:'hover_clutch',round:1,sendDropped:0})
  sockets[0].receive({...s,trigger_mode:'hover_clutch',engine:'gesture_recognizer',has_3d:true,
    fsm:{state:'READY',trigger_mode:'hover_clutch',hover_progress:1.0,ready_left:1.8,cooldown_left:0}})
  assert.ok(els.fsmBadge.classList.contains('ready'))
  assert.equal(els.engineBadge.textContent,'GestureRecognizer + 3D')
  assert.equal(els.hoverWrap.hidden,false)
  assert.equal(els.hoverBar.value,1)

  // Custom gesture UI: start, bind, XSS-safe rendering, delete.
  els.customName.value='剑指'
  els.customBase.value=''
  els.customAction.value='ctrl+k'
  els.customRecBtn.onclick()
  assert.equal(sockets[0].sent.at(-1).type,'custom_start')
  const xss='<script>alert(1)</script>'
  sockets[0].receive({...s,custom_gestures:[{id:'custom_xss',label:xss,base_gesture:null,action:'ctrl+k',samples:22,has_3d:true,threshold:0.18,updated_at:'u1'}]})
  const cRow=els.customList.children[0]
  assert.equal(cRow.children[0].textContent,xss)
  const actInput=cRow.children[4]
  const saveBtn=cRow.children[5]
  const delBtn=cRow.children[7]
  actInput.value='ctrl+shift+j'
  saveBtn.onclick()
  assert.deepEqual(sockets[0].sent.at(-1),{type:'custom_bind',id:'custom_xss',action:'ctrl+shift+j',round:1,sendDropped:0})
  delBtn.onclick()
  assert.deepEqual(sockets[0].sent.at(-1),{type:'custom_delete',id:'custom_xss',round:1,sendDropped:0})

  els.remaining.checked=true
  sockets[0].receive({...s,session:{...s.session,hits:{fist:1}}})
  assert.equal(els.fist.parentNode.hidden,true)

  // Versioned link.js reference prevents stale Safari cache crashes after upgrade.
  assert.match(read('mobile.html'),/<script src="\/assets\/link\.js\?v=\d+"><\/script>/)
  assert.match(read('dashboard.html'),/<script src="\/assets\/link\.js\?v=\d+"><\/script>/)
  // Three consecutive WS closes surface an actionable reconnect hint.
  for(let i=0;i<3;i++)sockets[0].onclose()
  assert.match(els.error.textContent,/连不上电脑/)
  // First-state timeout closes silent WS and schedules reconnect cleanly.
  const fresh=page('mobile')
  const stTimer=[...fresh.timers.values()].find(t=>t.ms===4000)
  assert.ok(stTimer)
  stTimer.fn()
  assert.match(fresh.els.link.textContent,/连接超时/)
  assert.match(fresh.els.error.textContent,/连接电脑超时/)
  assert.equal(fresh.sockets[0].readyState,3)
  assert.ok([...fresh.timers.values()].some(t=>t.ms===1200))
}

mobile().then(androidGravity).then(dashboard).then(()=>console.log('link.js, mobile.html, dashboard.html OK'))
