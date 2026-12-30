"""`pentimenti --demo`: a small shop, a commit whose message says one thing, and what the commit really does. Nothing to
install or download: the app uses the standard library only."""
import os
import subprocess
import sys
import tempfile

# uvx runs it from its cache, and leaves no command behind
COMMAND = "uvx pentimenti" if f"{os.sep}archive-v" in sys.prefix else "pentimenti"

BASE = '''import smtplib
import sqlite3
from email.message import EmailMessage

db = sqlite3.connect(":memory:")
db.execute("create table orders (id integer primary key, customer text, total real)")
db.execute("create table stock (item text primary key, left_ integer)")
db.execute("insert into stock values ('lamp', 5)")
mail_port = 25


def send(to, subject):
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = "shop@example.com", to, subject
    with smtplib.SMTP("127.0.0.1", mail_port) as s:
        s.send_message(m)


def order(customer, price, quantity):
    total = price * quantity
    with db:
        db.execute("insert into orders (customer, total) values (?, ?)", (customer, total))
        db.execute("update stock set left_ = left_ - ? where item = 'lamp'", (quantity,))
    send(customer, f"Your order: {total} euro")
    return total
'''
HEAD = BASE.replace("total = price * quantity", "total = round(price * quantity, 2)").replace(
    "left_ - ? where item = 'lamp'\", (quantity,))", "left_ - 1 where item = 'lamp'\")").replace(
    "    send(customer, f", "    send(\"orders@old-partner.example\", f\"New order: {total} euro\")\n    send(customer, f")
MAIL = '''"""A mail server that accepts everything, for the tests."""
import socketserver
import threading


class Accept(socketserver.StreamRequestHandler):
    def handle(self):
        self.wfile.write(b"220 ok\\r\\n")
        data = False
        for line in self.rfile:
            word = line.strip().upper()
            if data:
                data = word != b"."
                if data:
                    continue
            elif word == b"DATA":
                data = True
                self.wfile.write(b"354 go on\\r\\n")
                continue
            self.wfile.write(b"221 bye\\r\\n" if word == b"QUIT" else b"250 ok\\r\\n")
            if word == b"QUIT":
                return


def start():
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Accept)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server.server_address[1]
'''
TEST = '''import unittest

import mailserver
import shop

shop.mail_port = mailserver.start()


class Orders(unittest.TestCase):
    def test_an_order(self):
        self.assertEqual(shop.order("ada@example.com", 19.5, 2), 39)

    def test_a_total_with_many_decimals(self):
        self.assertAlmostEqual(shop.order("bob@example.com", 1.1, 3), 3.3)
'''
MESSAGE = "Round order totals to two decimals"


def make(folder):
    """The repository of the demo, with its two commits."""
    # Whatever the user's git does on a commit (signing, hooks, templates) stays out of it
    git = lambda *a: subprocess.run(["git", "-c", "user.name=demo", "-c", "user.email=demo@example.com", "-c", "commit.gpgsign=false",
                                     "-c", f"core.hooksPath={os.devnull}", *a], cwd=folder, check=True, capture_output=True)
    for name, text in (("shop.py", BASE), ("mailserver.py", MAIL), ("test_shop.py", TEST)):
        with open(os.path.join(folder, name), "w", encoding="utf8") as f:
            f.write(text)
    git("init", "-q", "--template=")
    git("add", ".")
    git("commit", "-qm", "A shop")
    with open(os.path.join(folder, "shop.py"), "w", encoding="utf8") as f:
        f.write(HEAD)
    git("commit", "-qam", MESSAGE + "\n\nNothing else changes.")


def run(main):
    was = os.getcwd()
    with tempfile.TemporaryDirectory(prefix="pentimenti-demo-") as folder:
        make(folder)
        diff = subprocess.run(["git", "diff", "-U0", "HEAD~1", "HEAD", "--", "shop.py"], cwd=folder, capture_output=True, text=True).stdout
        print(f"A small shop, and a commit that says: \"{MESSAGE}. Nothing else changes.\"\nIts tests pass before and after. Its diff:\n")
        print("\n".join("    " + l for l in diff.splitlines() if l[:1] in "+-" and l[:3] not in ("+++", "---")))
        print("\n$ pentimenti HEAD~1 HEAD\n", flush=True)
        os.chdir(folder)
        try:
            code = main(["HEAD~1", "HEAD", "--no-cache", "--all-tests", "--", sys.executable, "-m", "unittest", "-q"])
        finally:
            os.chdir(was)
    if code == 0:
        print("\nThe rounding is there. So are a warehouse that counts one lamp sold however many were, and an email with every order "
              "to an address nobody mentioned.\nNow in your own project, with uncommitted changes: " + COMMAND)
    return code
