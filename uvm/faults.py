"""Deliberately broken drivers.

Three protocol rules are the master's job, so no bug in the block can trip them.
These drivers break them, to show the protocol checker is really watching. The
test swaps one in with a UVM factory override.
"""
from cocotb.triggers import FallingEdge

from apb import ApbDriver


class AddressMovesDriver(ApbDriver):
    """Changes PADDR between SETUP and ACCESS."""

    async def access_phase(self, item):
        self.dut.paddr.value = item.addr ^ 0x4
        await super().access_phase(item)


class DropsSelectDriver(ApbDriver):
    """Abandons every SETUP once, then starts the transfer again."""

    async def setup_phase(self, item):
        await super().setup_phase(item)
        self.idle_pins()
        await FallingEdge(self.dut.clk)
        await super().setup_phase(item)


class StrobeOnReadDriver(ApbDriver):
    """Leaves PSTRB high on reads."""

    async def setup_phase(self, item):
        if not item.write:
            item.strb = 0xF
        await super().setup_phase(item)


FAULTY_DRIVERS = {cls.__name__: cls
                  for cls in (AddressMovesDriver, DropsSelectDriver, StrobeOnReadDriver)}
