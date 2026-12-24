package online.zienorganisation.zillers

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import kotlin.math.hypot

class WheelTest {
    @Test fun `it falls into the nearest position`() {
        assertEquals(listOf(0, 0, 0, 1, 1, 1, 2, 2), listOf(-60f, -42f, -22f, -20f, 0f, 20f, 22f, 60f).map(::nearest))
    }

    @Test fun `it gives way a little beyond the ends, never a full turn`() {
        assertEquals(12f, held(12f), 0f)
        assertEquals(-42f, held(-42f), 0f)
        assertTrue(held(52f) in 44f..50f)
        assertTrue(held(500f) < 53f && held(-500f) > -53f)
    }

    @Test fun `a finger that crosses the bottom does not throw it round`() {
        assertEquals(4f, turn(from = 178f, to = -178f), 0.001f)
        assertEquals(-4f, turn(from = -178f, to = 178f), 0.001f)
        assertEquals(30f, turn(from = 10f, to = 40f), 0.001f)
    }

    @Test fun `angles count from the top, clockwise`() {
        assertEquals(0f, angle(0f, -10f), 0.001f)
        assertEquals(90f, angle(10f, 0f), 0.001f)
        assertEquals(-90f, angle(-10f, 0f), 0.001f)
    }

    @Test fun `any number of checks fills the same arc`() {
        for (n in listOf(1, 12, 29, 30, 31)) {
            val marks = arc(n)
            assertEquals(n, marks.size)
            assertEquals(-135f, marks.first().start, 0.001f)
            assertEquals(135f, marks.last().endInclusive, 0.001f)
            assertTrue(marks.zipWithNext().all { (a, b) -> a.endInclusive < b.start })
        }
    }

    @Test fun `the whole wheel is on the screen, with its marks and its words`() {
        val half = 320 / 2f                                                         // of the screen's width
        assertTrue(RIM < MARKS.start && MARKS.endInclusive <= half - 12)
        assertTrue("clear of the zone where Android's Back gesture starts", half - RIM >= 25)
        assertTrue(MARKS.endInclusive < WORDS && WORDS + 30 <= WHEEL_TOP)
        assertTrue("room for a line of text below it", RIM + 30 <= WHEEL_BELOW)
    }

    @Test fun `each word stands where its position points`() {
        for (at in POSITIONS) {
            val (x, y) = spot(at, WORDS)
            assertEquals(at, angle(x, y), 0.01f)
            assertEquals(WORDS, hypot(x, y), 0.01f)
        }
    }

    @Test fun `everything on the screen follows from the room there is`() {
        assertEquals("a wide window is filled from top to bottom", 1.5f, unit(800f, 960f)!!, 0f)
        assertEquals("a narrow one from side to side", 1f, unit(320f, 960f)!!, 0f)
        assertNull("while its size changes, a window can have no room at all", unit(411f, 0f))
        assertNull(unit(0f, 0f))
    }

    private fun sunk(needs: Float) = sinks(needs, room = 370f, high = 96f, low = 56f)

    @Test fun `it makes room for texts and buttons, only as far as they need it`() {
        assertEquals("they fit above it", 0f, sunk(needs = 270f), 0f)
        assertEquals("a quarter of what the wheel and the title can give", 0.25f, sunk(needs = 274f + (DEPTH + 40f) / 4), 0.001f)
        assertEquals("a long list scrolls", 1f, sunk(needs = 2000f), 0f)
    }

    @Test fun `the edge of the screen never cuts through its hub`() {
        for (needs in 0..700) {
            val end = WHEEL_BELOW - DEPTH * sunk(needs.toFloat())                   // from its centre down to the edge
            assertTrue("a need of $needs leaves $end", end >= HUB || end <= -HUB)
        }
    }
}
