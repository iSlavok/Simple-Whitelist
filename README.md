# Simple Whitelist

A Fabric mod and server plugin for Minecraft **1.18 – 26.4.1** that provides a simple whitelist system based on usernames.

## Features

- **Whitelist based on usernames:** The whitelist system is based on usernames, not UUIDs. Names are case-sensitive — `Steve` and `steve` are treated as different players.
- **Database storage:** You can choose between storing the whitelist data in a JSON file or a MySQL database.
- **ModMenu screen (client, 1.21 – 1.21.11):** With [ModMenu](https://modrinth.com/mod/modmenu) installed, a minimal config screen lets you toggle the whitelist. The mod itself is meant for dedicated servers, not for singleplayer.

## Server plugin (Bukkit/Spigot/Paper/Purpur/Folia)

The same whitelist is also available as a **server plugin** — one jar for Spigot, Paper,
Purpur and Folia (Folia-supported). It reuses the mod's JSON/MySQL storage and the same
case-sensitive, username-based rules, and needs no client mod.

- **Config:** `plugins/SimpleWhitelist/config.json` — same schema as the mod (see below).
- **Commands:** `/simplewhitelist add|remove|list|on|off` with aliases `swl`, `swh`,
  `swhitelist`; permission `simplewhitelist.command` (default: op — grant it via any
  permissions plugin, e.g. LuckPerms).
- **Supported versions:** Minecraft **1.18 – 26.4.1** (Java 17+ servers) — one jar, thanks
  to the stable Bukkit API.
- **Build locally:** `./gradlew -p plugin build` → `plugin/build/libs/*.jar`.
- **Try it on a real server:** `./gradlew -p plugin runServer` (override the version with
  `-Prun_mc=1.21.8`).

The plugin lives in a standalone Gradle build under `plugin/` and publishes to the same
Modrinth project as the mod. Client-only features (the ModMenu config screen) are mod-only
and have no plugin equivalent.

## Dependencies (mod)

Required:

- **[Fabric API](https://modrinth.com/mod/fabric-api)**
- **[Fabric Language Kotlin](https://modrinth.com/mod/fabric-language-kotlin)**

Optional:

- **A [fabric-permissions-api](https://github.com/lucko/fabric-permissions-api) provider** (e.g. **[LuckPerms](https://modrinth.com/mod/luckperms)**) for permission-based command access. Without it, commands need vanilla operator level 4. On 26.2+ the check goes through Fabric API's permission API (node `simplewhitelist:command`); on 26.1.x only the operator level counts.

## The vanilla whitelist

This mod does not change the vanilla whitelist. Keep `white-list=false` in `server.properties`
(Minecraft 26.3+ turns it on by default), otherwise the server checks both lists.

## Configuration

The default configuration file is `config\SimpleWhitelist\config.json`:

```json
{
    "whitelist": true,
    "databaseType": "json",
    "mysqlUrl": "jdbc:mysql://<username>:<password>@<host>:<port>/<database>",
    "jsonFileName": "whitelist.json"
}
```

**Configuration options:**

- `whitelist`: Enable or disable the whitelist.
- `databaseType`: The type of database to use. Can be either `json` or `mysql`.
- `mysqlUrl`: The connection string for the MySQL database.
- `jsonFileName`: The name of the JSON file to store the whitelist data.

### If something cannot be read

A broken `config.json` or whitelist file, or a MySQL database that cannot be opened at startup,
is never overwritten or reset. The server log says what is wrong and, while the whitelist is on,
**nobody can join**. Fix the file (or delete it to start fresh) and restart the server.

## Commands

- **`simplewhitelist list`:** List all players on the whitelist.
- **`simplewhitelist add <player>`:** Add a player to the whitelist.
- **`simplewhitelist remove <player>`:** Remove a player from the whitelist.
- **`simplewhitelist on`:** Enable the whitelist.
- **`simplewhitelist off`:** Disable the whitelist.

**`simplewhitelist`aliases:** `swl`, `swh`, `swhitelist`

## Permissions

- **`simplewhitelist.command`:** Allows players to use the whitelist commands.

## Installation

1. Download Simple Whitelist from [Modrinth](https://modrinth.com/mod/simple-whitelist): the jar for your Minecraft version (mod) or the `plugin` jar.
2. Place it in your `mods` folder (Fabric) or `plugins` folder (Paper and friends).

## Building and checking

Needs JDK 17, 21 and 25 installed; Gradle runs on 25.

```sh
./gradlew build            # every mod jar
./gradlew -p plugin build  # the plugin jar
scripts/check.sh           # both, plus: does every claimed version link?
scripts/check.sh --smoke   # plus: a scripted player on a real server of every version
```

`minecraft_versions` in `gradle.properties` lists what the mod must cover; each version node
declares the versions its jar is for. `scripts/smoke_scenario.py` is what the player does.
