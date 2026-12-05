// OWNER: Portable checks for the 0.9.6.0 left-pane (sidebar) lag fix: the wheel
// scroll frame gate, the scroll repaint rect, the "painted pixels confined to the
// viewport" rule that stops main-window invalidation per wheel tick
// (core/pane_scroll_policy.h), and the frost channel rounding fast path
// (ui/framework/ui_frost.h) that must stay identical to clamp(lround(v), 0, 255).
//
//   g++ -std=c++20 -O2 -Isrc scripts/checks/sidebar_paint_checks.cpp <core lib>

#include "core/pane_scroll_policy.h"
#include "ui/framework/ui_frost.h"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <limits>

namespace {
int gFailures = 0;
int gChecks = 0;
void Check(bool condition, const char* label) {
    ++gChecks;
    if (!condition) { ++gFailures; std::printf("FAIL: %s\n", label); }
}

namespace pane = quicksift::core::pane;
namespace frost = quicksift::ui::frost;

constexpr int kFrameMs = 16; // ui::tokens::kAnimationFrameMs (kPaneScrollFrameMs)

// Message-loop model of ScrollPaneBy -> RequestPaneScrollFrame -> ApplyPaneScrollFrame
// with the one-shot trailing timer (OnPaneScrollFrameTimer).
struct GateModel {
    long long lastApply = 0;
    bool hasApplied = false;
    bool pending = false;
    long long timerDue = -1; // -1: not armed
    int offset = 0;          // stored per wheel message
    int appliedOffset = 0;   // what the children show
    int applies = 0;
    long long maxStaleMs = 0;
    long long pendingSince = -1;

    void Apply(long long now) {
        lastApply = now;
        hasApplied = true;
        pending = false;
        timerDue = -1;
        appliedOffset = offset;
        ++applies;
        if (pendingSince >= 0) maxStaleMs = std::max(maxStaleMs, now - pendingSince);
        pendingSince = -1;
    }
    void Wheel(long long now, int delta) {
        offset += delta;
        const auto decision = pane::GateScrollApply(now, lastApply, hasApplied, kFrameMs);
        if (decision.applyNow) { Apply(now); return; }
        if (pendingSince < 0) pendingSince = now;
        pending = true;
        if (timerDue < 0) timerDue = now + decision.delayMs;
    }
    void Advance(long long now) {
        if (timerDue >= 0 && now >= timerDue) {
            timerDue = -1;
            if (pending) Apply(now);
        }
    }
};

std::uint8_t ReferenceByte(float value) {
    return static_cast<std::uint8_t>(std::clamp(static_cast<int>(std::lround(value)), 0, 255));
}

} // namespace

int main() {
    // ---- Frame gate ---------------------------------------------------------
    Check(pane::GateScrollApply(1000, 0, false, kFrameMs).applyNow, "first scroll applies immediately (no added latency)");
    {
        const auto d = pane::GateScrollApply(1005, 1000, true, kFrameMs);
        Check(!d.applyNow && d.delayMs == 11, "within a frame: deferred by the frame remainder");
    }
    Check(pane::GateScrollApply(1016, 1000, true, kFrameMs).applyNow, "a full frame later: applies now (leading edge)");
    Check(pane::GateScrollApply(990, 1000, true, kFrameMs).applyNow, "clock stepping back never stalls the scroll");
    Check(pane::GateScrollApply(1000, 1000, true, 0).applyNow, "frame gate disabled: always immediate");
    {
        const auto d = pane::GateScrollApply(1000, 1000, true, kFrameMs);
        Check(!d.applyNow && d.delayMs == kFrameMs, "same millisecond: deferred one full frame");
    }

    // Precision touchpad / fast notch spin: a wheel message every 2 ms for 500 ms.
    {
        GateModel model;
        int messages = 0;
        for (long long t = 0; t <= 500; ++t) {
            model.Advance(t);
            if (t % 2 == 0) { model.Wheel(t, 3); ++messages; }
        }
        for (long long t = 501; t <= 600; ++t) model.Advance(t);
        Check(messages == 251, "model sent 251 wheel messages");
        Check(model.applies <= 500 / kFrameMs + 2, "dense wheel stream: at most one apply (move + compose) per frame");
        Check(model.applies >= 500 / kFrameMs - 1, "dense wheel stream keeps scrolling every frame (no starvation)");
        Check(model.appliedOffset == model.offset, "trailing flush applies the final offset");
        Check(model.maxStaleMs <= kFrameMs, "no offset waits more than one frame for its apply");
        std::printf("sidebar_paint_checks: 2 ms wheel stream: %d messages -> %d composes (was %d)\n",
            messages, model.applies, messages);
    }
    // Slow notch scrolling (one message per 40 ms): every message applies at once.
    {
        GateModel model;
        for (long long t = 0; t <= 400; ++t) {
            model.Advance(t);
            if (t % 40 == 0) model.Wheel(t, 48);
        }
        Check(model.applies == 11 && model.maxStaleMs == 0, "slow notches: each applies immediately, no deferral");
    }
    // A burst then silence: the timer flushes exactly once.
    {
        GateModel model;
        model.Wheel(0, 10);
        model.Wheel(3, 10);
        model.Wheel(7, 10);
        for (long long t = 8; t <= 100; ++t) model.Advance(t);
        Check(model.applies == 2 && model.appliedOffset == 30, "burst: leading apply + one trailing flush");
    }

    // ---- Painted extent: no main-window invalidation for in-viewport children --
    Check(pane::PaintConfinedToViewport(110, 150, 100, 300, false), "fully visible child painted inside the viewport");
    Check(pane::PaintConfinedToViewport(80, 120, 100, 300, true), "viewport-clipped child painted inside the viewport");
    Check(!pane::PaintConfinedToViewport(80, 120, 100, 300, false), "unclipped straddling child may have painted outside");
    Check(!pane::PaintConfinedToViewport(320, 360, 100, 300, false), "freshly laid-out child below the viewport: whole rect");
    Check(pane::PaintConfinedToViewport(-40, 0, 100, 300, true), "hidden focused child (empty region) is confined");

    // ---- Scroll repaint rect ----------------------------------------------------
    {
        const auto r = pane::ScrollRepaintRect(pane::Rect{ 150, 60, 400, 700 }, 410);
        Check(r.left == 150 && r.top == 60 && r.right == 410 && r.bottom == 700,
            "repaint rect = viewport plus the scrollbar gutter");
        const auto same = pane::ScrollRepaintRect(pane::Rect{ 150, 60, 400, 700 }, 380);
        Check(same.right == 400, "gutter inside the viewport does not shrink it");
        const auto degenerate = pane::ScrollRepaintRect(pane::Rect{ 150, 60, 100, 40 }, 0);
        Check(degenerate.right == degenerate.left && degenerate.bottom == degenerate.top,
            "inverted viewport collapses to empty");
        Check(r.left > 0, "the tab column (left of the viewport) is never repainted by a scroll");
    }

    // ---- Frost rounding fast path == clamp(lround(v), 0, 255) ------------------
    {
        long long mismatches = 0;
        long long tested = 0;
        auto test = [&](float v) {
            ++tested;
            if (frost::ToChannelByte(v) != ReferenceByte(v)) ++mismatches;
        };
        for (int k = -3; k <= 258; ++k) {
            for (const float centre : { static_cast<float>(k), static_cast<float>(k) + 0.5f }) {
                float v = centre;
                for (int i = 0; i < 64; ++i) v = std::nextafter(v, -1000.0f);
                for (int i = 0; i < 129; ++i) { test(v); v = std::nextafter(v, 1000.0f); }
            }
        }
        std::uint32_t state = 0x9E3779B9u;
        for (int i = 0; i < 4000000; ++i) {
            state = state * 1664525u + 1013904223u;
            test(-4.0f + 264.0f * static_cast<float>(state >> 8) / 16777216.0f);
        }
        Check(mismatches == 0, "ToChannelByte equals clamp(lround) near every boundary and on 4M samples");
        Check(tested > 4000000, "rounding sweep ran");
        Check(frost::ToChannelByte(std::numeric_limits<float>::quiet_NaN()) == 0, "NaN maps to 0");
        Check(frost::ToChannelByte(std::numeric_limits<float>::infinity()) == 255, "+inf maps to 255");
        Check(frost::ToChannelByte(-std::numeric_limits<float>::infinity()) == 0, "-inf maps to 0");
        Check(frost::ToChannelByte(1e30f) == 255 && frost::ToChannelByte(-1e30f) == 0, "huge values clamp");
        Check(frost::ToChannelByte(0.49999997f) == 0 && frost::ToChannelByte(0.5f) == 1,
            "half-way rounds away from zero; just below half rounds down (float add would tie-to-even)");
    }
    // Build still produces the documented solid tint at alpha 1 (rounding unchanged).
    {
        std::uint8_t pixels[4 * 4 * 4]{};
        const auto image = frost::Build(pixels, 4, 4, 16, frost::Rgb{ 10, 200, 33 }, 1.0f);
        bool solid = image.Valid();
        for (auto p : image.pixels) solid = solid && p == frost::Pack(frost::Rgb{ 10, 200, 33 });
        Check(solid, "alpha 1 frost is the exact tint");
    }

    std::printf("sidebar_paint_checks: %d checks, %d failures\n", gChecks, gFailures);
    return gFailures == 0 ? 0 : 1;
}
