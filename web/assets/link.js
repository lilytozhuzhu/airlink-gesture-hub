const $ = id => document.getElementById(id)
const names={
fist:['握拳','五指收拢'],point_up:['竖食指','仅伸直食指'],victory:['比耶','食指与中指伸直'],three_fingers:['三指','食中无名指伸直'],four_fingers:['四指','拇指收起'],open_palm:['张掌','张开五指'],
thumbs_up:['点赞','拇指朝上'],thumbs_down:['倒赞','拇指朝下'],ok_sign:['OK','捏圆并伸直其余三指'],pinch:['捏合','拇食指轻捏保持'],call_me:['打电话','仅伸拇指和小指'],
push_forward:['前推','手掌靠近摄像头'],pull_back:['后拉','手掌远离摄像头'],grab_close:['抓紧','张掌快速握拳'],release_open:['弹开','握拳快速张掌'],palm_flip:['翻腕','掌心翻成掌背'],
swipe_left:['向左挥手','快速向左'],swipe_right:['向右挥手','快速向右'],swipe_up:['向上挥手','快速向上'],swipe_down:['向下挥手','快速向下'],wave:['摆手','左右折返两次'],
finger_hook:['勾食指','仅食指伸直再弯勾'],hand_beckon:['招手','四指齐勾再张开'],circle_cw:['顺时针','食指顺时针画圈'],circle_ccw:['逆时针','食指逆时针画圈'],pinch_drag:['捏合拖动','保持捏合并移动']}

const presetLabels={core_12:'核心 12 项',all_stress:'全开 26 项',cockpit_core:'座舱常用',low_false_positive:'极低误触',custom:'自定义勾选'}
function engineLabel(engine,has3d){
  if(engine==='gesture_recognizer')return has3d?'GestureRecognizer + 3D':'GestureRecognizer'
  if(engine==='hand_landmarker')return 'HandLandmarker'
  if(engine==='trackosc')return 'TrackOSC'
  return '等待输入'
}
function fsmLabel(fsm){
  const state=fsm?.state||'IDLE'
  if(state==='READY')return {text:'手掌已锁定 · 请做动作',cls:'ready'}
  if(state==='COOLDOWN'||state==='REFRACTORY'){
    const left=Math.max(0,Number(fsm?.cooldown_left)||0).toFixed(1)
    return {text:'冷却中 '+left+'s',cls:'cooldown'}
  }
  return {text:'待机 IDLE',cls:'idle'}
}
function gestureTitle(key,customList,labels){
  if(Array.isArray(customList)){
    const match=customList.find(g=>g&&(g.id===key||('custom:'+g.id)===key))
    if(match)return match.label||match.name||match.id||key
  }
  if(names[key])return names[key][0]
  if(key==='shake')return '摇晃'
  if(labels&&labels[key])return labels[key]
  return key
}
function platformGravitySign(ua){
  return /Android/i.test(ua||'')?-1:1
}

let socket, sendDropped=0, errorTimer, reconnect, stateTimer, roundId, wsFails=0
function warn(message){
  $('error').textContent=message
  clearTimeout(errorTimer)
  errorTimer=setTimeout(()=>$('error').textContent='',2500)
}
function send(message){
  if(socket?.readyState===1 && socket.bufferedAmount<=65536){
    try{
      socket.send(JSON.stringify({...message,round:roundId,sendDropped}))
      return true
    }catch{}
  }
  sendDropped++
  warn('发送失败 · 请检查连接或稍后重试')
  return false
}
function config(values){return send({type:'config',...values})}
function signal(name){return send({signal:name})}
function connect(device,render,pong,feedback,offline){
  clearTimeout(reconnect)
  clearTimeout(stateTimer)
  socket?.close()
  const ws=socket=new WebSocket((location.protocol==='https:'?'wss':'ws')+'://'+location.host+'/ws?device='+device)
  let gotState=false
  const scheduleReconnect=()=>{
    clearTimeout(reconnect)
    reconnect=setTimeout(()=>connect(device,render,pong,feedback,offline),1200)
  }
  stateTimer=setTimeout(()=>{
    if(socket!==ws||gotState)return
    wsFails++
    $('link').textContent='连接超时 · 正在重连'
    warn(location.protocol==='https:'?'连接电脑超时 · 请确认服务已启动、同 Wi-Fi 且已信任 CA 证书':'连接电脑超时 · 请确认电脑已启动 Phone Hub 且同 Wi-Fi')
    offline?.()
    try{ws.close()}catch{}
    scheduleReconnect()
  },4000)
  ws.onclose=()=>{
    if(socket!==ws)return
    clearTimeout(stateTimer)
    wsFails++
    $('link').textContent='离线 · 正在重连'
    if(wsFails>=3)warn(location.protocol==='https:'?'连不上电脑 · 请确认服务已启动、同 Wi-Fi 且已信任 CA 证书':'连不上电脑 · 请确认电脑已启动 Phone Hub 且同 Wi-Fi')
    offline?.()
    scheduleReconnect()
  }
  ws.onmessage=e=>{
    if(socket!==ws)return
    wsFails=0
    const data=JSON.parse(e.data)
    if(data.type==='state'){
      if(!data.session){
        $('link').textContent='旧版服务 · 请连接新版 Phone Hub'
        return
      }
      gotState=true
      clearTimeout(stateTimer)
      $('link').textContent=data.execute?'在线 · 执行模式':'在线 · 观察模式'
      if(data.error)warn(data.error)
      const changed=roundId!==data.round
      if(changed){
        roundId=data.round
        sendDropped=0
      }
      render(data,changed)
    }else if(data.type==='pong')pong?.(data.id)
    else if(data.type==='error')warn(data.message)
    else feedback?.(data)
  }
}
