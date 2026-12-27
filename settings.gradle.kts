pluginManagement {
    repositories {
        maven("https://maven.fabricmc.net/") { name = "Fabric" }
        maven("https://maven.kikugie.dev/releases") { name = "KikuGie" }
        gradlePluginPortal()
        mavenCentral()
    }
}

plugins {
    id("dev.kikugie.stonecutter") version "0.10.1"
}

stonecutter {
    kotlinController = true
    centralScript = "build.gradle.kts"
    create(rootProject) {
        // Each anchor's jar covers a band of versions, listed in its build script. A band is
        // split where an API or an intermediary id this mod uses changed;
        // scripts/check.sh proves every claimed version resolves.
        versions("1.18.2", "1.19.4", "1.20.1", "1.20.4", "1.20.6", "1.21.8", "1.21.10", "1.21.11")
        // Minecraft 26+ is unobfuscated and needs JDK 25 + a non-remapping toolchain, so it
        // lives in its own build script. The daemon is pinned to 25 in
        // gradle/gradle-daemon-jvm.properties. Fail loudly on anything older: quietly
        // leaving these nodes out makes a release that is missing versions.
        check(JavaVersion.current() >= JavaVersion.VERSION_25) {
            "Building every version needs a JDK 25 Gradle daemon, this is ${JavaVersion.current()}"
        }
        for (mc in listOf("26.1.2", "26.2", "26.4.1")) {
            version(mc, mc).buildscript = "build.unobfuscated.gradle.kts"
        }
        vcsVersion = "1.21.8"
    }
}

rootProject.name = "simple-whitelist"

// IDE visibility only — lists the standalone plugin build's tasks (e.g. runServer)
// without pulling it into the root build. CI builds it with `./gradlew -p plugin build`.
includeBuild("plugin")
