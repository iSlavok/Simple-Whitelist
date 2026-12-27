package online.slavok.whitelist.config

import org.junit.jupiter.api.Assertions.assertEquals
import online.slavok.whitelist.database.openDatabase
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File
import java.nio.file.Path

class ConfigManagerTest {

    @TempDir
    lateinit var dir: Path

    private fun configFile(name: String = "config.json") = File(dir.toFile(), name)

    @Test
    fun `writes default config when absent`() {
        val file = configFile()
        val cfg = ConfigManager(file).config
        assertTrue(file.exists())
        // defaults: whitelist on, json backend
        assertTrue(cfg.whitelist)
        assertEquals("json", cfg.databaseType)
    }

    @Test
    fun `setWhitelist persists across reloads`() {
        val file = configFile()
        ConfigManager(file).setWhitelist(false)
        // a fresh instance must read the persisted value, not the default
        assertFalse(ConfigManager(file).config.whitelist)
    }

    @Test
    fun `loads existing values instead of defaults`() {
        val file = configFile()
        file.writeText(
            """{"whitelist":false,"databaseType":"mysql","mysqlUrl":"jdbc:x","jsonFileName":"w.json"}"""
        )
        val cfg = ConfigManager(file).config
        assertFalse(cfg.whitelist)
        assertEquals("mysql", cfg.databaseType)
    }

    @Test
    fun `unreadable config is kept and the whitelist stays on`() {
        val broken = listOf("}{ not json", "", """{"whitelist":false}""")
        for (content in broken) {
            val file = configFile()
            file.writeText(content)
            val manager = ConfigManager(file)
            assertNotNull(manager.error)
            assertTrue(manager.config.whitelist)
            assertFalse(manager.setWhitelist(false))
            assertTrue(manager.config.whitelist)
            assertEquals(content, file.readText())
        }
    }

    @Test
    fun `unreadable config lets nobody in, not even names in whitelist json`() {
        val list = File(dir.toFile(), "whitelist.json")
        list.writeText("""["Steve"]""")
        configFile().writeText("}{ not json")
        val db = openDatabase(ConfigManager(configFile()), dir.toFile())
        assertNotNull(db.error)
        assertFalse(db.inWhitelist("Steve"))
        assertFalse(db.addPlayer("Alex"))
        assertEquals("""["Steve"]""", list.readText())
    }

    @Test
    fun `a byte order mark does not make the config unreadable`() {
        val file = configFile()
        file.writeText("\uFEFF" + """{"whitelist":false,"databaseType":"json","mysqlUrl":"x","jsonFileName":"w.json"}""")
        val manager = ConfigManager(file)
        assertNull(manager.error)
        assertFalse(manager.config.whitelist)
    }

    @Test
    fun `unreachable mysql lets nobody in`() {
        val file = configFile()
        file.writeText(
            """{"whitelist":true,"databaseType":"mysql","mysqlUrl":"jdbc:mysql://127.0.0.1:1/none","jsonFileName":"w.json"}"""
        )
        val db = openDatabase(ConfigManager(file), dir.toFile())
        assertNotNull(db.error)
        assertFalse(db.inWhitelist("Steve"))
    }
}
