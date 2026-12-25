#!/usr/bin/env python3
"""Boot a real server of every claimed Minecraft version with the built jar and play on it.

verify_compat.py proves that a jar links. This proves that it loads, that its mixins apply
and that its behaviour works, in production conditions: the released jar, a real Fabric or
Paper server, and a scripted player that logs in over the network.

    smoke_server.py --repo .                          mod: every version in compat.json
    smoke_server.py --repo . --only 1.21.1,26.2       a subset
    smoke_server.py --repo . --plugin                 plugin: versions from plugin/build/compat.json
    smoke_server.py --repo . --only 1.21.1 --keep     keep the server directory for debugging

Per version: start the server, load every mixin target (Mixin's own audit), run
scripts/smoke_scenario.py from the repo if it exists, stop, then scan the log.

A scenario is a function `scenario(ctx)`; see the Context class for what it can use:

    def scenario(ctx):
        bot = ctx.join("Steve")
        ctx.command("setblock 0 -60 2 minecraft:stone")
        bot.dig(0, -60, 2)
        ctx.check(ctx.test_block(0, -60, 2, "minecraft:stone"), "stone is still there")

An optional `prepare(folder, platform, version)` in the same file runs before the server
starts, e.g. to place a config file written by an older release (platform: fabric or paper).

Servers run offline on 127.0.0.1 only. JDKs 17, 21 and 25 must be installed (macOS
java_home, or JAVA_HOME_<n>_X64 as on GitHub runners, or JAVA_HOME_<n>, or unpacked in
~/.cache/mc-compat/jdks/<n>). Paper 1.13-1.16.5 runs on JDK 8, which proves that a plugin
claiming those versions really is Java 8 bytecode.
"""
import argparse
import importlib.util
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_compat as vc  # noqa: E402

FABRIC_META = "https://meta.fabricmc.net/v2/versions"
PAPER_API = "https://fill.papermc.io/v3/projects/paper"
MC_DATA = "https://raw.githubusercontent.com/PrismarineJS/minecraft-data/master/data"

BAD = re.compile(
    r"NoSuchMethodError|NoSuchFieldError|NoClassDefFoundError|ClassNotFoundException|"
    r"AbstractMethodError|IncompatibleClassChangeError|IllegalAccessError|VerifyError|"
    r"UnsupportedClassVersionError|ExceptionInInitializerError|MixinApplyError|"
    r"MixinTransformerError|InvalidMixinException|InvalidInjectionException|"
    r"InvalidAccessorException|Mixin apply .*failed|Critical injection failure|"
    r"Encountered an unexpected exception|Exception ticking|Failed to start the minecraft server|"
    r"Could not load '?plugins|Error occurred while enabling|Could not pass event|"
    r"Incompatible mods found|SMOKE-AUDIT-FAILED")


# --------------------------------------------------------------------------- toolchain

def java_level(version):
    key = vc.version_key(version)
    if key >= (26,):
        return 25
    if key >= (1, 20, 5):
        return 21
    if key >= (1, 17):
        return 17
    return 8


def java_binary(level):
    for variable in (f"JAVA_HOME_{level}_X64", f"JAVA_HOME_{level}_ARM64", f"JAVA_HOME_{level}"):
        home = os.environ.get(variable)
        if home and Path(home, "bin", "java").exists():
            return Path(home, "bin", "java")
    for home in (vc.CACHE / "jdks" / str(level), vc.CACHE / "jdks" / str(level) / "Contents" / "Home"):
        if (home / "bin" / "java").exists():
            return home / "bin" / "java"
    if sys.platform == "darwin":
        wanted = "1.8" if level == 8 else str(level)
        found = subprocess.run(["/usr/libexec/java_home", "-F", "-v", wanted],
                               capture_output=True, text=True)
        if found.returncode == 0:
            path = Path(found.stdout.strip(), "bin", "java")
            shown = subprocess.run([path, "-version"], capture_output=True, text=True).stderr
            if re.search(rf'version "(1\.)?{level}[."]', shown):
                return path
    raise RuntimeError(f"JDK {level} not found; set JAVA_HOME_{level}")


def newest_loader():
    return next(v["version"] for v in json.loads(vc.fetch(f"{FABRIC_META}/loader")) if v["stable"])


def newest_kotlin():
    text = vc.fetch(f"{vc.FABRIC_MAVEN}net/fabricmc/fabric-language-kotlin/maven-metadata.xml").decode()
    return re.findall(r"<version>([^<]+)</version>", text)[-1]


def kotlin_jar(version):
    dest = vc.CACHE / "mods" / f"fabric-language-kotlin-{version}.jar"
    vc.fetch(f"{vc.FABRIC_MAVEN}net/fabricmc/fabric-language-kotlin/{version}/"
             f"fabric-language-kotlin-{version}.jar", dest)
    return dest


PROBE = """
package smoke;
public final class Probe implements net.fabricmc.api.ModInitializer {
    @Override public void onInitialize() {
        // Loads the target of every registered mixin, so one that does not apply fails now
        // instead of when a player first touches the class.
        try {
            org.spongepowered.asm.mixin.MixinEnvironment.getCurrentEnvironment().audit();
            System.out.println("SMOKE-AUDIT-OK");
        } catch (Throwable t) {
            System.out.println("SMOKE-AUDIT-FAILED " + t);
            t.printStackTrace(System.out);
        }
    }
}
"""


def probe_jar(server):
    """A tiny helper mod, compiled once against the loader found in a server directory."""
    dest = vc.CACHE / "mods" / "smoke-probe-1.jar"
    if dest.exists():
        return dest
    libraries = [str(p) for p in server.rglob("*.jar")
                 if "fabric-loader" in p.name or "sponge-mixin" in p.name]
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp, "smoke", "Probe.java")
        source.parent.mkdir()
        source.write_text(PROBE)
        subprocess.run([java_binary(17).with_name("javac"), "--release", "17", "-proc:none", "-cp",
                        os.pathsep.join(libraries), "-d", tmp, source], check=True)
        dest.parent.mkdir(parents=True, exist_ok=True)
        partial = dest.with_name(f"{uuid.uuid4().hex}.tmp")
        with zipfile.ZipFile(partial, "w") as jar:
            jar.write(Path(tmp, "smoke", "Probe.class"), "smoke/Probe.class")
            jar.writestr("fabric.mod.json", json.dumps({
                "schemaVersion": 1, "id": "smoke_probe", "version": "1", "environment": "*",
                "entrypoints": {"main": ["smoke.Probe"]}}))
        partial.replace(dest)
    return dest


def copy_tree(source, dest):
    # Copy-on-write on APFS makes a 100 MB server directory free; fall back elsewhere.
    if sys.platform == "darwin" and subprocess.run(["cp", "-Rc", source, dest]).returncode == 0:
        return
    shutil.copytree(source, dest, dirs_exist_ok=True, symlinks=True)


def base_server(version, loader):
    """A cached, already unpacked server directory (no worlds, no mods). Returns (dir, jar)."""
    if loader:
        folder = vc.CACHE / "servers" / f"fabric-{version}-{loader}"
        jar = "fabric-server.jar"
    else:
        folder = vc.CACHE / "servers" / f"paper-{version}"
        jar = "paper.jar"
    if (folder / ".ready").exists():
        return folder, jar
    shutil.rmtree(folder, ignore_errors=True)
    folder.mkdir(parents=True)
    if loader:
        installer = next(v["version"] for v in json.loads(vc.fetch(f"{FABRIC_META}/installer"))
                         if v["stable"])
        vc.fetch(f"{FABRIC_META}/loader/{version}/{loader}/{installer}/server/jar", folder / jar)
        meta = vc.version_json(version)["downloads"]["server"]
        server = vc.CACHE / "versions" / version / "server.jar"
        vc.fetch(meta["url"], server, meta["sha1"])
        shutil.copyfile(server, folder / "server.jar")
    else:
        builds = json.loads(vc.fetch(f"{PAPER_API}/versions/{version}/builds"))
        download = builds[0]["downloads"]["server:default"]
        vc.fetch(download["url"], folder / jar)
    # Without an accepted EULA the server unpacks everything and exits.
    subprocess.run([java_binary(java_level(version)), "-jar", jar, "nogui"], cwd=folder,
                   stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT,
                   timeout=600)
    for leftover in ("logs", "world", "eula.txt", "server.properties"):
        path = folder / leftover
        shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
    (folder / ".ready").touch()
    return folder, jar


# --------------------------------------------------------------------------- protocol

NAMES = {  # our name -> (Mojang report name, minecraft-data name)
    "keep_alive": ("keep_alive", "keep_alive"),
    "position": ("player_position", "position"),
    "kick": ("disconnect", "kick_disconnect"),
    "accept_position": ("accept_teleportation", "teleport_confirm"),
    "dig": ("player_action", "block_dig"),
    "use_on": ("use_item_on", "block_place"),
    "use": ("use_item", "use_item"),
    "interact": ("interact", "use_entity"),
    "attack": ("attack", None),
    "loaded": ("player_loaded", "player_loaded"),
    "respawn": ("client_command", "client_command"),
    "batch": ("chunk_batch_received", "chunk_batch_received"),
    "batch_done": ("chunk_batch_finished", "chunk_batch_finished"),
    "known_packs": ("select_known_packs", "select_known_packs"),
    "finish": ("finish_configuration", "finish_configuration"),
    "ping": ("ping", "ping"),
    "pong": ("pong", "pong"),
    "config_kick": ("disconnect", "disconnect"),
    "move": ("move_player_pos", "position"),
}


def packet_ids(version):
    """{(phase, direction): {our name: id}} for this version."""
    dest = vc.CACHE / "packets" / f"{version}.json"
    if dest.exists():
        raw = json.loads(dest.read_text())
        return {tuple(k.split("/")): v for k, v in raw.items()}
    out = {}
    if vc.version_key(version) >= (1, 21):  # the game can print its own packet table
        server = vc.CACHE / "versions" / version / "server.jar"
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([java_binary(java_level(version)),
                            "-DbundlerMainClass=net.minecraft.data.Main", "-jar", server,
                            "--reports", "--output", "out"], cwd=tmp, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            report = json.loads(Path(tmp, "out", "reports", "packets.json").read_text())
        for phase in ("configuration", "play"):
            for direction, key in (("in", "clientbound"), ("out", "serverbound")):
                table = report[phase][key]
                out[phase, direction] = {
                    ours: table[f"minecraft:{names[0]}"]["protocol_id"]
                    for ours, names in NAMES.items() if f"minecraft:{names[0]}" in table}
    else:
        paths = json.loads(vc.fetch(f"{MC_DATA}/dataPaths.json", vc.CACHE / "packets" / "paths.json"))
        folder = paths["pc"].get(version, {}).get("protocol") or {
            "1.14.2": "pc/1.14.1", "1.18.1": "pc/1.18", "1.19.1": "pc/1.19.2"}[version]
        data = json.loads(vc.fetch(f"{MC_DATA}/{folder}/protocol.json"))
        for phase in ("configuration", "play"):
            for direction, key in (("in", "toClient"), ("out", "toServer")):
                if phase not in data:
                    continue
                mappings = data[phase][key]["types"]["packet"][1][0]["type"][1]["mappings"]
                by_name = {name: int(number, 16) for number, name in mappings.items()}
                out[phase, direction] = {ours: by_name[names[1]] for ours, names in NAMES.items()
                                         if names[1] in by_name}
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(json.dumps({"/".join(k): v for k, v in out.items()}))
    return out


FULL_ACCEPT = 777  # protocol number of 26.3
SNEAK_FLAG = 735  # 1.16: interact packets end with "is sneaking"


def varint(value):
    value &= 0xFFFFFFFF
    out = b""
    while True:
        byte = value & 0x7F
        value >>= 7
        out += bytes([byte | (0x80 if value else 0)])
        if not value:
            return out


def read_varint(data, pos):
    result = shift = 0
    while True:
        byte = data[pos]
        pos += 1
        result |= (byte & 0x7F) << shift
        if not byte & 0x80:
            return result, pos
        shift += 7


def string(text):
    raw = text.encode()
    return varint(len(raw)) + raw


def block_pos(x, y, z):
    return struct.pack(">Q", ((x & 0x3FFFFFF) << 38) | ((z & 0x3FFFFFF) << 12) | (y & 0xFFF))


def offline_uuid(name):
    import hashlib
    digest = bytearray(hashlib.md5(f"OfflinePlayer:{name}".encode()).digest())
    digest[6] = digest[6] & 0x0F | 0x30
    digest[8] = digest[8] & 0x3F | 0x80
    return bytes(digest)


class Bot:
    """A minimal network player. It logs in, stays connected and performs single actions."""

    def __init__(self, port, protocol, ids, name):
        self.name, self.protocol, self.ids = name, protocol, ids
        self.phase, self.joined, self.kicked = "login", threading.Event(), None
        self.done = threading.Event()  # joined or kicked, whichever comes first
        self.entity_ids, self.sequence, self.lock = {}, 0, threading.Lock()
        self.watch = {}
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=30)
        host = string("127.0.0.1")
        self.send(0, varint(protocol) + host + struct.pack(">H", port) + varint(2))
        payload = string(name)
        if protocol == 759:
            payload += b"\0"
        elif protocol == 760:
            payload += b"\0" + b"\0"
        elif 761 <= protocol < 764:
            payload += b"\0"
        elif protocol >= 764:
            payload += offline_uuid(name)
        self.send(0, payload)
        threading.Thread(target=self.loop, daemon=True).start()

    def send(self, packet, payload=b""):
        body = varint(packet) + payload
        with self.lock:
            self.sock.sendall(varint(len(body)) + body)

    def out(self, name, payload=b""):
        self.send(self.ids[self.phase, "out"][name], payload)

    def loop(self):
        buffer = b""
        try:
            while True:
                chunk = self.sock.recv(1 << 16)
                if not chunk:
                    break
                buffer += chunk
                while True:
                    try:
                        length, pos = read_varint(buffer, 0)
                    except IndexError:
                        break
                    if len(buffer) < pos + length:
                        break
                    packet, buffer = buffer[pos:pos + length], buffer[pos + length:]
                    number, start = read_varint(packet, 0)
                    self.handle(number, packet[start:])
        except OSError:
            pass
        finally:
            if self.kicked is None:
                self.kicked = "connection closed"
            self.done.set()

    def kick(self, data):
        self.kicked = data.decode("utf-8", "replace")
        self.done.set()

    def handle(self, number, data):
        if self.phase == "login":
            if number == 0:
                self.kick(data)
            elif number == 1:
                self.kick(b"server wants encryption: online-mode is on")
            elif number == 2:
                if self.protocol >= 764:
                    self.send(3)
                    self.phase = "configuration"
                else:
                    self.enter_play()
            elif number == 4:  # plugin query: answer "not understood"
                message, _ = read_varint(data, 0)
                self.send(2, varint(message) + b"\0")
            elif number == 6:  # 26.4+: login options have to be acknowledged
                self.send(5)
            return
        table = self.ids[self.phase, "in"]
        if number == table.get("keep_alive"):
            self.out("keep_alive", data[:8])
        elif number == table.get("ping"):
            self.out("pong", data[:4])
        elif self.phase == "configuration":
            if number == table.get("known_packs"):
                self.out("known_packs", data)  # claim to know them all: no registry dump
            elif number == table["finish"]:
                self.out("finish")
                self.enter_play()
            elif number == table.get("config_kick"):
                self.kick(data)
        else:
            if number == table.get("kick"):
                self.kick(data)
            elif number == table.get("batch_done"):
                self.out("batch", struct.pack(">f", 20.0))
            elif number == table["position"]:
                if self.protocol >= 768:
                    teleport, at = read_varint(data, 0)
                else:
                    teleport, _ = read_varint(data, 33)  # after x y z yaw pitch flags
                answer = varint(teleport)
                if self.protocol >= FULL_ACCEPT:  # 26.3+: position and rotation are echoed
                    answer += data[at:at + 24] + data[at + 48:at + 56]
                self.out("accept_position", answer)
                if not self.joined.is_set():
                    if "loaded" in self.ids["play", "out"]:
                        self.out("loaded")
                    self.joined.set()
                    self.done.set()
            for key, entity in list(self.watch.items()):
                at = data.find(entity)  # spawn packet: entity id, then uuid
                if 0 < at <= 5 and key not in self.entity_ids:
                    self.entity_ids[key] = read_varint(data, 0)[0]

    def enter_play(self):
        self.phase = "play"

    # actions ----------------------------------------------------------------------

    def next_sequence(self):
        if self.protocol < 759:
            return b""
        self.sequence += 1
        return varint(self.sequence)

    def dig(self, x, y, z, face=1):
        """Start breaking a block (a punch)."""
        self.out("dig", varint(0) + block_pos(x, y, z) + bytes([face]) + self.next_sequence())

    def use_on(self, x, y, z, face=1, hand=0):
        """Right-click a block with the held item."""
        self.out("use_on", varint(hand) + block_pos(x, y, z) + varint(face)
                 + struct.pack(">fff", 0.5, 0.5, 0.5) + b"\0"
                 + (b"\0" if self.protocol >= 768 else b"") + self.next_sequence())

    def use(self, hand=0):
        """Right-click the air with the held item."""
        self.out("use", varint(hand) + self.next_sequence()
                 + (struct.pack(">ff", 0, 0) if self.protocol >= 767 else b""))

    def track(self, entity_uuid):
        """Remember an entity by UUID; call before it is summoned near the bot."""
        self.watch[entity_uuid] = uuid.UUID(entity_uuid).bytes

    def entity(self, entity_uuid, timeout=10):
        end = time.time() + timeout
        while entity_uuid not in self.entity_ids:
            if self.kicked:
                raise RuntimeError(f"{self.name} was disconnected: {self.kicked}")
            if time.time() > end:
                raise RuntimeError(f"{self.name} never saw entity {entity_uuid}")
            time.sleep(0.05)
        return self.entity_ids[entity_uuid]

    def attack(self, entity_uuid):
        """Left-click an entity (a player's uuid is Context.player_uuid(name))."""
        entity = varint(self.entity(entity_uuid))
        if "attack" in self.ids["play", "out"]:
            self.out("attack", entity)
        else:
            self.out("interact", entity + varint(1) + (b"\0" if self.protocol >= SNEAK_FLAG else b""))

    def interact(self, entity_uuid, hand=0, sneaking=False):
        """Right-click an entity, the way a real client does it."""
        entity = varint(self.entity(entity_uuid))
        sneak = bytes([sneaking]) if self.protocol >= SNEAK_FLAG else b""
        if "attack" in self.ids["play", "out"]:
            self.out("interact", entity + varint(hand) + b"\0" + sneak)
        else:
            self.out("interact", entity + varint(2) + struct.pack(">fff", 0, 0, 0)
                     + varint(hand) + sneak)
            self.out("interact", entity + varint(0) + varint(hand) + sneak)

    def respawn(self):
        self.out("respawn", varint(0))

    def leave(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


# --------------------------------------------------------------------------- one run

class Failure(Exception):
    pass


class Context:
    """What a scenario works with."""

    def __init__(self, version, folder, port, process, platform):
        self.version, self.key = version, vc.version_key(version)
        self.folder, self.port, self.platform = Path(folder), port, platform  # "fabric"/"paper"
        self.process, self.lines, self.markers = process, [], 0
        self.bots, self.failures = [], []
        self.arrived = threading.Condition()
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            with self.arrived:
                self.lines.append(line.rstrip("\n"))
                self.arrived.notify_all()
        with self.arrived:
            self.arrived.notify_all()

    def wait_for(self, pattern, timeout=30, start=0):
        """Wait until a log line matches; returns its index."""
        regex, end = re.compile(pattern), time.time() + timeout
        with self.arrived:
            while True:
                for index in range(start, len(self.lines)):
                    if regex.search(self.lines[index]):
                        return index
                start = len(self.lines)
                if self.process.poll() is not None:
                    raise Failure(f"server exited ({self.process.returncode}) while waiting "
                                  f"for /{pattern}/")
                if not self.arrived.wait(max(0.0, end - time.time())) and time.time() >= end:
                    raise Failure(f"timed out after {timeout}s waiting for /{pattern}/")

    def command(self, text):
        """Run a console command; returns the log lines it produced."""
        start = len(self.lines)
        self.markers += 1
        marker = f"smoke-sync-{self.markers}-"
        self.process.stdin.write(f"{text}\nsay {marker}\n")
        self.process.stdin.flush()
        return self.lines[start:self.wait_for(re.escape(marker), start=start)]

    def ticks(self, count):
        """Let the game run for a number of ticks."""
        time.sleep(count / 20)
        self.command("list")

    def check(self, condition, what):
        if not condition:
            self.failures.append(what)

    def eventually(self, probe, what, timeout=5):
        """Check a condition that becomes true a few ticks later."""
        end = time.time() + timeout
        while time.time() < end:
            if probe():
                return True
            time.sleep(0.1)
        self.failures.append(what)
        return False

    def test(self, condition):
        """`execute if <condition>` as a boolean."""
        output = "\n".join(self.command(f"execute if {condition}"))
        if "Test passed" in output:
            return True
        if "Test failed" in output:
            return False
        raise Failure(f"cannot evaluate: execute if {condition}\n{output}")

    def test_block(self, x, y, z, block):
        return self.test(f"block {x} {y} {z} {block}")

    @staticmethod
    def player_uuid(name):
        return str(uuid.UUID(bytes=offline_uuid(name)))

    def connect(self, name):
        """Try to log in. Returns a Bot whose .kicked is None if it got into the world."""
        bot = Bot(self.port, self.protocol(), packet_ids(self.version), name)
        self.bots.append(bot)
        if not bot.done.wait(40):
            raise Failure(f"{name} got stuck in the {bot.phase} phase")
        return bot

    def join(self, name):
        """Log in and fail the run if the server refuses."""
        bot = self.connect(name)
        if not bot.joined.is_set():
            raise Failure(f"{name} could not join: {bot.kicked}")
        self.ticks(20)  # let the surrounding chunks arrive, or entities in them stay invisible
        return bot

    def protocol(self):
        if self.key < (1, 14):  # these jars do not say
            paths = json.loads(vc.fetch(f"{MC_DATA}/dataPaths.json",
                                        vc.CACHE / "packets" / "paths.json"))
            folder = paths["pc"][self.version]["version"]
            return json.loads(vc.fetch(f"{MC_DATA}/{folder}/version.json"))["version"]
        with zipfile.ZipFile(vc.CACHE / "versions" / self.version / "server.jar") as jar:
            return json.loads(jar.read("version.json"))["protocol_version"]


def default_scenario(ctx):
    ctx.join("Smoke")
    ctx.ticks(10)


def load_scenario(repo):
    path = Path(repo, "scripts", "smoke_scenario.py")
    if not path.exists():
        return default_scenario, None
    spec = importlib.util.spec_from_file_location("smoke_scenario", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.scenario, getattr(module, "prepare", None)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def run(version, jar, scenario, prepare, options):
    started = time.time()
    failures, context, process = [], None, None
    folder = Path(tempfile.mkdtemp(prefix=f"smoke-{version}-"))
    try:
        plugin = options.plugin
        base, launcher = base_server(version, None if plugin else options.loader)
        copy_tree(f"{base}/.", folder)
        if vc.version_key(version) >= (1, 14):
            meta = vc.version_json(version)["downloads"]["server"]
            vc.fetch(meta["url"], vc.CACHE / "versions" / version / "server.jar", meta["sha1"])
        port = free_port()
        (folder / "eula.txt").write_text("eula=true\n")
        (folder / "server.properties").write_text("\n".join([
            "online-mode=false", "server-ip=127.0.0.1", f"server-port={port}",
            "level-type=flat", "generate-structures=false", "spawn-protection=0",
            "network-compression-threshold=-1", "view-distance=3", "simulation-distance=3",
            "difficulty=normal", "gamemode=survival", "enable-status=true", "sync-chunk-writes=false",
            "spawn-monsters=false", "spawn-animals=false", "max-tick-time=-1",
            "enforce-secure-profile=false",
            "white-list=false", ""]))
        mods = folder / ("plugins" if plugin else "mods")
        mods.mkdir(exist_ok=True)
        extra = []
        if not plugin:
            api = vc.fabric_api_jar(version)
            with zipfile.ZipFile(api) as nested:
                has_modules = any(n.startswith("META-INF/jars/") for n in nested.namelist())
            extra = [api] if has_modules else [api, *vc.fabric_api_modules(api)]
            extra += [kotlin_jar(options.kotlin), probe_jar(base)]
        for item in [Path(jar), *extra, *map(Path, options.add)]:
            shutil.copyfile(item, mods / item.name)

        if prepare:
            prepare(folder, "paper" if plugin else "fabric", version)

        command = [java_binary(java_level(version)), "-Xmx1536M", "-XX:+UseSerialGC",
                   "-Dcom.mojang.eula.agree=true", "-DIReallyKnowWhatIAmDoingISwear=true",
                   "-Dpaper.disableWatchdog=true",
                   "-DPaper.IgnoreJavaVersion=true",  # Paper 1.17 refuses the Java 17 it can run on
                   "-jar", launcher, "nogui"]
        process = subprocess.Popen(command, cwd=folder, stdin=subprocess.PIPE, text=True,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   encoding="utf-8", errors="replace")
        context = Context(version, folder, port, process, "paper" if plugin else "fabric")
        context.wait_for(r"Done \([\d.,]+s\)!", timeout=240)
        context.command("list")  # "Done" is printed before the first tick; wait for the loop
        for rule in ("doDaylightCycle", "doWeatherCycle", "sendCommandFeedback true"):
            if vc.version_key(version) < (1, 21, 11):
                context.command(f"gamerule {rule if ' ' in rule else rule + ' false'}")
        scenario(context)
        failures += context.failures
        for bot in context.bots:
            bot.leave()
        process.stdin.write("stop\n")
        process.stdin.flush()
        if process.wait(60) != 0:
            failures.append(f"server exited with code {process.returncode}")
        if not plugin and not any("SMOKE-AUDIT-OK" in line for line in context.lines):
            failures.append("the mixin audit did not finish")
    except Exception as error:  # noqa: BLE001 - every problem is a failed run
        failures.append(str(error) if isinstance(error, Failure) else traceback.format_exc())
        if context:
            failures = context.failures + failures
    finally:
        if process and process.poll() is None:
            process.kill()
            process.wait()
    lines = context.lines if context else []
    for index, line in enumerate(lines):
        own = options.package in line and re.match(r"\s*at ", line)
        if BAD.search(line) or own:
            failures.append("log: " + " | ".join(x.strip()[:220] for x in lines[index:index + 4]))
            break
    log = Path(options.logs, f"{version}{'-plugin' if options.plugin else ''}.log")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("\n".join(lines) + "\n")
    if options.keep:
        print(f"  kept {folder}")
    else:
        shutil.rmtree(folder, ignore_errors=True)
    return version, failures, time.time() - started, log


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--repo", default=".")
    parser.add_argument("--plugin", action="store_true", help="test plugin/build/compat.json on Paper")
    parser.add_argument("--only", help="comma-separated versions")
    parser.add_argument("--jobs", type=int, default=min(6, max(1, (os.cpu_count() or 2) // 3)))
    parser.add_argument("--loader", help="Fabric Loader version (default: newest stable)")
    parser.add_argument("--kotlin", help="fabric-language-kotlin version (default: newest)")
    parser.add_argument("--add", action="append", default=[], help="extra mod or plugin jar")
    parser.add_argument("--package", default="online.slavok", help="package whose stack traces fail a run")
    parser.add_argument("--keep", action="store_true", help="keep the server directories")
    options = parser.parse_args()
    options.logs = Path(options.repo, "build", "smoke")
    if not options.plugin:
        options.loader = options.loader or newest_loader()
        options.kotlin = options.kotlin or newest_kotlin()

    pattern = "plugin/build/compat.json" if options.plugin else "versions/*/build/compat.json"
    only = set(options.only.split(",")) if options.only else None
    work = [(version, entry["jar"]) for manifest in Path(options.repo).glob(pattern)
            for entry in [json.loads(manifest.read_text())] for version in entry["minecraft"]
            if only is None or version in only]
    work.sort(key=lambda item: vc.version_key(item[0]))
    if not work or only and only - {v for v, _ in work}:
        sys.exit(f"nothing to test, or an --only version is not claimed ({pattern})")
    scenario, prepare = load_scenario(options.repo)
    failed = []
    print(f"{len(work)} servers, {options.jobs} at a time"
          + ("" if options.plugin else f", loader {options.loader}, kotlin {options.kotlin}"))
    with ThreadPoolExecutor(options.jobs) as pool:
        for version, failures, seconds, log in pool.map(
                lambda item: run(item[0], item[1], scenario, prepare, options), work):
            print(f"  {'FAIL' if failures else 'ok  '} {version:8} {seconds:5.0f}s", flush=True)
            for failure in failures:
                print("         " + failure.replace("\n", "\n         "))
            if failures:
                failed.append(version)
                print(f"         log: {log}")
    print("RESULT: " + (f"FAILED on {', '.join(failed)}" if failed else "all servers passed"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
