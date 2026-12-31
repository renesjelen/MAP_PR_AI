"""Additional isolated runner controls, NOT RUN at source freeze."""
import json
import os
import sys
import time

import pytest
from projectmap import check_runner,worklog
from projectmap.config import load_config
from test_rc5_runner_repair_01 import prepared,TASK,CHECK


def test_ordinary_byte_restore_does_not_promote_current_pass(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    target=root/'app.py'
    old=target.read_bytes()
    stamp=target.stat()
    source=worklog.snapshot(root)
    identity=worklog.input_identity(root)
    capture=check_runner.capture
    def edit_restore(argv,root,timeout):
        target.write_bytes(old+b'\n# fixture temporary edit\n')
        target.write_bytes(old)
        # Deterministic metadata difference on slow/coarse filesystems.
        os.utime(target,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+2_000_000_000))
        assert worklog.snapshot(root)==source
        assert worklog.input_identity(root)!=identity
        return capture(argv,root,timeout)
    monkeypatch.setattr(check_runner,'capture',edit_restore)
    with pytest.raises(ValueError,match='Source or review changed'):
        check_runner.run(root,TASK,CHECK)
    state=worklog.completion(root,TASK)
    assert state['statuses'][CHECK]=='NOT RUN'
    index=worklog.folder(root,TASK)/'evidence.json'
    assert json.loads(index.read_bytes())['checks'][CHECK]['reason']=='stale_after_execution'


def test_input_identity_uses_lifecycle_exclusions(tmp_path,monkeypatch):
    root=prepared(tmp_path,monkeypatch)
    cfg=load_config(root)
    generated=root/(cfg.map_files or ['docs/PROJECT-MAP.md'])[0]
    identity=worklog.input_identity(root)
    # Only metadata changes on generated map, and private output is excluded.
    if generated.is_file():
        stamp=generated.stat()
        os.utime(generated,ns=(stamp.st_atime_ns,stamp.st_mtime_ns+2_000_000_000))
    (worklog.folder(root,TASK)/'test-private.log').write_text('fixture',encoding='utf8')
    assert worklog.input_identity(root)==identity


@pytest.mark.skipif(not check_runner.posix_group_available(),reason='requires POSIX waitid WNOWAIT')
@pytest.mark.parametrize('timeout_case',[False,True])
def test_posix_group_stops_inherited_descendant(tmp_path,timeout_case):
    root=tmp_path.resolve()
    ready=root/'child-ready'
    late=root/'child-late'
    # Child writes a harmless readiness marker then would write a late marker.
    # Its lifetime is finite even if group cleanup fails.
    child=('from pathlib import Path; import time; '
           f'Path({str(ready)!r}).write_text("ready"); time.sleep(3); '
           f'Path({str(late)!r}).write_text("late")')
    parent=('import subprocess,sys,time; from pathlib import Path; '
            f'p=subprocess.Popen([sys.executable,"-c",{child!r}]); '
            f'path=Path({str(ready)!r}); deadline=time.monotonic()+1.0; '
            '\nwhile not path.exists() and time.monotonic()<deadline: time.sleep(.01)\n'
            'print("FIXTURE_PARENT",flush=True)\n'
            + ('time.sleep(10)\n' if timeout_case else ''))
    code,raw,timed_out,reason=check_runner.capture([sys.executable,'-c',parent],root,1.8 if timeout_case else 5)
    assert ready.is_file() and b'FIXTURE_PARENT' in raw
    assert timed_out is timeout_case and reason is None
    if not timeout_case:
        assert code==0
    time.sleep(3.2)
    assert not late.exists()
