import {installLlmReplay} from '@SOURCE@/packages/test-support/llm-replay/lib/index.js'
import {appendFileSync} from 'node:fs'
export const name='ultron-gateway'
export const inject=['llm']

import {exchange} from './ipc.mjs'
export function apply(ctx, config) {
  async function* bridge(options) {
    const session=options.sessionId
    const tools=Object.keys(options.tools??{})
    if(tools.length||session!==process.env.ULTRON_ROOT) throw Error('unbound call')
    appendFileSync('calls.jsonl',JSON.stringify({session,tools})+'\n')
    const reply=exchange({session,purpose:options.purpose,messages:options.messages})
    if(reply.error) throw Error(reply.error)
    const text=reply.content
    yield {type:'block-start',index:0,blockType:'text'}
    yield {type:'text-delta',index:0,text}
    yield {type:'block-end',index:0,block:{type:'text',text}}
    yield {type:'finish',reason:{kind:'stop'}}
  }
  installLlmReplay({get:k=>ctx.get(k),llm:{registerAdapter(ids,adapter){
    adapter.stream=bridge
    return ctx.llm.registerAdapter(ids,adapter)
  }}},config)
}
