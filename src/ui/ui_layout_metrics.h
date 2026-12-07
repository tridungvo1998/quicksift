// CODE GUIDE: See CODE_GUIDE.md -> "The authoritative owners".
// OWNER: Shared device-independent UI dimensions; do not scatter duplicate layout numbers.

#pragma once

#include "ui/ui_design_tokens.h"

// Device-independent layout metrics shared by every QuickSift window and
// custom control. Add or tune spacing here instead of scattering magic numbers
// through drawing and layout code.
namespace quicksift::ui::layout {

inline constexpr int kTitleBarHeightDip = 44;
inline constexpr int kTitleBarExtraRowHeightDip = 34;
inline constexpr int kTitleBarBottomPaddingDip = 5;
inline constexpr int kTitleButtonHeightDip = 30;
inline constexpr int kTitleControlGapDip = 6;
inline constexpr int kFullscreenEdgeRevealDip = 7;
inline constexpr int kFullscreenKeepAliveDip = 12;
inline constexpr int kStatusHeightDip = 46;
// Narrow always-available hover target at the left edge. Hovering it opens the
// left command pane; the pane itself stays closed until then.
inline constexpr int kLeftPaneHitStripDip = 10;
// Vertical sidebar-tab column width inside the open left pane.
// Wide enough for "CULL & RATE" / "SETTINGS" with shared tab padding.
inline constexpr int kLeftPaneTabColumnWidthDip = 132;
inline constexpr int kLeftPaneTabHeightDip = 34;
inline constexpr int kLeftPaneTabGapDip = 4;
inline constexpr int kLeftPaneMinWidthDip = 300;
inline constexpr int kLeftPaneMaxWidthDip = 480;
// Pane width is clamp(clientWidth * fraction, min, max) for a given window size.
inline constexpr float kLeftPaneWidthFraction = 0.30f;
inline constexpr int kLeftPaneHideGraceMs = 280;
// Pane children are laid out at LeftPaneOpenRect and shown only while the animated
// backdrop covers that whole content rect (core::pane_motion::ContentFitsPane). The
// old blend thresholds (reveal 0.82 / hide 0.68 linear = 91 % / 76 % of the eased
// width) let children overhang the backdrop's right edge while it moved.
// Backdrop moves invalidate what they uncover (core::pane_motion::ExposedByMove),
// grown by this antialiased-edge margin.
inline constexpr int kLeftPaneEdgeRepaintMarginDip = 2;
// Tab hover intent (core::pane_motion::DecideTabHover): a hovered tab switches once
// the pointer moved at most kLeftPaneTabHoverStillDip (Manhattan) since the previous
// poll, or after kLeftPaneTabHoverDwellMs on it; sweeping across tabs switches none
// of the sections in between.
inline constexpr int kLeftPaneTabHoverStillDip = 4;
inline constexpr int kLeftPaneTabHoverDwellMs = 90;
// Auto-hide / tab-hover poll (ID_TIMER_AUTOHIDE): kAutoHidePollMs while the pane is
// closed; while it is open the request is below one system tick (15.625 ms), so it
// fires every tick instead of every fourth.
inline constexpr unsigned kAutoHidePollMs = 60;
inline constexpr unsigned kLeftPaneOpenHoverPollMs = 15;
// Left-pane wheel scrolling applies child moves + one compose at most once per
// frame (core::pane::GateScrollApply); wheel messages in between move the offset only.
inline constexpr unsigned kPaneScrollFrameMs = tokens::kAnimationFrameMs;
// Extra pixels (DIP) around the scroll repaint rect for the thumb's AA fringe.
inline constexpr int kPaneScrollRepaintMarginDip = 1;
// A slow scroll frame (>= pane_timing::kSlowPaneMs) is logged at most this often.
inline constexpr int kPaneScrollSlowLogIntervalMs = 1000;
// Scroll frames are paced by ui::framework::FramePacer (high-resolution waitable
// timer on a worker, one posted frame in flight) at the display refresh rate
// clamped to [kPaneFrameMinHz, kPaneFrameMaxHz]. Without it the frame timer is
// requested at kPaneScrollTimerRequestMs (below one 15.625 ms tick, so it fires
// every tick; SetTimer(16) fired every second tick, ~32 Hz).
inline constexpr int kPaneFrameMinHz = 50;
inline constexpr int kPaneFrameMaxHz = 120;
inline constexpr unsigned kPaneScrollTimerRequestMs = 10;
// [Pane] pane_scroll_stats (frames, frame ms, frame gap ms per glide) at most this often.
inline constexpr int kPaneScrollStatsLogIntervalMs = 2000;
// [Pane] pane_tab_switch (hover-to-composed ms + work counts) at most this often,
// except slow switches (>= pane_timing::kSlowPaneMs), which share the same limit.
inline constexpr int kPaneTabSwitchLogIntervalMs = 1000;
// Smooth pane scroll (core::pane::SmoothScroll): the drawn offset eases toward the
// wheel/keyboard target exponentially (no overshoot), position += (target -
// position) * (1 - exp(-dt / tau)), one step per kPaneScrollFrameMs frame, and
// snaps once within kPaneSmoothScrollSettlePx. tau = 36 ms settles one 48 px notch
// in 11 frames (~175 ms) and ten accumulated notches in 16 (~255 ms). A frame later than
// kPaneSmoothScrollMaxStepMs advances by that much at most (a stall never jumps).
// Precision-touchpad deltas (not a multiple of WHEEL_DELTA) apply 1:1 at once; for
// kPaneSmoothScrollPrecisionHoldMs after one, the whole gesture stays direct.
inline constexpr double kPaneSmoothScrollTimeConstantMs = 36.0;
inline constexpr double kPaneSmoothScrollSettlePx = 0.5;
inline constexpr double kPaneSmoothScrollMaxStepMs = 48.0;
inline constexpr int kPaneSmoothScrollPrecisionHoldMs = 250;
// Hover repaint of the title-bar traffic lights: their union plus this AA margin.
inline constexpr int kTrafficLightRepaintMarginDip = 6;
// Legacy alias kept so older comments/docs still resolve; equals hit-strip width.
inline constexpr int kAutoHideRailWidthDip = kLeftPaneHitStripDip;

// Shared button chrome metrics — PaintButton, width measure, and regions must agree.
inline constexpr int kButtonRadiusDip = tokens::kRadiusMedium;
// Shared left-pane content surfaces (library list, EXIF panel, section headers).
// Concentric with the open pane: kLeftPaneOpenRadiusDip minus the 10 DIP inset.
inline constexpr int kLeftPaneContentRadiusDip = tokens::kRadiusMedium;
// Left pane backdrop radius: kLeftPaneClosedRadiusDip on the hit strip, easing to
// kLeftPaneOpenRadiusDip (the canvas radius) when fully open. Region and paint
// both use LeftPaneBackdropRadiusDip() so the stroke always matches the HWND shape.
inline constexpr int kLeftPaneClosedRadiusDip = tokens::kRadiusSmall;
inline constexpr int kLeftPaneOpenRadiusDip = tokens::kRadiusXLarge;
inline constexpr int kButtonTextPaddingDip = 12;
inline constexpr int kTitleButtonTextPaddingDip = 14;
inline constexpr int kButtonPopupChevronDip = 20;
inline constexpr int kSidebarTabPadDip = 12;
inline constexpr int kSidebarTabRadiusDip = tokens::kRadiusMedium;
inline constexpr int kTextInputRadiusDip = tokens::kRadiusMedium;
inline constexpr int kTextInputBorderInsetDip = 1;
inline constexpr int kFolderPaneWidthDip = 306;
inline constexpr int kInfoPaneWidthDip = 334;
inline constexpr int kFlyoutBarHeightDip = 52;
inline constexpr float kThumbnailRailSafeInsetDip = 50.0f;
inline constexpr int kExifPaneMinHeightDip = 190;
inline constexpr int kOuterMarginDip = 12;
inline constexpr int kPanelRadiusDip = tokens::kRadiusXLarge;
// Status bar: same family as the canvas so the two stacked surfaces read as one
// window. PaintStatus and the status HWND region both use this value.
inline constexpr int kStatusRadiusDip = tokens::kRadiusXLarge;
// Thumbnail grid cards and Compare cards (one radius for both).
inline constexpr int kCardRadiusDip = tokens::kRadiusLarge;
// Document windows' content panel: small radius because it wraps a rectangular
// rich-edit (2 DIP inset keeps the square control corners inside the curve).
inline constexpr int kDocumentPanelRadiusDip = tokens::kRadiusSmall;
inline constexpr int kToastRadiusDip = tokens::kRadiusLarge;
// Alerts (in-canvas glass dialogs).
inline constexpr int kAlertRadiusDip = tokens::kRadiusXLarge;
// Dropdown popups when DWM cannot round them (Windows 10 region + painted border).
inline constexpr int kPopupRadiusDip = tokens::kRadiusMedium;
// Rounded inset selection inside menus and lists (macOS menu highlight).
inline constexpr int kMenuSelectionRadiusDip = tokens::kRadiusSmall;
inline constexpr int kMenuSelectionInsetDip = 4;
// Small square controls (filmstrip toggle), compact labels.
inline constexpr int kCompactControlRadiusDip = tokens::kRadiusMedium;
inline constexpr int kLabelRadiusDip = tokens::kRadiusSmall;
// HUD / overlay panels drawn on the canvas.
inline constexpr int kOverlayPanelRadiusDip = tokens::kRadiusMedium;

} // namespace quicksift::ui::layout
