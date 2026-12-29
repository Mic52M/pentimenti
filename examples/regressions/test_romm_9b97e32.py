"""Scenarios for "Denormalize ROM file stats for efficient gallery rendering": the gallery gets
faster, what a user can open and download stays the same."""
from datetime import datetime, timezone

import pentimenti
import pytest

from handler.database import db_rom_handler
from models.rom import RomFile


def get(client, access_token, path, **params):
    return client.get(path, params=params, headers={"Authorization": f"Bearer {access_token}"})


@pytest.fixture
def two_discs(rom):
    for name in ("disc1.bin", "disc2.bin"):
        db_rom_handler.add_rom_file(
            RomFile(rom_id=rom.id, file_name=name, file_path=f"{rom.fs_path}/{rom.fs_name}", file_size_bytes=1,
                    last_modified=datetime(2026, 1, 1, tzinfo=timezone.utc))
        )
    return rom


@pytest.fixture
def one_file(rom):
    db_rom_handler.add_rom_file(
        RomFile(rom_id=rom.id, file_name=rom.fs_name, file_path=rom.fs_path, file_size_bytes=1,
                    last_modified=datetime(2026, 1, 1, tzinfo=timezone.utc))
    )
    return rom


def test_the_gallery(client, access_token, two_discs, platform):
    get(client, access_token, "/api/roms", platform_id=platform.id)


@pentimenti.expect("same")
def test_the_page_of_a_game(client, access_token, two_discs):
    get(client, access_token, f"/api/roms/{two_discs.id}")


@pentimenti.expect("same")
def test_download_a_game_of_one_file(client, access_token, one_file):
    get(client, access_token, f"/api/roms/{one_file.id}/content/{one_file.fs_name}")


@pentimenti.expect("same")
def test_download_a_game_of_two_discs(client, access_token, two_discs):
    get(client, access_token, f"/api/roms/{two_discs.id}/content/{two_discs.fs_name}")
