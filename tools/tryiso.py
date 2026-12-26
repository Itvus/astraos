#!/usr/bin/env python3
"""Installs astraOS from an ISO on an empty disk, as a person would do it, and
starts the disk without the ISO.

    tools/tryiso.py FILE.iso PICTURES [--bios] [--keep DISK]

The computer is QEMU (with KVM if there is one), the stick is a USB one, and the
buttons are pressed with a mouse. It ends well only if the installed disk starts
by itself and shows its first screen. Pictures of every page are left in PICTURES.
Needs qemu-system-x86_64, and OVMF or edk2 for UEFI.
"""
import glob, json, os, re, shutil, socket, struct, subprocess, sys, tempfile, time, zlib

W, H = 1600, 1000
# (without it UEFI needs ten minutes for a USB stick: then it is a disk like others)
KVM = os.access("/dev/kvm", os.W_OK)

class Machine:
    def __init__(self, dir, drives, uefi):
        self.dir, self.sock = dir, os.path.join(dir, "q")
        if os.path.exists(self.sock): os.remove(self.sock)
        a = ["qemu-system-x86_64", "-M", "q35", "-m", "6G", "-smp", "4", "-display", "none", "-serial", "file:" + os.path.join(dir, "serial.txt"), "-qmp", f"unix:{self.sock},server=on,wait=off",
             "-vga", "none", "-device", f"VGA,xres={W},yres={H},vgamem_mb=64", "-device", "qemu-xhci", "-device", "usb-tablet", "-device", "usb-kbd", "-nic", "none"]
        a += ["-enable-kvm", "-cpu", "host"] if KVM else ["-accel", "tcg,thread=multi", "-cpu", "max"]
        if uefi: a += ["-drive", f"if=pflash,format=raw,readonly=on,file={uefi}"]
        self.p = subprocess.Popen(a + drives, stdin=subprocess.DEVNULL)
        for _ in range(100):
            try: self.s = socket.socket(socket.AF_UNIX); self.s.connect(self.sock); break
            except OSError: time.sleep(.1)
        self.f = self.s.makefile("rw"); self.f.readline(); self.ask("qmp_capabilities")
    def ask(self, what, **a):
        self.f.write(json.dumps({"execute": what, "arguments": a}) + "\n"); self.f.flush()
        while True:
            l = self.f.readline()
            if not l: raise SystemExit("the machine has stopped")
            r = json.loads(l)
            if "return" in r or "error" in r: return r
    def key(self, k): self.ask("send-key", keys=[{"type": "qcode", "data": k}]); time.sleep(.2)
    def click(self, x, y):
        self.ask("input-send-event", events=[{"type": "abs", "data": {"axis": n, "value": int(v * 32767 / m)}} for n, v, m in (("x", x, W), ("y", y, H))]); time.sleep(.4)
        for d in (True, False): self.ask("input-send-event", events=[{"type": "btn", "data": {"button": "left", "down": d}}]); time.sleep(.12)
        self.ask("input-send-event", events=[{"type": "abs", "data": {"axis": n, "value": 300}} for n in "xy"])
    def look(self):
        """The picture on the screen: (w, h, rgb)"""
        f = os.path.join(self.dir, "s.ppm"); self.ask("screendump", filename=f); time.sleep(.3)
        b = open(f, "rb").read(); m = re.match(rb"P6\s+(\d+)\s+(\d+)\s+\d+\s", b)
        return int(m[1]), int(m[2]), b[m.end():]
    def stop(self): self.p.terminate(); self.p.wait()

def save(p, to):
    w, h, px = p; raw = b"".join(b"\0" + px[y * w * 3:(y + 1) * w * 3] for y in range(h)); part = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
    open(to, "wb").write(b"\x89PNG\r\n\x1a\n" + part(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + part(b"IDAT", zlib.compress(raw, 6)) + part(b"IEND", b""))
    return os.path.getsize(to)

def firmware():
    for f in ["/usr/share/ovmf/OVMF.fd", "/usr/share/OVMF/OVMF.fd", "/opt/homebrew/share/qemu/edk2-x86_64-code.fd", "/usr/share/qemu/edk2-x86_64-code.fd"]:
        if os.path.exists(f): return f
    sys.exit("there is no UEFI for the machine (ovmf)")

def main():
    a = sys.argv[1:]; bios = "--bios" in a; keep = a[a.index("--keep") + 1] if "--keep" in a else None
    iso, out = a[0], a[1]; os.makedirs(out, exist_ok=True); d = tempfile.mkdtemp(prefix="tryiso"); disk = keep or os.path.join(d, "disk"); n = [0]; slow = 1 if KVM else 6
    with open(disk, "wb") as f: f.truncate(30 << 30)
    uefi = None if bios else firmware(); drive = ["-drive", f"if=none,id=d,file={disk},format=raw,cache=unsafe", "-device", "ide-hd,drive=d,serial=try,bootindex=1" if bios else "nvme,drive=d,serial=try,bootindex=1"] # (a BIOS does not start from NVMe)
    def shot(m, name): n[0] += 1; p = m.look(); s = save(p, f"{out}/{n[0]:02}-{name}.png"); print(f"{n[0]:02} {name}: {s >> 10} KiB", flush=True); return p, s
    def there(m, name, least, secs):
        """Waits until there is more on the screen than a plain colour."""
        end = time.time() + secs
        while time.time() < end:
            time.sleep(3)
            if m.p.poll() is not None: sys.exit("the machine has stopped")
            p = m.look(); s = save(p, d + "/x.png")
            if s > least: time.sleep(4 * slow); return shot(m, name)
        shot(m, name); sys.exit(f"{name}: nothing to see after {secs} s")
    m = Machine(d, ["-drive", f"if=none,id=i,file={iso},format=raw,snapshot=on", "-device", "usb-storage,drive=i,removable=on,bootindex=0" if KVM else "ide-hd,drive=i,bootindex=0"] + drive, uefi)
    try:
        cx, cy = W / 2, H / 2; nxt = lambda: m.click(cx + 350 - 38 - 50, cy + 300 - 24 - 17)
        there(m, "language", 30000, 60 * slow); m.key("ret"); time.sleep(3 * slow); shot(m, "home")
        # the first line is "Install astraOS": the disk is empty
        m.click(cx, cy - 90); time.sleep(4 * slow); shot(m, "where"); nxt(); time.sleep(3 * slow); shot(m, "sure")
        m.click(cx - 350 + 38 + 9, cy + 218); time.sleep(slow); shot(m, "agreed"); nxt(); end = time.time() + 900 * slow
        # the button on the right comes back when it has ended, well or not
        def ended(p): w, _, px = p; o = (int(cy + 300 - 24 - 17) * w + int(cx + 350 - 38 - 8)) * 3; r, g, b = px[o:o + 3]; return r > 180 and g < 60 and b > 70
        time.sleep(5 * slow); k = 0
        while time.time() < end:
            p = m.look(); wrote = os.stat(disk).st_blocks * 512; k += 1
            if ended(p): break
            if k % 4 == 1: shot(m, "work"); print(f"   on the disk: {wrote >> 20} MiB", flush=True)
            time.sleep(5 * slow)
        shot(m, "end"); print(f"   on the disk: {wrote >> 20} MiB", flush=True)
        if wrote < 3 << 30: sys.exit("nothing was installed: look at the last picture")
    finally: m.stop()
    m = Machine(d, drive, uefi)
    try: there(m, "installed", 30000, 90 * slow); print("the installed disk starts")
    finally: m.stop(); shutil.rmtree(d, ignore_errors=True)
main()
