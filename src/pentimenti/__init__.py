"""pentimenti: git diff, but for what your app does."""
import sys

__version__ = "0.2.1"

_KINDS = ("change", "same")


def expect(what, where=None):
    """Declare what a scenario should show when pentimenti compares two versions.

    ``expect("change")``: the scenario's behaviour must differ between the versions.
    ``expect("same")``: it must not. ``where`` narrows a change to the effects whose
    title contains this text, such as ``"POST /orders"`` or ``"INSERT invoices"``.
    Use it as a decorator on the test, or call it inside the test. Outside pentimenti it does nothing.
    """
    if what not in _KINDS:
        raise ValueError(f"expect() takes 'change' or 'same', not {what!r}")
    rec = sys.modules.get("pentimenti_recorder")
    if rec is not None and rec._current is not None:    # called while a scenario is being recorded
        rec._current["expect"] = {"what": what, "where": where}

    def mark(fn):
        fn._pentimenti_expect = {"what": what, "where": where}
        return fn

    return mark
