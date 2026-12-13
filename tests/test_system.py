from hardware import system_info
from tests.fixtures import *


def test_os_release_and_wsl_detection():
    ex = FakeExecutor({"uname": ok("uname", "5.15.153.1-microsoft-standard-WSL2\n")},
                      {"/etc/os-release": OS_RELEASE, "/proc/uptime": "3600.55 100.0\n",
                       "/proc/version": "Linux version 5.15.153.1-microsoft-standard-WSL2"})
    r = system_info.inspect(ex)
    assert r.distribution == "Ubuntu 24.04.1 LTS" and r.uptime_seconds == 3600
    assert r.virtualization == "wsl2" and r.is_virtualized and any("WSL2" in n for n in r.notes)


def test_missing_data_is_none_not_invented():
    r = system_info.inspect(FakeExecutor())
    assert r.distribution is None and r.uptime_seconds is None and r.status == "partial"
