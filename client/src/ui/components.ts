import {Markdown,Text,visibleWidth,truncateToWidth,stripTerminalSequences,
 type Component,type MarkdownTheme,type EditorTheme} from '@earendil-works/pi-tui';

const fg=(r:number,g:number,b:number)=>(text:string)=>`\x1b[38;2;${r};${g};${b}m${text}\x1b[39m`;
const bg=(r:number,g:number,b:number)=>(text:string)=>`\x1b[48;2;${r};${g};${b}m${text}\x1b[49m`;
export const paint={text:fg(220,226,237),muted:fg(138,151,172),line:fg(65,79,101),cyan:fg(103,219,239),
 violet:fg(184,161,255),green:fg(116,216,160),amber:fg(245,195,104),red:fg(247,139,148),
 bold:(s:string)=>`\x1b[1m${s}\x1b[22m`,user:bg(25,35,49),input:bg(19,27,39),warn:bg(49,39,22)};
export const editorTheme:EditorTheme={borderColor:paint.line,selectList:{selectedPrefix:paint.cyan,selectedText:paint.text,
 description:paint.muted,scrollInfo:paint.muted,noMatch:paint.muted}};
export const markdownTheme:MarkdownTheme={heading:s=>paint.bold(paint.text(s)),link:paint.cyan,linkUrl:paint.muted,
 code:paint.cyan,codeBlock:paint.text,codeBlockBorder:paint.line,quote:paint.muted,quoteBorder:paint.line,
 hr:paint.line,listBullet:paint.violet,bold:paint.bold,italic:s=>`\x1b[3m${s}\x1b[23m`,
 strikethrough:s=>`\x1b[9m${s}\x1b[29m`,underline:s=>`\x1b[4m${s}\x1b[24m`};
const safe=(s:string)=>stripTerminalSequences(s);

export class Header implements Component {
 mode='chat';model='';busy=false;frame=0;conversation='默认对话';
 invalidate(){}
 render(width:number){
  const mode=this.mode==='task'?paint.amber(' 任务模式 '):paint.cyan(' 对话模式 ');
  const left=paint.bold(paint.text('  Agentic OS'))+paint.line('  /  ')+mode+(width>=100?paint.muted(' · '+safe(this.conversation)):'');
  const indicator=this.busy?paint.amber(['◐','◓','◑','◒'][this.frame%4]+' 处理中'):paint.green('● 就绪');
  const right=(width>=68?paint.muted(safe(this.model||'未配置模型'))+'  '+paint.line('·')+'  ':'')+indicator+'  ';
  const gap=Math.max(1,width-visibleWidth(left)-visibleWidth(right));
  return [truncateToWidth(left+' '.repeat(gap)+right,width),paint.line('─'.repeat(Math.max(0,width)))];
 }
}

export class Footer implements Component {
 pending=false;busy=false;history=0;
 invalidate(){}
 render(width:number){
  const help=this.pending?paint.amber('  输入 YES 批准，NO 拒绝；/stop 停止对话'):
   paint.muted(width>=82?'  Enter 发送   Shift+Enter 换行   Ctrl+T 切换模式   Ctrl+O 步骤   /help':width>=60?'  Enter 发送 · Shift+Enter 换行 · /help 帮助':'  Enter 发送 · /help 帮助');
  const right=width>=100?paint.muted(`历史 ${this.history}%  `):'';
  return [truncateToWidth(help+' '.repeat(Math.max(0,width-visibleWidth(help)-visibleWidth(right)))+right,width)];
 }
}

export class MessageBlock implements Component {
 private markdown:Markdown;private time:string;
 constructor(public role:'user'|'assistant'|'notice'|'error'|'approval',text:string){
  this.markdown=new Markdown(safe(text),0,0,markdownTheme);
  this.time=new Date().toLocaleTimeString('zh-CN',{hour:'2-digit',minute:'2-digit',hour12:false});
 }
 setText(text:string){this.markdown.setText(safe(text));}
 invalidate(){this.markdown.invalidate();}
 render(width:number){
  const label={user:'你',assistant:'Agentic',notice:'提示',error:'请求未完成',approval:'等待动作确认'}[this.role];
  const accent=this.role==='user'?paint.cyan:this.role==='assistant'?paint.violet:this.role==='error'?paint.red:this.role==='approval'?paint.amber:paint.muted;
  const inner=Math.max(1,Math.min(width-6,104));
  const heading=accent(paint.bold(label))+'  '+paint.muted(this.time);
  const body=this.markdown.render(inner);
  if(this.role==='notice')return ['', '  '+heading,...body.map(line=>'  '+paint.muted(line)),''];
  const content=[heading,'',...body];
  const background=this.role==='user'?paint.user:this.role==='approval'?paint.warn:(s:string)=>s;
  return ['',...content.map(line=>'  '+background('  '+line+' '.repeat(Math.max(0,inner-visibleWidth(line)))+'  ')),''];
 }
}

type Progress={id:string;name:string;state:string};
export class TaskProgress implements Component {
 entries=new Map<string,Progress>();finished=false;expanded=true;failed=false;
 private started=Date.now();private ended=0;private needsInfo=false;
 update(value:Progress){this.entries.set(value.id,value);if(['failed','timed_out','cancelled','blocked'].includes(value.state))this.failed=true;
  if(value.id==='plan'&&value.name.startsWith('需要补充信息'))this.needsInfo=true;}
 finish(){this.finished=true;this.ended=Date.now();if(!this.failed&&!this.needsInfo)this.expanded=false;}
 invalidate(){}
 render(width:number){
  const rows=[...this.entries.values()];if(!rows.length)return [];
  const completed=rows.filter(r=>r.state==='succeeded').length;
  const accent=this.failed?paint.red:this.needsInfo?paint.amber:this.finished?paint.green:paint.cyan;
  const label=this.failed?'任务未完成':this.needsInfo?'待补充信息 · 未执行':this.finished?'任务完成':'任务进度';
  const duration=this.finished?` · ${((this.ended-this.started)/1000).toFixed(1)} 秒`:'';
  const title=`${label}  ${completed}/${rows.length}${duration}`;
  if(this.finished&&!this.expanded)return ['','  '+accent('✓ '+title)+paint.muted('  Ctrl+O 展开步骤'),''];
  const available=Math.max(1,width-6);
  const visible=this.finished?rows:rows.slice(-7);
  const result=['','  '+accent(paint.bold(title))];
  if(visible.length<rows.length)result.push('  '+paint.muted(`  … 前 ${rows.length-visible.length} 个步骤已收起`));
  for(const row of visible){
   const failed=['failed','timed_out','cancelled','blocked'].includes(row.state);
   const symbol=row.state==='succeeded'?paint.green('✓'):failed?paint.red('✗'):row.state==='awaiting_approval'?paint.amber('?'):paint.cyan('›');
   const text=new Text(safe(row.name)+(row.state==='awaiting_approval'?' · 等待确认':''),0,0).render(Math.max(1,available-4));
   result.push('  '+paint.line('│')+' '+symbol+' '+(text[0]??''));
   for(const line of text.slice(1))result.push('  '+paint.line('│')+'   '+line);
  }
  result.push('  '+paint.line('└'+'─'.repeat(Math.max(0,Math.min(available,36)-1))),'');return result;
 }
}

export class Welcome implements Component {
 invalidate(){}
 render(width:number){
  return new Text(paint.bold(paint.text('和机器人交流，从这里开始。'))+'\n\n'+
   paint.cyan('对话模式')+paint.muted('  讨论问题、了解能力，不执行动作。')+'\n'+
   paint.amber('任务模式')+paint.muted('  使用 /mode task 切换，提交机器人任务。')+'\n\n'+
   paint.muted('在下方输入。/help 查看操作方式。'),2,1).render(Math.max(1,width));
 }
}
