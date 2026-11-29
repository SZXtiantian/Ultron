import type {Connection} from '../connection/index.js';
export type Message={role:'user'|'assistant'|'system';content:string};

export class Model {
  constructor(private connection:Connection){}
  async complete(messages:Message[],stream=false,options:{json_mode?:boolean;turn_id?:string;purpose?:string;request?:string}={}):Promise<string>{
    const result=await this.connection.request('model',{messages,stream,...options});
    return result.content;
  }
}
