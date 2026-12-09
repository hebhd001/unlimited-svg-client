# -*- coding: utf-8 -*-
"""字节码级全局名检查。

关键点：每个函数用的是它**定义时**那个模块的 __globals__，而不是当前模块的。
所以必须按 obj.__globals__ 去查，否则从别处 import 进来的函数会全被误报。
"""
import builtins, dis, importlib, os, sys
sys.path.insert(0, os.getcwd())

MODS = ['config','state','jobs','imaging','svgutil','tiling','baking',
        'xmlfix','llm','pipeline','history','frontend','server']
BUILTIN = set(dir(builtins))

def walk_codes(co):
    yield co
    for c in co.co_consts:
        if hasattr(c, 'co_code'):
            yield from walk_codes(c)

def load_globals(co):
    return {i.argval for i in dis.get_instructions(co)
            if i.opname in ('LOAD_GLOBAL', 'LOAD_NAME')}

bad = 0
for name in MODS:
    m = importlib.import_module('unlimited_svg.' + name)
    missing = {}
    seen = set()
    for obj in list(vars(m).values()):
        if not (hasattr(obj, '__code__') and hasattr(obj, '__globals__')):
            continue
        if id(obj) in seen:
            continue
        seen.add(id(obj))
        ns = set(obj.__globals__) | BUILTIN | {'__file__','__name__','__doc__'}
        for co in walk_codes(obj.__code__):
            for g in load_globals(co):
                if g not in ns:
                    missing.setdefault(g, set()).add(obj.__name__)
    if missing:
        bad += 1
        print(f"✗ {name}:")
        for g, fns in sorted(missing.items()):
            print(f"    {g:24s} ← {', '.join(sorted(fns))}")
    else:
        print(f"✓ {name}")

print(f"\n{'全部通过' if not bad else str(bad)+' 个模块有问题'}")
sys.exit(1 if bad else 0)
