import test from 'node:test';
import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {Conversation} from '../dist/conversation/index.js';
import {Context} from '../dist/conversation/context.js';
import {decision} from '../dist/knowledge/index.js';
import {Editor,visibleWidth} from '@earendil-works/pi-tui';
import {editorTheme,startUI} from '../dist/ui/index.js';
import xterm from '@xterm/headless';
import {Header,Footer,MessageBlock,TaskProgress} from '../dist/ui/components.js';

class Fake extends EventEmitter {
 calls=[];answers=[];
 close(){}
 async request(method,params={}){
  this.calls.push({method,params});
  if(method==='initialize')return {client:{},model:'test'};
  if(method==='context')return params.value?{saved:true}:{summary:'',messages:[]};
  if(method==='model')return {content:this.answers.shift()??'你好'};
  if(method==='catalog')return {capabilities:[],apps:[],skills:[]};
  if(method==='knowledge')return {capabilities:[{name:'system.info'}],apps:[],skills:[{kind:'sdk',id:'core',content:'项目专属SDK知识'}],source:'configured_backend'};
  if(method==='begin_turn')return {turn_id:'turn'};
  if(method==='task')return {ok:true,task_id:'task',mode:params.plan_only?'plan':'execute',executed:!params.plan_only,result:{simulated:true},operations:[]};
  return {};
 }
}
test('chat receives SDK knowledge and keeps context without starting execution',async()=>{
 const connection=new Fake();const c=new Conversation(connection);await c.initialize();
 await c.turn('你好');await c.turn('我刚才说了什么');
 assert.equal(connection.calls.filter(x=>x.method==='task').length,0);
 assert.equal(connection.calls.filter(x=>x.method==='catalog').length,0);
 const prompts=connection.calls.filter(x=>x.method==='model');
 assert.equal(connection.calls.filter(x=>x.method==='knowledge').length,2);
 assert.ok(prompts[0].params.messages[0].content.includes('项目专属SDK知识'));
 assert.ok(prompts[0].params.messages[0].content.includes('system.info'));
 assert.ok(prompts[1].params.messages.some(x=>x.content==='你好'));
});
test('task validates one full policy, executes once and sends real results to summarizer',async()=>{
 const f=new Fake();f.answers=[JSON.stringify({kind:'policy',source:'async def main(sdk, apps):\n    return await sdk.system.info()'}),'这是模拟结果。'];
 const c=new Conversation(f);await c.initialize();await c.setMode('task');
 const r=await c.turn('读取系统信息');
 assert.equal(r.reply,'这是模拟结果。');
 assert.equal(f.calls.filter(x=>x.method==='task').length,1);
 assert.ok(f.calls.findIndex(x=>x.method==='validate')<f.calls.findIndex(x=>x.method==='task'));
 assert.ok(f.calls.filter(x=>x.method==='model')[1].params.messages[1].content.includes('simulated'));
});
test('clarification and malformed model output never execute',async()=>{
 for(const answer of [JSON.stringify({kind:'clarification',message:'请说明颜色'}),'run arbitrary shell']){
  const f=new Fake();f.answers=[answer];const c=new Conversation(f);await c.initialize();await c.setMode('task');
  try{await c.turn('抓木块');}catch{}
  assert.equal(f.calls.filter(x=>x.method==='task').length,0);
 }
 assert.throws(()=>decision('{"kind":"policy","source":"x","extra":true}'));
});

test('validation failure becomes a natural reply, preserves draft ID and never executes',async()=>{
 const f=new Fake();const original=f.request.bind(f);f.answers=[JSON.stringify({kind:'policy',source:'async def main(sdk, apps):\n    sdk = 1\n    return {}'}),'脚本覆盖了保留变量，校验未通过，本轮未执行。'];
 f.request=async(method,params)=>{if(method==='validate')throw new Error('Assignment must target local variables');return original(method,params);};
 const c=new Conversation(f);const events=[];c.on('step',e=>events.push(e));await c.initialize();await c.setMode('task');
 const result=await c.turn('连续拍两张');
 assert.equal(result.ok,false);assert.equal(result.executed,false);assert.equal(result.draft_id,'turn');
 assert.ok(result.reply.includes('未执行'));assert.equal(f.calls.filter(x=>x.method==='task').length,0);
 assert.equal(events.at(-1).id,'plan');assert.equal(events.at(-1).state,'failed');
});

test('blank provider output is distinguished from script validation and user input',async()=>{
 const f=new Fake();f.answers=['  \n  ','模型返回了空白规划，任务没有执行。'];
 const c=new Conversation(f);await c.initialize();await c.setMode('task');
 const report=await c.turn('拍照并抬高夹爪');
 assert.equal(report.error.code,'model_empty_output');assert.equal(report.error.origin,'model_response');
 assert.equal(report.executed,false);assert.equal(report.draft_id,'turn');
 assert.equal(f.calls.filter(x=>x.method==='validate'||x.method==='task').length,0);
 assert.throws(()=>decision('null'),error=>error.code==='model_output_schema');
});
test('clear removes history; compaction keeps recent turns and bounds summary',async()=>{
 const ctx=new Context(4096);ctx.messages=Array.from({length:20},(_,i)=>({role:i%2?'assistant':'user',content:'中文内容'.repeat(300)}));
 assert.equal(await ctx.compact({complete:async()=> '已讨论任务；不代表动作授权。'}),true);
 assert.equal(ctx.messages.length,4);assert.ok(ctx.summary.includes('不代表动作授权'));
 ctx.clear();assert.deepEqual(ctx.snapshot(),{summary:'',messages:[]});
});
test('mode switching and concurrent user turns are blocked while busy',async()=>{
 const f=new Fake();const c=new Conversation(f);await c.initialize();c.busy=true;
 await assert.rejects(c.setMode('task'));await assert.rejects(c.turn('重复提交'));await assert.rejects(c.clear());
 assert.equal(c.mode,'chat');
});
test('Chinese multiline paste, mixed width and character editing preserve input',()=>{
 const editor=new Editor({requestRender(){},terminal:{rows:30,columns:80}},editorTheme);
 editor.handleInput('\x1b[200~你好，robot\n抓取红色木块🙂\x1b[201~');
 assert.equal(editor.getExpandedText(),'你好，robot\n抓取红色木块🙂');
 assert.equal(visibleWidth('你好robot'),9);
 editor.setText('你好木块');editor.handleInput('\x7f');
 assert.equal(editor.getText(),'你好木');
 assert.ok(editor.render(40).length>=2);
});

test('real TUI renderer displays Chinese input, mode and execution steps in a terminal',async()=>{
 const screen=new xterm.Terminal({cols:96,rows:28,allowProposedApi:true});
 const terminal={columns:96,rows:28,kittyProtocolActive:false,
  start(input){this.input=input;},stop(){},write(data){screen.write(data);},async drainInput(){},
  moveBy(){},hideCursor(){},showCursor(){},clearLine(){},clearFromCursor(){},clearScreen(){},setTitle(){},setProgress(){},setProgramStatus(){}};
 const f=new Fake();const c=new Conversation(f);await c.initialize();
 const ui=startUI(c,f,'测试模型',terminal);
 const pause=()=>new Promise(resolve=>setTimeout(resolve,80));
 const read=()=>Array.from({length:screen.rows},(_,i)=>screen.buffer.active.getLine(i)?.translateToString(true)??'').join('\n');
 await pause();terminal.input('\x1b[200~你好，机器人\x1b[201~');await pause();
 assert.ok(read().includes('你好，机器人'));
 terminal.input('\r');await pause();
 terminal.input('\x1b[200~/task\x1b[201~');terminal.input('\r');await pause();
 assert.ok(read().includes('任务模式'));
 f.emit('operation',{operation:{id:'op',capability:'robot.snapshot',state:'succeeded'}});await pause();
 assert.ok(read().includes('✓ 拍摄图像'));
 f.emit('approval',{operation:{id:'approve1',approval:{summary:'下降',target_position_m:[.1,0,.05],servo_pulses:{'2':285},duration_s:2,note:'未经碰撞规划'}}});await pause();
 assert.ok(read().includes('动作确认'));assert.ok(read().includes('285'));assert.ok(read().includes('0.0500'));
 terminal.input('NO');terminal.input('\r');await pause();
 assert.equal(f.calls.find(x=>x.method==='approve').params.allow,false);
 terminal.input('\x1b[200~/exit\x1b[201~');terminal.input('\r');await ui;screen.dispose();
});

test('layout fits narrow terminals and uses explicit message roles',()=>{
 const header=new Header();header.model='deepseek-flash';
 for(const width of [40,60,80,108]){
  for(const component of [header,new Footer(),new MessageBlock('user','中文与 English 混排，长段落需要换行。'.repeat(4)),new MessageBlock('assistant','**回答**\n\n`代码示例`')]){
   assert.ok(component.render(width).every(line=>visibleWidth(line)<=width),`${width}-column overflow`);
  }
 }
});

test('Ctrl+T toggles only on press, not Kitty repeat or release events',async()=>{
 const screen=new xterm.Terminal({cols:80,rows:24,allowProposedApi:true});
 const terminal={columns:80,rows:24,kittyProtocolActive:false,
  start(input){this.input=input;},stop(){},write(data){screen.write(data);},async drainInput(){},
  moveBy(){},hideCursor(){},showCursor(){},clearLine(){},clearFromCursor(){},clearScreen(){},setTitle(){},setProgress(){},setProgramStatus(){}};
 const f=new Fake();const c=new Conversation(f);await c.initialize();
 const ui=startUI(c,f,'测试模型',terminal);
 const pause=()=>new Promise(resolve=>setTimeout(resolve,30));
 try{
  terminal.input('\x1b[116;5:1u');await pause();assert.equal(c.mode,'task');
  terminal.input('\x1b[116;5:2u');await pause();assert.equal(c.mode,'task');
  terminal.input('\x1b[116;5:3u');await pause();assert.equal(c.mode,'task');
  assert.equal(f.calls.filter(x=>x.method==='set_mode').length,2); // initialization and one press
  terminal.input('\x1b[116;5:1u');await pause();assert.equal(c.mode,'chat');
  terminal.input('\x1b[116;5:3u');await pause();assert.equal(c.mode,'chat');
  terminal.input('\x14');await pause();assert.equal(c.mode,'task');
  terminal.input('\x14');await pause();assert.equal(c.mode,'chat');
 }finally{
  terminal.input('\x1b[200~/exit\x1b[201~');terminal.input('\r');await ui;screen.dispose();
 }
});
test('finished tasks collapse but failures and clarification remain explicit',()=>{
 const ok=new TaskProgress();ok.update({id:'a',name:'拍摄图像',state:'succeeded'});ok.finish();
 assert.equal(ok.expanded,false);
 assert.ok(ok.render(80).some(line=>line.includes('Ctrl+O')));
 const failed=new TaskProgress();failed.update({id:'a',name:'服务超时',state:'failed'});
 failed.update({id:'summary',name:'结果回复已生成',state:'succeeded'});failed.finish();
 assert.equal(failed.expanded,true);assert.ok(failed.render(80).some(line=>line.includes('任务未完成')));
 const clarification=new TaskProgress();clarification.update({id:'plan',name:'需要补充信息，未执行任务',state:'succeeded'});clarification.finish();
 assert.ok(clarification.render(80).some(line=>line.includes('未执行')));
});
import {Workspace} from '../dist/conversation/workspace.js';
import {Model} from '../dist/model/index.js';
const deferred=()=>{let resolve,reject;const promise=new Promise((a,b)=>{resolve=a;reject=b;});return {promise,resolve,reject};};
const tick=()=>new Promise(r=>setTimeout(r,5));
const waitFor=async(check)=>{for(let i=0;i<300&&!check();i++)await tick();assert.ok(check(),'condition did not become true');};

test('insertion during planning revokes old generation and never submits its source',async()=>{
 const f=new Fake();const old=deferred();let models=0;let turns=0;
 const original=f.request.bind(f);
 f.request=async(method,params={})=>{
  if(method==='begin_turn'){f.calls.push({method,params});return {turn_id:'turn'+(++turns)};}
  if(method==='model'&&params.purpose==='planning'){
   f.calls.push({method,params});models++;
   return models===1?old.promise:{content:JSON.stringify({kind:'policy',source:'async def main(sdk, apps):\n    return await sdk.system.info()'})};
  }return original(method,params);
 };
 const c=new Conversation(f);await c.initialize();await c.setMode('task');
 const first=c.turn('原任务');await waitFor(()=>models===1);
 const second=c.turn('新增要求');
 await waitFor(()=>f.calls.some(x=>x.method==='task'));
 old.resolve({content:JSON.stringify({kind:'policy',source:'async def main(sdk, apps):\n    return await sdk.robot.snapshot()'})});
 const result=await first;await second;
 assert.equal(result.cancelled,true);assert.equal(f.calls.filter(x=>x.method==='task').length,1);
 assert.ok(f.calls.some(x=>x.method==='cancel_planning'&&x.params.turn_id==='turn1'));
 assert.ok(f.calls.find(x=>x.method==='task').params.request.includes('新增要求'));
});

test('executing insertion creates a second ACB and waits for fresh predecessor facts',async()=>{
 const f=new Fake();const running=deferred();let turns=0;let tasks=0;let predecessorDone=false;
 const original=f.request.bind(f);
 f.request=async(method,params={})=>{
  if(method==='begin_turn'){f.calls.push({method,params});return {turn_id:'turn'+(++turns)};}
  if(method==='model'&&params.purpose==='planning'){f.calls.push({method,params});return {content:JSON.stringify({kind:'policy',source:'async def main(sdk, apps):\n    return await sdk.system.info()'})};}
  if(method==='task'){
   f.calls.push({method,params});tasks++;
   f.emit('submitted',{conversation_id:'default',turn_id:params.turn_id,acb:{id:'acb'+tasks}});
   if(tasks===1)return running.promise;
   return {ok:true,task_id:'acb2',operations:[]};
  }
  if(method==='task_status')return {done:predecessorDone,report:{ok:true,task_id:'acb1',result:{fresh:true},operations:[]}};
  return original(method,params);
 };
 const c=new Conversation(f);await c.initialize();await c.setMode('task');
 const first=c.turn('第一个任务');await waitFor(()=>tasks===1);
 const second=c.turn('后续任务');await tick();assert.equal(tasks,1);assert.equal(turns,1);
 predecessorDone=true;running.resolve({ok:true,task_id:'acb1',operations:[]});await Promise.all([first,second]);
 assert.equal(tasks,2);assert.deepEqual(f.calls.filter(x=>x.method==='task')[1].params.after,['acb1']);
});

test('explicit parallel insertion submits without waiting for active task completion',async()=>{
 const f=new Fake();const firstResult=deferred();const original=f.request.bind(f);let tasks=0;let turns=0;
 f.request=async(method,params={})=>{
  if(method==='begin_turn')return {turn_id:'t'+(++turns)};
  if(method==='model'&&params.purpose==='planning')return {content:JSON.stringify({kind:'policy',source:'async def main(sdk, apps):\n    return await sdk.system.info()'})};
  if(method==='task'){tasks++;f.calls.push({method,params});f.emit('submitted',{conversation_id:'default',turn_id:params.turn_id,acb:{id:'a'+tasks}});return tasks===1?firstResult.promise:{ok:true,task_id:'a2',operations:[]};}
  return original(method,params);
 };
 const c=new Conversation(f);await c.initialize();await c.setMode('task');const first=c.turn('任务一');await waitFor(()=>tasks===1);
 await c.insert('独立任务','parallel');assert.equal(tasks,2);assert.deepEqual(f.calls.filter(x=>x.method==='task')[1].params.after,[]);
 firstResult.resolve({ok:true,task_id:'a1',operations:[]});await first;
});

test('workspace switches contexts without stopping another conversation',async()=>{
 const f=new Fake();const original=f.request.bind(f);let sessions=[{id:'default',title:'默认对话'}];let n=0;
 f.request=async(method,params={})=>{
  if(method==='sessions')return sessions;
  if(method==='create_session'){const row={id:'s'+(++n),title:params.title};sessions.push(row);return row;}
  return original(method,params);
 };
 const first=new Conversation(f);await first.initialize();first.context.messages.push({role:'user',content:'只在第一个对话'});
 const workspace=new Workspace(f,first);await workspace.create('第二个');const second=workspace.current;
 assert.notEqual(second,first);assert.equal(second.context.messages.length,0);
 await workspace.select('default');assert.equal(workspace.current,first);assert.equal(first.context.messages[0].content,'只在第一个对话');
 assert.equal(f.calls.filter(x=>x.method==='stop_conversation').length,0);
});

test('stop waits for Kernel task cleanup rather than merely clearing client busy state',async()=>{
 const f=new Fake();const original=f.request.bind(f);let polls=0;
 f.request=async(method,params={})=>{
  if(method==='stop_conversation'){f.calls.push({method,params});return {cancelling:['task']};}
  if(method==='task_status'){polls++;return {done:polls>1,report:{state:'cancelled'}};}
  return original(method,params);
 };
 const c=new Conversation(f,'session-a');await c.initialize();await c.stop();assert.equal(polls,2);
 assert.equal(f.calls.find(x=>x.method==='stop_conversation').params.conversation_id,'session-a');
});

test('model budget trims old messages and rejects oversized mandatory knowledge',async()=>{
 const f=new Fake();const model=new Model(f);model.contextTokens=10000;model.outputTokens=2000;
 await model.complete([{role:'system',content:'规则'},...Array.from({length:80},()=>({role:'user',content:'历史'.repeat(100)})),{role:'user',content:'本轮'}]);
 const request=f.calls.at(-1);assert.ok(request.params.messages.length<=64);assert.equal(request.params.messages.at(-1).content,'本轮');
 await assert.rejects(model.complete([{role:'system',content:'知识'.repeat(10000)},{role:'user',content:'问题'}]));
});


test('Ctrl+C stops the conversation while the TUI remains open until /exit',async()=>{
 const screen=new xterm.Terminal({cols:80,rows:24,allowProposedApi:true});
 const terminal={columns:80,rows:24,kittyProtocolActive:false,
  start(input){this.input=input;},stop(){this.stopped=true;},write(data){screen.write(data);},async drainInput(){},
  moveBy(){},hideCursor(){},showCursor(){},clearLine(){},clearFromCursor(){},clearScreen(){},setTitle(){},setProgress(){},setProgramStatus(){}};
 const f=new Fake();const c=new Conversation(f);await c.initialize();const ui=startUI(c,f,'test',terminal);
 terminal.input('\x03');await waitFor(()=>f.calls.some(x=>x.method==='stop_conversation'));assert.notEqual(terminal.stopped,true);
 terminal.input('\x1b[200~/exit\x1b[201~');terminal.input('\r');await ui;assert.equal(terminal.stopped,true);screen.dispose();
});
