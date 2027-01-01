"""Atomic replacement of managed output without widening existing permissions."""
from __future__ import annotations

import errno
import os
import stat
from pathlib import Path


def replace(temporary: Path, destination: Path) -> None:
    try:
        previous=destination.lstat()
    except FileNotFoundError:
        if os.name=='nt':
            # A concurrent creator must not lose its file or its DACL.
            os.rename(temporary,destination)
        else:
            os.link(temporary,destination)
            temporary.unlink()
        return
    if not stat.S_ISREG(previous.st_mode) or destination.is_symlink():
        raise ValueError('Managed output destination must be a regular file.')
    if os.name=='nt':
        import ctypes
        from ctypes import wintypes
        kernel=ctypes.WinDLL('kernel32',use_last_error=True)
        api=kernel.ReplaceFileW
        api.argtypes=[wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.LPCWSTR,wintypes.DWORD,wintypes.LPVOID,wintypes.LPVOID]
        api.restype=wintypes.BOOL
        def long_path(path):
            value=str(path.absolute())
            if value.startswith('\\\\?\\'):return value
            if value.startswith('\\\\'):return '\\\\?\\UNC\\'+value[2:]
            return '\\\\?\\'+value
        # ReplaceFileW retains original ACL and metadata; do not ignore merge errors.
        if not api(long_path(destination),long_path(temporary),None,0,None,None):
            raise ctypes.WinError(ctypes.get_last_error())
        return
    current=temporary.stat()
    if (current.st_uid,current.st_gid)!=(previous.st_uid,previous.st_gid):
        os.chown(temporary,previous.st_uid,previous.st_gid)
    os.chmod(temporary,stat.S_IMODE(previous.st_mode))
    if hasattr(os,'getxattr'):
        try:acl=os.getxattr(destination,'system.posix_acl_access',follow_symlinks=False)
        except OSError as exc:
            if exc.errno not in (errno.ENODATA,errno.ENOTSUP, getattr(errno,'ENOATTR',errno.ENODATA)):
                raise
        else:os.setxattr(temporary,'system.posix_acl_access',acl,follow_symlinks=False)
    os.replace(temporary,destination)
