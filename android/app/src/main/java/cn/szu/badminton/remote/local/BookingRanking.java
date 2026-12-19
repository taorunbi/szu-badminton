package cn.szu.badminton.remote.local;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Pure-Java counterpart of Python booking.ranking.build_candidates.
 *
 * This class only ranks synthetic or caller-supplied availability. It has no
 * Android, login, network, submission, payment or recovery responsibilities.
 */
public final class BookingRanking {
    private BookingRanking() {}

    // Python's Unicode whitespace, including the C0 information separators.
    private static final Pattern SUFFIX = Pattern.compile("([1-8])[\\p{Z}\\s\\u0085\\u001C-\\u001F]*$");
    private static final Comparator<CandidatePlan> BY_SCORE = (left, right) -> {
        for (int index = 0; index < 4; index++) {
            int comparison = Integer.compare(left.score.get(index), right.score.get(index));
            if (comparison != 0) return comparison;
        }
        return 0;
    };

    public static final class CourtSlot {
        public final String wid, timeSlot, startTime, endTime, courtName, venueName, venueCode;

        public CourtSlot(String wid, String timeSlot, String startTime, String endTime,
                         String courtName, String venueName, String venueCode) {
            this.wid = wid;
            this.timeSlot = timeSlot;
            this.startTime = startTime;
            this.endTime = endTime;
            this.courtName = courtName;
            this.venueName = venueName;
            this.venueCode = venueCode;
        }
    }

    public static final class CandidatePlan {
        public final List<CourtSlot> slots;
        public final int category;
        public final List<Integer> score;
        public final String description;

        private CandidatePlan(List<CourtSlot> slots, int category, List<Integer> score, String description) {
            this.slots = Collections.unmodifiableList(new ArrayList<>(slots));
            this.category = category;
            this.score = Collections.unmodifiableList(new ArrayList<>(score));
            this.description = description;
        }
    }

    private static String normalized(String name) {
        return name.toUpperCase(Locale.ROOT).replace(" ", "");
    }

    private static int courtTier(String name, Map<String, Integer> tiers) {
        String key = normalized(name);
        if (tiers != null && tiers.containsKey(key)) return tiers.get(key);
        Matcher match = SUFFIX.matcher(name);
        int suffix = match.find() ? Integer.parseInt(match.group(1)) : 99;
        if (suffix == 6 || suffix == 7) return 0;
        if (suffix == 1 || suffix == 2 || suffix == 3 || suffix == 5) return 1;
        return 2;
    }

    private static List<CourtSlot> eligible(List<CourtSlot> slots, Set<String> excluded) {
        List<CourtSlot> result = new ArrayList<>();
        if (slots != null) {
            for (CourtSlot slot : slots) {
                // Deliberately do not strip spaces: the Python exclusion path
                // uppercases only, unlike its court-order/tier lookup.
                if (!excluded.contains(slot.courtName.toUpperCase(Locale.ROOT))) result.add(slot);
            }
        }
        return result;
    }

    private static int priority(String court, Map<String, Integer> indices, int orderSize) {
        Integer index = indices.get(normalized(court));
        return index == null ? orderSize + 100 : index;
    }

    private static CandidatePlan single(CourtSlot slot, Map<String, Integer> tiers,
                                        Map<String, Integer> indices, int orderSize, String description) {
        return new CandidatePlan(Collections.singletonList(slot), 10,
                Arrays.asList(10, courtTier(slot.courtName, tiers), priority(slot.courtName, indices, orderSize), 0), description);
    }

    /**
     * Preserve Python's stable lexicographic ordering, exact court equality,
     * first-two-target semantics and fallback only when no pair exists.
     * Optional tier overrides and excluded courts may be null.
     */
    public static List<CandidatePlan> buildCandidates(
            Map<String, List<CourtSlot>> slotsByTime, List<String> timeSlots,
            List<String> courtOrder, boolean allowDifferentCourts, boolean allowSingleFallback,
            Map<String, Integer> courtTiers, Set<String> excludedCourts) {
        if (timeSlots.isEmpty()) throw new IllegalArgumentException("At least one target time slot is required.");
        Set<String> excluded = new HashSet<>();
        if (excludedCourts != null) {
            for (String court : excludedCourts) excluded.add(court.toUpperCase(Locale.ROOT));
        }
        Map<String, Integer> indices = new HashMap<>();
        for (int index = 0; index < courtOrder.size(); index++) {
            String court = normalized(courtOrder.get(index));
            if (!indices.containsKey(court)) indices.put(court, index);
        }
        List<CandidatePlan> plans = new ArrayList<>();
        List<CourtSlot> first = eligible(slotsByTime.get(timeSlots.get(0)), excluded);
        if (timeSlots.size() == 1) {
            for (CourtSlot slot : first) plans.add(single(slot, courtTiers, indices, courtOrder.size(), "单场次捡漏"));
            plans.sort(BY_SCORE);
            return plans;
        }
        List<CourtSlot> second = eligible(slotsByTime.get(timeSlots.get(1)), excluded);
        for (CourtSlot left : first) {
            for (CourtSlot right : second) {
                boolean same = left.courtName.equals(right.courtName);
                if (!same && !allowDifferentCourts) continue;
                int leftTier = courtTier(left.courtName, courtTiers);
                int rightTier = courtTier(right.courtName, courtTiers);
                int maxTier = Math.max(leftTier, rightTier);
                int minTier = Math.min(leftTier, rightTier);
                int category;
                String description;
                if (same && (maxTier == 0 || maxTier == 1)) {
                    category = maxTier;
                    boolean continuous = left.endTime.equals(right.startTime) || right.endTime.equals(left.startTime);
                    description = (maxTier == 0 ? "同一高优先级场地" : "同一普通场地")
                            + (continuous ? "连续两小时" : "双时段");
                } else if (!same && minTier == 0 && maxTier == 0) {
                    category = 2;
                    description = "两个不同的高优先级场地";
                } else if (!same && minTier == 0 && maxTier == 1) {
                    category = 3;
                    description = "高优先级与普通场地组合";
                } else if (!same && minTier == 1 && maxTier == 1) {
                    category = 4;
                    description = "两个不同的普通场地";
                } else {
                    category = 5;
                    description = "包含最低优先级场地的兜底组合";
                }
                plans.add(new CandidatePlan(Arrays.asList(left, right), category,
                        Arrays.asList(category, maxTier, priority(left.courtName, indices, courtOrder.size()),
                                priority(right.courtName, indices, courtOrder.size())), description));
            }
        }
        if (allowSingleFallback && plans.isEmpty()) {
            for (CourtSlot slot : first) plans.add(single(slot, courtTiers, indices, courtOrder.size(), "单时段保底"));
            for (CourtSlot slot : second) plans.add(single(slot, courtTiers, indices, courtOrder.size(), "单时段保底"));
        }
        // List.sort is stable, matching Python even when all four scores tie.
        plans.sort(BY_SCORE);
        return plans;
    }
}
