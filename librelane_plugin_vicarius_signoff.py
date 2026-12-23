"""Check the routed power grid after the SRAM stripe extension and fill."""

from pathlib import Path

from librelane.steps import Step
from librelane.steps.openroad import OpenROADStep


@Step.factory.register()
class CheckPowerGrid(OpenROADStep):
    id = "Project.CheckPowerGrid"
    name = "Check routed Vicarius power grid"
    outputs = []

    def get_script_path(self):
        return str(Path(__file__).resolve().parent / "src" / "check_power_grid.tcl")

    def prepare_env(self, env, state):
        env = super().prepare_env(env, state)
        macro = self.config["MACROS"]["RM_IHPSG13_1P_256x32_c2_bm_bist"]
        env["VICARIUS_EXPECTED_SRAMS"] = " ".join(sorted(macro.instances))
        return env
