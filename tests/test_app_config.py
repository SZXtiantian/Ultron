"""App configuration boundaries and simulated workflow; never use real hardware."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock,patch

from agentic.config import Config,initialize,private_write
from agentic.kernel.runtime import Kernel
from agentic.execution.app_config import read_manifest
from agentic.execution.apps import AppContext,Apps
from agentic.execution.runtime import connect,task
from agentic.protocol.transport import Transport
from agentic.sdk.errors import AgenticError

SOURCE=Path(__file__).resolve().parents[1]


def install_fixtures(root):
    for name in ('settings_probe','empty_probe'):
        folder=root/'apps'/name
        folder.mkdir()
        header=f'id="{name}"\ndescription="Configuration test"\nparameters=["color"]\noptional_parameters=["mode"]\n'
        (folder/'app.toml').write_text(header+(SCHEMA if name=='settings_probe' else ''))
        (folder/'main.py').write_text("async def run(sdk,color,mode=None,context=None):\n    return context.config()\n")


SCHEMA="""[config]
pitch_deg = 76.0
grasp_depth_m = 0.01
clearance_m = 0.04
minimum_points = 200
observation_ttl_s = 120.0
arm_duration_s = 3.0
gripper_duration_s = 0.8

[config_schema.pitch_deg]
type = "number"
minimum = -90
maximum = 90

[config_schema.grasp_depth_m]
type = "number"
minimum = 0
maximum = 0.04

[config_schema.clearance_m]
type = "number"
minimum = 0.01
maximum = 0.05

[config_schema.minimum_points]
type = "integer"
minimum = 50
maximum = 5000

[config_schema.observation_ttl_s]
type = "number"
minimum = 10
maximum = 120

[config_schema.arm_duration_s]
type = "number"
minimum = 1
maximum = 10

[config_schema.gripper_duration_s]
type = "number"
minimum = 0.2
maximum = 10"""


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='agentic-app-config-')
        self.root=initialize(Path(self.temp.name))
        install_fixtures(self.root)
        self.context=AppContext(self.root,'settings_probe')
        self.override=self.root/'config/apps/settings_probe.toml'
        self.override.parent.mkdir(exist_ok=True)

    def tearDown(self):self.temp.cleanup()

    def test_defaults_without_user_file_and_metadata_isolation(self):
        apps=Apps(self.root,None);view=apps.configuration('settings_probe')
        self.assertFalse(view['overrides_present'])
        self.assertEqual(view['values']['arm_duration_s'],3.)
        self.assertEqual(set(view['sources'].values()),{'app'})
        self.assertEqual(len(view['values']),7)
        self.assertFalse((self.root/'apps/settings_probe/defaults.toml').exists())
        for entry in apps.catalog():
            self.assertNotIn('config',entry);self.assertNotIn('config_schema',entry)
        catalog=apps.catalog();catalog[0]['description']='changed'
        self.assertNotEqual(apps.catalog()[0]['description'],'changed')

    def test_partial_override_has_per_field_sources_and_does_not_mutate_defaults(self):
        self.override.write_text('arm_duration_s = 4.0\n')
        view=Apps(self.root,None).configuration('settings_probe')
        self.assertEqual(view['values']['arm_duration_s'],4.)
        self.assertEqual(view['sources']['arm_duration_s'],'user')
        self.assertEqual(view['sources']['pitch_deg'],'app')
        view['values']['pitch_deg']=0
        self.assertEqual(self.context.config()['pitch_deg'],76.)
        self.assertEqual(read_manifest(self.root,'settings_probe').defaults['arm_duration_s'],3.)

    def test_bad_override_keys_types_ranges_and_nonfinite_values_are_rejected(self):
        for text in ('typo = 1\n','arm_duration_s = true\n','minimum_points = 200.0\n',
                     'arm_duration_s = 0.5\n','grasp_depth_m = 0.05\n','pitch_deg = nan\n',
                     'arm_duration_s = "4"\n','arm_duration_s = [4]\n'):
            with self.subTest(text=text):
                self.override.write_text(text)
                with self.assertRaises(AgenticError) as error:self.context.config()
                self.assertEqual(error.exception.code,'app_configuration')

    def test_bad_toml_is_a_configuration_error(self):
        self.override.write_text('arm_duration_s = [\n')
        with self.assertRaises(AgenticError) as error:self.context.config()
        self.assertEqual(error.exception.code,'app_configuration')

    def test_invalid_app_defaults_or_schema_are_manifest_errors(self):
        manifest=self.root/'apps/settings_probe/app.toml';original=manifest.read_text()
        for changed in (original.replace('arm_duration_s = 3.0','arm_duration_s = 99.0'),
                        original.replace('type = "integer"','type = "unknown"'),
                        original.replace('[config_schema.pitch_deg]','[config_schema.typo]'),
                        original.replace('minimum = -90','minumum = -90')):
            with self.subTest(changed=changed[-80:]):
                manifest.write_text(changed)
                with self.assertRaises(AgenticError) as error:Apps(self.root,None)
                self.assertEqual(error.exception.code,'app_manifest')

    def test_app_without_configuration_and_unknown_id(self):
        self.assertEqual(Apps(self.root,None).configuration('empty_probe')['values'],{})
        with self.assertRaises(AgenticError) as error:Apps(self.root,None).configuration('missing')
        self.assertEqual(error.exception.code,'unknown_app')
        with self.assertRaises(AgenticError):AppContext(self.root,'../settings_probe').config()

    def test_cli_query_does_not_start_kernel_or_import_app(self):
        self.override.write_text('arm_duration_s = 4.0\n')
        entry=self.root/'apps/settings_probe/main.py'
        entry.write_text('raise RuntimeError("App must not be imported by config query")\n')
        process=subprocess.run([sys.executable,'-m','agentic','--root',str(self.root),'app','config','settings_probe','--json'],
                               cwd=SOURCE,capture_output=True,text=True,timeout=15)
        self.assertEqual(process.returncode,0,process.stderr)
        result=json.loads(process.stdout)
        self.assertEqual(result['values']['arm_duration_s'],4.)
        self.assertEqual(result['sources']['arm_duration_s'],'user')
        self.assertFalse((self.root/'var/run/kernel.json').exists())
        self.assertEqual(list((self.root/'var/tasks').iterdir()),[])


class WorkflowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='agentic-app-workflow-')
        self.root=initialize(Path(self.temp.name))
        install_fixtures(self.root)
        self.config=Config(self.root)
        assert self.config.robot['backend']=='mock'
        self.kernel=Kernel(self.config)
        endpoint=await self.kernel.start()
        private_write(self.root/'var/run/kernel.json',json.dumps(endpoint))

    async def asyncTearDown(self):
        await self.kernel.stop()
        self.temp.cleanup()

    async def test_invalid_configuration_stops_before_app_import_or_sdk_calls(self):
        override=self.root/'config/apps/settings_probe.toml';override.parent.mkdir(exist_ok=True)
        override.write_text('arm_duration_s = true\n')
        sdk=AsyncMock()
        with patch('agentic.execution.apps.importlib.util.spec_from_file_location') as load:
            with self.assertRaises(AgenticError) as error:await Apps(self.root,sdk).run('settings_probe',color='red')
        self.assertEqual(error.exception.code,'app_configuration');load.assert_not_called()
        self.assertFalse(sdk.mock_calls)

    async def test_simulated_app_plan_uses_merged_settings_without_motion(self):
        override=self.root/'config/apps/settings_probe.toml';override.parent.mkdir(exist_ok=True)
        override.write_text('arm_duration_s = 4.0\n')
        report=await task(self.config,script='async def main(sdk, apps):\n    return await apps.run("settings_probe",color="red",mode="plan")\n')
        self.assertTrue(report['ok'],report)
        self.assertEqual(report['result']['arm_duration_s'],4.)
        motion={'robot.set_gripper','robot.set_joint_pulses','robot.execute_arm_plan','robot.offset_joint_pulses'}
        self.assertFalse(any(op['capability'] in motion for op in report['operations']))
