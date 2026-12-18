#!/usr/bin/env python3
"""Install only the verified Windows DD1 manager patch. No game or save changes."""
import argparse
import fcntl
import json
import os
import stat
import tempfile
from pathlib import Path
from pack import ROOT, NAME, DLL, ORIGINAL, HELPER, HELPER_HASH, build, digest

GAME=Path.home()/'.local/share/Steam/steamapps/common/DarkestDungeon'
STATE=Path.home()/'.local/share/dd1-status-fix'
API='46688ecd8849a86bf8b807c5de1adbb8b8dddaa48583d68b3518b72c77c15bd0'

def check(cond, msg):
    if not cond: raise RuntimeError(msg)

def hash_file(p):
    check(not p.is_symlink(),f'Refusing symlink {p}')
    return digest(p.read_bytes()) if p.is_file() else None

def write_atomic(p, data, expected=None, mode=0o600):
    # Only replace files with the expected digest, including previously absent paths.
    fd,tmp=tempfile.mkstemp(dir=p.parent,prefix='.dd1status.')
    try:
        with os.fdopen(fd,'wb') as file:
            file.write(data)
            os.fchmod(fd,mode)
            file.flush()
            os.fsync(fd)
        check(hash_file(Path(tmp))==digest(data),'Staged data failed verification')
        check(hash_file(p)==expected,f'File changed during install: {p}')
        os.replace(tmp,p)
        parent=os.open(p.parent,os.O_DIRECTORY)
        try: os.fsync(parent)
        finally: os.close(parent)
    finally:
        Path(tmp).unlink(missing_ok=True)

def require_idle(game):
    for p in Path('/proc').glob('[0-9]*'):
        try:
            if int(p.name)==os.getpid(): continue
            name=(p/'comm').read_text().strip().lower()
            if name.startswith(('dd1 mod manager','darkest.exe','steam_workshop_')):
                raise RuntimeError(f'Close DD1 and its manager before making changes ({name})')
        except (FileNotFoundError, PermissionError, ProcessLookupError): pass

def manage(action,game=GAME,state=STATE):
    exe=game/NAME
    dll=game/DLL
    original=state/('original-'+ORIGINAL+'.exe')
    record=state/'install.json'
    check(exe.is_file(),f'No manager found in {game}')
    saved=json.loads(record.read_text()) if record.exists() else {}
    cur,old_dll=hash_file(exe),hash_file(dll)
    if action=='status':
        result='stock' if cur==ORIGINAL else ('installed' if cur==saved.get('patched') and old_dll and old_dll==saved.get('dll') else 'unknown')
        print(f'{result}  {exe}\nDesktop sha256 {cur}\nProbe sha256 {old_dll}\nOriginal backup verified {hash_file(original)==ORIGINAL}')
        return result
    check(not saved or saved.get('target')==str(exe),'Saved state belongs to a different installation')
    require_idle(game)
    if action=='uninstall':
        if not saved and cur==ORIGINAL and old_dll is None:
            print('Stock installation, no action needed.')
            return
        check(saved and cur in (ORIGINAL,saved['patched']), 'Unknown manager version. Will not overwrite with an older backup.')
        check(old_dll in (None,saved['dll']),'Unknown DLL, refusing replacement')
        if cur!=ORIGINAL:
            check(hash_file(original)==ORIGINAL,'Backup missing or modified')
            write_atomic(exe,original.read_bytes(),cur,saved['mode'])
        check(hash_file(exe)==ORIGINAL,'Restore failed')
        if old_dll and hash_file(dll)==saved['dll']: dll.unlink()
        print('Restored and verified original manager. Backup retained.')
        return
    check(action=='install','Unknown action')
    check(hash_file(game/HELPER)==HELPER_HASH,'Wrong helper build')
    check(hash_file((game/HELPER).with_name('steam_api64.dll'))==API,'Wrong Steam API build')
    probe=(ROOT/'.build'/DLL).read_bytes()
    check(probe[:2]==b'MZ' and b'dd1_status_init' in probe,'Rebuild the probe using bash build.sh')
    check(cur==ORIGINAL or cur==saved.get('patched'),'Unrecognized manager build. No files changed.')
    check(old_dll is None or old_dll==digest(probe),'Unexpected existing DLL. Restore before replacing.')
    mode=stat.S_IMODE(exe.stat().st_mode)
    if not original.exists():
        check(cur==ORIGINAL,'Original backup not available')
        write_atomic(original,exe.read_bytes())
    check(hash_file(original)==ORIGINAL,'Backup verification failed')
    payload=build(original.read_bytes())
    patched=digest(payload)
    if cur==patched and old_dll==digest(probe):
        print('Already installed and verified.')
        return
    check(cur==ORIGINAL,'Revert the previous patch before upgrading.')
    values={'target':str(exe),'original':ORIGINAL,'patched':patched,'dll':digest(probe),'mode':mode}
    write_atomic(record,(json.dumps(values,indent=2)+'\n').encode(),hash_file(record))
    require_idle(game)
    try:
        if not old_dll: write_atomic(dll,probe,mode=0o755)
        write_atomic(exe,payload,cur,mode)
        check(hash_file(exe)==patched and hash_file(dll)==digest(probe),'Installed hash mismatch')
    except Exception:
        if hash_file(exe)==patched: write_atomic(exe,original.read_bytes(),patched,mode)
        if not old_dll and hash_file(exe)==ORIGINAL and hash_file(dll)==digest(probe): dll.unlink()
        raise
    print('Installed and verified. Original saved to',original)

if __name__=='__main__':
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument('action',choices=['status','install','uninstall'],nargs='?',default='status')
    args=arg.parse_args()
    if args.action=='status': manage(args.action)
    else:
        STATE.mkdir(mode=0o700,parents=True,exist_ok=True)
        with (STATE/'install.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            manage(args.action)
