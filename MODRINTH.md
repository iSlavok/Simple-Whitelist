# Simple Whitelist

A simple, username-based whitelist for dedicated Minecraft servers, available both as a **Fabric mod** and as a **server plugin**. Minecraft **1.18 – 26.4.1**. Players do not need to install anything.

## Features

- **Whitelist based on usernames:** The whitelist is keyed on usernames, not UUIDs. Names are case-sensitive — `Steve` and `steve` are treated as different players.
- **Database storage:** Store the whitelist data in a JSON file or a MySQL database.

## Fabric mod

### Dependencies

Required:

- **[Fabric API](https://modrinth.com/mod/fabric-api)**
- **[Fabric Language Kotlin](https://modrinth.com/mod/fabric-language-kotlin)**

Optional:

- **A [fabric-permissions-api](https://github.com/lucko/fabric-permissions-api) provider** (e.g. **[LuckPerms](https://modrinth.com/mod/luckperms)**) for permission-based command access. Without it, commands need vanilla operator level 4.

### Installation

1. Download the latest release for your Minecraft version from [Modrinth](https://modrinth.com/mod/simple-whitelist).
2. Place the `.jar` file in your `mods` folder.

## Server plugin

The same whitelist is available as a **server plugin** — one jar for Spigot, Paper, Purpur and Folia. It reuses the mod's JSON/MySQL storage and the same case-sensitive, username-based rules, and needs no client mod.

- **Config:** `plugins/SimpleWhitelist/config.json` — same schema as the mod (see below).
- **Permission:** `simplewhitelist.command` (default: op) — grant it via any permissions plugin, e.g. LuckPerms.

### Installation

1. Download the latest **plugin** release from [Modrinth](https://modrinth.com/mod/simple-whitelist).
2. Place the `.jar` file in your `plugins` folder.

## Configuration

The default configuration file is `config/SimpleWhitelist/config.json` (mod) or `plugins/SimpleWhitelist/config.json` (plugin):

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

A broken `config.json` or whitelist file, or a MySQL database that cannot be opened at startup, is never overwritten or reset. The server log says what is wrong and, while the whitelist is on, **nobody can join**. Fix the file (or delete it to start fresh) and restart the server.

## The vanilla whitelist

This project does not change the vanilla whitelist. Keep `white-list=false` in `server.properties` (Minecraft 26.3+ turns it on by default), otherwise the server checks both lists.

## Commands

- **`simplewhitelist list`:** List all players on the whitelist.
- **`simplewhitelist add <player>`:** Add a player to the whitelist.
- **`simplewhitelist remove <player>`:** Remove a player from the whitelist.
- **`simplewhitelist on`:** Enable the whitelist.
- **`simplewhitelist off`:** Disable the whitelist.

**`simplewhitelist` aliases:** `swl`, `swh`, `swhitelist`

## Permissions

- **`simplewhitelist.command`:** Allows players to use the whitelist commands.

For the Fabric mod on Minecraft 26.2+ the node is `simplewhitelist:command`, asked through Fabric API. On 26.1.x only the operator level counts.
