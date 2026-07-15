#!/usr/bin/env python3
"""Build our patched Camoufox fork from a stock upstream binary.

Upstream (daijro/camoufox) merged the Firefox-150 juggler crash fix in PR #625
(``fix(juggler): emit location on uncaughtError``) but has not shipped a usable
Linux x86_64 binary containing it.

The fix is three small JS edits to the juggler, which lives as plain JavaScript
inside ``omni.ja`` (not compiled into ``libxul``). So we produce a fixed binary
by patching ``omni.ja`` on top of the complete v150 build - no Firefox rebuild.

The output ``version.json`` is labeled with a ``beta.N`` release so the stock
Camoufox pip launcher (which requires ``>= beta.19``) accepts it without any
patching of the ``camoufox``.

Usage::

    python build_camoufox_fork.py STOCK_ZIP OUT_ZIP [--release-label fix.1]

``STOCK_ZIP`` is the complete upstream Linux x86_64 build, e.g.
``camoufox-150.0.2-alpha.26-lin.x86_64.zip`` from
https://github.com/daijro/camoufox/releases/tag/v150.0.2-beta.25
"""

import argparse
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile

# --- PR #625 patches, as (file, pre-image, post-image) triples. -------------
# Paths are relative to the extracted omni.ja root. Each pre-image must appear
# exactly once; the script aborts on drift so a changed upstream can't be
# silently mis-patched.
JUGGLER = "chrome/juggler/content"
PATCHES: list[tuple[str, str, str]] = [
    (
        f"{JUGGLER}/content/Runtime.js",
        "        const errorWindow = Services.wm.getOuterWindowWithId(message.outerWindowID);\n"
        "        if (message.category === 'Web Worker' && message.logLevel === Ci.nsIConsoleMessage.error) {\n"
        "          emitEvent(this.events.onErrorFromWorker, errorWindow, message.message, '' + message.stack);\n",
        "        const errorWindow = Services.wm.getOuterWindowWithId(message.outerWindowID);\n"
        "        const errorLocation = {\n"
        "          lineNumber: message.lineNumber - 1,\n"
        "          columnNumber: message.columnNumber - 1,\n"
        "          url: message.sourceName,\n"
        "        };\n"
        "        if (message.category === 'Web Worker' && message.logLevel === Ci.nsIConsoleMessage.error) {\n"
        "          emitEvent(this.events.onErrorFromWorker, errorWindow, message.message, '' + message.stack, "
        "errorLocation);\n",
    ),
    (
        f"{JUGGLER}/content/Runtime.js",
        "          emitEvent(this.events.onRuntimeError, {\n"
        "            executionContext,\n"
        "            message: message.errorMessage,\n"
        "            stack: message.stack.toString(),\n"
        "          });",
        "          emitEvent(this.events.onRuntimeError, {\n"
        "            executionContext,\n"
        "            message: message.errorMessage,\n"
        "            stack: message.stack ? message.stack.toString() : '',\n"
        "            location: errorLocation,\n"
        "          });",
    ),
    (
        f"{JUGGLER}/content/PageAgent.js",
        "      this._runtime.events.onErrorFromWorker((domWindow, message, stack) => {",
        "      this._runtime.events.onErrorFromWorker((domWindow, message, stack, location) => {",
    ),
    (
        f"{JUGGLER}/content/PageAgent.js",
        "        this._browserPage.emit('pageUncaughtError', {\n"
        "          frameId: frame.id(),\n"
        "          message,\n"
        "          stack,\n"
        "        });",
        "        this._browserPage.emit('pageUncaughtError', {\n"
        "          frameId: frame.id(),\n"
        "          message,\n"
        "          stack,\n"
        "          location,\n"
        "        });",
    ),
    (
        f"{JUGGLER}/content/PageAgent.js",
        "  _onRuntimeError({ executionContext, message, stack }) {\n"
        "    this._browserPage.emit('pageUncaughtError', {\n"
        "      frameId: executionContext.auxData().frameId,\n"
        "      message: message.toString(),\n"
        "      stack: stack.toString(),\n"
        "    });",
        "  _onRuntimeError({ executionContext, message, stack, location }) {\n"
        "    this._browserPage.emit('pageUncaughtError', {\n"
        "      frameId: executionContext.auxData().frameId,\n"
        "      message: message.toString(),\n"
        "      stack: stack.toString(),\n"
        "      location,\n"
        "    });",
    ),
    (
        f"{JUGGLER}/protocol/Protocol.js",
        "    'uncaughtError': {\n"
        "      frameId: t.String,\n"
        "      message: t.String,\n"
        "      stack: t.String,\n"
        "    },",
        "    'uncaughtError': {\n"
        "      frameId: t.String,\n"
        "      message: t.String,\n"
        "      stack: t.String,\n"
        "      location: runtimeTypes.ScriptLocation,\n"
        "    },",
    ),
]


def apply_juggler_patches(omni_root: pathlib.Path) -> None:
    """Apply the PR #625 juggler edits to an extracted omni.ja tree.

    :param omni_root: Directory the omni.ja archive was extracted into.

    :raises SystemExit: If any pre-image is missing or not unique (upstream drift).
    """
    for rel, old, new in PATCHES:
        path = omni_root / rel
        text = path.read_text()
        if new in text and old not in text:
            print(f"  already patched: {rel}")
            continue
        if text.count(old) != 1:
            sys.exit(f"ERROR: pre-image count {text.count(old)} (expected 1) in {rel} - upstream drift?")
        path.write_text(text.replace(old, new))
        print(f"  patched: {rel}")


def node_check(omni_root: pathlib.Path) -> None:
    """Run ``node --check`` on the patched juggler files if node is available.

    :param omni_root: Directory the omni.ja archive was extracted into.
    """
    if shutil.which("node") is None:
        print("  (node not found - skipping syntax check)")
        return
    for rel in sorted({rel for rel, _, _ in PATCHES}):
        subprocess.run(["node", "--check", str(omni_root / rel)], check=True)
        print(f"  node --check OK: {rel}")


def repack_omni(omni_root: pathlib.Path, omni_ja: pathlib.Path) -> None:
    """Repackage an extracted omni.ja tree back into a Firefox-readable archive.

    :param omni_root: Directory holding the extracted (and patched) contents.
    :param omni_ja: Destination omni.ja path to overwrite.
    """
    omni_ja.unlink(missing_ok=True)
    subprocess.run(["zip", "-qr9XD", str(omni_ja), "."], cwd=omni_root, check=True)


def bump_build_id(binary_root: pathlib.Path) -> None:
    """Increment BuildID in platform.ini/application.ini to invalidate the startup cache.

    :param binary_root: Root of the extracted Camoufox binary.
    """
    for name in ("platform.ini", "application.ini"):
        p = binary_root / name
        if p.exists():
            p.write_text(re.sub(r"BuildID=(\d+)", lambda m: f"BuildID={int(m.group(1)) + 1}", p.read_text()))


def main() -> None:
    """Build the patched fork zip from a stock upstream binary zip."""
    ap = argparse.ArgumentParser(description="Build the patched Camoufox fork (juggler #625).")
    ap.add_argument("stock_zip", type=pathlib.Path, help="Complete upstream lin.x86_64 binary zip")
    ap.add_argument("out_zip", type=pathlib.Path, help="Destination fork zip")
    ap.add_argument("--release-label", default="fix.1",
                    help="version.json release string; the fork launcher pins on this exact label (default: fix.1)")
    ap.add_argument("--ff-version", default="150.0.2", help="version.json version string (default: 150.0.2)")
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        root = pathlib.Path(tmp) / "camoufox"
        root.mkdir()
        print(f"extracting stock binary: {args.stock_zip}")
        with zipfile.ZipFile(args.stock_zip) as z:
            z.extractall(root)

        omni_ja = root / "omni.ja"
        if not omni_ja.exists():
            sys.exit(f"ERROR: no omni.ja in {args.stock_zip} - is this the complete binary?")

        omni_root = pathlib.Path(tmp) / "omni"
        omni_root.mkdir()
        with zipfile.ZipFile(omni_ja) as z:
            z.extractall(omni_root)

        print("applying PR #625 juggler patches:")
        apply_juggler_patches(omni_root)
        node_check(omni_root)
        print("repackaging omni.ja")
        repack_omni(omni_root, omni_ja)
        bump_build_id(root)

        (root / "version.json").write_text(
            f'{{"version":"{args.ff_version}","release":"{args.release_label}"}}'
        )
        for path in root.rglob("*"):
            if path.is_file():
                path.chmod(0o755)

        print(f"writing fork zip: {args.out_zip}")
        args.out_zip.unlink(missing_ok=True)
        with zipfile.ZipFile(args.out_zip, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
            for path in sorted(root.rglob("*")):
                if path.is_file():
                    z.write(path, path.relative_to(root).as_posix())
        print(f"done: {args.out_zip} (label {args.ff_version}-{args.release_label})")


if __name__ == "__main__":
    main()
