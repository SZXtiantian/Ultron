"""Start a trusted local inference/geometry worker with no outbound socket access."""
import ctypes
import errno
import os
from pathlib import Path
import runpy
import sys


def restrict_network():
    if not sys.platform.startswith("linux"):
        return
    lib=ctypes.CDLL("libseccomp.so.2",use_errno=True)
    lib.seccomp_init.argtypes=[ctypes.c_uint32]
    lib.seccomp_init.restype=ctypes.c_void_p
    lib.seccomp_rule_add.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint]
    lib.seccomp_load.argtypes=[ctypes.c_void_p]
    lib.seccomp_release.argtypes=[ctypes.c_void_p]
    lib.seccomp_syscall_resolve_name.argtypes=[ctypes.c_char_p]
    class Arg(ctypes.Structure):
        _fields_=[("arg",ctypes.c_uint),("op",ctypes.c_int),("a",ctypes.c_uint64),("b",ctypes.c_uint64)]
    lib.seccomp_rule_add_array.argtypes=[ctypes.c_void_p,ctypes.c_uint32,ctypes.c_int,ctypes.c_uint,ctypes.POINTER(Arg)]
    filt=lib.seccomp_init(0x7fff0000)
    if not filt:raise OSError("Cannot initialize offline worker restrictions")
    try:
        # CUDA initialization uses local IPC and kernel device discovery. No IP
        # or packet sockets are inherited or created in the worker or its children.
        socket_nr=lib.seccomp_syscall_resolve_name(b"socket")
        for op,family in [(4,i) for i in range(16) if i!=1]+[(6,16)]:
            arg=Arg(0,op,family,0)
            if lib.seccomp_rule_add_array(filt,0x50000|errno.EPERM,socket_nr,1,ctypes.byref(arg)):
                raise OSError("Cannot restrict offline worker socket families")
        for name in (b"io_uring_setup",):
            nr=lib.seccomp_syscall_resolve_name(name)
            if nr>=0 and lib.seccomp_rule_add(filt,0x50000|errno.EPERM,nr,0):
                raise OSError("Cannot restrict offline worker")
        if lib.seccomp_load(filt):raise OSError("Cannot load offline worker restrictions")
    finally:
        lib.seccomp_release(filt)


if __name__=="__main__":
    name=sys.argv.pop(1)
    if name not in ("sam3_ladder.py","graspgenx_ladder.py","rgbd_evidence.py","terminal_camera.py"):
        raise ValueError("Unregistered offline worker")
    restrict_network()
    os.environ.update(HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1")
    sys.argv[0]=str(Path(__file__).with_name(name))
    runpy.run_path(sys.argv[0],run_name="__main__")
