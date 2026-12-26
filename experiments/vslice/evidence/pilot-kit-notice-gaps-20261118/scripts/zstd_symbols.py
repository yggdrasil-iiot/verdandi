"""Look inside the native libraries of zstd-jni for the Zstandard library (ledger I-34, gaps of PR #96).

Usage: python zstd_symbols.py <zstd-jni-1.5.0-2.jar>
For win/amd64/libzstd-jni-1.5.0-2.dll (the library the Windows kit loads) it reads the PE export and import tables:
the names it exports and the DLLs it imports from, and its COFF symbol table: the ZSTD_* functions defined in its
own sections. For every native library in the jar it also counts byte strings (Zstandard function names, the version
string, 'Copyright'). Reads only.
"""
import hashlib, re, struct, sys, zipfile


def pe_tables(b):
    pe = struct.unpack_from('<I', b, 0x3C)[0]
    assert b[pe:pe + 4] == b'PE\0\0'
    nsec = struct.unpack_from('<H', b, pe + 6)[0]
    optsz = struct.unpack_from('<H', b, pe + 20)[0]
    opt = pe + 24
    magic = struct.unpack_from('<H', b, opt)[0]
    dd = opt + (112 if magic == 0x20B else 96)
    exp_rva = struct.unpack_from('<I', b, dd)[0]
    imp_rva = struct.unpack_from('<I', b, dd + 8)[0]
    secs = []
    for i in range(nsec):
        s = opt + optsz + 40 * i
        vsize, va, rawsz, raw = struct.unpack_from('<IIII', b, s + 8)
        secs.append((va, max(vsize, rawsz), raw))

    def off(rva):
        for va, sz, raw in secs:
            if va <= rva < va + sz:
                return rva - va + raw
        raise ValueError(hex(rva))

    def cstr(rva):
        o = off(rva)
        return b[o:b.index(b'\0', o)].decode('ascii')

    e = off(exp_rva)
    dllname = cstr(struct.unpack_from('<I', b, e + 12)[0])
    nnames, names_rva = struct.unpack_from('<I', b, e + 24)[0], struct.unpack_from('<I', b, e + 32)[0]
    exports = [cstr(struct.unpack_from('<I', b, off(names_rva) + 4 * i)[0]) for i in range(nnames)]
    imports = []
    o = off(imp_rva)
    while True:
        name_rva = struct.unpack_from('<I', b, o + 12)[0]
        if name_rva == 0:
            break
        imports.append(cstr(name_rva))
        o += 20
    return dllname, exports, imports


def coff_functions(b):  # (name, section) of each function symbol defined in the file (section number > 0)
    pe = struct.unpack_from('<I', b, 0x3C)[0]
    ptr, nsym = struct.unpack_from('<II', b, pe + 12)
    nsec, optsz = struct.unpack_from('<H', b, pe + 6)[0], struct.unpack_from('<H', b, pe + 20)[0]
    secn = [b[pe + 24 + optsz + 40 * i:pe + 32 + optsz + 40 * i].rstrip(b'\0').decode() for i in range(nsec)]
    st, out, i = ptr + 18 * nsym, [], 0
    while i < nsym:
        o = ptr + 18 * i
        nm = b[o:o + 8]
        if nm[:4] == b'\0\0\0\0':
            so = st + struct.unpack_from('<I', nm, 4)[0]
            s = b[so:b.index(b'\0', so)].decode('latin-1')
        else:
            s = nm.rstrip(b'\0').decode('latin-1')
        _, sec, typ, _, aux = struct.unpack_from('<IhHBB', b, o + 8)
        if sec > 0 and typ == 0x20:
            out.append((s, secn[sec - 1]))
        i += 1 + aux
    return nsym, out


z = zipfile.ZipFile(sys.argv[1])
n = 'win/amd64/libzstd-jni-1.5.0-2.dll'
b = z.read(n)
print(n, len(b), 'bytes, sha256', hashlib.sha256(b).hexdigest())
dllname, exports, imports = pe_tables(b)
zx = sorted(x for x in exports if x.startswith('ZSTD_'))
print(f'PE export table: name {dllname}, {len(exports)} exported names, {len(zx)} start with ZSTD_, '
      f'{sum(x.startswith("Java_") for x in exports)} start with Java_')
print('PE import table (DLLs it loads functions from):', ', '.join(imports))
nsym, funcs = coff_functions(b)
zf = [f for f in funcs if f[0].startswith('ZSTD_')]
print(f'COFF symbol table: {nsym} records, {len(funcs)} defined function records, {len(zf)} named ZSTD_* '
      f'({len({n for n, _ in zf})} distinct names), in sections '
      f'{sorted({s for _, s in zf})} (e.g. {", ".join(n for n, _ in zf if n in ("ZSTD_compress", "ZSTD_decompress", "ZSTD_versionNumber"))})')
print()
print('byte strings per native library (ZSTD_compress prefix / ZSTD_versionNumber / "1.5.0" / Copyright):')
for x in sorted(x for x in z.namelist() if x.endswith(('.dll', '.so', '.dylib'))):
    d = z.read(x)
    c = [len(re.findall(p, d)) for p in (rb'ZSTD_compress', rb'ZSTD_versionNumber', rb'1\.5\.0', rb'Copyright')]
    print(f'  {x}: {c[0]} / {c[1]} / {c[2]} / {c[3]}')
