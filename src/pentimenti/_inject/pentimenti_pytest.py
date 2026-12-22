"""pytest side of the recorder: one scenario per test, fixtures included."""
import pentimenti_recorder as rec
import pytest

_failed = {}
if rec.time_machine is None:
    rec.start_clock()


def pytest_configure(config):
    # A new test file that imports new code does not import on the old version: run the rest anyway.
    config.option.continue_on_collection_errors = True
    config.addinivalue_line("markers", "pentimenti(what, where=None): what pentimenti should see, 'change' or 'same'")


@pytest.hookimpl(hookwrapper=True)
def pytest_fixture_setup(fixturedef, request):
    shared = getattr(fixturedef, "scope", "function") != "function"
    if shared:
        rec.shared(True)
    try:
        yield
    finally:
        if shared:
            rec.shared(False)


@pytest.hookimpl(trylast=True)
def pytest_collection_modifyitems(config, items):
    skip = rec.skipped()
    if skip:
        drop = [i for i in items if i.nodeid in skip]
        if drop:
            config.hook.pytest_deselected(items=drop)
            items[:] = [i for i in items if i.nodeid not in skip]
    rec.set_order([i.nodeid for i in items])


@pytest.hookimpl(optionalhook=True, tryfirst=True)
def pytest_xdist_make_scheduler(config, log):
    """The same tests on the same worker, in the same order, in every run. pytest-xdist hands tests to
    whichever worker is free, so what a test finds left by the ones before it would change from run to run."""
    if config.getvalue("dist") not in ("load", "loadfile", "loadscope", "worksteal"):
        return None
    from xdist.scheduler import EachScheduling

    class Fixed(EachScheduling):
        def schedule(self):
            assert self.collection_is_completed
            fresh = [n for n in self.node2pending if n not in self._started and not self.node2pending[n]]
            if fresh:
                fresh.sort(key=lambda n: int("".join(c for c in n.gateway.id if c.isdigit()) or 0))
                collection = self.node2collection[fresh[0]]
                files = {}
                for i, nodeid in enumerate(collection):
                    files.setdefault(nodeid.split("::", 1)[0], []).append(i)
                load = {n: [] for n in fresh}
                for indices in files.values():          # each file, whole, to the least loaded worker
                    target = min(fresh, key=lambda n: (len(load[n]), fresh.index(n)))
                    load[target].extend(indices)
                for n in fresh:
                    self.node2pending[n][:] = sorted(load[n])
                    if load[n]:
                        n.send_runtest_some(sorted(load[n]))
                    n.shutdown()
                    self._started.append(n)
            for n, pending in self.node2pending.items():        # a worker that replaces one that died
                if n not in self._started and pending:
                    n.send_runtest_some(pending)
                    n.shutdown()
                    self._started.append(n)

    return Fixed(config, log)


def _expect(item):
    m = item.get_closest_marker("pentimenti")
    if m is not None and m.args:
        return {"what": m.args[0], "where": m.kwargs.get("where") or (m.args[1] if len(m.args) > 1 else None)}
    return getattr(getattr(item, "function", None), "_pentimenti_expect", None)


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_protocol(item, nextitem):
    try:
        expect = _expect(item)
    except Exception:
        expect = None
    mine = rec.begin(item.nodeid, expect)
    _failed.pop(item.nodeid, None)
    yield
    if mine:
        err = _failed.pop(item.nodeid, None)
        rec.end(err is None, err or "")


@pytest.hookimpl(hookwrapper=True, tryfirst=True)
def pytest_runtest_teardown(item):
    # A fixture that rolls the whole test back says nothing about what the app keeps.
    rec._teardown(True)
    yield
    rec._teardown(False)


def pytest_collectreport(report):
    """A file that does not import is recorded as a failed scenario named after the file."""
    if report.failed and report.nodeid and rec._current is None and rec.begin(report.nodeid):
        rec.end(False, str(report.longrepr))


def pytest_runtest_logreport(report):
    if report.failed:
        _failed[report.nodeid] = str(report.longrepr)
