import type {Connection} from '../connection/index.js';
export type Message={role:'user'|'assistant'|'system';content:string};

export class Model {
  contextTokens=64000;outputTokens=8192;
  constructor(private connection:Connection){}
  async complete(messages:Message[],stream=false,options:{json_mode?:boolean;turn_id?:string;purpose?:string;request?:string}={}):Promise<string>{
    // Conservative UTF-8 estimate; provider tokenizer/window remains authoritative.
    const estimate=(items:Message[])=>items.reduce((n,m)=>n+Math.ceil(Buffer.byteLength(m.content,'utf8')/2)+16,0);
    messages=messages.map(m=>({...m}));
    while(messages.length>64)messages.splice(1,1);
    while(estimate(messages)>this.contextTokens-this.outputTokens&&messages.length>2)messages.splice(1,1);
    if(estimate(messages)>this.contextTokens-this.outputTokens)throw new Error('接口知识与本轮输入超过上下文预算，请增大配置或缩短请求。');
    const result=await this.connection.request('model',{messages,stream,...options});
    return result.content;
  }
}
