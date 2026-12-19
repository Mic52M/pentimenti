"""Loaded by Python at startup when pentimenti puts this folder on PYTHONPATH."""
import os, sys

_here = os.path.dirname(os.path.abspath(__file__))
if os.environ.get("PENTIMENTI_OUT"):
    try:
        import pentimenti_recorder

        pentimenti_recorder.install()
    except Exception as e:
        sys.stderr.write(f"pentimenti: recorder disabled: {e!r}\n")

# Run the environment's own sitecustomize, which this file shadows.
for _p in sys.path:
    _f = os.path.join(_p or ".", "sitecustomize.py")
    if os.path.abspath(_p or ".") != _here and os.path.isfile(_f):
        exec(compile(open(_f).read(), _f, "exec"), {"__name__": "sitecustomize", "__file__": _f})
        break
