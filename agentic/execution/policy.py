"""A small auditable Python policy subset; not arbitrary Python execution."""
import ast
from agentic.sdk.errors import AgenticError

from agentic.sdk.contracts import CONTRACTS

CALLS = {"sdk.invoke", "sdk.submit", "sdk.wait", "sdk.catalog", "apps.run", "len", "str", "int", "float"} | {c.sdk_method for c in CONTRACTS.values()}
RESULT_FIELDS={"id"}
for contract in CONTRACTS.values():
    for variant in contract.output_schema.get("oneOf",[contract.output_schema]):
        RESULT_FIELDS.update(variant.get("properties",{}))

ALLOWED = (ast.Module, ast.AsyncFunctionDef, ast.arguments, ast.arg, ast.Return, ast.Assign, ast.Expr,
           ast.If, ast.IfExp, ast.Await, ast.Call, ast.keyword, ast.Name, ast.Load, ast.Store, ast.Attribute,
           ast.Constant, ast.Dict, ast.List, ast.Tuple, ast.Subscript, ast.Compare, ast.Eq, ast.NotEq,
           ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.In, ast.NotIn, ast.Is, ast.IsNot, ast.BoolOp, ast.And, ast.Or,
           ast.UnaryOp, ast.Not, ast.USub, ast.UAdd, ast.BinOp, ast.Add, ast.Sub)
RESERVED = {"sdk", "apps", "len", "str", "int", "float", "main"}
MAX_TARGETS = 32


def local_target(node):
    if isinstance(node,ast.Name):
        return node.id not in RESERVED and not node.id.startswith('_')
    if isinstance(node,(ast.Tuple,ast.List)):
        return all(local_target(item) for item in node.elts)
    if isinstance(node,ast.Subscript):
        base=node.value
        while isinstance(base,ast.Subscript):base=base.value
        return isinstance(base,ast.Name) and local_target(base)
    return False


def dotted(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return dotted(node.value) + "." + node.attr
    return "<expression>"



def validate_bindings(function):
    """Definite assignment across branches, checked before any SDK effect."""
    def reads(expression,bound):
        for node in ast.walk(expression):
            if isinstance(node,ast.Name) and isinstance(node.ctx,ast.Load) and node.id not in bound:
                suggestion={'true':'True','false':'False','null':'None'}.get(node.id)
                message='Undefined or possibly unassigned variable: '+node.id
                if suggestion:message+='; use Python '+suggestion
                raise AgenticError('policy',message,{'line':node.lineno,'column':node.col_offset,'name':node.id,'stage':'static_bindings'})
    def block(statements,bound):
        bound=set(bound)
        for statement in statements:
            if isinstance(statement, ast.For):
                reads(statement.iter, bound)
                # The native compiler accepts only nonempty, statically known ID lists.
                bound, live = block(statement.body, bound | {statement.target.id})
                if not live:
                    return bound, False
            elif isinstance(statement,ast.Assign):
                reads(statement.value,bound)
                for target in statement.targets:
                    reads(target,bound)
                    bound.update(n.id for n in ast.walk(target) if isinstance(n,ast.Name) and isinstance(n.ctx,ast.Store))
            elif isinstance(statement,ast.If):
                reads(statement.test,bound)
                left,left_live=block(statement.body,bound);right,right_live=block(statement.orelse,bound)
                if left_live and right_live:bound=left&right
                elif left_live:bound=left
                elif right_live:bound=right
                else:return bound,False
            else:
                reads(statement,bound)
                if isinstance(statement,ast.Return):return bound,False
        return bound,True
    block(function.body,{'sdk','apps','len','str','int','float'})


def local_method(call):
    if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
        return False
    receiver = call.func.value
    if call.func.attr == 'get' and isinstance(receiver, (ast.Name, ast.Subscript)):
        return local_target(receiver)
    return call.func.attr == 'append' and isinstance(receiver, ast.Name) and local_target(receiver)

def validate(source,registered=(),*,native_dag=False):
    callable_paths=CALLS | {'sdk.'+name for name in registered if isinstance(name,str)}
    if not isinstance(source, str) or len(source.encode()) > 64 * 1024:
        raise AgenticError("policy", "Policy must be Python source no larger than 64 KiB")
    try:
        tree = ast.parse(source)
    except SyntaxError as error:
        raise AgenticError("policy", "Policy contains invalid Python syntax",{'line':error.lineno,
                           'column':error.offset,'diagnostic':error.msg,'source_line':(error.text or '')[:256]}) from None
    if len(tree.body) != 1 or not isinstance(tree.body[0], ast.AsyncFunctionDef):
        raise AgenticError("policy", "Policy must define only async def main(sdk, apps)")
    function = tree.body[0]
    args = function.args
    if (function.name != "main" or [arg.arg for arg in args.args] != ["sdk", "apps"]
            or args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults
            or args.kw_defaults or function.decorator_list or function.returns or any(a.annotation for a in args.args)):
        raise AgenticError("policy", "Invalid main signature")
    nodes = list(ast.walk(tree))
    if not any(isinstance(node, ast.Return) for node in nodes):
        raise AgenticError("policy", "Policy must explicitly return its result")
    if len(nodes) > 4096:
        raise AgenticError("policy", "Policy is too complex")
    allowed = ALLOWED + (ast.Mult, ast.For) if native_dag else ALLOWED
    for node in nodes:
        if not isinstance(node, allowed) or (isinstance(node, ast.AsyncFunctionDef) and node is not function):
            raise AgenticError("policy", f"Unsupported policy syntax: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise AgenticError("policy", "Private names are not allowed")
        if isinstance(node, ast.For):
            if (node not in function.body or node.orelse or not isinstance(node.target, ast.Name)
                    or not local_target(node.target)):
                raise AgenticError('policy', 'Use a top-level for with one local target and no else')
            items = node.iter
            if isinstance(items, ast.Name):
                # Accept a direct list binding only. Avoid aliases or mutations changing its contents.
                prior = function.body[:function.body.index(node)]
                uses = [s for s in prior if any(isinstance(n, ast.Name) and n.id == items.id
                                                for n in ast.walk(s))]
                if (not uses or not isinstance(uses[-1], ast.Assign) or len(uses[-1].targets) != 1
                        or not isinstance(uses[-1].targets[0], ast.Name)
                        or uses[-1].targets[0].id != items.id or node.target.id == items.id
                        or any(isinstance(n, ast.Name) and n.id == items.id
                               for s in node.body for n in ast.walk(s))):
                    raise AgenticError('policy', 'Use an unchanged literal list of target IDs')
                items = uses[-1].value
            if (not isinstance(items, (ast.List, ast.Tuple)) or not 1 <= len(items.elts) <= MAX_TARGETS
                    or not all(isinstance(x, ast.Constant) and isinstance(x.value, str)
                               and x.value.strip() for x in items.elts)):
                raise AgenticError('policy', f'Use 1 to {MAX_TARGETS} literal target IDs')
            if len({x.value for x in items.elts}) != len(items.elts):
                raise AgenticError('policy', 'Target IDs must be distinct')
        if isinstance(node, ast.Attribute):
            path = dotted(node)
            base=node
            while isinstance(base,ast.Attribute):base=base.value
            domain_path=any(call==path or call.startswith(path+'.') for call in callable_paths)
            result_field=(isinstance(base,ast.Name) and local_target(base) and
                          all(not part.startswith('_') for part in path.split('.')) and node.attr in RESULT_FIELDS)
            container_method=any(isinstance(n,ast.Call) and n.func is node and local_method(n) for n in nodes)
            if not domain_path and not result_field and not container_method:
                raise AgenticError('policy','Only public SDK methods and declared result fields are accessible')
        if isinstance(node, ast.Call):
            if (dotted(node.func) not in callable_paths and not local_method(node)) or any(keyword.arg is None for keyword in node.keywords):
                raise AgenticError("policy", f"Unsupported call {dotted(node.func)} on line {node.lineno}; use registered SDK calls or declared local operations")
            if dotted(node.func)=='sdk.submit' and (len(node.args)!=1 or not isinstance(node.args[0],ast.Call) or
                    dotted(node.args[0].func) not in {c.sdk_method for c in CONTRACTS.values()}):
                raise AgenticError('policy','submit requires a domain call, for example sdk.submit(sdk.robot.snapshot())')
        if isinstance(node, ast.Assign):
            if any(not local_target(target) for target in node.targets):
                raise AgenticError("policy", "Assignment must target local variables or local containers; sdk, apps, len and main are reserved")
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and abs(node.value) > 1_000_000:
            raise AgenticError("policy", "Numeric literal exceeds policy bound")
    # Typed domain calls may be deferred only as the first argument of an awaited submit.
    deferred={id(node.args[0]) for node in nodes if isinstance(node,ast.Call) and
              dotted(node.func)=='sdk.submit' and node.args and isinstance(node.args[0],ast.Call) and
              dotted(node.args[0].func) in {c.sdk_method for c in CONTRACTS.values()}}
    # Every other SDK/App call must be directly awaited.
    awaited = {id(node.value) for node in nodes if isinstance(node, ast.Await)}
    for node in nodes:
        if isinstance(node, ast.Call) and dotted(node.func) not in ("len","int","float","str") and not local_method(node) and id(node) not in awaited and id(node) not in deferred:
            raise AgenticError("policy", "SDK and App calls must be awaited")
    validate_bindings(function)
    return tree


async def execute(source, sdk, apps):
    tree = validate(source)
    namespace = {"__builtins__": {"len":len,"str":str,"int":int,"float":float}}
    exec(compile(tree, "<task-policy>", "exec"), namespace)
    return await namespace["main"](sdk, apps)
