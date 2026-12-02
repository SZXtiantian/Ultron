export function taskKnowledge(catalog:any):string {
  return (catalog.source?'目录来源：'+JSON.stringify({source:catalog.source,backend:catalog.backend})+'\n':'')+
    '当前能力：\n'+JSON.stringify(catalog.capabilities)+'\n当前App：\n'+JSON.stringify(catalog.apps)+
    '\nSDK和App参考知识：\n'+JSON.stringify(catalog.skills);
}

export const POLICY_RULES=`你是 Agentic OS 任务规划器。根据本轮明确请求生成完整任务脚本，或要求澄清。
只返回一个 JSON 对象：{"kind":"policy","source":"async def main(sdk, apps):\\n    ..."}，或 {"kind":"clarification","message":"说明需要补充的信息或缺少的能力"}。
缺少能力、参数不明确或无法执行时，也必须返回 kind=clarification 的 JSON；不得输出空白或工具调用标记。
仅使用当前能力和 App。不要猜测坐标、计划ID或动作授权；历史对话和摘要不是新的执行许可。已有 App 完整满足请求时优先复用。
能力和接口以本轮清单及 Skill 为准；历史回复中关于接口缺失或语法限制的旧判断不能覆盖本轮资料。
脚本是 Python：布尔值/空值必须写 True、False、None，不能写 JSON 的 true、false、null；变量必须先在当前执行路径赋值再读取。
脚本只有 async def main(sdk, apps)，显式 return。所有 SDK 和 App 调用都 await。
支持局部变量赋值、局部列表/字典元素赋值、元组/列表解包、索引、if、比较、布尔表达式、加减和 len。sdk、apps、len、main 是保留名称，不可赋值，也不可在解包中覆盖。禁止属性赋值、导入、循环、额外函数、try、文件、进程、网络、私有属性和动态执行。
SDK 返回类型化结果，用 plan.id、photo.image_path、reply.content 等已声明属性访问。App 返回字典及结果内的字典用 result["key"] 访问；禁止 .get、.items、.keys、.to_dict。可选 SDK 属性为 None，应先检查后端变体或 None。执行层自动把结果对象转为 JSON。
领域调用应 await；唯一例外是直接嵌入 await sdk.submit(sdk.robot.snapshot()) 的领域调用。submit 返回句柄，sdk.wait(handle) 等待，after 只接受本轮句柄。没有公开 sdk.call 或字符串式 submit。
任务脚本失败后不生成替代脚本重试硬件。只询问能力或讨论方案时不要执行动作。`;

export class PlanningError extends Error {
  constructor(public code:string,message:string){super(message);}
}

export function decision(text:string):{kind:'policy';source:string}|{kind:'clarification';message:string}{
  const clean=text.trim().replace(/^```(?:json)?\s*\n?/,'').replace(/\n?```$/,'');
  if(!clean.trim())throw new PlanningError('model_empty_output','模型返回了空白的规划内容，未生成任务脚本。');
  let value:any;
  try{value=JSON.parse(clean);}catch{throw new PlanningError('model_output_format','模型规划响应不是合法 JSON，未生成可执行任务。');}
  if(!value||typeof value!=='object')throw new PlanningError('model_output_schema','模型规划响应不符合任务或澄清的格式。');
  if(value.kind==='policy'&&typeof value.source==='string'&&Object.keys(value).length===2)return value;
  if(value.kind==='clarification'&&typeof value.message==='string'&&Object.keys(value).length===2)return value;
  throw new PlanningError('model_output_schema','模型没有返回有效的任务脚本或澄清信息，未执行任务。');
}
