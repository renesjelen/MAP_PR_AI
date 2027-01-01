"""Opt-in pytest plugin, single process/current thread. Never auto-installed.

Run pytest explicitly with -p projectmap.pytest_capture and the three capture
options. It captures only predeclared pinned project files, no source bodies,
log messages, or agent transcripts. Not a replacement for full coverage.py.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import os
from pathlib import Path
import platform
import re
import sys

import pytest

from . import coverage_ledger as ledger
from .coverage_capture import SCHEMA,MAX_OBSERVATIONS
from .knowledge_tools import revision

def pytest_addoption(parser):
    group=parser.getgroup("projectmap-phase-capture")
    group.addoption("--projectmap-capture",default=None,help="New raw capture JSON path")
    group.addoption("--projectmap-pins",default=None,help="Explicit source_files SHA-256 manifest")
    group.addoption("--projectmap-run-id",default=None,help="Unique capture run ID")


class Capture:
    def __init__(self,config):
        from .config import load_config_public
        from .context import tracked_files
        from .scope import authority,_public_stamp
        self.root=Path(config.rootpath).resolve()
        cfg=load_config_public(self.root);self.public=_public_stamp(self.root)
        ledger.need(authority(self.root,cfg) is None,"phase capture requires ordinary scope")
        self.output=ledger.safe_chain(Path(config.getoption("projectmap_capture")).absolute(),missing=True)
        ledger.need(not self.output.exists() and self.output.parent.is_dir(),"new capture output required")
        self.run_id=config.getoption("projectmap_run_id")
        ledger.need(isinstance(self.run_id,str) and re.fullmatch(r"[A-Za-z0-9._:-]{1,256}",self.run_id))
        pins_file=config.getoption("projectmap_pins")
        ledger.need(pins_file is not None,"source pin manifest required")
        manifest=ledger.decode(ledger.read(Path(pins_file)))
        ledger.need(isinstance(manifest,dict) and set(manifest)=={"source_files"})
        self.pins=manifest["source_files"]
        visible=set(tracked_files(self.root,config=cfg))
        ledger.need(isinstance(self.pins,dict) and 1<=len(self.pins)<=4096
                    and all(ledger.path_name(p) in visible and p.endswith(".py") for p in self.pins))
        for path,h in self.pins.items():ledger.need(ledger.source_hash(self.root,path)==ledger.digest(h),"source pin mismatch")
        self.revision=revision(self.root) or "UNKNOWN"
        self.path_lookup={os.path.normcase(str(self.root/p)):p for p in self.pins}
        self.cache={};self.rows=set();self.reports=[];self.invalid=False
        workers=getattr(config.option,"numprocesses",None)
        ledger.need(workers in (None,0,"0") and not hasattr(config,"workerinput"),"distributed pytest capture unsupported")

    @contextmanager
    def phase(self,item,phase):
        if self.invalid or sys.gettrace() is not None:
            self.invalid=True
            yield
            return
        try:
            if ledger.node_path(item.nodeid) not in self.pins:self.invalid=True
        except ValueError:
            self.invalid=True
        def trace(frame,event,arg):
            filename=frame.f_code.co_filename
            if filename not in self.cache:
                if len(self.cache)>=16384:
                    self.invalid=True
                    return None
                self.cache[filename]=self.path_lookup.get(os.path.normcase(os.path.abspath(filename)))
            path=self.cache[filename]
            if path is None or self.invalid:return None
            if event=="line":
                self.rows.add((item.nodeid,phase,path,frame.f_lineno))
                if len(self.rows)>MAX_OBSERVATIONS:self.invalid=True
            return trace
        sys.settrace(trace)
        try:
            yield
        finally:
            if sys.gettrace() is not trace:self.invalid=True
            sys.settrace(None)

    @pytest.hookimpl(hookwrapper=True,tryfirst=True)
    def pytest_runtest_setup(self,item):
        with self.phase(item,"setup"):yield

    @pytest.hookimpl(hookwrapper=True,tryfirst=True)
    def pytest_runtest_call(self,item):
        with self.phase(item,"call"):yield

    @pytest.hookimpl(hookwrapper=True,tryfirst=True)
    def pytest_runtest_teardown(self,item):
        with self.phase(item,"teardown"):yield

    def pytest_runtest_logreport(self,report):
        if report.when not in ledger.PHASES:return
        if getattr(report,"wasxfail",None):
            status="XFAIL" if report.skipped else "XPASS" if report.passed else "FAIL"
        elif report.failed:status="FAIL" if report.when=="call" else "ERROR"
        elif report.skipped:status="SKIP"
        elif report.passed:status="PASS"
        else:status="UNKNOWN"
        if len(self.reports)>=12000:
            self.invalid=True
            return
        self.reports.append({"nodeid":report.nodeid,"phase":report.when,"outcome":status,
                            "duration_ms":max(0,round(report.duration*1000))})

    def pytest_sessionfinish(self,session,exitstatus):
        from .scope import _public_stamp
        if (_public_stamp(self.root)!=self.public or (revision(self.root) or "UNKNOWN")!=self.revision
                or any(ledger.source_hash(self.root,p)!=h for p,h in self.pins.items())):
            self.invalid=True
        if len({(r["nodeid"],r["phase"]) for r in self.reports})!=len(self.reports):
            self.invalid=True
        if not self.reports:self.invalid=True
        raw=dict(schema=SCHEMA,status="INVALID_OR_INCOMPLETE" if self.invalid else "COMPLETE",
            run_id=self.run_id,captured_at=datetime.now(timezone.utc).isoformat(),capture_revision=self.revision,
            collector={"name":"projectmap-pytest-phase-trace","pytest":pytest.__version__,
                       "python":platform.python_version(),"scope":"single_process_current_thread"},
            source_files=self.pins,reports=self.reports,
            observations=[dict(nodeid=n,phase=ph,source_path=p,line=l) for n,ph,p,l in sorted(self.rows)])
        if self.invalid:
            # Do not publish partial rows as a usable capture.
            raw["source_files"]={};raw["reports"]=[];raw["observations"]=[];raw["capture_revision"]="UNKNOWN"
        data=ledger.packed(raw)
        ledger.need(len(data)<=ledger.MAX_BYTES,"capture exceeds byte limit")
        ledger.safe_chain(self.output,missing=True)
        with self.output.open("xb") as h:h.write(data)


def pytest_configure(config):
    if config.getoption("projectmap_capture"):
        try:
            config.pluginmanager.register(Capture(config),"projectmap-phase-capture")
        except (ValueError,OSError,TypeError) as exc:
            raise pytest.UsageError("Cannot initialize explicit pinned phase capture: "+str(exc)) from None
