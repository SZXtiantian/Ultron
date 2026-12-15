"""Bounded native Policy expansion. No device or model is started."""
import unittest

from agentic.execution.native_ir import compile_graph
from agentic.execution.policy import MAX_TARGETS, validate
from agentic.kernel.taskgraph import TaskGraph
from agentic.sdk.errors import AgenticError


CATALOG = [{'name': name} for name in ('grasp.plan', 'evidence.verify')]


def transfer(ids):
    return f"""async def main(sdk, apps):
    done = []
    targets = {ids!r}
    for src in targets:
        plan = await sdk.grasp.plan(object_id=src, destination_object_id="dest")
        if plan["status"] != "PASS":
            return {{"done": done, "blocked": src}}
        check = await sdk.evidence.verify(effect="supported_by", object_id=src, destination_object_id="dest")
        if check["status"] != "PASS":
            return {{"done": done, "blocked": src}}
        done.append(src)
    return {{"done": done}}
"""


class MultiTargetPolicy(unittest.IsolatedAsyncioTestCase):
    async def replay(self, ids, *, blocked=None):
        graph = TaskGraph(compile_graph(transfer(ids), CATALOG))
        seen = []

        async def dispatch(key, node, params):
            call = node['capability_id'], params['object_id']
            seen.append(call)
            self.assertEqual(params['destination_object_id'], 'dest')
            return {'status': 'UNKNOWN' if call == blocked else 'PASS'}

        result = await graph.run(dispatch, lambda _: None)
        return result, seen, graph

    async def test_ten_objects_execute_in_order(self):
        ids = [f'obj{i}' for i in range(10)]
        result, seen, graph = await self.replay(ids)
        self.assertEqual(result, {'done': ids})
        self.assertEqual(seen, [(name, obj) for obj in ids for name in ('grasp.plan', 'evidence.verify')])
        self.assertEqual(len([n for n in graph.nodes.values() if n['kind'] == 'call']), 20)

    async def test_failed_plan_short_circuits_the_rest(self):
        result, seen, _ = await self.replay(['a','b','c'], blocked=('grasp.plan','b'))
        self.assertEqual(result, {'done':['a'], 'blocked':'b'})
        self.assertEqual(seen, [('grasp.plan','a'), ('evidence.verify','a'), ('grasp.plan','b')])

    async def test_unconfirmed_placement_does_not_advance(self):
        result, seen, _ = await self.replay(['a','b'], blocked=('evidence.verify','a'))
        self.assertEqual(result, {'done':[], 'blocked':'a'})
        self.assertEqual(len(seen), 2)

    def test_inline_list_only_native(self):
        source = """async def main(sdk, apps):
    for obj in ["a", "b"]:
        result = await sdk.grasp.plan(object_id=obj)
    return result
"""
        graph = compile_graph(source, CATALOG)
        self.assertEqual(len([n for n in graph['nodes'].values() if n['kind']=='call']), 2)
        with self.assertRaises(AgenticError):
            validate(source)

    def test_reject_unsafe_iteration(self):
        for body in (
            'while True:\n        return 1',
            'for x in []:\n        return x',
            'for x in ["a","a"]:\n        return x',
            'for sdk in ["a"]:\n        return sdk',
            'for x in ["a"]:\n        for y in ["b"]:\n            return y',
            'for x in ["a"]:\n        return x\n    else:\n        return 1',
            'for x in await sdk.grasp.plan():\n        return x',
            'ids = ["a"]\n    ids.append("b")\n    for x in ids:\n        return x',
            'ids = ["a"]\n    for x in ids:\n        ids.append(x)',
            'for x in ["a"]:\n        y = bad_name',
        ):
            with self.subTest(body=body), self.assertRaises(AgenticError):
                compile_graph('async def main(sdk, apps):\n    '+body+'\n    return 0', CATALOG)
        with self.assertRaises(AgenticError):
            compile_graph(transfer(list(map(str, range(MAX_TARGETS+1)))), CATALOG)

    def test_expansion_respects_native_instruction_limit(self):
        source = transfer(list(map(str, range(MAX_TARGETS))))
        source = source.replace('done.append(src)', 'x = [' + '0,' * 140 + ']')
        with self.assertRaisesRegex(AgenticError, 'instruction limit'):
            compile_graph(source, CATALOG)
