import org.gradle.api.tasks.bundling.AbstractArchiveTask
import org.jetbrains.kotlin.gradle.dsl.JvmTarget
import org.jetbrains.kotlin.gradle.dsl.KotlinVersion
import org.jetbrains.kotlin.gradle.tasks.KotlinCompile

plugins {
    id("dev.kikugie.stonecutter")
    id("fabric-loom") version "1.20.2"
    // 2.4.10 (not 2.0) so the compiler runs on JDK 25 too — the release job builds
    // every node (yarn + 26.x) on JDK 25, and Kotlin 2.0 can't parse the "25.x"
    // version string. Matches the unobfuscated node's Kotlin.
    kotlin("jvm") version "2.4.10"
    kotlin("plugin.serialization") version "2.4.10"
    id("me.modmuss50.mod-publish-plugin") version "2.2.1"
}

// Per-version matrix. Everything that differs between Minecraft versions lives here;
// the shared source in src/ only branches where the touched API actually changes.
data class Mc(
    val yarn: String,
    val flk: String,          // fabric-language-kotlin
    val fapi: String,         // fabric-api
    val permissions: String,  // me.lucko:fabric-permissions-api
    val java: Int,
    // Every Minecraft version this anchor's jar is claimed to run on, ascending. Drives the
    // release pipeline and the fabric.mod.json range, and scripts/verify_compat.py checks it
    // against the real files of each version.
    val gameVersions: List<String>,
    // In-game gametests need fabric-gametest-api-v1; loom pulls a fixed gametest
    // fabric-api that only wins the version conflict when this anchor's own
    // fabric-api is at least that new. Older anchors rely on the unit tests instead.
    val gametest: Boolean = false,
    // Optional ModMenu integration (client config screen). Set to the ModMenu
    // version on anchors where the screen source compiles; null elsewhere.
    val modmenu: String? = null,
) {
    // Derived, never hand-written: an open range keeps loading the jar on versions that
    // were never compiled or tested against.
    val depends: String get() = ">=${gameVersions.first()} <=${gameVersions.last()}"
}

val mcVersion = stonecutter.current.version
val mc = when (mcVersion) {
    "1.18.2" -> Mc(
        yarn = "1.18.2+build.4",
        flk = "1.12.3+kotlin.2.0.21",
        fapi = "0.77.0+1.18.2",
        permissions = "0.3.1",
        java = 17,
        gameVersions = listOf("1.18", "1.18.1", "1.18.2"),
    )
    "1.19.4" -> Mc(
        yarn = "1.19.4+build.2",
        flk = "1.12.3+kotlin.2.0.21",
        fapi = "0.87.2+1.19.4",
        permissions = "0.3.1",
        java = 17,
        gameVersions = listOf("1.19", "1.19.1", "1.19.2", "1.19.3", "1.19.4"),
    )
    "1.20.1" -> Mc(
        yarn = "1.20.1+build.10",
        flk = "1.12.3+kotlin.2.0.21",
        fapi = "0.92.13+1.20.1",
        permissions = "0.3.1",
        java = 17,
        gameVersions = listOf("1.20", "1.20.1"),
    )
    // 1.20.2 re-issued the intermediary id of the login handler's profile field.
    "1.20.4" -> Mc(
        yarn = "1.20.4+build.3",
        flk = "1.12.3+kotlin.2.0.21",
        fapi = "0.97.3+1.20.4",
        permissions = "0.3.1",
        java = 17,
        gameVersions = listOf("1.20.2", "1.20.3", "1.20.4"),
    )
    "1.20.6" -> Mc(
        yarn = "1.20.6+build.3",
        flk = "1.12.3+kotlin.2.0.21",
        fapi = "0.100.8+1.20.6",
        permissions = "0.3.1",
        java = 21,
        gameVersions = listOf("1.20.5", "1.20.6"),
        gametest = true,
    )
    // authlib 7 (1.21.9) made GameProfile a record: getName() became name().
    "1.21.8" -> Mc(
        yarn = "1.21.8+build.1",
        flk = "1.11.0+kotlin.2.0.0",
        fapi = "0.136.1+1.21.8",
        permissions = "0.3.1",
        java = 21,
        gameVersions = listOf("1.21", "1.21.1", "1.21.2", "1.21.3", "1.21.4", "1.21.5", "1.21.6", "1.21.7", "1.21.8"),
        gametest = true,
        modmenu = "15.0.2",
    )
    "1.21.10" -> Mc(
        yarn = "1.21.10+build.2",
        flk = "1.11.0+kotlin.2.0.0",
        fapi = "0.138.4+1.21.10",
        permissions = "0.3.1",
        java = 21,
        gameVersions = listOf("1.21.9", "1.21.10"),
        gametest = true,
        modmenu = "16.0.1",
    )
    // 1.21.11 removed integer operator levels (ServerCommandSource#hasPermissionLevel).
    "1.21.11" -> Mc(
        yarn = "1.21.11+build.6",
        flk = "1.11.0+kotlin.2.0.0",
        fapi = "0.141.7+1.21.11",
        permissions = "0.3.1",
        java = 21,
        gameVersions = listOf("1.21.11"),
        gametest = true,
        modmenu = "17.0.0",
    )
    else -> error("Unconfigured Minecraft version: $mcVersion")
}

version = "${property("mod_version")}+mc$mcVersion"
group = property("maven_group") as String
base { archivesName.set(property("archives_base_name") as String) }

repositories {
    mavenCentral()
    maven("https://maven.terraformersmc.com/releases/") // ModMenu
}

dependencies {
    minecraft("com.mojang:minecraft:$mcVersion")
    mappings("net.fabricmc:yarn:${mc.yarn}:v2")
    modImplementation("net.fabricmc:fabric-loader:${property("loader_version")}")

    modImplementation("net.fabricmc.fabric-api:fabric-api:${mc.fapi}")
    mc.modmenu?.let { modImplementation("com.terraformersmc:modmenu:$it") }
    modImplementation("net.fabricmc:fabric-language-kotlin:${mc.flk}")
    modImplementation("me.lucko:fabric-permissions-api:${mc.permissions}") {
        // Its POM pulls a newer fabric-api, which would replace the per-anchor one above.
        exclude(group = "net.fabricmc.fabric-api")
    }

    implementation("org.jetbrains.kotlinx:kotlinx-serialization-json:${property("kotlinx_serialization_version")}")
    include("com.mysql:mysql-connector-j:${property("mysql_connector_version")}")
    implementation("com.zaxxer:HikariCP:5.1.0")
    include("com.zaxxer:HikariCP:5.1.0")

    testImplementation("org.junit.jupiter:junit-jupiter:5.10.2")
    testRuntimeOnly("org.junit.platform:junit-platform-launcher")
}

tasks.test {
    useJUnitPlatform()
}

// This jar is compiled against one Minecraft version but claims a whole band of versions.
// Describe that claim next to the jar: scripts/verify_compat.py and scripts/smoke_server.py
// read it and prove every claimed version, instead of trusting the list above.
val writeCompatManifest by tasks.registering {
    val jarFile = tasks.named<AbstractArchiveTask>("remapJar").flatMap { it.archiveFile }
    val manifest = layout.buildDirectory.file("compat.json")
    val anchor = mcVersion
    val claimed = mc.gameVersions
    inputs.property("claimed", claimed)
    inputs.property("jar", jarFile.map { it.asFile.absolutePath })
    outputs.file(manifest)
    doLast {
        val versions = claimed.joinToString(", ") { "\"$it\"" }
        manifest.get().asFile.writeText(
            """{"jar": "${jarFile.get().asFile.invariantSeparatorsPath}", "anchor": "$anchor", "minecraft": [$versions]}""" + "\n",
        )
    }
}
tasks.named("assemble") { dependsOn(writeCompatManifest) }

// Headless in-game gametests (booted server) — see src/gametest. Enabled only on
// anchors whose fabric-api ships a compatible fabric-gametest-api-v1 (see the
// gametest flag in the matrix); other versions are covered by the unit tests.
if (mc.gametest) {
    fabricApi {
        configureTests {
            createSourceSet = true
            modId = "${property("archives_base_name")}-test"
            eula = true
        }
    }
    dependencies {
        "modGametestImplementation"("net.fabricmc.fabric-api:fabric-api:${mc.fapi}")
    }
    // Loom registers runGameTest but leaves it detached; without this `build` only compiles
    // the gametests.
    tasks.named("check") { dependsOn("runGameTest") }
}

tasks.processResources {
    // Inject the ModMenu entrypoint only where the integration is compiled in.
    val modmenuEntrypoint = if (mc.modmenu != null) {
        ",\n\t\t\"modmenu\": [\"online.slavok.whitelist.modmenu.WhitelistModMenu\"]"
    } else {
        ""
    }
    val props = mapOf(
        "version" to project.version,
        "java_level" to mc.java,
        "minecraft_dep" to mc.depends,
        // Fabric API called itself just "fabric" up to 1.19.1 and kept that alias through
        // 1.x; asking for "fabric-api" stops the game from starting on 1.18-1.19.1.
        "fabric_api_id" to "fabric",
        "modmenu_entrypoint" to modmenuEntrypoint,
    )
    inputs.properties(props)
    filesMatching(listOf("fabric.mod.json", "*.mixins.json")) { expand(props) }
}

tasks.withType<JavaCompile>().configureEach { options.release.set(mc.java) }

tasks.withType<KotlinCompile>().configureEach {
    compilerOptions.jvmTarget.set(JvmTarget.fromTarget(mc.java.toString()))
    // Only use stdlib API that the oldest fabric-language-kotlin we accept ships.
    compilerOptions.apiVersion.set(KotlinVersion.KOTLIN_2_0)
}

java {
    withSourcesJar()
    val jv = JavaVersion.toVersion(mc.java)
    sourceCompatibility = jv
    targetCompatibility = jv
}

tasks.jar {
    from(rootProject.file("LICENSE")) { rename { "${it}_${base.archivesName.get()}" } }
}

// Publish this version node to Modrinth (run for all nodes via `./gradlew publishMods`).
publishMods {
    file.set(tasks.named<AbstractArchiveTask>("remapJar").flatMap { it.archiveFile })
    version.set(project.version.toString())
    type.set(me.modmuss50.mpp.ReleaseType.STABLE)
    modLoaders.add("fabric")
    changelog.set("See https://github.com/iSlavok/Simple-Whitelist/releases")
    modrinth {
        projectId.set(providers.gradleProperty("modrinth_id"))
        accessToken.set(providers.environmentVariable("MODRINTH_TOKEN"))
        // Modrinth guesses when this is missing, and rejects projects over it. A whitelist has
        // no use in singleplayer; players can join without the mod.
        environment.set(DEDICATED_SERVER_ONLY)
        // Must be the exact, complete patch list — Modrinth shows only what is listed.
        minecraftVersions.addAll(mc.gameVersions)
        requires("fabric-api")
        requires("fabric-language-kotlin")
        if (mc.modmenu != null) optional("modmenu")
    }
}
