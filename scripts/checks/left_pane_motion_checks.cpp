// OWNER: Portable checks for the 0.9.6.0 left-pane motion fixes
// (core/left_pane_motion_policy.h, constants in ui/ui_layout_metrics.h):
//   * reveal: children (laid out at the open geometry) show only while the eased
//     backdrop covers them - and the old 0.82 blend threshold did not;
//   * exposure: a backdrop move invalidates every uncovered pixel, nothing far away;
//   * hover intent: a sweep across the tabs switches no section in between;
//   * tab repaint, region cache key, frame stats rate limit, frame pacer period,
//     the one-post-in-flight gate and the USER timer tick model (SetTimer(16) = 32 Hz).
//
//   g++ -std=c++20 -O2 -Isrc scripts/checks/left_pane_motion_checks.cpp <core lib>

#include "core/left_pane_motion_policy.h"
#include "ui/ui_layout_metrics.h"

#include <cmath>
#include <cstdio>
#include <vector>

namespace {
int gFailures = 0;
int gChecks = 0;
void Check(bool condition, const char* label) {
    ++gChecks;
    if (!condition) { ++gFailures; std::printf("FAIL: %s\n", label); }
}

namespace motion = quicksift::core::pane_motion;
namespace layout = quicksift::ui::layout;
using motion::Rect;

// LeftPaneRect / LeftPaneOpenRect / LeftPaneContentRect of the app, in pixels.
struct PaneModel {
    int outer, strip, full, top, bottom, inset, tabColumn, gap;
    [[nodiscard]] Rect Animated(float blend) const {
        const double x = blend < 0.0f ? 0.0 : (blend > 1.0f ? 1.0 : blend);
        const double t = x * x * (3.0 - 2.0 * x); // Curve::Smoothstep
        const int left = static_cast<int>(std::lround(outer * t));
        const int width = strip + static_cast<int>(std::lround((full - strip) * t));
        return { left, top, left + (width > strip ? width : strip), bottom };
    }
    [[nodiscard]] Rect Content() const {
        return { outer + inset + tabColumn + gap, top + inset, outer + full - inset, bottom - inset };
    }
};

PaneModel Model(double scale, int fullDip) {
    auto px = [scale](int dip) { return static_cast<int>(std::lround(dip * scale)); };
    return { px(layout::kOuterMarginDip), px(layout::kLeftPaneHitStripDip), px(fullDip), px(60), px(900),
        px(10), px(layout::kLeftPaneTabColumnWidthDip), px(8) };
}

void RevealChecks() {
    for (double scale : { 1.0, 1.25, 1.5, 2.0 }) {
        for (int fullDip : { layout::kLeftPaneMinWidthDip, 360, 420, layout::kLeftPaneMaxWidthDip }) {
            const PaneModel m = Model(scale, fullDip);
            const Rect content = m.Content();
            bool everFit = false, monotonic = true, neverOverhangs = true;
            for (int i = 0; i <= 1000; ++i) {
                const float blend = static_cast<float>(i) / 1000.0f;
                const Rect pane = m.Animated(blend);
                const bool fits = motion::ContentFitsPane(pane, content);
                if (everFit && !fits) monotonic = false;
                everFit = everFit || fits;
                if (fits && content.right > pane.right) neverOverhangs = false;
            }
            Check(everFit, "content fits once the pane is fully open");
            Check(motion::ContentFitsPane(m.Animated(1.0f), content), "fully open pane covers its content");
            Check(monotonic, "fit is monotonic in the open blend (no show/hide thrash)");
            Check(neverOverhangs, "shown content never extends past the backdrop's right edge");
            // The 0.9.6.0 bug: the old reveal blend showed children while they overhung.
            const Rect atOldReveal = m.Animated(0.82f);
            Check(content.right > atOldReveal.right, "old 0.82 reveal threshold overhung the right edge (regression model)");
            Check(!motion::ContentFitsPane(atOldReveal, content), "children are not shown at the old reveal blend");
        }
    }
    Check(!motion::ContentFitsPane(Rect{}, Rect{ 0, 0, 10, 10 }), "empty pane shows nothing");
    Check(!motion::ContentFitsPane(Rect{ 0, 0, 10, 10 }, Rect{}), "empty content shows nothing");
}

// Every pixel of old-minus-new is covered by the exposure; no exposure pixel lies
// outside old (grown by the margin).
bool Covered(const motion::Exposure& e, int x, int y) {
    for (int i = 0; i < e.count; ++i) {
        const Rect& r = e.rects[static_cast<std::size_t>(i)];
        if (x >= r.left && x < r.right && y >= r.top && y < r.bottom) return true;
    }
    return false;
}

bool Inside(const Rect& r, int x, int y) { return x >= r.left && x < r.right && y >= r.top && y < r.bottom; }

void ExposureChecks() {
    const int margin = 2, corner = 8;
    const std::vector<std::pair<Rect, Rect>> moves = {
        { { 0, 10, 40, 100 }, { 3, 10, 60, 100 } },     // open frame: left moves right, right grows
        { { 12, 10, 352, 100 }, { 9, 10, 300, 100 } },  // close frame: left moves left, right shrinks
        { { 12, 10, 352, 100 }, { 12, 10, 352, 80 } },  // bottom shrinks (resize)
        { { 12, 20, 352, 100 }, { 12, 10, 352, 100 } }, // top grows
        { { 0, 0, 50, 50 }, { 100, 100, 150, 150 } },   // disjoint
        { { 0, 0, 50, 50 }, {} },                       // hidden
        { { 5, 5, 90, 90 }, { 20, 20, 60, 60 } },       // shrink on all sides
    };
    for (const auto& [oldRect, newRect] : moves) {
        const motion::Exposure e = motion::ExposedByMove(oldRect, newRect, corner, margin);
        bool covered = true, bounded = true;
        const Rect grown = motion::Inflate(oldRect, margin);
        for (int y = -5; y < 160; ++y) {
            for (int x = -5; x < 160; ++x) {
                if (Inside(oldRect, x, y) && !Inside(newRect, x, y) && !Covered(e, x, y)) covered = false;
                if (Covered(e, x, y) && !Inside(grown, x, y)) bounded = false;
            }
        }
        Check(covered, "exposure covers every pixel the backdrop uncovered");
        Check(bounded, "exposure stays inside the old rect plus the AA margin");
        Check(e.count <= 8, "at most four strips and four corners");
        // The new rounded corners cut away pixels the old shape painted.
        if (!motion::IsEmpty(motion::Intersect(oldRect, newRect))) {
            const Rect tl{ newRect.left, newRect.top, newRect.left + corner, newRect.top + corner };
            const Rect overlap = motion::Intersect(tl, oldRect);
            bool cornerCovered = true;
            for (int y = overlap.top; y < overlap.bottom; ++y)
                for (int x = overlap.left; x < overlap.right; ++x)
                    if (!Covered(e, x, y)) cornerCovered = false;
            Check(cornerCovered, "the new top-left rounded corner is repainted underneath");
        }
    }
    const Rect same{ 12, 10, 352, 100 };
    Check(motion::ExposedByMove(same, same, corner, margin).count == 0, "an unchanged backdrop exposes nothing");
    Check(motion::ExposedByMove(Rect{}, same, corner, margin).count == 0, "a first placement exposes nothing");
    // Growing to the right only (open frame without left motion): no strip at the right edge.
    const motion::Exposure grow = motion::ExposedByMove(Rect{ 12, 10, 200, 100 }, Rect{ 12, 10, 260, 100 }, 0, margin);
    Check(grow.count == 0, "growing to the right uncovers nothing");
}

// Pointer sweeping down the tab column at `speed` px/ms, polled every `pollMs`.
int SweepSwitches(bool intent, double speed, double pollMs, int* finalActive, int* pollsAfterStop) {
    const int tabH = 38, firstTop = 100, tabs = 6, x = 40;
    const int startY = firstTop + tabH / 2;
    const int endY = firstTop + 5 * tabH + tabH / 2;
    motion::TabHoverIntent state{};
    int active = 0, switches = 0;
    double t = 0.0;
    *pollsAfterStop = -1;
    const double travelMs = (endY - startY) / speed;
    for (int poll = 0; poll < 400; ++poll, t += pollMs) {
        const double y = t < travelMs ? startY + speed * t : endY;
        const int py = static_cast<int>(y);
        const int hovered = (py - firstTop) / tabH;
        const int tab = hovered >= 0 && hovered < tabs ? hovered : -1;
        bool doSwitch = false;
        if (intent) {
            doSwitch = motion::DecideTabHover(state, tab, active, x, py, static_cast<std::int64_t>(t),
                layout::kLeftPaneTabHoverStillDip, layout::kLeftPaneTabHoverDwellMs) == motion::TabHoverDecision::Switch;
        } else {
            doSwitch = tab >= 0 && tab != active; // 0.9.6.0 rule: every differing poll
        }
        if (doSwitch) {
            active = tab;
            ++switches;
            if (tab == 5 && *pollsAfterStop < 0) *pollsAfterStop = t >= travelMs ? static_cast<int>((t - travelMs) / pollMs) : 0;
        }
    }
    *finalActive = active;
    return switches;
}

void HoverIntentChecks() {
    int finalActive = -1, after = -1;
    // 500 DIP/s sweep (0.5 px/ms) polled at the old 62.5 ms (SetTimer(60)) cadence.
    const int oldSwitches = SweepSwitches(false, 0.5, 62.5, &finalActive, &after);
    Check(oldSwitches >= 3, "model: the old rule switched through intermediate tabs");
    const int newSwitches = SweepSwitches(true, 0.5, 15.625, &finalActive, &after);
    Check(newSwitches == 1, "hover intent: a fast sweep switches exactly once");
    Check(finalActive == 5, "hover intent: the sweep lands on Settings");
    Check(after >= 0 && after <= 2, "hover intent: Settings switches within two polls of the pointer stopping");
    // A slow sweep may switch on the way (deliberate dwell) but always lands.
    SweepSwitches(true, 0.15, 15.625, &finalActive, &after);
    Check(finalActive == 5, "hover intent: a slow sweep lands on Settings too");

    motion::TabHoverIntent s{};
    Check(motion::DecideTabHover(s, 2, 2, 10, 10, 0, 4, 90) == motion::TabHoverDecision::None,
        "hovering the active tab does nothing");
    Check(motion::DecideTabHover(s, 3, 2, 10, 50, 16, 4, 90) == motion::TabHoverDecision::Wait,
        "a moving pointer on a new tab waits");
    Check(motion::DecideTabHover(s, 3, 2, 11, 51, 32, 4, 90) == motion::TabHoverDecision::Switch,
        "a (nearly) still pointer switches on the next poll");
    motion::TabHoverIntent jitter{};
    int y = 50;
    motion::TabHoverDecision last = motion::TabHoverDecision::None;
    std::int64_t switchedAt = -1;
    for (std::int64_t t = 0; t <= 200 && switchedAt < 0; t += 16) {
        y += (t / 16) % 2 == 0 ? 6 : -6; // jitters > still threshold, stays on tab 4
        last = motion::DecideTabHover(jitter, 4, 1, 10, y, t, 4, 90);
        if (last == motion::TabHoverDecision::Switch) switchedAt = t;
    }
    Check(switchedAt >= 90 && switchedAt <= 112, "a jittering pointer switches after the dwell");
    motion::TabHoverIntent first{};
    Check(motion::DecideTabHover(first, 3, 0, 10, 10, 0, 4, 90) == motion::TabHoverDecision::Wait,
        "the first sample has no velocity yet: wait one poll");
}

void RepaintAndCacheChecks() {
    int repainted = 0;
    for (int tab = 0; tab < 6; ++tab) repainted += motion::TabNeedsRepaint(tab, 1, 5, false) ? 1 : 0;
    Check(repainted == 2, "a section switch repaints only the old and new active tab");
    repainted = 0;
    for (int tab = 0; tab < 6; ++tab) repainted += motion::TabNeedsRepaint(tab, 1, 5, true) ? 1 : 0;
    Check(repainted == 6, "shown/moved tabs all repaint");

    const motion::RegionShape a{ 120, 32, 8, 1 };
    Check(a == motion::RegionShape{ 120, 32, 8, 1 }, "same shape reuses the region");
    Check(!(a == motion::RegionShape{ 121, 32, 8, 1 }), "a width change (language) misses");
    Check(!(a == motion::RegionShape{ 120, 32, 12, 1 }), "a radius change (DPI) misses");
    Check(!(a == motion::RegionShape{ 120, 32, 8, 0 }), "a kind change misses");
    Check(!motion::RegionShape{}.Valid(), "a forgotten entry never matches a real shape");
    Check(!(motion::RegionShape{} == a), "a forgotten entry misses");

    motion::SwitchWork work{};
    work.placed = 26;
    work.syncPaints = 30;
    work.Reset();
    Check(work.placed == 0 && work.syncPaints == 0 && work.parentInvalidations == 0, "work counters reset per switch");
}

void StatsChecks() {
    motion::FrameStats stats{};
    Check(!motion::StatsDue(stats, 1000, 0, 0, false, 2000, true), "no frames: no line");
    stats.Add(4.0, -1.0, 20, 12);
    stats.Add(6.0, 16.0, 20, 12);
    stats.Add(8.0, 18.0, 20, 12);
    Check(stats.frames == 3 && std::fabs(stats.MeanMs() - 6.0) < 1e-9 && stats.maxMs == 8.0, "frame cost mean/max");
    Check(stats.gaps == 2 && std::fabs(stats.MeanGapMs() - 17.0) < 1e-9 && stats.maxGapMs == 18.0,
        "the first frame of a glide has no gap");
    Check(stats.moved == 60 && stats.painted == 36, "moved/painted accumulate");
    Check(motion::StatsDue(stats, 300, 0, 0, false, 2000, true), "a settled glide logs once");
    Check(!motion::StatsDue(stats, 1000, 900, 500, true, 2000, true), "rate limit: not twice within the interval");
    Check(!motion::StatsDue(stats, 1000, 900, 0, false, 2000, false), "a running glide waits a full interval");
    Check(motion::StatsDue(stats, 3000, 900, 0, false, 2000, false), "a long glide logs per interval");
    stats.Reset();
    Check(stats.frames == 0 && stats.sumMs == 0.0, "stats reset after a line");
}

void PacerChecks() {
    Check(motion::FramePeriodUs(60, layout::kPaneFrameMinHz, layout::kPaneFrameMaxHz) == 16'667, "60 Hz period");
    Check(motion::FramePeriodUs(0, layout::kPaneFrameMinHz, layout::kPaneFrameMaxHz) == 16'667, "unknown rate = 60 Hz");
    Check(motion::FramePeriodUs(144, layout::kPaneFrameMinHz, layout::kPaneFrameMaxHz) == 8'333, "144 Hz clamps to 120");
    Check(motion::FramePeriodUs(30, layout::kPaneFrameMinHz, layout::kPaneFrameMaxHz) == 20'000, "30 Hz clamps to 50");
    Check(motion::FramePeriodUs(120, layout::kPaneFrameMinHz, layout::kPaneFrameMaxHz) == 8'333, "120 Hz period");
    motion::FrameGate gate;
    Check(gate.TryPost(), "the first frame posts");
    Check(!gate.TryPost(), "no second post while one is in flight");
    gate.Consumed();
    Check(gate.TryPost(), "posting resumes once consumed");

    constexpr double kTick = 15.625;
    Check(std::fabs(motion::TickQuantizedIntervalMs(16.0, kTick) - 31.25) < 1e-9, "SetTimer(16) = 31.25 ms on the default tick");
    Check(std::fabs(motion::TickQuantizedIntervalMs(layout::kPaneScrollTimerRequestMs, kTick) - kTick) < 1e-9,
        "the fallback request fires every tick");
    Check(std::fabs(motion::TickQuantizedIntervalMs(quicksift::ui::tokens::kAnimationTimerRequestMs, kTick) - kTick) < 1e-9,
        "the animation request fires every tick");
    Check(std::fabs(motion::TickQuantizedIntervalMs(layout::kLeftPaneOpenHoverPollMs, kTick) - kTick) < 1e-9,
        "the open-pane hover poll fires every tick");
    Check(std::fabs(motion::TickQuantizedIntervalMs(layout::kAutoHidePollMs, kTick) - 62.5) < 1e-9,
        "the closed-pane poll fires every fourth tick");
    Check(std::fabs(motion::TickQuantizedIntervalMs(16.0, 1.0) - 16.0) < 1e-9, "a 1 ms clock delivers the request");
    Check(std::fabs(motion::TickQuantizedIntervalMs(5.0, 1.0) - 10.0) < 1e-9, "USER_TIMER_MINIMUM clamp");
    // A 180 ms pane open gets ~6 frames at 32 Hz and ~12 at 64 Hz.
    const double frames32 = quicksift::ui::tokens::kMotionStandardMs / motion::TickQuantizedIntervalMs(16.0, kTick);
    const double frames64 = quicksift::ui::tokens::kMotionStandardMs /
        motion::TickQuantizedIntervalMs(quicksift::ui::tokens::kAnimationTimerRequestMs, kTick);
    Check(frames32 < 6.0 && frames64 > 11.0, "the open animation gets twice the frames");
}

void ConstantChecks() {
    Check(layout::kLeftPaneTabHoverStillDip > 0 && layout::kLeftPaneTabHoverStillDip <= 8, "still threshold is small");
    Check(layout::kLeftPaneTabHoverDwellMs >= 60 && layout::kLeftPaneTabHoverDwellMs <= 150, "dwell is short");
    Check(layout::kLeftPaneOpenHoverPollMs < 15.625, "open-pane poll is below one tick");
    Check(layout::kPaneScrollTimerRequestMs < 15.625, "fallback scroll timer is below one tick");
    Check(quicksift::ui::tokens::kAnimationTimerRequestMs < 15.625, "animation request is below one tick");
    Check(layout::kPaneFrameMinHz < layout::kPaneFrameMaxHz, "pacer clamp is ordered");
    Check(layout::kPaneScrollStatsLogIntervalMs >= 1000 && layout::kPaneTabSwitchLogIntervalMs >= 1000,
        "timing lines are rate-limited to at most one per second");
    Check(layout::kLeftPaneEdgeRepaintMarginDip >= 1, "edge repaint margin covers the AA fringe");
}
} // namespace

int main() {
    RevealChecks();
    ExposureChecks();
    HoverIntentChecks();
    RepaintAndCacheChecks();
    StatsChecks();
    PacerChecks();
    ConstantChecks();
    std::printf("left_pane_motion_checks: %d checks, %d failures\n", gChecks, gFailures);
    return gFailures == 0 ? 0 : 1;
}
