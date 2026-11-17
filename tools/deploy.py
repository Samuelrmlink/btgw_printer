#!/usr/bin/env python3
"""Upload the web app and PEX modules for one mode to a board.

  tools/deploy.py standalone --base http://192.168.8.1 [--sync]
  tools/deploy.py companion  --base http://192.168.8.1
  tools/deploy.py companion  --base http://10.255.255.23 --target sd

Builds dist/<mode>/ (tools/make_dist.py) and PUTs every .gz to /api/fs/
(the board's LittleFS), then writes printer/mode.json, which tells the app
whether to show the "BTGW" switch button.

On LittleFS (--target flash, the default) the modules named by --pex are
copied to pex/<name>.<arch>.pex from build/drivers/pex/. <arch> is the
board's (pex.list: m0p on a Pico W, m33 on a Pico 2) unless --arch is set.
printer/app.json lists the modules this firmware can run, and those are
pex.install'd from LittleFS so the app can pex.load them by name. A driver
whose transport the firmware lacks (sys.info "transports": classic, or le
for the BLE drivers) is still copied, and left uninstalled so its RW is not
reserved. printer_hub is always installed. Nothing is pex.load'd or started:
the app does that when the page opens.

--target sd puts the app on the micro SD card instead (PUT /api/sd/files/),
under --sd-dir (default apps/printer), with mode.json beside it. The files
stay gzipped, as on flash; the board's GET /sd/<path> route serves <path>.gz
with Content-Encoding: gzip and <dir>/index.html for a folder. The app opens
at --sd-url (default /sd/<sd-dir>/). Files of ours left over in that folder
are deleted. The modules are copied to <sd-dir>/pex/ for installing later;
nothing is pex.install'd, and nothing is written outside --sd-dir.
"""
import argparse, json, os, subprocess, sys, time, urllib.error, urllib.parse, urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEEP = ("printer/labels/", "printer/var/")
# models.json says "ble"; sys.info lists the LE transport as "le".
TRANSPORT_ON_BOARD = {"ble": "le", "classic": "classic"}


def req(method, url, data=None, timeout=30):
    r = urllib.request.Request(url, data=data, method=method)
    if data is not None:
        r.add_header("Content-Type", "application/octet-stream")
    with urllib.request.urlopen(r, timeout=timeout) as resp:
        body = resp.read()
    try:
        return json.loads(body or b"{}")
    except ValueError:
        return body


def enc(path):
    return "/".join(urllib.parse.quote(p) for p in path.split("/"))


def remote_gz(base, d=""):
    """Every .gz under d on the board's flash."""
    try:
        r = req("GET", "%s/api/fs/%s" % (base, enc(d) + "/" if d else ""))
    except urllib.error.HTTPError:
        return []
    out = []
    for f in r.get("files", []):
        p = (d + "/" if d else "") + f["name"]
        if f.get("dir"):
            if p in ("cfg", "sd", "pex", "staged") or (p + "/").startswith(KEEP):
                continue
            out += remote_gz(base, p)
        elif p.endswith(".gz"):
            out.append(p)
    return out


def put(base, target, rel, data, dry):
    api = "api/sd/files" if target == "sd" else "api/fs"
    print("PUT", ("sd:/" if target == "sd" else "") + rel, "(%d B)" % len(data))
    if dry:
        return
    for attempt in range(3):
        try:
            req("PUT", "%s/%s/%s" % (base, api, enc(rel)), data)
            return
        except urllib.error.HTTPError:
            raise                     # the board answered: retrying won't help
        except (urllib.error.URLError, OSError) as e:
            if attempt == 2:
                raise
            print("  retry (%s)" % e)


def manifest(pex, arch):
    """app.json beside the app. The parent reads "label" (its toolbar button,
    from the card copy); the other keys are ours and ignored by the parent.
    The app reads "pex" to know which driver modules to load."""
    with open(os.path.join(ROOT, "package.json")) as f:
        version = json.load(f).get("version", "0")
    return json.dumps({
        "label": "Printer", "name": "Label printer", "version": version,
        "description": "Design and print labels on Bluetooth label printers",
        "entry": "index.html", "icon": "icon.svg",
        "pex": [{"name": n, "file": "pex/%s.%s.pex" % (n, arch)} for n in pex]}, indent=1).encode()


def pex_names(arg):
    return [n for n in arg.split(",") if n]


def pex_bytes(name, arch):
    src = os.path.join(ROOT, "build", "drivers", "pex", "%s.%s.pex" % (name, arch))
    if not os.path.exists(src):
        sys.exit("%s not built: run tools/build.py drivers" % src)
    with open(src, "rb") as f:
        return f.read()


def driver_transports():
    """driver name -> set of transports in web/presets/models.json."""
    with open(os.path.join(ROOT, "web", "presets", "models.json")) as f:
        doc = json.load(f)
    out = {}
    for d in doc.get("drivers", []):
        kinds = set()
        for m in d.get("models") or []:
            if m.get("transport"):
                kinds.add(m["transport"])
        out[d["driver"]] = kinds
    return out


def installs_on(name, transports, by_driver):
    """True when this module should be pex.install'd for these sys.info transports.

    printer_hub is not a radio driver. A driver is installed only when the
    firmware has its transport, so a Classic module is not reserved in the RW
    area of a BLE-only board.
    """
    kinds = by_driver.get(name)
    if kinds is None:
        return True   # printer_hub, and anything the manifest does not describe
    if kinds == {"none"}:
        return False
    have = set(transports)
    return any(TRANSPORT_ON_BOARD.get(k) in have for k in kinds)


def remote_sd(base, d):
    """Every file under d on the card (d is the app's own folder)."""
    try:
        r = req("GET", "%s/api/sd/files/%s" % (base, enc(d)))
    except urllib.error.HTTPError:
        return []
    out = []
    for f in r.get("files", []) if isinstance(r, dict) else []:
        p = d + "/" + f["name"]
        out += remote_sd(base, p) if f.get("dir") else [p]
    return out


def remote_pex_files(base):
    try:
        r = req("GET", "%s/api/fs/pex/" % base)
    except urllib.error.HTTPError:
        return []
    if not isinstance(r, dict):
        return []
    return [f["name"] for f in r.get("files", []) if not f.get("dir")]


class Board:
    """One websocket to the gateway. Closed by the caller; a slot left open
    waits out the keepalive."""

    def __init__(self, base):
        u = urllib.parse.urlparse(base)
        if u.scheme not in ("http", ""):
            sys.exit("the board URL must be http:// (got %s)" % base)
        wsapi = os.path.join(ROOT, "btgw", "tools", "wsapi.py")
        if not os.path.exists(wsapi):
            sys.exit("btgw/ is empty: run git submodule update --init")
        sys.path.insert(0, os.path.dirname(wsapi))
        from wsapi import WS
        self.ws = WS(u.hostname, u.port or 80)
        self.n = 0

    def call(self, op, params=None, timeout=30):
        self.n += 1
        i = self.n
        self.ws.send({"id": i, "op": op, "params": params or {}})
        end = time.time() + timeout
        while True:
            left = end - time.time()
            if left <= 0:
                sys.exit("no reply to %s" % op)
            raw = self.ws.recv(timeout=left)
            if raw is None:
                sys.exit("no reply to %s" % op)
            if not raw.startswith("{"):
                continue
            msg = json.loads(raw)
            if msg.get("id") == i:
                return msg

    def close(self):
        self.ws.close()


def board_facts(base):
    """(arch, transports) from pex.list and sys.info."""
    b = Board(base)
    try:
        listed = b.call("pex.list")
        info = b.call("sys.info")
    finally:
        b.close()
    if not listed.get("ok"):
        sys.exit("pex.list: %s" % listed.get("error"))
    if not info.get("ok"):
        sys.exit("sys.info: %s" % info.get("error"))
    arch = (listed.get("result") or {}).get("arch")
    transports = (info.get("result") or {}).get("transports") or []
    if arch not in ("m0p", "m33"):
        sys.exit("pex.list arch is %r, want m0p or m33" % arch)
    return arch, transports


def install_modules(base, names, arch, dry):
    if dry:
        for n in names:
            print("pex.install", "pex/%s.%s.pex" % (n, arch))
        return
    b = Board(base)
    try:
        for n in names:
            path = "pex/%s.%s.pex" % (n, arch)
            msg = b.call("pex.install", {"path": path}, timeout=60)
            if not msg.get("ok"):
                err = msg.get("error") or {}
                # A module that is loaded from its installed copy refuses a
                # new build until it is unloaded. The same build is already
                # installed and does not get here.
                if err.get("code") == "busy":
                    print("  %s is in use; stop and unload, then install" % n)
                    b.call("pex.stop", {"name": n})
                    gone = b.call("pex.unload", {"name": n})
                    if not gone.get("ok"):
                        sys.exit("pex.unload %s: %s" % (n, gone.get("error")))
                    msg = b.call("pex.install", {"path": path}, timeout=60)
            if not msg.get("ok"):
                sys.exit("pex.install %s: %s" % (n, msg.get("error")))
            r = msg.get("result") or {}
            print("pex.install %s (%s, %d B, xip_ready=%s)" %
                  (n, r.get("model", "?"), r.get("size", 0), r.get("xip_ready")))
    finally:
        b.close()


def deploy_sd(base, mode, local, data, mode_json, pex, arch, sd_dir, sd_url, dry):
    sent = set()
    for rel in sorted(local):
        if rel.startswith("printer/"):
            name, body = rel[len("printer/"):], data(rel)
            put(base, "sd", sd_dir + "/" + name, body, dry)
            sent.add(sd_dir + "/" + name)
    put(base, "sd", sd_dir + "/mode.json", mode_json, dry)
    sent.add(sd_dir + "/mode.json")
    # The app's registration and parts for the parent (R12): manifest,
    # icon and its modules. Installing them is a separate step.
    extra = {"app.json": manifest(pex, arch)}
    with open(os.path.join(ROOT, "ext", "app-icon.svg"), "rb") as f:
        extra["icon.svg"] = f.read()
    for n in pex:
        extra["pex/%s.%s.pex" % (n, arch)] = pex_bytes(n, arch)
    for name, body in sorted(extra.items()):
        put(base, "sd", sd_dir + "/" + name, body, dry)
        sent.add(sd_dir + "/" + name)
    for p in remote_sd(base, sd_dir):
        if p not in sent:
            print("DELETE sd:/" + p)
            if not dry:
                req("DELETE", "%s/api/sd/files/%s" % (base, enc(p)))
    if mode == "standalone":
        print("  note: the root redirect (index.html.gz) is not written with --target sd; "
              "open %s directly" % sd_url)
    print("done: %s%s" % (base, sd_url))


def deploy_flash(base, local, data, mode_json, pex, arch, transports, sync, dry):
    for rel in sorted(local):
        put(base, "flash", rel, data(rel), dry)
    put(base, "flash", "printer/mode.json", mode_json, dry)
    if sync:
        have = set(local)
        stale = [p for p in remote_gz(base, "printer") if p not in have]
        for p in stale:
            print("DELETE", p)
            if not dry:
                req("DELETE", "%s/api/fs/%s" % (base, enc(p)))
    if not pex:
        print("done: %s/printer/" % base)
        return
    by_driver = driver_transports()
    install = [n for n in pex if installs_on(n, transports, by_driver)]
    print("board arch %s, transports %s" % (arch, ",".join(transports) or "(none)"))
    sent = set()
    for n in pex:
        rel = "pex/%s.%s.pex" % (n, arch)
        put(base, "flash", rel, pex_bytes(n, arch), dry)
        sent.add(rel)
        if n not in install:
            kinds = by_driver.get(n) or set()
            print("  %s copied, not installed (needs %s)" % (n, ",".join(sorted(kinds)) or "nothing"))
    # Drop a previous arch's copy of our modules. Leave anyone else's files in pex/.
    ours = set(pex)
    for name in remote_pex_files(base):
        rel = "pex/" + name
        if rel in sent:
            continue
        stem, dot, suffix = name.rpartition(".")
        mod, dot2, old_arch = stem.rpartition(".")
        if dot == "." and dot2 == "." and suffix == "pex" and old_arch in ("m0p", "m33") and mod in ours:
            print("DELETE", rel)
            if not dry:
                req("DELETE", "%s/api/fs/%s" % (base, enc(rel)))
    put(base, "flash", "printer/app.json", manifest(install, arch), dry)
    install_modules(base, install, arch, dry)
    print("done: %s/printer/" % base)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("mode", choices=("companion", "standalone"))
    ap.add_argument("--base", default="http://192.168.8.1", help="the board's URL")
    ap.add_argument("--sync", action="store_true", help="standalone only: delete the app's stale files")
    ap.add_argument("--target", choices=("flash", "sd"), default="flash",
                    help="flash: LittleFS via /api/fs/ (default); sd: the micro SD card")
    ap.add_argument("--sd-dir", default="apps/printer", help="--target sd: the app's folder on the card")
    ap.add_argument("--sd-url", help="--target sd: the URL the board serves it at (default /sd/<sd-dir>/)")
    ap.add_argument("--pex", default="printer_hub,nelko_tspl,nelko_ble,nelko_pl70e,phomemo_d30",
                    help="modules to copy (from build/drivers/pex/) and list for the app. "
                         "'' for none. printer_hub first: the app starts it; "
                         "it loads a driver only when a printer of that driver is scanned for or connected")
    ap.add_argument("--arch", choices=("m0p", "m33"),
                    help="PEX file arch (default: the board's on LittleFS, m33 for --target sd)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    sys.stdout.reconfigure(line_buffering=True)   # keep warnings in order when piped
    if a.sync and a.target == "sd":
        sys.exit("--sync is for --target flash only")
    sd_dir = a.sd_dir.strip("/")
    sd_url = a.sd_url or "/sd/%s/" % sd_dir
    if a.sync and a.mode != "standalone":
        sys.exit("--sync is refused in companion mode: it would delete the parent UI's files")
    base = a.base.rstrip("/")
    pex = pex_names(a.pex)
    if a.target == "flash" and pex:
        detected, transports = board_facts(base)
        arch = a.arch or detected
    else:
        arch, transports = a.arch or "m33", []
    subprocess.check_call([sys.executable, os.path.join(ROOT, "tools", "make_dist.py"), a.mode])
    dist = os.path.join(ROOT, "dist", a.mode)
    local = []
    for dirpath, _, files in os.walk(dist):
        for n in sorted(files):
            local.append(os.path.relpath(os.path.join(dirpath, n), dist).replace(os.sep, "/"))

    def data(rel):
        with open(os.path.join(dist, rel), "rb") as f:
            return f.read()

    mode_json = json.dumps({"mode": a.mode}).encode()
    if a.target == "sd":
        deploy_sd(base, a.mode, local, data, mode_json, pex, arch, sd_dir, sd_url, a.dry_run)
        return
    deploy_flash(base, local, data, mode_json, pex, arch, transports, a.sync, a.dry_run)


if __name__ == "__main__":
    main()
