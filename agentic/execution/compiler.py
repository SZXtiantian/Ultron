"""Validated structured IR with guarded DAG regions and executable source mapping."""
import ast
import hashlib
from agentic.execution.policy import validate,dotted


def compile_policy(source,registered=(),*,native_dag=False):
    tree=validate(source,registered,native_dag=native_dag);nodes=[];edges=[]
    def block(statements,previous=None,guards=()):
        ends=[previous] if previous else []
        for statement in statements:
            key='n'+str(len(nodes)+1)
            calls=[dotted(n.func) for n in ast.walk(statement) if isinstance(n,ast.Call)] if not isinstance(statement,(ast.If,ast.For)) else []
            nodes.append({'id':key,'line':statement.lineno,'column':statement.col_offset,'kind':type(statement).__name__,
                'calls':calls,'guards':list(guards),'state':'pending','ir':ast.dump(statement,include_attributes=False)[:8192]})
            statement._graph_id=key
            for before in ends:edges.append({'from':before,'to':key,'kind':'control'})
            if isinstance(statement,ast.For):
                # Source graph describes the body once. Native IR lowers each iteration.
                ends=block(statement.body,key,guards)
            elif isinstance(statement,ast.If):
                left=block(statement.body,key,(*guards,{'node':key,'value':True}))
                right=block(statement.orelse,key,(*guards,{'node':key,'value':False})) if statement.orelse else [key]
                ends=left+right
            elif isinstance(statement,ast.Return):ends=[];break
            else:ends=[key]
        return ends
    block(tree.body[0].body)
    if len(nodes)>512:
        from agentic.sdk.errors import AgenticError
        raise AgenticError('policy','Policy has too many executable statements')
    definitions={}
    for node in nodes:
        statement=next(n for n in ast.walk(tree) if isinstance(n,ast.stmt) and getattr(n,'_graph_id',None)==node['id'])
        expression=statement.test if isinstance(statement,ast.If) else statement.iter if isinstance(statement,ast.For) else statement
        for name in {n.id for n in ast.walk(expression) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)}:
            for producer in definitions.get(name,[]):
                edges.append({'from':producer,'to':node['id'],'kind':'data','name':name,'guarded':True})
        if isinstance(statement,ast.For):
            definitions[statement.target.id]=[node['id']]
        if isinstance(statement,ast.Assign):
            for target in statement.targets:
                for name in ast.walk(target):
                    if isinstance(name,ast.Name):definitions.setdefault(name.id,[]).append(node['id'])
    return tree,{'version':1,'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'nodes':nodes,'edges':edges,
                 'semantics':'Python await order; explicit submit/after enables parallel operations; App operations expand at runtime'}


def compile_artifact(source, capabilities=(), apps=()):
    from agentic.execution.dag import build
    tree, graph = compile_policy(source)
    return build(tree, graph, capabilities, apps)


class Tracer(ast.NodeTransformer):
    def block(self,statements):
        result=[]
        for node in statements:
            key=getattr(node,'_graph_id',None)
            if key is None:break
            enter=ast.Expr(ast.Await(ast.Call(ast.Name('__enter',ast.Load()),[ast.Constant(key)],[])))
            result.append(ast.copy_location(enter,node))
            if isinstance(node,ast.If):
                node.body=self.block(node.body);node.orelse=self.block(node.orelse)
                node.test=ast.Await(ast.Call(ast.Name('__branch',ast.Load()),[ast.Constant(key),node.test],[]))
            if isinstance(node,ast.Return):
                node.value=ast.Await(ast.Call(ast.Name('__return',ast.Load()),[ast.Constant(key),node.value or ast.Constant(None)],[]))
                result.append(node)
            else:
                result.append(node)
                result.append(ast.copy_location(ast.Expr(ast.Await(ast.Call(ast.Name('__leave',ast.Load()),[ast.Constant(key)],[]))),node))
        return result
    def visit_AsyncFunctionDef(self,node):node.body=self.block(node.body);return node


class CapabilityTracer(ast.NodeTransformer):
    """Instrument validated expressions without changing Python's short-circuit order."""
    def __init__(self,nodes):
        self.ids={tuple(n['source_location']):n['node_id'] for n in nodes}

    def visit_Await(self,node):
        call=node.value
        target=call.args[0] if isinstance(call,ast.Call) and dotted(call.func)=='sdk.submit' else call
        key=self.ids.get((target.lineno,target.col_offset))
        self.generic_visit(node)
        if key:
            node.value=ast.Call(ast.Name('__cap',ast.Load()),[ast.Constant(key),node.value],[])
        return node

    def predicate(self,node,index,value):
        key=f'expr:{node.lineno}:{node.col_offset}:{index}'
        return ast.Call(ast.Name('__predicate',ast.Load()),[ast.Constant(key),value],[])

    def visit_BoolOp(self,node):
        self.generic_visit(node)
        node.values=[self.predicate(node,i,v) if i<len(node.values)-1 else v for i,v in enumerate(node.values)]
        return node

    def visit_Compare(self,node):
        self.generic_visit(node)
        if len(node.ops)==1:
            return node
        left=node.left
        parts=[]
        for i,(op,right) in enumerate(zip(node.ops,node.comparators)):
            name=f'__cmp_{node.lineno}_{node.col_offset}_{i}'
            last=i==len(node.ops)-1
            operand=right if last else ast.NamedExpr(ast.Name(name,ast.Store()),right)
            item=ast.Compare(left,[op],[operand])
            parts.append(item if last else self.predicate(node,i,item))
            left=ast.Name(name,ast.Load())
        return ast.copy_location(ast.BoolOp(ast.And(),parts),node)


async def execute(source,sdk,apps,capability_trace=None):
    tree,graph=compile_policy(source)
    if capability_trace is not None:
        from agentic.execution.dag import build
        ir=build(tree,graph,(),()).typed_ir
        states=capability_trace.setdefault('states',{n['node_id']:'PENDING' for n in ir})
        decisions=capability_trace.setdefault('guards',{})
        tree=CapabilityTracer(ir).visit(tree)
    async def capability(key,call):
        from agentic.execution.app_contract import AppHandoff
        states[key]='RUNNING'
        try:
            result=await call
        except AppHandoff:
            states[key]='HANDOFF_REQUIRED'
            raise
        except BaseException:
            states[key]='FAILED'
            raise
        states[key]='SUCCEEDED'
        return result
    def predicate(key,value):
        decisions[key]=bool(value)
        return value
    async def enter(key):
        sdk._channel.source_node=key
        await sdk._channel._transport.request('trace',node_id=key,state='running')
    async def leave(key):await sdk._channel._transport.request('trace',node_id=key,state='succeeded')
    async def branch(key,value):
        selected=bool(value)
        if capability_trace is not None:
            decisions[key]=selected
        await sdk._channel._transport.request('trace',node_id=key,state='branch',value=selected)
        return selected
    async def returned(key,value):await leave(key);return value
    namespace={'__builtins__':{'len':len},'__enter':enter,'__leave':leave,'__return':returned,'__branch':branch,
               '__predicate':predicate,'__cap':capability}
    exec(compile(ast.fix_missing_locations(Tracer().visit(tree)),'<task-policy>','exec'),namespace)
    result=await namespace['main'](sdk,apps)
    if capability_trace is not None:
        states.update({key:'SKIPPED' for key,state in states.items() if state=='PENDING'})
    return result
