package online.slavok.whitelist.config

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.slf4j.LoggerFactory
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import online.slavok.whitelist.database.readUtf8

private val logger = LoggerFactory.getLogger("simple-whitelist")


class ConfigManager(
    private val configFile: File,
) {
    private val lock = Any()
    private val json = Json { prettyPrint = true }

    var config = Config(
        true,
        "json",
        "jdbc:mysql://<username>:<password>@<host>:<port>/<database>",
        "whitelist.json"
    )
        private set

    /**
     * Why config.json could not be read, or null. While set, the file is left exactly as it
     * is and the defaults above are only held in memory: the whitelist stays on.
     */
    var error: String? = null
        private set

    init {
        // notExists is false when existence cannot be determined, which must not count as absent.
        if (!Files.notExists(configFile.toPath())) {
            try {
                config = json.decodeFromString(readUtf8(configFile))
            } catch (e: Exception) {
                error = "${configFile.name} could not be read, so nobody can join. " +
                    "Fix or delete it and restart the server."
                logger.error("$error File: ${configFile.absolutePath}, reason: ${e.message}")
            }
        }
        if (error == null) saveConfig()
    }

    /** Returns false, changing nothing, if config.json could not be read. */
    fun setWhitelist(enabled: Boolean): Boolean = synchronized(lock) {
        if (error != null) return false
        config.whitelist = enabled
        saveConfig()
        true
    }

    private fun saveConfig() = synchronized(lock) {
        val tmp = File(configFile.parentFile, "${configFile.name}.tmp")
        tmp.writeText(json.encodeToString(config))
        Files.move(
            tmp.toPath(), configFile.toPath(),
            StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE,
        )
    }
}
