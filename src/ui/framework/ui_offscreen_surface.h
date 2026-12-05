// OWNER: Reusable off-screen GDI surface for buffered painting (UI thread only).
//
// 0.9.6.0 sidebar lag fix: every buffered pane paint (backdrop, tabs, section
// buttons, labels, library list) used to CreateCompatibleDC + CreateCompatibleBitmap
// + DeleteObject + DeleteDC for its full size on EVERY paint. One OffscreenSurface
// per use site keeps a grow-only 32 bpp DIB section and its memory DC alive instead;
// each use is bracketed by SaveDC/RestoreDC so a painter's selected objects, clip
// and text state never leak into the next one. Sizes above kMaxPixels are not
// retained (the caller falls back to a one-shot buffer).
#pragma once

#include <windows.h>

#include <algorithm>
#include <cstdint>

namespace quicksift::ui::framework {

class OffscreenSurface {
public:
    static constexpr long long kMaxPixels = 4096LL * 4096LL;

    OffscreenSurface() = default;
    OffscreenSurface(const OffscreenSurface&) = delete;
    OffscreenSurface& operator=(const OffscreenSurface&) = delete;
    ~OffscreenSurface() { Reset(); }

    // A DC whose bitmap is at least width x height, with a saved state to restore in
    // End(). nullptr when the surface is already in use (nested paint), the size is
    // out of range, or GDI is out of resources: the caller paints one-shot instead.
    [[nodiscard]] HDC Begin(HDC reference, int width, int height) noexcept {
        if (inUse_ || width <= 0 || height <= 0 ||
            static_cast<long long>(width) * static_cast<long long>(height) > kMaxPixels) return nullptr;
        if (width > width_ || height > height_ || !dc_) {
            if (!Grow(reference, std::max(width, width_), std::max(height, height_))) return nullptr;
        }
        saved_ = SaveDC(dc_);
        if (saved_ == 0) return nullptr;
        inUse_ = true;
        return dc_;
    }
    void End() noexcept {
        if (!inUse_) return;
        RestoreDC(dc_, saved_);
        saved_ = 0;
        inUse_ = false;
    }
    void Reset() noexcept {
        if (inUse_) End();
        if (dc_ && previous_) SelectObject(dc_, previous_);
        if (bitmap_) DeleteObject(bitmap_);
        if (dc_) DeleteDC(dc_);
        dc_ = nullptr;
        bitmap_ = nullptr;
        previous_ = nullptr;
        width_ = height_ = 0;
        ++generation_;
    }
    [[nodiscard]] HDC Dc() const noexcept { return dc_; }
    // Changes whenever the bitmap is (re)created or dropped: retained contents of an
    // older generation are gone, so a cache keyed on them must repaint.
    [[nodiscard]] std::uint64_t Generation() const noexcept { return generation_; }
    [[nodiscard]] bool InUse() const noexcept { return inUse_; }

private:
    bool Grow(HDC reference, int width, int height) noexcept {
        Reset();
        HDC dc = CreateCompatibleDC(reference);
        if (!dc) return false;
        BITMAPINFO info{};
        info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        info.bmiHeader.biWidth = width;
        info.bmiHeader.biHeight = -height; // top-down
        info.bmiHeader.biPlanes = 1;
        info.bmiHeader.biBitCount = 32;
        info.bmiHeader.biCompression = BI_RGB;
        void* bits = nullptr;
        HBITMAP bitmap = CreateDIBSection(reference, &info, DIB_RGB_COLORS, &bits, nullptr, 0);
        HGDIOBJ previous = bitmap ? SelectObject(dc, bitmap) : nullptr;
        if (!bitmap || !previous || previous == HGDI_ERROR) {
            if (bitmap) DeleteObject(bitmap);
            DeleteDC(dc);
            return false;
        }
        dc_ = dc;
        bitmap_ = bitmap;
        previous_ = previous;
        width_ = width;
        height_ = height;
        ++generation_;
        return true;
    }

    HDC dc_ = nullptr;
    HBITMAP bitmap_ = nullptr;
    HGDIOBJ previous_ = nullptr;
    int width_ = 0;
    int height_ = 0;
    int saved_ = 0;
    bool inUse_ = false;
    std::uint64_t generation_ = 0;
};

} // namespace quicksift::ui::framework
