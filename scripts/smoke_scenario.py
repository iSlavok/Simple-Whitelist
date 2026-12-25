"""Who gets in and who may change that; run by smoke_server.py on every version.

The mod (Fabric) and the plugin (Paper) are meant to behave the same, so both run this.
"""
import json
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REFUSAL = "not on the whitelist"
# A config as written by an earlier release, with values that differ from the defaults.
OLD_CONFIG = {"whitelist": True, "databaseType": "json",
              "mysqlUrl": "jdbc:mysql://someone:secret@db.invalid:3306/kept",
              "jsonFileName": "players.json"}


def data_folder(folder, platform):
    return folder / ("plugins" if platform == "paper" else "config") / "SimpleWhitelist"


def prepare(folder, platform, version):
    data = data_folder(folder, platform)
    data.mkdir(parents=True, exist_ok=True)
    (data / "config.json").write_text(json.dumps(OLD_CONFIG, indent=4))
    (data / "players.json").write_text('["Veteran"]')


# The harness bot cannot send commands, so build the packet a client sends for "/...".

def command_packet_id(ctx):
    harness = sys.modules["__main__"]
    vc, version = harness.vc, ctx.version
    cache = vc.CACHE / "packets" / f"{version}-command.json"
    if cache.exists():
        return json.loads(cache.read_text())
    if ctx.key >= (1, 21):
        server = vc.CACHE / "versions" / version / "server.jar"
        with tempfile.TemporaryDirectory() as tmp:
            subprocess.run([harness.java_binary(harness.java_level(version)),
                            "-DbundlerMainClass=net.minecraft.data.Main", "-jar", server,
                            "--reports", "--output", "out"], cwd=tmp, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            report = json.loads(Path(tmp, "out", "reports", "packets.json").read_text())
        number = report["play"]["serverbound"]["minecraft:chat_command"]["protocol_id"]
    else:
        data = harness.MC_DATA
        paths = json.loads(vc.fetch(f"{data}/dataPaths.json", vc.CACHE / "packets" / "paths.json"))
        folder = paths["pc"].get(version, {}).get("protocol") or {
            "1.18.1": "pc/1.18", "1.19.1": "pc/1.19.2"}[version]
        protocol = json.loads(vc.fetch(f"{data}/{folder}/protocol.json"))
        mappings = protocol["play"]["toServer"]["types"]["packet"][1][0]["type"][1]["mappings"]
        by_name = {name: int(value, 16) for value, name in mappings.items()}
        number = by_name.get("chat_command", by_name.get("chat"))
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_text(json.dumps(number))
    return number


def run_as(ctx, bot, command):
    harness = sys.modules["__main__"]
    protocol, text = bot.protocol, harness.string
    signing = struct.pack(">qq", int(time.time() * 1000), 0) + harness.varint(0)
    if protocol < 759:  # 1.18: a chat message starting with a slash
        payload = text("/" + command)
    elif protocol == 759:
        payload = text(command) + signing + b"\0"
    elif protocol == 760:
        payload = text(command) + signing + b"\0" + harness.varint(0) + b"\0"
    elif protocol < 766:
        payload = text(command) + signing + harness.varint(0) + bytes(3)
    else:
        payload = text(command)
    bot.send(command_packet_id(ctx), payload)


def scenario(ctx):
    data = data_folder(ctx.folder, ctx.platform)

    def names():
        return json.loads((data / "players.json").read_text())

    def enabled():
        return json.loads((data / "config.json").read_text())["whitelist"]

    def online(name):
        return ctx.test(f"entity @a[name={name}]")

    def refused(name, why):
        bot = ctx.connect(name)
        ctx.check(not bot.joined.is_set() and REFUSAL in (bot.kicked or ""),
                  f"{why}: {name} is refused (got: {bot.kicked})")
        bot.leave()

    def leave(bot):
        bot.leave()
        ctx.eventually(lambda: not online(bot.name), f"{bot.name} left", timeout=15)

    def stays(bot, why):
        ctx.ticks(40)
        ctx.check(bot.kicked is None and online(bot.name),
                  f"{why}: {bot.name} stays connected (got: {bot.kicked})")

    config = json.loads((data / "config.json").read_text())
    ctx.check(config == OLD_CONFIG, f"a config from an older release keeps its values: {config}")

    refused("Newcomer", "not listed yet")
    veteran = ctx.join("Veteran")
    stays(veteran, "listed in the file the old config names")
    leave(veteran)
    refused("veteran", "names are case-sensitive")

    ctx.command("simplewhitelist add Newcomer")
    ctx.check(names() == ["Veteran", "Newcomer"], f"the console can add: {names()}")
    player = ctx.join("Newcomer")
    stays(player, "after add")

    # An ordinary player must not be able to change anything.
    for command in ("simplewhitelist add Intruder", "swl remove Veteran", "swhitelist off"):
        run_as(ctx, player, command)
    ctx.ticks(20)
    ctx.check(names() == ["Veteran", "Newcomer"] and enabled(),
              f"an unprivileged player changes nothing: {names()}, enabled={enabled()}")

    # The same packets from an operator do work, which also proves the check above.
    ctx.command("op Newcomer")
    ctx.ticks(5)
    run_as(ctx, player, "simplewhitelist add Friend")
    ctx.eventually(lambda: "Friend" in names(), "an operator can add")
    run_as(ctx, player, "swl remove Friend")
    ctx.eventually(lambda: "Friend" not in names(), "an operator can remove")
    run_as(ctx, player, "swh off")
    ctx.eventually(lambda: not enabled(), "an operator can switch the whitelist off")
    run_as(ctx, player, "swhitelist on")
    ctx.eventually(enabled, "an operator can switch the whitelist on")
    ctx.check(player.kicked is None, f"the operator stayed online ({player.kicked})")
    ctx.command("deop Newcomer")
    leave(player)

    listed = "\n".join(ctx.command("simplewhitelist list"))
    ctx.check("Veteran" in listed and "Newcomer" in listed, f"list shows the names: {listed}")
    ctx.command("simplewhitelist remove Newcomer")
    ctx.check(names() == ["Veteran"], f"the console can remove: {names()}")
    refused("Newcomer", "after remove")

    ctx.command("simplewhitelist off")
    ctx.check(not enabled(), "the console can switch the whitelist off")
    stranger = ctx.join("Stranger")
    stays(stranger, "whitelist off")
    leave(stranger)
    ctx.command("simplewhitelist on")
    ctx.check(enabled(), "the console can switch the whitelist on")
    refused("Stranger", "whitelist on again")
