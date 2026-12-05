// Pure smooth-scroll model for the scrollable left pane (no Win32), so easing,
// clamping, settling, wheel accumulation, precision-touchpad pass-through and
// reduced motion are checkable on any OS (scripts/checks/smooth_scroll_checks.cpp).
//
// The drawn offset eases toward a clamped target with a first-order exponential
// (the overdamped limit of a critically damped spring): every frame
//     position += (target - position) * (1 - exp(-dt / tau))
// The factor is in [0, 1], so the position moves monotonically toward the target
// and never passes it; the target is always clamped to [0, MaxScroll], so the
// position can never leave the clamps either (no over-scroll at the top or the
// bottom - the 0.9.6.0 Settings over-scroll fix stays an invariant). Applied
// offsets are whole pixels (Displayed); the sub-pixel position only steers the curve.
// Within `settlePx` of the target the position snaps to it and the animation ends,
// so the frame timer can stop. Nothing here allocates.
#pragma once

#include "core/pane_scroll_policy.h"

#include <cmath>

namespace quicksift::core::pane {

struct SmoothScroll {
    int target = 0;         // clamped destination (px)
    double position = 0.0;  // eased position (px), always within [0, MaxScroll]
    bool animating = false; // a frame step is still needed
};

// Whole-pixel offset to apply for the current position.
[[nodiscard]] inline int Displayed(const SmoothScroll& scroll) noexcept {
    return static_cast<int>(std::lround(scroll.position));
}

// Stop at `offset` (settled: target == position == offset).
inline void SettleAt(SmoothScroll& scroll, int offset) noexcept {
    scroll.target = offset;
    scroll.position = static_cast<double>(offset);
    scroll.animating = false;
}

// The applied offset is the truth: when the model is idle, or the offset was
// changed elsewhere (layout re-clamp, tab switch), start from it.
inline void SyncToOffset(SmoothScroll& scroll, int appliedOffset) noexcept {
    if (!scroll.animating || Displayed(scroll) != appliedOffset) SettleAt(scroll, appliedOffset);
}

// Content or viewport changed while animating: keep both ends inside the clamps.
inline void ClampSmooth(SmoothScroll& scroll, int contentHeight, int viewportHeight) noexcept {
    const int maxScroll = MaxScroll(contentHeight, viewportHeight);
    scroll.target = ClampScroll(scroll.target, contentHeight, viewportHeight);
    if (scroll.position < 0.0) scroll.position = 0.0;
    if (scroll.position > static_cast<double>(maxScroll)) scroll.position = static_cast<double>(maxScroll);
    if (scroll.animating && Displayed(scroll) == scroll.target &&
        std::fabs(static_cast<double>(scroll.target) - scroll.position) <= 0.5) {
        SettleAt(scroll, scroll.target);
    }
}

// Animated (or, with `animate` false - reduced motion - instant) scroll to an
// absolute target. Returns true when the destination changed.
inline bool SmoothScrollTo(SmoothScroll& scroll, int appliedOffset, long long target,
    int contentHeight, int viewportHeight, bool animate) noexcept {
    SyncToOffset(scroll, appliedOffset);
    const int clamped = ScrollBy(0, target, contentHeight, viewportHeight);
    const bool changed = clamped != scroll.target;
    scroll.target = clamped;
    if (!animate) {
        SettleAt(scroll, clamped);
        return changed;
    }
    scroll.animating = std::fabs(static_cast<double>(clamped) - scroll.position) > 0.0;
    return changed;
}

// Relative animated scroll. Wheel notches arriving mid-animation accumulate into
// the destination (target + delta), not into the drawn position, so a fast spin
// travels the full distance and keeps its momentum.
inline bool SmoothScrollBy(SmoothScroll& scroll, int appliedOffset, long long delta,
    int contentHeight, int viewportHeight, bool animate) noexcept {
    SyncToOffset(scroll, appliedOffset);
    return SmoothScrollTo(scroll, appliedOffset, static_cast<long long>(scroll.target) + delta,
        contentHeight, viewportHeight, animate);
}

// Precision touchpad (or thumb drag): the finger already supplies the motion, so
// the content tracks it 1:1 at once. A running ease keeps its remaining distance.
// Returns true when the applied whole-pixel offset or the destination changed.
inline bool ScrollDirectBy(SmoothScroll& scroll, int appliedOffset, long long delta,
    int contentHeight, int viewportHeight) noexcept {
    SyncToOffset(scroll, appliedOffset);
    const int beforeTarget = scroll.target;
    const int maxScroll = MaxScroll(contentHeight, viewportHeight);
    double position = scroll.position + static_cast<double>(delta);
    if (position < 0.0) position = 0.0;
    if (position > static_cast<double>(maxScroll)) position = static_cast<double>(maxScroll);
    scroll.position = position;
    scroll.target = ScrollBy(scroll.target, delta, contentHeight, viewportHeight);
    if (!scroll.animating) {
        SettleAt(scroll, Displayed(scroll));
    } else if (std::fabs(static_cast<double>(scroll.target) - scroll.position) <= 0.5) {
        SettleAt(scroll, scroll.target);
    }
    return Displayed(scroll) != appliedOffset || scroll.target != beforeTarget;
}

// One frame: advance by `elapsedMs` (capped at `maxStepMs`, so a stalled frame
// never jumps) toward the target with time constant `timeConstantMs`. Returns the
// whole-pixel offset to apply. A non-positive time constant settles at once.
inline int StepSmoothScroll(SmoothScroll& scroll, double elapsedMs, double timeConstantMs,
    double settlePx, double maxStepMs) noexcept {
    if (!scroll.animating) return Displayed(scroll);
    if (timeConstantMs <= 0.0) {
        SettleAt(scroll, scroll.target);
        return scroll.target;
    }
    double dt = elapsedMs;
    if (!(dt > 0.0)) return Displayed(scroll); // no time passed (or NaN): no step
    if (maxStepMs > 0.0 && dt > maxStepMs) dt = maxStepMs;
    const double factor = 1.0 - std::exp(-dt / timeConstantMs);
    const double target = static_cast<double>(scroll.target);
    scroll.position += (target - scroll.position) * factor;
    if (std::fabs(target - scroll.position) <= settlePx) SettleAt(scroll, scroll.target);
    return Displayed(scroll);
}

// Wheel input kind. WM_MOUSEWHEEL deltas that are not whole notches (multiples of
// WHEEL_DELTA) come from a precision touchpad or a free-spinning high-resolution
// wheel; such a gesture tracks 1:1. For `holdMs` after a precise delta the stream
// stays direct, so a whole-notch delta inside the same gesture does not switch to
// easing halfway (no stutter).
struct WheelInputState { long long lastPreciseMs = 0; bool seenPrecise = false; };
[[nodiscard]] inline bool IsPreciseWheel(WheelInputState& state, int wheelDelta, long long nowMs,
    int holdMs) noexcept {
    if (wheelDelta % kWheelDeltaPerNotch != 0) {
        state.lastPreciseMs = nowMs;
        state.seenPrecise = true;
        return true;
    }
    if (!state.seenPrecise) return false;
    const long long since = nowMs - state.lastPreciseMs;
    return since >= 0 && since <= holdMs;
}

} // namespace quicksift::core::pane
