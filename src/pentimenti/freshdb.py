"""Databases emptied before each run, so that no run sees what an earlier one left."""
from urllib.parse import unquote, urlsplit

MARK = "created by pentimenti: emptied before each run"


class Refused(Exception):
    pass


def _connect(url):
    """A connection to the server's maintenance database, with whichever PostgreSQL driver is installed."""
    u = urlsplit(url)
    args = dict(host=u.hostname or "localhost", port=u.port or 5432, user=unquote(u.username or ""),
                password=unquote(u.password or ""), dbname="postgres")
    try:
        import psycopg
        return psycopg.connect(**{k: v for k, v in args.items() if v != ""}, autocommit=True)
    except ImportError:
        pass
    try:
        import psycopg2
        c = psycopg2.connect(**{k: v for k, v in args.items() if v != ""})
        c.autocommit = True
        return c
    except ImportError:
        raise Refused("--fresh-db needs psycopg or psycopg2 in the environment pentimenti runs in")


def name(url):
    u = urlsplit(url)
    if u.scheme.split("+")[0] not in ("postgresql", "postgres"):
        raise Refused(f"--fresh-db takes a PostgreSQL URL, such as postgresql://user:password@localhost/app_pentimenti, not {u.scheme}:")
    db = unquote(u.path.lstrip("/"))
    if not db:
        raise Refused("--fresh-db: the URL names no database")
    return db


def empty(url):
    """Drop and create the database. Refuses one that exists and was not created by pentimenti."""
    db = name(url)
    try:
        conn = _connect(url)
    except Refused:
        raise
    except Exception as e:
        raise Refused(f"--fresh-db: cannot connect to the server: {str(e).strip().splitlines()[0]}")
    try:
        cur = conn.cursor()
        cur.execute("SELECT shobj_description(oid, 'pg_database') FROM pg_database WHERE datname = %s", (db,))
        row = cur.fetchone()
        if row is not None and row[0] != MARK:
            raise Refused(f"--fresh-db: the database {db} exists and was not created by pentimenti, so it is not emptied. "
                          "Name one that does not exist yet: pentimenti creates it.")
        q = '"' + db.replace('"', '""') + '"'
        if row is not None:
            cur.execute(f"DROP DATABASE {q} WITH (FORCE)")
        cur.execute(f"CREATE DATABASE {q}")
        cur.execute(f"COMMENT ON DATABASE {q} IS '{MARK}'")      # a constant: COMMENT takes no parameters
    finally:
        conn.close()
