"""The isolated Office child. Unix IPC is permitted; Internet sockets are not."""

import ctypes
import errno
import resource
import subprocess
import sys
import tempfile
import time
from pathlib import Path

# How long Office may take to start before the conversion gives up on it.
START_S = 90


def restrict() -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (128 * 1024**2, 128 * 1024**2))
    resource.setrlimit(resource.RLIMIT_CPU, (200, 210))
    # Leave room for font and library mappings while bounding the document process.
    resource.setrlimit(resource.RLIMIT_AS, (3 * 1024**3, 3 * 1024**3))
    lib = ctypes.CDLL("libseccomp.so.2")
    lib.seccomp_init.argtypes = [ctypes.c_uint32]
    lib.seccomp_init.restype = ctypes.c_void_p
    lib.seccomp_syscall_resolve_name.argtypes = [ctypes.c_char_p]
    lib.seccomp_syscall_resolve_name.restype = ctypes.c_int

    class Compare(ctypes.Structure):
        _fields_ = [
            ("arg", ctypes.c_uint),
            ("op", ctypes.c_int),
            ("a", ctypes.c_uint64),
            ("b", ctypes.c_uint64),
        ]

    lib.seccomp_rule_add_array.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.POINTER(Compare),
    ]
    lib.seccomp_load.argtypes = [ctypes.c_void_p]
    lib.seccomp_release.argtypes = [ctypes.c_void_p]
    context = lib.seccomp_init(0x7FFF0000)  # default allow; forbid all non-Unix sockets
    if not context:
        raise RuntimeError("Cannot isolate document converter")
    try:
        condition = Compare(0, 1, 1, 0)  # arg 0 != AF_UNIX (SCMP_CMP_NE)
        for syscall in (b"socket", b"socketpair"):
            number = lib.seccomp_syscall_resolve_name(syscall)
            if (
                number < 0
                or lib.seccomp_rule_add_array(
                    context, 0x00050000 | errno.EPERM, number, 1, ctypes.byref(condition)
                )
                != 0
            ):
                raise RuntimeError("Cannot restrict document converter sockets")
        # io_uring opens sockets without the socket syscall the rule above sees.
        number = lib.seccomp_syscall_resolve_name(b"io_uring_setup")
        if number < 0 or lib.seccomp_rule_add_array(
            context, 0x00050000 | errno.EPERM, number, 0, None
        ):
            raise RuntimeError("Cannot restrict document converter io_uring")
        if lib.seccomp_load(context) != 0:
            raise RuntimeError("Cannot install document converter isolation")
    finally:
        lib.seccomp_release(context)


def say(message: str) -> None:
    """A line the renderer may log: this module's own words, never the document's."""
    print(f"converter: {message}", file=sys.stderr, flush=True)


def render(source: Path, destination: Path) -> None:
    try:
        restrict()
    except (OSError, RuntimeError) as error:
        # Lambda refuses the filter (as it refuses prctl): its sockets are then the
        # renderer's, whose subnet has no path out but S3 (infra: DocumentRenderer).
        say(f"sockets not filtered ({error}); the renderer's network has no internet path")
    import uno

    def prop(name, value):
        result = uno.createUnoStruct("com.sun.star.beans.PropertyValue")
        result.Name, result.Value = name, value
        return result

    with tempfile.TemporaryDirectory(prefix="office-profile-") as directory:
        profile = Path(directory)
        pipe = "document-" + profile.name
        process = subprocess.Popen(
            [
                "soffice",
                "--headless",
                "--norestore",
                "--nodefault",
                "--nofirststartwizard",
                f"-env:UserInstallation={profile.as_uri()}",
                f"--accept=pipe,name={pipe};urp;StarOffice.ComponentContext",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        document = desktop = None
        try:
            context = uno.getComponentContext()
            resolver = context.ServiceManager.createInstanceWithContext(
                "com.sun.star.bridge.UnoUrlResolver", context
            )
            # A fresh Lambda's first Office start (its font cache, its profile) took past
            # 25 s; the conversion's own limit is 240 s (convert.py).
            deadline = time.monotonic() + START_S
            remote = None
            while time.monotonic() < deadline:
                try:
                    remote = resolver.resolve(
                        f"uno:pipe,name={pipe};urp;StarOffice.ComponentContext"
                    )
                    break
                except Exception:
                    if process.poll() is not None:
                        raise RuntimeError("Office could not start") from None
                    time.sleep(0.1)
            if remote is None:
                raise TimeoutError("Office could not start")
            desktop = remote.ServiceManager.createInstanceWithContext(
                "com.sun.star.frame.Desktop", remote
            )
            document = desktop.loadComponentFromURL(
                source.as_uri(),
                "_blank",
                0,
                (
                    prop("Hidden", True),
                    prop("ReadOnly", True),
                    prop("PickListEntry", False),
                    # Official UNO constants: NEVER_EXECUTE = 0; NO_UPDATE = 0.
                    prop("MacroExecutionMode", 0),
                    prop("UpdateDocMode", 0),
                ),
            )
            if document is None:
                raise ValueError("Office document could not be opened")
            if document.supportsService("com.sun.star.sheet.SpreadsheetDocument"):
                # Keep a wide chart together instead of cutting it across horizontal
                # pages. Native cell data still preserves the original sheet structure.
                styles = document.StyleFamilies.getByName("PageStyles")
                for sheet in document.Sheets:
                    style = styles.getByName(sheet.PageStyle)
                    style.setPropertyValue("ScaleToPagesX", 1)
                    style.setPropertyValue("ScaleToPagesY", 0)
            modern = {
                ".doc": (".docx", "Office Open XML Text"),
                ".ppt": (".pptx", "Impress MS PowerPoint 2007 XML"),
                ".xls": (".xlsx", "Calc MS Excel 2007 XML"),
            }.get(source.suffix.lower())
            if modern:
                document.storeToURL(
                    destination.with_suffix(modern[0]).as_uri(),
                    (
                        prop("FilterName", modern[1]),
                        prop("Overwrite", True),
                    ),
                )
            filter_name = (
                "calc_pdf_Export"
                if document.supportsService("com.sun.star.sheet.SpreadsheetDocument")
                else "impress_pdf_Export"
                if document.supportsService("com.sun.star.presentation.PresentationDocument")
                else "writer_pdf_Export"
            )
            document.storeToURL(
                destination.as_uri(),
                (
                    prop("FilterName", filter_name),
                    prop("Overwrite", True),
                    prop("FilterData", (prop("ExportBookmarks", True),)),
                ),
            )
        finally:
            if document is not None:
                document.close(True)
            if desktop is not None:
                desktop.terminate()
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    try:
        render(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
    except Exception as error:
        # Its type alone: a message may quote the document.
        say(f"failed: {type(error).__name__}")
        raise SystemExit(1) from None
