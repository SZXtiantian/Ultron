"""Validated structured IR with guarded DAG regions and executable source mapping."""
import ast
import hashlib
from agentic.execution.policy import validate,dotted


def compile_policy(source):
    tree=validate(source);nodes=[];edges=[]
    def block(statements,previous=None,guards=()):
        ends=[previous] if previous else []
        for statement in statements:
            key='n'+str(len(nodes)+1)
            calls=[dotted(n.func) for n in ast.walk(statement) if isinstance(n,ast.Call)] if not isinstance(statement,ast.If) else []
            nodes.append({'id':key,'line':statement.lineno,'column':statement.col_offset,'kind':type(statement).__name__,
                'calls':calls,'guards':list(guards),'state':'pending','ir':ast.dump(statement,include_attributes=False)[:8192]})
            statement._graph_id=key
            for before in ends:edges.append({'from':before,'to':key,'kind':'control'})
            if isinstance(statement,ast.If):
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
        expression=statement.test if isinstance(statement,ast.If) else statement
        for name in {n.id for n in ast.walk(expression) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Load)}:
            for producer in definitions.get(name,[]):
                edges.append({'from':producer,'to':node['id'],'kind':'data','name':name,'guarded':True})
        if isinstance(statement,ast.Assign):
            for target in statement.targets:
                for name in ast.walk(target):
                    if isinstance(name,ast.Name):definitions.setdefault(name.id,[]).append(node['id'])
    return tree,{'version':1,'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'nodes':nodes,'edges':edges,
                 'semantics':'Python await order; explicit submit/after enables parallel operations; App operations expand at runtime'}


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


async def execute(source,sdk,apps):
    tree,graph=compile_policy(source)
    async def enter(key):
        sdk._channel.source_node=key
        await sdk._channel._transport.request('trace',node_id=key,state='running')
    async def leave(key):await sdk._channel._transport.request('trace',node_id=key,state='succeeded')
    async def branch(key,value):
        selected=bool(value)
        await sdk._channel._transport.request('trace',node_id=key,state='branch',value=selected)
        return selected
    async def returned(key,value):await leave(key);return value
    namespace={'__builtins__':{'len':len},'__enter':enter,'__leave':leave,'__return':returned,'__branch':branch}
    exec(compile(ast.fix_missing_locations(Tracer().visit(tree)),'<task-policy>','exec'),namespace)
    return await namespace['main'](sdk,apps)
