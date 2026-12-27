#!/usr/bin/env python3
"""Prove that a built Fabric mod jar links against every Minecraft version it claims.

A jar is compiled against ONE Minecraft version but declares a whole band of patches.
This resolves every reference in the jar against the REAL game files of each claimed
version, so a member that moved, changed its signature or disappeared is found here and
not as a NoSuchMethodError on somebody's server.

    verify_compat.py --repo .                 every node (reads versions/*/build/compat.json)
    verify_compat.py some.jar 1.21 1.21.1     one jar against the listed versions

compat.json is written by the build (see writeCompatManifest in the skill's templates):
    {"jar": "<absolute path>", "anchor": "1.21.1", "minecraft": ["1.21", "1.21.1"]}

What is checked, for every class in the jar:
  * classes, methods, constructors and fields, by name AND descriptor, walking supertypes;
  * the same for the game's libraries (authlib, brigadier, datafixerupper, ...), which are
    not obfuscated and therefore invisible to a check that only compares intermediary ids;
  * the same for Fabric API, using the newest build published for that version;
  * lambdas and method references that implement a game interface;
  * methods that override a game method on the anchor but would override nothing (or leave
    an abstract method unimplemented) on another claimed version;
  * mixin targets: @Mixin classes, @Shadow, @Accessor/@Invoker, injector `method`, @At `target`.

What it cannot see: whether an injection point still occurs inside the target method, and
any change of behaviour. Boot a real server for that (smoke_server.py).

Nothing is skipped silently: a version whose files cannot be downloaded is a failure.
Only the Python standard library is needed; no JDK. Downloads are cached in
~/.cache/mc-compat (override with MC_COMPAT_CACHE).
"""
import argparse
import hashlib
import io
import json
import os
import pickle
import re
import ssl
import struct
import sys
import urllib.error
import urllib.request
import uuid
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

CACHE = Path(os.environ.get("MC_COMPAT_CACHE", Path.home() / ".cache" / "mc-compat"))
MANIFEST = "https://piston-meta.mojang.com/mc/game/version_manifest_v2.json"
FABRIC_MAVEN = "https://maven.fabricmc.net/"
INDEX_FORMAT = 4  # bump when the parsed class layout changes

ACC_ABSTRACT = 0x0400
ACC_INTERFACE = 0x0200
ACC_STATIC = 0x0008
ACC_PRIVATE = 0x0002

# Packages this tool is responsible for. Anything else (JDK, Kotlin, optional mods such as
# YACL or ModMenu) is somebody else's contract and is ignored.
GAME = ("net/minecraft/", "com/mojang/")
FABRIC_API = ("net/fabricmc/fabric/",)


# --------------------------------------------------------------------------- downloads

def tls_context():
    # python.org builds on macOS ship without CA certificates; use the system bundle then.
    context = ssl.create_default_context()
    if not context.cert_store_stats()["x509_ca"] and os.path.exists("/etc/ssl/cert.pem"):
        context.load_verify_locations("/etc/ssl/cert.pem")
    return context


TLS = tls_context()


def fetch(url, dest=None, sha1=None):
    """Download url (cached at dest when given) and return its bytes."""
    if dest is not None and dest.exists():
        data = dest.read_bytes()
        if sha1 is None or hashlib.sha1(data).hexdigest() == sha1:
            return data
    request = urllib.request.Request(url, headers={"User-Agent": "mc-compat-check"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=120, context=TLS) as response:
                data = response.read()
            break
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == 2:
                raise
    if sha1 is not None and hashlib.sha1(data).hexdigest() != sha1:
        raise RuntimeError(f"checksum mismatch for {url}")
    if dest is not None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(f"{dest.name}.{uuid.uuid4().hex}.tmp")
        tmp.write_bytes(data)
        tmp.replace(dest)
    return data


def version_key(version):
    return tuple(int(part) for part in version.split("."))


def is_unobfuscated(version):
    return version_key(version) >= (26,)


# --------------------------------------------------------------------------- class files

class ClassFile:
    __slots__ = ("name", "access", "super", "interfaces", "fields", "methods",
                 "refs", "lambdas", "annotations", "member_annotations")


def decode(raw):
    # Class files use "modified" UTF-8; names are plain ASCII, the rest never matters here.
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin-1")


def parse_class(data, full=False):
    """Parse the parts of a class file we need. full=True also collects references."""
    if data[:4] != b"\xca\xfe\xba\xbe":
        raise ValueError("not a class file")
    count = struct.unpack_from(">H", data, 8)[0]
    pool = [None] * count
    pos, i = 10, 1
    while i < count:
        tag = data[pos]
        if tag == 1:
            length = struct.unpack_from(">H", data, pos + 1)[0]
            pool[i] = (1, decode(data[pos + 3:pos + 3 + length]))
            pos += 3 + length
        elif tag in (3, 4):
            pos += 5
        elif tag in (5, 6):
            pos += 9
            i += 1
        elif tag in (7, 8, 16, 19, 20):
            pool[i] = (tag, struct.unpack_from(">H", data, pos + 1)[0])
            pos += 3
        elif tag in (9, 10, 11, 12, 17, 18):
            pool[i] = (tag, *struct.unpack_from(">HH", data, pos + 1))
            pos += 5
        elif tag == 15:
            pool[i] = (tag, data[pos + 1], struct.unpack_from(">H", data, pos + 2)[0])
            pos += 4
        else:
            raise ValueError(f"unknown constant pool tag {tag}")
        i += 1

    def utf(index):
        return pool[index][1]

    def cls(index):
        return utf(pool[index][1]) if index else None

    def name_type(index):
        entry = pool[index]
        return utf(entry[1]), utf(entry[2])

    result = ClassFile()
    result.access, this, sup, n_ifaces = struct.unpack_from(">HHHH", data, pos)
    pos += 8
    result.name, result.super = cls(this), cls(sup)
    result.interfaces = [cls(x) for x in struct.unpack_from(f">{n_ifaces}H", data, pos)]
    pos += 2 * n_ifaces
    result.annotations, result.member_annotations = [], []

    def element(p):
        tag = chr(data[p])
        if tag in "BCDFIJSZs":
            entry = pool[struct.unpack_from(">H", data, p + 1)[0]]
            return (entry[1] if tag == "s" and entry else None), p + 3
        if tag == "e":
            return utf(struct.unpack_from(">H", data, p + 3)[0]), p + 5
        if tag == "c":
            return ("class", utf(struct.unpack_from(">H", data, p + 1)[0])), p + 3
        if tag == "@":
            return annotation(p + 1)
        if tag == "[":
            n, p, out = struct.unpack_from(">H", data, p + 1)[0], p + 3, []
            for _ in range(n):
                value, p = element(p)
                out.append(value)
            return out, p
        raise ValueError(f"bad annotation tag {tag!r}")

    def annotation(p):
        type_index, pairs = struct.unpack_from(">HH", data, p)
        p += 4
        values = {}
        for _ in range(pairs):
            key = utf(struct.unpack_from(">H", data, p)[0])
            values[key], p = element(p + 2)
        return (utf(type_index), values), p

    bootstrap = []

    def attributes(p, sink):
        n = struct.unpack_from(">H", data, p)[0]
        p += 2
        for _ in range(n):
            name_index, length = struct.unpack_from(">HI", data, p)
            p += 6
            if full:
                name = utf(name_index)
                if name in ("RuntimeVisibleAnnotations", "RuntimeInvisibleAnnotations"):
                    q = p + 2
                    for _ in range(struct.unpack_from(">H", data, p)[0]):
                        value, q = annotation(q)
                        sink.append(value)
                elif name == "BootstrapMethods":
                    q = p + 2
                    for _ in range(struct.unpack_from(">H", data, p)[0]):
                        ref, args = struct.unpack_from(">HH", data, q)
                        q += 4
                        bootstrap.append((ref, struct.unpack_from(f">{args}H", data, q)))
                        q += 2 * args
            p += length
        return p

    def members(p):
        out = {}
        n = struct.unpack_from(">H", data, p)[0]
        p += 2
        for _ in range(n):
            access, name_index, desc_index = struct.unpack_from(">HHH", data, p)
            sink = []
            p = attributes(p + 6, sink)
            key = (utf(name_index), utf(desc_index))
            out[key] = access
            if sink:
                result.member_annotations.append((key, sink))
        return out, p

    result.fields, pos = members(pos)
    result.methods, pos = members(pos)
    attributes(pos, result.annotations)

    result.refs, result.lambdas = set(), set()
    if full:
        descriptors = set()
        for entry in pool:
            if not entry:
                continue
            if entry[0] in (9, 10, 11):
                name, desc = name_type(entry[2])
                result.refs.add((entry[0], cls(entry[1]), name, desc))
                descriptors.add(desc)
            elif entry[0] == 7:
                result.refs.add((7, utf(entry[1]), None, None))
            elif entry[0] == 18:
                name, desc = name_type(entry[2])
                handle = pool[bootstrap[entry[1]][0]]
                target = pool[handle[2]]
                if cls(target[1]) == "java/lang/invoke/LambdaMetafactory":
                    erased = utf(pool[bootstrap[entry[1]][1][0]][1])
                    result.lambdas.add((desc[desc.rindex(")") + 2:-1], name, erased))
    return result


# --------------------------------------------------------------------------- game index

DESC_CLASS = re.compile(r"L([^;<]+);")


class Index:
    """name -> (access, super, interfaces, {methods}, {fields}) for one version."""

    def __init__(self):
        self.classes = {}

    def add(self, name, access, sup, interfaces, methods, fields):
        old = self.classes.get(name)
        if old:  # present in both the client and the server jar: merge
            methods = {**old[3], **methods}
            fields = {**old[4], **fields}
        self.classes[name] = (access, sup, tuple(interfaces), methods, fields)

    def add_jar(self, blob, remap=None):
        with zipfile.ZipFile(io.BytesIO(blob)) as jar:
            for entry in jar.namelist():
                if not entry.endswith(".class") or entry.startswith("META-INF/versions/"):
                    continue
                c = parse_class(jar.read(entry))
                if remap:
                    remap.add_class(self, c)
                else:
                    self.add(c.name, c.access, c.super, c.interfaces, c.methods, c.fields)


class Remapper:
    """official (obfuscated) -> intermediary, applied to a parsed class."""

    def __init__(self, tiny):
        self.classes, self.members = {}, {}
        lines = tiny.splitlines()
        namespaces = lines[0].split("\t")[3:]
        src, dst = namespaces.index("official"), namespaces.index("intermediary")
        current = None
        for line in lines[1:]:
            parts = line.split("\t")
            if parts[0] == "c":
                names = parts[1:]
                current = names[src]
                self.classes[current] = names[dst] or names[src]
            elif len(parts) > 2 and parts[0] == "" and parts[1] in ("m", "f"):
                names = parts[3:]
                self.members[(current, parts[1], names[src], parts[2])] = names[dst] or names[src]
        self.supers = {}

    def cls(self, name):
        return self.classes.get(name, name)

    def desc(self, desc):
        return DESC_CLASS.sub(lambda m: f"L{self.cls(m[1])};", desc)

    def add_class(self, index, c):
        # An overriding member often has no entry of its own: tiny lists it on the class
        # that introduces it. finish() resolves those once every class is known.
        self.supers[c.name] = c

    def finish(self, index):
        def lookup(owner, kind, name, desc, seen):
            if owner is None or owner in seen:
                return None
            seen.add(owner)
            hit = self.members.get((owner, kind, name, desc))
            if hit:
                return hit
            c = self.supers.get(owner)
            if c is None:
                return None
            for parent in (c.super, *c.interfaces):
                hit = lookup(parent, kind, name, desc, seen)
                if hit:
                    return hit
            return None

        for c in self.supers.values():
            methods = {}
            for (name, desc), access in c.methods.items():
                new = lookup(c.name, "m", name, desc, set()) if name[0] != "<" else None
                methods[(new or name, self.desc(desc))] = access
            fields = {}
            for (name, desc), access in c.fields.items():
                new = self.members.get((c.name, "f", name, desc))
                fields[(new or name, self.desc(desc))] = access
            index.add(self.cls(c.name), c.access, self.cls(c.super),
                      [self.cls(x) for x in c.interfaces], methods, fields)


def cached_index(key, build):
    path = CACHE / "index" / f"{key}.v{INDEX_FORMAT}.pickle"
    if path.exists():
        with path.open("rb") as handle:
            return pickle.load(handle)
    classes = build()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    with tmp.open("wb") as handle:
        pickle.dump(classes, handle, protocol=pickle.HIGHEST_PROTOCOL)
    tmp.replace(path)
    return classes


def version_json(version):
    dest = CACHE / "versions" / version / "version.json"
    if dest.exists():
        return json.loads(dest.read_text())
    manifest = json.loads(fetch(MANIFEST))
    for entry in manifest["versions"]:
        if entry["id"] == version:
            return json.loads(fetch(entry["url"], dest, entry["sha1"]))
    raise RuntimeError(f"Minecraft {version} is not in Mojang's version manifest")


def game_index(version):
    def build():
        meta = version_json(version)
        folder = CACHE / "versions" / version
        blobs = []
        for side in ("client", "server"):
            download = meta["downloads"][side]
            blob = fetch(download["url"], folder / f"{side}.jar", download["sha1"])
            if side == "server":  # bundler since 1.18: the real jar is nested
                with zipfile.ZipFile(io.BytesIO(blob)) as jar:
                    inner = [n for n in jar.namelist()
                             if n.startswith("META-INF/versions/") and n.endswith(".jar")]
                    if inner:
                        blob = jar.read(inner[0])
            blobs.append(blob)
        index = Index()
        if is_unobfuscated(version):
            for blob in blobs:
                index.add_jar(blob)
        else:
            url = (f"{FABRIC_MAVEN}net/fabricmc/intermediary/{version}/"
                   f"intermediary-{version}-v2.jar")
            with zipfile.ZipFile(io.BytesIO(fetch(url, folder / "intermediary.jar"))) as jar:
                tiny = jar.read("mappings/mappings.tiny").decode()
            for blob in blobs:  # one remapper per side, merged by Index.add
                remapper = Remapper(tiny)
                index.add_jar(blob, remapper)
                remapper.finish(index)
        # Libraries are never obfuscated, so ids do not protect against changes in them.
        for library in meta["libraries"]:
            if not library["name"].startswith("com.mojang:") or "natives" in library["name"]:
                continue
            artifact = library.get("downloads", {}).get("artifact")
            if artifact:
                index.add_jar(fetch(artifact["url"], CACHE / "libraries" / artifact["path"],
                                    artifact["sha1"]))
        return index.classes

    return cached_index(f"game-{version}", build)


def fabric_api_version(version):
    """Newest Fabric API published for a Minecraft version, from the official maven."""
    base = f"{FABRIC_MAVEN}net/fabricmc/fabric-api/fabric-api/"
    text = fetch(base + "maven-metadata.xml", CACHE / "fabric-api" / "maven-metadata.xml").decode()
    known = re.findall(r"<version>([^<]+)</version>", text)

    def newest(suffix):
        matching = [v for v in known if v.endswith(f"+{suffix}")]
        return max(matching, key=lambda v: tuple(map(int, re.findall(r"\d+", v.split("+")[0]))),
                   default=None)

    # Early 1.18 builds are all labelled "+1.18" and say inside which patch they accept.
    special = {"1.18": "0.44.0+1.18", "1.18.1": "0.46.6+1.18"}
    found = special.get(version) or newest(version)
    if not found:
        raise RuntimeError(f"no Fabric API build found for Minecraft {version}")
    return found


def fabric_api_jar(version):
    found = fabric_api_version(version)
    url = f"{FABRIC_MAVEN}net/fabricmc/fabric-api/fabric-api/{found}/fabric-api-{found}.jar"
    dest = CACHE / "fabric-api" / f"fabric-api-{found}.jar"
    fetch(url, dest)
    return dest


def fabric_api_modules(jar_path):
    found = jar_path.stem.removeprefix("fabric-api-")
    base = f"{FABRIC_MAVEN}net/fabricmc/fabric-api/"
    pom = fetch(f"{base}fabric-api/{found}/fabric-api-{found}.pom", jar_path.with_suffix(".pom"))
    out = []
    for name, version in re.findall(
            r"<groupId>net\.fabricmc\.fabric-api</groupId>\s*<artifactId>([^<]+)</artifactId>"
            r"\s*<version>([^<]+)</version>\s*<scope>", pom.decode()):
        dest = jar_path.parent / "modules" / f"{name}-{version}.jar"
        fetch(f"{base}{name}/{version}/{name}-{version}.jar", dest)
        out.append(dest)
    if not out:
        raise RuntimeError(f"{jar_path.name} neither nests nor lists its modules")
    return out


def fabric_index(version):
    jar_path = fabric_api_jar(version)

    def build():
        index = Index()

        def walk(blob):
            index.add_jar(blob)
            with zipfile.ZipFile(io.BytesIO(blob)) as jar:
                for name in jar.namelist():
                    if name.startswith("META-INF/jars/") and name.endswith(".jar"):
                        walk(jar.read(name))

        walk(jar_path.read_bytes())
        if not any(name.startswith(FABRIC_API) for name in index.classes):
            # Older builds on the maven do not nest their modules; take them from the POM.
            for module in fabric_api_modules(jar_path):
                walk(module.read_bytes())
        return index.classes

    return cached_index(jar_path.stem, build)


# --------------------------------------------------------------------------- the mod

class Mod:
    def __init__(self, path):
        self.path = Path(path)
        self.classes, self.refmap, self.mixins = {}, {}, set()
        with zipfile.ZipFile(self.path) as jar:
            names = jar.namelist()
            for name in names:
                if name.endswith(".class") and not name.startswith("META-INF/"):
                    c = parse_class(jar.read(name), full=True)
                    self.classes[c.name] = c
            meta = json.loads(jar.read("fabric.mod.json"), strict=False)
            for entry in meta.get("mixins", []):
                config_name = entry["config"] if isinstance(entry, dict) else entry
                config = json.loads(jar.read(config_name), strict=False)
                package = config["package"].replace(".", "/")
                for side in ("mixins", "client", "server"):
                    for simple in config.get(side, []):
                        self.mixins.add(f"{package}/{simple.replace('.', '/')}")
                if config.get("refmap") in names:
                    self.refmap.update(json.loads(jar.read(config["refmap"])).get("mappings", {}))
        missing = self.mixins - self.classes.keys()
        if missing:
            raise RuntimeError(f"{path}: mixin config names missing classes: {sorted(missing)}")


class Checker:
    def __init__(self, mod, version, base=None):
        self.mod, self.version, self.base = mod, version, base
        self.world = {**fabric_index(version), **game_index(version)}
        self.problems = {}

    def problem(self, what, where):
        self.problems.setdefault(what, set()).add(where)

    def node(self, name):
        """(access, super, interfaces, methods, fields) from the game or the mod."""
        if name in self.world:
            return self.world[name]
        c = self.mod.classes.get(name)
        if c:
            return c.access, c.super, tuple(c.interfaces), c.methods, c.fields
        return None

    def ancestors(self, name):
        """Yield (class, node) for name and all supertypes; node None = outside our world."""
        stack, seen = [name], set()
        while stack:
            current = stack.pop()
            if current is None or current in seen:
                continue
            seen.add(current)
            node = self.node(current)
            yield current, node
            if node:
                stack.append(node[1])
                stack.extend(node[2])

    def find(self, owner, kind, name, desc):
        """True/False, or None when the member may come from a class we do not index.

        Many game classes implement a JDK interface, so a miss is ambiguous in principle.
        Two facts settle it: an intermediary name can only be the game's, and a member the
        anchor finds in the game must be found in the game everywhere else too.
        """
        found = self.lookup(owner, kind, name, desc)
        if found is None:
            if name.startswith(("method_", "field_", "comp_")) or "net/minecraft/" in (desc or ""):
                return False
            if self.base and self.base.lookup(owner, kind, name, desc):
                return False
        return found

    def lookup(self, owner, kind, name, desc):
        unknown = False
        for current, node in self.ancestors(owner):
            if node is None:
                if current != "java/lang/Object":
                    unknown = True
                continue
            table = node[4] if kind == "f" else node[3]
            if desc is None:
                if any(key[0] == name for key in table):
                    return True
            elif (name, desc) in table:
                return True
            if name in ("<init>", "<clinit>"):
                return False  # constructors are never inherited
        if name in OBJECT_METHODS:
            return True
        return None if unknown else False

    @staticmethod
    def ours(name):
        return name.startswith(GAME) or name.startswith(FABRIC_API)

    def check_class_exists(self, name, where):
        if name.startswith("["):
            name = name.lstrip("[")
            if not name.startswith("L"):
                return True
            name = name[1:-1]
        if self.ours(name) and name not in self.world and name not in self.mod.classes:
            self.problem(f"class {name} does not exist", where)
            return False
        return True

    def run(self):
        for c in self.mod.classes.values():
            self.check_references(c)
            self.check_overrides(c)
        for name in self.mod.mixins:
            self.check_mixin(self.mod.classes[name])
        return self.problems

    def check_references(self, c):
        for name in [c.super, *c.interfaces]:
            if name:
                self.check_class_exists(name, c.name)
        mixin_targets = self.mixin_targets(c) if c.name in self.mod.mixins else []
        for tag, owner, name, desc in c.refs:
            if not self.check_class_exists(owner, c.name) or tag == 7:
                continue
            if owner.startswith("["):
                continue
            for part in DESC_CLASS.findall(desc):
                self.check_class_exists(part, c.name)
            in_mod = owner in self.mod.classes
            if not in_mod and not self.ours(owner):
                continue
            kind = "f" if tag == 9 else "m"
            found = self.find(owner, kind, name, desc)
            if found is False and in_mod and owner in self.mod.mixins:
                # A @Shadow member called on `this`: it lives on the mixin's target.
                targets = mixin_targets or self.mixin_targets(self.mod.classes[owner])
                found = any(self.find(t, kind, name, desc) for t in targets) or None
            if found is False:
                self.problem(f"{'field' if kind == 'f' else 'method'} "
                             f"{owner}.{name}{':' if kind == 'f' else ''}{desc}", c.name)
        for iface, name, desc in c.lambdas:
            if self.ours(iface) and self.check_class_exists(iface, c.name) \
                    and self.find(iface, "m", name, desc) is False:
                self.problem(f"lambda for {iface}.{name}{desc}", c.name)

    def overridden(self, c):
        """Game methods that this mod class overrides or implements."""
        out = set()
        for current, node in self.ancestors(c.name):
            if node is None or current == c.name or current in self.mod.classes:
                continue
            for key, access in node[3].items():
                if key in c.methods and key[0][0] != "<" and not access & (ACC_PRIVATE | ACC_STATIC):
                    out.add(key)
        return out

    def check_overrides(self, c):
        if c.name in self.mod.mixins or c.access & (ACC_INTERFACE | ACC_ABSTRACT):
            return
        concrete, abstract = set(), {}
        for current, node in self.ancestors(c.name):
            if node is None:
                continue
            for key, access in node[3].items():
                if access & ACC_ABSTRACT:
                    abstract.setdefault(key, current)
                elif not access & ACC_STATIC:
                    concrete.add(key)
        for key, owner in abstract.items():
            # Generic bridges make exact matching noisy, so only the name has to be there.
            if key not in concrete and key[0] not in {k[0] for k in concrete} \
                    and self.ours(owner) and key[0] not in OBJECT_METHODS:
                self.problem(f"abstract {owner}.{key[0]}{key[1]} is not implemented", c.name)

    # mixins ------------------------------------------------------------------------

    def mixin_targets(self, c):
        out = []
        for kind, values in c.annotations:
            if kind == "Lorg/spongepowered/asm/mixin/Mixin;":
                out += [v[1][1:-1] for v in values.get("value", [])]
                out += [self.mapped(c, t).strip("L;").replace(".", "/")
                        for t in values.get("targets", [])]
        return out

    def mapped(self, c, text):
        return self.mod.refmap.get(c.name, {}).get(text, text)

    def check_mixin(self, c):
        targets = self.mixin_targets(c)
        for target in targets:
            if target not in self.world and self.ours(target):
                self.problem(f"mixin target class {target} does not exist", c.name)
        targets = [t for t in targets if t in self.world]
        for (name, desc), annotations in c.member_annotations:
            for kind, values in annotations:
                short = kind.rsplit("/", 1)[-1].rstrip(";")
                if short in ("Shadow", "Overwrite"):
                    prefix = values.get("prefix", "shadow$")
                    member = name[len(prefix):] if name.startswith(prefix) else name
                    member_kind = "m" if desc.startswith("(") else "f"
                    for target in targets:
                        if self.find(target, member_kind, member, desc) is False:
                            self.problem(f"@{short} {target}.{member} {desc}", c.name)
                elif short in ("Accessor", "Invoker"):
                    self.check_accessor(c, targets, short, name, desc, values)
                elif "method" in values:
                    self.check_injector(c, targets, short, values)

    def check_accessor(self, c, targets, short, name, desc, values):
        wanted = values.get("value")
        if not wanted:
            stripped = re.sub(r"^(get|set|is|call|invoke|new|create)(?=[A-Z_])", "", name)
            wanted = stripped if stripped.isupper() else stripped[:1].lower() + stripped[1:]
        selector = self.mapped(c, wanted)
        if short == "Invoker":
            if wanted == "<init>" or name.startswith(("new", "create")) and "<init>" in selector:
                selector_name, selector_desc = "<init>", desc[:desc.rindex(")") + 1] + "V"
            else:
                _, selector_name, selector_desc = split_selector(selector)
                selector_desc = selector_desc or desc
            kind = "m"
        else:
            _, selector_name, selector_desc = split_selector(selector)
            if not selector_desc:
                selector_desc = desc[desc.rindex(")") + 1:]
                if selector_desc == "V":
                    selector_desc = desc[1:desc.rindex(")")]
            kind = "f"
        for target in targets:
            if self.find(target, kind, selector_name, selector_desc) is False:
                self.problem(f"@{short} {target}.{selector_name} {selector_desc}", c.name)

    def check_injector(self, c, targets, short, values):
        methods = values["method"]
        for raw in methods if isinstance(methods, list) else [methods]:
            owner, name, desc = split_selector(self.mapped(c, raw))
            if not name or "*" in name:
                continue
            for target in [owner] if owner else targets:
                node = self.world.get(target)
                if node and not any(k[0] == name and (desc is None or k[1] == desc)
                                    for k in node[3]):
                    self.problem(f"@{short} method {target}.{name}{desc or ''}", c.name)
        for at in walk_ats(values):
            raw = at.get("target")
            if not raw:
                continue
            owner, name, desc = split_selector(self.mapped(c, raw))
            if not owner or not self.ours(owner) or not name:
                continue
            kind = "m" if desc is None or desc.startswith("(") else "f"
            if owner not in self.world:
                self.problem(f"@At target class {owner} does not exist", c.name)
            elif self.find(owner, kind, name, desc) is False:
                self.problem(f"@At target {owner}.{name}{desc or ''}", c.name)


OBJECT_METHODS = {"getClass", "hashCode", "equals", "clone", "toString", "notify", "notifyAll",
                  "wait", "finalize", "name", "ordinal", "compareTo", "getDeclaringClass"}
OBJECT_METHODS -= {"name"}  # GameProfile#name() is exactly the kind of change to catch


def split_selector(text):
    """'Lowner;name(args)ret', 'name(args)ret', 'Lowner;name:desc', 'name' -> parts."""
    text = text.replace(" ", "")
    owner = None
    match = re.match(r"^L([^;(]+);(.*)$", text)
    if match:
        owner, text = match[1], match[2]
    elif "." in text.split("(")[0]:
        head, _, tail = text.partition("(")
        owner, _, member = head.rpartition(".")
        owner, text = owner.replace(".", "/"), member + ("(" + tail if tail else "")
    if "(" in text:
        name, _, rest = text.partition("(")
        return owner, name, "(" + rest
    if ":" in text:
        name, _, desc = text.partition(":")
        return owner, name, desc
    return owner, text, None


def walk_ats(value):
    if isinstance(value, dict):
        for child in value.values():
            yield from walk_ats(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk_ats(child)
    elif isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], dict):
        if value[0].endswith("/At;"):
            yield value[1]
        yield from walk_ats(value[1])


def check_jar(jar, anchor, versions):
    """Return {version: {problem: {classes}}}."""
    mod = Mod(jar)
    base = Checker(mod, anchor) if anchor else None
    base_overrides = {n: base.overridden(c) for n, c in mod.classes.items()} if base else {}
    out = {}
    for version in versions:
        checker = Checker(mod, version, base)
        problems = checker.run()
        for name, wanted in base_overrides.items():
            for key in wanted - checker.overridden(mod.classes[name]):
                checker.problem(f"override {key[0]}{key[1]} no longer overrides anything", name)
        out[version] = problems
    return out


def job(args):
    jar, anchor, version = args
    try:
        return version, check_jar(jar, anchor, [version])[version]
    except Exception as error:  # a check that could not run is a failure, never a skip
        return version, {f"CHECK FAILED TO RUN: {type(error).__name__}: {error}": {"-"}}


def prepare(version):
    """Fill the cache for one version. Errors are reported later, by the check itself."""
    try:
        fabric_index(version)
        game_index(version)
    except Exception:
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("jar", nargs="?")
    parser.add_argument("versions", nargs="*")
    parser.add_argument("--repo", help="check every node's compat.json under this directory")
    parser.add_argument("--anchor", help="version the jar was compiled against (single-jar mode)")
    parser.add_argument("--expect", help="comma-separated Minecraft versions that must be covered")
    args = parser.parse_args()

    entries = []
    if args.repo:
        for manifest in sorted(Path(args.repo).glob("versions/*/build/compat.json")):
            entries.append(json.loads(manifest.read_text()))
        if not entries:
            sys.exit(f"no versions/*/build/compat.json under {args.repo}; run ./gradlew assemble")
    elif args.jar and args.versions:
        entries.append({"jar": args.jar, "anchor": args.anchor, "minecraft": args.versions})
    else:
        parser.error("give a jar and versions, or --repo")

    entries.sort(key=lambda e: version_key(e["minecraft"][0]))
    failed, covered = False, {}
    for entry in entries:
        for version in entry["minecraft"]:
            if version in covered:
                print(f"ERROR {version} is claimed by both {covered[version]} and {entry['jar']}")
                failed = True
            covered[version] = entry["jar"]
    if args.expect:
        missing = [v for v in args.expect.split(",") if v not in covered]
        if missing:
            print(f"ERROR not covered by any jar: {', '.join(missing)}")
            failed = True

    needed = sorted({v for e in entries for v in [e.get("anchor"), *e["minecraft"]] if v},
                    key=version_key)
    # Indexing a new version takes about 1 GB of memory, hence the modest worker count.
    with ProcessPoolExecutor(min(6, max(1, (os.cpu_count() or 2) // 2))) as pool:
        list(pool.map(prepare, needed))
        work = [(e["jar"], e.get("anchor"), v) for e in entries for v in e["minecraft"]]
        results = pool.map(job, work)
        for entry in entries:
            print(f"{Path(entry['jar']).name}  (anchor {entry.get('anchor') or '?'})")
            for _ in entry["minecraft"]:
                version, problems = next(results)
                print(f"  {'ok  ' if not problems else 'FAIL'} {version}")
                for problem, where in sorted(problems.items()):
                    failed = True
                    print(f"         {problem}")
                    print(f"           used in {', '.join(sorted(where)[:3])}")
    print("RESULT: " + ("FAILED" if failed else "every claimed version links"))
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
