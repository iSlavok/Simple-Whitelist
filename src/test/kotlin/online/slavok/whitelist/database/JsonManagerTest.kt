package online.slavok.whitelist.database

import org.junit.jupiter.api.Assertions.assertArrayEquals
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertFalse
import org.junit.jupiter.api.Assertions.assertNotNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test
import org.junit.jupiter.api.io.TempDir
import java.io.File
import java.nio.file.Path

class JsonManagerTest {

    @TempDir
    lateinit var dir: Path

    private fun manager(name: String = "whitelist.json") = JsonManager(File(dir.toFile(), name))

    @Test
    fun `add then contains`() {
        val db = manager()
        assertTrue(db.addPlayer("Steve"))
        assertTrue(db.inWhitelist("Steve"))
        // negative control: a name that was never added must not be present
        assertFalse(db.inWhitelist("Alex"))
    }

    @Test
    fun `lookup is case-sensitive`() {
        val db = manager()
        db.addPlayer("Steve")
        // positive control: exact case is found
        assertTrue(db.inWhitelist("Steve"))
        // a different case is a different player and is not on the list
        assertFalse(db.inWhitelist("steve"))
        assertFalse(db.inWhitelist("STEVE"))
    }

    @Test
    fun `different case is a distinct player`() {
        val db = manager()
        assertTrue(db.addPlayer("Steve"))
        // adding a different case is a new, separate entry (not a no-op)
        assertTrue(db.addPlayer("steve"))
        assertEquals(2, db.getAll().size)
        assertTrue(db.inWhitelist("Steve"))
        assertTrue(db.inWhitelist("steve"))
    }

    @Test
    fun `remove only matches the exact case`() {
        val db = manager()
        db.addPlayer("Steve")
        // negative control: removing a different case removes nothing
        assertFalse(db.removePlayer("STEVE"))
        assertTrue(db.inWhitelist("Steve"))
        // the exact case removes it
        assertTrue(db.removePlayer("Steve"))
        assertFalse(db.inWhitelist("Steve"))
    }

    @Test
    fun `data persists across reloads`() {
        val file = File(dir.toFile(), "persist.json")
        JsonManager(file).addPlayer("Steve")
        // a fresh instance backed by the same file must see the stored name (exact case)
        assertTrue(JsonManager(file).inWhitelist("Steve"))
        assertFalse(JsonManager(file).inWhitelist("steve"))
    }

    @Test
    fun `names are trimmed but keep their case`() {
        val db = manager()
        db.addPlayer("  SteVe  ")
        assertEquals(listOf("SteVe"), db.getAll())
    }

    @Test
    fun `unreadable file is kept and lets nobody in`() {
        val broken = listOf("}{ not json", "", """["Steve", """, """["Steve",]""")
        for (content in broken) {
            val file = File(dir.toFile(), "corrupt.json")
            file.writeText(content)
            val db = JsonManager(file)
            assertNotNull(db.error)
            assertFalse(db.inWhitelist("Steve"))
            assertFalse(db.addPlayer("Steve"))
            assertFalse(db.removePlayer("Steve"))
            assertFalse(db.inWhitelist("Steve"))
            assertEquals(content, file.readText())
        }
    }

    @Test
    fun `invalid utf-8 is unreadable rather than silently altered`() {
        val file = File(dir.toFile(), "latin1.json")
        val bytes = """["J?rg"]""".toByteArray().also { it[3] = 0xF6.toByte() }
        file.writeBytes(bytes)
        val db = JsonManager(file)
        assertNotNull(db.error)
        assertFalse(db.addPlayer("Steve"))
        assertArrayEquals(bytes, file.readBytes())
    }

    @Test
    fun `a failing lookup counts as not listed`() {
        val db = object : DatabaseManager() {
            override fun getAll() = emptyList<String>()
            override fun add(nickname: String) = false
            override fun remove(nickname: String) = false
            override fun contains(nickname: String): Boolean = throw IllegalStateException("connection lost")
        }
        assertFalse(db.inWhitelist("Steve"))
    }
}
