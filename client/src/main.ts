import {parseArgs} from 'node:util';
import {createInterface} from 'node:readline';
import {Connection} from './connection/index.js';
import {Workspace} from './conversation/workspace.js';
import {Conversation} from './conversation/index.js';
import {startUI,approvalText,operationLabel} from './ui/index.js';

const {values}=parseArgs({options:{root:{type:'string'},python:{type:'string'},once:{type:'string'},mode:{type:'string'},
 json:{type:'boolean'},'plan-only':{type:'boolean'},plain:{type:'boolean'}}});
if(!values.root||!values.python)throw new Error('客户端需要明确的部署目录和 Python 路径。');
const connection=new Connection(values.python,values.root);const conversation=new Conversation(connection);
try{
 const info=await conversation.initialize();
 const workspace=new Workspace(connection,conversation);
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
  workspace.observe();
  await startUI(conversation,connection,info.model,undefined,workspace);workspace.close();
 }else{
  const input=createInterface({input:process.stdin,output:process.stdout,terminal:false});
  const jobs=new Set<Promise<any>>();let commands=Promise.resolve();let pending:any=null;let detached=false;let ended=false;
  console.log('Agentic OS：/chat /task /new /sessions /switch ID /stop /tasks /exit');
  connection.on('approval',event=>{if(ended){void connection.request('approve',{conversation_id:event.conversation_id,acb_id:event.acb_id,operation_id:event.operation.id,allow:false});return;}
   pending=event;console.log('['+event.conversation_id+'] '+approvalText(event.operation));});
  connection.on('operation',event=>{if(!values.json)console.log(`[${event.conversation_id??'default'} ${event.operation.state}] ${operationLabel(event.operation)}`);});
  async function line(text:string){
   if(detached)return;
   const c=workspace.current;const command=text.trim();
   if(pending&&(command==='YES'||command==='NO')){const event=pending;pending=null;await connection.request('approve',{conversation_id:event.conversation_id,acb_id:event.acb_id,operation_id:event.operation.id,allow:command==='YES'});return;}
   if(command==='/exit'){detached=true;input.close();return;}
   if(command==='/stop'){await c.stop();return;}
   if(command==='/clear'){await c.clear();return;}
   if(command==='/chat'||command==='/task'){await c.setMode(command.slice(1) as 'chat'|'task');return;}
   if(command==='/new'||command.startsWith('/new ')){await workspace.create(command.slice(5)||'新对话');return;}
   if(command==='/sessions'){console.log(await workspace.list());return;}
   if(command.startsWith('/switch ')){await workspace.select(command.slice(8));return;}
   if(command==='/tasks'){console.log(await c.request('tasks'));return;}
   if(command.startsWith('/cancel ')){await c.stopTask(command.slice(8));return;}
   const insertion=command.match(/^\/(parallel|after|replace|interrupt)\s+([\s\S]+)$/);
   if(!command)return;
   const job=(insertion?c.insert(insertion[2]!,insertion[1] as any):c.turn(text)).then(result=>console.log(values.json?JSON.stringify(result):'['+c.id+'] '+result.reply));
   jobs.add(job);void job.catch(e=>{console.error(String(e));process.exitCode=1;}).finally(()=>jobs.delete(job));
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
