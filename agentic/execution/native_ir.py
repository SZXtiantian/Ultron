"""Lower validated Code-as-Policy to immutable operand references and guarded calls."""
import ast
from graphlib import TopologicalSorter

from agentic.execution.compiler import compile_policy
from agentic.execution.policy import dotted, local_method
from agentic.sdk.errors import AgenticError


def compile_graph(source, catalog, apps=()):
    available = {c['name']: c for c in catalog}
    tree, source_graph = compile_policy(source,available,native_dag=True)
    installed = {app['id']: app for app in apps}
    nodes = {}

    def emit(expr, kind, inputs, guards, order=(), **fields):
        key = 'n' + str(len(nodes) + 1)
        deps = list(dict.fromkeys([*order, *inputs, *(k for k, _ in guards)]))
        nodes[key] = dict(node_id=key, kind=kind, inputs=inputs, guard=list(guards),
                          dependencies=deps, source_location=[expr.lineno, expr.col_offset], **fields)
        if len(nodes) > 4096:
            raise AgenticError('policy', 'Execution graph exceeds instruction limit')
        return key

    returns = []
    outstanding = []

    def expr(e, env, guards, order):
        lower = lambda item: expr(item, env, guards, order)
        local = lambda kind, args, **kw: emit(e, kind, args, guards, order, **kw)
        if isinstance(e, ast.Name):
            return env[e.id]
        if isinstance(e, ast.Constant):
            return local('const', [], value=e.value)
        if isinstance(e, ast.Await):
            return lower(e.value)
        if isinstance(e, (ast.List, ast.Tuple)):
            return local('list', [lower(x) for x in e.elts])
        if isinstance(e, ast.Dict):
            return local('dict', [lower(x) for pair in zip(e.keys,e.values) for x in pair])
        if isinstance(e, (ast.Attribute, ast.Subscript)):
            base = lower(e.value)
            index = local('const', [], value=e.attr) if isinstance(e,ast.Attribute) else lower(e.slice)
            producer=nodes[base]
            if (producer.get('deferred') and nodes[index].get('value')=='id') or (producer['kind']=='call' and isinstance(e,ast.Attribute) and e.attr=='operation_id'):
                return local('operation_id',[base])
            if producer['kind']=='call' and nodes[index]['kind']=='const':
                descriptor=(producer.get('contract') or {}).get('output_schema',{})
                variants=descriptor.get('oneOf',[descriptor])
                if all(v.get('type')=='object' and not v.get('additionalProperties',False) for v in variants):
                    keys={k for v in variants for k in v.get('properties',{})}
                    field=nodes[index]['value']
                    if field not in keys:
                        raise AgenticError('binding','Invalid result field at line '+str(e.lineno),
                                           {'field':field,'capability':producer['capability_id'],'valid_fields':sorted(keys)})
            return local('get', [base,index])
        if isinstance(e, ast.UnaryOp):
            return local(type(e.op).__name__, [lower(e.operand)])
        if isinstance(e, ast.BinOp):
            return local(type(e.op).__name__, [lower(e.left),lower(e.right)])
        if isinstance(e, ast.Compare):
            left = lower(e.left)
            value = None
            for cmp, item in zip(e.ops,e.comparators):
                active = guards if value is None else [*guards,(value,True)]
                right = expr(item,env,active,order)
                part = emit(e,type(cmp).__name__,[left,right],active,order)
                value = part if value is None else local('select',[value,part,value])
                left = right
            return value
        if isinstance(e, ast.BoolOp):
            value = lower(e.values[0])
            for item in e.values[1:]:
                test = isinstance(e.op,ast.And)
                other = expr(item,env,[*guards,(value,test)],order)
                value = local('select',[value,other,value] if test else [value,value,other])
            return value
        if isinstance(e, ast.IfExp):
            test = lower(e.test)
            left = expr(e.body,env,[*guards,(test,True)],order)
            right = expr(e.orelse,env,[*guards,(test,False)],order)
            return local('select',[test,left,right])
        if not isinstance(e, ast.Call):
            raise AgenticError('policy','Unsupported expression '+type(e).__name__)
        method = dotted(e.func)
        if method in ('len','str','int','float'):
            if e.keywords or len(e.args)!=1:raise AgenticError('binding',method+' requires one argument')
            return local(method,[lower(e.args[0])])
        if local_method(e):
            if e.func.attr=='get' and not e.keywords and len(e.args) in (1,2):
                return local('lookup',[lower(e.func.value),*[lower(x) for x in e.args]])
            if e.func.attr=='append' and not e.keywords and len(e.args)==1:
                prior=lower(e.func.value)
                updated=local('append',[prior,lower(e.args[0])])
                for name in list(env):
                    if env[name]==prior:env[name]=updated
                return local('const',[],value=None)
            raise AgenticError('binding','Invalid local container method')
        if method == 'sdk.wait':
            key=local('identity',[lower(e.args[0])])
            order[:]=[key]
            return key
        submit = method == 'sdk.submit'
        call = e.args[0] if submit else e
        name = dotted(call.func).removeprefix('sdk.')
        args = list(call.args)
        if name == 'invoke':
            if not args or not isinstance(args[0],ast.Constant) or not isinstance(args[0].value,str):
                raise AgenticError('binding','sdk.invoke requires a literal registered capability')
            name=args.pop(0).value
        if name == 'apps.run':
            if not args or not isinstance(args[0], ast.Constant) or args[0].value not in installed:
                raise AgenticError('unknown_app','App requires an installed literal ID')
            name = 'app.' + args.pop(0).value
        if name == 'catalog':
            name = 'capability.search'
        if name not in available and not (name.startswith('app.') and name[4:] in installed):
            raise AgenticError('unknown_capability','Unavailable capability '+name)
        # Use the public SDK signature for positional arguments.
        names = []
        if args:
            import inspect
            from agentic.sdk.client import SDK
            sdk = SDK(None)
            domain, member = name.split('.',1)
            method=getattr(getattr(sdk,domain,None),member,None)
            if method:
                sig=inspect.signature(method)
                names=list(sig.bind_partial(*([None]*len(args))).arguments)
            else:
                parameters=available.get(name,{}).get('parameters',[])
                if len(args)>len(parameters):raise AgenticError('binding','Use named arguments for '+name)
                names=parameters[:len(args)]
        names += [k.arg for k in call.keywords]
        if len(names) != len(set(names)):
            raise AgenticError('arguments','Duplicate argument')
        schema=available.get(name,{}).get('input_schema',{})
        if 'properties' in schema and (set(names)-schema['properties'].keys() or set(schema.get('required',[]))-set(names)):
            raise AgenticError('binding','Invalid call arguments at line '+str(e.lineno),{'capability':name,'schema':schema})
        values = [lower(x) for x in args]+[lower(k.value) for k in call.keywords]
        after = []
        timeout = None
        for kw in e.keywords if submit else ():
            if kw.arg == 'after' and isinstance(kw.value,(ast.Tuple,ast.List)):
                after.extend(lower(v) for v in kw.value.elts)
            elif kw.arg == 'timeout':
                timeout = lower(kw.value)
            else:
                raise AgenticError('arguments','submit supports literal after lists and a timeout')
        key = emit(e,'call',values,guards,[*order,*after,*([timeout] if timeout else [])],
                   capability_id=name,names=names,timeout_binding=timeout,deferred=submit,
                   contract=available.get(name) or installed.get(name[4:]))
        if submit:
            outstanding.append(key)
        else:
            order[:] = [key]
        return key

    def block(statements,env,guards,order):
        def assign(target,value,statement):
            if isinstance(target,ast.Name):
                env[target.id]=value
            elif isinstance(target,(ast.List,ast.Tuple)):
                for i,item in enumerate(target.elts):
                    index=emit(statement,'const',[],guards,order,value=i)
                    assign(item,emit(statement,'get',[value,index],guards,order),statement)
            elif isinstance(target,ast.Subscript):
                base=expr(target.value,env,guards,order)
                index=expr(target.slice,env,guards,order)
                assign(target.value,emit(statement,'set',[base,index,value],guards,order),statement)

        for s in statements:
            if isinstance(s, ast.For):
                # Only the IDs are static. Each awaited SDK call resolves live inputs
                # in order, under every surviving guard from preceding iterations.
                sequence = nodes[expr(s.iter, env, guards, order)]
                for item in sequence['inputs']:
                    env[s.target.id] = item
                    live = block(s.body, env, guards, order)
                    if live is None:
                        return None
                    env, guards, order = live
            elif isinstance(s,ast.If):
                test=expr(s.test,env,guards,order)
                sides=[block(side,env.copy(),[*guards,(test,flag)],order.copy())
                       for side,flag in ((s.body,True),(s.orelse,False))]
                if not any(sides):
                    return None
                if not all(sides):
                    env,guards,order = next(side for side in sides if side)
                    continue
                le,lg,lo=sides[0]
                re,rg,ro=sides[1]
                # A nested early return can leave a narrower surviving guard on either side.
                lives=[emit(s,'const',[],g,o,value=True) for g,o in ((lg,lo),(rg,ro))]
                live=emit(s,'any',lives,guards)
                guards=[*guards,(live,True)]
                order=[live]
                env={k:emit(s,'select',[test,le[k],re[k]],guards,order) if le[k]!=re[k] else le[k]
                     for k in sorted(le.keys() & re.keys())}
            else:
                value=expr(s.value,env,guards,order) if s.value else emit(s,'const',[],guards,order,value=None)
                if isinstance(s,ast.Assign):
                    for target in s.targets:
                        assign(target,value,s)
                if isinstance(s,ast.Return):
                    returns.append(emit(s,'return',[value],guards,order))
                    return None
        return env,guards,order

    block(tree.body[0].body,{},[],[])
    tuple(TopologicalSorter({k:n['dependencies'] for k,n in nodes.items()}).static_order())
    edges=[]
    for k,node in nodes.items():
        inputs=set(node['inputs'])
        guards={g for g,_ in node['guard']}
        node['join']='JOIN_ALL'
        for prev in node['dependencies']:
            edges.append(dict(source=prev,target=k,kind='control' if prev in guards else 'data' if prev in inputs else 'order',
                              when='AFTER_SUCCESS_OR_INACTIVE'))
        if node['kind']=='call':
            c=node['contract'] or {}
            manifest=c.get('manifest',{})
            effects=manifest.get('execution',{})
            node.update(input_bindings=dict(zip(node['names'],node['inputs'])),output_bindings={'result':k},
                        resource_requirements=c.get('resource_claims',[]),
                        preconditions=effects.get('preconditions',{}).get('required',[]),
                        expected_effects=effects.get('expected_effects',{}).get('required',[]),
                        execution_contract=c.get('physical_contract') or effects or {'effect':c.get('effect','read')})
    last_motion=None
    for node in nodes.values():
        if node.get('execution_contract',{}).get('role') in ('cartesian','aperture'):
            last_motion=None if node.get('deferred') else node
        if node.get('capability_id')!='evidence.verify':continue
        bindings=node['input_bindings']
        effect=nodes.get(bindings.get('effect'),{}).get('value')
        methods=nodes.get(bindings.get('methods'),{})
        if effect!='payload_held' or methods.get('kind')!='list':continue
        if [nodes[i].get('value') for i in methods['inputs']]!=['geometry']:continue
        # Only reject an unambiguous same-path close followed by a displacement check.
        if last_motion and last_motion['guard']==node['guard'] and last_motion['execution_contract'].get('role')=='aperture':
            opening=nodes.get(last_motion['input_bindings'].get('opening'),{}).get('value')
            if opening==0:
                raise AgenticError('missing_evidence','A displacement-only check after a close requires measured inspection motion and a post-motion image',
                                   {'line':node['source_location'][0]})
    return dict(version=2, source_hash=source_graph['source_sha256'], nodes=nodes, returns=returns,
                source_graph=source_graph,edges=edges)
