"""Realistic (but illustrative) command outputs and a fake executor for tests."""
from __future__ import annotations

from security.command_executor import CommandResult, CommandStatus, FileResult

LSCPU_INTEL = """Architecture:                         x86_64
CPU op-mode(s):                       32-bit, 64-bit
CPU(s):                               16
Vendor ID:                            GenuineIntel
Model name:                           12th Gen Intel(R) Core(TM) i7-12700H
Thread(s) per core:                   2
Core(s) per socket:                   10
Socket(s):                            1
CPU max MHz:                          4700.0000
CPU min MHz:                          400.0000
Flags:                                fpu vme sse4_2 avx avx2 fma aes vmx sha_ni
Virtualization:                       VT-x
"""
LSCPU_ARM = """Architecture:        aarch64
CPU(s):              4
Vendor ID:           ARM
Model name:          Cortex-A72
Core(s) per socket:  4
Socket(s):           1
Flags:               fp asimd evtstrm crc32 cpuid
"""
LSCPU_WSL = LSCPU_INTEL.replace("Virtualization:                       VT-x", "Hypervisor vendor:                    Microsoft")
MEMINFO = """MemTotal:       16384000 kB
MemFree:         2048000 kB
MemAvailable:    8192000 kB
Buffers:          512000 kB
SwapTotal:       2097152 kB
SwapFree:        2097152 kB
"""
FREE_B = """               total        used        free      shared  buff/cache   available
Mem:     16777216000  8589934592  2097152000   104857600  6000000000  8388608000
Swap:     2147483648           0  2147483648
"""
DMIDECODE_MEM = """# dmidecode 3.5
Handle 0x0010, DMI type 16, 23 bytes
Physical Memory Array
	Location: System Board Or Motherboard
	Maximum Capacity: 64 GB
	Number Of Devices: 4

Handle 0x0011, DMI type 17, 40 bytes
Memory Device
	Size: 8 GB
	Locator: DIMM A1
	Type: DDR4
	Speed: 3200 MT/s
	Manufacturer: Samsung
	Serial Number: SECRET123

Handle 0x0012, DMI type 17, 40 bytes
Memory Device
	Size: 8 GB
	Locator: DIMM A2
	Type: DDR4
	Speed: 3200 MT/s
	Manufacturer: Samsung
	Serial Number: SECRET456

Handle 0x0013, DMI type 17, 40 bytes
Memory Device
	Size: No Module Installed
	Locator: DIMM B1

Handle 0x0014, DMI type 17, 40 bytes
Memory Device
	Size: No Module Installed
	Locator: DIMM B2
"""
LSBLK_JSON = """{"blockdevices":[
 {"name":"nvme0n1","model":"Samsung SSD 980 1TB","size":1000204886016,"type":"disk","rota":false,"tran":"nvme","ro":false,"rm":false,"fstype":null,"mountpoint":null,
  "children":[{"name":"nvme0n1p1","model":null,"size":536870912,"type":"part","rota":false,"tran":null,"ro":false,"rm":false,"fstype":"vfat","mountpoint":"/boot/efi"},
              {"name":"nvme0n1p2","model":null,"size":999000000000,"type":"part","rota":false,"tran":null,"ro":false,"rm":false,"fstype":"ext4","mountpoint":"/"}]},
 {"name":"sda","model":"CT500MX500SSD1","size":500107862016,"type":"disk","rota":false,"tran":"sata","ro":false,"rm":false,"fstype":"ext4","mountpoint":"/data"},
 {"name":"sdb","model":"ST2000DM008","size":2000398934016,"type":"disk","rota":true,"tran":"sata","ro":false,"rm":false,"fstype":null,"mountpoint":null},
 {"name":"sdc","model":"Mystery SSD","size":250059350016,"type":"disk","rota":false,"tran":null,"ro":false,"rm":false,"fstype":null,"mountpoint":null},
 {"name":"loop0","model":null,"size":65000000,"type":"loop","rota":false,"tran":null,"ro":true,"rm":false,"fstype":"squashfs","mountpoint":"/snap/x"},
 {"name":"sr0","model":"DVD","size":1073741312,"type":"rom","rota":true,"tran":"sata","ro":false,"rm":true,"fstype":null,"mountpoint":null}
]}"""
LSPCI_INTEL_NVIDIA = """00:02.0 VGA compatible controller [0300]: Intel Corporation Alder Lake-P GT2 [Iris Xe Graphics] [8086:46a6] (rev 0c)
00:1f.3 Audio device [0403]: Intel Corporation Alder Lake PCH-P High Definition Audio [8086:51c8] (rev 01)
01:00.0 3D controller [0302]: NVIDIA Corporation GA107M [GeForce RTX 3050 Mobile] [10de:25a2] (rev a1)
"""
LSPCI_NO_GPU = "00:1f.3 Audio device [0403]: Intel Corporation Alder Lake PCH-P High Definition Audio [8086:51c8] (rev 01)\n"
OS_RELEASE = 'NAME="Ubuntu"\nPRETTY_NAME="Ubuntu 24.04.1 LTS"\nVERSION_ID="24.04"\n'


def ok(cmd: str, out: str) -> CommandResult:
    return CommandResult(cmd, CommandStatus.SUCCESS, out, "", 0)


def fail(cmd: str, status: CommandStatus, msg: str = "") -> CommandResult:
    return CommandResult(cmd, status, message=msg or status.value)


class FakeExecutor:
    """Mimics SecureCommandExecutor with canned data. ``commands`` maps name -> CommandResult."""

    def __init__(self, commands=None, files=None, dirs=None, links=None):
        self.commands = commands or {}
        self.files = files or {}
        self.dirs = dirs or {}
        self.links = links or {}
        self.calls: list[tuple[str, tuple]] = []

    def run(self, command, args=()):
        self.calls.append((command, tuple(args)))
        key = command if (command, tuple(args)) not in self.commands else (command, tuple(args))
        return self.commands.get(key, fail(command, CommandStatus.NOT_FOUND, f"{command} is not installed"))

    def read_text_file(self, path, max_bytes=65536):
        if path in self.files:
            return FileResult(path, CommandStatus.SUCCESS, self.files[path])
        return FileResult(path, CommandStatus.NOT_FOUND, message="file not found")

    def list_dir(self, path):
        return self.dirs.get(path, [])

    def link_target_name(self, path):
        return self.links.get(path)
