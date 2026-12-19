package cn.szu.badminton.remote.local;

import org.junit.Test;
import static org.junit.Assert.*;

import java.io.BufferedReader;
import java.io.InputStream;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** JVM-only oracle comparison: no Android framework, school, network or credentials. */
public final class BookingRankingTest {
    private static List<String> values(String text) {
        return text.isEmpty() ? Collections.emptyList() : Arrays.asList(text.split("\\|", -1));
    }

    private static final class Case {
        final String name;
        final boolean different, single;
        final List<String> targets, order;
        final Map<String, Integer> tiers = new LinkedHashMap<>();
        final Set<String> excluded;
        final Map<String, List<BookingRanking.CourtSlot>> available = new LinkedHashMap<>();
        final Map<String, BookingRanking.CourtSlot> slots = new LinkedHashMap<>();
        final List<String[]> expected = new ArrayList<>();

        Case(String[] row) {
            name = row[1];
            different = Boolean.parseBoolean(row[2]);
            single = Boolean.parseBoolean(row[3]);
            targets = values(row[4]);
            order = values(row[5]);
            if (!row[6].isEmpty()) {
                for (String item : row[6].split(",")) {
                    String[] pair = item.split("=");
                    tiers.put(pair[0], Integer.parseInt(pair[1]));
                }
            }
            excluded = new HashSet<>(values(row[7]));
        }

        void addSlot(String[] row) {
            BookingRanking.CourtSlot slot = new BookingRanking.CourtSlot(row[2], row[3], row[4], row[5], row[6], row[7], row[8]);
            available.computeIfAbsent(row[1], key -> new ArrayList<>()).add(slot);
            assertNull(name + " duplicate fixture wid", slots.put(slot.wid, slot));
        }

        int verify() {
            List<BookingRanking.CandidatePlan> actual = BookingRanking.buildCandidates(available, targets, order, different, single, tiers, excluded);
            assertEquals(name + " candidate count", expected.size(), actual.size());
            for (int index = 0; index < expected.size(); index++) {
                String label = name + " candidate " + index;
                String[] want = expected.get(index);
                BookingRanking.CandidatePlan plan = actual.get(index);
                assertEquals(label + " category", Integer.parseInt(want[1]), plan.category);
                List<Integer> score = new ArrayList<>();
                for (String value : want[2].split(",")) score.add(Integer.parseInt(value));
                assertEquals(label + " lexicographic score", score, plan.score);
                assertEquals(label + " description", want[4], plan.description);
                List<String> orderedIds = values(want[3]);
                assertEquals(label + " slot count", orderedIds.size(), plan.slots.size());
                for (int slotIndex = 0; slotIndex < orderedIds.size(); slotIndex++) {
                    BookingRanking.CourtSlot reference = slots.get(orderedIds.get(slotIndex));
                    BookingRanking.CourtSlot slot = plan.slots.get(slotIndex);
                    assertNotNull(label + " reference wid", reference);
                    assertEquals(label + " ordered wid", reference.wid, slot.wid);
                    assertEquals(label + " ordered timeSlot", reference.timeSlot, slot.timeSlot);
                    assertEquals(label + " ordered start", reference.startTime, slot.startTime);
                    assertEquals(label + " ordered end", reference.endTime, slot.endTime);
                    assertEquals(label + " ordered court", reference.courtName, slot.courtName);
                    assertEquals(label + " venue", reference.venueName, slot.venueName);
                    assertEquals(label + " venue code", reference.venueCode, slot.venueCode);
                }
            }
            return actual.size();
        }
    }

    @Test public void everyPythonGoldenCandidateMatchesInOrder() throws Exception {
        int cases = 0, candidates = 0;
        Set<String> names = new HashSet<>();
        InputStream source = getClass().getResourceAsStream("/ranking-golden.tsv");
        assertNotNull("ranking-golden.tsv must be on the test classpath", source);
        try (BufferedReader reader = new BufferedReader(new InputStreamReader(source, StandardCharsets.UTF_8))) {
            Case current = null;
            String line;
            while ((line = reader.readLine()) != null) {
                if (line.isEmpty() || line.startsWith("#")) continue;
                String[] row = line.split("\t", -1);
                switch (row[0]) {
                    case "CASE":
                        assertNull("previous fixture case not terminated", current);
                        current = new Case(row);
                        assertTrue("duplicate case name", names.add(current.name));
                        break;
                    case "SLOT":
                        assertNotNull(current); current.addSlot(row); break;
                    case "EXPECT":
                        assertNotNull(current); current.expected.add(row); break;
                    case "END":
                        assertNotNull(current); candidates += current.verify(); cases++; current = null; break;
                    default: fail("unknown fixture row " + row[0]);
                }
            }
            assertNull("unterminated fixture case", current);
        }
        assertEquals("26 fixed plus 240 seeded random scenarios", 266, cases);
        assertTrue("golden file must exercise nonempty outputs", candidates > 1000);
        assertTrue(names.contains("same-low-pair-before-high-single-fallback"));
        assertTrue(names.contains("noncontiguous-same-high-description"));
        assertTrue(names.contains("noncontiguous-same-normal-description"));
        assertTrue(names.contains("excluded-fallback-path"));
        System.out.println("Compared " + cases + " scenarios and " + candidates + " ordered Python candidates.");
    }
}
