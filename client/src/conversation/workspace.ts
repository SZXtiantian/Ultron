import {EventEmitter} from 'node:events';
import type {Connection} from '../connection/index.js';
import {Conversation} from './index.js';
export class Workspace extends EventEmitter {
 conversations=new Map<string,Conversation>();current:Conversation;
 constructor(public connection:Connection,first:Conversation){super();this.current=first;this.conversations.set(first.id,first);}
 private timer?:ReturnType<typeof setInterval>;private cursor=new Map<string,number>();private polling=false;
 observe(){
  this.timer=setInterval(()=>{void this.poll();},500);this.timer.unref();void this.recover(this.current);
  this.on('selected',(owner:Conversation)=>{void this.recover(owner);});
 }
 close(){if(this.timer)clearInterval(this.timer);}
 private async recover(owner:Conversation){
  try{
   if(!this.cursor.has(owner.id)){const latest=await owner.request('events',{latest:true});this.cursor.set(owner.id,latest.cursor);}
   const tasks=await owner.request('tasks');
   for(const row of tasks){if(['queued','running','cancelling','finalizing'].includes(row.state)){
    owner.lastTask=row.id;owner.emit('notice','Kernel 后台任务：'+row.id+' · '+row.state);
    const snapshot=await owner.request('task_status',{acb_id:row.id});
    for(const operation of snapshot.operations??[])if(operation.state==='awaiting_approval')this.connection.emit('approval',{conversation_id:owner.id,acb_id:row.id,operation});
   }}
  }catch{}
 }
 private async poll(){
  if(this.polling)return;this.polling=true;const owner=this.current;
  try{
   const batch=await owner.request('events',{after:this.cursor.get(owner.id)??0});this.cursor.set(owner.id,batch.cursor);
   if(batch.reset_required)await this.recover(owner);
   for(const event of batch.events){
    if(event.kind==='operation'){
     this.connection.emit('operation',{conversation_id:owner.id,acb_id:event.acb_id,turn_id:event.request_id,operation:event.operation});
     if(event.operation.state==='awaiting_approval')this.connection.emit('approval',{conversation_id:owner.id,acb_id:event.acb_id,turn_id:event.request_id,operation:event.operation});
    }
   }
  }catch{}finally{this.polling=false;}
 }
 async list(){return this.connection.request('sessions');}
 async create(title='新对话'){
  const row=await this.connection.request('create_session',{title});return this.select(row.id,title);
 }
 async select(id:string,title?:string){
  if(!/^[A-Za-z0-9_-]{1,64}$/.test(id))throw new Error('无效对话 ID。');
  const rows=await this.list();const matches=rows.filter((r:any)=>r.id===id||r.id.startsWith(id));if(matches.length>1)throw new Error('ID 前缀不唯一。');const meta=matches[0];
  if(meta)id=meta.id;
  let conversation=this.conversations.get(id);
  if(!conversation){conversation=new Conversation(this.connection,id);await conversation.initialize();conversation.title=title??meta?.title??id;this.conversations.set(id,conversation);}
  this.current=conversation;this.emit('selected',conversation);return conversation;
 }
 async stopAll(){for(const row of await this.list())await this.connection.request('stop_conversation',{conversation_id:row.id});}
}
