package online.slavok.whitelist.database

import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json
import org.slf4j.LoggerFactory
import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption

private val logger = LoggerFactory.getLogger("simple-whitelist")

/**
 * JSON-file backed whitelist.
 *
 * Login checks run on the network thread while commands run on the server thread,
 * so all access is guarded by [lock] and writes are atomic (temp file + move) to
 * avoid corrupting the file on a partial write.
 */
class JsonManager(
    private val file: File,
) : DatabaseManager() {
    private val lock = Any()
    private val players: MutableSet<String> = LinkedHashSet()

    /** Set if the file exists but cannot be read. It is then never written: see [add]. */
    final override var error: String? = null
        private set

    init {
        // notExists is false when existence cannot be determined, which must not count as absent.
        if (!Files.notExists(file.toPath())) {
            try {
                Json.decodeFromString<List<String>>(readUtf8(file)).forEach { players.add(normalize(it)) }
            } catch (e: Exception) {
                error = "${file.name} could not be read, so nobody can join. " +
                    "Fix or delete it and restart the server."
                logger.error("$error File: ${file.absolutePath}, reason: ${e.message}")
            }
        }
    }

    override fun getAll(): List<String> = synchronized(lock) { players.toList() }

    override fun add(nickname: String): Boolean = synchronized(lock) {
        if (error != null || !players.add(nickname)) return false
        savePlayers()
        true
    }

    override fun remove(nickname: String): Boolean = synchronized(lock) {
        if (!players.remove(nickname)) return false
        savePlayers()
        true
    }

    override fun contains(nickname: String): Boolean = synchronized(lock) { players.contains(nickname) }

    private fun savePlayers() {
        val json = Json.encodeToString(players.toList())
        val tmp = File(file.parentFile, "${file.name}.tmp")
        tmp.writeText(json)
        Files.move(
            tmp.toPath(), file.toPath(),
            StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE,
        )
    }
}
