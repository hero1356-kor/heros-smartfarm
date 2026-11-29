"""Flash an Arduino ESP32 build to the CP2102 board.

Usage:
  python3.12 firmware/flash_esp32.py /path/to/build/dir

The build dir must contain the bootloader, partitions, boot_app0, and app bin
from arduino-cli. Do not pass merged.bin. See ../esp32-upload.md.
"""

import os
import sys

os.environ["ESPTOOL_CFGFILE"] = "/tmp/esptool.cfg"

import esptool
from esptool.targets.esp32 import ESP32ROM

ESP32ROM.FLASH_WRITE_SIZE = 16

PORT = "/dev/cu.usbserial-0001"


def find_one(build, suffix):
    matches = [name for name in os.listdir(build) if name.endswith(suffix)]
    if len(matches) != 1:
        sys.exit(f"expected one *{suffix} in {build}, found {matches}")
    return os.path.join(build, matches[0])


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: flash_esp32.py BUILD_DIR")
    build = os.path.abspath(sys.argv[1])
    app_path = find_one(build, ".ino.bin")
    app = open(app_path, "rb").read()
    jobs = [
        (0x1000, find_one(build, ".bootloader.bin")),
        (0x8000, find_one(build, ".partitions.bin")),
        (0xE000, os.path.join(build, "boot_app0.bin")),
    ]
    chunk = 64 * 1024
    for off in range(0, len(app), chunk):
        part = f"/tmp/farm-slice-{off:07x}.bin"
        open(part, "wb").write(app[off : off + chunk])
        jobs.append((0x10000 + off, part))

    for index, (addr, path) in enumerate(jobs):
        last = index == len(jobs) - 1
        for attempt in range(1, 4):
            print(f"SLICE {index + 1}/{len(jobs)} addr {addr:#x} try {attempt}", flush=True)
            try:
                esptool.main(
                    [
                        "--port",
                        PORT,
                        "--baud",
                        "57600",
                        "--no-stub",
                        "--before",
                        "default-reset",
                        "--after",
                        "hard-reset" if last else "no-reset",
                        "write-flash",
                        "--no-compress",
                        "--no-progress",
                        "--flash-mode",
                        "dio",
                        "--flash-freq",
                        "40m",
                        "--flash-size",
                        "4MB",
                        hex(addr),
                        path,
                    ]
                )
                print(f"SLICE OK {addr:#x}", flush=True)
                break
            except Exception as exc:
                print(f"SLICE FAIL {addr:#x} {exc}", flush=True)
                if attempt == 3:
                    sys.exit(1)
    print("FLASH DONE", flush=True)


if __name__ == "__main__":
    main()
