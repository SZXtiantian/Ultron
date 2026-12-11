"""Composition root: selects adapters and binds domain services once."""
from agentic.kernel.catalog import Catalog
from agentic.kernel.services.robot import RobotService
from agentic.kernel.services.llm import LLMService
from agentic.kernel.services.system import SystemService

class Components:
    def __init__(self,config):
        from agentic.adapters.llm.completions import Completions
        from agentic.kernel.bindings import check_profiles
        check_profiles()
        self.catalog=Catalog()
        self.llm=LLMService(Completions(config));self.system=SystemService()
        self.llm.register(self.catalog);self.system.register(self.catalog)
        from agentic.kernel.services.memory import MemoryService
        self.memory=MemoryService(config.root);self.memory.register(self.catalog)
        if config.robot.get('backend','mock')=='mock':
            from agentic.adapters.robot_mock import MockRobot
            self.robot=MockRobot(config);self.robot_service=RobotService(self.robot,simulated=True)
        elif config.robot['backend'] == 'ladder':
            from agentic.adapters.robot_ladder import LadderRobot
            self.robot = LadderRobot(config)
            self.robot_service = self.robot
        else:
            from agentic.adapters.ros.environment import RosBackend
            from agentic.adapters.ros.camera import Camera
            from agentic.adapters.ros.robot import RobotBackend
            self.robot=RosBackend(config)
            control=RobotBackend(self.robot) if config.ros.get('robot',{}).get('enabled',False) else None
            self.robot_service=RobotService(control,camera=Camera(self.robot),discovery=self.robot)
        self.robot_service.register(self.catalog)
