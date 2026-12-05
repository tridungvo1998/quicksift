// OWNER: Portable checks for the 0.9.6.0 smooth pane scroll and hover repaint rule
// (core/smooth_scroll_policy.h, core::hover in core/pane_scroll_policy.h, constants
// in ui/ui_layout_metrics.h): convergence, no overshoot past the clamps, settling
// (the frame timer stops), wheel accumulation, precision-touchpad pass-through,
// reduced motion = instant, DPI scaling of the wheel step, frame-jitter invariance,
// the stall cap, and "repaint only on a real hover change".
//
//   g++ -std=c++20 -O2 -Isrc scripts/checks/smooth_scroll_checks.cpp <core lib>

#include "core/smooth_scroll_policy.h"
#include "ui/ui_layout_metrics.h"

#include <cmath>
#include <cstdio>

namespace {
int gFailures = 0;
int gChecks = 0;
void Check(bool condition, const char* label) {
    ++gChecks;
    if (!condition) { ++gFailures; std::printf("FAIL: %s\n", label); }
}

namespace pane = quicksift::core::pane;
namespace hover = quicksift::core::hover;
namespace layout = quicksift::ui::layout;

constexpr double kFrame = static_cast<double>(layout::kPaneScrollFrameMs);
constexpr double kTau = layout::kPaneSmoothScrollTimeConstantMs;
constexpr double kSettle = layout::kPaneSmoothScrollSettlePx;
constexpr double kMaxStep = layout::kPaneSmoothScrollMaxStepMs;
constexpr int kContent = 2000;
constexpr int kView = 600; // MaxScroll 1400

int Step(pane::SmoothScroll& s, double ms = kFrame) {
    return pane::StepSmoothScroll(s, ms, kTau, kSettle, kMaxStep);
}

// Frames until settled (animating == false), checking every frame on the way:
// whole-pixel offsets inside the clamps, monotonic toward the target, never past it.
struct Run { int frames = 0; bool monotonic = true; bool inClamps = true; bool neverPast = true; int last = 0; };
Run RunToRest(pane::SmoothScroll& s, int applied, int maxScroll, int frameLimit = 1000) {
    Run run;
    int previous = applied;
    const int target = s.target;
    const bool up = target < applied;
    while (s.animating && run.frames < frameLimit) {
        const int next = Step(s);
        ++run.frames;
        if (next < 0 || next > maxScroll) run.inClamps = false;
        if (up ? next > previous : next < previous) run.monotonic = false;
        if (up ? next < target : next > target) run.neverPast = false;
        if (s.position < 0.0 || s.position > maxScroll) run.inClamps = false;
        previous = next;
    }
    run.last = previous;
    return run;
}

int Notch(int dpi) { // DipToPx(kWheelLinePixelsDip) * 3 lines for one WHEEL_DELTA
    pane::WheelAccumulator wheel{};
    const int linePx = (pane::kWheelLinePixelsDip * dpi + 48) / 96;
    return pane::TakeWheelPixels(wheel, -120, linePx, pane::kDefaultWheelLines);
}

void ConvergenceAndSettling() {
    const int maxScroll = pane::MaxScroll(kContent, kView);
    pane::SmoothScroll s{};
    Check(pane::SmoothScrollBy(s, 0, 48, kContent, kView, true), "one notch sets a new target");
    Check(s.animating && s.target == 48, "one notch: animating toward 48");
    const Run one = RunToRest(s, 0, maxScroll);
    Check(!s.animating && one.last == 48 && pane::Displayed(s) == 48, "one notch settles exactly on 48");
    Check(one.monotonic && one.neverPast && one.inClamps, "one notch: monotonic, no overshoot, in clamps");
    // ~165 ms at tau 36 ms: within 14 frames (224 ms), but not a jump (>= 5 frames).
    Check(one.frames >= 5 && one.frames <= 14, "one notch settles in 5..14 frames");
    Check(Step(s) == 48 && !s.animating, "settled: further frames change nothing (timer may stop)");

    pane::SmoothScroll far{};
    (void)pane::SmoothScrollBy(far, 0, 480, kContent, kView, true);
    const Run ten = RunToRest(far, 0, maxScroll);
    Check(!far.animating && ten.last == 480, "ten notches settle on 480");
    Check(ten.frames <= 20, "ten notches settle within 20 frames (~320 ms)");
    Check(ten.frames > one.frames, "longer distance takes longer, logarithmically");
    Check(ten.monotonic && ten.neverPast && ten.inClamps, "ten notches: monotonic, no overshoot");

    // Upward too.
    pane::SmoothScroll up{};
    pane::SettleAt(up, 700);
    (void)pane::SmoothScrollBy(up, 700, -300, kContent, kView, true);
    const Run back = RunToRest(up, 700, maxScroll);
    Check(back.last == 400 && back.monotonic && back.neverPast, "upward ease lands on 400, no overshoot");

    // Zero time constant settles at once (defensive).
    pane::SmoothScroll zero{};
    (void)pane::SmoothScrollBy(zero, 0, 90, kContent, kView, true);
    Check(pane::StepSmoothScroll(zero, kFrame, 0.0, kSettle, kMaxStep) == 90 && !zero.animating,
        "non-positive tau settles immediately");
    // No elapsed time: no step, still animating.
    pane::SmoothScroll still{};
    (void)pane::SmoothScrollBy(still, 0, 90, kContent, kView, true);
    Check(Step(still, 0.0) == 0 && still.animating, "dt 0 does not move");
    Check(Step(still, -5.0) == 0 && still.animating, "negative dt (clock step back) does not move");
}

void Clamps() {
    const int maxScroll = pane::MaxScroll(kContent, kView);
    pane::SmoothScroll s{};
    // Over-scroll at the top (the Settings "clump" invariant): no target below 0.
    Check(!pane::SmoothScrollBy(s, 0, -48, kContent, kView, true), "notch up at the top changes nothing");
    Check(s.target == 0 && !s.animating && pane::Displayed(s) == 0, "top: target stays 0, not animating");
    // A huge spin toward the bottom clamps to MaxScroll and eases there without passing it.
    Check(pane::SmoothScrollBy(s, 0, 1'000'000'000LL, kContent, kView, true), "huge delta clamps");
    Check(s.target == maxScroll, "target clamped to MaxScroll");
    const Run run = RunToRest(s, 0, maxScroll);
    Check(run.last == maxScroll && run.inClamps && run.neverPast, "eases to the bottom without over-scroll");
    Check(!pane::SmoothScrollBy(s, maxScroll, 48, kContent, kView, true), "notch down at the bottom: no change");
    // Reverse spin from the bottom to far above the top: clamps at 0.
    (void)pane::SmoothScrollBy(s, maxScroll, -5'000'000'000LL, kContent, kView, true);
    Check(s.target == 0, "huge negative delta clamps to 0");
    const Run top = RunToRest(s, maxScroll, maxScroll);
    Check(top.last == 0 && top.inClamps && top.neverPast, "eases to the top without over-scroll");
    // Content shorter than the viewport: never scrolls.
    pane::SmoothScroll small{};
    Check(!pane::SmoothScrollBy(small, 0, 48, 500, kView, true) && small.target == 0, "no overflow: no scroll");
    // Content shrinks mid-ease: target and position re-clamp.
    pane::SmoothScroll shrink{};
    (void)pane::SmoothScrollBy(shrink, 0, 1200, kContent, kView, true);
    (void)Step(shrink); (void)Step(shrink); (void)Step(shrink);
    pane::ClampSmooth(shrink, 900, kView); // MaxScroll 300
    Check(shrink.target == 300 && shrink.position <= 300.0 && shrink.position >= 0.0, "ClampSmooth re-clamps both ends");
    const Run rest = RunToRest(shrink, pane::Displayed(shrink), 300);
    Check(rest.last == 300 && rest.inClamps, "re-clamped ease settles inside the new clamps");
}

void Accumulation() {
    const int maxScroll = pane::MaxScroll(kContent, kView);
    pane::SmoothScroll s{};
    int applied = 0;
    (void)pane::SmoothScrollBy(s, applied, 48, kContent, kView, true);
    applied = Step(s);
    Check(applied > 0 && applied < 48, "first frame moves part of the notch");
    // Two more notches while moving: they add to the TARGET, not the drawn position.
    (void)pane::SmoothScrollBy(s, applied, 48, kContent, kView, true);
    (void)pane::SmoothScrollBy(s, applied, 48, kContent, kView, true);
    Check(s.target == 144, "notches accumulate into the target (3 x 48)");
    Check(pane::Displayed(s) == applied, "accumulating does not jump the drawn position");
    const Run run = RunToRest(s, applied, maxScroll);
    Check(run.last == 144 && run.monotonic && run.neverPast, "accumulated ease lands on 144");
    // Direction change mid-ease retargets smoothly (no jump, no overshoot).
    pane::SmoothScroll rev{};
    pane::SettleAt(rev, 500);
    (void)pane::SmoothScrollBy(rev, 500, 240, kContent, kView, true);
    int at = Step(rev);
    at = Step(rev);
    (void)pane::SmoothScrollBy(rev, at, -480, kContent, kView, true);
    Check(rev.target == 260 && pane::Displayed(rev) == at, "reverse notch retargets from the target, no jump");
    const Run r = RunToRest(rev, at, maxScroll);
    Check(r.last == 260 && r.neverPast && r.inClamps, "reversed ease lands on 260");
    // The applied offset changed elsewhere (layout re-clamp, tab switch): re-sync.
    pane::SmoothScroll sync{};
    (void)pane::SmoothScrollBy(sync, 0, 300, kContent, kView, true);
    (void)Step(sync);
    pane::SyncToOffset(sync, 10);
    Check(!sync.animating && sync.target == 10 && pane::Displayed(sync) == 10, "external offset re-syncs the model");
}

void ReducedMotionAndDirect() {
    const int maxScroll = pane::MaxScroll(kContent, kView);
    pane::SmoothScroll s{};
    Check(pane::SmoothScrollBy(s, 0, 144, kContent, kView, false), "reduced motion: scroll applies");
    Check(!s.animating && pane::Displayed(s) == 144 && s.target == 144, "reduced motion is instant");
    Check(pane::SmoothScrollTo(s, 144, 10'000, kContent, kView, false) && pane::Displayed(s) == maxScroll,
        "reduced motion: absolute target clamps instantly");
    // Reduced motion mid-ease (setting toggled): lands instantly on the new target.
    pane::SmoothScroll mid{};
    (void)pane::SmoothScrollBy(mid, 0, 300, kContent, kView, true);
    const int at = Step(mid);
    (void)pane::SmoothScrollBy(mid, at, 48, kContent, kView, false);
    Check(!mid.animating && pane::Displayed(mid) == 348, "reduced motion mid-ease: instant at target + delta");

    // Precision touchpad: 1:1 and immediate, no easing, clamped.
    pane::SmoothScroll pad{};
    Check(pane::ScrollDirectBy(pad, 0, 7, kContent, kView), "direct delta applies");
    Check(!pad.animating && pane::Displayed(pad) == 7, "direct delta is immediate (no lag)");
    Check(pane::ScrollDirectBy(pad, 7, 5, kContent, kView) && pane::Displayed(pad) == 12, "direct deltas add 1:1");
    Check(!pane::ScrollDirectBy(pad, 12, 0, kContent, kView), "zero direct delta: no change");
    Check(pane::ScrollDirectBy(pad, 12, -100, kContent, kView) && pane::Displayed(pad) == 0, "direct clamps at the top");
    Check(!pane::ScrollDirectBy(pad, 0, -3, kContent, kView), "direct at the top edge: no change");
    pane::SettleAt(pad, maxScroll);
    Check(!pane::ScrollDirectBy(pad, maxScroll, 9, kContent, kView) && pane::Displayed(pad) == maxScroll,
        "direct at the bottom edge: no over-scroll");
    // Direct during an ease: the content moves with the finger, the ease keeps its remainder.
    pane::SmoothScroll both{};
    (void)pane::SmoothScrollBy(both, 0, 200, kContent, kView, true);
    const int a = Step(both);
    (void)pane::ScrollDirectBy(both, a, 10, kContent, kView);
    Check(pane::Displayed(both) == a + 10 && both.target == 210 && both.animating, "direct during ease shifts both ends");
    const Run run = RunToRest(both, a + 10, maxScroll);
    Check(run.last == 210, "ease after a direct delta lands on the shifted target");
}

void WheelKinds() {
    pane::WheelInputState state{};
    const int hold = layout::kPaneSmoothScrollPrecisionHoldMs;
    Check(!pane::IsPreciseWheel(state, 120, 1000, hold), "whole notch, no gesture: eased");
    Check(!pane::IsPreciseWheel(state, -240, 1010, hold), "two notches: eased");
    Check(pane::IsPreciseWheel(state, 30, 1020, hold), "sub-notch delta: precise");
    Check(pane::IsPreciseWheel(state, -7, 1030, hold), "negative sub-notch delta: precise");
    Check(pane::IsPreciseWheel(state, 120, 1030 + hold, hold), "whole delta inside the gesture stays direct");
    Check(!pane::IsPreciseWheel(state, 120, 1031 + hold + hold, hold), "after the hold a notch eases again");
    Check(!pane::IsPreciseWheel(state, 120, 900, hold), "clock step back: eased (no stuck direct mode)");
    // DPI scaling of the step: one notch = 3 lines x 16 DIP.
    Check(Notch(96) == 48 && Notch(144) == 72 && Notch(192) == 96, "notch step scales with DPI (48/72/96 px)");
    Check(Notch(120) == 60, "125% DPI: 60 px per notch");
    // Settling time is DPI-independent in frames for the same DIP distance.
    pane::SmoothScroll lo{}, hi{};
    (void)pane::SmoothScrollBy(lo, 0, Notch(96), 100'000, kView, true);
    (void)pane::SmoothScrollBy(hi, 0, Notch(192), 100'000, kView, true);
    const Run rl = RunToRest(lo, 0, 100'000);
    const Run rh = RunToRest(hi, 0, 100'000);
    Check(rh.frames - rl.frames <= 2, "200% DPI notch settles within 2 frames of 100%");
}

void TimeBased() {
    // Exponential steps compose: two 8 ms frames == one 16 ms frame (timer jitter
    // does not change the curve).
    pane::SmoothScroll a{}, b{};
    (void)pane::SmoothScrollBy(a, 0, 1000, kContent, kView, true);
    (void)pane::SmoothScrollBy(b, 0, 1000, kContent, kView, true);
    (void)Step(a, 8.0); (void)Step(a, 8.0);
    (void)Step(b, 16.0);
    Check(std::fabs(a.position - b.position) < 1e-6, "2 x 8 ms == 1 x 16 ms");
    // A stalled frame advances by kMaxStep at most (no jump to the target).
    pane::SmoothScroll stall{};
    pane::SmoothScroll capped{};
    (void)pane::SmoothScrollBy(stall, 0, 1000, kContent, kView, true);
    (void)pane::SmoothScrollBy(capped, 0, 1000, kContent, kView, true);
    (void)Step(stall, 1000.0);
    (void)Step(capped, kMaxStep);
    Check(std::fabs(stall.position - capped.position) < 1e-9 && stall.animating, "stall capped at kMaxStep");
    // Whole pixels only, always.
    pane::SmoothScroll px{};
    (void)pane::SmoothScrollBy(px, 0, 333, kContent, kView, true);
    bool whole = true;
    for (int i = 0; i < 40 && px.animating; ++i) {
        const int v = Step(px, 13.7);
        if (v != pane::Displayed(px) || static_cast<double>(v) != std::round(px.position)) whole = false;
    }
    Check(whole, "applied offsets are whole pixels of the eased position");
    // Leading edge (the app steps once with one frame of dt when an ease starts):
    pane::SmoothScroll lead{};
    (void)pane::SmoothScrollBy(lead, 0, 48, kContent, kView, true);
    const int first = Step(lead);
    Check(first >= 10 && first <= 24, "first frame of a notch moves ~1/3 of it (responsive, not a jump)");
    // Constants are sane.
    Check(layout::kPaneScrollFrameMs == 16, "frame period 16 ms");
    Check(kTau > 0.0 && kTau <= 80.0, "time constant in (0, 80] ms");
    Check(kSettle > 0.0 && kSettle <= 0.5, "settle threshold at most half a pixel (exact landing)");
    Check(kMaxStep >= kFrame && kMaxStep <= 4 * kFrame, "stall cap between 1 and 4 frames");
}

void Hover() {
    Check(hover::Transition(false, false) == hover::Change::None, "cold -> cold: none");
    Check(hover::Transition(true, true) == hover::Change::None, "hot -> hot (mouse move inside): none");
    Check(hover::Transition(false, true) == hover::Change::Enter, "cold -> hot: enter");
    Check(hover::Transition(true, false) == hover::Change::Leave, "hot -> cold: leave");
    Check(!hover::NeedsRepaint(true, true) && !hover::NeedsRepaint(false, false), "no change: no repaint");
    Check(hover::NeedsRepaint(false, true) && hover::NeedsRepaint(true, false), "change: one repaint");
    // A stream of moves inside one button repaints once.
    bool hot = false;
    int repaints = 0;
    for (int i = 0; i < 50; ++i) {
        if (hover::NeedsRepaint(hot, true)) ++repaints;
        hot = true;
    }
    if (hover::NeedsRepaint(hot, false)) ++repaints;
    hot = false;
    if (hover::NeedsRepaint(hot, false)) ++repaints; // stale second leave
    Check(repaints == 2, "50 moves + leave + stale leave = 2 repaints");
    static_assert(hover::Transition(false, true) == hover::Change::Enter);
}
} // namespace

int main() {
    ConvergenceAndSettling();
    Clamps();
    Accumulation();
    ReducedMotionAndDirect();
    WheelKinds();
    TimeBased();
    Hover();
    std::printf("smooth_scroll_checks: %d checks, %d failures\n", gChecks, gFailures);
    return gFailures == 0 ? 0 : 1;
}
