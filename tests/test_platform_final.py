import hashlib,os,stat,subprocess,sys,shutil
from pathlib import Path
import pytest
from projectmap.grammars import cache_fingerprints
from projectmap.freshness import atomic_text
from projectmap.primary_update import _bytes
from projectmap.mcp_server import tool_schemas
from test_lsp_observations_b1 import case,run

def test_platform_grammar_fingerprints(tmp_path,monkeypatch):
    monkeypatch.setenv('PROJECTMAP_GRAMMARS',str(tmp_path))
    p=tmp_path/'libtree_sitter_javascript.so';p.write_bytes(b'linux grammar')
    q=tmp_path/'libtree_sitter_c_sharp.dylib';q.write_bytes(b'macos grammar')
    w=tmp_path/'tree_sitter_go.dll';w.write_bytes(b'windows grammar')
    h=lambda x:hashlib.sha256(x.read_bytes()).hexdigest()
    pins=cache_fingerprints(tmp_path,['javascript','csharp','go'])
    assert pins=={'csharp':[[q.name,h(q)]],'go':[[w.name,h(w)]],'javascript':[[p.name,h(p)]]}
    p.write_bytes(b'changed parser');assert cache_fingerprints(tmp_path,['javascript'])['javascript']!=pins['javascript']

@pytest.mark.skipif(os.name!='nt',reason='Encoded Windows drive URI regression')
def test_pyright_encoded_drive_and_standard_diagnostic(tmp_path):
    g,_,doc=case(tmp_path);row=doc['observations'][0]
    def encoded(uri):return uri[:8]+uri[8].lower()+'%3A'+uri[10:] if uri.startswith('file:///') and uri[9]==':' else uri
    # Preserve canonical didOpen URIs, but actual response URI spelling changes.
    row['uri']=encoded(row['uri']);row['definitions'][0]['uri']=encoded(row['definitions'][0]['uri']);row['references'][0]['uri']=encoded(row['references'][0]['uri'])
    row['diagnostics'][0]['codeDescription']={'href':'https://example.invalid/never-fetch-private-marker'}
    assert '%3A' in row['uri'];out=run(g,doc,'verify');assert out['crosscheck']['observations'][0]['status']=='MATCH'
    assert 'never-fetch-private-marker' not in str(out)
    row['definitions'][0]['uri']=row['definitions'][0]['uri'].replace('%3A','%253A');assert run(g,doc)['crosscheck']['observations'][0]['status']=='OUTSIDE_SCOPE'

def test_standard_diagnostic_metadata_is_not_echoed(tmp_path):
    g,_,doc=case(tmp_path);row=doc['observations'][0];row['diagnostics'][0]['codeDescription']={'href':'https://example.invalid/secret-annotation'}
    out=run(g,doc,'verify');assert out['crosscheck']['observations'][0]['status']=='MATCH' and 'secret-annotation' not in str(out)
    row['diagnostics'][0]['codeDescription']={'href':42}
    with pytest.raises(ValueError):run(g,doc,'verify')

def test_profile_schema_declared_and_unknown_remains_closed():
    for s in tool_schemas():
        assert 'profile' in s['inputSchema']['properties'] and s['inputSchema']['additionalProperties'] is False

@pytest.mark.skipif(os.name=='nt',reason='POSIX mode check')
@pytest.mark.parametrize('writer',[atomic_text,lambda p,t:_bytes(p,t.encode())])
def test_atomic_replace_keeps_posix_mode(tmp_path,writer):
    p=tmp_path/'file';p.write_text('old');p.chmod(0o640);writer(p,'new');assert p.read_text()=='new' and stat.S_IMODE(p.stat().st_mode)==0o640

@pytest.mark.skipif(os.name!='nt',reason='Real NTFS DACL control')
@pytest.mark.parametrize('writer',[atomic_text,lambda p,t:_bytes(p,t.encode())])
def test_atomic_replace_keeps_windows_acl(tmp_path,writer):
    p=tmp_path/'file';p.write_text('old');env=dict(os.environ,MAP_TEST_ACL_FILE=str(p))
    shell=shutil.which('pwsh') or shutil.which('powershell')
    assert shell, 'Windows ACL test requires PowerShell'
    script="$p=$env:MAP_TEST_ACL_FILE;$a=Get-Acl -LiteralPath $p;$sid=[Security.Principal.SecurityIdentifier]::new('S-1-5-21-111111111-222222222-333333333-12345');$rule=[Security.AccessControl.FileSystemAccessRule]::new($sid,[Security.AccessControl.FileSystemRights]::Read,[Security.AccessControl.AccessControlType]::Deny);$a.AddAccessRule($rule);Set-Acl -LiteralPath $p -AclObject $a;(Get-Acl -LiteralPath $p).Sddl"
    before=subprocess.run([shell,'-NoProfile','-NonInteractive','-Command',script],env=env,capture_output=True,text=True,timeout=30)
    assert before.returncode==0 and '111111111' in before.stdout,(before.stdout,before.stderr)
    writer(p,'new');after=subprocess.check_output([shell,'-NoProfile','-NonInteractive','-Command','(Get-Acl -LiteralPath $env:MAP_TEST_ACL_FILE).Sddl'],env=env,text=True,timeout=30)
    assert before.stdout.strip()==after.strip() and p.read_text()=='new'
