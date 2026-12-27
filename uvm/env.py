"""The environment and the test. cocotb loads this file inside the simulator."""
import json
import os
import random
from dataclasses import dataclass

import pyuvm
from cocotb import top
from cocotb.clock import Clock
from cocotb.triggers import FallingEdge, Timer
from pyuvm import ConfigDB, uvm_component, uvm_env, uvm_factory, uvm_sequencer, uvm_test

from apb import ApbDriver, ApbMonitor, RandomSeq, ReadAllSeq, WriteReadSeq, field_value
from checks import CheckLog, ProtocolChecker, Scoreboard
from faults import FAULTY_DRIVERS
from fcov import Coverage
from regmodel import RegModel


@dataclass
class Config:
    """What every component needs, handed out through the UVM ConfigDB."""

    dut: object
    model: RegModel
    log: CheckLog
    seed: int
    transfers: int
    constrained: bool

    def rng(self, purpose):
        """A separate random stream per job, all fixed by the seed."""
        return random.Random(f"{self.seed} {purpose}")

    def __post_init__(self):
        self.idle_rng = self.rng("idle bus")
        ports = {"rw": ["o"], "ro": ["i"], "w1c": ["set_i", "o"]}
        self.hw_ports = [f"{r.name}_{f.name}_{end}" for r in self.model.regs.values()
                         for f in r.fields for end in ports[f.access]]


class HardwareSide(uvm_component):
    """Plays the rest of the chip: drives ro values and pulses w1c set inputs."""

    def build_phase(self):
        self.cfg = ConfigDB().get(self, "", "cfg")
        self.rng = self.cfg.rng("hardware")

    def drive(self, first=False):
        cfg, rng = self.cfg, self.rng
        for reg in cfg.model.regs.values():
            for f in reg.fields:
                port = f"{reg.name}_{f.name}"
                if f.access == "ro" and (first or rng.random() < 0.15):
                    value = field_value(rng, f) if cfg.constrained else rng.randrange(f.top + 1)
                    getattr(cfg.dut, f"{port}_i").value = value
                if f.access == "w1c":
                    pulse = not first and rng.random() < 0.2
                    value = rng.randrange(1, f.top + 1) if pulse else 0
                    getattr(cfg.dut, f"{port}_set_i").value = value

    async def run_phase(self):
        while True:
            await FallingEdge(self.cfg.dut.clk)
            if int(self.cfg.dut.rst_n.value):
                self.drive()


class ApbEnv(uvm_env):
    def build_phase(self):
        self.sequencer = uvm_sequencer("sequencer", self)
        self.driver = ApbDriver.create("driver", self)  # create: the factory may swap it
        self.monitor = ApbMonitor("monitor", self)
        self.hardware = HardwareSide("hardware", self)
        self.protocol = ProtocolChecker("protocol", self)
        self.scoreboard = Scoreboard("scoreboard", self)
        self.coverage = Coverage("coverage", self)

    def connect_phase(self):
        self.driver.seq_item_port.connect(self.sequencer.seq_item_export)
        for listener in (self.protocol, self.scoreboard, self.coverage):
            self.monitor.ap.connect(listener.analysis_export)


@pyuvm.test()
class RandomTest(uvm_test):
    """Reset, read everything, constrained random transfers, then reset again."""

    def build_phase(self):
        env = os.environ
        self.cfg = Config(dut=top, model=RegModel(env["MAP_FILE"]), log=CheckLog(),
                          seed=int(env["SEED"]), transfers=int(env["TRANSFERS"]),
                          constrained=env["CONSTRAINED"] == "1")
        ConfigDB().set(None, "*", "cfg", self.cfg)
        if env.get("FAULTY_DRIVER"):  # used by bugs.py to show the protocol checks fire
            faulty = FAULTY_DRIVERS[env["FAULTY_DRIVER"]]
            uvm_factory().set_type_override_by_type(ApbDriver, faulty)
        self.env = ApbEnv("env", self)

    async def reset(self):
        dut = self.cfg.dut
        dut.rst_n.value = 0
        self.env.driver.idle_pins()
        self.env.hardware.drive(first=True)
        for _ in range(3):
            await FallingEdge(dut.clk)
        dut.rst_n.value = 1

    async def reset_again(self):
        """Reset with a pulse between two clock edges, then write at once.

        A reset that waits for the clock, or a register that is not ready right after
        reset, fails here. These directed transfers do not count towards coverage.
        """
        cfg = self.cfg
        self.env.coverage.closed = True
        for addr in cfg.model.regs:  # leave something for the reset to clear
            await WriteReadSeq("fill", addr).start(self.env.sequencer)
        for addr in cfg.model.regs:
            await Timer(1, unit="ns")
            cfg.dut.rst_n.value = 0
            await Timer(1, unit="ns")
            cfg.model.reset()
            cfg.dut.rst_n.value = 1
            await WriteReadSeq("after_reset", addr).start(self.env.sequencer)

    async def run_phase(self):
        self.raise_objection()
        cfg = self.cfg
        Clock(cfg.dut.clk, 10, unit="ns").start()
        await self.reset()
        await ReadAllSeq("read_all", cfg.model).start(self.env.sequencer)
        await RandomSeq("random", cfg.model, cfg.transfers - len(cfg.model.regs),
                        cfg.rng("transfers"), cfg.constrained, cfg.log).start(self.env.sequencer)
        self.random_transfers = cfg.log.finished
        if not cfg.log.aborted:
            await self.reset_again()
        for _ in range(3):  # let the outputs of the last write be checked
            await FallingEdge(cfg.dut.clk)
        self.drop_objection()

    def report_phase(self):
        cfg = self.cfg
        report = {"transfers": self.random_transfers, "checks": cfg.log.report(),
                  "coverage": self.env.coverage.report()}
        with open(os.environ["REPORT"], "w") as handle:
            json.dump(report, handle)
        assert not report["checks"], f"checks failed: {', '.join(report['checks'])}"
