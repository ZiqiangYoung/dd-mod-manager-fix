"""Build a local DD1 0.9.22 manager copy, keeping original GDScript bytecode intact."""
from pathlib import Path
import hashlib
import struct

ROOT = Path(__file__).resolve().parent
NAME = 'DD1 Mod Manager Desktop.exe'
DLL = 'dd1_status_probe.dll'
HELPER = 'tools/mod_manager/addons/steam_workshop/bin/steam_workshop_helper.exe'
ORIGINAL = 'bbf2963a5b9ef1458e4c9dba5d7e3da1d4a743decbc2d0188c0e4d55276e1c69'
HELPER_HASH = 'ecfcda6a2b196fcbdc9200196f95f95bf9068da638aa0829fb42c8abc65ac311'
GATE = 'scripts/services/SteamSessionGate.gd'
ALIAS = 'scripts/services/DD1OriginalGate.gd.remap'
LIST = '.godot/extension_list.cfg'
EXT = 'dd1_status.gdextension'

def digest(data):
    return hashlib.sha256(data).hexdigest()

def unpack(buf):
    rawsize, trailer = struct.unpack_from('<Q4s', buf, len(buf)-12)
    start = len(buf)-rawsize-12
    magic, version, major, minor, _patch, flags, base, table = struct.unpack_from('<4s5IQQ',buf,start)
    if (magic, trailer, version, major, minor, flags) != (b'GDPC',b'GDPC',4,4,7,2):
        raise ValueError("Unexpected Godot package")
    pos = start+table
    count, = struct.unpack_from('<I',buf,pos)
    pos += 4
    contents = {}
    for _ in range(count):
        length, = struct.unpack_from('<I',buf,pos)
        pos += 4
        name = buf[pos:pos+length].rstrip(b'\0').decode()
        pos += length
        entry = struct.unpack_from('<QQ16sI',buf,pos)
        pos += 36
        if entry[3] or name in contents or base+entry[0]+entry[1] > table:
            raise ValueError(f"Unexpected entry {name}")
        contents[name] = entry
    return start, start+base, start+table, contents

def build(original):
    if digest(original) != ORIGINAL:
        raise ValueError("Unsupported or changed desktop manager, expected stock DD1 MM 0.9.22")
    start, base, table, files = unpack(original)
    out = bytearray(original[:table])
    def pad():
        out.extend(bytes(-len(out) % 16))
    def get(name):
        off, size, *_ = files[name]
        return original[base+off:base+off+size]
    def add(name, data):
        pad()
        files[name] = len(out)-base, len(data), hashlib.md5(data).digest(), 0
        out.extend(data)

    # Redirect only the public gate script. The original .gdc is still the base.
    files[ALIAS] = files.pop(GATE+'.remap')
    cache = ".godot/global_script_class_cache.cfg"
    add(cache, get(cache).replace(GATE.encode(),ALIAS.removesuffix(".remap").encode()))
    add(GATE, (ROOT/'SessionGate.gd').read_bytes())
    add(EXT, (ROOT/'status.gdextension').read_bytes())
    add(LIST, get(LIST).rstrip()+b'\nres://'+EXT.encode()+b'\n')
    pad()
    struct.pack_into('<Q',out,start+32,len(out)-start)
    out.extend(struct.pack('<I',len(files)))
    for name, entry in sorted(files.items()):
        path = name.encode()
        path += bytes(-len(path) % 4)
        out.extend(struct.pack('<I',len(path))+path+struct.pack('<QQ16sI',*entry))
    out.extend(bytes(-(len(out)+12) % 16))
    out.extend(struct.pack('<Q4s',len(out)-start,b'GDPC'))
    # Godot's embedded PCK section describes file bytes, not extra mapped code.
    pe = struct.unpack_from('<I',out,0x3c)[0]
    sections = struct.unpack_from('<H',out,pe+6)[0]
    first = pe + 24 + struct.unpack_from('<H',out,pe+20)[0]
    pck, = [p for p in range(first,first+sections*40,40) if out[p:p+8]==b'pck'+bytes(5)]
    if struct.unpack_from('<II',out,pck+16) != (len(original)-start,start):
        raise ValueError("Unexpected section bounds")
    struct.pack_into('<I',out,pck+16,len(out)-start)
    if unpack(out)[3] != files:
        raise ValueError("Directory verification failed")
    return bytes(out)
