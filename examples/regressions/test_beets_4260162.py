"""Scenarios for "Remove all Python 2 references": the ways a user starts an import."""
import os

import pentimenti
from beets.test.helper import BeetsTestCase, ImportHelper


class ImportScenario(ImportHelper, BeetsTestCase):
    def setUp(self):
        super().setUp()
        self.prepare_album_for_import(1)
        self.album = os.path.join(os.fsdecode(self.import_dir), "album")

    def beet(self, *args):
        self.run_command("import", "-A", "-q", *args)      # -A: keep the tags as they are, no network

    @pentimenti.expect("same")
    def test_a_folder(self):
        self.beet(self.album)

    @pentimenti.expect("same")
    def test_the_paths_of_an_earlier_log(self):
        log = os.path.join(os.fsdecode(self.temp_dir), "import.log")
        with open(log, "w") as f:
            f.write(f"import started Wed Jun 15 23:08:26 2022\nskip {self.album}\n")
        self.beet("--from-logfile", log)
