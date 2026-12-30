"""What the tests leave in /tmp, and the files a logger writes."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

TESTS = '''import logging, os, uuid
import pytest

def test_a_folder_of_its_own():
    """changedetection.io's tests make /tmp/<uuid>: pentimenti gives each run the same uuids."""
    home = f"/tmp/{uuid.uuid4()}"
    open("made.txt", "a").write(home + "\\n")
    os.makedirs(home + "/deep")
    open(home + "/deep/a.txt", "w").write("a")

def test_a_file_there():
    path = f"/tmp/{uuid.uuid4()}.txt"
    open(os.environ["SEEN"], "a").write(path + "\\n")
    with open(path, "x") as f:
        f.write("b")

def test_a_file_put_there():
    path = f"/tmp/{uuid.uuid4()}.txt"
    open(os.environ["SEEN"], "a").write(path + "\\n")
    assert not os.path.exists(path)
    open("new.txt", "w").write("c")
    os.rename("new.txt", path)

def test_a_log(tmp_path):
    h = logging.FileHandler(tmp_path / "app.log")
    h.setFormatter(logging.Formatter("%(relativeCreated)d %(process)d %(message)s"))
    logging.getLogger("shop").addHandler(h)
    logging.getLogger("shop").warning("sold")
    h.close()
    logging.getLogger("shop").removeHandler(h)

class Audit(logging.Handler):
    def emit(self, record):
        open("audit.txt", "w").write("who: " + record.getMessage())

def test_a_handler_of_the_app():
    h = Audit()
    logging.getLogger("shop").addHandler(h)
    logging.getLogger("shop").warning("sold")
    logging.getLogger("shop").removeHandler(h)
'''


@pytest.mark.skipif(sys.platform == "win32", reason="no /tmp")
def test_a_run_does_not_find_what_the_one_before_left(tmp_path):
    repo, seen, there = tmp_path / "repo", tmp_path / "seen.txt", Path("/tmp") / f"pentimenti-test-{os.getpid()}"
    repo.mkdir()
    there.mkdir()                               # one that was there before stays, with what is in it
    try:
        (there / "mine.txt").write_text("mine")
        (repo / "test_it.py").write_text(TESTS.replace('open("made.txt", "a")', 'open(os.environ["SEEN"], "a")') + f'''
def test_one_that_was_there():
    os.makedirs({str(there)!r}, exist_ok=True)
    open({str(there / "more.txt")!r}, "w").write("d")
''')
        for a in (["init", "-q"], ["add", "."], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "one"]):
            subprocess.run(["git", *a], cwd=repo, check=True)
        env = {**os.environ, "SEEN": str(seen), "PENTIMENTI_CACHE": str(tmp_path / "cache")}
        r = subprocess.run([sys.executable, "-m", "pentimenti", "HEAD", "HEAD", "--json", str(tmp_path / "r.json"), "--keep-recordings", str(tmp_path / "rec")],
                           cwd=repo, env=env, capture_output=True, text=True)
        assert "No change observed in 6 scenarios" in r.stdout and "fail" not in r.stdout, r.stdout + r.stderr
        made = seen.read_text().split()
        assert len(made) == 9 and len(set(made)) == 6           # the first run and that of head draw the same names
        assert not [p for p in made if os.path.lexists(p)]
        assert {p.name for p in there.iterdir()} == {"mine.txt", "more.txt"}
        said = "".join(p.read_text() for p in (tmp_path / "rec" / "run0").glob("*.jsonl"))
        assert "<log, see its lines>" in said and said.count("sold") == 1 and '"who: sold"' in said
    finally:
        for p in there.iterdir():
            p.unlink()
        there.rmdir()
