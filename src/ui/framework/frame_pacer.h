// OWNER: Frame pacer for UI-thread animations that must not ride WM_TIMER.
//
// SetTimer(16) does not give 60 Hz: USER timers expire on the system clock tick
// (15.625 ms unless the process raised its timer resolution, which QuickSift
// does not), so a 16 ms request fires every second tick, ~31 ms (~32 Hz), and
// WM_TIMER is also only generated when no input or paint is pending. The pacer
// is one parked worker thread that waits on a HIGH-RESOLUTION waitable timer
// (Windows 10 1803+, no timeBeginPeriod, no busy loop) and posts one frame
// message to the UI thread per period. Posted messages are retrieved before
// paint and timer messages; core::pane_motion::FrameGate keeps at most one
// unconsumed post in flight, so a slow frame never builds a backlog ahead of
// input. When the high-resolution timer is unavailable Start() returns false
// and the caller keeps its SetTimer path.
#pragma once

#include "core/left_pane_motion_policy.h"

#include <windows.h>

#include <atomic>
#include <thread>

#ifndef CREATE_WAITABLE_TIMER_HIGH_RESOLUTION
#define CREATE_WAITABLE_TIMER_HIGH_RESOLUTION 0x00000002
#endif

namespace quicksift::ui::framework {

class FramePacer {
public:
    FramePacer() = default;
    FramePacer(const FramePacer&) = delete;
    FramePacer& operator=(const FramePacer&) = delete;
    ~FramePacer() { Shutdown(); }

    // UI thread. Posts `message` (wParam 0, lParam 0) to `target` every
    // `periodUs` until Stop(). Returns false when the pacer cannot run (no
    // high-resolution timer, thread creation failed, or after Shutdown).
    bool Start(HWND target, UINT message, int periodUs) noexcept {
        if (unavailable_ || !target) return false;
        if (!EnsureThread()) return false;
        target_.store(target, std::memory_order_release);
        message_.store(message, std::memory_order_release);
        periodUs_.store(periodUs > 0 ? periodUs : 16'667, std::memory_order_release);
        if (!active_.exchange(true, std::memory_order_acq_rel)) {
            gate_.Consumed(); // a fresh run never inherits a lost post
            SetEvent(wake_);
        }
        return true;
    }

    // UI thread. Stops posting (the worker parks; an already posted frame may
    // still arrive and must be ignored or treated as a no-op by the handler).
    void Stop() noexcept {
        if (active_.exchange(false, std::memory_order_acq_rel) && wake_) SetEvent(wake_);
    }

    // UI thread, first thing in the frame message handler.
    void Consumed() noexcept { gate_.Consumed(); }

    [[nodiscard]] bool Active() const noexcept { return active_.load(std::memory_order_acquire); }
    [[nodiscard]] bool Unavailable() const noexcept { return unavailable_; }
    // True once the worker could not arm its timer; the caller stops using it.
    [[nodiscard]] bool Failed() const noexcept { return failed_.load(std::memory_order_acquire); }

    // UI thread (WM_DESTROY / destructor): joins the worker, closes the handles.
    void Shutdown() noexcept {
        active_.store(false, std::memory_order_release);
        if (thread_.joinable()) {
            quit_.store(true, std::memory_order_release);
            if (wake_) SetEvent(wake_);
            thread_.join();
        }
        if (timer_) { CloseHandle(timer_); timer_ = nullptr; }
        if (wake_) { CloseHandle(wake_); wake_ = nullptr; }
        unavailable_ = true; // never restarted after shutdown
    }

private:
    bool EnsureThread() noexcept {
        if (thread_.joinable()) return true;
        timer_ = CreateWaitableTimerExW(nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
        wake_ = CreateEventW(nullptr, FALSE, FALSE, nullptr);
        if (timer_ && wake_) {
            try {
                thread_ = std::thread([this] { Run(); });
                return true;
            } catch (...) {
            }
        }
        if (timer_) { CloseHandle(timer_); timer_ = nullptr; }
        if (wake_) { CloseHandle(wake_); wake_ = nullptr; }
        unavailable_ = true;
        return false;
    }

    void Run() noexcept {
        const HANDLE handles[2] = { wake_, timer_ };
        while (!quit_.load(std::memory_order_acquire)) {
            if (!active_.load(std::memory_order_acquire)) {
                WaitForSingleObject(wake_, INFINITE); // parked: no wakeups while idle
                continue;
            }
            LARGE_INTEGER due{};
            due.QuadPart = -10LL * static_cast<LONGLONG>(periodUs_.load(std::memory_order_acquire)); // relative, 100 ns
            if (!SetWaitableTimer(timer_, &due, 0, nullptr, nullptr, FALSE)) {
                active_.store(false, std::memory_order_release); // the UI side falls back on its next arm
                failed_.store(true, std::memory_order_release);
                continue;
            }
            const DWORD woke = WaitForMultipleObjects(2, handles, FALSE, INFINITE);
            if (quit_.load(std::memory_order_acquire)) break;
            if (woke != WAIT_OBJECT_0 + 1 || !active_.load(std::memory_order_acquire)) continue;
            if (!gate_.TryPost()) continue; // previous frame not consumed yet: skip this tick
            if (!PostMessageW(target_.load(std::memory_order_acquire), message_.load(std::memory_order_acquire), 0, 0))
                gate_.Consumed();
        }
        CancelWaitableTimer(timer_);
    }

    HANDLE timer_ = nullptr;
    HANDLE wake_ = nullptr;
    std::thread thread_;
    std::atomic<bool> active_{ false };
    std::atomic<bool> quit_{ false };
    std::atomic<bool> failed_{ false };
    std::atomic<HWND> target_{ nullptr };
    std::atomic<UINT> message_{ 0 };
    std::atomic<int> periodUs_{ 16'667 };
    quicksift::core::pane_motion::FrameGate gate_;
    bool unavailable_ = false;
};

} // namespace quicksift::ui::framework
