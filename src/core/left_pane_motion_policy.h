// OWNER: Pure policies for the left pane's open animation, tab switching and
// scroll frames (no Win32), so the geometry and the counting rules are checkable
// on any OS (scripts/checks/left_pane_motion_checks.cpp):
//   * ContentFitsPane    - pane children (laid out at the OPEN geometry) may show
//                          only while the animated backdrop covers them;
//   * ExposedByMove      - what a backdrop move/resize/reshape uncovers (old rect
//                          minus new rect, plus the new rounded corners);
//   * DecideTabHover     - hover intent for the vertical tabs (no switch storm
//                          while the pointer sweeps across them);
//   * TabNeedsRepaint    - which tabs a section switch must repaint;
//   * RegionShape        - the key a pane child's window region is cached on;
//   * FrameStats         - per-glide scroll frame statistics for the timing log;
//   * FramePeriodUs/FrameGate - frame pacer period and the one-post-in-flight gate.
#pragma once

#include "core/pane_scroll_policy.h"

#include <array>
#include <atomic>
#include <cstdint>

namespace quicksift::core::pane_motion {

using pane::Rect;

[[nodiscard]] constexpr bool IsEmpty(const Rect& rect) noexcept {
    return rect.right <= rect.left || rect.bottom <= rect.top;
}

[[nodiscard]] constexpr bool Contains(const Rect& outer, const Rect& inner) noexcept {
    return inner.left >= outer.left && inner.top >= outer.top &&
        inner.right <= outer.right && inner.bottom <= outer.bottom;
}

[[nodiscard]] constexpr Rect Intersect(const Rect& a, const Rect& b) noexcept {
    Rect r{ a.left > b.left ? a.left : b.left, a.top > b.top ? a.top : b.top,
        a.right < b.right ? a.right : b.right, a.bottom < b.bottom ? a.bottom : b.bottom };
    if (IsEmpty(r)) return Rect{};
    return r;
}

[[nodiscard]] constexpr Rect Inflate(const Rect& rect, int px) noexcept {
    return Rect{ rect.left - px, rect.top - px, rect.right + px, rect.bottom + px };
}

// Pane children are laid out at the OPEN pane geometry. They may be shown only
// while the animated backdrop covers that whole content rect; otherwise they
// overhang the backdrop's right edge (0.9.6.0: revealed at 91 % of the eased
// width on open and kept down to 76 % on close, painting over the canvas).
// Monotonic in the open blend, so it needs no hysteresis.
[[nodiscard]] constexpr bool ContentFitsPane(const Rect& pane, const Rect& content) noexcept {
    return !IsEmpty(pane) && !IsEmpty(content) && Contains(pane, content);
}

// Parent-coordinate rects a backdrop move uncovers: oldRect minus newRect (at most
// four strips), each grown by `marginPx` (antialiased edge), plus - when the shape
// changed - the four corner squares (`cornerPx`) of the new rounded region that
// lie inside the old rect (the window region cuts them away). Moving a child with
// SWP_NOREDRAW invalidates none of these, so they kept stale pane pixels.
struct Exposure {
    std::array<Rect, 8> rects{};
    int count = 0;
    constexpr void Add(const Rect& rect) noexcept {
        if (!IsEmpty(rect) && count < static_cast<int>(rects.size())) rects[static_cast<std::size_t>(count++)] = rect;
    }
};

[[nodiscard]] constexpr Exposure ExposedByMove(const Rect& oldRect, const Rect& newRect,
    int cornerPx, int marginPx) noexcept {
    Exposure out{};
    if (IsEmpty(oldRect)) return out;
    const bool same = oldRect.left == newRect.left && oldRect.top == newRect.top &&
        oldRect.right == newRect.right && oldRect.bottom == newRect.bottom;
    if (same) return out;
    const Rect overlap = Intersect(oldRect, newRect);
    if (IsEmpty(newRect) || IsEmpty(overlap)) {
        out.Add(Inflate(oldRect, marginPx));
        return out;
    }
    if (newRect.top > oldRect.top) out.Add(Inflate(Rect{ oldRect.left, oldRect.top, oldRect.right, newRect.top }, marginPx));
    if (newRect.bottom < oldRect.bottom) out.Add(Inflate(Rect{ oldRect.left, newRect.bottom, oldRect.right, oldRect.bottom }, marginPx));
    if (newRect.left > oldRect.left) out.Add(Inflate(Rect{ oldRect.left, overlap.top, newRect.left, overlap.bottom }, marginPx));
    if (newRect.right < oldRect.right) out.Add(Inflate(Rect{ newRect.right, overlap.top, oldRect.right, overlap.bottom }, marginPx));
    if (cornerPx > 0) {
        const Rect corners[4] = {
            { newRect.left, newRect.top, newRect.left + cornerPx, newRect.top + cornerPx },
            { newRect.right - cornerPx, newRect.top, newRect.right, newRect.top + cornerPx },
            { newRect.left, newRect.bottom - cornerPx, newRect.left + cornerPx, newRect.bottom },
            { newRect.right - cornerPx, newRect.bottom - cornerPx, newRect.right, newRect.bottom },
        };
        for (const Rect& corner : corners) out.Add(Intersect(corner, oldRect));
    }
    return out;
}

// Hover intent for the vertical tabs (polled). The old rule switched on every
// poll that saw a different tab, so sweeping from Folders down to Settings laid
// out and synchronously painted every section in between. A tab switches once
// the pointer is (nearly) still on it, or has dwelt on it for `dwellMs`.
struct TabHoverIntent {
    int candidate = -1;
    std::int64_t since = 0;
    int x = 0;
    int y = 0;
    bool sampled = false;
};
enum class TabHoverDecision { None, Wait, Switch };

[[nodiscard]] constexpr TabHoverDecision DecideTabHover(TabHoverIntent& state, int hovered, int active,
    int x, int y, std::int64_t nowMs, int stillTravelPx, int dwellMs) noexcept {
    const int dx = x - state.x;
    const int dy = y - state.y;
    const int travel = state.sampled ? (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy) : stillTravelPx + 1;
    state.x = x;
    state.y = y;
    state.sampled = true;
    if (hovered < 0 || hovered == active) {
        state.candidate = -1;
        return TabHoverDecision::None;
    }
    if (state.candidate != hovered) {
        state.candidate = hovered;
        state.since = nowMs;
    }
    if (travel <= stillTravelPx || nowMs - state.since >= dwellMs) {
        state.candidate = -1;
        return TabHoverDecision::Switch;
    }
    return TabHoverDecision::Wait;
}

// A section switch repaints only the tabs whose look changed (the old and the new
// active tab); every tab repaints when the tab column was just shown. Tab blends
// that are still fading repaint themselves from the animation tick.
[[nodiscard]] constexpr bool TabNeedsRepaint(int tab, int previousActive, int active, bool tabsJustShown) noexcept {
    return tabsJustShown || tab == previousActive || tab == active;
}

// Window-region cache key for a pane child: SetWindowRgn is skipped when the shape
// is unchanged (a size, radius or kind change - DPI, language, resize - misses).
struct RegionShape {
    int width = -1;
    int height = -1;
    int radius = -1;
    int kind = -1;
    [[nodiscard]] constexpr bool operator==(const RegionShape& other) const noexcept {
        return width == other.width && height == other.height && radius == other.radius && kind == other.kind;
    }
    [[nodiscard]] constexpr bool Valid() const noexcept { return width >= 0 && height >= 0 && kind >= 0; }
};

// Work done by one pane layout/compose pass (logged with the tab-switch timing).
struct SwitchWork {
    int placed = 0;
    int regionsSet = 0;
    int regionsReused = 0;
    int parentInvalidations = 0;
    int syncPaints = 0;
    int tabsRepainted = 0;
    constexpr void Reset() noexcept { *this = SwitchWork{}; }
};

// Scroll frame statistics for one glide (or one log interval of a long one).
struct FrameStats {
    int frames = 0;
    double sumMs = 0.0;
    double maxMs = 0.0;
    int gaps = 0;
    double sumGapMs = 0.0;
    double maxGapMs = 0.0;
    int moved = 0;
    int painted = 0;
    constexpr void Add(double frameMs, double gapMs, int movedChildren, int paintedChildren) noexcept {
        ++frames;
        sumMs += frameMs;
        if (frameMs > maxMs) maxMs = frameMs;
        if (gapMs >= 0.0) {
            ++gaps;
            sumGapMs += gapMs;
            if (gapMs > maxGapMs) maxGapMs = gapMs;
        }
        moved += movedChildren;
        painted += paintedChildren;
    }
    [[nodiscard]] constexpr double MeanMs() const noexcept { return frames > 0 ? sumMs / frames : 0.0; }
    [[nodiscard]] constexpr double MeanGapMs() const noexcept { return gaps > 0 ? sumGapMs / gaps : 0.0; }
    constexpr void Reset() noexcept { *this = FrameStats{}; }
};

// One stats line per finished glide (`settled`), or per `intervalMs` of a long
// glide (`startMs` = when these stats began); never more often than once per
// `intervalMs` (rate limit for the session log).
[[nodiscard]] constexpr bool StatsDue(const FrameStats& stats, std::int64_t nowMs, std::int64_t startMs,
    std::int64_t lastLogMs, bool everLogged, int intervalMs, bool settled) noexcept {
    if (stats.frames <= 0) return false;
    if (everLogged && nowMs - lastLogMs < intervalMs) return false;
    return settled || nowMs - startMs >= intervalMs;
}

// Frame pacer period for a display refresh rate, clamped to [minHz, maxHz]
// (unknown rate: 60 Hz). Microseconds, rounded to nearest.
[[nodiscard]] constexpr int FramePeriodUs(int refreshHz, int minHz, int maxHz) noexcept {
    int hz = refreshHz > 0 ? refreshHz : 60;
    if (hz < minHz) hz = minHz;
    if (hz > maxHz) hz = maxHz;
    return hz > 0 ? (1'000'000 + hz / 2) / hz : 16'667;
}

// Model of a USER timer on a tick-driven clock: the request (clamped to
// USER_TIMER_MINIMUM = 10 ms) expires on the first tick at or after it, so the
// delivered period is ceil(request / tick) ticks. With the default 15.625 ms tick
// SetTimer(16) delivers 31.25 ms (~32 Hz) and SetTimer(10) 15.625 ms (~64 Hz).
[[nodiscard]] constexpr double TickQuantizedIntervalMs(double requestMs, double tickMs) noexcept {
    const double request = requestMs < 10.0 ? 10.0 : requestMs;
    if (tickMs <= 0.0) return request;
    long long ticks = static_cast<long long>(request / tickMs);
    if (static_cast<double>(ticks) * tickMs < request) ++ticks;
    return static_cast<double>(ticks) * tickMs;
}

// At most one pacer frame message is in flight: the worker posts only after the
// UI thread consumed the previous one, so a slow frame never queues a backlog of
// posted messages (which Windows retrieves before input).
class FrameGate {
public:
    [[nodiscard]] bool TryPost() noexcept { return !inFlight_.exchange(true, std::memory_order_acq_rel); }
    void Consumed() noexcept { inFlight_.store(false, std::memory_order_release); }
    [[nodiscard]] bool InFlight() const noexcept { return inFlight_.load(std::memory_order_acquire); }
private:
    std::atomic<bool> inFlight_{ false };
};

} // namespace quicksift::core::pane_motion
