import {parseArgs} from 'node:util';
import {createInterface} from 'node:readline';
import {Connection} from './connection/index.js';
import {Conversation} from './conversation/index.js';
import {startUI,approvalText,operationLabel} from './ui/index.js';

const {values}=parseArgs({options:{root:{type:'string'},python:{type:'string'},once:{type:'string'},mode:{type:'string'},
 json:{type:'boolean'},'plan-only':{type:'boolean'},plain:{type:'boolean'}}});
if(!values.root||!values.python)throw new Error('客户端需要明确的部署目录和 Python 路径。');
const connection=new Connection(values.python,values.root);const conversation=new Conversation(connection);
try{
 const info=await conversation.initialize();
 if(values.mode){if(!['chat','task'].includes(values.mode))throw new Error('模式必须是 chat 或 task');await conversation.setMode(values.mode as 'chat'|'task');}
 if(values.once!==undefined){
  connection.on('approval',event=>{void connection.request('approve',{operation_id:event.operation.id,allow:false});});
  let streamText='';
  if(!values.json){connection.on('delta',e=>{streamText+=e.text;process.stdout.write(e.text);});conversation.on('notice',s=>console.error(s));}
  const result=await conversation.turn(values.once,values['plan-only']??false);
  if(values.json)console.log(JSON.stringify(result,null,2));else console.log(streamText===result.reply?'':(streamText?'\n':'')+result.reply);
  if(!result.ok)process.exitCode=1;
  connection.close();
 }else if(!values.plain&&process.stdin.isTTY&&process.stdout.isTTY){
  await startUI(conversation,connection,info.model);
 }else{
  // Plain terminal mode is also the deterministic pipe interface for integration tests.
  const input=createInterface({input:process.stdin,output:process.stdout,terminal:false});
  let pending:any=null;let chain=Promise.resolve();let closing=false;let inputEnded=false;
  console.log('Agentic OS：/chat 对话，/task 任务，/clear 清空，/exit 退出。');
  connection.on('approval',event=>{
   if(inputEnded){void connection.request('approve',{operation_id:event.operation.id,allow:false});return;}
   pending=event.operation;console.log(approvalText(pending));
  });
  connection.on('operation',event=>{if(pending?.id===event.operation.id&&event.operation.state!=='awaiting_approval')pending=null;
    if(!values.json)console.log(`[${event.operation.state}] ${operationLabel(event.operation)}`);});
  input.on('line',text=>{
   if(pending){const op=pending;pending=null;void connection.request('approve',{operation_id:op.id,allow:text.trim()==='YES'});return;}
   chain=chain.then(async()=>{
    if(closing)return;
    if(text==='/exit'){closing=true;input.close();return;}
    if(text==='/clear'){await conversation.clear();console.log('上下文已清空。');return;}
    if(text==='/chat'||text==='/task'){await conversation.setMode(text.slice(1) as 'chat'|'task');console.log(`已切换${text==='/chat'?'对话':'任务'}模式。`);return;}
    if(text.trim()){const result=await conversation.turn(text);console.log(values.json?JSON.stringify(result):result.reply);}
   }).catch(e=>{console.error(String(e));process.exitCode=1;});
  });
  await new Promise<void>(resolve=>input.on('close',()=>{inputEnded=true;resolve();}));await chain;connection.close();
 }
}catch(error){
 if(values.json)console.log(JSON.stringify({ok:false,error:{code:'client_error',message:String(error)}}));
 else console.error('请求未完成：'+String(error));
 connection.close();process.exitCode=1;
}
