"""Scenarios for "Row page: one Related rows section": what each visitor sees on the page of an author.
`books` is private (only root may view it), `authors` and `reviews` are public."""
import pentimenti
import pytest

from datasette.app import Datasette


async def site(name):
    ds = Datasette(memory=True, config={"databases": {"data": {"tables": {"books": {"allow": {"id": "root"}}}}}})
    db = ds.add_memory_database(name, name="data")
    await db.execute_write_script("""
        create table authors (id integer primary key, name text);
        create table books (id integer primary key, title text);
        create table reviews (id integer primary key, author_id integer references authors(id),
                              book_id integer references books(id), stars integer);
        insert into authors values (1, 'Ada');
        insert into books values (1, 'Unannounced novel');
        insert into reviews values (1, 1, 1, 5);
    """)
    await ds.invoke_startup()
    return ds


@pytest.mark.asyncio
async def test_a_visitor_opens_the_author_page():
    ds = await site("visitor")
    assert (await ds.client.get("/data/books")).status_code == 403
    assert (await ds.client.get("/data/authors/1")).status_code == 200


@pentimenti.expect("same")
@pytest.mark.asyncio
async def test_a_visitor_asks_for_json():
    ds = await site("json")
    assert (await ds.client.get("/data/authors/1.json")).status_code == 200
