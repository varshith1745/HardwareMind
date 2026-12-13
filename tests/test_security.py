import subprocess
from unittest import mock

import pytest

from security import command_executor as ce
from security.command_executor import CommandStatus, SecureCommandExecutor


@pytest.fixture
def ex():
    return SecureCommandExecutor()


@pytest.mark.parametrize("cmd", ["rm", "sudo", "bash", "sh", "python3", "curl", "apt", "cat", "ls; rm -rf /", "../bin/ls", "", None, 5])
def test_arbitrary_commands_rejected(ex, cmd):
    with mock.patch.object(subprocess, "run") as run:
        r = ex.run(cmd, ["-rf", "/"])
    assert r.status == CommandStatus.REJECTED
    run.assert_not_called()


@pytest.mark.parametrize("cmd,args", [
    ("lsblk", ["-J;rm"]), ("lsblk", ["-o", "NAME;rm -rf /"]), ("lsblk", ["-o"]), ("lscpu", ["--hex"]),
    ("free", ["-s", "1"]), ("uname", ["-a"]), ("dmidecode", ["-t", "memory;id"]), ("dmidecode", ["--dump-file", "/tmp/x"]),
    ("lspci", ["-vvv"]), ("uname", ["-r\n-a"]), ("free", [123]),
])
def test_bad_arguments_rejected(ex, cmd, args):
    with mock.patch.object(subprocess, "run") as run:
        assert ex.run(cmd, args).status == CommandStatus.REJECTED
    run.assert_not_called()


def test_valid_command_never_uses_shell_and_passes_timeout(ex):
    fake = subprocess.CompletedProcess(["x"], 0, stdout=b"hello", stderr=b"")
    with mock.patch.object(subprocess, "run", return_value=fake) as run, mock.patch.object(SecureCommandExecutor, "_resolve", return_value="/usr/bin/uname"):
        r = ex.run("uname", ["-r"])
    assert r.ok and r.stdout == "hello"
    args, kwargs = run.call_args
    assert args[0] == ["/usr/bin/uname", "-r"] and kwargs["shell"] is False and kwargs["timeout"] > 0


def test_missing_executable(ex):
    with mock.patch.object(SecureCommandExecutor, "_resolve", return_value=None):
        assert ex.run("lspci", ["-nn"]).status == CommandStatus.NOT_FOUND


def test_timeout(ex):
    with mock.patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("x", 1)), mock.patch.object(SecureCommandExecutor, "_resolve", return_value="/x"):
        assert ex.run("lscpu").status == CommandStatus.TIMEOUT


def test_permission_error_exception_and_stderr(ex):
    with mock.patch.object(SecureCommandExecutor, "_resolve", return_value="/x"):
        with mock.patch.object(subprocess, "run", side_effect=PermissionError):
            assert ex.run("dmidecode", ["-t", "memory"]).status == CommandStatus.PERMISSION_DENIED
        denied = subprocess.CompletedProcess(["x"], 1, stdout=b"", stderr=b"/sys/firmware/dmi/tables/smbios_entry_point: Permission denied")
        with mock.patch.object(subprocess, "run", return_value=denied):
            assert ex.run("dmidecode", ["-t", "memory"]).status == CommandStatus.PERMISSION_DENIED


def test_unexpected_failure_and_nonzero(ex):
    with mock.patch.object(SecureCommandExecutor, "_resolve", return_value="/x"):
        with mock.patch.object(subprocess, "run", side_effect=RuntimeError("boom")):
            assert ex.run("lscpu").status == CommandStatus.ERROR
        bad = subprocess.CompletedProcess(["x"], 2, stdout=b"", stderr=b"weird failure")
        with mock.patch.object(subprocess, "run", return_value=bad):
            assert ex.run("lscpu").status == CommandStatus.ERROR


def test_output_is_bounded():
    small = SecureCommandExecutor(max_output_bytes=10)
    big = subprocess.CompletedProcess(["x"], 0, stdout=b"A" * 1000, stderr=b"")
    with mock.patch.object(subprocess, "run", return_value=big), mock.patch.object(SecureCommandExecutor, "_resolve", return_value="/x"):
        r = small.run("lscpu")
    assert len(r.stdout) == 10 and r.truncated


def test_no_privilege_escalation_commands_in_allowlist():
    forbidden = {"sudo", "su", "rm", "sh", "bash", "python", "python3", "pip", "apt", "curl", "wget", "pkexec", "dd", "mv", "cp"}
    assert not forbidden & set(ce.ALLOWED_COMMANDS)


def test_logs_do_not_contain_output(ex, caplog):
    fake = subprocess.CompletedProcess(["x"], 0, stdout=b"TOP-SECRET-OUTPUT", stderr=b"")
    with caplog.at_level("INFO", logger="hardwaremind.security"), mock.patch.object(subprocess, "run", return_value=fake), \
            mock.patch.object(SecureCommandExecutor, "_resolve", return_value="/x"):
        ex.run("uname", ["-r"])
    assert "TOP-SECRET" not in caplog.text and "command=uname" in caplog.text


@pytest.mark.parametrize("path", ["/etc/shadow", "/etc/passwd", "/home/u/.ssh/id_rsa", "/proc/../etc/passwd", "/sys/../etc/shadow", "relative/path", "/procfs/x", ""])
def test_file_reads_outside_allowlist_rejected(ex, path):
    assert ex.read_text_file(path).status == CommandStatus.REJECTED


def test_allowed_file_read_works_and_missing_file_handled(ex):
    assert ex.read_text_file("/proc/meminfo").status in (CommandStatus.SUCCESS, CommandStatus.NOT_FOUND)
    assert ex.read_text_file("/proc/definitely-not-here").status == CommandStatus.NOT_FOUND
