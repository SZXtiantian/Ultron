import { installLlmReplay } from '@SOURCE@/packages/test-support/llm-replay/lib/index.js'
import { appendFileSync } from 'node:fs'
export const name = 'offline'
export const inject = ['llm']
export function apply(ctx, config) {
  installLlmReplay({
    get: key => ctx.get(key),
    llm: {
      registerAdapter(ids, adapter) {
        const stream = adapter.stream.bind(adapter)
        adapter.stream = options => {
          const tools = Object.keys(options.tools ?? {})
          appendFileSync('calls.jsonl', JSON.stringify({session: options.sessionId, tools}) + '\n')
          if (tools.length) throw Error('unapproved tool catalog')
          return stream(options)
        }
        return ctx.llm.registerAdapter(ids, adapter)
      }
    }
  }, config)
}
