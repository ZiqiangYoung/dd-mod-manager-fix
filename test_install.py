"""Offline install, restore and version checks using a user-supplied stock binary."""
from pathlib import Path
import sys, shutil, tempfile, stat
from install import GAME, NAME, HELPER, ORIGINAL, DLL, manage, hash_file

def run(original):
    with tempfile.TemporaryDirectory() as tmp:
        folder=Path(tmp)
        state=folder/'backup'
        state.mkdir()
        exe=folder/NAME
        shutil.copy2(original,exe)
        before=stat.S_IMODE(exe.stat().st_mode)
        helper=folder/HELPER
        helper.parent.mkdir(parents=True)
        for name in [helper,helper.with_name('steam_api64.dll')]:
            shutil.copyfile(GAME/name.relative_to(folder),name)
        assert manage('status',folder,state)=='stock'
        manage('install',folder,state)
        first=hash_file(exe)
        manage('install',folder,state)
        assert first==hash_file(exe) and manage('status',folder,state)=='installed'
        manage('uninstall',folder,state)
        assert hash_file(exe)==ORIGINAL and not (folder/DLL).exists()
        assert stat.S_IMODE(exe.stat().st_mode)==before
        manage('install',folder,state)
        assert hash_file(exe)==first
        exe.write_bytes(b'new build')
        for cmd in ('install','uninstall'):
            try: manage(cmd,folder,state)
            except RuntimeError: pass
            else: raise AssertionError('Overwrote an unknown version')
            assert exe.read_bytes()==b'new build'
        print('PASS install, idempotence, restore, reinstall and foreign build checks')
if __name__=='__main__':
    run(Path(sys.argv[1]) if len(sys.argv)>1 else GAME/NAME)
