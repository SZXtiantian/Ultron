import {exchange} from './ipc.mjs'
import { installLlmReplay } from '@SOURCE@/packages/test-support/llm-replay/lib/index.js'
import { appendFileSync } from 'node:fs'
export const name = 'team'
export const inject = ['llm','agents','subagents']

function* answer(value) {
  const text = JSON.stringify(value)
  yield {type:'block-start',index:0,blockType:'text'}
  yield {type:'text-delta',index:0,text}
  yield {type:'block-end',index:0,block:{type:'text',text}}
  yield {type:'finish',reason:{kind:'stop'}}
}

export function apply(ctx, config) {
  const root = process.env.ULTRON_ROOT
  const seen = new Set()
  const waiting = new Map()
  const children = new Map()
  ctx.on('subagent/end', info => {
    if(info.parentSessionId===root) waiting.get(info.id)?.(info)
  })

  async function delegate(parent, job) {
    const {role,task,agent_id,activation_id,request_id,session_id} = job
    const signal = AbortSignal.timeout(6000)
    const prompt = [{type:'text',text:JSON.stringify({role,task,request_id})}]
    let output
    if (!children.has(session_id) && !job.resume) {
      children.set(session_id, job)
      const a = await ctx.subagents.startActivation({label:role,provider:'spawn',
        childId:session_id,name:agent_id,prompt,parent,signal,maxDepth:1,delivery:'caller'})
      if (a.childId!==session_id) throw Error('unexpected child')
      const result = await a.result
      if (result.stopReason!=='completed') throw Error('child failed')
      output = result.output
    } else {
      children.set(session_id,job)
      const done = new Promise(resolve => waiting.set(session_id,resolve))
      try {
        await ctx.subagents.sendMessage(parent,session_id,prompt,{signal})
        const end = await Promise.race([done,new Promise((_,reject) =>
          signal.addEventListener('abort',()=>reject(Error('deadline')),{once:true}))])
        if(end.stopReason!=='completed') throw Error('child failed')
        output = end.lastAssistantMessage
      } finally { waiting.delete(session_id) }
    }
    return {agent_id,activation_id,request_id,session_id,role,
      result:JSON.parse(output.find(b=>b.type==='text').text)}
  }

  async function* local(options) {
    const id = options.sessionId
    const tools = Object.keys(options.tools ?? {})
    appendFileSync('calls.jsonl', JSON.stringify({session:id,tools})+'\n')
    if(tools.length) throw Error('forbidden tools')
    if(process.env.ULTRON_METERED && id!==root) {
      const job=children.get(id)
      if(!job) throw Error('foreign session')
      const reply=exchange({session:id,activation:job.activation_id,messages:options.messages})
      if(reply.error) throw Error(reply.error)
      yield* answer({advice:reply.content})
      return
    }
    if(id !== root) {
      const job = children.get(id)
      if(!job) throw Error('unbound child')
      const prior = options.messages.filter(m=>m.role==='assistant').at(-1)
      yield* answer({advice:job.task,prior:prior?.content?.find(b=>b.type==='text')?.text ?? null})
      return
    }
    const user = options.messages.filter(m=>m.source?.kind==='user').at(-1)
    const request = JSON.parse(user.content[0].text)
    if(seen.has(request.id)) {
      yield* answer({notice:true})
      return
    }
    seen.add(request.id)
    if(request.jobs.length>2) throw Error('capacity')
    const results = await Promise.all(request.jobs.map(job=>delegate(ctx.agents.get(id),job)))
    appendFileSync('deliveries.jsonl',JSON.stringify({id:request.id,results})+'\n')
    yield* answer({id:request.id,results})
  }
  installLlmReplay({get:k=>ctx.get(k),llm:{registerAdapter(ids,adapter){
    adapter.stream = local
    return ctx.llm.registerAdapter(ids,adapter)
  }}},config)
}
