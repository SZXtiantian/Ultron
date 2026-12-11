"""Capability-level analysis for the complete-policy worker."""
import ast
from dataclasses import dataclass
from agentic.execution.policy import dotted
from agentic.sdk.contracts import CONTRACTS
from agentic.sdk.errors import AgenticError


@dataclass
class CompilationArtifact:
    source_hash: str
    ast: ast.Module
    cfg: list
    typed_ir: list
    source_graph: dict
    execution_dag: dict
    source_mapping: dict

    def snapshot(self):
        return dict(source_hash=self.source_hash, cfg=self.cfg, source_graph=self.source_graph,
                    execution_dag=self.execution_dag, source_mapping=self.source_mapping)


def readiness(node, edges, states, branches):
    for guard in node['guard']:
        if guard['node'] not in branches:
            return 'PENDING'
        if branches[guard['node']] != guard['value']:
            return 'SKIPPED'
    incoming = [e for e in edges if e['to']==node['node_id']]
    active = [(states.get(e['from'],'PENDING'), e.get('when','AFTER_SUCCESS')) for e in incoming
              if states.get(e['from']) != 'SKIPPED']
    terminal = {'SUCCEEDED','FAILED','CANCELLED','INTERRUPTED'}
    def matches(state, when):
        if when == 'AFTER_TERMINAL':
            return state in terminal
        if when == 'ON_ERROR':
            return state in {'FAILED','INTERRUPTED'}
        return state == 'SUCCEEDED'
    decisions = [matches(s,w) for s,w in active]
    satisfied = any(decisions) if node.get('join')=='JOIN_ANY' and incoming else all(decisions)
    return 'READY' if satisfied else 'PENDING'


def build(tree, graph, capabilities, apps):
    catalog = {c['name']:c for c in capabilities}
    manifests = {a['id']:a for a in apps}
    nodes, edges, mapping = [], [], {}
    source_nodes = {n['id']:n for n in graph['nodes']}

    def edge(start, end, kind):
        item = dict(to=end,kind=kind,when='AFTER_SUCCESS',**{'from':start})
        if item not in edges:
            edges.append(item)

    deferred={id(n.args[0]) for n in ast.walk(tree) if isinstance(n,ast.Call) and dotted(n.func)=='sdk.submit'}

    def block(statements, frontier, definitions, predicates,continuation=()):
        for statement in statements:
            sid = getattr(statement,'_graph_id',None)
            if not sid:
                break
            guards = [*source_nodes[sid]['guards'],*continuation]
            expression = statement.test if isinstance(statement,ast.If) else statement.value
            def visit(expr, expression_guards=()):
                nonlocal frontier
                deps = set(definitions.get(expr.id,())) if isinstance(expr,ast.Name) else set()
                if isinstance(expr, (ast.BoolOp,ast.Compare)):
                    parts=expr.values if isinstance(expr,ast.BoolOp) else [expr.left,*expr.comparators]
                    exits=set()
                    for index,part in enumerate(parts):
                        # In a chained comparison the first comparator always runs.
                        guarded=index if isinstance(expr,ast.BoolOp) else max(0,index-1)
                        prefix=f'expr:{expr.lineno}:{expr.col_offset}:'
                        extra=tuple(dict(node=prefix+str(i),value=not isinstance(getattr(expr,'op',None),ast.Or))
                                    for i in range(guarded))
                        deps.update(visit(part,expression_guards+extra))
                        if isinstance(expr,ast.BoolOp) or index>=1:
                            exits.update(frontier)
                    frontier |= exits
                else:
                    parts=(p for pair in zip(expr.keys,expr.values) for p in pair) if isinstance(expr,ast.Dict) else ast.iter_child_nodes(expr)
                    for part in parts:
                        deps.update(visit(part,expression_guards))
                if not isinstance(expr,ast.Call):
                    return deps
                method = dotted(expr.func)
                if method in ('len','sdk.submit'):
                    return deps
                is_app = method=='apps.run'
                if is_app:
                    literal = expr.args[0] if expr.args else None
                    name = literal.value if isinstance(literal,ast.Constant) and isinstance(literal.value,str) else '*'
                    meta = manifests.get(name,{})
                    contract = meta.get('execution',{})
                    parameters = {'type':'object','properties':{k:{} for k in meta.get('parameters',[])+meta.get('optional_parameters',[])},
                                  'required':meta.get('parameters',[])}
                else:
                    name = method.removeprefix('sdk.')
                    descriptor = CONTRACTS.get(name)
                    meta = {**(descriptor.describe() if descriptor else {}),**catalog.get(name,{})}
                    contract, parameters = {},meta.get('input_schema',{})
                key = 'c'+str(len(nodes)+1)
                node = dict(node_id=key,capability_id='app.'+name if is_app else name,input_schema=parameters,
                            output_schema=meta.get('output_schema',{}),source_node=sid,
                            dispatch='submit' if id(expr) in deferred else 'await',
                            source_location=[expr.lineno,expr.col_offset],guard=[*guards,*expression_guards],join='JOIN_ALL',
                            queue=meta.get('queue','unknown'),resource_scopes=meta.get('resource_scopes',meta.get('resources',['unknown'])),
                            preconditions=contract.get('preconditions',{}).get('required',[]),
                            expected_effects=contract.get('expected_effects',{}).get('required',[]),
                            retry_policy=contract.get('budget',{'max_local_retries':0}),execution_mode=contract.get('mode','atomic'))
                nodes.append(node)
                mapping[key]=sid
                for group,kind in ((frontier,'order'),(deps,'data'),(predicates,'control')):
                    for prev in sorted(group):
                        edge(prev,key,kind)
                frontier={key}
                return {key}
            producers=visit(expression)
            if isinstance(statement,ast.Assign):
                for target in statement.targets:
                    if isinstance(target,ast.Subscript):
                        producers |= visit(target)
                    for name in ast.walk(target):
                        if isinstance(name,ast.Name) and (not isinstance(target,ast.Subscript) or name is target.value):
                            if isinstance(target,ast.Subscript):
                                definitions[name.id]=definitions.get(name.id,set())|producers
                            else:
                                definitions[name.id]=producers
            elif isinstance(statement,ast.If):
                paths = [block(side,frontier.copy(),definitions.copy(),predicates|producers,continuation)
                         for side in (statement.body,statement.orelse)]
                if (paths[0] is None)!=(paths[1] is None):
                    continuation=(*continuation,{'node':sid,'value':paths[0] is not None})
                paths = [path for path in paths if path is not None]
                if not paths:
                    return None
                frontier = set.union(*(p[0] for p in paths))
                definitions = {name:set.union(*(p[1].get(name,set()) for p in paths))
                               for name in set.union(*(set(p[1]) for p in paths))}
            elif isinstance(statement,ast.Return):
                return None
        return frontier,definitions

    block(tree.body[0].body,set(),{},set())
    cfg = [e for e in graph['edges'] if e['kind']=='control']
    return CompilationArtifact(graph['source_sha256'],tree,cfg,nodes,graph,dict(version=1,nodes=nodes,edges=edges),mapping)
