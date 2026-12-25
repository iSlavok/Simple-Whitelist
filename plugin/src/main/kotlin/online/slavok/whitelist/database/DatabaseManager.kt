package online.slavok.whitelist.database

import online.slavok.whitelist.config.ConfigManager
import org.slf4j.LoggerFactory
import java.io.File
import java.nio.file.Files

private val logger = LoggerFactory.getLogger("simple-whitelist")

/** Strict UTF-8 (invalid bytes fail instead of being replaced); tolerates a Notepad BOM. */
internal fun readUtf8(file: File): String = Files.readString(file.toPath()).removePrefix("\uFEFF")

/**
 * The storage the config asks for. If the config or the database cannot be read, the result
 * lets nobody in instead of guessing which list applies.
 */
fun openDatabase(configManager: ConfigManager, folder: File): DatabaseManager {
    configManager.error?.let { return UnavailableDatabase(it) }
    val config = configManager.config
    if (config.databaseType != "mysql") {
        logger.info("Using JSON database")
        return JsonManager(File(folder, config.jsonFileName))
    }
    logger.info("Using MySQL database")
    return try {
        MySqlManager(config.mysqlUrl)
    } catch (e: Exception) {
        val error = "The MySQL database could not be opened, so nobody can join. " +
            "Fix it and restart the server."
        logger.error("$error Reason: ${e.message}")
        UnavailableDatabase(error)
    }
}

/** Stands in for a whitelist that could not be read: empty, and nothing can be changed. */
class UnavailableDatabase(override val error: String) : DatabaseManager() {
    override fun getAll(): List<String> = emptyList()
    override fun add(nickname: String) = false
    override fun remove(nickname: String) = false
    override fun contains(nickname: String) = false
}

/**
 * Base for whitelist storage backends.
 *
 * The whitelist is case-sensitive: names that differ only in case are treated as
 * distinct players and stored separately. Every public entry point trims
 * surrounding whitespace (Minecraft names can't contain spaces) but preserves the
 * exact case before delegating to the backend.
 */
abstract class DatabaseManager {

    protected fun normalize(nickname: String): String = nickname.trim()

    fun addPlayer(nickname: String): Boolean = add(normalize(nickname))
    fun removePlayer(nickname: String): Boolean = remove(normalize(nickname))

    /** A failed lookup counts as "not listed": an exception must not let a player in. */
    fun inWhitelist(nickname: String): Boolean = try {
        contains(normalize(nickname))
    } catch (e: Exception) {
        logger.error("Could not check the whitelist for $nickname: ${e.message}")
        false
    }

    /** Why the whitelist could not be read, or null. */
    open val error: String? get() = null

    /** All whitelisted names, exactly as stored (case preserved). */
    abstract fun getAll(): List<String>

    protected abstract fun add(nickname: String): Boolean
    protected abstract fun remove(nickname: String): Boolean
    protected abstract fun contains(nickname: String): Boolean
}
