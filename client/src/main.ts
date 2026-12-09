import {routeCommand} from './commands/index.js';
import {parseArgs} from 'node:util';
import {createInterface} from 'node:readline';
import {Connection} from './connection/index.js';
import {Workspace} from './conversation/workspace.js';
import {Conversation} from './conversation/index.js';
import {startUI,approvalText,operationLabel} from './ui/index.js';

const {values}=parseArgs({options:{root:{type:'string'},python:{type:'string'},once:{type:'string'},mode:{type:'string'},
 session:{type:'string'},json:{type:'boolean'},'plan-only':{type:'boolean'},plain:{type:'boolean'}}});
if(!values.root||!values.python)throw new Error('客户端需要明确的部署目录和 Python 路径。');
const connection=new Connection(values.python,values.root);const conversation=new Conversation(connection,values.session??'default');
try{
 const info=await conversation.initialize();
 const workspace=new Workspace(connection,conversation);
 if(values.mode){if(!['chat','task'].includes(values.mode))throw new Error('模式必须是 chat 或 task');await conversation.setMode(values.mode as 'chat'|'task');}
 if(values.once!==undefined){
  connection.on('approval',event=>{void connection.request('approve',{conversation_id:event.conversation_id,acb_id:event.acb_id,operation_id:event.operation.id,allow:false}).catch(error=>console.error(String(error)));});
  let streamText='';
  if(!values.json){connection.on('delta',e=>{streamText+=e.text;process.stdout.write(e.text);});conversation.on('notice',s=>console.error(s));}
  const result=await conversation.turn(values.once,values['plan-only']??false);
  if(values.json)console.log(JSON.stringify(result,null,2));else console.log(streamText===result.reply?'':(streamText?'\n':'')+result.reply);
  if(!result.ok)process.exitCode=1;
  connection.close();
 }else if(!values.plain&&process.stdin.isTTY&&process.stdout.isTTY){
  workspace.observe();
  await startUI(conversation,connection,info.model,undefined,workspace);workspace.close();
 }else{
  const input=createInterface({input:process.stdin,output:process.stdout,terminal:false});
  const jobs=new Set<Promise<any>>();let commands=Promise.resolve();let pending:any=null;let detached=false;let ended=false;
  console.log('Agentic OS：/help 查看指令；/mode chat|task 切换模式。');
  connection.on('approval',event=>{if(ended){void connection.request('approve',{conversation_id:event.conversation_id,acb_id:event.acb_id,operation_id:event.operation.id,allow:false});return;}
   pending=event;console.log('['+event.conversation_id+'] '+approvalText(event.operation));});
  connection.on('operation',event=>{if(!values.json)console.log(`[${event.conversation_id??'default'} ${event.operation.state}] ${operationLabel(event.operation)}`);});
  const print=(text:string)=>console.log(text);
  function send(text:string,relation:any='auto'){
   const c=workspace.current;
   const job=(relation==='auto'?c.turn(text):c.insert(text,relation)).then(result=>console.log(values.json?JSON.stringify(result):'['+c.title+'] '+(result.reply??'请求已停止。')));
   jobs.add(job);void job.catch(e=>{console.error(String(e));process.exitCode=1;}).finally(()=>jobs.delete(job));
  }
  async function line(text:string){
   if(detached)return;
   const command=text.trim();
   if(pending&&(command==='YES'||command==='NO')){const event=pending;pending=null;await connection.request('approve',{conversation_id:event.conversation_id,acb_id:event.acb_id,operation_id:event.operation.id,allow:command==='YES'});return;}
   const handled=await routeCommand(text,{current:()=>workspace.current,workspace,print,send,clear:()=>{},exit:()=>{detached=true;input.close();}});
   if(!handled&&command)send(text);
  }
  input.on('line',text=>{commands=commands.then(()=>line(text)).catch(e=>{console.error(String(e));process.exitCode=1;});});
  await new Promise<void>(resolve=>input.on('close',()=>{ended=true;resolve();}));
  await commands;if(!detached)await Promise.allSettled([...jobs]);connection.close();

 }
}catch(error){
 if(values.json)console.log(JSON.stringify({ok:false,error:{code:'client_error',message:String(error)}}));
 else console.error('请求未完成：'+String(error));
 connection.close();process.exitCode=1;
}
