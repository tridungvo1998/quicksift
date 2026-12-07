// OWNER: Left pane: open/tab blends, backdrop and frost bookkeeping, per-tab scroll,
// [Pane] timing, library/tree scrollbar drag state.
//
// Plain state of QuickSiftApplicationImpl (no behaviour). The class inherits
// this struct privately, so every member keeps its name and is used exactly as
// before; see app/quicksift_application_internal.h.
#pragma once

#include "app/state/app_state_common.h"
#include "core/pane_scroll_policy.h"
#include "core/smooth_scroll_policy.h"
#include "core/pane_timing.h"
#include "core/left_pane_motion_policy.h"
#include "ui/framework/frame_pacer.h"

namespace quicksift::app::state {

struct PaneState {
    std::array<float, 6> flyoutTabActiveBlend_{};
    float leftPaneOpenBlend_ = 0.0f;
    bool leftPaneContentVisible_ = false;
    // Skip SetWindowRgn/redraw when animated backdrop geometry is unchanged.
    int leftPaneBackdropLastW_ = -1;
    int leftPaneBackdropLastH_ = -1;
    int leftPaneBackdropLastRadiusDip_ = -1;
    // Last placed backdrop rect (main client): a move invalidates what it uncovered
    // (core::pane_motion::ExposedByMove). Uncovered canvas (flip-model swap chain,
    // shown by DWM from its last frame) gets one canvas frame once the motion ends.
    RECT leftPaneBackdropLastRect_{};
    bool leftPaneCanvasExposed_ = false;
    // Left-pane frost (ui_frost): dirty on open/resize/theme; built from a canvas
    // read-back; the DIB itself lives in the framework (SetPaneFrost).
    bool leftPaneFrostDirty_ = true;
    bool leftPaneFrostPending_ = false;
    bool leftPaneFrostValid_ = false;
    std::uint64_t leftPaneFrostSignature_ = 0;
    COLORREF leftPaneFrostTint_ = CLR_INVALID;
    POINT leftPaneFrostOrigin_{};   // open-pane top-left (main client) the frost maps to
    std::chrono::steady_clock::time_point leftPaneFrostCapturedAt_{};

    bool paneItemBuffering_ = false; // OnDrawItem re-entry guard (buffered pane surfaces)
    bool libraryScrollDragging_ = false;
    int libraryScrollDragOffset_ = 0;

    FlyoutPanel activeFlyout_ = FlyoutPanel::None;
    // Pinned command pane: stays open and the canvas gives it room (persisted).
    bool leftPanePinned_ = false;
    std::wstring leftPanePinTooltipText_;
    HWND leftPanePinTooltip_ = nullptr;
    int leftPanePinLastW_ = -1; // skip SetWindowRgn when the size is unchanged
    int leftPanePinLastH_ = -1;
    std::array<int, 7> paneScrollOffset_{}; // indexed by FlyoutPanel
    // Sub-step precision-touchpad wheel remainder for the active pane (reset on tab change/edge).
    quicksift::core::pane::WheelAccumulator paneWheel_{};
    // Wheel scroll frame gate (core::pane::GateScrollApply): the offset updates per
    // wheel message; child moves + the one compose run at most once per frame, and
    // a trailing ID_TIMER_PANE_SCROLL_FRAME flush applies the last offset.
    bool paneScrollApplyPending_ = false;
    bool paneScrollFlushArmed_ = false;
    bool paneScrollHasApplied_ = false;
    FlyoutPanel paneScrollPendingPanel_ = FlyoutPanel::None; // section the pending offset belongs to
    std::chrono::steady_clock::time_point paneScrollLastApply_{};
    std::chrono::steady_clock::time_point paneScrollSlowLoggedAt_{};
    // Smooth scroll (core::pane::SmoothScroll): the applied offset eases toward the
    // wheel/keyboard target, one step per ID_TIMER_PANE_SCROLL_FRAME frame; the
    // timer stops once settled. Belongs to paneScrollPendingPanel_.
    quicksift::core::pane::SmoothScroll paneSmooth_{};
    quicksift::core::pane::WheelInputState paneWheelInput_{};
    std::chrono::steady_clock::time_point paneSmoothLastStep_{};
    // [Pane] timing (core/pane_timing.h): LayoutControls fills paneLayoutTiming_
    // whenever pane content is laid out; open/reveal/first-paint are logged once
    // at INFO (first of each kind, or slow) and otherwise at TRACE.
    quicksift::core::pane_timing::Recorder paneLayoutTiming_;
    bool paneEverOpened_ = false;
    std::array<bool, 7> paneSectionRevealed_{}; // indexed by FlyoutPanel
    std::chrono::steady_clock::time_point paneOpenRequestedAt_{};
    bool paneFirstPaintPending_ = false;
    bool paneEverPainted_ = false;
    bool paneFirstFrostLogged_ = false;

    int paneContentHeight_ = 0;
    RECT paneViewport_{};
    std::vector<std::pair<HWND, RECT>> paneNaturalRects_;
    std::vector<HWND> paneClippedChildren_;
    // Where each shown scrollable child could have painted before this layout pass
    // (its viewport-confined rect); a fresh placement at the natural rect never
    // painted (SWP_NOREDRAW), so only these may need a parent repaint.
    std::vector<std::pair<HWND, RECT>> panePaintedBeforeLayout_;
    // Window-region cache for pane children (PlacePaneChild skips SetWindowRgn when
    // the shape is unchanged; a scroll clip region forgets the entry).
    std::vector<std::pair<HWND, quicksift::core::pane_motion::RegionShape>> paneRegionShapes_;
    // Tab hover intent (core::pane_motion::DecideTabHover) and section-switch work.
    quicksift::core::pane_motion::TabHoverIntent paneTabHover_{};
    quicksift::core::pane_motion::SwitchWork paneWork_{};
    bool flyoutTabsChangedThisLayout_ = false; // a tab was shown, moved or resized
    FlyoutPanel paneComposedFlyout_ = FlyoutPanel::None; // active section of the last compose
    double paneTabHoverWaitMs_ = 0.0; // hover-intent wait before the current switch
    std::chrono::steady_clock::time_point paneTabSwitchLoggedAt_{};
    bool paneTabSwitchEverLogged_ = false;
    // Scroll frame pacing (ui::framework::FramePacer, WM_APP_PANE_FRAME) and the
    // per-glide pane_scroll_stats line.
    quicksift::ui::framework::FramePacer paneFramePacer_;
    quicksift::core::pane_motion::FrameStats paneScrollStats_{};
    std::chrono::steady_clock::time_point paneScrollStatsStart_{};
    std::chrono::steady_clock::time_point paneScrollStatsLoggedAt_{};
    bool paneScrollStatsEverLogged_ = false;
    std::chrono::steady_clock::time_point paneScrollPrevFrame_{};
    bool paneScrollHavePrevFrame_ = false;
    int paneScrollFrameMoved_ = 0;   // children moved by the last RepositionPaneScroll
    int paneScrollFramePainted_ = 0; // children painted by the last scroll compose
    // Remembered section restored when the left hit-strip reopens the pane.
    FlyoutPanel lastFlyoutSection_ = FlyoutPanel::Folders;
    bool menuOpen_ = false;
    std::chrono::steady_clock::time_point lastFlyoutHover_ = std::chrono::steady_clock::now();
    bool treeScrollbarHot_ = false;
    bool trackingTreeMouse_ = false;
    bool treeScrollDragging_ = false;
    int treeScrollDragOffset_ = 0;
};

} // namespace quicksift::app::state
