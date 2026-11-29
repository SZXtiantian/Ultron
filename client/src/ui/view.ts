import {Box,Container,Editor,ProcessTerminal,ScrollView,TuiAltScreen,VStack,matchesKey,isKeyRelease,isKeyRepeat,visibleWidth,truncateToWidth,
 type Terminal} from '@earendil-works/pi-tui';
import {Header,Footer,MessageBlock,TaskProgress,Welcome,editorTheme,paint} from './components.js';
import type {Conversation} from '../conversation/index.js';
import type {Connection} from '../connection/index.js';

const names:Record<string,string>={
 'robot.status':'查询机器人状态','robot.model':'读取硬件模型','robot.snapshot':'拍摄图像','robot.point_cloud':'采集点云',
 'robot.transform_points':'变换坐标','robot.get_joint_state':'读取关节反馈','robot.arm_pose':'计算末端位姿',
 'robot.forward_kinematics':'计算正运动学','robot.inverse_kinematics':'计算逆运动学',
 'robot.plan_arm_move':'规划机械臂运动','robot.plan_relative_move':'规划末端相对移动','robot.execute_arm_plan':'执行机械臂计划',
 'robot.set_joint_pulses':'设置关节脉冲','robot.offset_joint_pulses':'调整关节脉冲','robot.set_gripper':'设置夹爪开口',
 'robot.gripper_state':'读取夹爪状态','system.info':'读取系统信息','system.sleep':'等待指定时长','llm.chat':'模型请求'};
export function operationLabel(op:any){return names[op.capability]??op.capability;}
export function approvalText(op:any){
 const a=op.approval??{};const lines=[a.summary??'真实硬件动作'];
 if(a.frame_id)lines.push('坐标系：'+a.frame_id);
 if(Array.isArray(a.delta_m))lines.push('相对位移 XYZ（米）：'+a.delta_m.map((n:number)=>n.toFixed(4)).join('  /  '));
 if(Array.isArray(a.target_position_m))lines.push('目标 XYZ（米）：'+a.target_position_m.map((n:number)=>n.toFixed(4)).join('  /  '));
 if(a.joint_id!==undefined)lines.push(`舵机 ${a.joint_id}：脉冲增量 ${a.delta_pulse>=0?'+':''}${a.delta_pulse}`);
 if(a.opening!==undefined)lines.push(`夹爪目标开口：${a.opening}（0 闭合 / 1 张开）`);
 const pulses=a.servo_pulses;
 if(pulses&&Object.keys(pulses).length)lines.push('舵机目标：'+Object.entries(pulses).map(([id,v])=>`${id} 号 = ${v}`).join('，'));
 if(a.parameters&&Object.keys(a.parameters).length)lines.push('调用参数：'+JSON.stringify(a.parameters));
 if(a.duration_s!==undefined)lines.push(`持续时间：${a.duration_s} 秒`);
 if(a.note)lines.push(a.note);
 lines.push('','输入 YES 仅批准本次动作；其他输入拒绝。');return lines.join('\n');
}

class Composer extends Editor {
 mode='chat';pending=false;
 protected renderTopBorder(width:number,hiddenLineCount:number){
  const label=(this.pending?' 动作确认 · YES 执行 / 其他输入拒绝 ':this.mode==='task'?' 任务输入 ':' 对话输入 ')+(hiddenLineCount?` ↑${hiddenLineCount} `:'');
  const accent=this.pending||this.mode==='task'?paint.amber:paint.cyan;
  const title=truncateToWidth('─'+label,width,'');
  return accent(title)+paint.line('─'.repeat(Math.max(0,width-visibleWidth(title))));
 }
 protected renderBottomBorder(width:number,hiddenLineCount:number){return paint.line('─'.repeat(Math.max(0,width)));}
}

export async function startUI(conversation:Conversation,connection:Connection,model:string,terminal:Terminal=new ProcessTerminal()){
 const tui=new TuiAltScreen(terminal,true);
 const transcript=new Container();const header=new Header();const footer=new Footer();
 header.model=model;
 const editor=new Composer(tui,editorTheme,{paddingX:2});
 const inputBox=new Box(1,0,paint.input);inputBox.addChild(editor);
 const scroll=new ScrollView(transcript,{follow:'end',primary:true,scrollbar:'auto',scrollbarTrackStyle:paint.line,scrollbarThumbStyle:paint.muted});
 tui.setLayoutRoot(new VStack([header,{component:scroll,grow:1,basis:0,minSize:1},{component:inputBox,shrink:1},footer]));
 tui.setFocus(editor);
 let pending:any=null;let stream:MessageBlock|undefined;let streamText='';let card:TaskProgress|undefined;let lastCard:TaskProgress|undefined;
 let welcome:Welcome|undefined=new Welcome();transcript.addChild(welcome);
 function status(){
  header.mode=conversation.mode;header.busy=conversation.busy;editor.mode=conversation.mode;editor.pending=Boolean(pending);
  footer.pending=Boolean(pending);footer.busy=conversation.busy;
  footer.history=Math.min(100,Math.round((conversation.context.summary.length+conversation.context.messages.reduce((n,m)=>n+m.content.length,0))/conversation.context.budget*100));
  tui.requestRender();
 }
 function message(role:'user'|'assistant'|'notice'|'error'|'approval',text:string){
  if(welcome){transcript.removeChild(welcome);welcome=undefined;}
  const block=new MessageBlock(role,text);transcript.addChild(block);tui.requestRender();return block;
 }
 function step(value:any){
  // Ordinary chat does not need an execution timeline.
  if(conversation.mode!=='task')return;
  if(!card){card=new TaskProgress();lastCard=card;transcript.addChild(card);}
  card.update(value);tui.requestRender();
 }
 conversation.on('mode',status);
 conversation.on('busy',(busy:boolean)=>{if(!busy&&card)card.finish();status();});
 conversation.on('notice',(s:string)=>message('notice',s));
 conversation.on('step',step);
 conversation.on('record',(report:any)=>{if(card&&!report.ok)card.failed=true;});
 conversation.on('answer',(text:string)=>{
  if(stream){stream.setText(text);tui.requestRender();}
  else stream=message('assistant',text);
 });
 connection.on('delta',(event:any)=>{
  if(!stream)stream=message('assistant','');
  streamText+=event.text;stream.setText(streamText);tui.requestRender();
 });
 connection.on('operation',(event:any)=>{
  const op=event.operation;
  if(pending?.id===op.id&&op.state!=='awaiting_approval'){pending=null;status();}
  step({id:op.id,name:operationLabel(op)+(op.error?'：'+op.error.message:''),state:op.state});
 });
 connection.on('approval',(event:any)=>{pending=event.operation;message('approval',approvalText(pending));status();});
 connection.on('diagnostic',(s:string)=>message('notice',s));
 let ticker:ReturnType<typeof setInterval>|undefined;
 const done=new Promise<void>(resolve=>{
  function exit(){
   if(conversation.busy){message('notice','请求仍在处理，请等待结束。关闭客户端不代表硬件停止。');return;}
   if(ticker)clearInterval(ticker);tui.stop();connection.close();resolve();
  }
  function toggleMode(){if(!conversation.busy)void conversation.setMode(conversation.mode==='chat'?'task':'chat').catch(e=>message('error',String(e)));}
  tui.addInputListener(data=>{
   // Global listeners run before Pi TUI filters key-up events for the editor.
   // Consume repeats/releases only for our action shortcuts; text/navigation keep repeat behavior.
   if((isKeyRelease(data)||isKeyRepeat(data))&&
      (matchesKey(data,'ctrl+c')||matchesKey(data,'ctrl+t')||matchesKey(data,'ctrl+o')))return {consume:true};
   if(matchesKey(data,'ctrl+c')){exit();return {consume:true};}
   if(matchesKey(data,'ctrl+t')){toggleMode();return {consume:true};}
   if(matchesKey(data,'ctrl+o')){if(lastCard){lastCard.expanded=!lastCard.expanded;tui.requestRender();}return {consume:true};}
   return undefined;
  });
  editor.onSubmit=text=>{
   const command=text.trim();if(!command)return;
   if(pending){
    const op=pending;pending=null;editor.setText('');status();
    void connection.request('approve',{operation_id:op.id,allow:command==='YES'}).catch(e=>message('error',String(e)));return;
   }
   if(conversation.busy){message('notice','当前请求尚未完成，输入内容已保留。');return;}
   editor.addToHistory(text);editor.setText('');
   if(command==='/exit'){exit();return;}
   if(command==='/chat'||command==='/task'){
    void conversation.setMode(command.slice(1) as 'chat'|'task').catch(e=>message('error',String(e)));return;
   }
   if(command==='/clear'){
    void conversation.clear().then(()=>{
     transcript.clear();stream=undefined;streamText='';card=undefined;lastCard=undefined;
     welcome=new Welcome();transcript.addChild(welcome);status();
    }).catch(e=>message('error',String(e)));return;
   }
   if(command==='/help'){
    message('notice','**模式**  /chat 对话，/task 任务，Ctrl+T 快速切换\n\n**输入**  Enter 发送，Shift+Enter 换行，支持多行粘贴\n\n**查看**  鼠标滚轮翻阅，Ctrl+O 展开或收起最近任务步骤\n\n**清空**  /clear 同时清空显示和上下文，任务记录与照片保留\n\n**退出**  /exit 或 Ctrl+C（请求结束后）');return;
   }
   if(command.startsWith('/')){message('notice','未识别该命令，输入 /help 查看操作方式。');return;}
   card=undefined;stream=undefined;streamText='';message('user',text);scroll.scrollToEnd();
   void conversation.turn(text).catch(e=>message('error',String(e)));
  };
 });
 ticker=setInterval(()=>{if(conversation.busy){header.frame++;tui.requestRender();}},180);
 status();tui.start();await done;
}
