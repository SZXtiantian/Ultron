"""Linux-only, fail-closed boundary for the offline stdio worker."""
import ctypes as c
import os
import platform


def restrict(home, dependencies):
    libc = c.CDLL(None, use_errno=True)
    def check(result):
        if result < 0:
            raise OSError(c.get_errno(), 'sandbox unavailable')
        return result

    if platform.machine() != 'x86_64' or check(libc.syscall(444, 0, 0, 1)) < 6:
        raise RuntimeError('requires x86_64 Landlock ABI 6')
    sec = c.CDLL('libseccomp.so.2')
    check(libc.prctl(38, 1, 0, 0, 0))
    rights = (1 << 16) - 1
    attrs = (c.c_uint64 * 3)(rights, 0, 3)
    rules = check(libc.syscall(444, c.byref(attrs), c.sizeof(attrs), 0))
    for path, access in [(home, rights & ~1), *((p, 13) for p in dependencies),
                         ('/dev/null', 6), ('/dev/urandom', 4)]:
        fd = os.open(path, os.O_PATH)
        try:
            rule = (c.c_uint64 * 2)(access, fd)
            check(libc.syscall(445, rules, 1, c.byref(rule), 0))
        finally:
            os.close(fd)
    check(libc.syscall(446, rules, 0))
    os.close(rules)
    sec.seccomp_init.restype = c.c_void_p
    ctx = c.c_void_p(sec.seccomp_init(0x7fff0000))
    if not ctx:
        raise MemoryError()
    for name in ('socket','ptrace','process_vm_readv','process_vm_writev','setns',
                 'mount','open_by_handle_at','io_uring_setup','pidfd_getfd','bpf'):
        nr = check(sec.seccomp_syscall_resolve_name(name.encode()))
        check(sec.seccomp_rule_add(ctx, 0x50001, nr, 0))
    check(sec.seccomp_load(ctx))
    sec.seccomp_release(ctx)
