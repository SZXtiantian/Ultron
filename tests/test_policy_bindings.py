"""Reject late name failures before earlier hardware effects can run."""
import unittest
from agentic.execution.policy import validate
from agentic.sdk.errors import AgenticError
class BindingsTests(unittest.TestCase):
    def test_json_literals_and_unknown_variables_are_rejected(self):
        for name in ('true','false','null','missing'):
            with self.subTest(name=name),self.assertRaises(AgenticError) as error:
                validate('async def main(sdk, apps):\n    photo = await sdk.robot.snapshot()\n    if photo.image_available == '+name+':\n        return photo\n    return None')
            self.assertEqual(error.exception.details['stage'],'static_bindings')
            self.assertEqual(error.exception.details['line'],3)
    def test_python_literals_and_result_attributes_are_valid(self):
        validate('async def main(sdk, apps):\n    photo = await sdk.robot.snapshot()\n    if photo.image_available == True:\n        return {"path":photo.image_path}\n    return None')
    def test_branch_only_assignment_is_not_definite(self):
        with self.assertRaises(AgenticError):validate('async def main(sdk, apps):\n    if True:\n        result = 1\n    return result')
    def test_both_branches_or_returning_branch_define_variable(self):
        for body in ('    if True:\n        result = 1\n    else:\n        result = 2\n    return result',
                     '    if True:\n        return None\n    else:\n        result = 2\n    return result'):
            validate('async def main(sdk, apps):\n'+body)
    def test_container_reads_and_unpacking_are_checked(self):
        validate('async def main(sdk, apps):\n    a, b = [1, 2]\n    result = {}\n    result["value"] = a\n    return result')
        for body in ('    result["value"] = 1\n    return result','    a = a + 1\n    return a'):
            with self.assertRaises(AgenticError):validate('async def main(sdk, apps):\n'+body)
