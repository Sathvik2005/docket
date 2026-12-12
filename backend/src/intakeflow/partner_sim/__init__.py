"""Simulated downstream claims-management partner with fault injection (Prompt 10).

Mount `router` at `/sim/partner` in local/test environments only. It shares nothing with the
rest of the app except the database server (tables prefixed `sim_`).
"""

from intakeflow.partner_sim.router import router

__all__ = ["router"]
