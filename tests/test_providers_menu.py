# SPDX-License-Identifier: GPL-3.0-or-later
# Copyright (C) 2026 MrSpongeHead
"""Release 3, stage 1: Tools > Providers and sources, every screen and action."""

import hashlib
import json

import pytest

from conftest import Directory, FakeDialog
from resources.lib import context, kodi, providers_menu
from resources.lib.packages import Packages
from test_menus import call
from test_sources import TEST_PACKAGE, FakeHttp, test_package

META = "https://x/meta.json"
ZIPS = "https://x/zips/"


def _labels():
    return [i[1].label for i in Directory.items]


def _oks():
    return [m for kind, m in FakeDialog.shown if kind == "ok"]


def _notes():
    return [m for kind, m in FakeDialog.shown if kind == "notification"]


@pytest.fixture
def web(monkeypatch):
    """The internet as a dict of address -> bytes, and SpongeTV's package manager using it."""
    files = {}
    http = FakeHttp(files)

    def manager(app):
        found = Packages(app.store, kodi.PROFILE, http)
        found.ensure_import_path()
        return found
    monkeypatch.setattr(providers_menu, "packages", manager)
    return files


def _manager():
    return Packages(context.App().store, kodi.PROFILE)


def test_the_menu(web):
    call("?action=tools_providers")
    assert _labels()[:4] == ["Install a provider package from a web address", "Install a provider package from a zip file",
                             "Install the SpongeTV test provider", "Manage provider packages"]
    assert all(url.startswith("plugin://plugin.video.spongetv/?action=") for url, _, _ in Directory.items)


def test_install_the_test_provider_asking_first(web):
    FakeDialog.script = [False]
    call("?action=install_test")
    assert _manager().installed() == []                                  # said no: nothing installed
    asked = [m for kind, m in FakeDialog.shown if kind == "yesno"][-1]
    assert asked.startswith("Install SpongeTVTest 1.1.0 by SpongeTV?")
    FakeDialog.script = [True]
    call("?action=install_test")
    assert "SpongeTVTest 1.1.0 installed with 4 providers." in _oks()
    assert "Container.Refresh" in Directory.builtins


def test_install_from_a_link_with_and_without_a_checksum(web):
    data = test_package()
    web["https://x/demo.zip"] = data
    FakeDialog.script = ["  https://x/demo.zip  ", True]
    call("?action=install_url")
    assert "Demo 1.0.0 installed with 1 providers." in _oks()
    from conftest import FakeAddon
    assert FakeAddon.settings["packages.last_url"] == "https://x/demo.zip"   # offered next time
    web["https://x/demo.zip.sha256"] = hashlib.sha256(data).hexdigest() + "  demo.zip"
    FakeDialog.script = ["https://x/demo.zip", True]
    call("?action=install_url")
    assert "Demo 1.0.0 installed with 1 providers.[CR]The download matched its published checksum." in _oks()
    web["https://x/demo.zip.sha256"] = "0" * 64
    FakeDialog.script = ["https://x/demo.zip"]
    call("?action=install_url")
    assert _oks()[-1] == "The download didn't match its published checksum, so it wasn't installed."
    FakeDialog.script = ["https://x/missing.zip"]
    call("?action=install_url")
    assert _oks()[-1] == "Couldn't download the package. Check the address and your connection."
    FakeDialog.script = [""]                                             # cancelled: nothing happens
    shown = len(FakeDialog.shown)
    call("?action=install_url")
    assert len([s for s in FakeDialog.shown[shown:] if s[0] == "ok"]) == 0


def test_install_from_a_zip_file(web, tmp_path, monkeypatch):
    path = tmp_path / "Demo.zip"
    path.write_bytes(test_package())

    class File:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def readBytes(self):
            return bytearray(open(self.name, "rb").read())
    monkeypatch.setattr(providers_menu.xbmcvfs, "File", File, raising=False)
    FakeDialog.script = [str(path), True]
    call("?action=install_zip")
    assert "Demo 1.0.0 installed with 1 providers." in _oks()
    path.write_bytes(b"not a zip")
    FakeDialog.script = [str(path)]
    call("?action=install_zip")
    assert _oks()[-1] == "That file isn't a zip file."
    FakeDialog.script = [""]                                             # cancelled the file browser
    call("?action=install_zip")


def test_a_package_with_a_problem_says_so(web):
    """A package whose set-up script fails still installs, and says what went wrong."""
    broken = test_package(name="Broken", setup_extension="setup_broken.py",
                          extra={"Broken/providers/Broken/setup_broken.py": "raise RuntimeError('no network')\n"})
    web["https://x/broken.zip"] = broken
    FakeDialog.script = ["https://x/broken.zip", True]
    call("?action=install_url")
    assert _manager().get("Broken")["problem"] == "set-up script: no network"
    assert _oks()[-1].endswith("[CR]Problem: set-up script: no network")
    call("?action=packages")
    assert any(label.startswith("Broken 1.0.0") and len(label) > len("Broken 1.0.0  (1 of 1 on)") for label in _labels())
    call("?action=package&name=Broken")
    assert _labels()[0] == "Problem: set-up script: no network"


def test_manage_packages_and_providers(web):
    call("?action=packages")
    assert _labels() == [] and "No provider packages installed yet" in _notes()
    _manager().install(providers_menu.zip_folder(TEST_PACKAGE))
    call("?action=packages")
    assert _labels() == ["Turn every provider on", "Turn every provider off", "SpongeTVTest 1.1.0  (3 of 4 on)"]
    call("?action=providers_all&on=0")
    assert "Every provider is off" in _notes()
    assert not any(p["enabled"] for p in _manager().providers())
    call("?action=providers_all&on=1")
    assert all(p["enabled"] for p in _manager().providers())
    call("?action=package_toggle&name=SpongeTVTest&on=0")
    assert not any(p["enabled"] for p in _manager().providers())
    call("?action=provider_toggle&package=SpongeTVTest&kind=torrent&provider=sample&on=1")
    assert [p["name"] for p in _manager().providers() if p["enabled"]] == ["sample"]


def test_one_package_screen(web):
    manager = _manager()
    manager.install(providers_menu.zip_folder(TEST_PACKAGE))
    store = context.App().store
    store.execute("UPDATE providers SET last_status = 'found', last_count = 7 WHERE name = 'sample'")
    store.execute("UPDATE providers SET last_status = 'timed out' WHERE name = 'slow'")
    store.execute("UPDATE providers SET last_status = 'failed' WHERE name = 'broken'")
    call("?action=package&name=SpongeTVTest")
    labels = _labels()
    rows = {label.split("  ")[1].split(" (")[0]: label for label in labels if label.startswith("[O")}
    assert "last found 7" in rows["sample"]
    assert "timed out last time" in rows["slow"]
    assert "failed last time" in rows["broken"]
    assert "not used yet" in rows["testvideo"]
    assert labels[-4:] == ["Turn all of this package's providers on", "Turn all of this package's providers off",
                           "Package settings", "Uninstall"]
    assert not any(label.startswith("Go back to version") for label in labels)   # nothing to go back to yet
    call("?action=package&name=NoSuchPackage")
    assert Directory.ended is False


def test_package_settings(web):
    _manager().install(providers_menu.zip_folder(TEST_PACKAGE))
    FakeDialog.script = [0, -1]                                          # flip the example setting, then close
    call("?action=package_settings&name=SpongeTVTest")
    assert _manager().settings("SpongeTVTest")[0]["value"] == "False"
    FakeDialog.script = [0, -1]
    call("?action=package_settings&name=SpongeTVTest")
    assert _manager().settings("SpongeTVTest")[0]["value"] == "True"


def test_updates_one_and_all(web):
    manager = _manager()
    manager.install(test_package(remote_meta=META, update_directory=ZIPS))
    call("?action=package_update&name=Demo")                             # nothing newer published
    assert _oks()[-1] == "Demo is up to date."
    call("?action=package_updates")
    assert "Every provider package is up to date" in _notes()
    web[META] = json.dumps({"name": "Demo", "author": "me", "version": "1.1.0"})
    web[ZIPS + "Demo-1.1.0.zip"] = test_package(version="1.1.0", remote_meta=META, update_directory=ZIPS)
    call("?action=package&name=Demo")
    assert "Check for an update" in _labels()
    FakeDialog.script = [True]
    call("?action=package_update&name=Demo")
    assert "Demo updated to 1.1.0" in _notes()
    assert _manager().get("Demo")["version"] == "1.1.0"
    # the update list asks for each, and a missing zip is explained
    web[META] = json.dumps({"name": "Demo", "author": "me", "version": "1.2.0"})
    FakeDialog.script = [False]
    call("?action=package_updates")
    assert any("Demo 1.2.0 is available (you have 1.1.0)" in m for k, m in FakeDialog.shown if k == "yesno")
    assert _manager().get("Demo")["version"] == "1.1.0"
    FakeDialog.script = [True]
    call("?action=package_updates")
    assert _oks()[-1] == "Couldn't download the package. Check the address and your connection."
    web[ZIPS + "Demo-1.2.0.zip"] = test_package(version="1.2.0", remote_meta=META, update_directory=ZIPS)
    FakeDialog.script = [True]
    call("?action=package_updates")
    assert "Demo updated to 1.2.0" in _notes()


def test_roll_back_and_uninstall(web):
    manager = _manager()
    manager.install(test_package())
    manager.install(test_package(version="1.1.0"))
    call("?action=package&name=Demo")
    assert "Go back to version 1.0.0" in _labels()
    FakeDialog.script = [False]
    call("?action=package_rollback&name=Demo")
    assert _manager().get("Demo")["version"] == "1.1.0"
    FakeDialog.script = [True]
    call("?action=package_rollback&name=Demo")
    assert "Demo is back to version 1.0.0" in _notes()
    assert _manager().get("Demo")["version"] == "1.0.0"
    FakeDialog.script = [True]
    call("?action=package_rollback&name=Demo")                           # and forward again
    assert _manager().get("Demo")["version"] == "1.1.0"
    FakeDialog.script = [False]
    call("?action=package_uninstall&name=Demo")
    assert _manager().get("Demo")
    FakeDialog.script = [True]
    call("?action=package_uninstall&name=Demo")
    assert _manager().get("Demo") is None and "Demo uninstalled" in _notes()
    assert any("action=packages" in b for b in Directory.builtins)       # back to the package list


def test_roll_back_with_nothing_to_go_back_to(web):
    _manager().install(test_package())
    FakeDialog.script = [True]
    call("?action=package_rollback&name=Demo")
    assert _oks()[-1] == "There's no earlier version to go back to."
