"""Loaded as Main.py by the official AlgorithmPythonWrapper, within the job sandbox."""

import json
from pathlib import Path
from AlgorithmImports import QCAlgorithm
from bridge import Session
from strategy import load
from channel_archive import claim_stream

job = json.loads(Path("job.json").read_text())
stream = claim_stream() if job["config"].get("signals") else None
if stream:
    # The private run manifest includes future frame hashes. The callback
    # receives only the current day's scalar projection.
    Path("job.json").unlink()
entry, params = load(job["project"], job["config"]["params"])
native = job["native"]
Base = entry if native else QCAlgorithm


class LabAlgorithm(Base):
    def initialize(self):
        self.lab = Session(self, job, None if native else entry, params, stream)
        if native:
            self.settings.daily_precise_end_time = True
            entry.initialize(self)
        self.lab.initialize()

    def on_data(self, data):
        if native and "on_data" in entry.__dict__:
            entry.on_data(self, data)
        if not self.is_warming_up:
            self.lab.on_data(data)

    def on_order_event(self, event):
        self.lab.order_event(event)
        if native and "on_order_event" in entry.__dict__:
            entry.on_order_event(self, event)

    def on_end_of_algorithm(self):
        if native and "on_end_of_algorithm" in entry.__dict__:
            entry.on_end_of_algorithm(self)
        self.lab.finish()
