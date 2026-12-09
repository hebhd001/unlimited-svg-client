#!/usr/bin/env python3
"""修 openEuler GCC 12 头文件与 nvcc 的冲突。

问题：/usr/lib/gcc/x86_64-openEuler-linux/12/include/xmmintrin.h 在
__OPTIMIZE__ 下用内联函数调用 __builtin_ia32_prefetch，而 nvcc 的 EDG
前端不认识这个内建函数，于是任何 -O 编译都会报
    error: identifier "__builtin_ia32_prefetch" is undefined

做法：给该头文件加一个 __CUDACC__ 分支，nvcc 下 _mm_prefetch 变成空实现
（主机侧预取对 GPU 内核无意义），gcc 下行为完全不变。
可重复执行，带 .bak 备份。
"""

import re
import subprocess
import sys

HEADER = "/usr/lib/gcc/x86_64-openEuler-linux/12/include/xmmintrin.h"
MARK = "/* patched-for-nvcc */"

START = "#ifdef __OPTIMIZE__\nextern __inline void"
START_NEW = (
    MARK + "\n"
    "#if defined(__CUDACC__)\n"
    "static __inline__ void _mm_prefetch (const void *__P, enum _mm_hint __I)\n"
    "{\n"
    "  (void)__P; (void)__I;\n"
    "}\n"
    "#else\n"
    "#ifdef __OPTIMIZE__\n"
    "extern __inline void"
)

END_OLD = (
    "#define _mm_prefetch(P, I) \\\n"
    "  __builtin_ia32_prefetch ((P), ((I) & 0x4) >> 2, ((I) & 0x3), ((I) & 0x10) >> 4)\n"
    "#endif"
)
END_NEW = END_OLD + "\n#endif /* __CUDACC__ */"


def main():
    src = open(HEADER, encoding="utf-8", errors="replace").read()
    if MARK in src:
        print("已打过补丁，跳过")
        return 0

    if src.count(START) != 1:
        print(f"定位失败：'#ifdef __OPTIMIZE__\\nextern __inline void' 出现 {src.count(START)} 次")
        return 1

    dst = src.replace(START, START_NEW, 1)

    if dst.count(END_OLD) != 1:
        print(f"定位失败：结尾宏块出现 {dst.count(END_OLD)} 次")
        return 1
    dst = dst.replace(END_OLD, END_NEW, 1)

    open(HEADER + ".bak", "w", encoding="utf-8").write(src)
    open(HEADER, "w", encoding="utf-8").write(dst)
    print("补丁完成，备份:", HEADER + ".bak")
    return 0


if __name__ == "__main__":
    sys.exit(main())
