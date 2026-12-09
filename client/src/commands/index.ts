import type {Conversation,Relation} from '../conversation/index.js';
import type {Workspace} from '../conversation/workspace.js';
import {compactReport} from '../conversation/index.js';

export const HELP=`**对话**  /new [名称] · /sessions · /switch 名称或ID · /delete [名称或ID]

**模式**  /mode [chat|task]；普通输入在规划中补充要求、执行中追加任务

**任务**  /tasks [ID] 查看 · /stop [ID] 停止；省略 ID 停止整个当前对话

**插入**  /send parallel|after|replace|interrupt 内容

**其他**  /clear 清空上下文 · /exit 脱离客户端 · /help

Ctrl+C 停止当前对话；/exit 保留后台任务。YES/NO 只用于当前动作确认。`;
const COMMANDS=new Set(['help','mode','new','sessions','switch','delete','tasks','stop','send','clear','exit']);
export function parseCommand(text:string){
 const trimmed=text.trim();if(!trimmed.startsWith('/'))return null;
 const match=trimmed.match(/^\/(\S+)(?:\s+([\s\S]*))?$/);
 if(!match||!COMMANDS.has(match[1]!))throw new Error('未知指令，输入 /help 查看；旧指令已收拢到 /mode、/tasks、/stop 和 /send。');
 let argument=(match[2]??'').trim();
 if(argument.length>=2&&((argument.startsWith('"')&&argument.endsWith('"'))||(argument.startsWith("'")&&argument.endsWith("'"))))argument=argument.slice(1,-1);
 return {name:match[1]!,argument};
}
export function sessionText(rows:any[],current:string){
 return 'ID · 名称（* 为当前会话）\n'+rows.map(r=>`${r.id===current?'*':' '} ${r.id==='default'?'default':r.id.slice(0,8)} · ${r.title}`).join('\n')+'\n用 /switch 名称或唯一 ID 前缀切换；数字不是列表序号。';
}
async function taskId(c:Conversation,selector:string){return (await c.request('resolve_task',{selector})).id as string;}
export type CommandContext={current:()=>Conversation;workspace:Workspace;print:(text:string)=>void;clear:()=>void;exit:()=>void;send:(text:string,relation:Relation)=>void};
export async function routeCommand(text:string,ctx:CommandContext){
 const parsed=parseCommand(text);if(!parsed)return false;
 const {name,argument}=parsed;const c=ctx.current();
 if(['help','sessions','clear','exit'].includes(name)&&argument)throw new Error('/'+name+' 不接受参数。');
 switch(name){
  case 'help':ctx.print(HELP);break;
  case 'mode':
   if(!argument)ctx.print('当前模式：'+c.mode+'。/mode chat 仅交流，/mode task 可执行任务。');
   else if(argument==='chat'||argument==='task'){await c.setMode(argument);ctx.print('已切换到 '+argument+' 模式。');}
   else throw new Error('用法：/mode chat 或 /mode task');break;
  case 'new':await ctx.workspace.create(argument||undefined);break;
  case 'sessions':ctx.print(sessionText(await ctx.workspace.list(),c.id));break;
  case 'switch':if(!argument)throw new Error('用法：/switch 名称或ID');await ctx.workspace.select(argument);break;
  case 'delete':{const row=await ctx.workspace.remove(argument||c.id);ctx.print('已删除会话 '+row.title+'；任务记录和照片保留。');break;}
  case 'tasks':
   if(argument){const key=await taskId(c,argument);const row=await c.request('task_status',{acb_id:key});ctx.print(JSON.stringify(row.done?compactReport(row.report):{...row.acb,graph:undefined,operation_graph:undefined},null,2));}
   else{const rows=await c.request('tasks');ctx.print(rows.map((r:any)=>r.id+' · '+r.state+' · '+(r.waiting_reason??'')).join('\n')||'当前会话暂无任务。');}break;
  case 'stop':if(argument){await c.stopTask(await taskId(c,argument));ctx.print('已请求停止该任务；可用 /tasks ID 查看清理状态。');}else await c.stop();break;
  case 'send':{
   const match=argument.match(/^(parallel|after|replace|interrupt)\s+([\s\S]+)$/);
   if(!match)throw new Error('用法：/send parallel|after|replace|interrupt 内容');
   ctx.send(match[2]!,match[1] as Relation);break;
  }
  case 'clear':await c.clear();ctx.clear();ctx.print('当前会话上下文已清空；任务记录保留。');break;
  case 'exit':ctx.exit();break;
 }
 return true;
}
